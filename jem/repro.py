"""Portable run identities, trusted checkpoints and bounded callback transcripts."""
import base64
import ctypes as ct
from collections import deque
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import platform
import sys
import tempfile
from .project import ValidationError, MAX_TIME, PLUGINS
from .mmio import Request

MAX_BYTES=64*1024*1024
MAX_WORDS=MAX_BYTES//8
MAX_RECORDS=200_000

def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False)

def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()

def trace_identity(project):
    """Compute the capture identity without compiling or executing project code."""
    from .agent_graph import fingerprint
    from . import __version__
    root=Path(__file__).parent
    sources={p.relative_to(root).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
             for p in sorted(root.rglob("*")) if p.is_file() and p.suffix in (".py",".c",".h")}
    return {"version":__version__,"project":fingerprint(project),"engine_sha256":digest(sources)}

def identity(project,policy=None):
    from .build import command, compiler_identity
    return {"schema":1,**trace_identity(project),"policy":policy or project.data.get("policy","advisory"),
            "host":{"machine":platform.machine(),"system":platform.system(),"python":platform.python_version(),
                    "byteorder":sys.byteorder,"cc":" ".join(command()),"compiler_sha256":compiler_identity()},
            "time_unit":"ps","real_format":"binary64"}

def _executable_scope(ident):
    if not isinstance(ident,dict):return ident
    proj=ident.get("project")
    if isinstance(proj,dict) and "executable_identity" in proj:
        proj={"executable_identity":proj["executable_identity"],
              "executable_sha256":proj.get("executable_sha256"),
              "executable_files":proj.get("executable_files")}
    return {**ident,"project":proj}

def require_identity(expected,actual):
    if _executable_scope(expected)!=_executable_scope(actual):raise ValidationError("Run identity mismatch: project, source, policy, engine or host changed")

def write(path,kind,payload):
    path=Path(path)
    # Integrity check catches corruption; it is not a signature or trust boundary.
    doc={"schema":1,"kind":kind,"payload":payload,"sha256":digest(payload)}
    raw=canonical(doc).encode()+b"\n"
    if len(raw)>MAX_BYTES:raise ValidationError("Run artifact exceeds 64 MiB")
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(dir=path.parent,prefix=".jem-run-")
    try:
        with os.fdopen(fd,"wb") as f:f.write(raw)
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    return {"path":str(path.resolve()),"kind":kind,"bytes":len(raw),"sha256":doc["sha256"]}

def read(path,kind):
    path=Path(path)
    if path.stat().st_size>MAX_BYTES:raise ValidationError("Run artifact exceeds 64 MiB")
    doc=json.loads(path.read_text())
    if not isinstance(doc,dict) or doc.get("schema")!=1 or doc.get("kind")!=kind or digest(doc.get("payload"))!=doc.get("sha256"):
        raise ValidationError("Run artifact schema, kind or integrity mismatch")
    return doc["payload"]

def kernel_words(sim):
    n=sim.lib.jem_checkpoint_words(sim.handle)
    if not 0<n<=MAX_WORDS:raise ValidationError("Native state too large for checkpoint")
    buf=(ct.c_uint64*n)()
    if sim.lib.jem_checkpoint(sim.handle,buf,n,0):raise ValidationError("Kernel is not at a valid checkpoint boundary")
    return buf

def kernel_digest(sim):
    return hashlib.sha256(bytes(kernel_words(sim))).hexdigest()

def bus_state(sim):
    return {"queue":{k:[asdict(x) for x in q] for k,q in sim.bus.queue.items()},
            "log":sim.bus.log,"dropped":sim.bus.dropped}

def state_digest(sim):
    return digest({"kernel":kernel_digest(sim),"tasks":sim.tasks,"bus":bus_state(sim)})

class Journal:
    """Capture effective callback exchanges and successful public operations.
    Replaying exchanges never executes the recorded imported model.
    """
    def __init__(self,record=None):
        self.replay=record is not None
        self.calls=[] if record is None else record["callbacks"]
        self.actions=[] if record is None else record["actions"]
        self.cursor=0;self.bytes=0;self.invalid=False
        if not isinstance(self.calls,list) or not isinstance(self.actions,list) or len(self.calls)+len(self.actions)>MAX_RECORDS:
            raise ValidationError("Invalid or oversized transcript")
    def append(self,where,entry):
        size=len(canonical(entry))
        if len(self.calls)+len(self.actions)>=MAX_RECORDS or self.bytes+size>MAX_BYTES//2:
            self.invalid=True
            raise ValidationError("Recording limit reached; shorten run or disable recording")
        where.append(entry);self.bytes+=size
    def exchange(self,node,request,call):
        if self.replay:
            if self.cursor>=len(self.calls):raise ValidationError(f"{node}: replay callback transcript exhausted")
            row=self.calls[self.cursor]
            if row["node"]!=node or canonical(row["request"])!=canonical(request):
                raise ValidationError(f"{node}: replay callback mismatch at exchange {self.cursor}")
            self.cursor+=1
            return row["response"]
        response=call()
        self.append(self.calls,{"node":node,"request":request,"response":response})
        self.cursor+=1
        return response
    def action(self,name,args,kwargs,sim,result):
        if not self.replay:
            self.append(self.actions,{"action":name,"args":args,"kwargs":kwargs,"time_ps":sim.time_ps,"callback_end":self.cursor,"result_sha256":result_digest(result)})

def result_digest(result):
    # Host timing is not part of deterministic results.
    if isinstance(result,dict):result={k:v for k,v in result.items() if k!="execution"}
    return digest(result)

def operation(f):
    """Log public mutations; do not log nested calls or failed operations."""
    def call(self,*args,**kwargs):
        j=self.journal
        if j is None or j.replay or self._recording_action:return f(self,*args,**kwargs)
        self._recording_action=True
        try:
            result=f(self,*args,**kwargs)
            j.action(f.__name__,args,kwargs,self,result)
            return result
        except BaseException:
            j.invalid=True
            raise
        finally:self._recording_action=False
    return call

def snapshot(sim):
    sim._check()
    if sim._issued or any(r.issuer=="__host__" for q in sim.bus.queue.values() for r in q):raise ValidationError("Checkpoint requires a settled event boundary")
    if sim.journal is not None:
        raise ValidationError("Checkpoint recording/replay sessions separately; current transcript cursor is not a live peer snapshot")
    unsupported=[n["id"] for n in sim.nodes if n["kind"] in PLUGINS|{"tcp_component","tcp_processor"} and n["id"] not in sim.state_hooks]
    if unsupported:raise ValidationError("Checkpoint unavailable for model(s) without explicit state contract: "+", ".join(unsupported))
    buf=kernel_words(sim)
    return {"identity":sim.identity,"time_ps":sim.time_ps,"kernel":base64.b64encode(bytes(buf)).decode(),
            "tasks":sim.tasks,"bus":bus_state(sim),"models":{k:save() for k,(save,_) in sim.state_hooks.items()}}

def restore(sim,doc):
    require_identity(sim.identity,doc["identity"])
    if sim.journal is not None:raise ValidationError("Restore requires a normal, non-recording simulation")
    if set(doc["models"])!=set(sim.state_hooks) or any(n["kind"] in PLUGINS|{"tcp_component","tcp_processor"} and n["id"] not in sim.state_hooks for n in sim.nodes):
        raise ValidationError("Checkpoint model state contract mismatch")
    if set(doc["tasks"])!=set(sim.tasks) or set(doc["bus"]["queue"])!=set(sim.bus.queue):
        raise ValidationError("Checkpoint task/bus shape mismatch")
    raw=base64.b64decode(doc["kernel"],validate=True);n=sim.lib.jem_checkpoint_words(sim.handle)
    if not 0<n<=MAX_WORDS or len(raw)!=n*8:raise ValidationError("Checkpoint kernel size mismatch")
    buf=(ct.c_uint64*n).from_buffer_copy(raw)
    if buf[0]!=doc["time_ps"] or not 0<=buf[0]<=MAX_TIME:raise ValidationError("Checkpoint timestamp mismatch")
    queues={}
    for k,rows in doc["bus"]["queue"].items():
        q=deque(Request(**r) for r in rows)
        last=buf[0]
        for r in q:
            if r.bus!=k or r.issuer not in sim.tasks or r.op not in ("read","write") or not last<r.ready_ps<=MAX_TIME:
                raise ValidationError("Checkpoint pending transaction mismatch")
            last=r.ready_ps
        queues[k]=q
    # Hooks can execute model code. Restore in a fresh instance when using a session.
    if sim.lib.jem_checkpoint(sim.handle,buf,n,1):raise ValidationError("Invalid native checkpoint state")
    for k,task in sim.tasks.items():task.update(doc["tasks"][k])
    sim.bus.queue=queues;sim.bus.log=list(doc["bus"]["log"]);sim.bus.dropped=doc["bus"]["dropped"]
    for k,(_,load) in sim.state_hooks.items():load(doc["models"][k])
    sim.last_run=None;sim._check()
    return {"time_ps":sim.time_ps,"state_sha256":state_digest(sim),"restored":True}

def save_checkpoint(sim,path):
    doc=snapshot(sim)
    return {**write(path,"checkpoint",doc),"time_ps":sim.time_ps,"models":sorted(doc["models"]),"state_sha256":state_digest(sim)}

def save_record(sim,path):
    j=sim.journal
    if j is None or j.replay or j.invalid:raise ValidationError("No complete recording; start a fresh recording session")
    payload={"identity":sim.identity,"actions":j.actions,"callbacks":j.calls,"time_ps":sim.time_ps,"state_sha256":state_digest(sim)}
    return {**write(path,"record",payload),"time_ps":sim.time_ps,"actions":len(j.actions),"callbacks":len(j.calls),"state_sha256":payload["state_sha256"]}

def replay(project,doc,trust=False):
    require_identity(identity(project,doc["identity"]["policy"]),doc["identity"])
    with project.build(doc["identity"]["policy"],trust=trust,replay=doc) as sim:
        for i,row in enumerate(doc["actions"]):
            if row["action"] not in ("run","step","set","transact","until","capture"):raise ValidationError("Unknown recorded action")
            result=getattr(sim,row["action"])(*row["args"],**row["kwargs"])
            if sim.time_ps!=row["time_ps"] or sim.journal.cursor!=row["callback_end"] or result_digest(result)!=row["result_sha256"]:
                raise ValidationError(f"Replay diverged at action {i}")
        actual=state_digest(sim)
        passed=(sim.time_ps==doc["time_ps"] and sim.journal.cursor==len(doc["callbacks"]) and actual==doc["state_sha256"])
        return {"passed":passed,"time_ps":sim.time_ps,"actions":len(doc["actions"]),"callbacks":sim.journal.cursor,
                "expected_sha256":doc["state_sha256"],"state_sha256":actual,"mode":"recorded callback responses; no live peer execution"}

def manifest(sim,configuration=None):
    return {"identity":sim.identity,"configuration":configuration or {},
            "clocks":sim.report["clocks"],"solvers":sim.report["solvers"],
            "initial_conditions":{n["id"]:n["initial"] for n in sim.nodes},
            "seed_parameters":{n["id"]:{k:v for k,v in n["params"].items() if "seed" in k} for n in sim.nodes if any("seed" in k for k in n["params"])},
            "time_ps":sim.time_ps,"execution":sim.last_run,"build":sim.build_report,"state_sha256":state_digest(sim),
            "transactions":{"count":len(sim.bus.log),"dropped":sim.bus.dropped},
            "scope":"authored sources, configured initial conditions/seeds, execution and native/task/bus state; not hidden model globals or external dependencies"}
