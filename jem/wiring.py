"""Normalize bus taps and packed destination ranges to native graph nodes."""
from .signals import split, input_spec
from .project import ValidationError

def wire_graph(nodes,ids,wires,aliases):
    taps={}
    def synthetic(kind,width,**extra):
        i=len(nodes);name=f"__wire_{i}"
        while name in ids:name+="_"
        ids[name]=i
        nodes.append(dict(id=name,kind=kind,lowered=kind,width=width,type="uint",params={},ports=[],inputs={},initial=0,synthetic=True,**extra))
        return i
    def source_index(endpoint):
        base,selection=split(endpoint)
        key=base.removesuffix(".out")
        if key not in ids:raise ValidationError(f"Unknown output {endpoint}")
        i=ids[key];source=nodes[i]
        if selection is None:return i
        hi,lo=selection
        if source["type"]!="uint" or hi>=source["width"]:raise ValidationError(f"Invalid bit selection {endpoint}")
        tap=(i,hi,lo)
        if tap not in taps:
            t=synthetic("slice",hi-lo+1,param=lo)
            nodes[t].update(ports=["a"],inputs={"a":i})
            taps[tap]=t
        return taps[tap]
    groups={}
    for wire in wires:
        dest,selection=split(wire["to"])
        b,sep,p=dest.rpartition(".")
        if not sep or b not in ids or p not in nodes[ids[b]]["ports"] or nodes[ids[b]].get("synthetic") or nodes[ids[b]]["kind"]=="_fifo_status":
            raise ValidationError(f"Unknown port: {wire}")
        j=ids[b];dst=nodes[j];typ,w=input_spec(dst,p)
        i=source_index(wire["from"]);src=nodes[i]
        if src["type"]!=typ:raise ValidationError(f"Type mismatch: {wire['from']} ({src['type']}) -> {dest} ({typ})")
        expected=dst.get("fixed_inputs",{}).get(p); offered=src.get("fixed_format")
        if expected!=offered:
            raise ValidationError(f"Fixed format mismatch: {wire['from']} ({offered}) -> {dest} ({expected}); use explicit fixed cast or bits conversion")
        if selection and expected:raise ValidationError(f"Use a bits conversion before packing fixed input {dest}")
        if selection:
            hi,lo=selection
            if typ!="uint" or hi>=w:raise ValidationError(f"Invalid destination bit range {wire['to']}")
        else:hi,lo=w-1,0
        if src["width"]!=hi-lo+1:raise ValidationError(f"Width mismatch: {wire['from']} -> {wire['to']} (expected {hi-lo+1}, got {src['width']})")
        groups.setdefault((j,p),[]).append((hi,lo,i,selection))
    for (j,p),entries in groups.items():
        dst=nodes[j];typ,w=input_spec(dst,p)
        if len(entries)==1 and entries[0][0]==w-1 and entries[0][1]==0:
            dst["inputs"][p]=entries[0][2];continue
        if typ!="uint":raise ValidationError(f"Multiple writers: {dst['id']}.{p}")
        covered=0;parts=[]
        for hi,lo,i,_ in sorted(entries,key=lambda e:e[1]):
            mask=((1<<(hi-lo+1))-1)<<lo
            if mask&covered:raise ValidationError(f"Multiple writers (overlap): {dst['id']}.{p}")
            covered|=mask;parts.append((i,lo))
        if covered!=(1<<w)-1:raise ValidationError(f"Unconnected bits: {dst['id']}.{p}")
        k=synthetic("_pack",w,parts=parts)
        nodes[k].update(ports=[str(i) for i in range(len(parts))],inputs={str(i):j for i,(j,_) in enumerate(parts)})
        dst["inputs"][p]=k
    for alias,endpoint in list(aliases.items()):
        i=source_index(endpoint)
        aliases[alias]=nodes[i]["id"]+".out" if "." not in nodes[i]["id"] else nodes[i]["id"]
