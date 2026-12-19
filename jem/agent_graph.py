"""Agent-facing graph queries and draft diagnostics. Elaboration remains authoritative."""
from collections import defaultdict, deque
from fnmatch import fnmatchcase
from .project import CATALOG, ValidationError
from .signals import describe_interfaces, split

def issue(code, message, **fields):
    return {"code":code,"message":message,**fields}

def port(project, endpoint, output, interfaces=None):
    """Resolve authored endpoint and optional bit range, even on an incomplete graph."""
    interfaces=interfaces if interfaces is not None else project.interfaces()
    base, selection=split(endpoint)
    node, sep, pin=base.rpartition(".")
    if not sep: raise ValidationError(f"Use node.port: {endpoint}")
    info=interfaces.get(node)
    if info is None: raise ValidationError(f"Unknown or invalid block {node}")
    group="widths" if output else "inputs"
    if output and pin=="out" and pin not in info[group]:pin=info.get("primary_output","out")
    if pin not in info[group]:raise ValidationError(f"Unknown {'output' if output else 'input'} {endpoint}")
    typ=info.get("output_types" if output else "input_types",{}).get(pin,"uint")
    width=info[group][pin]
    fmt=info.get("fixed_outputs" if output else "fixed_inputs",{}).get(pin)
    if selection:
        hi,lo=selection
        if typ!="uint" or hi>=width:raise ValidationError(f"Invalid bit range {endpoint}")
        if fmt and not output:raise ValidationError(f"Use bits conversion before packing {endpoint}")
    else:hi,lo=width-1,0
    return {"node":node,"port":pin,"type":typ,"width":hi-lo+1,"full_width":width,
            "high":hi,"low":lo,"format":None if selection and output else fmt}

def compatible(src,dst):
    if src["type"]!=dst["type"]:return "TYPE_MISMATCH","Use an explicit conversion between signal types"
    if src["format"]!=dst["format"]:return "FORMAT_MISMATCH","Use fixed_cast or fixed_to_bits/fixed_from_bits"
    if src["width"]!=dst["width"]:return "WIDTH_MISMATCH","Use an explicit extension, slice, or matching width"
    return None,None

def connection(project, source, dest, interfaces=None):
    interfaces=interfaces if interfaces is not None else project.interfaces()
    try: a=port(project,source,True,interfaces);b=port(project,dest,False,interfaces)
    except ValidationError as e:return {"compatible":False,"diagnostic":issue("INVALID_ENDPOINT",str(e),source=source,destination=dest)}
    code,hint=compatible(a,b)
    if code:return {"compatible":False,"diagnostic":issue(code,f"{source} -> {dest}: {hint}",source=source,destination=dest,offered=a,expected=b,hint=hint)}
    for w in project.data["connections"]:
        try:other=port(project,w["to"],False,interfaces)
        except ValidationError:continue
        if (other["node"],other["port"])==(b["node"],b["port"]) and other["low"]<=b["high"] and b["low"]<=other["high"]:
            return {"compatible":False,"diagnostic":issue("MULTIPLE_DRIVERS",f"{dest} overlaps {w['to']}",source=source,destination=dest,existing=w)}
    return {"compatible":True,"source":a,"destination":b,"scope":"local types, ranges and driver overlap; elaborate for CDC and timing"}

def diagnose(project,policy=None,limit=200):
    diagnostics=[]; interfaces=project.interfaces(); nodes=project.data["nodes"]
    def add(code,message,**fields):diagnostics.append(issue(code,message,**fields))
    for n in nodes:
        if n["id"] not in interfaces:
            from .ip import describe
            try:describe(n,project.root)
            except (ValueError,KeyError,TypeError,OSError,AttributeError) as e:add("INVALID_BLOCK",str(e),node=n["id"])
            else:add("INVALID_BLOCK",f"Unable to describe {n['id']}",node=n["id"])
    masks=defaultdict(int)
    for i,w in enumerate(project.data["connections"]):
        try:a=port(project,w["from"],True,interfaces);b=port(project,w["to"],False,interfaces)
        except ValidationError as e:add("INVALID_ENDPOINT",str(e),wire_index=i,wire=w);continue
        code,hint=compatible(a,b)
        if code:add(code,f"{w['from']} -> {w['to']}",wire_index=i,wire=w,offered=a,expected=b,hint=hint)
        key=(b["node"],b["port"]);mask=((1<<b["width"])-1)<<b["low"]
        if masks[key]&mask:add("MULTIPLE_DRIVERS",f"Overlapping driver at {w['to']}",wire_index=i,wire=w)
        masks[key]|=mask
    for node,iface in interfaces.items():
        for pin,w in iface["inputs"].items():
            mask=masks[(node,pin)]
            if pin in iface.get("optional_ports",[]) and mask==0:continue
            missing=((1<<w)-1)&~mask
            if missing:add("UNCONNECTED_INPUT",f"{node}.{pin} has unconnected bits",node=node,port=pin,width=w,missing_mask=hex(missing))
    try:report=project.check(policy);valid=True
    except (ValueError,KeyError,TypeError,OSError,RecursionError) as e:
        valid=False;report=None;add("ELABORATION_FAILED",str(e),stage="elaboration")
    if valid:
        # Draft inspection is advisory for hierarchical/unused ports; final graph is authoritative.
        for d in diagnostics:d["severity"]="warning"
        for msg in report["warnings"]:add("ELABORATION_WARNING",msg,severity="warning")
    else:
        for d in diagnostics:d.setdefault("severity","error")
    return {"valid":valid,"diagnostics":diagnostics[:limit],"total_diagnostics":len(diagnostics),
            "omitted":max(0,len(diagnostics)-limit),"resources":report["resources"] if report else None,
            "limits":report["limits"] if report else None}

def _matches(name,pattern):
    return not pattern or fnmatchcase(name,pattern) or (not any(c in pattern for c in "*?[") and pattern.lower() in name.lower())

class GraphIndex:
    """Index a valid flattened graph with public aliases and dependency information."""
    def __init__(self,project):
        self.nodes,_,self.report=project.elaborate()
        self.ids={n["id"]:i for i,n in enumerate(self.nodes)}
        self.aliases=self.report["aliases"]
        self.names=defaultdict(list)
        self.users=defaultdict(list)
        for a,b in self.aliases.items():
            key=b.removesuffix(".out")
            if key in self.ids:self.names[key].append(a)
        for i,n in enumerate(self.nodes):
            for pin,j in n["inputs"].items():self.users[j].append((i,pin))
    def index(self,name):
        base,_=split(name)
        key=self.aliases.get(base,base).removesuffix(".out")
        if key not in self.ids:raise ValidationError(f"Unknown signal {name}")
        return self.ids[key]
    def primary(self,i):
        n=self.nodes[i];a=self.names[n["id"]]
        return next((x for x in a if not x.endswith(".out")),a[0] if a else n["id"])
    def describe(self,i,detail=False):
        n=self.nodes[i];name=n["id"]
        fmt=n.get("fixed_format");hdl=n.get("hdl",{})
        result={"signal":self.primary(i),"id":name,"aliases":sorted(self.names[name]),"kind":n["kind"],
                "type":n["type"],"width":n["width"],"signed":bool(fmt.get("signed") if fmt else hdl.get("signed",False)),
                "fixed_format":fmt,"device":n.get("device"),"clock_domains":n.get("clock_domains",[]),
                "consumer_count":len(self.users[i]),"synthetic":bool(n.get("synthetic",False))}
        if detail:result.update(inputs={p:self.primary(j) for p,j in n["inputs"].items()},
                consumers=[{"node":self.primary(j),"port":p} for j,p in self.users[i]],
                params=n["params"],resource_estimate=self.report["resource_components"].get(name))
        return result
    def search(self,pattern="",limit=100,offset=0,include_internal=False):
        if type(limit)!=int or not 1<=limit<=1000 or type(offset)!=int or offset<0:raise ValidationError("limit 1..1000; offset >=0")
        found=[]
        for i,n in enumerate(self.nodes):
            name=n["id"]
            if not include_internal and (name.startswith("__wire_") or "__hdl__" in name and not self.names[name]):continue
            if any(_matches(a,pattern) for a in [name,*self.names[name]]):found.append(i)
        return {"total":len(found),"offset":offset,"limit":limit,"signals":[self.describe(i) for i in found[offset:offset+limit]]}
    def path(self,signal,direction="upstream",depth=8,limit=100):
        if direction not in ("upstream","downstream") or type(depth)!=int or not 0<=depth<=100 or type(limit)!=int or not 1<=limit<=1000:raise ValidationError("Invalid path direction/depth/limit")
        start=self.index(signal);seen={start};todo=deque([(start,0)]);edges=[];truncated=False
        while todo:
            i,d=todo.popleft()
            adjacent=[(j,p,j,i) for p,j in self.nodes[i]["inputs"].items()] if direction=="upstream" else [(j,p,i,j) for j,p in self.users[i]]
            if d>=depth:
                truncated|=any(j not in seen for j,*_ in adjacent);continue
            for j,p,a,b in adjacent:
                if j not in seen:
                    if len(seen)>=limit:truncated=True;continue
                    seen.add(j);todo.append((j,d+1))
                edges.append({"from":self.primary(a),"to":self.primary(b),"port":p})
        return {"signal":signal,"direction":direction,"nodes":[self.describe(i) for i in sorted(seen)],"edges":edges,"truncated":truncated}

def inspect_project(project,node=None):
    if node is None:
        return {"name":project.data.get("name"),"revision":project.data.get("revision"),"node_count":len(project.data["nodes"]),"connection_count":len(project.data["connections"]),"devices":list(project.data["devices"]),"buses":list(project.data.get("buses",{}))}
    authored=next((n for n in project.data["nodes"] if n["id"]==node),None)
    if authored:
        result={"node":authored,"interfaces":project.interfaces().get(node),"connections":[w for w in project.data["connections"] if any(split(w[k])[0].rpartition(".")[0]==node for k in ("from","to"))]}
        try:
            idx=GraphIndex(project);result["signals"]=[idx.describe(i,True) for i,n in enumerate(idx.nodes) if n["id"]==node or any(a.startswith(node+".") for a in idx.names[n["id"]]) or n["id"].startswith(node+".")]
        except (ValueError,KeyError,TypeError,OSError,RecursionError) as e:result["elaboration_error"]=str(e)
        return result
    idx=GraphIndex(project)
    return idx.describe(idx.index(node),True)

def suggestions(project,dest,limit=30):
    if type(limit)!=int or not 1<=limit<=1000:raise ValidationError("Invalid suggestion limit")
    iface=project.interfaces();target=port(project,dest,False,iface);found=[]
    for node,p in iface.items():
        for pin in p["widths"]:
            src=f"{node}.{pin}"
            offer=port(project,src,True,iface)
            if node==target["node"] or compatible(offer,target)[0]:continue
            found.append(src)
    return {"destination":dest,"compatible_type_only":found[:limit],"total":len(found),"note":"CDC, driver overlap and cycles still require validation"}

def differences(before,after):
    def mapping(a,b):
        return {"added":sorted(b.keys()-a.keys()),"removed":sorted(a.keys()-b.keys()),
                "changed":sorted(k for k in a.keys()&b.keys() if a[k]!=b[k])}
    a,b=before.data,after.data
    old={n["id"]:n for n in a["nodes"]};new={n["id"]:n for n in b["nodes"]}
    nodes=mapping(old,new)
    nodes["changes"]={k:{"before":{p:old[k].get(p) for p in old[k].keys()|new[k].keys() if old[k].get(p)!=new[k].get(p)},"after":{p:new[k].get(p) for p in old[k].keys()|new[k].keys() if old[k].get(p)!=new[k].get(p)}} for k in nodes["changed"]}
    wa={(w["from"],w["to"]) for w in a["connections"]};wb={(w["from"],w["to"]) for w in b["connections"]}
    return {"nodes":nodes,"connections":{"added":[{"from":x,"to":y} for x,y in sorted(wb-wa)],"removed":[{"from":x,"to":y} for x,y in sorted(wa-wb)]},
            "devices":mapping(a["devices"],b["devices"]),"buses":mapping(a.get("buses",{}),b.get("buses",{}))}

def layout(project):
    """Deterministic workspace lanes; preserve topology and never touch signal semantics."""
    groups=defaultdict(list)
    for n in project.data["nodes"]:groups[(CATALOG[n["kind"]][2],n.get("device") or "")].append(n)
    x=50
    for key,items in sorted(groups.items()):
        for i,n in enumerate(items):n.update(x=x+240*(i//6),y=60+170*(i%6))
        x+=240*((len(items)+5)//6)+60
    return project

def fingerprint(project):
    """Hash authored graph and ordinary project files; not a full external-state replay."""
    import hashlib
    from .accuracy import digest_json
    root=project.root;files={}
    def add(path,explicit=False):
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):return
        if not explicit and (any(part in ("__pycache__","runs","build",".git",".jem-build") for part in path.relative_to(root).parts) or path.suffix in (".pyc",".so",".dll",".dylib")):return
        with path.open("rb") as f:files[path.relative_to(root).as_posix()]=hashlib.file_digest(f,"sha256").hexdigest()
    for kind in ("src","components","targets","experiments","layouts"):
        for path in (root/kind).rglob("*"):add(path)
    # Explicit dependencies can be outside the standard folders.
    for _,path in project.referenced_sources(allow_missing=True):
        if path.relative_to(root).as_posix() not in files:add(path,explicit=True)
    return {"project_sha256":digest_json(project.data),"authored_files":dict(sorted(files.items())),"revision":project.data["revision"],
            "scope":"saved graph and authored files; excludes runtime state and external dependencies"}
