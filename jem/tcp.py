"""Versioned synchronous component protocol. JSON lines; no pickle or remote eval.

The simulator is a client, each user model is a server. A reset handshake
starts a session; each requested rising edge produces one ordered response.
"""
import json
import ipaddress
import socket
from .project import ValidationError, INDEX, _uint, _number
from .signals import width

MAX_MESSAGE=1024*1024
TCP_KINDS={"tcp_component","tcp_processor"}

def port_types(params,key,default):
    ports=params.get(key,default)
    if not isinstance(ports,dict) or len(ports)>32:raise ValidationError(f"{key}: expected up to 32 named ports")
    result={}
    for name,spec in ports.items():
        if not isinstance(name,str) or not INDEX.fullmatch(name) or name=="clk":raise ValidationError(f"Invalid TCP port name {name}")
        if spec=="real":result[name]=("real",64)
        elif isinstance(spec,dict) and spec.get("type")=="uint":result[name]=("uint",width(spec.get("width",32),name))
        else:raise ValidationError(f"{name}: use real or {{type:uint,width:N}}")
    return result

def interface(params):
    ins=port_types(params,"inputs",{"a":"real"})
    outs=port_types(params,"outputs",{"out":"real"})
    if "out" not in outs:raise ValidationError("TCP component requires primary output named out")
    return ins,{"out":outs["out"],**{k:v for k,v in outs.items() if k!="out"}}

def endpoint(params):
    host=params.get("host","127.0.0.1")
    if not isinstance(host,str):raise ValidationError("Invalid TCP host")
    try:ip=ipaddress.ip_address(host)
    except ValueError as e:raise ValidationError("TCP host must be a numeric IP address") from e
    if not ip.is_loopback and params.get("allow_remote") is not True:raise ValidationError("Remote TCP endpoint requires allow_remote=true")
    port=params.get("port",8766)
    if type(port)!=int or not 1<=port<=65535:raise ValidationError("Invalid TCP port")
    timeout=_number(params.get("timeout_seconds",5),"TCP timeout")
    if not .05<=timeout<=60:raise ValidationError("TCP timeout must be .05..60 seconds")
    return host,port,timeout

def configure(n):
    k=n["kind"]
    if k not in TCP_KINDS:return
    p=n["params"];endpoint(p)
    if k=="tcp_component":
        ins,outs=interface(p)
        n.update(ports=[*ins,"clk"],port_specs={**ins,"clk":("clock",1)},
                 output_specs=outs,type=outs["out"][0],width=outs["out"][1],param=len(outs))
        n["initial"]=typed(p.get("initial",0),outs["out"],n["id"])

def typed(value,spec,label):
    return _number(value,label) if spec[0]=="real" else _uint(value,spec[1],label)

def send_frame(sock,obj):
    data=json.dumps(obj,separators=(",",":"),allow_nan=False).encode()+b"\n"
    if len(data)>MAX_MESSAGE:raise ValidationError("TCP frame exceeds 1 MiB")
    sock.sendall(data)

def read_frame(file):
    data=file.readline(MAX_MESSAGE+1)
    if not data or len(data)>MAX_MESSAGE or not data.endswith(b"\n"):raise ValidationError("TCP peer disconnected or sent an oversized/incomplete frame")
    try:result=json.loads(data,parse_constant=lambda v: (_ for _ in ()).throw(ValueError(v)))
    except (ValueError,UnicodeError) as e:raise ValidationError("Invalid TCP JSON frame") from e
    if not isinstance(result,dict):raise ValidationError("TCP frame must be an object")
    return result

class Peer:
    def __init__(self,n):
        self.node=n;self.sock=None;self.file=None;self.seq=0
        self.host,self.port,self.timeout=endpoint(n["params"])
        self.last_time=0
    def connect(self):
        self.sock=socket.create_connection((self.host,self.port),timeout=self.timeout)
        self.sock.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
        self.file=self.sock.makefile("rb")
        self.seq=0;self.last_time=0
        self.exchange("reset",0,{"component":self.node["id"],"kind":self.node["kind"],
                                 "inputs":self.node.get("port_specs",{}),"outputs":self.node.get("output_specs",{})})
    def exchange(self,op,t,payload):
        self.seq+=1
        request={"schema":1,"seq":self.seq,"op":op,"time_ps":t,"dt_ps":t-self.last_time,**payload}
        send_frame(self.sock,request)
        result=read_frame(self.file)
        if result.get("schema")!=1 or result.get("seq")!=self.seq or result.get("time_ps")!=t:raise ValidationError("TCP response schema, sequence or timestamp mismatch")
        if result.get("ok") is not True:raise ValidationError(f"TCP model rejected request: {result.get('error','unknown error')}")
        self.last_time=t
        return result
    def step(self,t,payload):
        if self.sock is None:self.connect()
        return self.exchange("step",t,payload)
    def close(self):
        if self.file:self.file.close();self.file=None
        if self.sock:self.sock.close();self.sock=None

def serve_model(handler,host="127.0.0.1",port=8766,*,once=False,ready=None):
    """Serve a trusted Python handler(request)->dict. Other languages can use JSON lines.

    Handler receives reset before steps; return a dict containing outputs or
    task operation. Errors become explicit failed responses. Sessions are sequential.
    """
    if not ipaddress.ip_address(host).is_loopback:raise ValidationError("Python helper listens on loopback only")
    family=socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family,socket.SOCK_STREAM) as server:
        server.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
        server.bind((host,port));server.listen(1)
        if ready:ready(server.getsockname()[1])
        while True:
            conn,_=server.accept()
            with conn,conn.makefile("rb") as file:
                conn.settimeout(60)
                conn.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
                expected=1;last=0
                while True:
                    try:req=read_frame(file)
                    except (OSError,ValidationError):break
                    try:
                        op=req.get("op");t=req.get("time_ps")
                        if req.get("schema")!=1 or req.get("seq")!=expected or op not in ("reset","step") or type(t)!=int or t<0 or (op=="step" and (expected==1 or t<last)):raise ValidationError("Invalid request sequence or timestamp")
                        result=handler(req)
                        if not isinstance(result,dict):raise ValidationError("Model handler must return an object")
                        reply={**result,"schema":1,"seq":expected,"time_ps":t,"ok":True}
                    except Exception as e:reply={"schema":1,"seq":req.get("seq"),"time_ps":req.get("time_ps"),"ok":False,"error":str(e)[:1000]}
                    try:send_frame(conn,reply)
                    except (OSError,ValueError,ValidationError):break
                    if not reply["ok"]:break
                    expected+=1;last=t
            if once:return

class ControlClient:
    """Persistent simulation client for Python scripts and external dashboards."""
    def __init__(self,host="127.0.0.1",port=8767,timeout=30):
        self.sock=socket.create_connection((host,port),timeout=timeout)
        self.file=self.sock.makefile("rb");self.seq=0
    def request(self,action,**args):
        self.seq+=1
        send_frame(self.sock,{"schema":1,"seq":self.seq,"action":action,"args":args})
        res=read_frame(self.file)
        if res.get("schema")!=1 or res.get("seq")!=self.seq:raise ValidationError("Control response mismatch")
        if res.get("ok") is not True:
            error=ValidationError(res.get("error","Control request failed"))
            if "execution" in res:error.details=res["execution"]
            raise error
        return res["result"]
    def close(self):self.file.close();self.sock.close()
    def __enter__(self):return self
    def __exit__(self,*exc):self.close()

def serve_control(project,port=8767,*,trust=False,once=False,ready=None):
    """Explicit opt-in, single-client-at-a-time loopback control service."""
    from .analysis import acquire,evaluate
    from .tracefile import SESSION_ACTIONS,session_analysis,session_read,session_stream
    sim=None;trace=[]
    def dispatch(action,args):
        nonlocal sim,trace
        if action=="describe":return {"interfaces":project.interfaces(),"validation":project.check()}
        if action=="block":
            from .metadata import block
            return block(args["kind"],args.get("params"),project.root)
        if action=="signals":
            from .agent_graph import GraphIndex
            return GraphIndex(project).search(args.get("filter",""),args.get("limit",100),args.get("offset",0),args.get("internal",False))
        if action=="reset":
            if sim:sim.close()
            sim=None;trace=[];return {"time_ps":0}
        if action=="analyze":return session_analysis(project,sim,evaluate(args["definition"],trace))
        if action=="measure" and args.get("last_capture"):
            from .measurement import evaluate as measured
            return session_analysis(project,sim,measured(args["definition"],trace))
        if action in SESSION_ACTIONS:return session_read(project,action,args)
        if sim is None:sim=project.build(trust=trust)
        if action=="stream":
            trace=[];return session_stream(project,sim,args)
        if action=="until":return sim.until(args["condition"],args["duration"],watch=args.get("watch",[]),history=args.get("history",100),max_events=args.get("max_events",100000))
        if action=="state_inspect":return sim.inspect_state(args["signal"],args.get("offset",0),args.get("limit",32))
        if action=="history":return sim.transaction_history(args.get("limit",100),args.get("offset",0),args.get("issuer"),args.get("bus"))
        if action=="state":return {"time_ps":sim.time_ps,"execution":sim.last_run,"build":sim.build_report} if args.get("compact") else sim.state()
        if action=="peek":return {"time_ps":sim.time_ps,"values":{name:sim.peek(name) for name in args["signals"]}}
        if action=="set":sim.set(args["signal"],args["value"]);return sim.state()
        if action=="measure":
            from .measurement import acquire as measured
            trace,result=measured(sim,args["definition"],duration=args.get("duration"),sample_period=args.get("sample_period"),max_events=args.get("max_events",100000))
            result["execution"]=sim.last_run
            return session_analysis(project,sim,result)
        if action=="run":
            trace=sim.run(args.get("duration","100ns"),args.get("probes"),sample_period=args.get("sample_period"),trace=args.get("trace",True),max_events=args.get("max_events",100000),max_samples=args.get("max_samples",10001),profile=args.get("profile_callbacks",False),profile_native=args.get("profile_native",False),engine=args.get("engine","auto"))
            if args.get("compact"):return {"samples":len(trace),"time_ps":sim.time_ps,"execution":sim.last_run,"build":sim.build_report}
            return {"final":sim.state(),"trace":trace,"execution":sim.last_run}
        if action=="step":return {"final":sim.step(args["clock"],args.get("edges",1),engine=args.get("engine","auto"),profile_native=args.get("profile_native",False)),"execution":sim.last_run}
        if action=="registers":return {"registers":sim.registers(),"transactions":sim.transactions()}
        if action=="transact":return sim.transact(args["bus"],args["op"],args["address"],args.get("value",0))
        if action=="plot":
            trace,result=acquire(sim,args["definition"],args.get("duration"),args.get("sample_period"),args.get("max_events",100000))
            return {"plot":session_analysis(project,sim,result),"execution":sim.last_run}
        raise ValidationError("Unknown control action")
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as server:
            server.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
            server.bind(("127.0.0.1",port));server.listen(1)
            if ready:ready(server.getsockname()[1])
            else:print(f"J-Emulator TCP control at 127.0.0.1:{server.getsockname()[1]}",flush=True)
            while True:
                conn,_=server.accept()
                with conn,conn.makefile("rb") as file:
                    conn.settimeout(60);seq=1
                    while True:
                        try:req=read_frame(file)
                        except (OSError,ValidationError):break
                        try:
                            if req.get("schema")!=1 or req.get("seq")!=seq or not isinstance(req.get("args"),dict):raise ValidationError("Invalid control sequence")
                            result=dispatch(req["action"],req["args"])
                            reply={"schema":1,"seq":seq,"ok":True,"result":result}
                        except Exception as e:
                            reply={"schema":1,"seq":req.get("seq"),"ok":False,"error":str(e)[:1000]}
                            if hasattr(e,"details"):reply["execution"]=e.details
                        try:send_frame(conn,reply)
                        except ValidationError:
                            try:send_frame(conn,{"schema":1,"seq":seq,"ok":False,"error":"Response exceeds TCP frame limit; use fewer probes or samples"})
                            except OSError:break
                        except OSError:break
                        seq+=1
                if once:return
    finally:
        if sim:sim.close()
