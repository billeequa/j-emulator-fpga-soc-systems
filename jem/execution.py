"""Bounded execution and native trace collection; orchestration stays in Python."""
import ctypes as ct
import struct
import time
from .project import MAX_TIME, ValidationError, ticks
from .signals import split

U=ct.c_uint64
CHUNK_EVENTS=100_000
TRACE_CELLS=2_000_000

class BatchResult(ct.Structure):
    _fields_=[("events",U),("edges",U),("rows",U)]

class NodeProfile(ct.Structure):
    _fields_=[("calls",U),("samples",U),("wall_ns",U)]

class ExecutionLimit(ValidationError):
    code="EXECUTION_LIMIT"
    category="limit"

class CallbackError(ValidationError):
    code="CALLBACK_ERROR"
    category="callback_error"

class RuntimeNumericError(ValidationError):
    code="NUMERIC_ERROR"
    category="runtime_error"

class PreflightError(ValidationError):
    code="PREFLIGHT_REJECTED"
    category="rejected"

def mark_preflight(exc, sim, code="PREFLIGHT_REJECTED"):
    """Attach structured preflight metadata without altering virtual time."""
    if not hasattr(exc, "code"):
        exc.code = code
    if not hasattr(exc, "category"):
        exc.category = "rejected"
    if not hasattr(exc, "details"):
        t = sim.time_ps if getattr(sim, "handle", None) else 0
        exc.details = {
            "phase": "preflight",
            "termination": "rejected",
            "category": "rejected",
            "start_time_ps": t,
            "end_time_ps": t,
            "events": 0,
            "edges": 0,
            "samples": 0,
        }
    return exc

def check_max_events(max_events):
    if type(max_events)!=int or not 1<=max_events<=10**9:
        raise PreflightError("max_events must be 1..1000000000")
    return max_events

class Probes:
    def __init__(self,sim,names):
        self.specs=[]
        for name in dict.fromkeys(names):
            if name=="time_ps":raise ValidationError("time_ps is reserved for trace timestamps")
            base,selection=split(name);i=sim._id(base);n=sim.nodes[i]
            mask,shift=None,0
            if selection:
                hi,lo=selection
                if n["type"]!="uint" or hi>=n["width"]:raise ValidationError(f"Invalid bit selection {name}")
                mask,shift=(1<<(hi-lo+1))-1,lo
            self.specs.append((name,i,n["type"]=="real",mask,shift))
        self.indices=(ct.c_size_t*len(self.specs))(*(s[1] for s in self.specs))
    def decode(self,raw,spec):
        if spec[2]:return struct.unpack("=d",struct.pack("=Q",raw))[0]
        return raw if spec[3] is None else (raw>>spec[4])&spec[3]
    def row(self,sim):
        return {"time_ps":sim.time_ps,**{s[0]:self.decode(sim.lib.jem_value(sim.handle,s[1]),s) for s in self.specs}}
    def rows(self,buffer,count):
        stride=len(self.specs)+1
        return [{"time_ps":buffer[i],**{s[0]:self.decode(buffer[i+j+1],s)
                 for j,s in enumerate(self.specs)}} for i in range(0,count*stride,stride)]

def select_engine(sim,requested):
    if requested not in ("auto","native","hybrid","reference"):
        raise ValidationError("Select auto, native, hybrid or reference engine")
    reasons=[]
    if sim.continuous_host:reasons.append("Algebraic host callbacks: "+", ".join(sim.continuous_host))
    if len(sim.host_clocks):reasons.append("Clocked host callbacks require synchronization")
    if sim.bus.next_time()!=MAX_TIME+1:reasons.append("Pending host bus events")
    if requested=="native" and reasons:raise ValidationError("Native batching unavailable: "+", ".join(reasons))
    if requested=="hybrid" and sim.continuous_host:raise ValidationError("Hybrid batching unavailable: "+reasons[0])
    if requested=="reference" or sim.continuous_host:return "reference",reasons
    return ("hybrid" if requested=="hybrid" or reasons else "native"),reasons

class Execution:
    def __init__(self,sim,engine,max_events,mode):
        check_max_events(max_events)
        self.sim=sim;self.engine,reasons=select_engine(sim,engine);self.budget=max_events
        self.start=time.perf_counter()
        self.report={"engine":self.engine,"requested_engine":engine,"fallback_reasons":reasons,"mode":mode,
                     "start_time_ps":sim.time_ps,"events":0,"edges":0,"samples":0,"max_events":max_events,"native_events":0,"host_events":0,"native_batches":0,"host_boundaries":0}
    def __enter__(self):
        # Reference mode deliberately recomputes the entire combinational schedule.
        self.sim.lib.jem_incremental(self.sim.handle,int(self.engine!="reference"))
        return self
    def __exit__(self,typ,val,tb):
        category="completed" if typ is None else getattr(val,"category","error")
        termination="completed" if typ is None else "limit" if isinstance(val,ExecutionLimit) else "error"
        phase="completed" if typ is None else "callback" if isinstance(val,CallbackError) else "execution"
        self.report.update(end_time_ps=self.sim.time_ps,wall_seconds=time.perf_counter()-self.start,
                           phase=phase,termination=termination,category=category)
        self.sim.last_run=dict(self.report)
        self.sim.lib.jem_incremental(self.sim.handle,1)
        if isinstance(val,ValidationError):
            if not hasattr(val,"code"):val.code="EXECUTION_ERROR"
            if not hasattr(val,"category"):val.category=category
            val.details=self.sim.last_run
    def remaining(self):
        left=self.budget-self.report["events"]
        if left<=0:raise ExecutionLimit("Event limit reached; increase max_events or shorten the run")
        return min(left,CHUNK_EVENTS)
    def host_step(self,end,clock=-1,probes=None):
        self.remaining()
        if clock>=0:
            target=self.sim.lib.jem_next(self.sim.handle)
            if target==MAX_TIME+1:raise ValidationError("No future clock edge")
            end=min(end,target)
            old=self.sim.lib.jem_value(self.sim.handle,clock)
        self.report["events"]+=1;self.report["host_events"]+=1
        self.sim._advance(end)
        if clock>=0 and not old and self.sim.lib.jem_value(self.sim.handle,clock):self.report["edges"]+=1
        return [probes.row(self.sim)] if probes else []
    def batch(self,end,clock=-1,edges=0,probes=None,capacity=0):
        result=BatchResult();count=len(probes.specs) if probes else 0
        buffer=(U*(capacity*(count+1)))() if capacity else None
        hybrid=self.engine=="hybrid"
        code=self.sim.lib.jem_batch(self.sim.handle,end,self.remaining(),clock,edges,
                                    probes.indices if probes else None,count,buffer,capacity,
                                    self.sim.bus.next_time() if hybrid else MAX_TIME+1,
                                    self.sim.host_clocks if hybrid else None,len(self.sim.host_clocks) if hybrid else 0,
                                    ct.byref(result))
        self.report["events"]+=result.events;self.report["edges"]+=result.edges
        self.report["native_events"]+=result.events
        self.report["native_batches"]+=1
        self.sim._check()
        if code==2:raise ValidationError("No future clock edge")
        if code<0:raise ValidationError("Invalid native execution")
        rows=probes.rows(buffer,result.rows) if capacity else []
        if code==3:
            self.report["host_boundaries"]+=1
            # C returns this only before a host timestamp, with budget and
            # trace capacity still available. Process the entire edge group
            # and due bus completions through the same reference coordinator.
            rows.extend(self.host_step(end,clock,probes if capacity else None))
        return rows
    def advance(self,end):
        while self.sim.time_ps<end:
            if self.engine!="reference":self.batch(end)
            else:self.host_step(end)

def run(sim,duration,probes,max_events,sample_period,trace,engine,max_samples):
    try:
        start=sim.time_ps;end=start+ticks(duration)
        if end>MAX_TIME:raise PreflightError("Time overflow")
        dt=ticks(sample_period) if sample_period is not None else None
        if dt==0:raise PreflightError("Sample period must be positive")
        if not trace and dt is not None:raise PreflightError("sample_period requires tracing")
        if type(max_samples)!=int or max_samples<1:raise PreflightError("max_samples must be positive")
        signals=Probes(sim,[*sim.ids,*sim.aliases] if probes is None else probes) if trace else None
        cap=min(max_samples,TRACE_CELLS//(1+len(signals.specs))) if trace else 0
        if trace and cap<1:raise PreflightError("Trace too wide; select fewer probes")
        execution=Execution(sim,engine,max_events,"duration")
    except ValidationError as exc:
        raise mark_preflight(exc,sim) from None
    rows=[]
    with execution as e:
        e.report.update(requested_end_ps=end,sample_period_ps=dt,trace_enabled=trace,max_samples=cap)
        if not trace:e.advance(end);return rows
        rows.append(signals.row(sim));e.report["samples"]=1
        while sim.time_ps<end:
            if len(rows)>=cap:raise ExecutionLimit("Trace limit reached; use fewer probes, sparse sampling or no trace")
            if dt is not None:
                target=min(end,start+len(rows)*dt)
                e.advance(target);rows.append(signals.row(sim))
            elif e.engine!="reference":
                rows.extend(e.batch(end,probes=signals,capacity=min(4096,cap-len(rows),max(1,65536//(len(signals.specs)+1)))))
            else:
                rows.extend(e.host_step(end,probes=signals))
            e.report["samples"]=len(rows)
    return rows

def step(sim,clock,edges,max_events,engine):
    try:
        i=sim._id(clock)
        check_max_events(max_events)
        if sim.nodes[i]["kind"]!="clock" or type(edges)!=int or not 1<=edges<=max_events:
            raise PreflightError("Select a clock and positive bounded edge count")
        execution=Execution(sim,engine,max_events,"clock")
    except ValidationError as exc:
        raise mark_preflight(exc,sim) from None
    with execution as e:
        e.report.update(clock=clock,requested_edges=edges)
        while e.report["edges"]<edges:
            if e.engine!="reference":e.batch(MAX_TIME,clock=i,edges=edges-e.report["edges"])
            else:e.host_step(MAX_TIME,clock=i)
    return sim.state()
