"""Window-normalized spectra, Welch PSD and frequency-response estimators."""
import cmath
import math
from .instrument import fft
from .project import ValidationError

WINDOWS=("rectangular","hann","hamming","blackman")

def window(n,kind):
    if kind not in WINDOWS:raise ValidationError("Unknown FFT window")
    if kind=="rectangular":return [1.]*n
    return [(.5-.5*math.cos(2*math.pi*j/n) if kind=="hann" else
             .54-.46*math.cos(2*math.pi*j/n) if kind=="hamming" else
             .42-.5*math.cos(2*math.pi*j/n)+.08*math.cos(4*math.pi*j/n)) for j in range(n)]

def indices(n,complex_input):
    return list(range(n//2,n))+list(range(n//2)) if complex_input else list(range(n//2+1))

def frequencies(n,dt,complex_input):
    return [(i-n if complex_input and i>=n//2 else i)/(n*dt) for i in indices(n,complex_input)]

def factor(i,n,complex_input):
    return 1 if complex_input or i in (0,n//2) else 2

def settings(config,n,mode):
    kind=config.get("window_function","rectangular" if mode=="spectrum" else "hann")
    if kind not in WINDOWS:raise ValidationError("Unknown FFT window")
    if mode=="spectrum":
        segment=n;hop=n
    else:
        segment=config.get("segment",min(1024,1<<(n.bit_length()-1)))
        hop=config.get("hop",segment//2 if type(segment)==int else 0)
    if type(segment)!=int or not 2<=segment<=min(n,65536) or segment&(segment-1) or type(hop)!=int or not 1<=hop<=segment:
        raise ValidationError("Require power-of-two FFT segment and hop 1..segment")
    segments=1+(n-segment)//hop
    if segments*segment>2_000_000:raise ValidationError("Spectral processing exceeds work limit")
    detrend=config.get("detrend",False)
    if type(detrend)!=bool:raise ValidationError("detrend must be boolean")
    return kind,segment,hop,segments,detrend

def transform(values,w,detrend):
    if detrend:
        mean=sum(values)/len(values)
        values=[v-mean for v in values]
    return fft([v*a for v,a in zip(values,w)])

def amplitude(values,dt,complex_input,kind="rectangular",detrend=False):
    n=len(values);w=window(n,kind);total=sum(w)
    f=frequencies(n,dt,complex_input);a=transform(values,w,detrend)
    return f,[abs(a[i])/total*factor(i,n,complex_input) for i in indices(n,complex_input)],a

def analyze(mode,config,values,dt,complex_input,reference=None):
    n=len(values)
    kind,size,hop,segments,detrend=settings(config,n,mode)
    w=window(size,kind);energy=math.fsum(v*v for v in w);gain=sum(w)
    ids=indices(size,complex_input);freq=frequencies(size,dt,complex_input)
    out={"window_function":kind,"segment_samples":size,"hop":hop,"segments":segments,"detrend":detrend,"sample_rate_hz":1/dt,
         "bin_width_hz":1/(dt*size),"coherent_gain":gain/size,"enbw_hz":energy/(gain*gain*dt),
         "sidedness":"two-sided" if complex_input else "one-sided"}
    if mode=="spectrum":
        f,amps,_=amplitude(values,dt,complex_input,kind,detrend)
        k=max(range(len(amps)),key=amps.__getitem__)
        out.update(peak={"frequency_hz":f[k],"amplitude":amps[k]},series=[("Amplitude",f,amps,"signal units")])
        return out
    yy=[0.]*len(ids);xx=[0.]*len(ids);xy=[0j]*len(ids)
    for offset in range(0,n-size+1,hop):
        y=transform(values[offset:offset+size],w,detrend)
        x=transform(reference[offset:offset+size],w,detrend) if reference is not None else None
        for k,i in enumerate(ids):
            yy[k]+=abs(y[i])**2
            if x is not None:
                xx[k]+=abs(x[i])**2;xy[k]+=x[i].conjugate()*y[i]
    if any(not math.isfinite(v) for v in (*xx,*yy)) or any(not math.isfinite(v.real) or not math.isfinite(v.imag) for v in xy):raise ValidationError("Spectral power overflow")
    if mode=="psd":
        power=[yy[k]*factor(i,size,complex_input)*dt/(energy*segments) for k,i in enumerate(ids)]
        out["integrated_power"]=math.fsum(power)*out["bin_width_hz"]
        out["series"]=[("Power spectral density",freq,power,"signal units²/Hz")]
        return out
    threshold=config.get("excitation_floor",1e-12)
    if type(threshold) not in (int,float) or not math.isfinite(threshold) or not 0<=threshold<1:raise ValidationError("excitation_floor must be in [0,1)")
    floor=max(xx)*threshold
    selected=[k for k in range(len(ids)) if xx[k]>floor and yy[k]>0]
    if not selected:raise ValidationError("Reference/output spectra have no usable excited bins")
    h=[xy[k]/xx[k] for k in selected];f=[freq[k] for k in selected]
    coherence=[min(1.,(abs(xy[k])/math.sqrt(xx[k])/math.sqrt(yy[k]))**2) for k in selected]
    phase=[cmath.phase(v) for v in h]
    delay_f=[];delay=[]
    for j in range(1,len(h)):
        if selected[j]==selected[j-1]+1:
            phase[j]=phase[j-1]+math.remainder(phase[j]-phase[j-1],2*math.pi)
            delay_f.append((f[j]+f[j-1])/2);delay.append(-(phase[j]-phase[j-1])/(2*math.pi*(f[j]-f[j-1])))
    out["omitted_bins"]=len(ids)-len(selected);out["estimator"]="H1 = mean(conj(X)*Y) / mean(abs(X)^2)"
    out["series"]=[("Magnitude",f,[abs(v) for v in h],"ratio"),("Phase",f,phase,"rad"),("Coherence",f,coherence,"ratio")]
    if delay:out["series"].append(("Group delay",delay_f,delay,"s"))
    out["note"]="Coherence is informative only across multiple excited segments; group delay uses adjacent excited bins and phase unwrap, subject to sampling and phase ambiguity."
    return out

def tone_grid(config,dt_ps,n):
    from .clocks import quantity,FREQ
    f=quantity(config["frequency"],FREQ,"hz","tone frequency")
    k=f*dt_ps*n/10**12
    if k.denominator!=1 or not 0<k<n/2:
        raise ValidationError("Tone frequency must be a positive coherent DFT bin below Nyquist")
    return float(f),int(k)

def project_tone(values,k):
    n=len(values)
    # Integer bin phase reduction keeps long, high frequency records stable.
    coeff=[v*cmath.exp(-2j*math.pi*((k*j)%n)/n) for j,v in enumerate(values)]
    return complex(math.fsum(v.real for v in coeff),math.fsum(v.imag for v in coeff))/n
