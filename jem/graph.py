"""Validate, flatten, type-check and schedule the saved graph."""
from .project import CATALOG, REAL, PLUGINS, INDEX, ValidationError, ticks, _uint, _number, safe_source
from .hierarchy import expand
from .signals import width
from .ip import configure, resources as use_resources, ONE_BIT
from .wiring import wire_graph
from .targets import validate as validate_target
from .clocks import configure_clock
from .rf import configure as configure_rf, extra_outputs, BUFFERED
from .tcp import configure as configure_tcp
from .fixed import KINDS as FIXED, configure as configure_fixed, outputs as fixed_outputs

def elaborate(self,policy=None):
    d=self.data
    if d.get("schema")!=1: raise ValidationError("Unsupported project schema")
    policy=policy or d.get("policy","advisory")
    if policy not in ("strict","advisory","unconstrained"): raise ValidationError("Unknown policy")
    devices=d["devices"]
    for id,dev in devices.items():
        if not INDEX.fullmatch(id): raise ValidationError(f"Invalid device {id}")
        validate_target(dev)
    nodes,wires,aliases=expand(d,self.root); ids={}; memory_words=0
    for i,n in enumerate(nodes):
        id=n["id"]; k=n["kind"]; p=n.setdefault("params",{})
        if not INDEX.fullmatch(id) or id in ids or k not in CATALOG: raise ValidationError(f"Invalid or duplicate node {id}")
        ids[id]=i
        w=width(p.get("width",32 if k=="mmio_register" else 12 if k in ("sampled_adc","sampled_dac") else 8),id)
        n["width"]=1 if k=="clock" or k in ONE_BIT else 64 if k in REAL else w
        if k in ("verilog","verilog_seq"):n["width"]=n["hdl"]["width"]
        n["type"]="real" if k in REAL else "clock" if k=="clock" else "uint"
        n["ports"]=list(CATALOG[k][1]); n["inputs"]={}; n["lowered"]=k
        if k in ("verilog","verilog_seq"):
            h=n["hdl"];n["ports"]=list(h["inputs"]);n["clock_port"]=h["clock"]
            n["port_specs"]={name:("clock" if name==h["clock"] else "uint",w) for name,w in h["inputs"].items()}
            n["lowered"]="_expression";n["hdl_cost"]=h["cost"]
        else:n["clock_port"]="clk" if "clk" in n["ports"] else None
        if k=="tcp_component":
            from .tcp import interface
            _,out=interface(p);n["type"],n["width"]=out["out"]
        n["initial"]=0 if k=="fixed_constant" else _number(p.get("initial",p.get("value",0)),id) if n["type"]=="real" else _uint(p.get("initial",p.get("value",0)),n["width"],id)
        if k in ("constant","input_pin"): n["initial"]=_uint(p.get("value",0),w,id)
        if k=="real_constant": n["initial"]=_number(p.get("value",0),id)
        if k=="clock":
            n.update(configure_clock(p,id))
            if n["initial"]!=0: raise ValidationError(f"{id}: clock initial value must be 0")
        if k in ("counter","reset_counter"): n["param"]=_uint(p.get("increment",1),w,id)
        if k in ("gain","adc","dac"):
            n["param"]=_number(p.get("scale",1),id)
            if k in ("adc","dac") and n["param"]<=0: raise ValidationError(f"{id}: scale must be > 0")
        if k in ("ram","fifo"):
            depth=p.get("depth",16)
            if type(depth)!=int or not 1<=depth<=1048576:raise ValidationError(f"{id}: depth must be 1..1048576")
            memory_words+=depth
            if memory_words>16777216:raise ValidationError("Simulation memory exceeds 16M words")
            n["param"]=depth
        if k in PLUGINS or k in ("verilog","verilog_seq"):
            n["source"]=safe_source(self.path.parent,p.get("source"))
            if k in PLUGINS: n["param"]=_number(p.get("param",0),id) if k in REAL else _uint(p.get("param",0),64,id)
        configure(n)
        configure_rf(n,self.root)
        configure_tcp(n)
        configure_fixed(n)
        if k in FIXED:
            memory_words+=n.get("param",0)
            if memory_words>16777216:raise ValidationError("Simulation memory exceeds 16M words")
        if k=="tcp_component":
            memory_words+=n["param"]
            if memory_words>16777216:raise ValidationError("Simulation memory exceeds 16M words")
        if k in BUFFERED:
            memory_words+=n["param"]
            if memory_words>16777216:raise ValidationError("Simulation memory exceeds 16M words")
        if k in ("rom","fir"):
            memory_words+=n["param"]
            if memory_words>16777216:raise ValidationError("Simulation memory exceeds 16M words")
        if CATALOG[k][2]=="fpga" and n.get("device") not in devices:
            raise ValidationError(f"{id}: choose existing FPGA device")
    for i,n in enumerate(list(nodes)):
        for index,port in enumerate(fixed_outputs(n["kind"])):
            key=n["id"]+"."+port;ids[key]=len(nodes)
            nodes.append(dict(id=key,kind="_fixed_view",lowered="_fixed_view",type="uint",width=1,
                params={},ports=["a"],inputs={"a":i},initial=0,param=index,synthetic=True))
        if n["kind"]=="tcp_component":
            for index,(port,(typ,w)) in enumerate(n["output_specs"].items()):
                if index==0:continue
                key=n["id"]+"."+port;ids[key]=len(nodes)
                nodes.append(dict(id=key,kind="_tcp_view",lowered="_tcp_view",type=typ,width=w,params={},ports=["a"],inputs={"a":i},initial=0.0 if typ=="real" else 0,param=index,synthetic=True))
        for port,(typ,w) in extra_outputs(n["kind"],n["params"]).items():
            key=n["id"]+"."+port;ids[key]=len(nodes)
            nodes.append(dict(id=key,kind="_rf_view",lowered="_rf_view",type=typ,width=w,params={},ports=["a"],inputs={"a":i},initial=0.0 if typ=="real" else 0,param=0,synthetic=True))
        if n["kind"]=="state_space":
            for index in range(n["param"]):
                key=f"{n['id']}.x{index}";ids[key]=len(nodes)
                nodes.append(dict(id=key,kind="_state_view",lowered="_state_view",type="real",width=64,
                                  params={},ports=["a"],inputs={"a":i},initial=0.0,param=index,synthetic=True))
        if n["kind"]!="fifo":continue
        for port,status_width,flag in (("level",n["param"].bit_length(),0),("empty",1,1),("full",1,2)):
            key=n["id"]+"."+port
            ids[key]=len(nodes)
            nodes.append({"id":key,"kind":"_fifo_status","lowered":"_fifo_status","type":"uint","width":status_width,
                          "params":{},"ports":["a"],"inputs":{"a":i},"initial":0,"param":flag,"device":n["device"]})
    wire_graph(nodes,ids,wires,aliases)
    for n in nodes:
        if n["kind"]=="real_delay" and "delay" in n["params"] and "clk" in n["inputs"]:
            c=nodes[n["inputs"]["clk"]];period=c["period_exact_ps"]
            from fractions import Fraction
            ratio=Fraction(ticks(n["params"]["delay"])*period["denominator"],period["numerator"])
            if ratio.denominator!=1 or ratio>100000 or c["param"]:raise ValidationError(f"{n['id']}: delay must be an integer number of unjittered clock periods, up to 100000")
            n["param"]=int(ratio);memory_words+=n["param"]
            if memory_words>16777216:raise ValidationError("Simulation memory exceeds 16M words")
    for n in nodes:
        required={"clk"} if n["kind"] in ("processor_mmio","tcp_processor") else set(n["ports"])
        if not required<=set(n["inputs"]): raise ValidationError(f"{n['id']}: missing ports {required-set(n['inputs'])}")
    comb={i for i,n in enumerate(nodes) if (n["ports"] or n["lowered"]=="_expression") and not n.get("clock_port")} | {i for i,n in enumerate(nodes) if n["kind"] in ("generator","waveform")}
    order=[]; visiting=set(); done=set()
    def visit(i):
        if i in visiting: raise ValidationError(f"Combinational cycle at {nodes[i]['id']}")
        if i in done or i not in comb: return
        visiting.add(i)
        for j in nodes[i]["inputs"].values(): visit(j)
        visiting.remove(i); done.add(i); order.append(i)
    for i in sorted(comb): visit(i)
    # Propagate digital clock domains through combinational paths.
    domains=[set() for n in nodes]
    for i,n in enumerate(nodes):
        if n.get("clock_port"): domains[i]={n["inputs"][n["clock_port"]]}
    for i in order:
        domains[i]=set().union(*(domains[j] for j in nodes[i]["inputs"].values()))
    clocks_report={n["id"]:{"period_ps":n["period_exact_ps"],"first_edge_ps":n["first"],
                               "first_edge_fraction":{"numerator":n["first_rem"],"denominator":n["half_den"]},
                               "quantization":"floor, <1ps before jitter", "jitter_ps":n["param"], "duty_cycle_nominal":0.5}
                   for n in nodes if n["kind"]=="clock"}
    solvers={}
    methods={"integrator":("euler",1),"linear_state":("exact_held_linear",None),
             "python_ode":("scalar_rk4",4),"c_ode":("scalar_rk4",4),"state_space":("coupled_linear_rk4",4)}
    for n in nodes:
        if n["kind"] not in methods:continue
        c=nodes[n["inputs"][n["clock_port"]]];clock=clocks_report[c["id"]]
        max_step=ticks(n["params"]["max_step"]) if "max_step" in n["params"] else None
        period=c["period_exact_ps"]
        ceil_period=(period["numerator"]+period["denominator"]-1)//period["denominator"]
        if max_step is not None and max(c["first"]+c["param"],ceil_period+2*c["param"])>max_step:
            raise ValidationError(f"{n['id']}: sample interval exceeds max_step; choose a faster clock")
        method,order_expected=methods[n["kind"]]
        solvers[n["id"]]={"method":method,"expected_order":order_expected,"precision":"binary64",
                          "clock":c["id"],"period_ps":clock["period_ps"],"max_step_ps":max_step,
                          "input_policy":"previous settled sample held over interval",
                          "output_policy":"publish at rising edges",
                          "accuracy_limit":"fixed step; stability and modeling bandwidth must be verified by user"}
    warnings=[]
    for n in nodes:
        if n.get("clock_port"):
            c=n["inputs"][n["clock_port"]]
            for p,j in n["inputs"].items():
                if p!=n["clock_port"] and domains[j]-{c} and n["kind"]!="synchronizer":
                    if n["params"].get("allow_async") is not True: raise ValidationError(f"{n['id']}.{p}: crossing clock domains; explicit allow_async required")
                    warnings.append(f"{n['id']}.{p}: raw asynchronous crossing (no metastability model)")
    from .mmio import validate_buses
    validate_buses(d.get("buses",{}),nodes)
    resources={id:{k:0 for k in ("logic","registers","dsp","ram_bits","io_pins","clock_domains","ram_blocks")} for id in devices}
    clocks={id:set() for id in devices}
    for n in nodes:
        if n.get("synthetic") or n["kind"]=="_fifo_status" or CATALOG[n["kind"]][2]!="fpga": continue
        r=resources[n["device"]];use_resources(n,r)
        if n["lowered"]=="_expression" and n.get("clock_port") and "clk" not in n["ports"]:r["registers"]+=n["width"]
        if n.get("clock_port"):clocks[n["device"]].add(n["inputs"][n["clock_port"]])
        if n["kind"] in ("ram","fifo","rom"):
            block=devices[n["device"]].get("ram_block_bits",10240)
            if type(block)!=int or block<=0:raise ValidationError("Invalid ram_block_bits")
            r["ram_blocks"]+=(n["param"]*n["width"]+block-1)//block
    for id in devices:resources[id]["clock_domains"]=len(clocks[id])
    for id,r in resources.items():
        for k,v in r.items():
            limit=devices[id]["resources"].get(k)
            if limit is not None and v>limit and policy!="unconstrained":
                msg=f"{id}: {k} estimate {v} exceeds {limit}"
                if policy=="strict": raise ValidationError(msg)
                warnings.append(msg)
    from .rf import RF
    signal_models={}
    for n in nodes:
        if n["kind"] not in RF and n["kind"] not in ("tcp_component","tcp_processor"):continue
        info={"kind":n["kind"],"type":n["type"],"clock":nodes[n["inputs"]["clk"]]["id"] if "clk" in n["inputs"] else None}
        if n["kind"] in ("sampled_adc","sampled_dac","real_delay"):info["latency_cycles"]=n["param"]
        if n["kind"]=="generator":info.update(frequency_cycles_per_ps={"numerator":n["period"],"denominator":n["first"]},evaluation="at event and observation times")
        if n["kind"].startswith("tcp_"):info.update(mode="synchronous",host=n["params"].get("host","127.0.0.1"),port=n["params"].get("port",8766))
        signal_models[n["id"]]=info
    return nodes,order,{"fixed_point":{n["id"]:n.get("fixed_details",{"output":n.get("fixed_format")}) for n in nodes if n["kind"] in FIXED},"signal_models":signal_models,"resources":resources,"limits":{k:v["resources"] for k,v in devices.items()},"warnings":warnings,"aliases":aliases,"clocks":clocks_report,"solvers":solvers,"model":"synthetic estimates, not synthesis"}
