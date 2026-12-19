"""Small repeatable scripted experiment runner, independent of presentation."""
from itertools import product
import copy
import math
from .project import Project,ValidationError,ticks,_number,_uint
from .accuracy import tolerances,measure
from .signals import split

def _capture_comparison(sim, comparison):
    """Resolve defaults and literal width for the current sweep case."""
    name = comparison["actual"]
    base, selection = split(name)
    node = sim.nodes[sim._id(base)]
    real = node["type"] == "real"
    atol, rtol = tolerances(comparison) if real else tolerances(comparison, (0, 0))
    result = {**comparison, "atol": atol, "rtol": rtol}
    if "expected" in comparison:
        value = comparison["expected"]
        width = selection[0] - selection[1] + 1 if selection else node["width"]
        result["expected"] = _number(value, name) if real else _uint(value, width, name)
    return result

def experiment(project,config,*,trust=False):
    if not isinstance(config,dict) or config.get("schema",1)!=1:raise ValidationError("Experiment schema must be 1")
    axes=config.get("sweep",{})
    if not isinstance(axes,dict) or any(not isinstance(v,list) or not v for v in axes.values()):raise ValidationError("Sweep axes must contain nonempty arrays")
    cases=1
    for axis in axes.values():cases*=len(axis)
    if cases>128:raise ValidationError("Sweep exceeds 128 cases")
    actions=config.get("events",[])
    if not isinstance(actions,list) or len(actions)>1000 or any(not isinstance(a,dict) for a in actions):raise ValidationError("Invalid experiment events")
    checks=config.get("checks",[])
    if not isinstance(checks,list) or len(checks)>1000:raise ValidationError("Invalid experiment checks")
    timeline=[]
    for a in actions:timeline.append((ticks(a.get("time_ps",a.get("time"))),0,a))
    for a in checks:timeline.append((ticks(a.get("time_ps",a.get("time"))),1,a))
    timeline.sort(key=lambda x:(x[0],x[1]))
    capture=config.get("capture")
    comparisons=[];scalar=None;instrument=None;extra_probes=[]
    if capture is not None:
        if not isinstance(capture,dict):raise ValidationError("Experiment capture must be an object")
        duration=ticks(capture["duration"]);period=ticks(capture["sample_period"])
        if period<1 or duration%period or duration//period+1>100001:raise ValidationError("Experiment capture requires a bounded uniform grid")
        comparisons=capture.get("comparisons",[])
        scalar=capture.get("measure");instrument=capture.get("instrument")
        if not isinstance(comparisons,list) or len(comparisons)>32 or not (comparisons or scalar or instrument):raise ValidationError("Capture requires comparisons, measure or instrument")
        if scalar:
            from .measurement import prepare
            b,_,_=prepare(scalar);extra_probes.extend(b.values())
        if instrument:
            from .analysis import bindings
            if instrument.get("mode")!="tone":raise ValidationError("Compact experiment instrument currently supports tone mode")
            b=bindings(instrument);extra_probes.extend(b.values())
            if "frequency_parameter" in instrument and instrument["frequency_parameter"] not in axes:raise ValidationError("Tone frequency_parameter must be a sweep axis")
        for c in comparisons:
            if not isinstance(c,dict) or not isinstance(c.get("actual"),str) or ("reference" in c)==("expected" in c):
                raise ValidationError("Comparison requires actual and exactly one reference signal or expected value")
            if "reference" in c and not isinstance(c["reference"],str):raise ValidationError("Reference must be a signal name")
            tolerances(c)
    result=[];budget=config.get("max_events",100000)
    if type(budget)!=int or not 1<=budget<=10**9:raise ValidationError("Invalid experiment event budget")
    for combination in product(*axes.values()):
        parameters=dict(zip(axes,combination))
        p=Project(project.path,copy.deepcopy(project.data))
        for name,value in parameters.items():
            node,sep,param=name.rpartition(".")
            if not sep:raise ValidationError("Sweep axis format: component.parameter")
            p.edit(node,**{param:value})
        tone=None
        if instrument:
            from .analysis import validate_acquisition
            tone=copy.deepcopy(instrument)
            if "frequency_parameter" in tone:tone["frequency"]=parameters[tone.pop("frequency_parameter")]
            validate_acquisition(tone,duration,period)
        failures=[];observations=[];used=0
        with p.build(trust=trust) as s:
            case_comparisons = [_capture_comparison(s, c) for c in comparisons]
            for t,kind,a in timeline:
                if t>s.time_ps:
                    if used>=budget:raise ValidationError("Experiment event limit")
                    s.run(t-s.time_ps,trace=False,max_events=budget-used);used+=s.last_run["events"]
                if kind==0:s.set(a["signal"],a["value"]);continue
                sig=a["signal"];actual=s.peek(sig);expected=a["expected"]
                base=s.nodes[s._id(sig.split("[")[0])]
                if base["type"]=="real":
                    expected=_number(expected,sig);atol,rtol=tolerances(a);limit=atol+rtol*abs(expected)
                    if not math.isfinite(limit):raise ValidationError("Experiment tolerance overflow")
                    ok=abs(actual-expected)<=limit
                else:
                    _,selection=split(sig)
                    expected=_uint(expected,selection[0]-selection[1]+1 if selection else base["width"],sig);ok=actual==expected;limit=0
                item={"time_ps":t,"signal":sig,"expected":expected,"observed":actual,"absolute_tolerance":limit,"absolute_error":abs(actual-expected) if math.isfinite(abs(actual-expected)) else None,"passed":ok}
                observations.append(item)
                if not ok:failures.append(item)
            measurements=[];tone_result=None;scalar_result=None
            if capture is not None:
                from .execution import TRACE_CELLS
                probes=list(dict.fromkeys([*(v for c in comparisons for v in (c["actual"],c.get("reference")) if v is not None),*extra_probes]))
                if (duration//period+1)*(len(probes)+1)>TRACE_CELLS:raise ValidationError("Experiment capture exceeds trace limit")
                settle=ticks(capture.get("settle",0))
                if settle:
                    if used>=budget:raise ValidationError("Experiment event limit")
                    s.run(settle,trace=False,max_events=budget-used);used+=s.last_run["events"]
                if used>=budget:raise ValidationError("Experiment event limit")
                rows=s.run(duration,probes,sample_period=period,max_events=budget-used);used+=s.last_run["events"]
                for c in case_comparisons:
                    atol,rtol=c["atol"],c["rtol"];pairs=[];bad=0;first=None
                    for row in rows:
                        actual=row[c["actual"]];ref=row[c["reference"]] if "reference" in c else c["expected"]
                        # Mixed subtraction can round a 64-bit word to its real
                        # neighbor and hide a one-bit error even at zero tolerance.
                        if isinstance(actual, int) and isinstance(ref, float) and ref.is_integer():
                            ref = int(ref)
                        elif isinstance(ref, int) and isinstance(actual, float) and actual.is_integer():
                            actual = int(actual)
                        error=abs(actual-ref);limit=atol+rtol*abs(ref)
                        if not math.isfinite(limit):raise ValidationError("Comparison tolerance overflow")
                        pairs.append((actual,ref))
                        if error>limit:
                            bad+=1
                            if first is None:first={"time_ps":row["time_ps"],"actual":actual,"expected":ref}
                    item={**c,**measure(pairs),"failed_samples":bad,"first_failure":first,"passed":bad==0}
                    measurements.append(item)
                    if bad:failures.append(item)
                if scalar:
                    from .measurement import evaluate
                    scalar_result=evaluate(scalar,rows)
                    if not scalar_result["passed"]:failures.append(scalar_result)
                if tone:
                    from .analysis import evaluate
                    tone_result=evaluate(tone,rows)["tone"]
            result.append({"parameters":parameters,"passed":not failures,"observations":observations,
                           "measurements":measurements,"events":used,"final_time_ps":s.time_ps,
                           **({"scalar_measurements":scalar_result} if scalar_result is not None else {}),
                           **({"tone":tone_result} if tone_result is not None else {})})
    return {"passed":all(r["passed"] for r in result),"cases":result}
