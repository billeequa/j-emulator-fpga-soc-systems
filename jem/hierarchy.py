"""Expand reusable, project-local subsystem definitions into a native graph.

The saved hierarchy remains intact. Expansion is deterministic and private to
a build. Definition paths are relative to the containing project root.
"""
import copy
import json

def expand(data,root):
    from .project import INDEX, ValidationError, safe_source
    flat=[]; wires=[]; public={}
    def scope(nodes,connections,prefix="",device=None,stack=()):
        if len(stack)>16:raise ValidationError("Subsystem nesting exceeds 16 levels")
        children={}; by_name={n["id"]:n for n in nodes}
        for raw in nodes:
            n=copy.deepcopy(raw); name=n["id"]
            if not INDEX.fullmatch(name) or name in children:raise ValidationError(f"Invalid or duplicate component {name}")
            full=prefix+name
            if n["kind"]=="subsystem":
                file=safe_source(root,n["params"].get("source"))
                if file in stack:raise ValidationError(f"Recursive subsystem definition: {file.name}")
                definition=json.loads(file.read_text())
                if definition.get("schema")!=1:raise ValidationError("Unsupported subsystem schema")
                target=n.get("device")
                if target in (None,"$device"):target=device
                if target not in data["devices"]:raise ValidationError(f"{full}: choose existing FPGA device")
                inputs,outputs=scope(definition["nodes"],definition["connections"],full+"__",target,(*stack,file))
                ports=definition["ports"]
                if any(not INDEX.fullmatch(p) for group in ("inputs","outputs") for p in ports.get(group,{})):raise ValidationError(f"{full}: invalid exposed port name")
                if any(isinstance(v,list) and not v for v in ports.get("inputs",{}).values()):raise ValidationError(f"{full}: exposed input requires an endpoint")
                ins={p:[e for endpoint in (v if isinstance(v,list) else [v]) for e in inputs(endpoint)]
                     for p,v in ports.get("inputs",{}).items()}
                outs={p:outputs(v) for p,v in ports.get("outputs",{}).items()}
                for p,v in outs.items():public[full+"."+p]=v
                children[name]=(ins,outs,None)
            else:
                n["id"]=full
                if device is not None and n.get("device") in (None,"$device"):n["device"]=device
                flat.append(n)
                if len(flat)>100000:raise ValidationError("Expanded graph exceeds 100,000 nodes")
                children[name]=(None,None,full)
        def resolve(endpoint,output):
            name,sep,port=endpoint.rpartition(".")
            if not sep or name not in children:raise ValidationError(f"Unknown subsystem endpoint {endpoint}")
            ins,outs,full=children[name]
            if full is not None:
                from .project import CATALOG
                node=by_name[name]
                kind=node["kind"]
                allowed=(["out","level","empty","full"] if kind=="fifo" else ["out"]) if output else CATALOG.get(kind,(-1,[],None))[1]
                if port not in allowed:raise ValidationError(f"Unknown port {endpoint}")
                return full+"."+port if output else [full+"."+port]
            ports=outs if output else ins
            if port not in ports:raise ValidationError(f"Unknown exposed port {endpoint}")
            return ports[port]
        for w in connections:
            source=resolve(w["from"],True)
            for dest in resolve(w["to"],False):wires.append({"from":source,"to":dest})
        return lambda x:resolve(x,False),lambda x:resolve(x,True)
    scope(data["nodes"],data["connections"])
    ids=[n["id"] for n in flat]
    if len(ids)!=len(set(ids)):raise ValidationError("Flattened component ID collision")
    return flat,wires,public
