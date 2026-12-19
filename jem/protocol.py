"""Sampled logic/protocol decoders; no claims about unobserved transitions."""
import bisect
from .project import ValidationError,ticks

def bits(values,name):
    if any(v not in (0,1) for v in values):raise ValidationError(f"{name}: expected digital logic levels 0/1")
    return values

def limit(config):
    n=config.get("max_words",1024)
    if type(n)!=int or not 1<=n<=4096:raise ValidationError("max_words must be 1..4096")
    return n

def uart(config,times,values):
    """Nearest sampled bit center, 5..9 bits, parity, one/two stop bits."""
    bits(values,"UART");period=ticks(config["bit_period"]);dt=times[1]-times[0]
    width=config.get("data_bits",8);parity=config.get("parity","none");stop=config.get("stop_bits",1)
    if type(width)!=int or not 5<=width<=9 or parity not in ("none","even","odd") or type(stop)!=int or stop not in (1,2) or period<8*dt:
        raise ValidationError("UART requires valid framing and >=8 samples per bit")
    cap=limit(config);events=[];total=0;incomplete=0;bad=0;i=1
    def read_at(t):
        j=bisect.bisect_left(times,t)
        if j>=len(times):return None
        if j and t-times[j-1]<times[j]-t:j-=1
        return values[j]
    while i<len(times):
        if values[i-1]!=1 or values[i]!=0:i+=1;continue
        start=times[i];nbits=1+width+(parity!="none")+stop
        sampled=[read_at(start+((2*k+1)*period)//2) for k in range(nbits)]
        if any(v is None for v in sampled):incomplete+=1;break
        if sampled[0]!=0:i+=1;continue
        v=sum(sampled[k+1]<<k for k in range(width));errors=[]
        if parity!="none" and (sum(sampled[1:1+width])+sampled[width+1])%2!=(parity=="odd"):errors.append("parity")
        if not all(sampled[-stop:]):errors.append("framing")
        total+=1;bad+=bool(errors)
        if len(events)<cap:events.append({"time_ps":start,"value":v,"errors":errors})
        # Resume before the next start boundary, not after a full oversampling step.
        i=max(i+1,bisect.bisect_left(times,start+nbits*period-period//4))
    return {"protocol":"uart","words":events,"total_words":total,"omitted_words":total-len(events),"incomplete_frames":incomplete,"error_frames":bad,
            "note":"Sampled UART; start uncertainty up to one acquisition interval; no detection of unobserved transitions"}

def spi(config,times,clock,data,select):
    bits(clock,"SPI clock");bits(data,"SPI data");bits(select,"SPI select")
    mode=config.get("spi_mode",0);width=config.get("word_bits",8);msb=config.get("msb_first",True);active=config.get("select_active",0)
    if type(mode)!=int or mode not in range(4) or type(width)!=int or not 1<=width<=64 or type(msb)!=bool or active not in (0,1):raise ValidationError("Invalid SPI framing")
    rising=mode in (0,3);cap=limit(config);words=[];total=0;partial=0;uncertain=0;v=0;n=0;ambiguous=select[0]==active;start=None
    for i in range(1,len(times)):
        sample = clock[i]!=clock[i-1] and bool(clock[i])==rising
        # In CPHA=1 the modeled master deselects on the final sampling edge.
        # As in spi_slave(), keep this bit. The select change flags ambiguity.
        last = mode in (1,3) and sample and select[i-1]==active and n==width-1
        if select[i]!=active and not last:
            if n:partial+=1
            n=0;v=0;ambiguous=False
            continue
        if not sample:continue
        if not n:start=times[i]
        ambiguous |= data[i]!=data[i-1] or select[i]!=select[i-1]
        v=(v<<1)|int(data[i]) if msb else v|(int(data[i])<<n);n+=1
        if n==width:
            total+=1;uncertain+=ambiguous
            if len(words)<cap:words.append({"start_ps":start,"time_ps":times[i],"value":v,"ambiguous":ambiguous})
            n=0;v=0;ambiguous=False
    return {"protocol":"spi","words":words,"total_words":total,"omitted_words":total-len(words),"partial_words":partial+bool(n),"ambiguous_words":uncertain,
            "note":"Settled sampled edges; same-observation data/select transition flagged ambiguous; clock transitions between observations may be missed"}
