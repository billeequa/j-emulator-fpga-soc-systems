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

# Port declarations and kernel operation IDs.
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
    "processor_mmio": (21, ["a","b","irq","reset","clk"], "processor"),
    "register_enable": (22, ["a","b","clk"], "fpga"),
    "shift_left": (24, ["a","b"], "fpga"),
    "shift_right": (25, ["a","b"], "fpga"),
    "verilog_seq": (3, ["a","b","clk"], "fpga"),
    "reset_register": (26, ["a","b","clk"], "fpga"),
    "reset_counter": (27, ["b","clk"], "fpga"),
    "ram": (28, ["a","b","c","d","clk"], "fpga"),
    "fifo": (29, ["a","b","c","clk"], "fpga"),
    "subtract": (31, ["a","b"], "fpga"),
    "mux": (33, ["a","b","c"], "fpga"),
    "equal": (34, ["a","b"], "fpga"),
    "less_than": (35, ["a","b"], "fpga"),
    "slice": (36, ["a"], "fpga"),
    "concat": (37, ["a","b"], "fpga"),
    "zero_extend": (38, ["a"], "fpga"),
    "sign_extend": (39, ["a"], "fpga"),
    "accumulator": (40, ["a","clk"], "fpga"),
    "mac": (41, ["a","b","c","clk"], "fpga"),
    "shift_register": (42, ["a","clk"], "fpga"),
    "synchronizer": (43, ["a","clk"], "fpga"),
    "rom": (44, ["a"], "fpga"),
    "pwm": (45, ["a","clk"], "fpga"),
    "edge_detect": (46, ["a","clk"], "fpga"),
    "power_reset": (47, [], "system"),
    "input_pin": (0, [], "fpga"),
    "output_pin": (3, ["a"], "fpga"),
    "real_multiply": (48, ["a","b"], "environment"),
    "real_subtract": (49, ["a","b"], "environment"),
    "linear_state": (50, ["a","clk"], "environment"),
    "python_ode": (51, ["a","b","clk"], "environment"),
    "c_ode": (51, ["a","b","clk"], "environment"),
    "fir": (53, ["a","clk"], "fpga"),
    "nco": (40, ["a","clk"], "fpga"),
    "signed_less_than": (54, ["a","b"], "fpga"),
    "state_space": (55, ["a","clk"], "environment"),
    "generator": (57, [], "environment"), "waveform": (58, [], "environment"),
    "modulator": (59, ["a","b","c","clk"], "environment"), "noise": (60, ["clk"], "environment"),
    "real_delay": (61, ["a","clk"], "environment"), "real_fir": (62, ["a","clk"], "environment"),
    "sampled_adc": (63, ["a","clk"], "environment"), "sampled_dac": (64, ["a","clk"], "environment"),
    "real_clip": (65, ["a"], "environment"), "real_sin": (66, ["a"], "environment"),
    "real_cos": (67, ["a"], "environment"), "real_hypot": (68, ["a","b"], "environment"),
    "real_atan2": (69, ["a","b"], "environment"), "iq_multiply": (70, ["a","b","c","d"], "environment"),
    "iq_rotate": (71, ["a","b","c"], "environment"), "iq_conjugate": (72, ["a","b"], "environment"),
    "iq_polar": (73, ["a","b"], "environment"), "iq_cartesian": (74, ["a","b"], "environment"),
    "real_expression": (18, ["a","b"], "environment"), "real_iir": (78, ["a","clk"], "environment"),
    "tcp_component": (76, ["clk"], "environment"), "tcp_processor": (21, ["a","b","irq","reset","clk"], "processor"),
    "subsystem": (-1, [], "fpga"),
}
# Fixed point uses raw bit vectors with separately validated Q-format metadata.
for _kind,_ports in {
    "fixed_constant":[], "fixed_from_bits":["a"], "fixed_to_bits":["a"], "fixed_to_real":["a"],
    **{k:["a","clk"] for k in ("fixed_cast","fixed_from_real","fixed_negate","fixed_abs","fixed_sqrt","fixed_fir","fixed_iir")},
    **{k:["a","b","clk"] for k in ("fixed_add","fixed_subtract","fixed_multiply","fixed_divide")},
    "fixed_pi":["a","b","c","clk"],
}.items():CATALOG[_kind]=(79,_ports+ (["reset","enable"] if "clk" in _ports else []),"fpga")
# Stream port declarations share the native ABI; detailed metadata lives in stream.py.
# Importing here is safe only after ValidationError is defined; stream.py also needs
# project numeric helpers, so the static declaration is deliberately small.
for _kind,_ports in {
    **{k:["a","valid","out_ready","clk","reset"] for k in ("stream_register","stream_fifo","fixed_cordic","fixed_dds","fixed_cic_decimate","fixed_cic_interpolate","stream_fir","fixed_pid")},
    "dual_clock_fifo":["a","valid","out_ready","clk","clk2","reset"],
    "dual_port_ram":["a","b","c","d","e","f","clk","clk2","reset"],
    "fixed_complex_multiply":["a","b","c","d","valid","out_ready","clk","reset"],
    "stream_fft":["a","b","valid","out_ready","clk","reset"],
    "uart_tx":["a","valid","clk","reset"],"uart_rx":["a","out_ready","clk","reset"],
    "spi_master":["a","b","valid","out_ready","clk","reset"],"spi_slave":["a","b","sclk","cs_n","out_ready","clk","reset"],
}.items():CATALOG[_kind]=(81,_ports,"fpga")
KERNEL_IDS = {k:v[0] for k,v in CATALOG.items()} | {"_fifo_status":30,"_pass":3,"_pass_b":32,"_expression":52,"_pack":52,"_state_view":56,"_rf_view":75,"_tcp_view":77,"_fixed":79,"_fixed_view":80,"_stream":81,"_stream_view":82}
PROFILES = {
    "unconstrained": {"logic": None, "registers": None, "dsp": None, "ram_bits": None},
    "small": {"logic": 25000, "registers": 25000, "dsp": 64, "ram_bits": 524288},
    "medium": {"logic": 100000, "registers": 100000, "dsp": 256, "ram_bits": 2097152},
    "large": {"logic": 500000, "registers": 500000, "dsp": 1024, "ram_bits": 16777216},
}
REAL = {"real_constant","real_add","gain","integrator","dac","python_real","c_real","python_state","c_state","real_multiply","real_subtract","linear_state","python_ode","c_ode","state_space"}
REAL |= {"generator","waveform","modulator","noise","real_delay","real_fir","sampled_dac","real_clip","real_sin","real_cos","real_hypot","real_atan2","iq_multiply","iq_rotate","iq_conjugate","iq_polar","iq_cartesian","real_expression","real_iir"}
PLUGINS = {"python","c","processor","python_real","c_real","python_state","c_state","processor_mmio","python_ode","c_ode"}
INDEX = re.compile(r"^[A-Za-z_][A-Za-z_0-9-]*$")
MAX_TIME = 2**64-2

def catalog_info():
    from .rf import extra_outputs
    result={k:{"ports":v[1],"workspace":v[2],"outputs":["out","level","empty","full"] if k=="fifo" else [] if k=="subsystem" else ["out",*extra_outputs(k,{})]} for k,v in CATALOG.items()}
    from .fixed import KINDS,outputs
    for k in KINDS:result[k].update(outputs=["out",*outputs(k)],dynamic_ports=True)
    from .stream import OUTPUTS
    for k,ports in OUTPUTS.items():result[k].update(outputs=["out",*ports],dynamic_ports=True,optional_ports=["reset"])
    result["tcp_component"].update(ports=["a","clk"],dynamic_ports=True)
    return result

def subsystem_catalog(root):
    """Read component interface declarations for the browser palette."""
    result={}
    for path in sorted((Path(root)/"components").rglob("*.json")):
        try:
            ports=json.loads(path.read_text())["ports"]
            result[path.relative_to(root).as_posix()]={"ports":list(ports.get("inputs",{})),"outputs":list(ports.get("outputs",{}))}
        except (ValueError,KeyError,TypeError,OSError):continue
    return result

def ticks(value):
    """Parse integer picoseconds or a unit-bearing decimal, exactly."""
    from fractions import Fraction
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(ps|ns|us|ms|s)?", str(value).strip())
    if not m:
        raise ValidationError(f"Invalid time {value!r}; use e.g. 10ns")
    try:
        n = Fraction(m[1])*{"ps":1,"ns":1000,"us":10**6,"ms":10**9,"s":10**12,None:1}[m[2]]
    except (ValueError, ZeroDivisionError) as e:
        raise ValidationError("Invalid time") from e
    if n.denominator!=1 or n>MAX_TIME:
        raise ValidationError("Time must fit integer picoseconds")
    return int(n)

def _uint(value,width,label):
    if isinstance(value,str):
        try:
            if re.fullmatch(r"\d+'[bBoOdDhH][0-9a-fA-F_]+",value):
                size,data=value.split("'");v=int(data[1:].replace("_",""),{"b":2,"o":8,"d":10,"h":16}[data[0].lower()])
                if not 1<=int(size)<=64 or v>=2**int(size):raise ValueError
                value=v
            else:value=int(value,0) if not value.isdecimal() else int(value)
        except ValueError:raise ValidationError(f"{label}: invalid unsigned literal")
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


class Project:
    def __init__(self, path, data):
        self.path=manifest_path(path)
        self.root=self.path.parent
        self.data=copy.deepcopy(data)
    @classmethod
    def new(cls,path,profile="unconstrained"):
        from .targets import resolve
        return cls(path,{"schema":1,"revision":0,"name":manifest_path(path).parent.name if manifest_path(path).name=="project.json" else Path(path).stem,"policy":"advisory",
                         "devices":{"fpga0":resolve(manifest_path(path).parent,profile)},
                         "nodes":[],"connections":[],"buses":{}})
    @classmethod
    def load(cls,path):
        path=manifest_path(path)
        return cls(path,json.loads(path.read_text()))
    def add_device(self,id,profile):
        if not INDEX.fullmatch(id) or id in self.data["devices"]:
            raise ValidationError("Invalid or duplicate device/profile")
        from .targets import resolve
        self.data["devices"][id]=resolve(self.root,profile)
        return self
    def retarget(self,id,profile):
        if id not in self.data["devices"]:
            raise ValidationError("Unknown device/profile")
        from .targets import resolve
        self.data["devices"][id]=resolve(self.root,profile)
        return self
    def retarget_report(self,id,profile):
        """Dry-run on a private config copy; no saved project mutation."""
        candidate=Project(self.path,self.data).retarget(id,profile)
        report=candidate.check("advisory")
        used,limits=report["resources"][id],report["limits"][id]
        conflicts=[{"resource":k,"estimated":v,"limit":limits[k]} for k,v in used.items() if limits.get(k) is not None and v>limits[k]]
        return {"device":id,"before":self.data["devices"][id],"after":candidate.data["devices"][id],
                "fits_estimated_budget":not conflicts,"conflicts":conflicts,"report":report}
    def add(self,kind,id,**params):
        if kind not in CATALOG or not INDEX.fullmatch(id) or any(n["id"]==id for n in self.data["nodes"]):
            raise ValidationError(f"Invalid or duplicate component {id}: {kind}")
        x=params.pop("x",80+(len(self.data["nodes"])%4)*210)
        y=params.pop("y",70+(len(self.data["nodes"])//4)*160)
        device=params.pop("device","fpga0") if CATALOG[kind][2]=="fpga" else params.pop("device",None)
        self.data["nodes"].append({"id":id,"kind":kind,"device":device,"params":params,"x":x,"y":y})
        return self
    def interfaces(self):
        from .signals import describe_interfaces
        return describe_interfaces(self.data["nodes"],self.root)
    def group(self,id,members):
        from .components import group
        return group(self,id,members)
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
        if kind not in PLUGINS and kind not in ("verilog","verilog_seq","subsystem","waveform"): raise ValidationError("This block does not accept source")
        ext=".csv" if kind=="waveform" else ".json" if kind=="subsystem" else ".v" if kind in ("verilog","verilog_seq") else ".py" if kind.startswith("python") else ".c"
        source=Path(file).resolve()
        if source.suffix.lower()!=ext or not source.is_file(): raise ValidationError(f"Expected an existing {ext} source")
        if not INDEX.fullmatch(id) or any(n["id"]==id for n in self.data["nodes"]):
            raise ValidationError(f"Invalid or duplicate component {id}")
        dest=self.root/"components"/(id+ext) if kind=="subsystem" else self.root/"src"/CATALOG[kind][2]/(id+ext)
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
    def referenced_sources(self,*,allow_missing=False):
        """Yield project-relative source names and paths, including nested definitions."""
        pending=list(self.data["nodes"])
        expanded=set()
        while pending:
            node=pending.pop()
            if not isinstance(node,dict) or not isinstance(node.get("params"),dict):
                continue
            name=node["params"].get("source")
            if not name:continue
            try:
                path=safe_source(self.root,name)
            except ValidationError:
                if allow_missing:continue
                raise
            yield name,path
            if node.get("kind")!="subsystem" or path in expanded:continue
            expanded.add(path)
            # An unfinished draft may have an invalid component. Elaboration
            # handles its diagnostics; the component file itself still counts.
            try:
                definition=json.loads(path.read_text())
            except ValueError:
                continue
            if isinstance(definition,dict) and isinstance(definition.get("nodes"),list):
                pending.extend(definition["nodes"])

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
        for source,src in self.referenced_sources():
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
        from .graph import elaborate
        return elaborate(self,policy)
    def check(self,policy=None):
        return self.elaborate(policy)[2]
    def build(self,policy=None,trust=False,*,record=False,replay=None):
        from .sim import Simulation
        return Simulation(self,policy,trust,record=record,replay=replay)
