"""Clocked streaming, multirate DSP and peripherals; configuration only."""
from fractions import Fraction
import math
from .project import ValidationError, _number, ticks
from .signals import width
from .fixed import format_of, packed, encode, decode, bounds, ROUND, OVERFLOW

# Shared native operation and port indices. The input indices are inserted by sim.py.
OPS={name:i for i,name in enumerate(("stream_register","stream_fifo","dual_clock_fifo","dual_port_ram",
    "fixed_complex_multiply","fixed_cordic","fixed_dds","fixed_cic_decimate","fixed_cic_interpolate",
    "stream_fir","stream_fft","fixed_pid","uart_tx","uart_rx","spi_master","spi_slave"))}
INPUTS=("a","b","c","d","e","f","valid","out_ready","reset","sclk","cs_n")
OUT=("out","ready","valid","q","last","overflow","inexact","busy","level","mosi","sclk","cs_n","miso","framing_error","overrun","conflict")
DUAL={"dual_clock_fifo","dual_port_ram"}
DSP=set(list(OPS)[4:12])
HANDSHAKE=["valid","out_ready","clk","reset"]
PORTS={
    **{k:["a",*HANDSHAKE] for k in ("stream_register","stream_fifo","fixed_cordic","fixed_dds","fixed_cic_decimate","fixed_cic_interpolate","stream_fir","fixed_pid")},
    "dual_clock_fifo":["a","valid","out_ready","clk","clk2","reset"],
    "dual_port_ram":["a","b","c","d","e","f","clk","clk2","reset"],
    "fixed_complex_multiply":["a","b","c","d",*HANDSHAKE],
    "stream_fft":["a","b",*HANDSHAKE],
    "uart_tx":["a","valid","clk","reset"],
    "uart_rx":["a","out_ready","clk","reset"],
    "spi_master":["a","b",*HANDSHAKE],
    "spi_slave":["a","b","sclk","cs_n","out_ready","clk","reset"],
}
OUTPUTS={
    **{k:["ready","valid","level"] for k in ("stream_register","stream_fifo","dual_clock_fifo")},
    "dual_port_ram":["q","conflict"],
    **{k:["ready","valid","q","overflow","inexact"] for k in ("fixed_complex_multiply","fixed_cordic","fixed_dds")},
    **{k:["ready","valid","overflow","inexact"] for k in ("fixed_cic_decimate","fixed_cic_interpolate","stream_fir","fixed_pid")},
    "stream_fft":["ready","valid","q","last","overflow","inexact","busy"],
    "uart_tx":["ready","busy"],"uart_rx":["valid","framing_error","overrun"],
    "spi_master":["ready","valid","busy","mosi","sclk","cs_n"],
    "spi_slave":["valid","miso","overrun"],
}

def integer(value,lo,hi,label):
    if type(value)!=int or not lo<=value<=hi:raise ValidationError(f"{label}: expected integer {lo}..{hi}")
    return value

def power2(v,low,high,label):
    integer(v,low,high,label)
    if v&(v-1):raise ValidationError(f"{label}: power of two required")
    return v

def quant(v,f,label,rounding,overflow):
    _number(v,label)
    raw,flags=encode(Fraction(str(v)),f,rounding,overflow)
    if flags["overflow"]:raise ValidationError(f"{label}: coefficient out of range")
    return raw

def configure(n):
    k=n["kind"]
    if k not in OPS:return
    p=n["params"];label=n["id"];w=width(p.get("width",16 if k in DSP else 8),label)
    rounding=p.get("rounding","nearest_even");overflow=p.get("overflow","saturate")
    if rounding not in ROUND or overflow not in OVERFLOW:raise ValidationError(f"{label}: invalid rounding/overflow")
    f=format_of(p,label) if k in DSP else format_of(p["format"],label) if "format" in p and k in ("stream_register","stream_fifo","dual_clock_fifo") else None
    af=format_of(p.get("input_format",f),label+".a") if k in ("stream_fir","fixed_cic_decimate","fixed_cic_interpolate","fixed_pid") else f
    if f:w=f["width"]
    if k in ("fixed_complex_multiply","fixed_cordic","fixed_dds","stream_fft","fixed_pid") and not f["signed"]:raise ValidationError(f"{label}: signed output required")
    if k=="fixed_pid" and (af!=f or overflow!="saturate"):raise ValidationError(f"{label}: PID requires identical signed input/output and saturation")
    qwidth=w;size=0;rate=1;stages=0;lanes=1;cf=f;acc=0;mode=0;data=[];memory=0
    specs={port:("clock",1) if port in ("clk","clk2") else ("uint",1) if port in ("valid","out_ready","reset","sclk","cs_n") else ("uint",w) for port in PORTS[k]}
    fixed_inputs={};fixed_out={}
    if f:
        if k not in ("fixed_cordic","fixed_dds"):specs["a"]=("uint",af["width"]);fixed_inputs["a"]=af
        fixed_out["out"]=f
    if k in ("stream_register","stream_fifo","dual_clock_fifo","dual_port_ram"):
        size=1 if k=="stream_register" else power2(p.get("depth",16),2,1048576,label+".depth") if k=="dual_clock_fifo" else integer(p.get("depth",16),1,1048576,label+".depth")
        memory=size
        if k=="dual_port_ram":
            aw=max(1,(size-1).bit_length());specs.update(b=("uint",aw),c=("uint",1),e=("uint",aw),f=("uint",1))
    if k=="fixed_complex_multiply":
        for port in ("b","c","d"):fixed_inputs[port]=f
        fixed_out["q"]=f
    if k in ("fixed_cordic","fixed_dds"):
        specs["a"]=("uint",32);fixed_out["q"]=f
        stages=integer(p.get("iterations",24),4,30,label+".iterations")
        lanes=integer(p.get("iterations_per_cycle",stages),1,stages,label+".iterations_per_cycle")
        data=[round(math.prod(1/math.sqrt(1+2**(-2*i)) for i in range(stages))*2**30),
              *[round(math.atan(2**-i)/(2*math.pi)*2**32) for i in range(stages)]]
    if k in ("fixed_cic_decimate","fixed_cic_interpolate"):
        rate=integer(p.get("rate",4),2,4096,label+".rate");stages=integer(p.get("stages",2),1,8,label+".stages")
        needed=af["width"]+(rate**stages-1).bit_length()
        acc=integer(p.get("accumulator_width",needed),needed,64,label+".accumulator_width") if needed<=64 else 0
        if not acc:raise ValidationError(f"{label}: CIC worst-case gain exceeds 64-bit accumulator capacity")
        memory=2*stages
    if k=="stream_fir":
        cf=format_of(p.get("coefficient_format",f),label+".coefficient")
        coeff=p.get("coefficients",[.5,.5])
        if not isinstance(coeff,list) or not 1<=len(coeff)<=4096:raise ValidationError(f"{label}: expected 1..4096 coefficients")
        size=len(coeff);lanes=integer(p.get("multipliers",1),1,size,label+".multipliers")
        data=[quant(v,cf,label,rounding,overflow) for v in coeff]
        bound=sum(abs(decode(v,cf))*(1<<cf["fraction"]) for v in data)*max(map(abs,bounds(af)))
        if bound>2**64-1:raise ValidationError(f"{label}: FIR wide accumulator exceeds 64 magnitude bits")
        memory=size
    if k=="stream_fft":
        size=power2(p.get("size",16),2,1024,label+".size");lanes=power2(p.get("butterflies_per_cycle",1),1,size//2,label+".butterflies_per_cycle")
        stages=size.bit_length()-1;fixed_inputs["b"]=f;fixed_out["q"]=f
        memory=2*size
        # Q2.30 twiddle factors as two's-complement 32-bit words.
        data=[v&0xffffffff for j in range(size//2) for v in (round(math.cos(-2*math.pi*j/size)*2**30),round(math.sin(-2*math.pi*j/size)*2**30))]
    if k=="fixed_pid":
        cf=format_of(p.get("gain_format",f),label+".gain")
        data=[quant(p.get(g,v),cf,label+"."+g,rounding,overflow) for g,v in (("kp",.5),("ki",.0625),("kd",0))]
        # P, I, D products plus state; prove sum safe before execution.
        gain=[abs(decode(v,cf))*(1<<cf["fraction"]) for v in data];span=max(map(abs,bounds(f)));lo,hi=bounds(f)
        if (sum(gain[:2])*span+gain[2]*(hi-lo)+((1<<cf["fraction"])-1)*3)//(1<<cf["fraction"])+span>2**64-1:
            raise ValidationError(f"{label}: PID accumulator bound exceeds 64 bits")
    if k in ("uart_tx","uart_rx"):
        qwidth=8 if k=="uart_rx" else 1;specs["a"]=("uint",8 if k=="uart_tx" else 1)
        rate=integer(p.get("cycles_per_bit",8),4,1000000,label+".cycles_per_bit")
    if k in ("spi_master","spi_slave"):
        rate=integer(p.get("half_period_cycles",4),1,1000000,label+".half_period_cycles")
        mode=integer(p.get("mode",0),0,3,label+".mode")
        specs["b"]=("uint",1)
    outputs={"out":("uint",qwidth if k.startswith("uart_") else w)}
    for name in OUTPUTS[k]:
        outputs[name]=("uint",w if name=="q" else (size.bit_length() if name=="level" else 1))
    n.update(width=outputs["out"][1],type="uint",ports=list(specs),port_specs=specs,clock_port="clk",
             clock2_port="clk2" if k in DUAL else None,optional_ports=["reset"],lowered="_stream",
             output_specs=outputs,fixed_inputs=fixed_inputs,fixed_output_specs=fixed_out,param=32+memory,
             table=[OPS[k],packed(f) if f else 0,packed(af) if af else 0,ROUND[rounding],OVERFLOW[overflow],size,rate,stages,lanes,packed(cf) if cf else 0,acc,mode,*data],
             stream_details={"kind":k,"depth_or_size":size,"rate":rate,"stages":stages,"parallel_units":lanes,
                             "payload_format":f,"input_format":af,"rounding":rounding,"overflow":overflow,
                             "clock_ports":["clk","clk2"] if k in DUAL else ["clk"]})
    if f:n["fixed_format"]=f
    if k=="uart_tx":n["initial"]=1
    else:n["initial"]=0
    if k in ("fixed_complex_multiply","fixed_pid"):n["stream_details"]["minimum_accept_interval"]=2
    if k=="fixed_cic_decimate":n["stream_details"].update(minimum_accept_interval=2,steady_accepted_samples_per_group=rate,minimum_group_cycles=rate+1)
    if k=="fixed_cic_interpolate":n["stream_details"]["minimum_accept_interval"]=rate+1
    if k=="uart_tx":n["stream_details"]["minimum_accept_interval"]=10*rate+1
    if k=="spi_master":n["stream_details"]["minimum_accept_interval"]=2*w*rate+2
    if k in ("fixed_cordic","fixed_dds"):n["stream_details"].update(compute_cycles=(stages+lanes-1)//lanes,minimum_accept_interval=(stages+lanes-1)//lanes+1)
    if k=="stream_fir":n["stream_details"].update(compute_cycles=(size+lanes-1)//lanes,minimum_accept_interval=(size+lanes-1)//lanes+1)
    if k=="stream_fft":n["stream_details"].update(compute_cycles=stages*(size//2)//lanes,minimum_frame_interval=2*size+stages*(size//2)//lanes,storage_architecture="register array",logical_reads_writes_per_compute_edge=4*lanes)

def resources(n,r,device):
    from .targets import dsp_tiles
    k=n["kind"];t=n["table"];w=n["width"];size,rate,stages,lanes=t[5:9]
    r["registers"]+=w+8;r["logic"]+=w+8
    if k in ("stream_fifo","dual_clock_fifo","dual_port_ram"):
        r["ram_bits"]+=size*w
    if k=="dual_clock_fifo":r["registers"]+=6*(size.bit_length())
    if k in ("fixed_complex_multiply","fixed_pid"):r["dsp"]+=(4 if k=="fixed_complex_multiply" else 3)*dsp_tiles(w,w if k=="fixed_complex_multiply" else t[9]&255,device)
    if k=="stream_fir":
        r["dsp"]+=lanes*dsp_tiles(t[2]&255,t[9]&255,device);r["registers"]+=size*(t[2]&255)+65
    if k=="stream_fft":r["dsp"]+=lanes*4*dsp_tiles(w,32,device);r["logic"]+=lanes*w*4;r["registers"]+=2*size*w
    if k in ("fixed_cordic","fixed_dds"):r["logic"]+=lanes*32*3;r["registers"]+=96
    if k.startswith("fixed_cic"):r["registers"]+=2*stages*t[10];r["logic"]+=2*stages*t[10]
    if k in ("uart_tx","uart_rx","spi_master","spi_slave"):r["registers"]+=w+2*rate.bit_length()+8
