"""Bounded condition execution and side-effect-free targeted state inspection."""
from collections import deque
import operator
from .execution import Execution,Probes
from .project import ValidationError,ticks,MAX_TIME,_number
import ctypes as ct

OPS={"eq":operator.eq,"ne":operator.ne,"lt":operator.lt,"le":operator.le,"gt":operator.gt,"ge":operator.ge}

def until(sim,condition,duration,watch,history,max_events):
    from .execution import check_max_events,mark_preflight
    try:
        check_max_events(max_events)
        if not isinstance(condition,dict) or condition.get("op") not in (*OPS,"rising","falling","change"):
            raise ValidationError("Condition requires signal and op: eq/ne/lt/le/gt/ge/rising/falling/change")
        name=condition.get("signal")
        if not isinstance(name,str) or not name:raise ValidationError("Condition requires a signal name")
        op=condition["op"];prior=sim.peek(name)
        if op in OPS:
            if "value" not in condition:raise ValidationError(f"Condition op {op} requires value")
            value=condition["value"]
            if isinstance(value,str):
                try:value=int(value,0) if type(prior)==int else float(value)
                except ValueError as e:raise ValidationError("Invalid numeric condition literal") from e
            if type(prior)==int and type(value)!=int:raise ValidationError("Digital conditions require an exact integer")
            if type(value) not in (int,float):raise ValidationError("Condition value must be numeric")
            if type(value) is float:_number(value,"condition")
            def match(a,b):return OPS[op](b,value)
        elif op=="change":
            def match(a,b):return a!=b
        elif op=="rising":
            def match(a,b):return not a and bool(b)
        else:
            def match(a,b):return bool(a) and not b
        if not isinstance(watch,(list,tuple)) or len(watch)>64 or type(history)!=int or not 0<=history<=10000:
            raise ValidationError("Watch up to 64 signals with 0..10000 history records")
        probes=Probes(sim,[name,*watch]);end=sim.time_ps+ticks(duration)
        if end>MAX_TIME:raise ValidationError("Time overflow")
        execution=Execution(sim,"reference",max_events,"condition")
    except ValidationError as exc:
        raise mark_preflight(exc,sim) from None
    records=deque(maxlen=history);dropped=0;last=probes.row(sim)
    def append(row):
        nonlocal dropped
        if len(records)==history:dropped+=1
        records.append(row)
    append(last);hit=op in OPS and match(prior,prior)
    with execution as e:
        while not hit and sim.time_ps<end:
            e.host_step(end)
            row=probes.row(sim)
            hit=match(prior,row[name]);prior=row[name]
            changes={k:v for k,v in row.items() if k!="time_ps" and v!=last[k]}
            if changes:append({"time_ps":row["time_ps"],"changes":changes})
            last=row
    return {"matched":bool(hit),"termination":"condition" if hit else "duration","time_ps":sim.time_ps,
            "signal":name,"value":prior,"history":list(records),"history_dropped":dropped,"execution":sim.last_run}

def inspect_state(sim,signal,offset,limit):
    if type(offset)!=int or type(limit)!=int or offset<0 or not 1<=limit<=1024:raise ValidationError("State word query offset>=0, limit 1..1024")
    i=sim._id(signal);n=sim.nodes[i]
    depth=sim.lib.jem_storage_depth(sim.handle,i)
    buf=(ct.c_uint64*(limit+8))()
    size=sim.lib.jem_inspect_state(sim.handle,i,min(offset,depth),limit,buf)
    return {"time_ps":sim.time_ps,"node":n["id"],"kind":n["kind"],"value":sim.peek(signal),
            "raw":buf[0],"next_event_ps":None if buf[1]==2**64-1 else buf[1],
            "storage":{"depth":depth,"offset":offset,"words":list(buf[8:8+size]),"remaining":max(0,depth-offset-size),
                       "aux_raw":buf[2],"held_a_raw":buf[3],"held_b_raw":buf[4],"read":buf[5],"write":buf[6],"count":buf[7]},
            "task":dict(sim.tasks[n["id"]]) if n["id"] in sim.tasks else None,
            "note":"Internal storage words are raw engine representation, not a portable HDL register map"}

def compare(project,expected,observed,atol,rtol):
    """Exact digital comparisons, explicit real tolerance; no interpolation."""
    import math
    from .accuracy import tolerances,measure
    from .signals import split
    atol,rtol=tolerances({"atol":atol,"rtol":rtol})
    nodes,_,report=project.elaborate();by_id={n["id"]:n for n in nodes}
    if not isinstance(expected,list) or not isinstance(observed,list) or not expected or len(expected)!=len(observed):
        raise ValidationError("Provide nonempty trace lists of equal length")
    signals=set(expected[0])-{"time_ps"}
    if not signals or len(expected)*len(signals)>2_000_000:raise ValidationError("Comparison trace size limit")
    kinds={}
    for name in signals:
        base,selection=split(name)
        n=by_id.get(report["aliases"].get(base,base).removesuffix(".out"))
        if n is None:raise ValidationError(f"Unknown comparison signal {name}")
        if selection and (n["type"]!="uint" or selection[0]>=n["width"]):raise ValidationError("Invalid bit selection")
        kinds[name]=(n["type"],selection[0]-selection[1]+1 if selection else n["width"])
    failures=[];count=0;real_pairs={k:[] for k in signals if kinds[k][0]=="real"}
    previous=-1
    for a,b in zip(expected,observed):
        t=a["time_ps"]
        if type(t)!=int or t<previous or t!=b["time_ps"] or set(a)!=set(b) or set(a)-{"time_ps"}!=signals:
            raise ValidationError("Trace time grids and columns must match exactly")
        previous=t
        for k in sorted(signals):
            x,y=a[k],b[k];typ,width=kinds[k]
            if typ=="real":
                x=_number(x,k);y=_number(y,k);tol=atol+rtol*abs(x)
                if not math.isfinite(tol):raise ValidationError("Tolerance overflow")
                real_pairs[k].append((y,x))
            else:
                from .project import _uint
                x=_uint(x,width,k);y=_uint(y,width,k);tol=0
            err=abs(x-y)
            if err>tol:
                count+=1
                if len(failures)<32:failures.append({"time_ps":t,"signal":k,"expected":x,"observed":y,"absolute_error":err if isinstance(err,int) or math.isfinite(err) else None,"tolerance":tol})
    return {"passed":count==0,"failed":count,"comparisons":len(expected)*len(signals),"failures":failures,"omitted_failures":count-len(failures),
            "metrics":{k:measure(v) for k,v in real_pairs.items()},"samples":len(expected),"time_grid":"exact"}
