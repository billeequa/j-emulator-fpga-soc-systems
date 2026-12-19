"""Bounded-memory typed trace acquisition and seekable little-endian files."""
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import re
import struct
import tempfile

from .execution import Execution, ExecutionLimit, Probes, TRACE_CELLS
from .project import MAX_TIME, ValidationError, ticks
from .repro import digest, trace_identity
from .signals import split

MAGIC=b"JEMTRC1\n"
END=b"JEMEND1\n"
MAX_META=1024*1024
DEFAULT_BYTES=256*1024*1024
MAX_BYTES=16*1024**3
MAX_SAMPLES=100_000_000
MAX_SIGNALS=64
CHUNK_CELLS=65536

def _json(obj):
    raw=json.dumps(obj,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
    if len(raw)>MAX_META:raise ValidationError("Trace metadata exceeds 1 MiB")
    return raw

def is_trace(path):
    with open(path,"rb") as f:return f.read(len(MAGIC))==MAGIC

def _valid_hash(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None

def _source_summary(identity):
    """Keep per-file inventories in the header, not in every page or TCP response."""
    if not isinstance(identity, dict) or not isinstance(identity.get("project"), dict):
        return None
    project = identity["project"]
    files, revision = project.get("authored_files"), project.get("revision")
    if type(revision) is not int or revision < 0 or not isinstance(files, dict):
        return None
    if not isinstance(identity.get("version"), str) or not identity["version"]:
        return None
    graph = project.get("project_sha256")
    if not _valid_hash(graph) or not _valid_hash(identity.get("engine_sha256")):
        return None
    if not all(map(_valid_hash, files.values())):
        return None
    summary = {"project_sha256": graph, "revision": revision, "authored_files_sha256": digest(files),
               "version": identity["version"], "engine_sha256": identity["engine_sha256"]}
    # Older captures have only an authored project and file inventory.
    if not any(k in project for k in ("executable_identity", "executable_sha256", "executable_files")):
        return summary
    executable = project.get("executable_sha256")
    inputs = project.get("executable_files")
    if not _valid_hash(executable) or not isinstance(inputs, dict) or not all(map(_valid_hash, inputs.values())):
        return None
    if project.get("executable_identity") != digest({"executable_sha256": executable, "executable_files": inputs}):
        return None
    return {**summary, "executable_identity": project["executable_identity"],
            "executable_sha256": executable, "executable_files_sha256": digest(inputs)}

def source_check(capture, analysis=None, *, pair=False):
    """Compare source metadata independently of any numerical pass/fail result."""
    a, b = _source_summary(capture), _source_summary(analysis)
    report = {"expected": a, "observed": b} if pair else {"capture": a, "analysis": b}
    differences = []
    if a is None or (b is None and (pair or analysis is not None)):
        status = "unknown"
        report["warning"] = "Trace source unknown. The capture lacks a complete project identity."
    elif b is None:
        status = "unpaired"
    else:
        # Positions, layout files and revision can differ without changing the model.
        authored = ("project_sha256", "authored_files_sha256")
        report["authoring_match"] = all(a[k] == b[k] for k in authored)
        if "executable_identity" in a and "executable_identity" in b:
            report["basis"] = "executable"
            keys = ("executable_sha256", "executable_files_sha256")
        else:
            report["basis"] = "authoring"
            keys = authored
        differences = [key for key in (*keys, "version", "engine_sha256") if a[key] != b[key]]
        status = "mismatch" if differences else "match"
        if differences:
            what = "the two captures" if pair else "the capture and the current project"
            report["warning"] = f"Trace source mismatch between {what}. Check the source details before using these results."
    return {**report, "status": status, "differences": differences}

def _fields(sim,probes):
    names=list(dict.fromkeys(probes))
    if not 1<=len(names)<=MAX_SIGNALS:raise ValidationError("Select 1..64 explicit streaming probes")
    specs=Probes(sim,names)
    fields=[]
    for name,i,is_real,mask,shift in specs.specs:
        n=sim.nodes[i];field={"name":name,"type":"real" if is_real else "uint","width":mask.bit_length() if mask is not None else n["width"]}
        if mask is None and "fixed_format" in n:field["fixed_format"]=n["fixed_format"]
        fields.append(field)
    return specs,fields

def _layout(fields):
    return struct.Struct("<Q"+"".join("d" if f["type"]=="real" else "Q" for f in fields))

def acquire(sim,path,duration,probes,*,sample_period=None,max_events=1_000_000,max_samples=MAX_SAMPLES,
            max_bytes=DEFAULT_BYTES,engine="auto",history_limit=None,overwrite=False):
    """Save settled observations in bounded chunks, never duplicate a boundary.

    A completed file may contain an explicitly partial capture after an event,
    sample or model error. On I/O failure no artifact is promised. Recording
    and streaming are separate modes (streaming has durable side effects).
    """
    from .execution import mark_preflight
    try:
        if sim.journal is not None:raise ValidationError("Streaming requires a normal non-recording simulation")
        if not isinstance(probes,(list,tuple)) or not probes or not all(isinstance(p,str) for p in probes):raise ValidationError("Streaming requires explicit named probes")
        specs,fields=_fields(sim,probes);layout=_layout(fields)
        start=sim.time_ps;end=start+ticks(duration)
        if end>MAX_TIME:raise ValidationError("Time overflow")
        dt=ticks(sample_period) if sample_period is not None else None
        if dt==0:raise ValidationError("Sample period must be positive")
        if type(max_samples)!=int or not 1<=max_samples<=MAX_SAMPLES:raise ValidationError("Streaming sample limit must be 1..100000000")
        if type(max_bytes)!=int or not 4096<=max_bytes<=MAX_BYTES:raise ValidationError("Streaming byte limit must be 4096..16 GiB")
        if history_limit is not None and (type(history_limit)!=int or not 0<=history_limit<=100000):raise ValidationError("History limit must be 0..100000")
        header={"schema":1,"format":"jemtrace","byte_order":"little","timestamp_unit":"ps","signals":fields,
                "origin_ps":start,"requested_end_ps":end,"sample_period_ps":dt,
                "identity":{"version":sim.identity["version"],"project":sim.identity["project"],"engine_sha256":sim.identity["engine_sha256"]}}
        raw=_json(header);prefix=MAGIC+struct.pack("<I",len(raw))+raw
        # Reserve a bounded footer (execution details are deliberately compact).
        reserve=2048
        cap=min(max_samples,(max_bytes-len(prefix)-reserve)//layout.size)
        if cap<1:raise ValidationError("Trace byte budget too small for metadata and one sample")
        if dt is not None and 1+(end-start+dt-1)//dt>cap:
            raise ValidationError("Requested sample grid exceeds streaming sample/byte limit")
        path=Path(path)
        if path.exists() and not overwrite:raise ValidationError("Trace already exists; choose a new name or explicitly overwrite")
        e=Execution(sim,engine,max_events,"stream")
    except ValidationError as exc:
        raise mark_preflight(exc,sim) from None
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix=".jemtrace-",dir=path.parent)
    count=0;last=None;status=None
    sha=hashlib.sha256(prefix);old_limit=sim.bus.log_limit
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(prefix)
            if history_limit is not None:
                sim.bus.log_limit=history_limit
                if len(sim.bus.log)>history_limit:
                    sim.bus.dropped+=len(sim.bus.log)-history_limit
                    del sim.bus.log[history_limit:]
            def push(rows):
                nonlocal count,last
                data=bytearray(len(rows)*layout.size)
                for j,row in enumerate(rows):
                    t=row["time_ps"]
                    if last is not None and t<=last:raise ValidationError("Non-increasing captured timestamps")
                    layout.pack_into(data,j*layout.size,t,*(row[field["name"]] for field in fields))
                    last=t
                f.write(data);sha.update(data);count+=len(rows);e.report["samples"]=count
            try:
                with e:
                    e.report.update(requested_end_ps=end,sample_period_ps=dt,max_samples=cap,max_bytes=max_bytes,trace_enabled=True)
                    push([specs.row(sim)])
                    chunk=max(1,min(4096,CHUNK_CELLS//(1+len(fields))))
                    while sim.time_ps<end:
                        if count>=cap:raise ExecutionLimit("Streaming sample or byte limit reached")
                        if dt is not None:
                            # Observe exactly the same grid as a normal run,
                            # including a possibly shorter final interval.
                            e.advance(min(end,start+count*dt));push([specs.row(sim)])
                        elif e.engine!="reference":
                            push(e.batch(end,probes=specs,capacity=min(chunk,cap-count)))
                        else:push(e.host_step(end,probes=specs))
            except ValidationError as exc:
                status=exc
            # Do not encode an unbounded error message or report in the footer.
            footer={"schema":1,"complete":status is None,"samples":count,"last_sample_ps":last,
                    "end_time_ps":sim.time_ps,"sha256":sha.hexdigest(),
                    "termination":e.report["termination"],"events":e.report["events"],
                    "native_events":e.report["native_events"],"host_events":e.report["host_events"],
                    "engine":e.engine,"history_dropped":sim.bus.dropped}
            if status is not None:footer["error"]=str(status)[:300]
            tail=_json(footer);f.write(tail+struct.pack("<I",len(tail))+END)
        if path.exists() and not overwrite:raise OSError("Trace destination appeared during capture; refusing to overwrite")
        os.replace(tmp,path)
        result={"path":str(path.resolve()),"bytes":path.stat().st_size,"execution":sim.last_run,**footer}
        if status is not None:
            status.details={**sim.last_run,"partial_trace":result}
            raise status
        return result
    except OSError as exc:
        err=ValidationError(f"Trace I/O failed: {exc}")
        err.details={**(sim.last_run or {}),"end_time_ps":sim.time_ps,"capture_preserved":False}
        raise err from exc
    finally:
        sim.bus.log_limit=old_limit
        if os.path.exists(tmp):os.unlink(tmp)

class TraceReader:
    """Seek by row without loading the file. Verify checksum on request."""
    def __init__(self,path,allow_partial=False):
        self.path=Path(path);self.f=self.path.open("rb")
        try:
            if self.f.read(8)!=MAGIC:raise ValidationError("Not a JEM trace file")
            n=struct.unpack("<I",self.f.read(4))[0]
            if not 0<n<=MAX_META:raise ValidationError("Invalid trace header size")
            raw=self.f.read(n);self.header=json.loads(raw);self.data_at=self.f.tell()
            fields=self.header["signals"]
            if self.header.get("schema")!=1 or self.header.get("format")!="jemtrace" or self.header.get("byte_order")!="little" or not isinstance(fields,list) or not 1<=len(fields)<=MAX_SIGNALS:raise ValidationError("Invalid trace header")
            if any(not isinstance(f,dict) or not isinstance(f.get("name"),str) or f["name"]=="time_ps" or f.get("type") not in ("real","uint") or type(f.get("width"))!=int or not 1<=f["width"]<=64 or f["type"]=="real" and f["width"]!=64 for f in fields):raise ValidationError("Invalid trace fields")
            self.names=[f["name"] for f in fields]
            if len(set(self.names))!=len(self.names):raise ValidationError("Duplicate trace fields")
            self.layout=_layout(fields)
            self.f.seek(0,2);self.size=self.f.tell()
            if self.size<self.data_at+12:raise ValidationError("Incomplete trace file")
            self.f.seek(-12,2);tail=self.f.read(12)
            if tail[4:]!=END:raise ValidationError("Trace footer missing; file incomplete")
            n=struct.unpack("<I",tail[:4])[0];self.data_end=self.size-12-n
            if not 0<n<=MAX_META or self.data_end<self.data_at:raise ValidationError("Invalid trace footer size")
            self.f.seek(self.data_end);self.footer=json.loads(self.f.read(n))
            count=self.footer["samples"]
            if self.footer.get("schema")!=1 or type(count)!=int or not 0<=count<=MAX_SAMPLES or self.data_end-self.data_at!=count*self.layout.size or type(self.footer.get("complete"))!=bool:
                raise ValidationError("Trace sample count/length mismatch")
            if not self.footer["complete"] and not allow_partial:raise ValidationError("Capture is partial; pass allow_partial explicitly")
            self.count=count
        except (ValueError,TypeError,KeyError,struct.error,OSError,OverflowError) as exc:
            self.f.close();raise ValidationError(f"Invalid trace: {exc}") from exc
        except BaseException:self.f.close();raise
    def __enter__(self):return self
    def __exit__(self,*exc):self.f.close()
    def info(self,verify=False):
        checked=None
        if verify:
            self.f.seek(0);sha=hashlib.sha256();left=self.data_end
            while left:
                raw=self.f.read(min(left,1024*1024))
                if not raw:raise ValidationError("Truncated trace")
                sha.update(raw);left-=len(raw)
            checked=sha.hexdigest()==self.footer["sha256"]
            if not checked:raise ValidationError("Trace checksum mismatch")
        return {"path":str(self.path.resolve()),"bytes":self.size,"header":self.header,"capture":self.footer,"checksum_verified":checked}
    def select(self,signals=None):
        names=self.names if signals is None else list(dict.fromkeys(signals))
        if not names or not all(n in self.names for n in names):raise ValidationError("Select known trace signals")
        return names,[self.names.index(n)+1 for n in names]
    def span(self,offset=0,count=None):
        if type(offset)!=int or not 0<=offset<=self.count or count is not None and (type(count)!=int or count<0):raise ValidationError("Invalid trace offset/count")
        return offset,self.count-offset if count is None else min(count,self.count-offset)
    def time_span(self,start=None,end=None):
        """Inclusive absolute virtual-time bounds, using O(log N) seeks."""
        lo=ticks(start) if start is not None else 0
        hi=ticks(end) if end is not None else MAX_TIME
        if hi<lo:raise ValidationError("Inverted trace time window")
        def search(target,right=False):
            a,b=0,self.count
            while a<b:
                mid=(a+b)//2;self.f.seek(self.data_at+mid*self.layout.size)
                t=struct.unpack("<Q",self.f.read(8))[0]
                if t<target or right and t==target:a=mid+1
                else:b=mid
            return a
        a=search(lo);b=search(hi,True)
        return a,max(0,b-a)
    def rows(self,offset=0,count=None,signals=None):
        offset,count=self.span(offset,count);names,indices=self.select(signals)
        self.f.seek(self.data_at+offset*self.layout.size)
        chunk=max(1,CHUNK_CELLS//(1+len(self.names)));previous=None
        while count:
            n=min(count,chunk);data=self.f.read(n*self.layout.size)
            if len(data)!=n*self.layout.size:raise ValidationError("Truncated trace data")
            for row in self.layout.iter_unpack(data):
                if previous is not None and row[0]<=previous:raise ValidationError("Trace timestamps not strictly increasing")
                previous=row[0]
                if not 0<=row[0]<=MAX_TIME or any(not math.isfinite(v) if f["type"]=="real" else v>=2**f["width"] for v,f in zip(row[1:],self.header["signals"])):
                    raise ValidationError("Invalid trace sample value")
                yield {"time_ps":row[0],**{k:row[i] for k,i in zip(names,indices)}}
            count-=n
    def page(self,offset=0,count=100,signals=None):
        names,_=self.select(signals)
        if type(count)!=int or not 1<=count<=100001 or count*(1+len(names))>TRACE_CELLS:raise ValidationError("Trace page exceeds bounded readback")
        offset,n=self.span(offset,count)
        return {"offset":offset,"count":n,"total":self.count,"remaining":self.count-offset-n,"rows":list(self.rows(offset,n,names))}
    def export(self,path,offset=0,count=None,signals=None,overwrite=False):
        path=Path(path)
        if path.resolve()==self.path.resolve() or path.exists() and not overwrite:raise ValidationError("CSV output exists or aliases trace")
        names,_=self.select(signals);offset,count=self.span(offset,count)
        path.parent.mkdir(parents=True,exist_ok=True)
        fd,tmp=tempfile.mkstemp(dir=path.parent,prefix=".jemcsv-")
        try:
            with os.fdopen(fd,"w",newline="") as f:
                w=csv.DictWriter(f,fieldnames=["time_ps",*names]);w.writeheader()
                for row in self.rows(offset,count,names):w.writerow(row)
            os.replace(tmp,path)
        finally:
            if os.path.exists(tmp):os.unlink(tmp)
        return {"path":str(path.resolve()),"samples":count,"signals":names}
    def preview(self,offset=0,count=None,signals=None,bins=512):
        names,_=self.select(signals);offset,count=self.span(offset,count)
        if type(bins)!=int or not 1<=bins<=4096 or bins*len(names)>65536 or not count:raise ValidationError("Preview requires samples and bounded bins/signals")
        # Equal row-count bins, not a uniformly sampled replacement. Preserve
        # real extrema (and exact digital words) and their actual timestamps.
        width=(count+bins-1)//bins;out=[];bucket=None
        for i,row in enumerate(self.rows(offset,count,names)):
            t=row["time_ps"]
            if i%width==0:
                if bucket is not None:out.append(bucket)
                bucket={"start_ps":t,"end_ps":t,"count":0,"signals":{k:{"min":row[k],"max":row[k],"min_time_ps":t,"max_time_ps":t} for k in names}}
            bucket["end_ps"]=t;bucket["count"]+=1
            for k in names:
                data=bucket["signals"][k]
                if row[k]<data["min"]:data.update(min=row[k],min_time_ps=t)
                if row[k]>data["max"]:data.update(max=row[k],max_time_ps=t)
        if bucket is not None:out.append(bucket)
        return {"samples":count,"offset":offset,"bins":out,"method":"row-count min/max envelope; not a uniformly sampled waveform"}

def measure_file(path,config,offset=0,count=None,allow_partial=False,start=None,end=None,*,analysis_identity=None):
    from .online import measure
    from .measurement import prepare
    b,_,decode=prepare(config)
    with TraceReader(path,allow_partial) as r:
        fields={f["name"]:f for f in r.header["signals"]}
        for k,name in b.items():
            if name not in fields:raise ValidationError(f"Unknown trace binding {name}")
            if k in decode and (fields[name]["type"]!="uint" or fields[name]["width"]!=decode[k]["width"]):raise ValidationError(f"Decode width/type mismatch for {k}")
        if start is not None or end is not None:offset,count=r.time_span(start,end)
        result=measure(config,r.rows(offset,count,list(dict.fromkeys(b.values()))))
        result["trace_source"]=source_check(r.header.get("identity"),analysis_identity)
        return result

def compare_files(expected,observed,*,atol=1e-9,rtol=1e-9,signals=None,allow_partial=False):
    from .online import Stats
    from .accuracy import tolerances
    atol,rtol=tolerances({"atol":atol,"rtol":rtol})
    with TraceReader(expected,allow_partial) as a,TraceReader(observed,allow_partial) as b:
        names,_=a.select(signals)
        if a.count!=b.count or not a.count:raise ValidationError("Capture counts must coincide exactly")
        af={f["name"]:f for f in a.header["signals"]};bf={f["name"]:f for f in b.header["signals"]}
        if any(n not in bf or af[n]["type"]!=bf[n]["type"] or af[n]["width"]!=bf[n]["width"] for n in names):raise ValidationError("Trace types/widths differ")
        stats={n:Stats() for n in names};failed=0;failures=[]
        for x,y in zip(a.rows(signals=names),b.rows(signals=names)):
            t=x["time_ps"]
            if t!=y["time_ps"]:raise ValidationError("Trace time grids differ; explicit alignment required")
            for n in names:
                err=abs(x[n]-y[n]);limit=atol+rtol*abs(x[n]) if af[n]["type"]=="real" else 0
                if not math.isfinite(limit):raise ValidationError("Tolerance overflow")
                stats[n].add(err)
                if err>limit:
                    failed+=1
                    if len(failures)<32:failures.append({"signal":n,"time_ps":t,"expected":x[n],"observed":y[n],"absolute_error":err,"tolerance":limit})
        return {"passed":not failed,"samples":a.count,"comparisons":a.count*len(names),"failed":failed,"failures":failures,
                "trace_source":source_check(a.header.get("identity"),b.header.get("identity"),pair=True),
                "omitted_failures":failed-len(failures),"metrics":{n:{"max_abs_error":v.maximum,"rms_error":v.result()["rms"]} for n,v in stats.items()}}

def import_csv(source,destination,fields,*,max_bytes=DEFAULT_BYTES,overwrite=False):
    """Convert exact-picosecond CSV with an explicit column type description."""
    if not isinstance(fields,dict) or not 1<=len(fields)<=MAX_SIGNALS or "time_ps" in fields:raise ValidationError("Specify 1..64 CSV signal types")
    specs=[]
    for name,kind in fields.items():
        if not isinstance(name,str) or not name:raise ValidationError("Invalid CSV name")
        if kind=="real":specs.append({"name":name,"type":"real","width":64})
        elif type(kind)==int and 1<=kind<=64:specs.append({"name":name,"type":"uint","width":kind})
        else:raise ValidationError("CSV fields are real or integer widths 1..64")
    if type(max_bytes)!=int or not 4096<=max_bytes<=MAX_BYTES:raise ValidationError("Invalid import byte budget")
    source=Path(source);destination=Path(destination)
    if source.resolve()==destination.resolve() or destination.exists() and not overwrite:raise ValidationError("Import destination exists or aliases source")
    layout=_layout(specs);header={"schema":1,"format":"jemtrace","byte_order":"little","timestamp_unit":"ps","signals":specs,"source":"external_csv","source_name":source.name}
    raw=_json(header);prefix=MAGIC+struct.pack("<I",len(raw))+raw
    destination.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(dir=destination.parent,prefix=".jemtrace-")
    n=0;last=None;sha=hashlib.sha256(prefix)
    try:
        with os.fdopen(fd,"wb") as out,source.open(newline="") as f:
            r=csv.DictReader(f)
            if not r.fieldnames or len(set(r.fieldnames))!=len(r.fieldnames) or not {"time_ps",*fields}<=set(r.fieldnames):raise ValidationError("CSV missing required columns")
            out.write(prefix)
            for row in r:
                try:
                    t=int(row["time_ps"],10)
                    if not 0<=t<=MAX_TIME or last is not None and t<=last:raise ValueError("timestamp")
                    vals=[]
                    for field in specs:
                        s=row[field["name"]]
                        if field["type"]=="real":
                            v=float(s)
                            if not math.isfinite(v):raise ValueError("nonfinite")
                        else:
                            v=int(s,0) if s.lower().startswith(("0x","0b","0o")) else int(s,10)
                            if not 0<=v<2**field["width"]:raise ValueError("digital width")
                        vals.append(v)
                    data=layout.pack(t,*vals)
                except (ValueError,TypeError,struct.error,AttributeError) as exc:raise ValidationError(f"Invalid CSV row {n+2}: {exc}") from exc
                if n>=MAX_SAMPLES or out.tell()+len(data)+2048>max_bytes:raise ValidationError("CSV import limit reached")
                out.write(data);sha.update(data);n+=1;last=t
            if not n:raise ValidationError("Empty CSV")
            footer={"schema":1,"complete":True,"samples":n,"last_sample_ps":last,"sha256":sha.hexdigest(),"termination":"imported"}
            raw=_json(footer);out.write(raw+struct.pack("<I",len(raw))+END)
        os.replace(tmp,destination)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    return {"path":str(destination.resolve()),"samples":n,"bytes":destination.stat().st_size,"sha256":footer["sha256"]}

def plot_file(path,config,offset=0,count=None,allow_partial=False,start=None,end=None,*,analysis_identity=None,return_rows=False):
    from .analysis import bindings,evaluate
    b=bindings(config)
    names=list(dict.fromkeys(b.values()))
    with TraceReader(path,allow_partial) as r:
        offset,n=r.time_span(start,end) if start is not None or end is not None else r.span(offset,count)
        if not n:raise ValidationError("Empty trace window")
        from .measurement import validate_decode
        decode=validate_decode(config,b);fields={f["name"]:f for f in r.header["signals"]}
        for k,fmt in decode.items():
            f=fields.get(b[k],{})
            if f.get("type")!="uint" or f.get("width")!=fmt["width"]:raise ValidationError(f"Decode width/type mismatch for {k}")
        rows=r.page(offset,n,names)["rows"]
        result=evaluate(config,rows)
        result["trace_source"]=source_check(r.header.get("identity"),analysis_identity)
        return (rows,result) if return_rows else result

def session_path(project,name):
    from .project import INDEX
    if not isinstance(name,str) or not INDEX.fullmatch(name):raise ValidationError("Trace name must be a simple identifier")
    root=project.root/"runs"/"traces"
    if not root.resolve().is_relative_to(project.root.resolve()):raise ValidationError("Trace path outside project")
    path=root/(name+".jemtrace")
    if path.is_symlink():raise ValidationError("Trace symlinks not supported")
    return path

def session_stream(project,sim,args):
    return sim.stream(session_path(project,args["name"]),args["duration"],args["probes"],
                      sample_period=args.get("sample_period"),max_events=args.get("max_events",1_000_000),
                      max_samples=args.get("max_samples",MAX_SAMPLES),max_bytes=args.get("max_bytes",DEFAULT_BYTES),
                      history_limit=args.get("history_limit"),engine=args.get("engine","auto"),overwrite=args.get("overwrite",False))

def session_analysis(project,sim,result):
    """A saved project can change while the session retains data from its old build."""
    result["trace_source"]=source_check(sim.identity if sim else None,trace_identity(project))
    return result

def session_read(project,action,args):
    if action=="trace_list":
        root=session_path(project,"placeholder").parent
        return {"names":sorted(p.stem for p in root.glob("*.jemtrace") if p.is_file() and not p.is_symlink())[:256]}
    path=session_path(project,args["name"]);partial=args.get("allow_partial",False)
    offset=args.get("offset",0);count=args.get("count");signals=args.get("signals");start=args.get("start");end=args.get("end")
    if (start is not None or end is not None) and (offset!=0 or count is not None):raise ValidationError("Choose row window or absolute time window")
    current=trace_identity(project)
    if action=="trace_measure":return measure_file(path,args["definition"],offset,count,partial,start,end,analysis_identity=current)
    if action=="trace_plot":return plot_file(path,args["definition"],offset,count,partial,start,end,analysis_identity=current)
    with TraceReader(path,partial) as r:
        if action=="trace_info":
            result=r.info(args.get("verify",False))
        else:
            if start is not None or end is not None:offset,count=r.time_span(start,end)
            if action=="trace_page":
                result={"offset":offset,"count":0,"total":r.count,"remaining":r.count-offset,"rows":[]} if count==0 else r.page(offset,100 if count is None else count,signals)
            elif action=="trace_preview":result=r.preview(offset,count,signals,args.get("bins",512))
            else:raise ValidationError("Unknown trace action")
        result["trace_source"]=source_check(r.header.get("identity"),current)
        return result

SESSION_ACTIONS=("trace_list","trace_info","trace_page","trace_preview","trace_measure","trace_plot")
