"""Pinned, versioned device manifests and transparent structural resource models."""
import copy
import json
from pathlib import Path
from .project import PROFILES, ValidationError, safe_source

LIMITS=("logic","registers","dsp","ram_bits","ram_blocks","io_pins","clock_domains")
BUILTINS=Path(__file__).with_name("device_profiles")

def validate(device):
    r=device.get("resources",{})
    if not isinstance(r,dict):raise ValidationError("Invalid target resources")
    for key in LIMITS:
        v=r.get(key)
        if v is not None and (type(v)!=int or v<0):raise ValidationError(f"Invalid {key} budget")
    block=device.get("ram_block_bits",10240)
    if type(block)!=int or block<=0:raise ValidationError("Invalid RAM block size")
    model=device.get("resource_model",{})
    if not isinstance(model,dict):raise ValidationError("Invalid resource_model")
    pair=model.get("dsp_operand_bits",[18,18])
    if not isinstance(pair,list) or len(pair)!=2 or any(type(x)!=int or not 1<=x<=64 for x in pair):raise ValidationError("Invalid DSP operand widths")
    for key in ("ram_shapes","ram_dual_shapes"):
        shapes=model.get(key)
        if shapes is not None and (not isinstance(shapes,list) or not shapes or len(shapes)>64 or
            any(not isinstance(x,list) or len(x)!=2 or any(type(z)!=int or z<1 for z in x) or x[0]*x[1]>block for x in shapes)):
            raise ValidationError("Invalid RAM block shapes")

def resolve(root,profile):
    if not isinstance(profile,str):raise ValidationError("Select a profile name")
    if profile in PROFILES:return {"profile":profile,"resources":copy.deepcopy(PROFILES[profile])}
    if profile.startswith("devices/") and profile.removeprefix("devices/").endswith(".json"):
        name=profile.removeprefix("devices/")
        if "/" in name or not (BUILTINS/name).is_file():raise ValidationError("Unknown built-in device manifest")
        path=BUILTINS/name
    elif profile.startswith("targets/") and profile.endswith(".json"):path=safe_source(root,profile)
    else:raise ValidationError("Select a built-in profile, devices/<name>.json or targets/<name>.json")
    d=json.loads(path.read_text())
    if d.get("schema")!=1 or not isinstance(d.get("name"),str):raise ValidationError("Invalid target manifest")
    validate(d)
    return {"profile":d["name"],"target":profile,"resources":{k:d.get("resources",{}).get(k) for k in LIMITS},
            "ram_block_bits":d.get("ram_block_bits",10240),
            "resource_model":copy.deepcopy(d.get("resource_model",{})),
            "device_info":copy.deepcopy(d.get("device_info",{}))}

def builtin_catalog():
    return {"devices/"+file.name:resolve(None,"devices/"+file.name) for file in sorted(BUILTINS.glob("*.json"))}

def catalog(root):
    result=builtin_catalog()
    for file in sorted((Path(root)/"targets").glob("*.json")):
        name=file.relative_to(root).as_posix()
        try:result[name]=resolve(root,name)
        except (ValueError,OSError,TypeError):continue
    return result

def dsp_tiles(a,b,device):
    x,y=device.get("resource_model",{}).get("dsp_operand_bits",[18,18])
    def ceil(v,d):return (v+d-1)//d
    return min(ceil(a,x)*ceil(b,y),ceil(a,y)*ceil(b,x))

def ram_tiles(depth,width,device,true_dual=False):
    model=device.get("resource_model",{})
    shapes=model.get("ram_dual_shapes" if true_dual else "ram_shapes")
    if shapes:
        count,shape=min((((depth+d-1)//d)*((width+w-1)//w),[d,w]) for d,w in shapes)
        return {"blocks":count,"shape":shape,"method":"rectangular tiling; no cross-instance packing"}
    block=device.get("ram_block_bits",10240)
    return {"blocks":(depth*width+block-1)//block,"shape":None,"method":"capacity-only estimate; RAM geometry unspecified"}
