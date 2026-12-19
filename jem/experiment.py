"""Small repeatable scripted experiment runner, independent of presentation."""
from itertools import product
import copy
import math
from .project import Project,ValidationError,ticks,_number
from .accuracy import tolerances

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
    result=[];budget=config.get("max_events",100000)
    if type(budget)!=int or not 1<=budget<=10**9:raise ValidationError("Invalid experiment event budget")
    for combination in product(*axes.values()):
        parameters=dict(zip(axes,combination))
        p=Project(project.path,copy.deepcopy(project.data))
        for name,value in parameters.items():
            node,sep,param=name.rpartition(".")
            if not sep:raise ValidationError("Sweep axis format: component.parameter")
            p.edit(node,**{param:value})
        failures=[];observations=[];used=0
        with p.build(trust=trust) as s:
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
                    from .project import _uint
                    from .signals import split
                    _,selection=split(sig)
                    expected=_uint(expected,selection[0]-selection[1]+1 if selection else base["width"],sig);ok=actual==expected;limit=0
                item={"time_ps":t,"signal":sig,"expected":expected,"observed":actual,"absolute_tolerance":limit,"absolute_error":abs(actual-expected) if math.isfinite(abs(actual-expected)) else None,"passed":ok}
                observations.append(item)
                if not ok:failures.append(item)
            result.append({"parameters":parameters,"passed":not failures,"observations":observations,"events":used,"final_time_ps":s.time_ps})
    return {"passed":all(r["passed"] for r in result),"cases":result}
