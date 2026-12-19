"""Bit vector declarations, taps and explicit width rules."""
import re
from .project import ValidationError

def split(endpoint):
    m=re.fullmatch(r"([^\[\]]+)(?:\[(\d+)(?:(?:\.\.|:)(\d+))?\])?",endpoint)
    if not m:raise ValidationError(f"Invalid signal endpoint {endpoint}")
    if m[2] is None:return m[1],None
    hi=int(m[2]);lo=int(m[3] or m[2])
    if not 0<=lo<=hi<64:raise ValidationError(f"Invalid descending bit range {endpoint}")
    return m[1],(hi,lo)

def suffix(selection):
    return "" if selection is None else f"[{selection[0]}..{selection[1]}]"

def width(value,label="signal"):
    if isinstance(value,str):
        value=value.strip()
        if value.startswith("[")!=value.endswith("]"):raise ValidationError(f"{label}: invalid vector declaration")
        m=re.fullmatch(r"\[?(\d+)(?:\.\.|:)(\d+)\]?",value)
        if m:
            hi,lo=map(int,m.groups())
            if lo!=0:raise ValidationError(f"{label}: bus declaration must end at bit 0")
            value=hi+1
        elif value.isdecimal():value=int(value)
    if type(value)!=int or not 1<=value<=64:raise ValidationError(f"{label}: width must be 1..64")
    return value

def input_spec(n,port):
    from .project import REAL
    k=n["kind"];p=n["params"];w=n["width"]
    if "port_specs" in n:return n["port_specs"][port]
    if port=="clk":return ("clock",1)
    if (k in REAL and k not in ("dac","sampled_dac")) or k in ("adc","sampled_adc"):return ("real",64)
    if k in ("dac","sampled_dac"):return ("uint",width(p.get("width",12 if k=="sampled_dac" else 8)))
    if port in ("irq","reset") or (k in ("register_enable","reset_register","reset_counter") and port=="b"):
        return ("uint",1)
    if k=="ram":
        w=max(1,(n["param"]-1).bit_length()) if port in ("b","c") else 1 if port=="d" else w
    elif k=="fifo" and port in ("b","c"):w=1
    elif k in ("mux","mac") and port=="c":w=1
    elif k in ("equal","less_than","signed_less_than","slice","zero_extend","sign_extend","pwm","fir"):w=n["input_width"]
    elif k=="concat":w=n["a_width"] if port=="a" else n["b_width"]
    elif k=="rom":w=max(1,(n["param"]-1).bit_length())
    elif k in ("shift_register","synchronizer","edge_detect"):w=1
    return ("uint",w)

def describe_interfaces(nodes,root,stack=()):
    """Best-effort port metadata for incomplete project/component drafts."""
    import json
    from .project import safe_source
    from .ip import describe
    result={}
    for n in nodes:
        try:
            if n["kind"]!="subsystem":
                result[n["id"]]=describe(n,root);continue
            path=safe_source(root,n["params"]["source"])
            if path in stack or len(stack)>=16:continue
            d=json.loads(path.read_text())
            inner=describe_interfaces(d["nodes"],root,(*stack,path))
            inputs=d["ports"].get("inputs",{});outputs=d["ports"].get("outputs",{})
            def extent(endpoint,direction):
                base,selection=split(endpoint);key,_,port=base.rpartition(".")
                if selection:return selection[0]-selection[1]+1
                m=inner[key][direction]
                if port=="out" and port not in m and len(m)==1:return next(iter(m.values()))
                return m[port]
            info=dict(ports=list(inputs),outputs=list(outputs),inputs={},widths={},input_types={},output_types={},fixed_inputs={},fixed_outputs={})
            def metadata(endpoint,group):
                base,selection=split(endpoint);key,_,port=base.rpartition(".")
                if selection:return "uint",None
                obj=inner[key];typ=obj.get("input_types" if group=="inputs" else "output_types",{}).get(port,"uint")
                fmt=obj.get("fixed_inputs" if group=="inputs" else "fixed_outputs",{}).get(port)
                return typ,fmt
            for port,endpoint in inputs.items():
                try:
                    end=endpoint[0] if isinstance(endpoint,list) else endpoint
                    info["inputs"][port]=extent(end,"inputs");typ,fmt=metadata(end,"inputs");info["input_types"][port]=typ
                    if fmt:info["fixed_inputs"][port]=fmt
                except (KeyError,IndexError,ValidationError):pass
            for port,endpoint in outputs.items():
                try:
                    info["widths"][port]=extent(endpoint,"widths");typ,fmt=metadata(endpoint,"outputs");info["output_types"][port]=typ
                    if fmt:info["fixed_outputs"][port]=fmt
                except (KeyError,ValidationError):pass
            result[n["id"]]=info
        except (ValueError,KeyError,TypeError,OSError,AttributeError):continue
    return result
