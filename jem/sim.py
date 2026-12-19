"""ctypes binding to the native event kernel."""
import ctypes as ct
import hashlib
import time
import csv
import importlib.util
from pathlib import Path
import struct
import tempfile
from .project import KERNEL_IDS, MAX_TIME, PLUGINS, ValidationError, _uint, _number
from .mmio import BusRuntime, Request, OPS, validate_buses, address
from .execution import BatchResult, NodeProfile
from .repro import Journal, identity, operation
from .build import compile_lib

U=ct.c_uint64
CB=ct.CFUNCTYPE(U,U,U,U,U,U)
TASK_CB=ct.CFUNCTYPE(U,U,U,U,U,U,U,U)
EXPR_CB=ct.CFUNCTYPE(U,ct.POINTER(U))
EXT_CB=ct.CFUNCTYPE(None,ct.POINTER(U),U,ct.POINTER(U))
REAL_CB=ct.CFUNCTYPE(ct.c_double,ct.c_double,ct.c_double,U,ct.c_double,ct.c_double)
class Node(ct.Structure):
    _fields_=[("kind",ct.c_int),("a",ct.c_int),("b",ct.c_int),("clk",ct.c_int),("c",ct.c_int),("d",ct.c_int),("input_width",ct.c_int),("frac_bits",ct.c_int),("is_real",ct.c_int),
              ("mask",U),("init",U),("param",U),("period",U),("first",U),("half",U),("half_rem",U),("half_den",U),("first_rem",U),("fn",CB),("real_fn",REAL_CB),("task_fn",TASK_CB),("expr_fn",EXPR_CB),("table",ct.POINTER(U)),("coefficient",ct.c_double),("external",EXT_CB),("reset",ct.c_int),("enable",ct.c_int),("clk2",ct.c_int)]
def bits(v): return struct.unpack("=Q",struct.pack("=d",v))[0]
def real(v): return struct.unpack("=d",struct.pack("=Q",v))[0]

class TaskInput(ct.Structure):
    _fields_=[("abi",ct.c_uint32),("status",ct.c_uint32),("data",ct.c_uint32),("first",ct.c_uint32),
              ("time_ps",U),("state",U),("a",U),("b",U),("param",U),("irq_pending",ct.c_uint32),("irq_level",ct.c_uint32)]
class TaskOutput(ct.Structure):
    _fields_=[("operation",ct.c_uint32),("address",ct.c_uint32),("value",ct.c_uint32),
              ("reserved",ct.c_uint32),("delay_ps",U),("state",U),("output",U)]

class Simulation:
    def __init__(self,project,policy=None,trust=False,*,record=False,replay=None):
        started=time.perf_counter();self.build_stats=[]
        self.nodes,self.order,self.report=project.elaborate(policy)
        self.ids={n["id"]:i for i,n in enumerate(self.nodes)}
        self.aliases=self.report["aliases"]
        self.errors=[]; self.keep=[]; self.handle=None;self.last_run=None
        self.profile_enabled=False;self.profile_data={}
        self.identity=identity(project,policy);self.state_hooks={}
        self.project_root=project.root
        if record and replay is not None:raise ValidationError("Choose recording or replay")
        self.journal=Journal(replay) if record or replay is not None else None
        self._recording_action=False
        if replay is not None:
            from .repro import require_identity
            require_identity(self.identity,replay['identity'])
        # Algebraic Python/recorded callbacks can execute on every settle.
        # Clocked host callbacks, however, need only their rising timestamps.
        host_clocks=set();self.continuous_host=[]
        for n in self.nodes:
            host=(n["kind"].startswith("python") or n["kind"] in ("processor_mmio","real_expression","tcp_component","tcp_processor")
                  or self.journal is not None and n["kind"] in PLUGINS)
            if host:
                clock=n["inputs"].get(n.get("clock_port"))
                if clock is None:self.continuous_host.append(n["id"])
                else:host_clocks.add(clock)
        self.host_clocks=(ct.c_size_t*len(host_clocks))(*sorted(host_clocks))
        self._native_safe=not self.continuous_host and not host_clocks
        self.bus=BusRuntime(validate_buses(project.data.get("buses",{}),self.nodes))
        self.peers=[];self.tasks={}; self._issued=[]; self._host_result=None
        self.temp=tempfile.TemporaryDirectory(prefix="jem-")
        build=Path(self.temp.name)
        if any(n["kind"] in PLUGINS or n["kind"] in ("tcp_component","tcp_processor") for n in self.nodes) and not trust:
            self.temp.cleanup()
            raise ValidationError("Project imports executable C/Python or connects to TCP; use trust=True or --trust only for reviewed code and peers")
        try:
            self.lib=compile_lib(Path(__file__).with_name("kernel.c"),build,cache=True,stats=self.build_stats)
            for name,args,out in [
                ("jem_create",[ct.POINTER(Node),ct.c_size_t,ct.POINTER(ct.c_size_t),ct.c_size_t,ct.POINTER(ct.c_size_t),ct.POINTER(ct.c_size_t)],ct.c_void_p),
                ("jem_free",[ct.c_void_p],None),("jem_time",[ct.c_void_p],U),
                ("jem_value",[ct.c_void_p,ct.c_size_t],U),("jem_next",[ct.c_void_p],U),
                ("jem_step",[ct.c_void_p,U],ct.c_int),("jem_set",[ct.c_void_p,ct.c_size_t,U],ct.c_int),
                ("jem_memory_word",[ct.c_void_p,ct.c_size_t,ct.c_size_t],U),
                ("jem_bad",[ct.c_void_p],ct.c_size_t),("jem_bad_time",[ct.c_void_p],U),
                ("jem_incremental",[ct.c_void_p,ct.c_int],None),
                ("jem_batch",[ct.c_void_p,U,U,ct.c_int,U,ct.POINTER(ct.c_size_t),ct.c_size_t,ct.POINTER(U),ct.c_size_t,U,ct.POINTER(ct.c_size_t),ct.c_size_t,ct.POINTER(BatchResult)],ct.c_int),
                ("jem_profile_start",[ct.c_void_p],ct.c_int),
                ("jem_profile_read",[ct.c_void_p,ct.c_size_t,ct.POINTER(NodeProfile)],None),
                ("jem_profile_stop",[ct.c_void_p],None),
                ("jem_checkpoint_words",[ct.c_void_p],ct.c_size_t),
                ("jem_storage_depth",[ct.c_void_p,ct.c_size_t],ct.c_size_t),
                ("jem_inspect_state",[ct.c_void_p,ct.c_size_t,ct.c_size_t,ct.c_size_t,ct.POINTER(U)],ct.c_size_t),
                ("jem_checkpoint",[ct.c_void_p,ct.POINTER(U),ct.c_size_t,ct.c_int],ct.c_int),
                ("jem_prepare",[ct.c_void_p,U],ct.c_int),("jem_mmio_write",[ct.c_void_p,ct.c_size_t,U],ct.c_int)]:
                f=getattr(self.lib,name); f.argtypes=args; f.restype=out
            arr=(Node*len(self.nodes))()
            expr_lib=None
            if any(n["lowered"] in ("_expression","_pack") for n in self.nodes):
                from .hdl import native_source
                source=build/"expressions.c";source.write_text(native_source(self.nodes))
                expr_lib=compile_lib(source,build,cache=True,stats=self.build_stats);self.keep.append(expr_lib)
            for i,n in enumerate(self.nodes):
                k=n["kind"]; lowered=n["lowered"]; p=n["inputs"]
                initial=bits(n["initial"]) if n["type"]=="real" else n["initial"]
                param=n.get("param",0)
                if k in ("gain","adc","dac","linear_state") or (k in PLUGINS and n["type"]=="real"): param=bits(param)
                fn=CB(); real_fn=REAL_CB(); task_fn=TASK_CB(); expr_fn=EXPR_CB(); table=ct.POINTER(U)()
                if lowered in ("_expression","_pack"):
                    expr_fn=EXPR_CB((f"expr_{i}",expr_lib));self.keep.append(expr_fn)
                if "table" in n:
                    config=n["table"]
                    if lowered=="_stream":
                        from .stream import INPUTS
                        config=[*config[:12],*[p.get(port,2**64-1) for port in INPUTS],*config[12:]]
                    table=(U*len(config))(*config);self.keep.append(table)
                external=EXT_CB()
                if k=="tcp_component":
                    external=self._tcp_component(n);self.keep.append(external)
                if k=="tcp_processor":
                    task_fn=self._task(n,build);self.keep.append(task_fn)
                if k=="real_expression":
                    def invoke(a,b,t,old,param,n=n):
                        try:return n["expression"]({"a":a,"b":b,"t":t*1e-12,"old":old})
                        except Exception as e:self.errors.append(f"{n['id']} at {t}ps: {e}");return float("nan")
                    real_fn=REAL_CB(self._profile_callback(n,invoke));self.keep.append(real_fn)
                if k in PLUGINS:
                    cb=self._task(n,build) if k=="processor_mmio" else self._callback(n,build)
                    self.keep.append(cb)
                    if k=="processor_mmio":task_fn=cb
                    elif n["type"]=="real": real_fn=cb
                    else: fn=cb
                arr[i]=Node(KERNEL_IDS[lowered],p.get("a",-1),p.get("b",-1),p.get(n.get("clock_port"),-1),p.get("irq",p.get("c",-1)),p.get("reset",p.get("d",-1)),n.get("input_width",0),n.get("frac_bits",0),int(n["type"]=="real"),
                            2**n["width"]-1,initial,param,n.get("period",0),n.get("first",0),n.get("half",0),n.get("half_rem",0),n.get("half_den",1),n.get("first_rem",0),fn,real_fn,task_fn,expr_fn,table,n.get("coefficient",0),external,p.get("reset",-1),p.get("enable",-1),p.get(n.get("clock2_port"),-1))
            order=(ct.c_size_t*len(self.order))(*self.order)
            # Dependency lists include every input, not just the common a/b pins.
            downstream=[[] for _ in self.nodes]
            for j in self.order:
                for i in set(self.nodes[j]["inputs"].values()):downstream[i].append(j)
            offsets=[0];deps=[]
            for group in downstream:deps.extend(group);offsets.append(len(deps))
            offsets=(ct.c_size_t*len(offsets))(*offsets);deps=(ct.c_size_t*len(deps))(*deps)
            self.handle=self.lib.jem_create(arr,len(arr),order,len(order),offsets,deps)
            if not self.handle: raise MemoryError("Native kernel allocation failed")
            self._check()
            self.build_report={"wall_seconds":time.perf_counter()-started,"libraries":self.build_stats,
                               "cache_hits":sum(row["cache"]!="compiled" for row in self.build_stats),
                               "compiled":sum(row["cache"]=="compiled" for row in self.build_stats)}
        except BaseException:
            self.close()
            raise
    def _profile_callback(self,n,f):
        def call(*args):
            if not self.profile_enabled:return f(*args)
            start=time.perf_counter_ns()
            try:return f(*args)
            finally:
                stat=self.profile_data.setdefault(n["id"],{"calls":0,"wall_ns":0,"kind":n["kind"]})
                stat["calls"]+=1;stat["wall_ns"]+=time.perf_counter_ns()-start
        return call
    def _model_state(self,n,model,python=False):
        # Arbitrary model memory cannot be inferred from its ports.
        if n["params"].get("checkpoint")=="stateless":
            self.state_hooks[n["id"]]=(lambda:None,lambda state:None)
        elif python:
            save=getattr(model,"save_state",None);load=getattr(model,"load_state",None)
            if callable(save) and callable(load):self.state_hooks[n["id"]]=(save,load)
        else:
            import base64
            size=getattr(model,"jem_state_size",None);save=getattr(model,"jem_save_state",None);load=getattr(model,"jem_load_state",None)
            if not (size and save and load):return
            size.argtypes=[];size.restype=ct.c_size_t
            for f in (save,load):f.argtypes=[ct.c_void_p,ct.c_size_t];f.restype=ct.c_int
            def get():
                n=size()
                if n>1024*1024:raise ValidationError("Model state exceeds 1 MiB")
                buf=ct.create_string_buffer(n)
                if save(buf,n):raise ValidationError("C model state save failed")
                return base64.b64encode(buf.raw).decode()
            def put(data):
                raw=base64.b64decode(data,validate=True)
                if len(raw)!=size() or len(raw)>1024*1024 or load(raw,len(raw)):raise ValidationError("C model state restore failed")
            self.state_hooks[n["id"]]=(get,put)
    def _exchange(self,n,request,call):
        return call() if self.journal is None else self.journal.exchange(n["id"],request,call)
    def _peer(self,n):
        from .tcp import Peer
        peer=Peer(n);self.peers.append(peer)
        return peer
    def _tcp_component(self,n):
        from .tcp import typed
        peer=None if self.journal is not None and self.journal.replay else self._peer(n)
        def invoke(values,t,out):
            try:
                inputs={name:real(values[n["inputs"][name]]) if spec[0]=="real" else int(values[n["inputs"][name]])
                        for name,spec in n["port_specs"].items() if name!="clk"}
                response=self._exchange(n,{"time_ps":t,"inputs":inputs},lambda:peer.step(t,{"inputs":inputs}))
                outputs=response.get("outputs")
                if not isinstance(outputs,dict) or set(outputs)!=set(n["output_specs"]):raise ValidationError("TCP output names must match declared ports")
                result=[typed(outputs[name],spec,name) for name,spec in n["output_specs"].items()]
                for i,((name,spec),v) in enumerate(zip(n["output_specs"].items(),result)):
                    out[i]=bits(v) if spec[0]=="real" else v
            except Exception as e:self.errors.append(f"{n['id']} at {t}ps: {e}")
        return EXT_CB(self._profile_callback(n,invoke))
    def _task(self,n,build):
        peer=None
        if n["kind"]=="tcp_processor":
            peer=None if self.journal is not None and self.journal.replay else self._peer(n)
            def dispatch(inp,out):
                message={key:getattr(inp,key) for key,_ in TaskInput._fields_}
                result=self._exchange(n,{"task":message,"output":out.output},lambda:peer.step(inp.time_ps,{"task":message,"output":out.output}))
                op=result.get("operation","idle")
                codes={v:k for k,v in OPS.items()}
                if op not in codes:raise ValidationError("Unknown TCP task operation")
                out.operation=codes[op]
                for name,w in (("address",32),("value",32),("delay_ps",64),("state",64),("output",n["width"])):
                    if name in result:setattr(out,name,_uint(result[name],w,name))
        else:
            f=None
            if self.journal is None or not self.journal.replay:
                lib=compile_lib(n["source"],build,stats=self.build_stats)
                self.keep.append(lib);self._model_state(n,lib)
                try: f=lib.jem_task
                except AttributeError as e: raise ValidationError(f"{n['id']}: missing jem_task from jem.h") from e
                f.argtypes=[ct.POINTER(TaskInput),ct.POINTER(TaskOutput)]; f.restype=None
            def dispatch(inp,out):
                if self.journal is None:f(ct.byref(inp),ct.byref(out));return
                request={"task":{k:getattr(inp,k) for k,_ in TaskInput._fields_},"output":out.output}
                def perform():
                    f(ct.byref(inp),ct.byref(out))
                    return {k:getattr(out,k) for k,_ in TaskOutput._fields_}
                response=self._exchange(n,request,perform)
                for k,_ in TaskOutput._fields_:setattr(out,k,response[k])
        profiled_dispatch=self._profile_callback(n,dispatch)
        initial={"state":0,"first":True,"status":0,"data":0,"pending":False,"wake":0,"halted":False,"irq_pending":False,"irq_level":False}
        task=dict(initial)
        self.tasks[n["id"]]=task
        def invoke(a,b,irq,reset,t,old,param):
            if reset:
                self.bus.cancel(n["id"]);task.update(initial)
                if peer and peer.sock is not None:
                    try:peer.close()
                    except Exception as e:self.errors.append(f"{n['id']}: {e}")
                return n["initial"]
            if irq and not task["irq_level"]:task["irq_pending"]=True
            task["irq_level"]=bool(irq)
            if task["halted"] or task["pending"] or (t<task["wake"] and not task["irq_pending"]): return old
            try:
                inp=TaskInput(2,task["status"],task["data"],int(task["first"]),t,task["state"],a,b,param,int(task["irq_pending"]),int(task["irq_level"]))
                out=TaskOutput(0,0,0,0,0,task["state"],old)
                profiled_dispatch(inp,out)
                if out.reserved or out.operation not in OPS:
                    raise ValidationError("Invalid task request")
                task["first"]=False;task["state"]=out.state
                task["status"]=0;task["data"]=0
                op=OPS[out.operation]
                if op in ("read","write"):
                    task["pending"]=True
                    self._issued.append(Request(n["id"],n["params"]["bus"],op,out.address,out.value))
                elif op=="wait":
                    if t+out.delay_ps>MAX_TIME: raise ValidationError("Task wait overflow")
                    task["wake"]=t+out.delay_ps
                elif op=="halt":task["halted"]=True
                elif op=="irq_ack":task["irq_pending"]=False;task["wake"]=t
                return out.output
            except Exception as e:
                self.errors.append(f"{n['id']} at {t}ps: {e}")
                return old
        return TASK_CB(invoke)
    def _callback(self,n,build):
        path=n["source"]
        is_real=n["type"]=="real"
        signature=REAL_CB if is_real else CB
        f=None
        python=n["kind"].startswith("python")
        replaying=self.journal is not None and self.journal.replay
        if not replaying:
            if python:
                spec=importlib.util.spec_from_file_location(f"jem_plugin_{len(self.keep)}",path)
                if not spec or not spec.loader:raise ValidationError(f"Cannot load {path.name}")
                # An equal-length edit within the same second can reuse stale
                # timestamp bytecode. Execute the exact bytes we verify here.
                source=path.read_bytes()
                key=path.relative_to(self.project_root).as_posix()
                if hashlib.sha256(source).hexdigest()!=self.identity["project"]["authored_files"].get(key):
                    raise ValidationError(f"{key}: Python model changed during build")
                mod=importlib.util.module_from_spec(spec)
                exec(compile(source,str(path),"exec",dont_inherit=True),mod.__dict__)
                f=getattr(mod,"evaluate",None)
                if not callable(f):raise ValidationError(f"{path.name}: missing evaluate(a,b,time_ps,old,param)")
                self._model_state(n,mod,python=True)
            else:
                lib=compile_lib(path,build,stats=self.build_stats);self.keep.append(lib);self._model_state(n,lib)
                entry="jem_evaluate_real" if is_real else "jem_evaluate"
                try:f=signature((entry,lib))
                except AttributeError as e:raise ValidationError(f"{path.name}: missing exported {entry}") from e
                if self.journal is None:return f
        def invoke(a,b,t,old,p):
            try:
                def perform():
                    value=f(a,b,t,old,p)
                    return _number(value,n["id"]) if is_real else _uint(value,64,n["id"])
                return self._exchange(n,[a,b,t,old,p],perform)
            except Exception as e:
                self.errors.append(f"{n['id']} at {t}ps: {e}")
                return 0
        return signature(self._profile_callback(n,invoke))
    def _check(self):
        from .execution import CallbackError, RuntimeNumericError
        if self.errors: raise CallbackError(self.errors[0])
        bad=self.lib.jem_bad(self.handle)
        if bad<len(self.nodes):
            node=self.nodes[bad]
            cls=CallbackError if node["kind"] in PLUGINS|{"tcp_component","tcp_processor"} else RuntimeNumericError
            raise cls(f"{node['id']}: nonfinite numeric result at {self.lib.jem_bad_time(self.handle)}ps")
    def _id(self,id):
        id=self.aliases.get(id,id).removesuffix(".out")
        if id not in self.ids: raise ValidationError(f"Unknown signal {id}")
        return self.ids[id]
    @property
    def time_ps(self): return self.lib.jem_time(self.handle)
    def peek(self,id):
        from .signals import split
        base,selection=split(id)
        i=self._id(base); v=self.lib.jem_value(self.handle,i);n=self.nodes[i]
        if selection:
            hi,lo=selection
            if n["type"]!="uint" or hi>=n["width"]:raise ValidationError(f"Invalid bit selection {id}")
            return (v>>lo)&((1<<(hi-lo+1))-1)
        return real(v) if n["type"]=="real" else v
    def state(self):
        from .fixed import decode,outputs
        from .stream import OUTPUTS as stream_outputs
        fixed={}
        for n in self.nodes:
            if "fixed_format" not in n:continue
            key=n["id"];raw=self.peek(key);fmt=n["fixed_format"]
            fixed[key]={"raw":raw,"value":float(decode(raw,fmt)),"format":fmt,
                        "flags":{flag:bool(self.peek(key+"."+flag)) for flag in (outputs(n["kind"]) or [v for v in stream_outputs.get(n["kind"],[]) if v in ("valid","overflow","inexact")])}}
        return {"time_ps":self.time_ps,"values":{k:self.peek(k) for k in (*self.ids,*self.aliases)},
                "fixed_values":fixed,"tasks":{k:dict(v) for k,v in self.tasks.items()}}
    @operation
    def set(self,id,value):
        i=self._id(id); n=self.nodes[i]
        v=bits(_number(value,id)) if n["type"]=="real" else _uint(value,n["width"],id)
        if self.lib.jem_set(self.handle,i,v): raise ValidationError("Only constants are mutable through set")
        self._check()
    def _write_register(self,id,value):
        i=self._id(id)
        if self.lib.jem_mmio_write(self.handle,i,value):
            raise ValidationError(f"{id}: cannot write register")
    def memory_word(self,id,address):
        i=self._id(id);n=self.nodes[i]
        if n["kind"]!="ram" or type(address)!=int or not 0<=address<n["param"]:raise ValidationError("Select RAM and a valid address")
        return self.lib.jem_memory_word(self.handle,i,address)
    def registers(self,bus=None):
        """Side-effect-free register inspector, including write-only state."""
        if bus is not None and bus not in self.bus.buses:raise ValidationError(f"Unknown bus {bus}")
        return [{"bus":b,"address":addr,**desc,"value":self.peek(desc["node"])}
                for b,cfg in self.bus.buses.items() if bus is None or bus==b
                for addr,desc in sorted(cfg["registers"].items())]
    def transaction_history(self,limit=100,offset=0,issuer=None,bus=None):
        if type(limit)!=int or type(offset)!=int or not 1<=limit<=1024 or offset<0:raise ValidationError("History limit 1..1024, offset>=0")
        records=[r for r in self.bus.log if (issuer is None or r["issuer"]==issuer) and (bus is None or r["bus"]==bus)]
        return {"records":records[offset:offset+limit],"total":len(records),"offset":offset,"dropped":self.bus.dropped,"time_ps":self.time_ps}
    def transactions(self):
        return {"records":list(self.bus.log),"dropped":self.bus.dropped}
    @operation
    def transact(self,bus,op,addr,value=0,max_events=100_000):
        """Issue a timed debugger transaction on the same ordered bus."""
        if bus not in self.bus.buses or op not in ("read","write"):raise ValidationError("Unknown bus or operation")
        if type(max_events)!=int or not 1<=max_events<=10**9:raise ValidationError("max_events must be 1..1000000000")
        if any(r.issuer=="__host__" for q in self.bus.queue.values() for r in q):
            raise ValidationError("A debugger transaction is still pending; advance or reset the simulation")
        self._host_result=None
        ready=self.bus.submit(Request("__host__",bus,op,address(addr),_uint(value,32,"write value")),self.time_ps)
        from .execution import Execution
        with Execution(self,"auto",max_events,"transaction") as execution:execution.advance(ready)
        if self._host_result is None:raise ValidationError("Transaction completion missing")
        status,data=self._host_result
        return {"status":status,"data":data,"time_ps":self.time_ps}
    def _advance(self,limit):
        t=min(limit,self.lib.jem_next(self.handle),self.bus.next_time())
        if self.bus.next_time()==t:
            # Complete due transactions at t, before any coincident sampling edge.
            if self.lib.jem_prepare(self.handle,t):raise ValidationError("Invalid bus event time")
            for issuer,status,data in self.bus.complete(t,self.peek,self._write_register):
                if issuer=="__host__":self._host_result=(status,data)
                else:self.tasks[issuer].update(pending=False,status=status,data=data)
        r=self.lib.jem_step(self.handle,t)
        # Tasks at coincident edges issue in stable instance-ID order.
        for request in sorted(self._issued,key=lambda req:req.issuer):
            self.bus.submit(request,self.time_ps)
        self._issued.clear()
        if r<0: raise ValidationError("Cannot reverse time")
        self._check()
        return r
    @operation
    def run(self,duration,probes=None,max_events=100_000,*,sample_period=None,trace=True,engine="auto",max_samples=100001,profile=False,profile_native=False):
        from .execution import run
        self.profile_enabled=bool(profile);self.profile_data={}
        if profile_native and self.lib.jem_profile_start(self.handle):raise ValidationError("Native profile allocation failed")
        previous=self.last_run
        try:return run(self,duration,probes,max_events,sample_period,trace,engine,max_samples)
        finally:
            self.profile_enabled=False
            if profile_native:
                try:
                    if self.last_run is not previous and self.last_run is not None:self.last_run["native_profile"]=self.native_profile()
                finally:self.lib.jem_profile_stop(self.handle)
            if profile and self.last_run is not previous and self.last_run is not None:
                entries=[{"node":n,**stats} for n,stats in self.profile_data.items()]
                self.last_run["callback_profile"]={"nodes":sorted(entries,key=lambda v:-v["wall_ns"]),"scope":"host Python/TCP callbacks and modeled processor dispatch; C kernel not individually timed"}
    def native_profile(self):
        entries=[];domains={}
        for i,n in enumerate(self.nodes):
            r=NodeProfile();self.lib.jem_profile_read(self.handle,i,ct.byref(r))
            if not r.calls:continue
            clocks=n.get("clock_domains",[])
            if n.get("clock2_port"):
                clocks=sorted(set(clocks)|{self.nodes[n["inputs"][n["clock2_port"]]]["id"]})
            label="+".join(clocks) if clocks else "(unclocked)"
            group=domains.setdefault(label,{"evaluations":0,"timed_evaluations":0,"sampled_wall_ns":0})
            item={"node":n["id"],"kind":n["kind"],"clock_domains":clocks,"evaluations":r.calls,
                  "timed_evaluations":r.samples,"sampled_wall_ns":r.wall_ns}
            for k in group:group[k]+=item[k]
            entries.append(item)
        return {"nodes":sorted(entries,key=lambda v:-v["evaluations"]),"domains":domains,"sample_stride":64,
                "scope":"Exact compute invocations, sampled compute wall time (including host callback if invoked); excludes scheduler/commit/observation. Timing is coarse and profiling adds overhead."}
    @operation
    def step(self,clock,edges=1,max_events=100_000,*,engine="auto",profile_native=False):
        from .execution import step
        if not profile_native:return step(self,clock,edges,max_events,engine)
        if self.lib.jem_profile_start(self.handle):raise ValidationError("Native profile allocation failed")
        previous=self.last_run
        try:return step(self,clock,edges,max_events,engine)
        finally:
            try:
                if self.last_run is not previous and self.last_run is not None:self.last_run["native_profile"]=self.native_profile()
            finally:self.lib.jem_profile_stop(self.handle)
    @operation
    def capture(self,*args,**kwargs):
        from .instrument import capture
        return capture(self,*args,**kwargs)
    @operation
    def until(self,condition,duration,*,watch=(),history=100,max_events=100000):
        from .debug import until
        return until(self,condition,duration,watch,history,max_events)
    def inspect_state(self,signal,offset=0,limit=32):
        from .debug import inspect_state
        return inspect_state(self,signal,offset,limit)
    def save_checkpoint(self,path):
        from .repro import save_checkpoint
        return save_checkpoint(self,path)
    def restore_checkpoint(self,path):
        from .repro import restore,read
        return restore(self,read(path,"checkpoint"))
    def save_record(self,path):
        from .repro import save_record
        return save_record(self,path)
    def stream(self,path,duration,probes,**options):
        from .tracefile import acquire
        return acquire(self,path,duration,probes,**options)
    def close(self):
        for peer in self.peers:peer.close()
        self.peers.clear()
        if self.handle:
            self.lib.jem_free(self.handle); self.handle=None
        if hasattr(self,"temp"):
            # Windows can hold loaded DLLs open; clean up on supported hosts.
            try: self.temp.cleanup()
            except PermissionError: pass
    def __enter__(self): return self
    def __exit__(self,*args): self.close()

def export_csv(path,trace):
    if not trace: raise ValidationError("No trace")
    with open(path,"w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(trace[0])); w.writeheader(); w.writerows(trace)
