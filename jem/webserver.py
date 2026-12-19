"""Local, optional browser interface. No dependencies outside the stdlib."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import secrets
import hashlib
import os
import tempfile
from . import __version__
from .project import Project, ValidationError, CATALOG, PROFILES, manifest_path, safe_source, catalog_info, subsystem_catalog
from .sim import Simulation
from .targets import catalog as target_catalog
from .signals import describe_interfaces as interfaces
from .tracefile import session_analysis

ASSETS=Path(__file__).with_name("web")
TEXT_EXTS={".v",".c",".h",".py",".json",".csv",".md",".txt"}
AUTHORED_ROOTS=("src","components","targets","experiments","layouts")

def _infer_root(path):
    p=path.resolve()
    if p.name!="project.json":return p.parent
    proj=p.parent; parent=proj.parent
    if parent.name in ("workspace","examples") and parent.parent!=parent:
        return parent.parent
    if (parent/"examples").is_dir() or (parent/"workspace").is_dir():
        return parent
    return proj

def _write_atomic(path,data,prefix=".jem-file-"):
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(dir=path.parent,prefix=prefix)
    try:
        with os.fdopen(fd,"wb") as f:f.write(data)
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

def browser_safe(value):
    # Preserve bit-vector values past the JavaScript exact integer range.
    if type(value)==int and abs(value)>2**53-1:return str(value)
    if isinstance(value,dict):return {k:browser_safe(v) for k,v in value.items()}
    if isinstance(value,(tuple,list)):return [browser_safe(v) for v in value]
    return value

class Workspace:
    def __init__(self,path,trust=False,root=None):
        self.trust=trust
        self.path=manifest_path(path)
        self.root=Path(root).resolve() if root is not None else _infer_root(self.path)
        if not self.path.resolve().is_relative_to(self.root):
            self.root=self.path.parent.resolve()
        self.sim=None
        self.revision=None
        self.exec_id=None
        self.exec_files=None
        self.stale_reason=None
        self.trace=[]
    def is_readonly(self,path=None):
        target=(path or self.path).resolve()
        examples=(self.root/"examples").resolve()
        return examples.is_dir() and target.is_relative_to(examples)
    def require_writable(self):
        if self.is_readonly():
            err=ValidationError("Example projects are read-only; clone to workspace/ to edit")
            err.code="READ_ONLY_PROJECT"
            err.category="rejected"
            raise err
    def project_rel(self,path=None):
        target=(path or self.path).resolve()
        folder=target.parent if target.name=="project.json" else target
        try:return folder.relative_to(self.root).as_posix() or "."
        except ValueError:return folder.name
    def _resolve_project(self,rel):
        if not isinstance(rel,str) or not rel or Path(rel).is_absolute() or ".." in Path(rel).parts:
            raise ValidationError("Invalid project path")
        cand=(self.root/rel).resolve()
        if not cand.is_relative_to(self.root):raise ValidationError("Project path escapes workspace root")
        target=manifest_path(cand)
        if target.is_symlink() or not target.is_file() or not target.resolve().is_relative_to(self.root):
            raise ValidationError(f"Project not found: {rel}")
        return target
    def list_projects(self):
        found={}; cur=self.path.resolve()
        def add(manifest,group):
            if manifest.is_symlink() or not manifest.is_file():return
            res=manifest.resolve()
            if not res.is_relative_to(self.root):return
            rel=self.project_rel(res)
            if rel in found:return
            try:name=json.loads(res.read_text(encoding="utf-8")).get("name") or res.parent.name
            except (ValueError,OSError):name=res.parent.name
            found[rel]={"path":rel,"name":name,"group":group,"read_only":self.is_readonly(res),"active":res==cur}
        for group in ("workspace","examples"):
            base=self.root/group
            if not base.is_dir() or base.is_symlink():continue
            for child in sorted(base.iterdir()):
                if child.is_symlink() or not child.is_dir() or child.name.startswith("."):continue
                m=child/"project.json"
                if m.is_file():add(m,group)
        if cur.is_file():
            cur_group="examples" if self.is_readonly(cur) else "workspace" if cur.is_relative_to((self.root/"workspace").resolve()) else "current"
            add(cur,cur_group)
        order={"workspace":0,"current":1,"examples":2}
        items=sorted(found.values(),key=lambda x:(order.get(x["group"],9),x["path"]))
        return {"root":str(self.root),"current":self.project_rel(cur),"current_read_only":self.is_readonly(cur),"projects":items}
    def list_files(self,p):
        root=p.root.resolve(); ro=self.is_readonly(p.path); items=[]
        def push(fp,folder):
            if not fp.is_file() or fp.is_symlink():return
            res=fp.resolve()
            if not res.is_relative_to(root):return
            rel=res.relative_to(root)
            if any(part in ("__pycache__","runs","build",".git",".jem-build") for part in rel.parts):return
            if fp.suffix.lower() not in TEXT_EXTS:return
            items.append({"path":rel.as_posix(),"folder":folder,"size":fp.stat().st_size,"editable":not ro})
        push(p.path,"root")
        for folder in AUTHORED_ROOTS:
            base=root/folder
            if base.is_dir() and not base.is_symlink():
                for fp in sorted(base.rglob("*")):push(fp,folder)
        return {"project":self.project_rel(p.path),"read_only":ro,"files":items}
    def _unique_clone_name(self,base_name):
        from .project import INDEX
        stem="".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in base_name).strip("_-") or "project"
        if not stem[0].isalpha() and stem[0]!="_":stem="p_"+stem
        ws=self.root/"workspace"
        for suffix in ("","_copy",*(f"_copy_{i}" for i in range(2,100))):
            cand=stem+suffix
            if INDEX.fullmatch(cand) and not (ws/cand).exists():return cand
        raise ValidationError("Unable to pick a unique clone name")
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
        if action=="project_list":return self.list_projects()
        if action=="project_switch":
            target=self._resolve_project(body.get("path"))
            Project.load(target)
            self.close(); self.stale_reason=None; self.path=target
            return {"project":self.project_rel(target),"read_only":self.is_readonly(target),"projects":self.list_projects()["projects"]}
        if action=="project_new":
            from .project import INDEX
            from .cli import demo
            name=body.get("name","")
            if not isinstance(name,str) or not INDEX.fullmatch(name):raise ValidationError("Project name must start with a letter/underscore and use letters, digits, _ or -")
            profile=body.get("profile","small")
            template=body.get("template","demo")
            if template not in ("demo","blank"):raise ValidationError("Template must be 'demo' or 'blank'")
            dest=self.root/"workspace"/name
            if not dest.resolve().is_relative_to(self.root) or dest.exists():raise ValidationError(f"Workspace project already exists: {name}")
            proj=demo(dest,profile) if template=="demo" else Project.new(dest,profile)
            proj.save()
            self.close(); self.stale_reason=None; self.path=proj.path
            return {"project":self.project_rel(proj.path),"read_only":False,"projects":self.list_projects()["projects"]}
        if action=="project_clone":
            from .project import INDEX
            src_rel=body.get("source")
            src_path=self._resolve_project(src_rel) if src_rel else self.path
            src_proj=Project.load(src_path)
            name=body.get("name")
            if name is None or name=="":name=self._unique_clone_name(src_proj.data.get("name") or src_proj.root.name)
            elif not isinstance(name,str) or not INDEX.fullmatch(name):raise ValidationError("Clone name must start with a letter/underscore and use letters, digits, _ or -")
            dest=self.root/"workspace"/name
            if not dest.resolve().is_relative_to(self.root) or dest.exists():raise ValidationError(f"Workspace project already exists: {name}")
            cloned=src_proj.clone(dest)
            self.close(); self.stale_reason=None; self.path=cloned.path
            return {"project":self.project_rel(cloned.path),"read_only":False,"cloned_from":self.project_rel(src_path),"projects":self.list_projects()["projects"]}
        p=Project.load(self.path)
        if action=="file_list":return self.list_files(p)
        if action in ("file_read","file_write","file_create"):
            rel=body.get("path","")
            if not isinstance(rel,str) or not rel or Path(rel).is_absolute() or ".." in Path(rel).parts:
                raise ValidationError("Invalid file path")
            if action=="file_create":
                self.require_writable()
                parts=Path(rel).parts
                if not parts or parts[0] not in AUTHORED_ROOTS:
                    raise ValidationError("New files must live under src, components, targets, experiments or layouts")
                ext=Path(rel).suffix.lower()
                if ext not in TEXT_EXTS:raise ValidationError("Unsupported file extension")
                out=(p.root/rel).resolve()
                if not out.is_relative_to(p.root.resolve()) or out.exists() or out.is_symlink():
                    raise ValidationError(f"File already exists or escapes project: {rel}")
                text=body.get("text","")
                if not isinstance(text,str):raise ValidationError("File text must be a string")
                raw=text.encode("utf-8")
                if len(raw)>1_000_000:raise ValidationError("File exceeds editor size limit")
                if ext==".json":
                    try:json.loads(text)
                    except ValueError as e:raise ValidationError(f"Invalid JSON: {e}") from None
                out.parent.mkdir(parents=True,exist_ok=True)
                with out.open("xb") as f:f.write(raw)
                p.save(); self._sync(p)
                return {"path":out.relative_to(p.root.resolve()).as_posix(),"hash":hashlib.sha256(raw).hexdigest(),"revision":p.data["revision"]}
            path=safe_source(p.root,rel)
            if path.suffix.lower() not in TEXT_EXTS:raise ValidationError("Unsupported file extension")
            if path.is_symlink():raise ValidationError("Symlinks are not supported")
            original=path.read_bytes()
            if len(original)>1_000_000:raise ValidationError("File exceeds editor size limit")
            digest=hashlib.sha256(original).hexdigest()
            norm=path.resolve().relative_to(p.root.resolve()).as_posix()
            if action=="file_read":
                return {"path":norm,"text":original.decode("utf-8"),"hash":digest,"revision":p.data["revision"],"read_only":self.is_readonly(p.path)}
            self.require_writable()
            if body.get("revision")!=p.data["revision"] or body.get("hash")!=digest:
                raise ValidationError("Project or file changed on disk; reload instead of overwriting")
            text=body.get("text")
            if not isinstance(text,str):raise ValidationError("File text must be a string")
            replacement=text.encode("utf-8")
            if len(replacement)>1_000_000:raise ValidationError("File exceeds editor size limit")
            if path.suffix.lower()==".json":
                try:parsed=json.loads(text)
                except ValueError as e:raise ValidationError(f"Invalid JSON: {e}") from None
                if path.resolve()==p.path.resolve():
                    if not isinstance(parsed,dict) or parsed.get("schema")!=1 or not isinstance(parsed.get("nodes"),list) or not isinstance(parsed.get("connections"),list) or not isinstance(parsed.get("devices"),dict):
                        raise ValidationError("Invalid project.json document")
                    parsed["revision"]=p.data["revision"]
                    p=Project(self.path,parsed); p.save()
                    _,_,stale=self._sync(p)
                    return {"path":norm,"hash":hashlib.sha256(self.path.read_bytes()).hexdigest(),"revision":p.data["revision"],"project":p.data,"stale_reason":stale or self.stale_reason}
            _write_atomic(path,replacement,".jem-file-")
            p.save()
            _,_,stale=self._sync(p)
            return {"path":norm,"hash":hashlib.sha256(replacement).hexdigest(),"revision":p.data["revision"],"project":p.data,"stale_reason":stale or self.stale_reason}
        if action in ("plot_list","plot_read","plot_save"):
            from .project import INDEX
            root=p.root/"layouts"
            if not root.resolve().is_relative_to(p.root):raise ValidationError("Plot layouts must remain in project folder")
            if action=="plot_list":return sorted(x.stem for x in root.glob("*.json") if not x.is_symlink())
            name=body.get("name","")
            if not isinstance(name,str) or not INDEX.fullmatch(name):raise ValidationError("Invalid plot name")
            path=root/(name+".json")
            if path.is_symlink():raise ValidationError("Plot symlinks not supported")
            if action=="plot_read":return json.loads(path.read_text(encoding="utf-8"))
            self.require_writable()
            from .analysis import bindings
            config=body["definition"];bindings(config)
            root.mkdir(exist_ok=True)
            raw=json.dumps(config,indent=2,allow_nan=False)+"\n"
            if len(raw)>100000:raise ValidationError("Plot definition too large")
            _write_atomic(path,raw.encode(),".plot-")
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
            if not body.get("dry_run",False):self.require_writable()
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
            self.require_writable()
            if body.get("revision")!=p.data.get("revision"):raise ValidationError("Project changed on disk; reload")
            p.group(body["id"],body["members"]).save();self._sync(p);return p.data
        if action=="component_read":
            path=safe_source(p.root,body["source"])
            if not path.is_relative_to((p.root/"components").resolve()) or path.suffix!=".json":raise ValidationError("Select a component definition")
            raw=path.read_bytes()
            return {"definition":json.loads(raw),"hash":hashlib.sha256(raw).hexdigest(),"revision":p.data["revision"]}
        if action=="component_save":
            self.require_writable()
            path=safe_source(p.root,body["source"])
            if not path.is_relative_to((p.root/"components").resolve()) or path.suffix!=".json":raise ValidationError("Select a component definition")
            if body.get("revision")!=p.data["revision"] or body.get("hash")!=hashlib.sha256(path.read_bytes()).hexdigest():
                raise ValidationError("Component or project changed on disk; reload")
            d=body["definition"]
            if d.get("schema")!=1 or not isinstance(d.get("nodes"),list) or not isinstance(d.get("connections"),list) or not isinstance(d.get("ports"),dict):raise ValidationError("Malformed component draft")
            raw=(json.dumps(d,indent=2,allow_nan=False)+"\n").encode()
            _write_atomic(path,raw,".jem-component-")
            p.save();self._sync(p);return {"hash":hashlib.sha256(raw).hexdigest(),"revision":p.data["revision"]}
        if action=="save" or (action=="check" and "project" in body):
            if action=="save":self.require_writable()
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
            if action=="source_read":return {"source":path.relative_to(p.root).as_posix(),"text":original.decode("utf-8"),"hash":digest,"revision":p.data["revision"],"read_only":self.is_readonly(p.path)}
            self.require_writable()
            if body.get("revision")!=p.data["revision"] or body.get("hash")!=digest:
                raise ValidationError("Project or source changed on disk; reload instead of overwriting")
            replacement=body["text"].encode("utf-8")
            if len(replacement)>1_000_000:raise ValidationError("Source exceeds editor size limit")
            _write_atomic(path,replacement,".jem-source-")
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
def serve(path,port=8765,*,trust=False,open_browser=False,root=None):
    workspace=Workspace(path,trust=trust,root=root)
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
            route=self.path.split("?",1)[0]
            try:
                if route=="/":
                    html=(ASSETS/"index.html").read_text(encoding="utf-8").replace("__TOKEN__",token).replace("__VERSION__",__version__)
                    return self.reply(html.encode("utf-8"),mime="text/html; charset=utf-8")
                if route in ("/app.js","/style.css"):
                    return self.reply((ASSETS/route[1:]).read_bytes(),mime="application/javascript; charset=utf-8" if route.endswith(".js") else "text/css; charset=utf-8")
                if route=="/api/project":
                    p=Project.load(workspace.path)
                    _,_,stale_reason=workspace._sync(p)
                    return self.reply({"ok":True,"result":{"version":__version__,"project":p.data,"project_path":workspace.project_rel(p.path),
                       "read_only":workspace.is_readonly(p.path),"catalog":catalog_info(),"profiles":PROFILES,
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
