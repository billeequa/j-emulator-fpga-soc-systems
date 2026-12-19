"""Canonical JSON graph, typed ports, device budgets and safe elaboration."""
import copy
import json
import math
import os
from pathlib import Path
import re
import tempfile
import shutil

class ValidationError(ValueError):
    pass

# Each block has a single output; input ports are named a, b and clk.
# The integer kind IDs match kernel.c.
CATALOG = {
    "constant": (0, [], "fpga"), "clock": (1, [], "system"),
    "counter": (2, ["clk"], "fpga"), "register": (3, ["a", "clk"], "fpga"),
    "add": (4, ["a","b"], "fpga"), "xor": (5, ["a","b"], "fpga"),
    "and": (6, ["a","b"], "fpga"), "or": (7, ["a","b"], "fpga"),
    "not": (8, ["a"], "fpga"), "multiply": (9, ["a","b"], "fpga"),
    "python": (10, ["a","b"], "environment"),
    "c": (10, ["a","b"], "environment"),
    "processor": (11, ["a","b","clk"], "processor"),
    "real_constant": (12, [], "environment"),
    "real_add": (13, ["a","b"], "environment"),
    "gain": (14, ["a"], "environment"),
    "integrator": (15, ["a","clk"], "environment"),
    "adc": (16, ["a"], "environment"), "dac": (17, ["a"], "environment"),
    "verilog": (10, ["a","b"], "fpga"),
    "python_real": (18, ["a","b"], "environment"),
    "c_real": (18, ["a","b"], "environment"),
    "python_state": (19, ["a","b","clk"], "environment"),
    "c_state": (19, ["a","b","clk"], "environment"),
    "mmio_register": (20, [], "fpga"),
    "processor_mmio": (21, ["a","b","clk"], "processor"),
    "register_enable": (22, ["a","b","clk"], "fpga"),
    "shift_left": (24, ["a","b"], "fpga"),
    "shift_right": (25, ["a","b"], "fpga"),
    "verilog_seq": (3, ["a","b","clk"], "fpga"),
    "reset_register": (26, ["a","b","clk"], "fpga"),
    "reset_counter": (27, ["b","clk"], "fpga"),
}
PROFILES = {
    "unconstrained": {"logic": None, "registers": None, "dsp": None},
    "small": {"logic": 25000, "registers": 25000, "dsp": 64},
    "medium": {"logic": 100000, "registers": 100000, "dsp": 256},
    "large": {"logic": 500000, "registers": 500000, "dsp": 1024},
}
REAL = {"real_constant","real_add","gain","integrator","dac","python_real","c_real","python_state","c_state"}
PLUGINS = {"python","c","processor","python_real","c_real","python_state","c_state","processor_mmio"}
INDEX = re.compile(r"^[A-Za-z_][A-Za-z_0-9-]*$")
MAX_TIME = 2**64-2

def ticks(value):
    """Parse integer picoseconds or a unit-bearing decimal, exactly."""
    from decimal import Decimal, InvalidOperation
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(ps|ns|us|ms|s)?", str(value).strip())
    if not m:
        raise ValidationError(f"Invalid time {value!r}; use e.g. 10ns")
    try:
        n = Decimal(m[1])*{"ps":1,"ns":1000,"us":10**6,"ms":10**9,"s":10**12,None:1}[m[2]]
    except InvalidOperation as e:
        raise ValidationError("Invalid time") from e
    if n!=int(n) or n>MAX_TIME:
        raise ValidationError("Time must fit integer picoseconds")
    return int(n)

def _uint(value,width,label):
    if isinstance(value,bool) or not isinstance(value,int) or not 0<=value<2**width:
        raise ValidationError(f"{label} must be unsigned {width}-bit integer")
    return value

def _number(value,label):
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value):
        raise ValidationError(f"{label} must be finite")
    return float(value)

def manifest_path(path):
    p=Path(path).resolve()
    return p / "project.json" if p.is_dir() or p.suffix.lower()!=".json" else p

def safe_source(root, name):
    if not isinstance(name,str) or not name:
        raise ValidationError("source path required")
    if Path(name).is_absolute():raise ValidationError("Source path must be relative to project")
    p=(root/name).resolve()
    if not p.is_relative_to(root.resolve()) or not p.is_file():
        raise ValidationError(f"Source must be a file inside the project: {name}")
    return p

def parse_verilog(path, width, sequential=False):
    """Explicitly limited ANSI-style unsigned combinational module."""
    s=re.sub(r"//[^\n]*|/\*[\s\S]*?\*/","",path.read_text())
    # Port names intentionally fixed for this first front end.
    w=r"\[\s*"+str(width-1)+r"\s*:\s*0\s*\]"
    pat=rf"\s*module\s+\w+\s*\(\s*input\s+{w}\s+a\s*,\s*input\s+{w}\s+b\s*,\s*output\s+{w}\s+y\s*\)\s*;\s*assign\s+y\s*=\s*a\s*([+^&|*])\s*b\s*;\s*endmodule\s*"
    if sequential:
        pat=rf"\s*module\s+\w+\s*\(\s*input\s+clk\s*,\s*input\s+{w}\s+a\s*,\s*input\s+{w}\s+b\s*,\s*output\s+reg\s+{w}\s+y\s*\)\s*;\s*always\s*@\s*\(\s*posedge\s+clk\s*\)\s*(?:begin\s+)?y\s*<=\s*a\s*([+^&|*])\s*b\s*;\s*(?:end\s+)?endmodule\s*"
    m=re.fullmatch(pat,s)
    if not m:
        raise ValidationError(f"{path.name}: unsupported Verilog; expected unsigned a,b,y and "+("always @(posedge clk) y <= a OP b" if sequential else "assign y = a OP b"))
    return {"+":"add","^":"xor","&":"and","|":"or","*":"multiply"}[m[1]]

class Project:
    def __init__(self, path, data):
        self.path=manifest_path(path)
        self.root=self.path.parent
        self.data=copy.deepcopy(data)
    @classmethod
    def new(cls,path,profile="unconstrained"):
        if profile not in PROFILES: raise ValidationError(f"Unknown profile {profile}")
        return cls(path,{"schema":1,"revision":0,"name":manifest_path(path).parent.name if manifest_path(path).name=="project.json" else Path(path).stem,"policy":"advisory",
                         "devices":{"fpga0":{"profile":profile,"resources":copy.deepcopy(PROFILES[profile])}},
                         "nodes":[],"connections":[],"buses":{}})
    @classmethod
    def load(cls,path):
        path=manifest_path(path)
        return cls(path,json.loads(path.read_text()))
    def add_device(self,id,profile):
        if not INDEX.fullmatch(id) or id in self.data["devices"] or profile not in PROFILES:
            raise ValidationError("Invalid or duplicate device/profile")
        self.data["devices"][id]={"profile":profile,"resources":copy.deepcopy(PROFILES[profile])}
        return self
    def retarget(self,id,profile):
        if id not in self.data["devices"] or profile not in PROFILES:
            raise ValidationError("Unknown device/profile")
        self.data["devices"][id]={"profile":profile,"resources":copy.deepcopy(PROFILES[profile])}
        return self
    def add(self,kind,id,**params):
        if kind not in CATALOG or not INDEX.fullmatch(id) or any(n["id"]==id for n in self.data["nodes"]):
            raise ValidationError(f"Invalid or duplicate component {id}: {kind}")
        x=params.pop("x",80+(len(self.data["nodes"])%4)*210)
        y=params.pop("y",70+(len(self.data["nodes"])//4)*160)
        device=params.pop("device","fpga0") if CATALOG[kind][2]=="fpga" else params.pop("device",None)
        self.data["nodes"].append({"id":id,"kind":kind,"device":device,"params":params,"x":x,"y":y})
        return self
    def add_bus(self,id,latency="10ns"):
        buses=self.data.setdefault("buses",{})
        if not INDEX.fullmatch(id) or id in buses or ticks(latency)<=0:
            raise ValidationError("Invalid or duplicate bus")
        buses[id]={"latency":latency,"registers":[]}
        return self
    def map_register(self,bus,address,node,access="rw"):
        from .mmio import address as normalize
        if bus not in self.data.get("buses",{}): raise ValidationError(f"Unknown bus {bus}")
        a=normalize(address)
        if a%4 or any(normalize(r["address"])==a for r in self.data["buses"][bus]["registers"]):
            raise ValidationError("Register addresses must be aligned and unique")
        self.data["buses"][bus]["registers"].append({"address":a,"node":node,"access":access})
        return self
    def register_header(self,bus,output=None):
        """Generate C address constants from the same map the simulator uses."""
        from .mmio import validate_buses
        nodes,_,_=self.elaborate()
        buses=validate_buses(self.data.get("buses",{}),nodes)
        if bus not in buses:raise ValidationError(f"Unknown bus {bus}")
        def macro(s):return re.sub(r"[^A-Za-z0-9_]","_",s).upper()
        prefix="JEM_"+macro(bus)
        path=(self.root/(output or f"src/processor/{bus}_regs.h")).resolve()
        if not path.is_relative_to(self.root) or path.suffix!=".h":raise ValidationError("Header must be a .h file inside the project")
        guard=prefix+"_REGS_H"; lines=["/* Generated from project.json; regenerate after map changes. */",
            f"#ifndef {guard}",f"#define {guard}","#include <stdint.h>"]
        names=set()
        for addr,r in sorted(buses[bus]["registers"].items()):
            stem=prefix+"_"+macro(r["node"])
            if stem in names:raise ValidationError(f"Register macro collision: {stem}")
            names.add(stem)
            lines.extend([f"/* {r['access']}, {r['width']} bits */",
                          f"#define {stem}_ADDR UINT32_C(0x{addr:08X})",
                          f"#define {stem}_MASK UINT32_C(0x{(1<<r['width'])-1:08X})"])
        lines.append(f"#endif /* {guard} */")
        path.parent.mkdir(parents=True,exist_ok=True);path.write_text("\n".join(lines)+"\n")
        return path
    def import_source(self,kind,id,file,**params):
        """Copy a standalone source file into its language workspace."""
        if kind not in PLUGINS and kind not in ("verilog","verilog_seq"): raise ValidationError("This block does not accept source")
        ext=".v" if kind in ("verilog","verilog_seq") else ".py" if kind.startswith("python") else ".c"
        source=Path(file).resolve()
        if source.suffix.lower()!=ext or not source.is_file(): raise ValidationError(f"Expected an existing {ext} source")
        if not INDEX.fullmatch(id) or any(n["id"]==id for n in self.data["nodes"]):
            raise ValidationError(f"Invalid or duplicate component {id}")
        dest=self.root/"src"/CATALOG[kind][2]/(id+ext)
        dest.parent.mkdir(parents=True,exist_ok=True)
        if dest.resolve()!=source:
            if dest.exists(): raise ValidationError(f"Source already exists: {dest}")
            shutil.copy2(source,dest)
        params["source"]=dest.relative_to(self.root).as_posix()
        return self.add(kind,id,**params)
    def connect(self,source,dest):
        self.data["connections"].append({"from":source,"to":dest})
        return self
    def edit(self,id,**params):
        n=next((n for n in self.data["nodes"] if n["id"]==id),None)
        if n is None: raise ValidationError(f"Unknown node {id}")
        n["params"].update(params)
        return self
    def remove(self,id):
        if not any(n["id"]==id for n in self.data["nodes"]): raise ValidationError(f"Unknown node {id}")
        self.data["nodes"]=[n for n in self.data["nodes"] if n["id"]!=id]
        for b in self.data.get("buses",{}).values():
            b["registers"]=[r for r in b["registers"] if r["node"]!=id]
        self.data["connections"]=[c for c in self.data["connections"] if not c["from"].startswith(id+".") and not c["to"].startswith(id+".")]
        return self
    def disconnect(self,dest):
        old=self.data["connections"]
        self.data["connections"]=[c for c in old if c["to"]!=dest]
        if len(old)==len(self.data["connections"]): raise ValidationError(f"No connection to {dest}")
        return self
    def clone(self,destination):
        """Create an independent project directory with ordinary source files.
        Copy authored workspace trees and any explicitly referenced legacy files.
        Exclude generated traces, caches and binaries.
        """
        dest=manifest_path(destination)
        if dest.name!="project.json":raise ValidationError("Clone destination must be a project folder")
        if dest.parent==self.root or dest.parent.is_relative_to(self.root):
            raise ValidationError("Clone destination must be outside the source project folder")
        if dest.parent.exists():raise ValidationError("Clone destination already exists")
        for name in ("src","components","targets","experiments","layouts"):
            src=self.root/name
            if src.is_dir():
                if any(x.is_symlink() for x in src.rglob("*")):raise ValidationError(f"Clone does not follow symlinks in {name}")
                shutil.copytree(src,dest.parent/name,ignore=shutil.ignore_patterns("__pycache__","*.pyc","*.so","*.dll","*.dylib"),symlinks=False)
        for n in self.data["nodes"]:
            source=n["params"].get("source")
            if source:
                src=safe_source(self.root,source)
                target=dest.parent/Path(source)
                if not target.resolve().is_relative_to(dest.parent):raise ValidationError("Source path escapes clone")
                target.parent.mkdir(parents=True,exist_ok=True)
                if not target.exists():shutil.copy2(src,target)
        clone=Project(dest,self.data)
        clone.data["name"]=dest.parent.name
        clone.data["revision"]=0
        return clone.save()
    def save(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        if self.path.name=="project.json":
            for d in ("src/processor","src/fpga","src/environment","components","targets","experiments","layouts","runs"):
                (self.root/d).mkdir(parents=True,exist_ok=True)
        self.data["revision"]=self.data.get("revision",0)+1
        fd,tmp=tempfile.mkstemp(dir=self.path.parent,prefix=".jem-")
        try:
            with os.fdopen(fd,"w") as f:
                json.dump(self.data,f,indent=2,allow_nan=False); f.write("\n")
            os.replace(tmp,self.path)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)
        return self
    def elaborate(self,policy=None):
        d=self.data
        if d.get("schema")!=1: raise ValidationError("Unsupported project schema")
        policy=policy or d.get("policy","advisory")
        if policy not in ("strict","advisory","unconstrained"): raise ValidationError("Unknown policy")
        devices=d["devices"]
        for id,dev in devices.items():
            if not INDEX.fullmatch(id): raise ValidationError(f"Invalid device {id}")
            for k in ("logic","registers","dsp"):
                v=dev["resources"][k]
                if v is not None and (type(v)!=int or v<0): raise ValidationError(f"Invalid {id}.{k} budget")
        nodes=copy.deepcopy(d["nodes"]); ids={}
        for i,n in enumerate(nodes):
            id=n["id"]; k=n["kind"]; p=n.setdefault("params",{})
            if not INDEX.fullmatch(id) or id in ids or k not in CATALOG: raise ValidationError(f"Invalid or duplicate node {id}")
            ids[id]=i
            width=p.get("width",32 if k=="mmio_register" else 8)
            if type(width)!=int or not 1<=width<=64: raise ValidationError(f"{id}: width must be 1..64")
            n["width"]=1 if k=="clock" else 64 if k in REAL else width
            n["type"]="real" if k in REAL else "clock" if k=="clock" else "uint"
            n["ports"]=CATALOG[k][1]; n["inputs"]={}; n["lowered"]=k
            n["initial"]=_number(p.get("initial",p.get("value",0)),id) if k in REAL else _uint(p.get("initial",p.get("value",0)),n["width"],id)
            if k=="constant": n["initial"]=_uint(p.get("value",0),width,id)
            if k=="real_constant": n["initial"]=_number(p.get("value",0),id)
            if k=="clock":
                n["period"]=ticks(p.get("period","10ns")); n["first"]=ticks(p.get("first_edge",n["period"]))
                if n["period"]<2 or n["first"]<1 or n["initial"]!=0: raise ValidationError(f"{id}: clock needs period >= 2ps, positive first edge and initial 0")
            if k in ("counter","reset_counter"): n["param"]=_uint(p.get("increment",1),width,id)
            if k in ("gain","adc","dac"):
                n["param"]=_number(p.get("scale",1),id)
                if k in ("adc","dac") and n["param"]<=0: raise ValidationError(f"{id}: scale must be > 0")
            if k in PLUGINS or k in ("verilog","verilog_seq"):
                n["source"]=safe_source(self.path.parent,p.get("source"))
                if k in ("verilog","verilog_seq"): n["lowered"]=parse_verilog(n["source"],width,k=="verilog_seq")
                else: n["param"]=_number(p.get("param",0),id) if k in REAL else _uint(p.get("param",0),64,id)
            if CATALOG[k][2]=="fpga" and n.get("device") not in devices:
                raise ValidationError(f"{id}: choose existing FPGA device")
        for wire in d["connections"]:
            a,sep,o=wire["from"].rpartition("."); b,sep2,p=wire["to"].rpartition(".")
            if not sep or not sep2 or a not in ids or b not in ids or o!="out" or p not in nodes[ids[b]]["ports"]:
                raise ValidationError(f"Unknown port: {wire}")
            src=nodes[ids[a]]; dst=nodes[ids[b]]
            if p in dst["inputs"]: raise ValidationError(f"Multiple writers: {b}.{p}")
            expected="clock" if p=="clk" else "real" if dst["kind"] in {"real_add","gain","integrator","adc","python_real","c_real","python_state","c_state"} else "uint"
            if expected!=src["type"]: raise ValidationError(f"Type mismatch: {a}.out ({src['type']}) -> {b}.{p} ({expected})")
            if expected=="uint":
                sz=1 if dst["kind"] in ("register_enable","reset_register","reset_counter") and p=="b" else dst["params"].get("width",32 if dst["kind"]=="mmio_register" else 8)
                if src["width"]!=sz: raise ValidationError(f"Width mismatch: {a}.out -> {b}.{p}")
            dst["inputs"][p]=ids[a]
        for n in nodes:
            required={"clk"} if n["kind"]=="processor_mmio" else set(n["ports"])
            if not required<=set(n["inputs"]): raise ValidationError(f"{n['id']}: missing ports {required-set(n['inputs'])}")
        comb={i for i,n in enumerate(nodes) if n["ports"] and "clk" not in n["ports"]}
        order=[]; visiting=set(); done=set()
        def visit(i):
            if i in visiting: raise ValidationError(f"Combinational cycle at {nodes[i]['id']}")
            if i in done or i not in comb: return
            visiting.add(i)
            for j in nodes[i]["inputs"].values(): visit(j)
            visiting.remove(i); done.add(i); order.append(i)
        for i in sorted(comb): visit(i)
        # Propagate digital clock domains through combinational paths.
        domains=[set() for n in nodes]
        for i,n in enumerate(nodes):
            if "clk" in n["ports"]: domains[i]={n["inputs"]["clk"]}
        for i in order:
            domains[i]=set().union(*(domains[j] for j in nodes[i]["inputs"].values()))
        warnings=[]
        for n in nodes:
            if "clk" in n["ports"]:
                c=n["inputs"]["clk"]
                for p,j in n["inputs"].items():
                    if p!="clk" and domains[j]-{c}:
                        if n["params"].get("allow_async") is not True: raise ValidationError(f"{n['id']}.{p}: crossing clock domains; explicit allow_async required in v0.1")
                        warnings.append(f"{n['id']}.{p}: raw asynchronous crossing (no metastability model)")
        from .mmio import validate_buses
        validate_buses(d.get("buses",{}),nodes)
        resources={id:{k:0 for k in ("logic","registers","dsp")} for id in devices}
        for n in nodes:
            if CATALOG[n["kind"]][2]!="fpga": continue
            r=resources[n["device"]]; k=n["lowered"]; w=n["width"]
            if k=="mmio_register" or "clk" in n["ports"]: r["registers"]+=w
            if k in ("counter","add","xor","and","or","not","register_enable","shift_left","shift_right","reset_register","reset_counter"): r["logic"]+=w
            if k=="multiply": r["dsp"]+=((w+17)//18)**2
        for id,r in resources.items():
            for k,v in r.items():
                limit=devices[id]["resources"][k]
                if limit is not None and v>limit and policy!="unconstrained":
                    msg=f"{id}: {k} estimate {v} exceeds {limit}"
                    if policy=="strict": raise ValidationError(msg)
                    warnings.append(msg)
        return nodes,order,{"resources":resources,"limits":{k:v["resources"] for k,v in devices.items()},"warnings":warnings,"model":"synthetic estimates, not synthesis"}
    def check(self,policy=None):
        return self.elaborate(policy)[2]
    def build(self,policy=None,trust=False):
        from .sim import Simulation
        return Simulation(self,policy,trust)
