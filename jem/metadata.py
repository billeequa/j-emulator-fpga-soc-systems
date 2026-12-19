"""Discoverable parameter descriptions. Interfaces and timing use actual IP validators."""
from .project import CATALOG, REAL, PLUGINS, ValidationError, catalog_info
from .ip import ONE_BIT, describe
from .fixed import KINDS, STATEFUL, BINARY, ROUND, OVERFLOW
from .stream import OPS, DSP, DUAL
from .rf import WAVES

_MISSING=object()
def spec(type,default=_MISSING,**rules):
    return {"type":type,**({"default":default} if default is not _MISSING else {}),**rules}
def integer(default=_MISSING,lo=0,hi=None,**kw):
    return spec("integer",default,minimum=lo,**({"maximum":hi} if hi is not None else {}),**kw)
def number(default=_MISSING,**kw):return spec("number",default,**kw)
def enum(default,values):return spec("string",default,enum=list(values))
def time(default=_MISSING,**kw):return spec("time",default,units=["ps","ns","us","ms","s"],**kw)
def fmt(default=_MISSING):return spec("fixed_format",default,fields={"width":integer(16,1,32),"fraction":integer(lo=0,hi=32,description="0..width; default min(12,width-1)"),"signed":spec("boolean",True)})
def array(default=_MISSING,**kw):return spec("array",default,**kw)
def source():return spec("project_relative_path",required=True)

def schema(kind):
    if kind not in CATALOG:raise ValidationError(f"Unknown IP kind {kind}")
    k=kind; s={};ex={};notes=[]
    def add(**fields):s.update(fields)
    def example(**fields):ex.update(fields)
    if k not in REAL and k not in ONE_BIT and k not in ("clock","verilog","verilog_seq","subsystem","tcp_component"):
        add(width=spec("bit_width",32 if k=="mmio_register" else 12 if k in ("sampled_adc","sampled_dac") else 8,minimum=1,maximum=64,format="integer or [N..0]"))
    if k not in ("clock","power_reset","subsystem") and k not in KINDS and k not in OPS:
        add(initial=spec("number" if k in REAL else "word",0,description="Initial value, where stateful"))
    if k in ("constant","input_pin","real_constant"):add(value=spec("number" if k=="real_constant" else "word",0))
    if k=="clock":
        add(period=time("10ns"),frequency=spec("frequency",units=["Hz","kHz","MHz","GHz"],description="Alternative to period"),first_edge=time(description="Defaults to one period"),jitter=time(0),seed=integer(hi=2**64-1));notes.append("Exactly one period/frequency choice; period >=2ps; jitter bounded by edge interval.")
    if k in ("counter","reset_counter"):add(increment=spec("word",1))
    if k in ("gain","adc","dac"):add(scale=number(1))
    if k in ("ram","fifo","stream_fifo","dual_clock_fifo","dual_port_ram"):add(depth=integer(16,1,1048576))
    if k in ("slice","zero_extend","sign_extend","equal","less_than","signed_less_than","pwm","fir"):add(input_width=spec("bit_width",8,minimum=1,maximum=64))
    if k=="slice":add(lsb=integer(0,0,63))
    if k=="concat":add(a_width=integer(4,1,64),b_width=integer(4,1,64));notes.append("width must equal a_width+b_width")
    if k=="pwm":add(cycles=integer(lo=1,description="Default 2**input_width"))
    if k=="rom":add(words=array(required=True,min_items=1,max_items=1048576,items="word"));example(words=[0,1])
    if k=="fir":add(frac_bits=integer(0,0,63),coefficients=array(required=True,min_items=1,max_items=4096,items="signed int32"));example(coefficients=[1])
    if k=="power_reset":add(release=time("100ns"),active=integer(1,0,1))
    if k=="state_space":add(A=array(required=True),B=array(required=True),x0=array(required=True,min_items=1,max_items=32));example(A=[[-1]],B=[1],x0=[0]);notes.append("A is NxN, B and x0 length N")
    if k=="linear_state":add(coefficient=number(-1),gain=number(1))
    if k in ("integrator","linear_state","python_ode","c_ode","state_space"):add(max_step=time(description="Optional maximum permitted solver interval"))
    if k in PLUGINS or k in ("verilog","verilog_seq","subsystem"):add(source=source());example(source={"python":"src/environment/model.py","c":"src/environment/model.c","processor":"src/processor/task.c","fpga":"src/fpga/module.v"}.get(CATALOG[k][2],"components/block.json"))
    if k in PLUGINS:
        add(param=spec("number" if k in REAL else "word",0),checkpoint=spec("string",description="Optional stateless assertion; otherwise explicit state hooks required"))
        example(source=("src/processor/task.c" if CATALOG[k][2]=="processor" else "src/environment/model."+("py" if k.startswith("python") else "c")))
    if k in ("verilog","verilog_seq"):add(parameters=spec("object",{}),initials=spec("object",{}))
    if k=="subsystem":example(source="components/block.json")
    if k in ("processor_mmio","tcp_processor"):add(bus=spec("string",required=True));example(bus="control")
    if k in ("tcp_processor","tcp_component"):
        add(host=spec("string","127.0.0.1"),port=integer(8766,1,65535),timeout_seconds=number(5,minimum=.05,maximum=60),allow_remote=spec("boolean",False))
        if k=="tcp_component":add(inputs=spec("port_map",{"a":"real"}),outputs=spec("port_map",{"out":"real"}))
        notes.append("Loopback by default, reviewed peers require explicit trust. Synchronous exchange at rising edges.")
    if k in ("generator","modulator"):
        add(wave=enum("sine",WAVES if k=="generator" else WAVES[:-1]),frequency=spec("frequency","1MHz",minimum_hz=0,maximum_hz=500000000000),
            amplitude=number(1),offset=number(0),phase=number(0,unit="radian"),duty=number(.5,minimum=0,maximum=1),pulse_width=time(),delay=time(0),
            end_frequency=spec("frequency",description="Defaults to frequency"),sweep_duration=time("1ms"))
    if k=="waveform":add(points=array(description="Ordered [time,value] pairs"),source=spec("project_relative_path",description="Alternative CSV: time_ps,value"),interpolation=enum("hold",("hold","linear")));example(points=[[0,0],["10ns",1]])
    if k=="noise":add(distribution=enum("normal",("normal","uniform")),amplitude=number(1,minimum=0),offset=number(0),seed=integer(hi=2**64-1))
    if k=="real_delay":add(cycles=integer(1,0,100000),delay=time(description="Alternative; integer unjittered clock periods"))
    if k=="real_fir":add(coefficients=array([1],min_items=1,max_items=4096,items="number"))
    if k=="real_iir":add(a=array([1],min_items=1,max_items=64),b=array([1],min_items=1,max_items=64));notes.append("a[0] nonzero")
    if k in ("sampled_adc","sampled_dac"):
        add(width=spec("bit_width",12,minimum=1,maximum=32),minimum=number(-1),maximum=number(1),encoding=enum("offset_binary",("offset_binary","twos_complement")),
            gain=number(1),offset=number(0),noise_rms=number(0,minimum=0),seed=integer(hi=2**64-1),latency_cycles=integer(1,0,100000))
    if k=="real_clip":add(minimum=number(-1),maximum=number(1))
    if k=="real_expression":add(expression=spec("math_expression",required=True,variables=["a","b","t"]));example(expression="a+b")
    if k in KINDS or k in DSP:
        add(**fmt()["fields"],rounding=enum("nearest_even",ROUND),overflow=enum("saturate",OVERFLOW))
        if k in KINDS:
            add(input_format=fmt(),b_format=fmt(),latency_cycles=integer(1 if k in STATEFUL else 0,1 if k in STATEFUL else 0,4096))
            if k=="fixed_constant":add(value=number(0))
            else:add(initial=spec("word",0))
            if k in ("fixed_fir","fixed_iir"):
                add(coefficient_format=fmt(),coefficients=array(required=True));example(coefficients=[1] if k=="fixed_fir" else [.5,.25,-.1])
            if k=="fixed_pi":notes.append("a=error, b=Kp, c=discrete Ki; saturation required; conditional anti-windup.")
        if k in ("fixed_cic_decimate","fixed_cic_interpolate","stream_fir","fixed_pid"):add(input_format=fmt())
    if k in ("stream_register","stream_fifo","dual_clock_fifo"):add(format=fmt())
    if k in ("fixed_cordic","fixed_dds"):add(iterations=integer(24,4,30),iterations_per_cycle=integer(lo=1,hi=30,description="Default iterations; <= iterations"))
    if k in ("fixed_cic_decimate","fixed_cic_interpolate"):add(rate=integer(4,2,4096),stages=integer(2,1,8),accumulator_width=integer(lo=1,hi=64,description="Default conservatively bounded width"))
    if k=="stream_fir":add(coefficient_format=fmt(),coefficients=array([.5,.5]),multipliers=integer(1,1,4096),sample_period=time())
    if k=="stream_fft":add(size=integer(16,2,1024),butterflies_per_cycle=integer(1,1,512),frame_period=time());notes.append("Size and butterflies_per_cycle must be powers of two; framed normalized FFT.")
    if k=="fixed_pid":add(gain_format=fmt(),kp=number(.5),ki=number(.0625),kd=number(0))
    if k in ("uart_rx","uart_tx"):add(cycles_per_bit=integer(8,4,1000000))
    if k in ("spi_master","spi_slave"):add(half_period_cycles=integer(4,1,1000000),mode=integer(0,0,3))
    if k in DUAL:notes.append("Two independent clock ports; ideal digital CDC behavior.")
    if k in OPS:notes.append("See actual ready/valid ports and timing; optional synchronous reset.")
    if "clk" in CATALOG[k][1] or k=="verilog_seq":add(allow_async=spec("boolean",False,description="Explicit raw asynchronous sampling; no metastability model"))
    # Instance examples omit optional defaults and expose validator-selected widths.
    return s,ex,notes

def block(kind,params=None,root=None):
    s,example,notes=schema(kind);params=example|dict(params or {})
    info=catalog_info()[kind]
    result={"kind":kind,**info,"parameter_schema":s,"example_params":example,"notes":notes,
            "instance_params":params,"validation":"Shared IP configurators; constraints involving wiring/clock rates require elaboration"}
    try:
        node={"id":"example","kind":kind,"params":params}
        if kind in ("subsystem","verilog","verilog_seq") and root is None:raise ValidationError("Provide --project and source parameter for imported interfaces")
        if kind=="subsystem":
            from .signals import describe_interfaces
            result["interface"]=describe_interfaces([node],root)["example"]
        else:result["interface"]=describe(node,root)
    except (ValueError,KeyError,TypeError,OSError,AttributeError) as e:result["interface_error"]=str(e)
    return result
