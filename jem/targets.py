"""Standalone, pinned device manifests; no vendor database dependency."""
import copy
import json
from pathlib import Path
from .project import PROFILES, ValidationError, safe_source

LIMITS=("logic","registers","dsp","ram_bits","ram_blocks","io_pins","clock_domains")
def validate(device):
    r=device.get("resources",{})
    if not isinstance(r,dict):raise ValidationError("Invalid target resources")
    for key in LIMITS:
        v=r.get(key)
        if v is not None and (type(v)!=int or v<0):raise ValidationError(f"Invalid {key} budget")
    if type(device.get("ram_block_bits",10240))!=int or device.get("ram_block_bits",10240)<=0:
        raise ValidationError("Invalid RAM block size")

def resolve(root,profile):
    if profile in PROFILES:return {"profile":profile,"resources":copy.deepcopy(PROFILES[profile])}
    if not isinstance(profile,str) or not profile.startswith("targets/") or not profile.endswith(".json"):
        raise ValidationError("Select a built-in profile or targets/<name>.json")
    path=safe_source(root,profile);d=json.loads(path.read_text())
    if d.get("schema")!=1 or not isinstance(d.get("name"),str):raise ValidationError("Invalid target manifest")
    validate(d)
    return {"profile":d["name"],"target":profile,"resources":{k:d.get("resources",{}).get(k) for k in LIMITS},
            "ram_block_bits":d.get("ram_block_bits",10240),
            "device_info":copy.deepcopy(d.get("device_info",{}))}

def catalog(root):
    result={}
    for file in sorted((Path(root)/"targets").glob("*.json")):
        name=file.relative_to(root).as_posix()
        try:result[name]=resolve(root,name)
        except (ValueError,OSError,TypeError):continue
    return result
