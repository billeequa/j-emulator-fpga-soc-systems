"""Stable bounded-memory scalar accumulators for long traces."""
import math
from .project import ValidationError,ticks

class Stats:
    def __init__(self,moments=True):
        self.moments=moments;self.n=0;self.minimum=None;self.maximum=None;self.scale=0;self.total=0.;self.squares=0.;self.compensation=0.
    def add(self,v):
        if not math.isfinite(v):raise ValidationError("Nonfinite sample or error")
        self.n+=1
        self.minimum=v if self.minimum is None else min(v,self.minimum)
        self.maximum=v if self.maximum is None else max(v,self.maximum)
        if not self.moments:return
        a=abs(v)
        if a>self.scale:
            ratio=self.scale/a;self.total*=ratio;self.compensation*=ratio;self.squares*=ratio*ratio;self.scale=a
        if self.scale:
            x=v/self.scale
            # Compensated accumulation in scaled units avoids overflow.
            y=x-self.compensation;t=self.total+y;self.compensation=(t-self.total)-y;self.total=t
            self.squares+=x*x
    def result(self):
        if not self.n:raise ValidationError("No samples in window")
        r={"samples":self.n,"minimum":self.minimum,"maximum":self.maximum}
        if self.moments:r.update(mean=self.scale*(self.total/self.n),rms=self.scale*math.sqrt(self.squares/self.n))
        return r

def measure(config,rows):
    """One pass through arbitrarily long input; same measurement schema."""
    from .measurement import prepare,decode_word
    b,definitions,decode=prepare(config)
    accum=[{"stats":Stats(m["metric"] in ("mean","rms")),"errors":Stats(m["metric"]=="rms_error"),"first":None,"last":None,"value":None,"nonzero":0,
            "previous":None,"previous_ref":None,"cross":None,"cross_ref":None,"violation":None,"violation_value":None,
            "settled":None} for m,*_ in definitions]
    origin=None;previous=None;interval=0;count=0
    for row in rows:
        t=ticks(row["time_ps"])
        if previous is not None:
            if t<=previous:raise ValidationError("Measurement requires strictly increasing timestamps")
            interval=max(interval,t-previous)
        if origin is None:origin=t
        previous=t;count+=1
        env={"time_ps":t,"time":(t-origin)*1e-12,**{k:decode_word(row[v],decode[k]) if k in decode else row[v] for k,v in b.items()}}
        for (m,expr,ref,lo,hi),a in zip(definitions,accum):
            rel=t-origin
            if rel<lo or hi is not None and rel>hi:continue
            value=expr(env);kind=m["metric"];a["stats"].add(value);a["nonzero"]+=value!=0
            if a["first"] is None:a["first"]=rel
            a["last"]=rel;a["value"]=value
            if kind=="first_violation_ps" and a["violation"] is None and not m.get("lower",-math.inf)<=value<=m.get("upper",math.inf):
                a["violation"]=t;a["violation_value"]=value
            if kind=="latency_ps":
                reference=ref(env);th=m.get("threshold",.5)
                if a["cross"] is None and a["previous"] is not None and a["previous"]<th<=value:a["cross"]=t
                if a["cross_ref"] is None and a["previous_ref"] is not None and a["previous_ref"]<th<=reference:a["cross_ref"]=t
                a["previous"]=value;a["previous_ref"]=reference
            if kind in ("rms_error","max_abs_error","overshoot","settling_time_ps"):
                error=value-(ref(env) if ref else m["target"]);a["errors"].add(error)
                if kind=="settling_time_ps":
                    if abs(error)>m["tolerance"]:a["settled"]=None
                    elif a["settled"] is None:a["settled"]=rel
    if not count:raise ValidationError("Empty trace")
    out=[]
    for (m,_,_,_,_),a in zip(definitions,accum):
        try:stats=a["stats"].result()
        except ValidationError as e:raise ValidationError(f"{m['id']}: measurement window has no samples") from e
        kind=m["metric"];details={}
        if kind in ("minimum","maximum","mean","rms"):v=stats[kind]
        elif kind=="final":v=a["value"]
        elif kind=="peak_to_peak":v=stats["maximum"]-stats["minimum"]
        elif kind=="fraction_nonzero":v=a["nonzero"]/stats["samples"]
        elif kind=="first_violation_ps":
            v=a["violation"]-origin if a["violation"] is not None else None
            details.update(first_violation_time_ps=a["violation"],first_violation_value=a["violation_value"])
        elif kind=="latency_ps":
            x,y=a["cross_ref"],a["cross"];v=y-x if x is not None and y is not None and y>=x else None
            details.update(reference_crossing_ps=x,signal_crossing_ps=y)
        elif kind=="settling_time_ps":
            v=a["settled"];details["within_tolerance_at_end"]=v is not None
        else:
            err=a["errors"].result()
            if kind=="rms_error":v=err["rms"]
            elif kind=="max_abs_error":v=max(abs(err["minimum"]),abs(err["maximum"]))
            else:v=max(0,err["maximum"] if m.get("direction","rising")=="rising" else -err["minimum"])
        if v is not None and not math.isfinite(v):raise ValidationError("Nonfinite measurement")
        limits={k:m[k] for k in ("minimum","maximum") if k in m}
        passed=v is not None and limits.get("minimum",-math.inf)<=v<=limits.get("maximum",math.inf) if limits else (v is None if kind=="first_violation_ps" else v is not None)
        out.append({"id":m["id"],"metric":kind,"value":v,"samples":stats["samples"],"window_ps":[a["first"],a["last"]],"limits":limits,"passed":passed,**details})
    return {"passed":all(r["passed"] for r in out),"samples":count,"origin_ps":origin,"end_time_ps":previous,
            "max_sample_interval_ps":interval,"measurements":out,"note":"Sampled observations; one-pass scaled mean/RMS, no between-sample or future settling guarantee"}
