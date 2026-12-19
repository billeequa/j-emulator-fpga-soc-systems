"""Validate, flatten, type-check and schedule the saved graph."""
from .project import CATALOG, REAL, PLUGINS, INDEX, ValidationError, ticks, _uint, _number, safe_source
from .hierarchy import expand
from .hdl import parse_verilog

def elaborate(self,policy=None):
    d=self.data
    if d.get("schema")!=1: raise ValidationError("Unsupported project schema")
    policy=policy or d.get("policy","advisory")
    if policy not in ("strict","advisory","unconstrained"): raise ValidationError("Unknown policy")
    devices=d["devices"]
    for id,dev in devices.items():
        if not INDEX.fullmatch(id): raise ValidationError(f"Invalid device {id}")
        for k in ("logic","registers","dsp","ram_bits"):
            v=dev["resources"].get(k)
            if v is not None and (type(v)!=int or v<0): raise ValidationError(f"Invalid {id}.{k} budget")
    nodes,wires,aliases=expand(d,self.root); ids={}; memory_words=0
    for i,n in enumerate(nodes):
        id=n["id"]; k=n["kind"]; p=n.setdefault("params",{})
        if not INDEX.fullmatch(id) or id in ids or k not in CATALOG: raise ValidationError(f"Invalid or duplicate node {id}")
        ids[id]=i
        width=p.get("width",32 if k=="mmio_register" else 8)
        if type(width)!=int or not 1<=width<=64: raise ValidationError(f"{id}: width must be 1..64")
        n["width"]=1 if k=="clock" else 64 if k in REAL else width
        n["type"]="real" if k in REAL else "clock" if k=="clock" else "uint"
        n["ports"]=CATALOG[k][1]; n["inputs"]={}; n["lowered"]=k
        n["initial"]=_number(p.get("initial",p.get("value",0)),id) if k in REAL else _uint(p.get("initial",p.get("value",0)),n["width"],id)
        if k=="constant": n["initial"]=_uint(p.get("value",0),width,id)
        if k=="real_constant": n["initial"]=_number(p.get("value",0),id)
        if k=="clock":
            n["period"]=ticks(p.get("period","10ns")); n["first"]=ticks(p.get("first_edge",n["period"]))
            if n["period"]<2 or n["first"]<1 or n["initial"]!=0: raise ValidationError(f"{id}: clock needs period >= 2ps, positive first edge and initial 0")
        if k in ("counter","reset_counter"): n["param"]=_uint(p.get("increment",1),width,id)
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
            if k in ("verilog","verilog_seq"): n["lowered"]=parse_verilog(n["source"],width,k=="verilog_seq")
            else: n["param"]=_number(p.get("param",0),id) if k in REAL else _uint(p.get("param",0),64,id)
        if CATALOG[k][2]=="fpga" and n.get("device") not in devices:
            raise ValidationError(f"{id}: choose existing FPGA device")
    for i,n in enumerate(list(nodes)):
        if n["kind"]!="fifo":continue
        for port,width,flag in (("level",n["param"].bit_length(),0),("empty",1,1),("full",1,2)):
            key=n["id"]+"."+port
            ids[key]=len(nodes)
            nodes.append({"id":key,"kind":"_fifo_status","lowered":"_fifo_status","type":"uint","width":width,
                          "params":{},"ports":["a"],"inputs":{"a":i},"initial":0,"param":flag,"device":n["device"]})
    for alias,endpoint in aliases.items():
        key=endpoint.removesuffix(".out")
        if key not in ids:raise ValidationError(f"Unknown output {alias}: {endpoint}")
    for wire in wires:
        a,sep,o=wire["from"].rpartition("."); b,sep2,p=wire["to"].rpartition(".")
        srcid=a if o=="out" else wire["from"]
        if not sep or not sep2 or srcid not in ids or b not in ids or p not in nodes[ids[b]]["ports"] or nodes[ids[b]]["kind"]=="_fifo_status":
            raise ValidationError(f"Unknown port: {wire}")
        src=nodes[ids[srcid]]; dst=nodes[ids[b]]
        if p in dst["inputs"]: raise ValidationError(f"Multiple writers: {b}.{p}")
        expected="clock" if p=="clk" else "real" if dst["kind"] in {"real_add","gain","integrator","adc","python_real","c_real","python_state","c_state"} else "uint"
        if expected!=src["type"]: raise ValidationError(f"Type mismatch: {a}.out ({src['type']}) -> {b}.{p} ({expected})")
        if expected=="uint":
            sz=1 if dst["kind"] in ("register_enable","reset_register","reset_counter") and p=="b" else dst["params"].get("width",32 if dst["kind"]=="mmio_register" else 8)
            if dst["kind"]=="ram":
                sz=max(1,(dst["param"]-1).bit_length()) if p in ("b","c") else 1 if p=="d" else dst["width"]
            if dst["kind"]=="fifo" and p in ("b","c") or p=="irq":sz=1
            if src["width"]!=sz: raise ValidationError(f"Width mismatch: {a}.out -> {b}.{p}")
        dst["inputs"][p]=ids[srcid]
    for n in nodes:
        required={"clk"} if n["kind"]=="processor_mmio" else set(n["ports"])
        if not required<=set(n["inputs"]): raise ValidationError(f"{n['id']}: missing ports {required-set(n['inputs'])}")
    comb={i for i,n in enumerate(nodes) if n["ports"] and "clk" not in n["ports"]}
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
        if "clk" in n["ports"]: domains[i]={n["inputs"]["clk"]}
    for i in order:
        domains[i]=set().union(*(domains[j] for j in nodes[i]["inputs"].values()))
    warnings=[]
    for n in nodes:
        if "clk" in n["ports"]:
            c=n["inputs"]["clk"]
            for p,j in n["inputs"].items():
                if p!="clk" and domains[j]-{c}:
                    if n["params"].get("allow_async") is not True: raise ValidationError(f"{n['id']}.{p}: crossing clock domains; explicit allow_async required")
                    warnings.append(f"{n['id']}.{p}: raw asynchronous crossing (no metastability model)")
    from .mmio import validate_buses
    validate_buses(d.get("buses",{}),nodes)
    resources={id:{k:0 for k in ("logic","registers","dsp","ram_bits")} for id in devices}
    for n in nodes:
        if n["kind"]=="_fifo_status" or CATALOG[n["kind"]][2]!="fpga": continue
        r=resources[n["device"]]; k=n["lowered"]; w=n["width"]
        if k=="mmio_register" or "clk" in n["ports"]: r["registers"]+=w
        if k in ("counter","add","subtract","xor","and","or","not","register_enable","shift_left","shift_right","reset_register","reset_counter"): r["logic"]+=w
        if k in ("ram","fifo"):r["ram_bits"]+=w*n["param"]
        if k=="multiply": r["dsp"]+=((w+17)//18)**2
    for id,r in resources.items():
        for k,v in r.items():
            limit=devices[id]["resources"].get(k)
            if limit is not None and v>limit and policy!="unconstrained":
                msg=f"{id}: {k} estimate {v} exceeds {limit}"
                if policy=="strict": raise ValidationError(msg)
                warnings.append(msg)
    return nodes,order,{"resources":resources,"limits":{k:v["resources"] for k,v in devices.items()},"warnings":warnings,"aliases":aliases,"model":"synthetic estimates, not synthesis"}
