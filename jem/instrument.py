"""Bounded event capture and uniformly sampled spectra, without dependencies."""
from collections import deque
import cmath
import math
from .project import ValidationError, ticks, MAX_TIME

def capture(sim,duration,probes,trigger,threshold=0.5,edge="rising",pre=128,post=128,max_events=100000):
    """Capture up to pre previous event samples, the crossing and post samples."""
    from .execution import ExecutionLimit,TRACE_CELLS,check_max_events,mark_preflight
    try:
        check_max_events(max_events)
        if edge not in ("rising","falling","either") or type(pre)!=int or type(post)!=int or not 0<=pre<=100000 or not 0<=post<=100000:
            raise ValidationError("Invalid capture settings")
        if isinstance(threshold,bool) or not isinstance(threshold,(int,float)) or not math.isfinite(threshold):raise ValidationError("Invalid threshold")
        end=sim.time_ps+ticks(duration)
        if end>MAX_TIME:raise ValidationError("Time overflow")
        probes=list(dict.fromkeys([*probes,trigger]))
        if (pre+post+1)*(len(probes)+1)>TRACE_CELLS:raise ValidationError("Trigger capture exceeds trace cell limit")
        for p in probes:sim.peek(p)
    except ValidationError as exc:
        raise mark_preflight(exc,sim) from None
    start=sim.time_ps
    def row():return {"time_ps":sim.time_ps,**{p:sim.peek(p) for p in probes}}
    before=deque(maxlen=pre); before.append(row())
    previous=sim.peek(trigger)>=threshold
    result=[]; trigger_time=None
    events=0
    while sim.time_ps<end:
        if events>=max_events:
            err=ExecutionLimit("Capture event limit reached")
            err.details={"phase":"execution","termination":"limit","category":"limit","mode":"capture",
                         "start_time_ps":start,"end_time_ps":sim.time_ps,"events":events,"max_events":max_events,
                         "samples":len(result) if trigger_time is not None else len(before)}
            raise err
        sim._advance(end);events+=1
        current=sim.peek(trigger)>=threshold
        crossing=current!=previous and (edge=="either" or current==(edge=="rising"))
        previous=current
        if trigger_time is not None:
            result.append(row())
            if len(result)>=target:break
        elif crossing:
            trigger_time=sim.time_ps
            result=[*before,row()];target=len(result)+post
            if post==0:break
        else:before.append(row())
    return {"trigger_time_ps":trigger_time,"trace":result if trigger_time is not None else list(before)}

def sample(sim,signal,period,count,max_events=100000):
    """Observe exactly count evenly spaced points, with intervening events."""
    from .execution import check_max_events,mark_preflight
    try:
        check_max_events(max_events)
        dt=ticks(period)
        if dt<1 or type(count)!=int or not 1<=count<=65536:raise ValidationError("Invalid sample interval or count")
        sim.peek(signal)
        start=sim.time_ps
        if start+(count-1)*dt>MAX_TIME:raise ValidationError("Time overflow")
    except ValidationError as exc:
        raise mark_preflight(exc,sim) from None
    trace=sim.run((count-1)*dt,[signal],max_events=max_events,sample_period=dt,max_samples=count)
    return [row[signal] for row in trace]

def _check_fft_count(n):
    if type(n)!=int or n<2 or n>65536 or n&(n-1):
        raise ValidationError("FFT requires a power-of-two count 2..65536")

def sample_spectrum(sim,signal,period,count,max_events=100000):
    """Check the requested grid before consuming simulation events."""
    from .execution import mark_preflight
    try:
        _check_fft_count(count)
    except ValidationError as exc:
        raise mark_preflight(exc,sim) from None
    return spectrum(sample(sim,signal,period,count,max_events),period)

def fft(values):
    """Unnormalized complex FFT, radix two."""
    n=len(values)
    _check_fft_count(n)
    a=[complex(v) for v in values]
    j=0
    for i in range(1,n):
        bit=n>>1
        while j&bit:j^=bit;bit>>=1
        j^=bit
        if i<j:a[i],a[j]=a[j],a[i]
    size=2
    while size<=n:
        w0=cmath.exp(-2j*math.pi/size)
        for start in range(0,n,size):
            w=1;half=size//2
            for k in range(start,start+half):
                u=a[k];v=w*a[k+half]
                a[k]=u+v;a[k+half]=u-v;w*=w0
        size*=2
    return a

def spectrum(values,period):
    """One-sided rectangular-window FFT amplitude spectrum (not PSD)."""
    n=len(values);dt=ticks(period)*1e-12
    if not dt:raise ValidationError("FFT sample interval must be positive")
    a=fft(values)
    return [{"frequency_hz":i/(n*dt),"amplitude":abs(a[i])/n*(1 if i in (0,n//2) else 2)} for i in range(n//2+1)]
