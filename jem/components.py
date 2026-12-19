"""Reusable component authoring operations shared by CLI and browser."""
import copy
import json
from .project import CATALOG, INDEX, ValidationError, subsystem_catalog
from .ip import describe
from .signals import split

def group(project,id,members):
    """Extract a same-device FPGA subgraph and infer its exposed interface."""
    if not isinstance(id,str) or not INDEX.fullmatch(id) or any(n["id"]==id for n in project.data["nodes"]):
        raise ValidationError("Invalid or duplicate subsystem ID")
    chosen=set(members);nodes=project.data["nodes"]
    picked=[copy.deepcopy(n) for n in nodes if n["id"] in chosen]
    if not picked or len(picked)!=len(chosen):raise ValidationError("Unknown or empty group")
    device=picked[0].get("device")
    if device not in project.data["devices"] or any(CATALOG[n["kind"]][2]!="fpga" or n["device"]!=device for n in picked):
        raise ValidationError("Group only FPGA blocks on the same device")
    if any(r["node"].split("__")[0] in chosen for bus in project.data.get("buses",{}).values() for r in bus["registers"]):
        raise ValidationError("Remove or relocate mapped registers before grouping")
    dest=project.root/"components"/(id+".json")
    if dest.exists():raise ValidationError("Component definition already exists")
    inputs={};outputs={};inside=[];outside=[]
    def member(endpoint):return split(endpoint)[0].rpartition(".")[0] in chosen
    def exposed(ports,endpoint):
        if endpoint in ports.values():return next(k for k,v in ports.items() if v==endpoint)
        name=endpoint.replace(".","_").replace("-","_")
        if "[" in name: name=name.partition("[")[0]+"_"+str(len(ports))
        while name in ports:name+="_"
        ports[name]=endpoint
        return name
    for w in project.data["connections"]:
        a,b=w["from"],w["to"];left,right=member(a),member(b)
        if left and right:inside.append(copy.deepcopy(w))
        elif left:
            port=exposed(outputs,a);outside.append({"from":id+"."+port,"to":b})
        elif right:
            port=exposed(inputs,b);outside.append({"from":a,"to":id+"."+port})
        else:outside.append(copy.deepcopy(w))
    # Outputs with no outgoing wire are still accessible to instruments.
    components=subsystem_catalog(project.root)
    for n in picked:
        try:
            iface=components[n["params"]["source"]] if n["kind"]=="subsystem" else describe(n,project.root)
            for port in iface["outputs"]:exposed(outputs,n["id"]+"."+port)
        except (ValueError,KeyError,TypeError,OSError):pass # incomplete draft

        n["device"]="$device"
    x=min(n.get("x",0) for n in picked);y=min(n.get("y",0) for n in picked)
    for n in picked:n["x"]=n.get("x",0)-x+60;n["y"]=n.get("y",0)-y+60
    definition={"schema":1,"nodes":picked,"connections":inside,"ports":{"inputs":inputs,"outputs":outputs}}
    dest.parent.mkdir(parents=True,exist_ok=True)
    with dest.open("x") as f:json.dump(definition,f,indent=2);f.write("\n")
    project.data["nodes"]=[n for n in nodes if n["id"] not in chosen]
    project.data["connections"]=outside
    return project.add("subsystem",id,source=dest.relative_to(project.root).as_posix(),device=device,x=x,y=y)
