"""Explicit Q formats, validation and independent exact arithmetic helpers."""
from fractions import Fraction
from .project import ValidationError, _uint, _number
from .signals import width

# Native operation numbers; keep in sync with fixed.c.
OPS = {"fixed_from_bits":0,"fixed_to_bits":0,"fixed_cast":1,"fixed_from_real":2,
       "fixed_to_real":3,"fixed_add":4,"fixed_subtract":5,"fixed_multiply":6,
       "fixed_divide":7,"fixed_negate":8,"fixed_abs":9,"fixed_fir":10,"fixed_pi":11,"fixed_sqrt":12,"fixed_iir":13}
ROUND = {"nearest_even":0,"toward_zero":1,"floor":2}
OVERFLOW = {"saturate":0,"wrap":1}
BINARY = {"fixed_add","fixed_subtract","fixed_multiply","fixed_divide"}
STATEFUL = {"fixed_fir","fixed_pi","fixed_iir"}
FLAGS = ["overflow","inexact","divide_by_zero","valid","domain_error"]
KINDS = set(OPS)|{"fixed_constant"}

def format_of(p,label):
    if not isinstance(p,dict):raise ValidationError(f"{label}: expected fixed format object")
    w=width(p.get("width",16),label);f=p.get("fraction",min(12,w-1));s=p.get("signed",True)
    if w>32 or type(f)!=int or not 0<=f<=w or type(s)!=bool:
        raise ValidationError(f"{label}: fixed format requires width 1..32, fraction 0..width, boolean signed")
    return {"width":w,"fraction":f,"signed":s}

def packed(f):return f["width"]|(f["fraction"]<<8)|(int(f["signed"])<<16)
def bounds(f):
    n=1<<(f["width"]-int(f["signed"]))
    return (-n if f["signed"] else 0,n-1)

def decode(raw,fmt):
    """Return an exact Fraction for a two's-complement raw word."""
    w=fmt["width"];raw=_uint(raw,w,"raw fixed word")
    if fmt["signed"] and raw&(1<<(w-1)):raw-=1<<w
    return Fraction(raw,1<<fmt["fraction"])

def encode(value,fmt,rounding="nearest_even",overflow="saturate"):
    """Independent reference: rational arithmetic, returns raw word and flags."""
    x=Fraction(value)*(1<<fmt["fraction"])
    if rounding=="nearest_even":q=round(x)
    elif rounding=="toward_zero":q=int(x)
    elif rounding=="floor":q=x.__floor__()
    else:raise ValidationError("Unknown fixed rounding")
    lo,hi=bounds(fmt);over=not lo<=q<=hi;inexact=x!=q
    if overflow=="saturate":q=max(lo,min(hi,q))
    elif overflow!="wrap":raise ValidationError("Unknown fixed overflow policy")
    return q&((1<<fmt["width"])-1),{"overflow":over,"inexact":inexact}

def ports(kind):
    if kind=="fixed_constant":return []
    a=["a","b"] if kind in BINARY else ["a","b","c"] if kind=="fixed_pi" else ["a"]
    return a if kind in ("fixed_from_bits","fixed_to_bits","fixed_to_real") else a+["clk"]

def outputs(kind):return FLAGS if kind in OPS else []

def configure(n):
    k=n["kind"]
    if k not in KINDS:return
    p=n["params"];label=n["id"];out=format_of(p,label)
    a=format_of(p.get("input_format",out),label+".a")
    b=format_of(p.get("b_format",out),label+".b")
    rounding=p.get("rounding","nearest_even");overflow=p.get("overflow","saturate")
    if rounding not in ROUND or overflow not in OVERFLOW:raise ValidationError(f"{label}: invalid rounding/overflow policy")
    latency=p.get("latency_cycles",1 if k in STATEFUL else 0)
    if type(latency)!=int or not 0<=latency<=4096 or k in STATEFUL and latency<1:
        raise ValidationError(f"{label}: latency_cycles must be 0..4096 (1+ for stateful DSP)")
    if k in ("fixed_constant","fixed_from_bits","fixed_to_bits","fixed_to_real") and latency:
        raise ValidationError(f"{label}: use fixed_cast for registered conversion")
    n.update(width=64 if k=="fixed_to_real" else out["width"],type="real" if k=="fixed_to_real" else "uint",
             ports=[port for port in ports(k) if port!="clk" or latency],clock_port="clk" if latency else None)
    n["fixed_inputs"]={}
    if latency:
        n["ports"]+=["reset","enable"];n["optional_ports"]=["reset","enable"]
    if k not in ("fixed_to_bits","fixed_to_real"):n["fixed_format"]=out
    if k=="fixed_constant":
        value=p.get("value",0);_number(value,label)
        raw,flags=encode(Fraction(str(value)),out,rounding,overflow)
        if flags["overflow"]:raise ValidationError(f"{label}: constant out of range")
        n.update(lowered="constant",initial=raw,fixed_details={"operation":k,"output":out,"raw_initial":raw,"constant_quantization":flags,"rounding":rounding,"overflow":overflow})
        return
    if k=="fixed_to_bits" and a!=out:raise ValidationError(f"{label}: to_bits must preserve format width")
    if k=="fixed_from_bits":a=out
    if k=="fixed_to_real":a=out
    n["port_specs"]={"a":("real",64) if k=="fixed_from_real" else ("uint",a["width"])}
    if k not in ("fixed_from_real","fixed_from_bits"):n["fixed_inputs"]["a"]=a
    if "b" in n["ports"]:
        n["port_specs"]["b"]=("uint",b["width"]);n["fixed_inputs"]["b"]=b
    if "c" in n["ports"]:
        n["port_specs"]["c"]=("uint",b["width"]);n["fixed_inputs"]["c"]=b
    if latency:n["port_specs"].update(clk=("clock",1),reset=("uint",1),enable=("uint",1))
    taps=[];coef=b
    if k in ("fixed_fir","fixed_iir"):
        coef=format_of(p.get("coefficient_format",out),label+".coefficient")
        coeff=p.get("coefficients")
        if k=="fixed_iir" and (a!=out or not isinstance(coeff,list) or len(coeff)!=3):
            raise ValidationError(f"{label}: IIR requires matching input/output formats and [b0,b1,a1] coefficients")
        if not isinstance(coeff,list) or not 1<=len(coeff)<=4096:raise ValidationError(f"{label}: FIR requires 1..4096 coefficients")
        for v in coeff:
            _number(v,label);raw,flags=encode(Fraction(str(v)),coef,rounding,overflow)
            if flags["overflow"]:raise ValidationError(f"{label}: coefficient out of range")
            taps.append(raw)
        if k=="fixed_iir" and abs(decode(taps[2],coef))>=1:
            raise ValidationError(f"{label}: quantized first-order IIR requires |a1| < 1")
        # Signed-magnitude accumulator has 64 magnitude bits; prove worst-case safe.
        total=sum(abs(decode(v,coef))*(1<<coef["fraction"]) for v in taps)*max(map(abs,bounds(a)))
        if total>2**64-1:raise ValidationError(f"{label}: FIR worst-case accumulator exceeds 64 magnitude bits")
    if k=="fixed_pi":
        if overflow!="saturate" or out["fraction"]>a["fraction"]+b["fraction"]:
            raise ValidationError(f"{label}: PI requires saturation and output fraction <= combined input fractions")
        # Bound both products plus integral state before accumulation.
        product=max(map(abs,bounds(a)))*max(map(abs,bounds(b)))
        shift=a["fraction"]+b["fraction"]-out["fraction"]
        maximum=(product+(1<<shift)-1)>>shift
        if 2*maximum+max(map(abs,bounds(out)))>2**64-1:
            raise ValidationError(f"{label}: PI intermediate bound exceeds 64 magnitude bits")
    details={"operation":k,"inputs":n["fixed_inputs"],"output":n.get("fixed_format"),
             "rounding":rounding,"overflow":overflow,"latency_cycles":latency}
    if taps:details["coefficients_raw"]=taps
    n.update(lowered="_fixed",param=max(0,latency-1)+(len(taps) if k=="fixed_fir" else 0),
             table=[OPS[k],packed(out),packed(a),packed(b),ROUND[rounding],OVERFLOW[overflow],latency,len(taps),packed(coef),*taps],
             fixed_details=details)

def resources(n,r,device):
    from .targets import dsp_tiles
    if n["kind"]=="fixed_constant":return
    k=n["kind"];q=n["table"];w=q[1]&255
    r["registers"]+=q[6]*(w+5)
    r["logic"]+=w if k not in ("fixed_from_bits","fixed_to_bits","fixed_from_real","fixed_to_real") else 0
    if k in ("fixed_multiply","fixed_pi","fixed_fir","fixed_iir"):
        r["dsp"]+=(q[7] if k in ("fixed_fir","fixed_iir") else 2 if k=="fixed_pi" else 1)*dsp_tiles(q[2]&255,q[8 if k in ("fixed_fir","fixed_iir") else 3]&255,device)
    if k=="fixed_fir":r["registers"]+=q[7]*(q[2]&255)
    if k=="fixed_pi":r["registers"]+=w
    if k=="fixed_iir":r["registers"]+=2*w
    if k in ("fixed_divide","fixed_sqrt"):r["logic"]+=w*w
