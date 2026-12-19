"""One local browser/CLI session, with optional explicitly trusted Python peers."""
import contextlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
from urllib.request import Request,urlopen,ProxyHandler,build_opener
from urllib.error import HTTPError

from .project import Project, ValidationError, INDEX, safe_source

def call(port,action,args):
    if type(port)!=int or not 1<=port<=65535 or not isinstance(action,str) or not INDEX.fullmatch(action) or not isinstance(args,dict):
        raise ValidationError("Invalid session request")
    base=f"http://127.0.0.1:{port}"
    opener=build_opener(ProxyHandler({}))
    try:
        with opener.open(base+"/",timeout=10) as response:html=response.read(1_000_000).decode()
        token=re.search(r'<meta name="jem-token" content="([A-Za-z0-9_-]+)">',html)
        if token is None:raise ValidationError("Not a J-Emulator session")
        req=Request(base+"/api/"+action,data=json.dumps(args,allow_nan=False).encode(),
                    headers={"Content-Type":"application/json","X-Jem-Token":token[1],"Origin":base,"X-Jem-Client":"cli"})
        try:
            with opener.open(req,timeout=120) as response:r=json.load(response)
        except HTTPError as e:
            with e:r=json.load(e)
        if not r.get("ok"):
            err=ValidationError(r.get("error","Session request failed"))
            if "diagnostics" in r:err.diagnostics=r["diagnostics"]
            if "code" in r:err.code=r["code"]
            if "category" in r:err.category=r["category"]
            if "execution" in r:err.details=r["execution"]
            raise err
        return r["result"]
    except OSError as e:raise ValidationError(f"Session at port {port}: {e}") from e

@contextlib.contextmanager
def peers(project,trust=False):
    manifest=project.root/"experiments"/"services.json"
    if not manifest.exists():
        yield [];return
    if not trust:raise ValidationError("Managed peer scripts require --trust")
    config=json.loads(safe_source(project.root,"experiments/services.json").read_text())
    entries=config.get("services",[])
    if config.get("schema",1)!=1 or not isinstance(entries,list) or len(entries)>16:raise ValidationError("Invalid services manifest")
    specs=[];seen=set()
    for s in entries:
        name=s["id"];path=safe_source(project.root,s["source"]);args=s.get("args",[]);ready=s.get("ready")
        timeout=s.get("timeout_seconds",10)
        if not INDEX.fullmatch(name) or name in seen or path.suffix!=".py" or not isinstance(args,list) or any(not isinstance(v,str) for v in args) or not isinstance(ready,str) or not ready or type(timeout) not in (int,float) or not 0<timeout<=60:
            raise ValidationError(f"Invalid managed service {name}")
        seen.add(name);specs.append((name,path,args,ready,timeout))
    processes=[];logs=project.root/"runs"/"services"
    if not logs.resolve().is_relative_to(project.root.resolve()):raise ValidationError("Service logs must remain within project")
    logs.mkdir(parents=True,exist_ok=True)
    env=os.environ.copy();env["PYTHONPATH"]=str(Path(__file__).resolve().parents[1])+os.pathsep+env.get("PYTHONPATH","")
    try:
        for name,path,args,ready,timeout in specs:
            log=logs/(name+".log")
            if log.is_symlink():raise ValidationError("Service log may not be a symlink")
            with log.open("wb") as f:
                proc=subprocess.Popen([sys.executable,"-u",str(path),*args],cwd=project.root,env=env,stdout=f,stderr=subprocess.STDOUT)
            processes.append(proc);end=time.monotonic()+timeout
            with log.open("rb") as f:
                buffer=b""
                while time.monotonic()<end:
                    buffer=(buffer+f.read(65536))[-65536:]
                    if ready.encode() in buffer and proc.poll() is None:break
                    if proc.poll() is not None:raise ValidationError(f"Service {name} exited; see {log}")
                    time.sleep(.025)
                else:raise ValidationError(f"Service {name} readiness timeout; see {log}")
        yield [p.pid for p in processes]
    finally:
        for proc in reversed(processes):
            if proc.poll() is None:proc.terminate()
        for proc in reversed(processes):
            try:proc.wait(timeout=3)
            except subprocess.TimeoutExpired:proc.kill();proc.wait()

def serve_managed(path,port,*,trust=False,open_browser=False):
    from .webserver import serve
    p=Project.load(path)
    def stop(*_):raise KeyboardInterrupt
    previous=signal.signal(signal.SIGTERM,stop)
    try:
        with peers(p,trust):serve(path,port,trust=trust,open_browser=open_browser)
    except KeyboardInterrupt:pass
    finally:signal.signal(signal.SIGTERM,previous)
