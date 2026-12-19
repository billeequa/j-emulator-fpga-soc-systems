"""Validation of standard IP configuration and estimated resources."""
from .signals import width
from .project import ValidationError, _uint, _number, ticks

ONE_BIT={"equal","less_than","signed_less_than","pwm","synchronizer","edge_detect","power_reset"}
def configure(n):
    k=n["kind"];p=n["params"];w=n["width"];id=n["id"]
    if k in ("equal","less_than","signed_less_than","pwm"):
        n["input_width"]=width(p.get("input_width",8),id)
    if k in ("slice","zero_extend","sign_extend"):
        iw=n["input_width"]=width(p.get("input_width",8),id)
        if k=="slice":
            low=p.get("lsb",0)
            if type(low)!=int or low<0 or low+w>iw:raise ValidationError(f"{id}: slice outside input")
            n["param"]=low
        else:
            if iw>w:raise ValidationError(f"{id}: extension must not narrow")
            n["param"]=iw
    if k=="concat":
        a=width(p.get("a_width",4),id);b=width(p.get("b_width",4),id)
        if a+b>64 or w!=a+b:raise ValidationError(f"{id}: concat output width must equal a_width+b_width")
        n.update(a_width=a,b_width=b,param=b)
    if k=="rom":
        table=p.get("words")
        if not isinstance(table,list) or not 1<=len(table)<=1048576:raise ValidationError(f"{id}: ROM requires 1..1048576 words")
        n["table"]=[_uint(v,w,id) for v in table];n["param"]=len(table)
    if k=="pwm":
        period=p.get("cycles",2**n["input_width"])
        if type(period)!=int or not 1<=period<=min(2**n["input_width"],2**64-1):raise ValidationError(f"{id}: invalid PWM period")
        n["param"]=period
    if k=="nco":n["lowered"]="accumulator"
    if k=="fir":
        n["input_width"]=width(p.get("input_width",w),id)
        frac=p.get("frac_bits",0);coeff=p.get("coefficients")
        if type(frac)!=int or not 0<=frac<=63 or not isinstance(coeff,list) or not 1<=len(coeff)<=4096 or any(type(v)!=int or not -(2**31)<=v<2**31 for v in coeff):
            raise ValidationError(f"{id}: FIR requires 1..4096 signed 32-bit coefficients and frac_bits 0..63")
        n.update(param=len(coeff),frac_bits=frac,table=[v&((1<<64)-1) for v in coeff])
    if k=="power_reset":
        release=ticks(p.get("release","100ns"));active=p.get("active",1)
        if release==0 or type(active)!=int or active not in (0,1):raise ValidationError(f"{id}: reset requires positive release and active=0 or 1")
        n.update(initial=active,first=release)
    if k=="state_space":
        import struct
        a=p.get("A");b=p.get("B");x=p.get("x0")
        if not isinstance(x,list) or not 1<=len(x)<=32:raise ValidationError(f"{id}: x0 must contain 1..32 states")
        dim=len(x)
        if not isinstance(a,list) or len(a)!=dim or any(not isinstance(row,list) or len(row)!=dim for row in a) or not isinstance(b,list) or len(b)!=dim:
            raise ValidationError(f"{id}: A must be NxN, B and x0 length N")
        table=[_number(v,id) for v in [*(v for row in a for v in row),*b,*x]]
        n.update(param=dim,initial=table[-dim],table=[struct.unpack("=Q",struct.pack("=d",v))[0] for v in table])
    if k=="linear_state":
        n["coefficient"]=_number(p.get("coefficient",-1),id)
        n["param"]=_number(p.get("gain",1),id)

def resources(n,r,device=None):
    from .targets import dsp_tiles
    device=device or {}
    from .stream import OPS,resources as stream_resources
    if n['kind'] in OPS:return stream_resources(n,r,device)
    from .fixed import KINDS,resources as fixed_resources
    if n["kind"] in KINDS:return fixed_resources(n,r,device)
    k=n["lowered"];w=n["width"]
    if k=="mmio_register" or "clk" in n["ports"]:r["registers"]+=w
    if k in ("counter","add","subtract","xor","and","or","not","register_enable","shift_left","shift_right","reset_register","reset_counter","mux","equal","less_than","signed_less_than","accumulator","mac","shift_register","edge_detect","pwm"):
        r["logic"]+=max(w,n.get("input_width",w))
    if k=="synchronizer":r["registers"]+=1
    if k in ("ram","fifo","rom"):r["ram_bits"]+=w*n["param"]
    if k=="fir":
        r["dsp"]+=sum(dsp_tiles(n["input_width"],max(1,abs(v).bit_length()+1),device) for v in n["params"]["coefficients"]);r["registers"]+=n["input_width"]*n["param"]
    if k in ("multiply","mac"):r["dsp"]+=dsp_tiles(w,w,device)
    if n["kind"] in ("input_pin","output_pin"):r["io_pins"]+=w
    if k=="_expression":
        from .hdl import multiplication_widths
        r["logic"]+=w*n.get("hdl_cost",1)
        r["dsp"]+=sum(dsp_tiles(a,b,device) for a,b in multiplication_widths(n["hdl"]["ast"]))

def describe(node,root):
    """Describe a possibly incomplete GUI block without elaborating its wires."""
    from .project import CATALOG, REAL, safe_source
    from .signals import input_spec
    from .hdl import parse_verilog
    k=node["kind"];p=node.get("params",{})
    if k in ("verilog","verilog_seq"):
        h=parse_verilog(safe_source(root,p.get("source")),k=="verilog_seq",p.get("parameters"))
        return {"ports":list(h["inputs"]),"outputs":list(h["outputs"]),"inputs":h["inputs"],"widths":h["outputs"],
                "primary_output":h["output"],"clock":h["clocks"][0] if len(h["clocks"])==1 else None,"clocks":h["clocks"],
                "optional_ports":[port for port in h["inputs"] if not any(port in d["inputs"] for d in h["drivers"].values())],
                "input_types":{port:"clock" if port in h["clocks"] else "uint" for port in h["inputs"]},
                "output_types":{port:"uint" for port in h["outputs"]},"signed_ports":h["signed_ports"],"parameters":h["parameters"]}
    w=1 if k in ONE_BIT or k=="clock" else 64 if k in REAL else width(p.get("width",32 if k=="mmio_register" else 12 if k in ("sampled_adc","sampled_dac") else 8))
    n=dict(id=node["id"],kind=k,width=w,params=p)
    if k in ("ram","fifo"):n["param"]=p.get("depth",16)
    configure(n)
    from .rf import configure as configure_rf, extra_outputs
    configure_rf(n,root)
    from .tcp import configure as configure_tcp
    configure_tcp(n)
    from .fixed import configure as configure_fixed,outputs as fixed_outputs
    configure_fixed(n)
    from .stream import configure as configure_stream
    configure_stream(n)
    ports=n.get("ports",CATALOG[k][1])
    w=n["width"]
    widths={"out":w,**{key:bits for key,(_,bits) in extra_outputs(k,p).items()}}
    widths.update({key:1 for key in fixed_outputs(k)})
    if "output_specs" in n:widths={name:w for name,(_,w) in n["output_specs"].items()}
    if k=="tcp_component":widths={name:w for name,(_,w) in n["output_specs"].items()}
    if k=="fifo":widths.update(level=n["param"].bit_length(),empty=1,full=1)
    if k=="state_space":widths.update({f"x{i}":64 for i in range(n["param"])})
    types={port:("clock" if k=="clock" else "real" if k in REAL else "uint") for port in widths}
    types.update({port:spec[0] for port,spec in extra_outputs(k,p).items()})
    types.update({port:spec[0] for port,spec in n.get("output_specs",{}).items()})
    if n.get("type")=="real":types["out"]="real"
    estimate=None
    if CATALOG[k][2]=="fpga" and k!="subsystem":
        n.setdefault("lowered",k);n["ports"]=ports
        estimate=dict.fromkeys(("logic","registers","dsp","ram_bits","io_pins"),0)
        resources(n,estimate)
    return {"optional_ports":(["a","b","irq","reset"] if k in ("processor_mmio","tcp_processor") else n.get("optional_ports",[])),"fixed_format":n.get("fixed_format"),"fixed_outputs":n.get("fixed_output_specs",{"out":n["fixed_format"]} if "fixed_format" in n else {}),"fixed_inputs":n.get("fixed_inputs",{}),"ports":ports,"outputs":list(widths),"inputs":{port:input_spec(n,port)[1] for port in ports},
            "input_types":{port:input_spec(n,port)[0] for port in ports},
            "widths":widths,"clock":"clk" if "clk" in ports else None,"real":n.get("type")=="real" or k in REAL,
            "output_types":types,"nominal_resource_estimate":estimate,"timing":n.get("stream_details",n.get("fixed_details"))}
