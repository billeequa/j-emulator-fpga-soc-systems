"""Bounded scalar measurements and assertions for agent workflows."""
import math
from .analysis import bindings, metrics
from .math_expr import Expression
from .project import ValidationError, ticks, _number
from .signals import split
from .execution import TRACE_CELLS

METRICS=("minimum","maximum","mean","rms","final","peak_to_peak","rms_error","max_abs_error",
         "overshoot","settling_time_ps","latency_ps","first_violation_ps","fraction_nonzero")

def prepare(config):
    b=bindings(config);names=set(b)|{"time","time_ps"}
    actions=config.get("measurements")
    if not isinstance(actions,list) or not 1<=len(actions)<=64:raise ValidationError("Provide 1..64 measurements")
    definitions=[];ids=set()
    for m in actions:
        if not isinstance(m,dict) or not isinstance(m.get("id"),str) or not m["id"] or m["id"] in ids:raise ValidationError("Unique measurement id required")
        ids.add(m["id"]);kind=m.get("metric")
        if kind not in METRICS:raise ValidationError(f"Unknown metric {kind}")
        if "expression" not in m or not isinstance(m["expression"],str) or not m["expression"]:raise ValidationError(f"{m['id']}: expression is required")
        expr=Expression(m["expression"],names)
        ref=Expression(m["reference"],names) if "reference" in m else None
        if kind=="latency_ps" and ref is None:raise ValidationError("Latency requires reference expression")
        if kind in ("rms_error","max_abs_error","settling_time_ps","overshoot") and ref is None and "target" not in m:raise ValidationError(f"{kind} requires target or reference")
        if kind=="settling_time_ps" and _number(m.get("tolerance"),"tolerance")<0:raise ValidationError("Tolerance must be nonnegative")
        if kind=="overshoot" and m.get("direction","rising") not in ("rising","falling"):raise ValidationError("Invalid overshoot direction")
        if kind=="latency_ps":_number(m.get("threshold",.5),"threshold")
        if "target" in m:_number(m["target"],"target")
        if kind=="first_violation_ps" and not any(k in m for k in ("lower","upper")):raise ValidationError("Violation needs lower or upper")
        for k in ("lower","upper","minimum","maximum"):
            if k in m:_number(m[k],k)
        for lo,hi in (("lower","upper"),("minimum","maximum")):
            if lo in m and hi in m and m[lo]>m[hi]:raise ValidationError("Inverted measurement limits")
        window=m.get("window",{})
        if not isinstance(window,dict):raise ValidationError("window must be object")
        lo=ticks(window.get("start",0));hi=ticks(window["end"]) if "end" in window else None
        if hi is not None and hi<lo:raise ValidationError("Inverted measurement window")
        definitions.append((m,expr,ref,lo,hi))
    return b,definitions,validate_decode(config,b)

def validate_decode(config,b):
    decode=config.get("decode",{})
    if not isinstance(decode,dict) or any(k not in b or not isinstance(f,dict) for k,f in decode.items()):raise ValidationError("decode must map binding names to formats")
    for k,f in decode.items():
        w=f.get("width");frac=f.get("fraction",0);sign=f.get("signed",False)
        if type(w)!=int or not 1<=w<=64 or type(frac)!=int or not 0<=frac<=w or type(sign)!=bool:raise ValidationError(f"Invalid decode format {k}")
    return decode

def check_decode(sim,b,decode):
    for k,sig in b.items():
        base,sel=split(sig);n=sim.nodes[sim._id(base)]
        if k in decode and (n["type"]!="uint" or decode[k]["width"]!=(sel[0]-sel[1]+1 if sel else n["width"])):raise ValidationError(f"{k}: decode width/type mismatch")

def decode_word(x,f):
    if type(x)!=int or not 0<=x<2**f["width"]:raise ValidationError("Decode requires raw unsigned word of declared width")
    w=f["width"]
    if f.get("signed") and x>=1<<(w-1):x-=1<<w
    fraction=f.get("fraction",0)
    return x/(1<<fraction) if fraction else x

def evaluate(config,rows):
    b,definitions,decode=prepare(config)
    if not isinstance(rows,list) or not rows or len(rows)*(1+len(b))>TRACE_CELLS:raise ValidationError("Measurement requires bounded trace")
    times=[ticks(r["time_ps"]) for r in rows];origin=times[0]
    if any(t<=s for s,t in zip(times,times[1:])):raise ValidationError("Measurement requires strictly increasing timestamps")
    env=[{"time_ps":t,"time":(t-origin)*1e-12,**{k:decode_word(r[v],decode[k]) if k in decode else r[v] for k,v in b.items()}} for t,r in zip(times,rows)]
    results=[]
    for m,expr,ref,lo,hi in definitions:
        indices=[i for i,t in enumerate(times) if lo<=t-origin and (hi is None or t-origin<=hi)]
        if not indices:raise ValidationError(f"{m['id']}: measurement window has no samples")
        ts=[times[i] for i in indices];values=[expr(env[i]) for i in indices];kind=m["metric"];details={}
        if kind in ("minimum","maximum","mean","rms"):value=metrics(values)[kind]
        elif kind=="final":value=values[-1]
        elif kind=="peak_to_peak":value=max(values)-min(values)
        elif kind=="fraction_nonzero":value=sum(v!=0 for v in values)/len(values)
        elif kind=="first_violation_ps":
            j=next((j for j,v in enumerate(values) if v<m.get("lower",-math.inf) or v>m.get("upper",math.inf)),None)
            value=ts[j]-origin if j is not None else None
            details.update(first_violation_value=values[j] if j is not None else None,first_violation_time_ps=ts[j] if j is not None else None)
        else:
            refs=[ref(env[i]) for i in indices] if ref else [m.get("target",0)]*len(indices)
            if kind=="latency_ps":
                threshold=m.get("threshold",.5)
                def cross(xs):return next((ts[j] for j in range(1,len(xs)) if xs[j-1]<threshold<=xs[j]),None)
                start,end=cross(refs),cross(values)
                value=end-start if start is not None and end is not None and end>=start else None
                details.update(reference_crossing_ps=start,signal_crossing_ps=end)
            else:
                errs=[a-b for a,b in zip(values,refs)]
                if kind=="rms_error":value=metrics(errs)["rms"]
                elif kind=="max_abs_error":value=max(map(abs,errs))
                elif kind=="overshoot":value=max(0,max(errs) if m.get("direction","rising")=="rising" else -min(errs))
                elif kind=="settling_time_ps":
                    last=max((j for j,e in enumerate(errs) if abs(e)>m["tolerance"]),default=-1)
                    value=ts[last+1]-origin if last+1<len(ts) else None
                    details["within_tolerance_at_end"]=value is not None
        if value is not None and not math.isfinite(value):raise ValidationError("Nonfinite measurement result")
        limits={k:m[k] for k in ("minimum","maximum") if k in m}
        passed=(value is not None and limits.get("minimum",-math.inf)<=value<=limits.get("maximum",math.inf)) if limits else (value is None if kind=="first_violation_ps" else value is not None)
        results.append({"id":m["id"],"metric":kind,"value":value,"samples":len(indices),"window_ps":[ts[0]-origin,ts[-1]-origin],"limits":limits,"passed":passed,**details})
    intervals=[t-s for s,t in zip(times,times[1:])]
    return {"passed":all(r["passed"] for r in results),"samples":len(rows),"origin_ps":origin,"end_time_ps":times[-1],
            "max_sample_interval_ps":max(intervals,default=0),"measurements":results,
            "note":"Sampled observations, no guarantee of between-sample behavior; settling only through end of selected window"}

def acquire(sim,config,*,duration=None,sample_period=None,max_events=100000):
    from .execution import Probes,check_max_events,mark_preflight
    from .project import MAX_TIME
    try:
        check_max_events(max_events)
        b,definitions,decode=prepare(config)
        d=ticks(duration if duration is not None else config.get("duration","100ns"))
        if sim.time_ps+d>MAX_TIME:raise ValidationError("Time overflow")
        period=sample_period if sample_period is not None else config.get("sample_period")
        dt=ticks(period) if period is not None else None
        if dt==0:raise ValidationError("Sample period must be positive")
        for m,_,_,lo,hi in definitions:
            if lo>d or hi is not None and hi>d:raise ValidationError(f"{m['id']}: window outside acquisition")
            if dt and not any(lo<=t<=(hi if hi is not None else d) for t in (min(d,((lo+dt-1)//dt)*dt),d)):
                raise ValidationError(f"{m['id']}: window contains no samples")
        Probes(sim,list(dict.fromkeys(b.values())))
        check_decode(sim,b,decode)
        cap=100001
        if dt is not None:
            count=1+(d+dt-1)//dt
            if count>cap or count*(1+len(b))>TRACE_CELLS:
                raise ValidationError("Measurement grid exceeds trace limit")
    except ValidationError as exc:
        raise mark_preflight(exc,sim) from None
    trace=sim.run(d,list(dict.fromkeys(b.values())),sample_period=dt,max_events=max_events,max_samples=cap)
    return trace,evaluate(config,trace)
