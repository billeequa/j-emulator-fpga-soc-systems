"""Local, optional browser interface. No dependencies outside the stdlib."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import secrets
import hashlib
import os
import tempfile
from .project import Project, ValidationError, CATALOG, PROFILES, manifest_path, safe_source, catalog_info, subsystem_catalog
from .sim import Simulation
from .targets import catalog as target_catalog
from .signals import describe_interfaces as interfaces
from .tracefile import session_analysis

ASSETS=Path(__file__).with_name("web")
def browser_safe(value):
    # Preserve bit-vector values past the JavaScript exact integer range.
    if type(value)==int and abs(value)>2**53-1:return str(value)
    if isinstance(value,dict):return {k:browser_safe(v) for k,v in value.items()}
    if isinstance(value,(tuple,list)):return [browser_safe(v) for v in value]
    return value

class Workspace:
    def __init__(self,path,trust=False):
        self.trust=trust
        self.path=manifest_path(path)
        self.sim=None
        self.revision=None
        self.exec_id=None
        self.exec_files=None
        self.stale_reason=None
        self.trace=[]
    def close(self):
        if self.sim: self.sim.close()
        self.sim=None
        self.revision=None
        self.exec_id=None
        self.exec_files=None
        self.trace=[]
    def _sync(self,p):
        from .agent_graph import executable_identity
        exec_info=executable_identity(p)
        new_id=exec_info["executable_identity"]
        if self.sim is not None and self.exec_id!=new_id:
            old_files=self.exec_files or {}
            new_files=exec_info["executable_files"]
            changed=sorted(k for k in old_files.keys()|new_files.keys() if old_files.get(k)!=new_files.get(k))
            reason=(
                f"Executable source file(s) changed on disk ({', '.join(changed[:5])}); simulation invalidated"
                if changed else
                "Executable project definition changed on disk; simulation invalidated"
            )
            self.close()
            self.stale_reason=reason
            return new_id,exec_info,reason
        if self.sim is not None:
            self.revision=p.data["revision"]
        return new_id,exec_info,None
    def dispatch(self,action,body):
        p=Project.load(self.path)
        if action in ("plot_list","plot_read","plot_save"):
            from .project import INDEX
            root=p.root/"layouts"
            if not root.resolve().is_relative_to(p.root):raise ValidationError("Plot layouts must remain in project folder")
            if action=="plot_list":return sorted(x.stem for x in root.glob("*.json") if not x.is_symlink())
            name=body.get("name","")
            if not isinstance(name,str) or not INDEX.fullmatch(name):raise ValidationError("Invalid plot name")
            path=root/(name+".json")
            if path.is_symlink():raise ValidationError("Plot symlinks not supported")
            if action=="plot_read":return json.loads(path.read_text())
            from .analysis import bindings
            config=body["definition"];bindings(config)
            root.mkdir(exist_ok=True)
            raw=json.dumps(config,indent=2,allow_nan=False)+"\n"
            if len(raw)>100000:raise ValidationError("Plot definition too large")
            fd,tmp=tempfile.mkstemp(dir=root,prefix=".plot-")
            try:
                with os.fdopen(fd,"w") as f:f.write(raw)
                os.replace(tmp,path)
            finally:
                if os.path.exists(tmp):os.unlink(tmp)
            return {"name":name}
        if action=="plot_analyze":
            from .analysis import evaluate
            return session_analysis(p,self.sim,evaluate(body["definition"],self.trace))
        if action=="describe":return interfaces(body.get("nodes",[]),p.root)
        if action=="block":
            from .metadata import block
            return block(body["kind"],body.get("params"),p.root)
        if action in ("inspect","signals","trace_path","diagnose","suggest","connection","fingerprint"):
            from . import agent_graph as g
            if action=="inspect":return g.inspect_project(p,body.get("node"))
            if action=="fingerprint":return g.fingerprint(p)
            if action=="diagnose":return g.diagnose(p,body.get("policy"))
            if action=="signals":return g.GraphIndex(p).search(body.get("filter",""),body.get("limit",100),body.get("offset",0),body.get("internal",False))
            if action=="trace_path":return g.GraphIndex(p).path(body["signal"],body.get("direction","upstream"),body.get("depth",8),body.get("limit",100))
            if action=="suggest":return g.suggestions(p,body["destination"],body.get("limit",30))
            draft=Project(p.path,body["project"]) if "project" in body else p
            return g.connection(draft,body["source"],body["destination"])
        if action=="layout_draft":
            from .agent_graph import layout
            data=body["project"]
            if data.get("revision")!=p.data.get("revision"):raise ValidationError("Project changed on disk; reload")
            return layout(Project(p.path,data)).data
        if action=="apply":
            from .agent_edit import apply
            definition=body["definition"]
            if not self.trust and body.get("trust") is not True and any(isinstance(o,dict) and o.get("op") in ("import","attach") for o in definition.get("operations",[])):
                raise ValidationError("Session file imports require explicit trust")
            result=apply(self.path,definition,base=p.root,dry_run=body.get("dry_run",False),draft=body.get("draft",False),policy=body.get("policy"),full=body.get("full",False))
            if result["applied"]:self._sync(Project.load(self.path))
            return result
        if action=="batch":
            actions=body["actions"]
            if not isinstance(actions,list) or not 1<=len(actions)<=64:raise ValidationError("Expected 1..64 session actions")
            results=[]
            for index,entry in enumerate(actions):
                name=entry["action"]
                if name=="batch":raise ValidationError("Nested batch unsupported")
                args=dict(entry.get("args",{}))
                if body.get("trust") is True:args.setdefault("trust",True)
                try:results.append(self.dispatch(name,args))
                except ValidationError as e:
                    e.diagnostics=[{"code":"SESSION_ACTION_FAILED","index":index,"message":str(e)}];raise
            return {"results":results,"completed":len(results)}
        if action=="measure" and body.get("last_capture"):
            from .measurement import evaluate
            return session_analysis(p,self.sim,evaluate(body["definition"],self.trace))
        if action=="group":
            if body.get("revision")!=p.data.get("revision"):raise ValidationError("Project changed on disk; reload")
            p.group(body["id"],body["members"]).save();self._sync(p);return p.data
        if action=="component_read":
            path=safe_source(p.root,body["source"])
            if not path.is_relative_to((p.root/"components").resolve()) or path.suffix!=".json":raise ValidationError("Select a component definition")
            raw=path.read_bytes()
            return {"definition":json.loads(raw),"hash":hashlib.sha256(raw).hexdigest(),"revision":p.data["revision"]}
        if action=="component_save":
            path=safe_source(p.root,body["source"])
            if not path.is_relative_to((p.root/"components").resolve()) or path.suffix!=".json":raise ValidationError("Select a component definition")
            if body.get("revision")!=p.data["revision"] or body.get("hash")!=hashlib.sha256(path.read_bytes()).hexdigest():
                raise ValidationError("Component or project changed on disk; reload")
            d=body["definition"]
            if d.get("schema")!=1 or not isinstance(d.get("nodes"),list) or not isinstance(d.get("connections"),list) or not isinstance(d.get("ports"),dict):raise ValidationError("Malformed component draft")
            raw=(json.dumps(d,indent=2,allow_nan=False)+"\n").encode()
            fd,tmp=tempfile.mkstemp(dir=path.parent,prefix=".jem-component-")
            try:
                with os.fdopen(fd,"wb") as f:f.write(raw)
                os.replace(tmp,path)
            finally:
                if os.path.exists(tmp):os.unlink(tmp)
            p.save();self._sync(p);return {"hash":hashlib.sha256(raw).hexdigest(),"revision":p.data["revision"]}
        if action=="save" or (action=="check" and "project" in body):
            data=body["project"]
            if data.get("revision")!=p.data.get("revision"): raise ValidationError("Project changed on disk; reload before saving")
            # Incomplete graphs are valid drafts; basic shape must still be valid.
            if data.get("schema")!=1 or not isinstance(data.get("nodes"),list) or not isinstance(data.get("connections"),list) or not isinstance(data.get("devices"),dict):
                raise ValidationError("Invalid project document")
            p=Project(self.path,data)
            if action=="check":return p.check()
            p.save(); self._sync(p); return p.data
        if action in ("source_read","source_write"):
            node=next((n for n in p.data["nodes"] if n["id"]==body.get("node")),None)
            if node is None:raise ValidationError("Unknown node")
            path=safe_source(p.root,node["params"].get("source"))
            if path.suffix.lower() not in (".c",".v",".py",".h",".json",".csv"):raise ValidationError("Unsupported source extension")
            original=path.read_bytes()
            if len(original)>1_000_000:raise ValidationError("Source exceeds editor size limit")
            digest=hashlib.sha256(original).hexdigest()
            if action=="source_read":return {"source":path.relative_to(p.root).as_posix(),"text":original.decode("utf-8"),"hash":digest,"revision":p.data["revision"]}
            if body.get("revision")!=p.data["revision"] or body.get("hash")!=digest:
                raise ValidationError("Project or source changed on disk; reload instead of overwriting")
            replacement=body["text"].encode("utf-8")
            if len(replacement)>1_000_000:raise ValidationError("Source exceeds editor size limit")
            fd,tmp=tempfile.mkstemp(dir=path.parent,prefix=".jem-source-")
            try:
                with os.fdopen(fd,"wb") as f:f.write(replacement)
                os.replace(tmp,path)
            finally:
                if os.path.exists(tmp):os.unlink(tmp)
            p.save();self._sync(p);return {"project":p.data,"hash":hashlib.sha256(replacement).hexdigest()}
        if action=="check": return p.check()
        if action=="reset":
            self.close(); self.stale_reason=None; return {"time_ps":0,"values":{}}
        if action in ("record_start","record_save","checkpoint_save","checkpoint_restore","run_manifest"):
            from .repro import write,manifest
            from .project import INDEX
            from .agent_graph import executable_identity
            name=body.get("name","")
            if action!="record_start" and (not isinstance(name,str) or not INDEX.fullmatch(name)):
                raise ValidationError("Run artifact requires a simple name")
            root=p.root/"runs"
            if not root.resolve().is_relative_to(p.root.resolve()):raise ValidationError("Run files must remain within project")
            path=root/(name+".json")
            if path.is_symlink():raise ValidationError("Run artifact symlinks not supported")
            if action in ("record_start","checkpoint_restore"):
                if action=="record_start" and self.sim is not None and not body.get("reset"):
                    raise ValidationError("Recording starts at time zero; pass reset=true to replace the current run")
                fresh=p.build(trust=self.trust or body.get("trust") is True,record=action=="record_start")
                try:result=fresh.restore_checkpoint(path) if action=="checkpoint_restore" else {"recording":True,"time_ps":0}
                except BaseException:fresh.close();raise
                exec_info=executable_identity(p)
                self.close();self.sim=fresh;self.revision=p.data["revision"]
                self.exec_id=exec_info["executable_identity"];self.exec_files=exec_info["executable_files"]
                self.stale_reason=None;return result
            _,_,stale_reason=self._sync(p)
            if not self.sim:raise ValidationError(stale_reason or "No current simulation for artifact")
            if action=="record_save":return self.sim.save_record(path)
            if action=="checkpoint_save":return self.sim.save_checkpoint(path)
            return write(path,"manifest",manifest(self.sim))

        from .tracefile import SESSION_ACTIONS,session_read,session_stream
        if action in SESSION_ACTIONS:return session_read(p,action,body)
        if action in ("run","step","set","registers","transact","capture","spectrum","plot_run","state","peek","measure","until","state_inspect","history","stream"):
            rev=p.data["revision"]
            new_exec_id,exec_info,stale_reason=self._sync(p)
            if not self.sim:
                self.sim=p.build(trust=self.trust or body.get("trust") is True)
                self.revision=rev;self.exec_id=new_exec_id;self.exec_files=exec_info["executable_files"]
            rebuilt_reason=stale_reason or self.stale_reason
            if rebuilt_reason:self.stale_reason=None
            assert self.sim
            res=self._run_sim_action(p,action,body)
            if rebuilt_reason and isinstance(res,dict):res["invalidated_previous_session"]=rebuilt_reason
            return res
        raise ValidationError("Unknown action")
    def _run_sim_action(self,p,action,body):
        from .tracefile import session_stream
        if action=="stream":
            self.trace=[];return session_stream(p,self.sim,body)
        if action=="until":
            self.trace=[]
            return self.sim.until(body["condition"],body["duration"],watch=body.get("watch",[]),history=body.get("history",100),max_events=min(body.get("max_events",100000),1000000))
        if action=="state_inspect":return self.sim.inspect_state(body["signal"],body.get("offset",0),body.get("limit",32))
        if action=="history":
            return self.sim.transaction_history(body.get("limit",100),body.get("offset",0),body.get("issuer"),body.get("bus"))
        if action=="peek":return {"time_ps":self.sim.time_ps,"values":{n:self.sim.peek(n) for n in body["signals"]}}
        if action=="state":return self.sim.state() if not body.get("compact") else {"time_ps":self.sim.time_ps,"execution":self.sim.last_run,"build":self.sim.build_report}
        if action=="measure":
            from .measurement import acquire
            self.trace,result=acquire(self.sim,body["definition"],duration=body.get("duration"),sample_period=body.get("sample_period"),max_events=min(body.get("max_events",100000),1000000))
            result["execution"]=self.sim.last_run
            return session_analysis(p,self.sim,result)
        if action=="plot_run":
            from .analysis import acquire
            try:
                self.trace,result=acquire(self.sim,body["definition"],body.get("duration"),body.get("sample_period"),min(body.get("max_events",20000),1000000))
            except ValidationError as e:
                if hasattr(e,"acquired_trace"):
                    self.trace=e.acquired_trace
                    e.details["capture_preserved"]=True
                    e.final=self.sim.state()
                raise
            return {"plot":session_analysis(p,self.sim,result),"final":self.sim.state(),"execution":self.sim.last_run}
        if action=="capture":
            result=self.sim.capture(body.get("duration","1us"),body.get("probes",[]),body["trigger"],body.get("threshold",0.5),body.get("edge","rising"),body.get("pre",128),body.get("post",128),min(body.get("max_events",20000),1000000))
            self.trace=result["trace"]
            return {**result,"final":self.sim.state()}
        if action=="spectrum":
            from .instrument import sample_spectrum
            period=body.get("period","10ns")
            return {"bins":sample_spectrum(self.sim,body["signal"],period,body.get("count",1024),min(body.get("max_events",20000),1000000)),"final":self.sim.state()}
        if action=="registers":return {"registers":self.sim.registers(),"transactions":self.sim.transactions(),"final":self.sim.state()}
        if action=="transact":
            result=self.sim.transact(body["bus"],body["op"],body["address"],body.get("value",0))
            return {"result":result,"registers":self.sim.registers(),"final":self.sim.state()}
        if action=="step": return {"final":self.sim.step(body["clock"],body.get("edges",1),engine=body.get("engine","auto"),profile_native=body.get("profile_native",False)),"execution":self.sim.last_run}
        if action=="set":
            self.sim.set(body["id"],body["value"]); return {"final":self.sim.state()}
        trace=self.sim.run(body.get("duration","100ns"),body.get("probes"),max_events=min(body.get("max_events",20000),1000000),sample_period=body.get("sample_period"),trace=not body.get("no_trace",False),profile=body.get("profile_callbacks",False),profile_native=body.get("profile_native",False),engine=body.get("engine","auto"))
        self.trace=trace
        if body.get("compact"):return {"samples":len(trace),"time_ps":self.sim.time_ps,"execution":self.sim.last_run,"build":self.sim.build_report}
        return {"trace":trace,"final":self.sim.state(),"execution":self.sim.last_run}
def serve(path,port=8765,*,trust=False,open_browser=False):
    workspace=Workspace(path,trust=trust)
    # Fail before binding if the document is missing or malformed.
    Project.load(path)
    token=secrets.token_urlsafe(32)
    class Handler(BaseHTTPRequestHandler):
        def local(self):
            return self.headers.get("Host") in {f"127.0.0.1:{self.server.server_port}",f"localhost:{self.server.server_port}"}
        def reply(self,obj,status=200,mime="application/json"):
            data=json.dumps(obj if self.headers.get("X-Jem-Client")=="cli" else browser_safe(obj),allow_nan=False).encode() if mime=="application/json" else obj
            self.send_response(status); self.send_header("Content-Type",mime)
            self.send_header("Content-Length",str(len(data)))
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("Content-Security-Policy","default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'")
            self.end_headers(); self.wfile.write(data)
        def do_GET(self):
            if not self.local(): return self.reply({"ok":False,"error":"Invalid host"},403)
            try:
                if self.path=="/":
                    return self.reply((ASSETS/"index.html").read_text().replace("__TOKEN__",token).encode(),mime="text/html; charset=utf-8")
                if self.path in ("/app.js","/style.css"):
                    return self.reply((ASSETS/self.path[1:]).read_bytes(),mime="application/javascript" if self.path.endswith(".js") else "text/css")
                if self.path=="/api/project":
                    p=Project.load(workspace.path)
                    _,_,stale_reason=workspace._sync(p)
                    return self.reply({"ok":True,"result":{"project":p.data,"catalog":catalog_info(),"profiles":PROFILES,
                       "components":subsystem_catalog(p.root),"interfaces":interfaces(p.data["nodes"],p.root),"targets":target_catalog(p.root),
                       "current":workspace.sim.state() if workspace.sim else None,
                       "stale_reason":stale_reason or workspace.stale_reason}})
                self.reply({"ok":False,"error":"Not found"},404)
            except Exception as e: self.reply({"ok":False,"error":str(e)},400)
        def do_POST(self):
            if not self.local() or self.headers.get("X-Jem-Token")!=token or self.headers.get("Origin")!=f"http://{self.headers.get('Host')}":
                return self.reply({"ok":False,"error":"Invalid session"},403)
            try:
                if not self.path.startswith("/api/"): raise ValidationError("Unknown endpoint")
                n=int(self.headers.get("Content-Length","0"))
                if not 0<n<=2_000_000: raise ValidationError("Invalid request size")
                body=json.loads(self.rfile.read(n))
                result=workspace.dispatch(self.path[5:],body)
                self.reply({"ok":True,"result":result})
            except Exception as e:
                error={"ok":False,"error":str(e)}
                if hasattr(e,"diagnostics"):error["diagnostics"]=e.diagnostics
                if hasattr(e,"code"):error["code"]=e.code
                if hasattr(e,"category"):error["category"]=e.category
                if hasattr(e,"details"):error["execution"]=e.details
                if hasattr(e,"final"):error["final"]=e.final
                self.reply(error,400)
    try: server=HTTPServer(("127.0.0.1",port),Handler)
    except OSError as e: raise ValidationError(f"Cannot start web server on 127.0.0.1:{port}: {e}") from e
    url=f"http://127.0.0.1:{server.server_port}"
    print(f"J-Emulator: {url}",flush=True)
    if open_browser:
        import webbrowser
        try: webbrowser.open(url)
        except Exception: pass
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: workspace.close(); server.server_close()
