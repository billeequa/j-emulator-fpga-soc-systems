"""Shared mathematical virtual instruments. No GUI dependency."""
import math
import cmath
import statistics
from .math_expr import Expression,bounded
from .instrument import fft
from .project import ValidationError,ticks
from .execution import TRACE_CELLS

def bindings(config):
    if not isinstance(config,dict) or config.get("schema",1)!=1:raise ValidationError("Plot schema must be 1")
    b=config.get("bindings",{})
    if not isinstance(b,dict) or not 1<=len(b)<=64 or any(not isinstance(k,str) or not k.isidentifier() or k in ("time","time_ps","pi","e") or not isinstance(v,str) for k,v in b.items()):
        raise ValidationError("Use 1..64 named signal bindings")
    return b

def metrics(values):
    if not values:return {"samples":0}
    if any(not math.isfinite(v) for v in values):raise ValidationError("Nonfinite instrument values")
    maximum=max(abs(x) for x in values)
    rms=maximum*math.sqrt(math.fsum((v/maximum)**2 for v in values)/len(values)) if maximum else 0
    return {"samples":len(values),"minimum":min(values),"maximum":max(values),"mean":statistics.fmean(values),"rms":rms}

def evaluate(config,rows):
    b=bindings(config)
    from .measurement import validate_decode,decode_word
    decode=validate_decode(config,b)
    if not isinstance(rows,list) or not rows or len(rows)*(len(b)+1)>TRACE_CELLS:raise ValidationError("Plot requires a bounded captured trace")
    # CLI data keep full integer timestamps; use relative seconds for display.
    times=[ticks(r["time_ps"]) for r in rows]
    if any(t<s for s,t in zip(times,times[1:])):raise ValidationError("Trace timestamps must be nondecreasing")
    env=[{"time":(t-times[0])*1e-12,"time_ps":t,**{k:decode_word(r[v],decode[k]) if k in decode else r[v] for k,v in b.items()}} for t,r in zip(times,rows)]
    names=set(b)|{"time","time_ps"}
    def vals(expression):
        e=Expression(expression,names)
        return [e(row) for row in env]
    def interval():
        if len(times)<2 or (dt:=times[1]-times[0])<=0 or any(t-s!=dt for s,t in zip(times,times[1:])):raise ValidationError("Analysis requires a uniform sample grid")
        return dt*1e-12
    def line(label,x,y,unit="",style="line"):
        return {"label":label,"x":x,"y":y,"unit":unit,"style":style,"metrics":metrics(y)}
    kind=config.get("mode","plot")
    out={"schema":1,"name":config.get("name","Instrument"),"mode":kind,"time_origin_ps":times[0],"samples":len(rows),"series":[]}
    if kind=="plot":
        traces=config.get("traces",[])
        if not isinstance(traces,list) or not 1<=len(traces)<=32 or len(rows)*len(traces)>TRACE_CELLS:raise ValidationError("Plot requires 1..32 bounded traces")
        x=vals(config.get("x","time"));out["x_label"]=config.get("x_label","Time (s)" if config.get("x","time")=="time" else config["x"])
        for tr in traces:
            y=vals(tr["expression"]);transform=tr.get("transform")
            if transform=="unwrap":
                for j in range(1,len(y)):y[j]=y[j-1]+math.remainder(y[j]-y[j-1],2*math.pi)
            elif transform in ("integral","derivative"):
                z=[0.]
                for j in range(1,len(y)):
                    h=(times[j]-times[j-1])*1e-12
                    if not h:raise ValidationError("Calculus requires strictly increasing timestamps")
                    z.append(z[-1]+h*(y[j]+y[j-1])/2 if transform=="integral" else (y[j]-y[j-1])/h)
                y=z
            elif transform is not None:raise ValidationError("Unknown trace transform")
            for v in y:bounded(v)
            out["series"].append(line(tr.get("label",tr["expression"]),x,y,tr.get("unit",""),tr.get("style","line")))
    elif kind in ("spectrum","psd","network"):
        from .spectral import analyze
        dt=interval();a=vals(config.get("expression",next(iter(b))))
        complex_input=bool(config.get("imaginary") or config.get("reference_imaginary"))
        signal=[complex(x,y) for x,y in zip(a,vals(config["imaginary"]) if config.get("imaginary") else [0]*len(a))] if complex_input else a
        ref=None
        if kind=="network":
            r=vals(config["reference"])
            ref=[complex(x,y) for x,y in zip(r,vals(config["reference_imaginary"]) if config.get("reference_imaginary") else [0]*len(r))] if complex_input else r
        try:result=analyze(kind,config,signal,dt,complex_input,ref)
        except ArithmeticError as exc:raise ValidationError(f"Spectral arithmetic failed: {exc}") from exc
        out["x_label"]="Frequency (Hz)"
        series=result.pop("series");out.update(result)
        out["series"]=[line(label,x,y,unit) for label,x,y,unit in series]
    elif kind in ("transfer","spectrogram"):
        dt=interval();real_values=vals(config.get("expression",next(iter(b))))
        imag=config.get("imaginary")
        signal=[complex(a,c) for a,c in zip(real_values,vals(imag))] if imag else real_values
        def bins(signal):
            from .spectral import window
            n=len(signal);w=window(n,config.get("window_function","rectangular"));a=fft([v*x for v,x in zip(signal,w)])
            indices=list(range(n//2,n))+list(range(n//2)) if imag else list(range(n//2+1))
            f=[(i-n if i>=n//2 and imag else i)/(n*dt) for i in indices]
            gain=sum(w);amp=[abs(a[i])/gain*(1 if imag or i in (0,n//2) else 2) for i in indices]
            return f,amp,a,indices
        out["x_label"]="Frequency (Hz)"
        if kind=="spectrum":
            f,a,_,_=bins(signal);out["series"].append(line("Amplitude",f,a))
            k=max(range(len(a)),key=a.__getitem__);out["peak"]={"frequency_hz":f[k],"amplitude":a[k]}
        elif kind=="transfer":
            f,_,a,indices=bins(signal);from .spectral import window
            ref=fft([v*x for v,x in zip(vals(config["reference"]),window(len(signal),config.get("window_function","rectangular")))])
            # Bins without excitation cannot identify a transfer function.
            threshold=max(abs(v) for v in ref)*1e-12
            selected=[(freq,a[i]/ref[i]) for freq,i in zip(f,indices) if abs(ref[i])>threshold]
            if not selected:raise ValidationError("Reference spectrum has no excited bins")
            f=[v[0] for v in selected];h=[v[1] for v in selected]
            out["series"]=[line("Magnitude",f,[abs(v) for v in h]),line("Phase",f,[cmath.phase(v) for v in h],"rad")]
            out["omitted_bins"]=len(indices)-len(selected)
        else:
            size=config.get("window",256);hop=config.get("hop",size//2 if type(size)==int else 0)
            if type(size)!=int or type(hop)!=int or size<2 or size>len(signal) or hop<1 or size&(size-1):raise ValidationError("Invalid spectrogram window/hop")
            if ((len(signal)-size)//hop+1)*size>TRACE_CELLS:raise ValidationError("Spectrogram exceeds cell limit")
            z=[];centers=[]
            for j in range(0,len(signal)-size+1,hop):
                f,a,_,_=bins(signal[j:j+size]);z.append(a);centers.append((times[j]-times[0])*1e-12+(size-1)*dt/2)
            out["heatmap"]={"time_s":centers,"frequency_hz":f,"amplitude":z,"window":size,"hop":hop}
    elif kind=="tone":
        from .spectral import tone_grid,project_tone
        interval();f,k=tone_grid(config,times[1]-times[0],len(times))
        x=vals(config["reference"]);y=vals(config["expression"])
        complex_input=bool(config.get("imaginary") or config.get("reference_imaginary"))
        if complex_input:
            x=[complex(a,b) for a,b in zip(x,vals(config["reference_imaginary"]) if config.get("reference_imaginary") else [0]*len(x))]
            y=[complex(a,b) for a,b in zip(y,vals(config["imaginary"]) if config.get("imaginary") else [0]*len(y))]
        u=project_tone(x,k);v=project_tone(y,k)
        if abs(u)<=max(abs(a) for a in x)*1e-12 or not abs(u):raise ValidationError("Insufficient reference tone excitation")
        h=v/u;factor=1 if complex_input else 2
        out["tone"]={"frequency_hz":f,"bin":k,"gain":abs(h),"phase_rad":cmath.phase(h),"reference_amplitude":factor*abs(u),"output_amplitude":factor*abs(v)}
        out["x_label"]="Frequency (Hz)";out["series"]=[line("Gain",[f],[abs(h)],"ratio"),line("Phase",[f],[cmath.phase(h)],"rad")]
    elif kind=="iq":
        i=vals(config["expression"]);q=vals(config["imaginary"])
        mag=[math.hypot(a,b) for a,b in zip(i,q)]
        phase=[math.atan2(b,a) for a,b in zip(i,q)]
        out["x_label"]="I";out["series"]=[line("I/Q",i,q,"Q","points")]
        out["iq"]={"magnitude":metrics(mag),"phase_rad":metrics(phase),"mean_i":statistics.fmean(i),"mean_q":statistics.fmean(q)}
        if "reference" in config:
            ri=vals(config["reference"]);rq=vals(config["reference_imaginary"])
            error=[math.hypot(a-c,b-d) for a,b,c,d in zip(i,q,ri,rq)]
            ref=[math.hypot(a,b) for a,b in zip(ri,rq)]
            den=metrics(ref)["rms"]
            if den==0:raise ValidationError("EVM reference power is zero")
            out["iq"].update(rms_evm=metrics(error)["rms"]/den,rms_evm_percent=100*metrics(error)["rms"]/den)
    elif kind=="logic":
        a=vals(config["expression"]);width=config.get("width",8)
        if type(width)!=int or not 1<=width<=32 or len(a)*width>TRACE_CELLS:raise ValidationError("Logic width/work limit")
        if any(type(v)!=int or not 0<=v<2**width for v in a):raise ValidationError("Logic requires unsigned words of chosen width")
        out["x_label"]="Time (s)"
        x=vals("time")
        out["series"]=[line(f"Bit {j}",x,[(v>>j)&1 for v in a],style="step") for j in range(width)]
        out["transitions"]=sum(a!=b for a,b in zip(a,a[1:]))
    elif kind in ("uart","spi"):
        from .protocol import uart,spi
        a=vals(config["expression"]);out["x_label"]="Time (s)";x=vals("time")
        if kind=="uart":
            interval();out["protocol"]=uart(config,times,a)
            out["series"]=[line("RX/TX",x,a,style="step")]
        else:
            clk=vals(config["clock"]);sel=vals(config["select"]);out["protocol"]=spi(config,times,clk,a,sel)
            out["series"]=[line("Data",x,a,style="step"),line("Clock",x,clk,style="step"),line("Select",x,sel,style="step")]
    elif kind=="scope":
        dt=interval();signal=vals(config["expression"]);trigger=vals(config["trigger"])
        pre=config.get("pre",64);post=config.get("post",64);holdoff=config.get("holdoff",post+1);maximum=config.get("max_segments",128);threshold=config.get("threshold",.5);edge=config.get("edge","rising")
        if any(type(v)!=int for v in (pre,post,holdoff,maximum)) or min(pre,post)<0 or not 1<=holdoff or not 1<=maximum<=4096 or (pre+post+1)*maximum>TRACE_CELLS or edge not in ("rising","falling","either"):
            raise ValidationError("Invalid scope segment settings")
        from .project import _number
        threshold=_number(threshold,"threshold");segments=[];last=-holdoff
        for k in range(1,len(rows)):
            up=trigger[k-1]<threshold<=trigger[k];down=trigger[k-1]>=threshold>trigger[k]
            if ((up and edge!="falling") or (down and edge!="rising")) and pre<=k<len(rows)-post and k-last>=holdoff:
                segments.append(signal[k-pre:k+post+1]);last=k
                if len(segments)==maximum:break
        if not segments:raise ValidationError("No complete triggered scope segments")
        x=[(j-pre)*dt for j in range(pre+post+1)]
        columns=list(zip(*segments));out["x_label"]="Time relative to trigger (s)";out["segments"]=len(segments)
        out["series"]=[line("Average",x,[statistics.fmean(v) for v in columns]),line("Persistence minimum",x,[min(v) for v in columns]),line("Persistence maximum",x,[max(v) for v in columns])]
    elif kind=="fft2":
        dt=interval();width=config.get("row_size",0);n=len(rows)
        if type(width)!=int or width<2 or width>65536 or width&(width-1) or n%width:raise ValidationError("FFT2 row size must be a power of two dividing sample count")
        height=n//width
        if height<2 or height>65536 or height&(height-1):raise ValidationError("FFT2 row count must be a power of two")
        a=vals(config["expression"]);q=vals(config["imaginary"]) if "imaginary" in config else [0]*n
        transformed=[fft([complex(x,y) for x,y in zip(a[j:j+width],q[j:j+width])]) for j in range(0,n,width)]
        cols=[fft([r[k] for r in transformed]) for k in range(width)]
        order=lambda z:list(range(z//2,z))+list(range(z//2))
        fast=[(k-width if k>=width//2 else k)/(dt*width) for k in order(width)]
        slow=[(j-height if j>=height//2 else j)/(dt*width*height) for j in order(height)]
        out["heatmap"]={"x":fast,"y":slow,"values":[[abs(cols[k][j])/n for j in order(height)] for k in order(width)],
                        "x_label":"Fast frequency (Hz)","y_label":"Slow frequency (Hz)"}
    elif kind=="delay":
        dt=interval();a=vals(config["reference"]);c=vals(config["expression"]);n=len(a)
        lag=config.get("max_lag",min(100,n//2))
        if type(lag)!=int or not 0<=lag<n or n*(2*lag+1)>2_000_000:raise ValidationError("Correlation work limit exceeded")
        a0=statistics.fmean(a);c0=statistics.fmean(c);a=[v-a0 for v in a];c=[v-c0 for v in c]
        if not any(a) or not any(c):raise ValidationError("Delay requires two nonconstant signals")
        scale=max(abs(v) for v in a)*max(abs(v) for v in c)
        if not math.isfinite(scale) or not scale:raise ValidationError("Correlation scale outside range")
        lags=list(range(-lag,lag+1))
        y=[math.fsum(a[j]*c[j+k]/scale for j in range(max(0,-k),min(n,n-k)))/n for k in lags]
        best=max(range(len(y)),key=lambda i:abs(y[i]))
        out["delay"]={"samples":lags[best],"seconds":lags[best]*dt,"correlation":y[best],"method":"mean-removed bounded cross-correlation"}
        out["x_label"]="Lag (s)";out["series"]=[line("Correlation",[k*dt for k in lags],y)]
    elif kind=="latency":
        threshold=config.get("threshold",.5);a=vals(config["reference"]);c=vals(config["expression"])
        def crossing(values):
            return next((times[j] for j in range(1,len(times)) if values[j-1]<threshold<=values[j]),None)
        start,end=crossing(a),crossing(c)
        if start is None or end is None or end<start:raise ValidationError("No ordered pair of rising crossings in trace")
        out["delay"]={"start_ps":start,"end_ps":end,"delay_ps":end-start,"seconds":(end-start)*1e-12,"method":"first observed rising crossings"}
        out["x_label"]="Time (s)"
        out["series"]=[line("Reference",vals("time"),a,style="step"),line("Output",vals("time"),c,style="step")]
    else:raise ValidationError("Unknown instrument mode")
    return out

def _require_key(config, key, label=None):
    if key not in config or not isinstance(config[key], str) or not config[key]:
        raise ValidationError(f"{label or key} is required")
    return config[key]

def _check_signal_types(sim, config, b):
    from .signals import split
    mode = config.get("mode", "plot")
    def node_info(expr):
        if expr not in b:
            return None
        base, sel = split(b[expr])
        n = sim.nodes[sim._id(base)]
        width = sel[0] - sel[1] + 1 if sel else n["width"]
        return n["type"], width, b[expr]
    if mode == "uart":
        info = node_info(config["expression"])
        if info and (info[0] != "uint" or info[1] != 1):
            raise ValidationError(f"UART expression {info[2]} must be a 1-bit digital signal")
    elif mode == "spi":
        for field in ("expression", "clock", "select"):
            info = node_info(config[field])
            if info and (info[0] != "uint" or info[1] != 1):
                raise ValidationError(f"SPI {field} {info[2]} must be a 1-bit digital signal")
    elif mode == "logic":
        width = config.get("width", 8)
        info = node_info(config["expression"])
        if info and (info[0] != "uint" or info[1] > width):
            raise ValidationError(f"Logic expression {info[2]} must be an unsigned digital signal up to {width} bits")

def validate_acquisition(config,duration=None,period=None):
    """Reject invalid definitions and sample grids before advancing virtual time."""
    b=bindings(config);names=set(b)|{"time","time_ps"}
    from .measurement import validate_decode
    validate_decode(config,b)
    duration=ticks(duration if duration is not None else config.get("duration","100ns"))
    period=period if period is not None else config.get("sample_period")
    dt=ticks(period) if period is not None else None
    if dt==0:raise ValidationError("Sample period must be positive")
    mode=config.get("mode","plot")
    if mode not in ("plot","spectrum","transfer","spectrogram","fft2","delay","latency","psd","network","iq","logic","uart","spi","scope","tone"):
        raise ValidationError("Unknown instrument mode")
    n=1+(duration+dt-1)//dt if dt else None
    if n is not None and (n>100001 or n*(1+len(set(b.values())))>TRACE_CELLS):
        raise ValidationError("Requested sample grid exceeds trace limit")
    uniform=mode in ("spectrum","transfer","spectrogram","fft2","delay","psd","network","uart","scope","tone")
    if uniform and (dt is None or duration%dt or n<2):
        raise ValidationError(f"{mode}: specify a positive sample_period dividing duration exactly")
    def power(v):return type(v)==int and 2<=v<=65536 and not v&(v-1)
    if mode in ("spectrum","transfer") and not power(n):
        raise ValidationError(f"{mode}: requested {n} samples; use a power-of-two count (duration=(count-1)*sample_period)")
    if mode in ("spectrum","psd","network"):
        from .spectral import settings
        settings(config,n,mode)
        if mode=="network":
            from .project import _number
            if not 0<=_number(config.get("excitation_floor",1e-12),"excitation_floor")<1:raise ValidationError("Invalid excitation floor")
    if mode in ("transfer","spectrogram"):
        from .spectral import WINDOWS
        if config.get("window_function","rectangular") not in WINDOWS:raise ValidationError("Unknown FFT window")
    if mode=="tone":
        from .spectral import tone_grid
        if "frequency" not in config:raise ValidationError("Tone mode requires frequency")
        tone_grid(config,dt,n)
    if mode=="scope":
        pre=config.get("pre",64);post=config.get("post",64);holdoff=config.get("holdoff",post+1 if type(post)==int else 0);maximum=config.get("max_segments",128)
        if any(type(v)!=int for v in (pre,post,holdoff,maximum)) or min(pre,post)<0 or not 1<=holdoff or not 1<=maximum<=4096 or pre+post+1>n or (pre+post+1)*maximum>TRACE_CELLS or config.get("edge","rising") not in ("rising","falling","either"):raise ValidationError("Invalid scope segment settings")
        from .project import _number
        _number(config.get("threshold",.5),"threshold")
    if mode=="logic":
        width=config.get("width",8)
        if type(width)!=int or not 1<=width<=32 or n is not None and n*width>TRACE_CELLS:raise ValidationError("Logic width/work limit")
    if mode in ("uart","spi"):
        from .protocol import limit
        limit(config)
        if mode=="uart":
            w=config.get("data_bits",8);p=config.get("parity","none");s=config.get("stop_bits",1)
            if "bit_period" not in config:raise ValidationError("UART requires bit_period")
            if type(w)!=int or not 5<=w<=9 or p not in ("none","even","odd") or type(s)!=int or s not in (1,2) or ticks(config["bit_period"])<8*dt:raise ValidationError("Invalid UART framing or sample rate")
        else:
            w=config.get("word_bits",8);m=config.get("spi_mode",0);active=config.get("select_active",0)
            if type(w)!=int or not 1<=w<=64 or type(m)!=int or m not in range(4) or type(config.get("msb_first",True))!=bool or type(active)!=int or active not in (0,1):raise ValidationError("Invalid SPI framing")
    if mode=="spectrogram":
        size=config.get("window",256);hop=config.get("hop",size//2 if type(size)==int else 0)
        if not power(size) or size>n or type(hop)!=int or hop<1 or ((n-size)//hop+1)*size>TRACE_CELLS:
            raise ValidationError("Invalid or excessive spectrogram window/hop")
    if mode=="fft2":
        w=config.get("row_size",0)
        if not power(w) or n%w or not power(n//w):raise ValidationError("FFT2 requires power-of-two row size and row count")
    if mode=="delay":
        lag=config.get("max_lag",min(100,n//2))
        if type(lag)!=int or not 0<=lag<n or n*(2*lag+1)>2_000_000:raise ValidationError("Correlation work limit exceeded")
    if mode=="plot":
        traces=config.get("traces",[])
        if not isinstance(traces,list) or not 1<=len(traces)<=32 or n is not None and n*len(traces)>TRACE_CELLS:
            raise ValidationError("Plot requires 1..32 bounded traces")
        Expression(config.get("x","time"),names)
        for tr in traces:
            if not isinstance(tr,dict):raise ValidationError("Each trace must be an object")
            Expression(_require_key(tr,"expression","trace expression"),names)
            if tr.get("transform") not in (None,"unwrap","integral","derivative"):raise ValidationError("Unknown trace transform")
    else:
        expr=config.get("expression",next(iter(b))) if mode in ("spectrum","transfer","spectrogram","psd","network") else _require_key(config,"expression")
        Expression(expr,names)
        if config.get("imaginary"):Expression(config["imaginary"],names)
        if mode in ("transfer","delay","latency","network","tone") or mode=="iq" and "reference" in config:Expression(_require_key(config,"reference"),names)
        if mode=="iq":
            Expression(_require_key(config,"imaginary"),names)
            if "reference" in config:Expression(_require_key(config,"reference_imaginary"),names)
        if mode in ("network","tone") and config.get("reference_imaginary"):Expression(config["reference_imaginary"],names)
        if mode=="scope":Expression(_require_key(config,"trigger"),names)
        if mode=="spi":
            Expression(_require_key(config,"clock"),names);Expression(_require_key(config,"select"),names)
        if mode=="latency":
            from .project import _number
            _number(config.get("threshold",.5),"threshold")
    return duration,dt

def acquire(sim,config,duration=None,period=None,max_events=100000):
    from .execution import Probes,check_max_events,mark_preflight
    from .project import MAX_TIME
    try:
        check_max_events(max_events)
        b=bindings(config)
        duration,dt=validate_acquisition(config,duration,period)
        if sim.time_ps+duration>MAX_TIME:raise ValidationError("Time overflow")
        Probes(sim,list(dict.fromkeys(b.values())))
        from .measurement import validate_decode,check_decode
        check_decode(sim,b,validate_decode(config,b))
        _check_signal_types(sim,config,b)
    except ValidationError as exc:
        raise mark_preflight(exc,sim) from None
    trace=sim.run(duration,list(dict.fromkeys(b.values())),sample_period=dt,max_events=max_events)
    try:return trace,evaluate(config,trace)
    except ValidationError as e:
        # A signal-dependent error can only be discovered after acquisition.
        # Preserve the successful capture and report the committed virtual time.
        e.acquired_trace=trace
        e.details={**sim.last_run,"phase":"analysis","termination":"error","category":"error",
                   "acquired_samples":len(trace),"capture_completed":True}
        raise
