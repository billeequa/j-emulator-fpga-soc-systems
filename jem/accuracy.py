"""Independent numerical checks and user-supplied reference comparisons."""
import math
import hashlib
import json
from pathlib import Path
import tempfile
from .project import Project, ValidationError, ticks, _uint, _number
from .signals import split

def tolerances(config,default=(1e-9,1e-9)):
    if not isinstance(config,dict):raise ValidationError("Tolerance must be an object")
    a=_number(config.get("atol",default[0]),"atol")
    r=_number(config.get("rtol",default[1]),"rtol")
    if a<0 or r<0:raise ValidationError("Tolerances must be nonnegative")
    return a,r

def measure(samples):
    """Stable RMS, maximum and relative error for finite reference pairs."""
    pairs=list(samples)
    errors=[abs(actual-expected) for actual,expected in pairs]
    maximum=max(errors,default=0.0)
    rms=maximum*math.sqrt(math.fsum((v/maximum)**2 for v in errors)/len(errors)) if maximum and math.isfinite(maximum) else maximum
    rel=[e/abs(ref) for e,(_,ref) in zip(errors,pairs) if ref!=0]
    def finite(v):return v if math.isfinite(v) else None
    return {"samples":len(errors),"max_abs_error":finite(maximum),"rms_error":finite(rms),
            "max_relative_error":finite(max(rel,default=0.0))}

def digest_json(data):
    return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def verify(project,reference,*,trust=False,engine="auto",max_events=100_000):
    """Compare settled samples to an independent, time-indexed reference."""
    if not isinstance(reference,dict) or reference.get("schema")!=1 or not isinstance(reference.get("samples"),list) or not reference["samples"]:
        raise ValidationError("Reference requires schema=1 and nonempty samples")
    if len(reference["samples"])>100_000:raise ValidationError("Reference contains too many timestamps")
    if type(max_events)!=int or not 1<=max_events<=10**9:raise ValidationError("max_events must be 1..1000000000")
    default=tolerances(reference.get("tolerance",{}))
    failed=[];fail_count=0;count=0;by_signal={};events=0;engines=set()
    with project.build(trust=trust) as sim:
        initial=sim.state()["values"]
        sources={n["source"].relative_to(project.root).as_posix():hashlib.sha256(n["source"].read_bytes()).hexdigest()
                 for n in sim.nodes if n.get("source")}
        for row in reference["samples"]:
            if not isinstance(row,dict):raise ValidationError("Reference samples must be objects")
            target=ticks(row["time_ps"] if "time_ps" in row else row["time"])
            if target<sim.time_ps:raise ValidationError("Reference timestamps must be nondecreasing")
            if not isinstance(row.get("values"),dict) or not row["values"]:raise ValidationError("Reference sample needs values")
            if target>sim.time_ps:
                if events>=max_events:raise ValidationError("Verification event limit reached")
                sim.run(target-sim.time_ps,trace=False,engine=engine,max_events=max_events-events)
                events+=sim.last_run["events"];engines.add(sim.last_run["engine"])
            for name,expected in row["values"].items():
                if count>=200_000:raise ValidationError("Reference contains too many comparisons")
                config=expected if isinstance(expected,dict) else {"value":expected}
                value=config["value"];observed=sim.peek(name)
                base,selection=split(name);n=sim.nodes[sim._id(base)]
                if n["type"]=="real":
                    value=_number(value,name);atol,rtol=tolerances(config,default)
                    err=abs(observed-value);limit=atol+rtol*abs(value)
                    if not math.isfinite(limit):raise ValidationError("Tolerance overflow")
                    passed=err<=limit
                    by_signal.setdefault(name,[]).append((observed,value))
                else:
                    value=_uint(value,selection[0]-selection[1]+1 if selection else n["width"],name)
                    err=abs(observed-value);limit=0;passed=observed==value
                count+=1
                if not passed:
                    fail_count+=1
                    if len(failed)<32:
                        failed.append({"signal":name,"time_ps":target,"expected":value,"observed":observed,
                                       "absolute_error":err if isinstance(err,int) or math.isfinite(err) else None,
                                       "tolerance":limit})
        return {"passed":not fail_count,"comparisons":count,"failed":fail_count,"failures":failed,
                "omitted_failures":fail_count-len(failed),"metrics":{k:measure(v) for k,v in by_signal.items()},
                "final_time_ps":sim.time_ps,"events":events,"engines":sorted(engines),
                "configuration":{"project_sha256":digest_json(project.data),"reference_sha256":digest_json(reference),
                                 "direct_source_sha256":sources,"clocks":sim.report["clocks"],
                                 "solvers":sim.report["solvers"],"initial_values":initial,
                                 "default_tolerance":{"atol":default[0],"rtol":default[1]}}}

def _relaxation(path,period):
    p=Project.new(path).add("clock","clk",period=period).add("real_constant","one",value=1)
    p.add("real_subtract","drive").add("integrator","euler")
    p.connect("one.out","drive.a").connect("euler.out","drive.b").connect("drive.out","euler.a")
    p.add("linear_state","exact",coefficient=-1,gain=1)
    p.add("state_space","rk4",A=[[-1]],B=[1],x0=[0])
    for block in ("euler","exact","rk4"):p.connect("clk.out",block+".clk")
    for block in ("exact","rk4"):p.connect("one.out",block+".a")
    return p

def numerical_report():
    """Small analytic verification suite; no external dependencies or plugins."""
    steps=("100ms","50ms","25ms","12.5ms")
    levels=[]
    with tempfile.TemporaryDirectory(prefix="jem-accuracy-") as d:
        root=Path(d)
        for period in steps:
            p=_relaxation(root/"relax",period)
            with p.build() as sim:
                trace=sim.run("1s",["euler","exact","rk4"],sample_period=period)
                metrics={k:measure((r[k],-math.expm1(-r["time_ps"]*1e-12)) for r in trace) for k in ("euler","exact","rk4")}
                levels.append({"step_ps":ticks(period),"metrics":metrics})
        orders={}
        for name in ("euler","rk4"):
            errors=[r["metrics"][name]["max_abs_error"] for r in levels]
            orders[name]=[math.log2(a/b) if a and b else None for a,b in zip(errors,errors[1:])]
        p=Project.new(root/"osc").add("clock","clk",period="10ms").add("real_constant","zero",value=0)
        p.add("state_space","osc",A=[[0,1],[-1,0]],B=[0,0],x0=[1,0])
        p.connect("zero.out","osc.a").connect("clk.out","osc.clk")
        with p.build() as sim:
            trace=sim.run("10s",["osc.x0","osc.x1"],sample_period="10ms")
            osc={k:measure((r[k],f(r["time_ps"]*1e-12)) for r in trace) for k,f in
                 (("osc.x0",math.cos),("osc.x1",lambda t:-math.sin(t)))}
            energy_error=max(abs(r["osc.x0"]**2+r["osc.x1"]**2-1) for r in trace)
    checks={"exact_relaxation":all(r["metrics"]["exact"]["max_abs_error"]<=1e-12 for r in levels),
            "euler_order":all(x is not None and .9<=x<=1.2 for x in orders["euler"]),
            "rk4_order":all(x is not None and 3.8<=x<=4.2 for x in orders["rk4"]),
            "oscillator_10s":all(m["max_abs_error"]<=1e-8 for m in osc.values()),
            "oscillator_energy":energy_error<=1e-8}
    return {"passed":all(checks.values()),"checks":checks,"relaxation":levels,"observed_order":orders,
            "oscillator":osc,"max_norm_squared_error":energy_error,
            "reference":"analytic scalar relaxation and harmonic oscillator; binary64, held inputs"}
