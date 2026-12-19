"""Configuration and public ports for the external signal library."""
import csv
import hashlib
import struct
from .project import ValidationError, _number, _uint, ticks, safe_source
from .clocks import quantity, FREQ
from .signals import width

RF = {"generator","waveform","modulator","noise","real_delay","real_fir","real_iir",
      "sampled_adc","sampled_dac","real_clip","real_sin","real_cos","real_hypot","real_atan2",
      "iq_multiply","iq_rotate","iq_conjugate","iq_polar","iq_cartesian","real_expression"}
IQ={"iq_multiply","iq_rotate","iq_conjugate","iq_polar","iq_cartesian"}
WAVES=["sine","square","triangle","saw","pulse","chirp"]
BUFFERED={"real_delay","real_fir","real_iir","sampled_adc","sampled_dac"}

def bits(v):return struct.unpack("=Q",struct.pack("=d",v))[0]
def integer(v,lo,hi,label):
    if type(v)!=int or not lo<=v<=hi:raise ValidationError(f"{label}: expected integer {lo}..{hi}")
    return v

def extra_outputs(kind,params):
    if kind=="sampled_adc":return {"valid":("uint",1)}
    if kind in IQ:return {"phase" if kind=="iq_polar" else "q":("real",64)}
    return {}

def configure(n,root=None):
    k=n["kind"];p=n["params"];id=n["id"]
    if k not in RF:return
    def num(key,default):return _number(p.get(key,default),id+"."+key)
    def pack(*values):return [bits(v) for v in values]
    if k in ("generator","modulator"):
        wave=p.get("wave","sine")
        if wave not in WAVES or (k=="modulator" and wave=="chirp"):raise ValidationError(f"{id}: unsupported waveform")
        duty=num("duty",.5)
        if not 0<=duty<=1:raise ValidationError(f"{id}: duty must be 0..1")
        f=quantity(p.get("frequency","1MHz"),FREQ,"hz","frequency")
        if not 0<=f<=500_000_000_000:raise ValidationError(f"{id}: frequency outside 0..500 GHz")
        if "pulse_width" in p:
            duty=float(f*ticks(p["pulse_width"])/10**12)
            if not 0<=duty<=1:raise ValidationError("Pulse width exceeds period")
        ratio=f/10**12
        if ratio.denominator>=2**64 or ratio.numerator>=2**64:raise ValidationError(f"{id}: phase ratio exceeds 64 bits")
        sweep=ticks(p.get("sweep_duration","1ms"))
        end=quantity(p.get("end_frequency",p.get("frequency","1MHz")),FREQ,"hz","end frequency")
        if not 0<=end<=500_000_000_000 or (wave=="chirp" and not sweep):raise ValidationError(f"{id}: invalid chirp")
        delay=ticks(p.get("delay",0))
        n.update(param=WAVES.index(wave),period=ratio.numerator,first=ratio.denominator,
                 half=sweep,half_rem=delay,table=pack(num("amplitude",1),num("offset",0),num("phase",0),duty,float(f),float(end)))
    elif k=="waveform":
        points=p.get("points")
        if "source" in p and root is not None:
            path=safe_source(root,p["source"]);n["source"]=path
            if path.stat().st_size>16_000_000:raise ValidationError("Waveform CSV too large")
            with path.open(newline="") as file:
                points=[[row["time_ps"],float(row["value"])] for row in csv.DictReader(file)]
        if points is None and root is None:points=[[0,0]]
        if not isinstance(points,list) or not 1<=len(points)<=100000:raise ValidationError(f"{id}: waveform requires 1..100000 points")
        table=[];old=-1
        for pair in points:
            if not isinstance(pair,list) or len(pair)!=2:raise ValidationError("Waveform point must be [time,value]")
            t=ticks(pair[0]);v=_number(pair[1],id)
            if t<=old:raise ValidationError("Waveform times must strictly increase")
            old=t;table.extend((t,bits(v)))
        mode=p.get("interpolation","hold")
        if mode not in ("hold","linear"):raise ValidationError("Use hold or linear interpolation")
        n.update(param=len(points),frac_bits=int(mode=="linear"),table=table)
    elif k=="noise":
        mode=p.get("distribution","normal")
        if mode not in ("normal","uniform"):raise ValidationError("Use normal or uniform noise")
        amp=num("amplitude",1)
        if amp<0:raise ValidationError("Noise amplitude must be nonnegative")
        n.update(param=_uint(p.get("seed",int.from_bytes(hashlib.sha256(id.encode()).digest()[:8],"big")),64,id),frac_bits=int(mode=="normal"),table=pack(amp,num("offset",0)))
    elif k in BUFFERED:
        if k=="real_fir":
            coeff=p.get("coefficients",[1])
            if not isinstance(coeff,list) or not 1<=len(coeff)<=4096:raise ValidationError("Real FIR requires 1..4096 coefficients")
            n.update(param=len(coeff),table=pack(*[_number(v,id) for v in coeff]))
        elif k=="real_iir":
            b=p.get("b",[1]);a=p.get("a",[1])
            if not isinstance(a,list) or not isinstance(b,list) or not 1<=len(a)<=64 or not 1<=len(b)<=64:raise ValidationError("IIR coefficient arrays must have 1..64 terms")
            a=[_number(v,id) for v in a];b=[_number(v,id) for v in b]
            if a[0]==0:raise ValidationError("IIR a[0] must be nonzero")
            size=max(len(a),len(b))
            n.update(param=size,table=pack(*[_number(v/a[0],id) for v in b+[0]*(size-len(b))],*[_number(v/a[0],id) for v in a+[0]*(size-len(a))]))
        elif k=="real_delay":
            if "delay" in p and "cycles" in p:raise ValidationError("Specify delay or cycles, not both")
            n["param"]=integer(p.get("cycles",0 if "delay" in p else 1),0,100000,id)
        else:
            w=width(p.get("width",12),id)
            if w>32:raise ValidationError("Sampled converter resolution must be 1..32")
            low,high=num("minimum",-1),num("maximum",1)
            if not low<high or high-low==float("inf"):raise ValidationError("Invalid converter range")
            encoding=p.get("encoding","offset_binary")
            if encoding not in ("offset_binary","twos_complement"):raise ValidationError("Invalid converter encoding")
            noise=num("noise_rms",0)
            if noise<0:raise ValidationError("Converter noise must be nonnegative")
            seed=_uint(p.get("seed",int.from_bytes(hashlib.sha256(id.encode()).digest()[:8],"big")),64,id)
            n.update(input_width=w,frac_bits=int(encoding=="twos_complement"),
                     param=integer(p.get("latency_cycles",1),0,100000,id),
                     table=[*pack(low,high,num("gain",1),num("offset",0),noise),seed])
    elif k=="real_clip":
        low,high=num("minimum",-1),num("maximum",1)
        if low>high:raise ValidationError("Invalid clipping range")
        n["table"]=pack(low,high)
    elif k=="real_expression":
        from .math_expr import Expression
        n["expression"]=Expression(p.get("expression","a"),{"a","b","t"})
