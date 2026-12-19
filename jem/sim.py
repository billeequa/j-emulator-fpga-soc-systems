"""ctypes binding to the native event kernel."""
import ctypes as ct
import csv
import importlib.util
import math
import os
from pathlib import Path
import shlex
import struct
import subprocess
import sys
import tempfile
from .project import CATALOG, MAX_TIME, PLUGINS, ValidationError, ticks, _uint, _number

U=ct.c_uint64
CB=ct.CFUNCTYPE(U,U,U,U,U,U)
REAL_CB=ct.CFUNCTYPE(ct.c_double,ct.c_double,ct.c_double,U,ct.c_double,ct.c_double)
class Node(ct.Structure):
    _fields_=[("kind",ct.c_int),("a",ct.c_int),("b",ct.c_int),("clk",ct.c_int),
              ("mask",U),("init",U),("param",U),("period",U),("first",U),("fn",CB),("real_fn",REAL_CB)]
def bits(v): return struct.unpack("=Q",struct.pack("=d",v))[0]
def real(v): return struct.unpack("=d",struct.pack("=Q",v))[0]

def compile_lib(source, build):
    source=Path(source)
    suffix=".dylib" if sys.platform=="darwin" else ".dll" if os.name=="nt" else ".so"
    compiler=shlex.split(os.environ.get("CC","cc"))
    flags=["-std=c11","-O2","-shared"]+([] if os.name=="nt" else ["-fPIC"])
    # Custom imports are compiled fresh, including any changed local headers.
    build.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(suffix=suffix,dir=build); os.close(fd)
    try:
        r=subprocess.run(compiler+flags+[str(source),"-o",tmp]+([] if os.name=="nt" else ["-lm"]),capture_output=True,text=True,timeout=60)
        if r.returncode: raise ValidationError(f"Compiler failed for {source.name}:\n{r.stderr}")
        return ct.CDLL(tmp)
    except (OSError,subprocess.TimeoutExpired) as e: raise ValidationError(f"Compiler unavailable or timed out: {e}") from e

class Simulation:
    def __init__(self,project,policy=None,trust=False):
        self.nodes,self.order,self.report=project.elaborate(policy)
        self.ids={n["id"]:i for i,n in enumerate(self.nodes)}
        self.errors=[]; self.keep=[]; self.handle=None
        self.temp=tempfile.TemporaryDirectory(prefix="jem-")
        build=Path(self.temp.name)
        if any(n["kind"] in PLUGINS for n in self.nodes) and not trust:
            self.temp.cleanup()
            raise ValidationError("Project imports executable C/Python; use trust=True or --trust only for reviewed code")
        try:
            self.lib=compile_lib(Path(__file__).with_name("kernel.c"),build)
            for name,args,out in [
                ("jem_create",[ct.POINTER(Node),ct.c_size_t,ct.POINTER(ct.c_size_t),ct.c_size_t],ct.c_void_p),
                ("jem_free",[ct.c_void_p],None),("jem_time",[ct.c_void_p],U),
                ("jem_value",[ct.c_void_p,ct.c_size_t],U),("jem_next",[ct.c_void_p],U),
                ("jem_step",[ct.c_void_p,U],ct.c_int),("jem_set",[ct.c_void_p,ct.c_size_t,U],ct.c_int)]:
                f=getattr(self.lib,name); f.argtypes=args; f.restype=out
            arr=(Node*len(self.nodes))()
            for i,n in enumerate(self.nodes):
                k=n["kind"]; lowered=n["lowered"]; p=n["inputs"]
                initial=bits(n["initial"]) if n["type"]=="real" else n["initial"]
                param=n.get("param",0)
                if k in ("gain","adc","dac") or (k in PLUGINS and n["type"]=="real"): param=bits(param)
                fn=CB(); real_fn=REAL_CB()
                if k in PLUGINS:
                    cb=self._callback(n,build)
                    self.keep.append(cb)
                    if n["type"]=="real": real_fn=cb
                    else: fn=cb
                arr[i]=Node(CATALOG[lowered][0],p.get("a",-1),p.get("b",-1),p.get("clk",-1),
                            2**n["width"]-1,initial,param,n.get("period",0),n.get("first",0),fn,real_fn)
            order=(ct.c_size_t*len(self.order))(*self.order)
            self.handle=self.lib.jem_create(arr,len(arr),order,len(order))
            if not self.handle: raise MemoryError("Native kernel allocation failed")
            self._check()
        except BaseException:
            self.close()
            raise
    def _callback(self,n,build):
        path=n["source"]
        is_real=n["type"]=="real"
        signature=REAL_CB if is_real else CB
        if n["kind"].startswith("python"):
            spec=importlib.util.spec_from_file_location(f"jem_plugin_{len(self.keep)}",path)
            if not spec or not spec.loader: raise ValidationError(f"Cannot load {path.name}")
            mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
            f=getattr(mod,"evaluate",None)
            if not callable(f): raise ValidationError(f"{path.name}: missing evaluate(a,b,time_ps,old,param)")
            def invoke(a,b,t,old,p):
                try:
                    value=f(a,b,t,old,p)
                    return _number(value,n["id"]) if is_real else _uint(value,64,n["id"])
                except Exception as e:
                    self.errors.append(f"{n['id']} at {t}ps: {e}")
                    return 0
            return signature(invoke)
        lib=compile_lib(path,build); self.keep.append(lib)
        entry="jem_evaluate_real" if is_real else "jem_evaluate"
        try: return signature((entry,lib))
        except AttributeError as e: raise ValidationError(f"{path.name}: missing exported {entry}") from e
    def _check(self):
        if self.errors: raise ValidationError(self.errors[0])
        for i,n in enumerate(self.nodes):
            if n["type"]=="real" and not math.isfinite(real(self.lib.jem_value(self.handle,i))):
                raise ValidationError(f"{n['id']}: nonfinite numeric result at {self.time_ps}ps")
    def _id(self,id):
        id=id.removesuffix(".out")
        if id not in self.ids: raise ValidationError(f"Unknown signal {id}")
        return self.ids[id]
    @property
    def time_ps(self): return self.lib.jem_time(self.handle)
    def peek(self,id):
        i=self._id(id); v=self.lib.jem_value(self.handle,i)
        return real(v) if self.nodes[i]["type"]=="real" else v
    def state(self):
        return {"time_ps":self.time_ps,"values":{k:self.peek(k) for k in self.ids}}
    def set(self,id,value):
        i=self._id(id); n=self.nodes[i]
        v=bits(_number(value,id)) if n["type"]=="real" else _uint(value,n["width"],id)
        if self.lib.jem_set(self.handle,i,v): raise ValidationError("Only constants are mutable in v0.1")
        self._check()
    def _advance(self,limit):
        r=self.lib.jem_step(self.handle,limit)
        if r<0: raise ValidationError("Cannot reverse time")
        self._check()
        return r
    def run(self,duration,probes=None,max_events=100_000):
        end=self.time_ps+ticks(duration)
        if end>MAX_TIME: raise ValidationError("Time overflow")
        probes=list(self.ids) if probes is None else probes
        for p in probes: self._id(p)
        def row(): return {"time_ps":self.time_ps,**{p:self.peek(p) for p in probes}}
        trace=[row()]
        events=0
        while self.time_ps<end:
            if events>=max_events: raise ValidationError("Event limit reached; use a smaller run interval")
            self._advance(end); trace.append(row()); events+=1
        return trace
    def step(self,clock,edges=1,max_events=100_000):
        i=self._id(clock)
        if self.nodes[i]["kind"]!="clock" or type(edges)!=int or not 1<=edges<=max_events:
            raise ValidationError("Select a clock and positive bounded edge count")
        seen=0; events=0
        while seen<edges:
            if events>=max_events: raise ValidationError("Step event limit reached")
            t=self.lib.jem_next(self.handle)
            if t==2**64-1: raise ValidationError("No future clock edge")
            old=self.peek(clock); self._advance(t)
            if old==0 and self.peek(clock)==1: seen+=1
            events+=1
        return self.state()
    def close(self):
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
