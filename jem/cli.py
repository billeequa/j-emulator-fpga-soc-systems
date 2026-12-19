"""CLI and dependency-free JSON output."""
import argparse
import json
from pathlib import Path
import sys
from .project import Project, ValidationError, CATALOG, PROFILES, manifest_path, ticks, catalog_info
from .sim import export_csv
from .instrument import sample_spectrum
from .accuracy import verify, numerical_report
from .benchmark import benchmark
from . import __version__

def demo(path,profile="unconstrained"):
    p=Project.new(path,profile)
    p.add("clock","clk",period="10ns")
    p.add("counter","count",width=8)
    p.add("constant","mask",width=8,value=3)
    p.add("xor","transform",width=8)
    p.add("register","capture",width=8)
    p.connect("clk.out","count.clk").connect("count.out","transform.a")
    p.connect("mask.out","transform.b").connect("transform.out","capture.a").connect("clk.out","capture.clk")
    return p

def readval(s):
    try: return json.loads(s)
    except json.JSONDecodeError: return s

def main(argv=None):
    parser=argparse.ArgumentParser(prog="python -m jem",description=f"Standalone virtual hardware lab v{__version__}")
    parser.add_argument("--compact",action="store_true",help="Return mutation/observation summaries instead of full state")
    parser.add_argument("--version",action="version",version=__version__)
    sub=parser.add_subparsers(dest="command",required=True)
    p=sub.add_parser("new"); p.add_argument("path"); p.add_argument("--profile",default="unconstrained"); p.add_argument("--demo",action="store_true")
    p=sub.add_parser("add"); p.add_argument("path"); p.add_argument("kind",choices=CATALOG); p.add_argument("id"); p.add_argument("--param",action="append",default=[],metavar="KEY=VALUE")
    p=sub.add_parser("import"); p.add_argument("path"); p.add_argument("kind",choices=CATALOG); p.add_argument("id"); p.add_argument("source"); p.add_argument("--param",action="append",default=[])
    p=sub.add_parser("ports"); p.add_argument("path")
    p=sub.add_parser("group"); p.add_argument("path"); p.add_argument("id"); p.add_argument("members",nargs="+")
    p=sub.add_parser("bus"); p.add_argument("path"); p.add_argument("id"); p.add_argument("--latency",default="10ns")
    p=sub.add_parser("map"); p.add_argument("path"); p.add_argument("bus"); p.add_argument("address"); p.add_argument("node"); p.add_argument("--access",choices=["rw","ro","wo","w1c","rc"],default="rw")
    p=sub.add_parser("header"); p.add_argument("path"); p.add_argument("bus"); p.add_argument("--output")
    p=sub.add_parser("clone"); p.add_argument("path"); p.add_argument("destination")
    p=sub.add_parser("transact"); p.add_argument("path"); p.add_argument("bus"); p.add_argument("op",choices=["read","write"]); p.add_argument("address"); p.add_argument("--value",type=lambda s:int(s,0),default=0);p.add_argument("--duration",default="0ns");p.add_argument("--trust",action="store_true")
    p=sub.add_parser("registers"); p.add_argument("path"); p.add_argument("--duration",default="0ns"); p.add_argument("--trust",action="store_true")
    p=sub.add_parser("edit"); p.add_argument("path"); p.add_argument("id"); p.add_argument("--param",action="append",required=True)
    p=sub.add_parser("remove"); p.add_argument("path"); p.add_argument("id")
    p=sub.add_parser("disconnect"); p.add_argument("path"); p.add_argument("destination")
    p=sub.add_parser("connect"); p.add_argument("path"); p.add_argument("source"); p.add_argument("destination");p.add_argument("--draft",action="store_true",help="Allow unresolved draft wiring");p.add_argument("--dry-run",action="store_true")
    p=sub.add_parser("device"); p.add_argument("path"); p.add_argument("id"); p.add_argument("profile")
    p=sub.add_parser("retarget"); p.add_argument("path"); p.add_argument("id"); p.add_argument("profile");p.add_argument("--dry-run",action="store_true")
    p=sub.add_parser("check",aliases=["resources"]); p.add_argument("path"); p.add_argument("--policy",choices=["strict","advisory","unconstrained"])
    p=sub.add_parser("run"); p.add_argument("path"); p.add_argument("--duration",default="100ns"); p.add_argument("--clock"); p.add_argument("--edges",type=int,default=1); p.add_argument("--probe",action="append"); p.add_argument("--csv"); p.add_argument("--transactions",action="store_true"); p.add_argument("--trust",action="store_true"); p.add_argument("--policy",choices=["strict","advisory","unconstrained"])
    p.add_argument("--engine",choices=["auto","native","hybrid","reference"],default="auto")
    p.add_argument("--max-events",type=int,default=100000);p.add_argument("--max-samples",type=int,default=100001)
    p.add_argument("--sample-period");p.add_argument("--no-trace",action="store_true");p.add_argument("--profile-callbacks",action="store_true");p.add_argument("--profile-native",action="store_true")
    p.add_argument("--checkpoint-out");p.add_argument("--restore");p.add_argument("--record");p.add_argument("--manifest")
    p=sub.add_parser("replay");p.add_argument("path");p.add_argument("record");p.add_argument("--trust",action="store_true")
    p=sub.add_parser("until");p.add_argument("path");p.add_argument("condition",help="JSON condition object");p.add_argument("--duration",required=True);p.add_argument("--watch",action="append",default=[]);p.add_argument("--history",type=int,default=100);p.add_argument("--max-events",type=int,default=100000);p.add_argument("--restore");p.add_argument("--checkpoint-out");p.add_argument("--trust",action="store_true")
    p=sub.add_parser("state-inspect");p.add_argument("path");p.add_argument("signal");p.add_argument("--restore");p.add_argument("--duration",default="0ps");p.add_argument("--offset",type=int,default=0);p.add_argument("--limit",type=int,default=32);p.add_argument("--trust",action="store_true")
    p=sub.add_parser("compare-traces");p.add_argument("path");p.add_argument("expected");p.add_argument("observed");p.add_argument("--atol",type=float,default=1e-9);p.add_argument("--rtol",type=float,default=1e-9)
    p=sub.add_parser("stream");p.add_argument("path");p.add_argument("output");p.add_argument("--duration",required=True);p.add_argument("--probe",action="append",required=True);p.add_argument("--sample-period");p.add_argument("--max-events",type=int,default=1000000);p.add_argument("--max-samples",type=int,default=100000000);p.add_argument("--max-bytes",type=int,default=256*1024*1024);p.add_argument("--history-limit",type=int);p.add_argument("--engine",choices=["auto","native","hybrid","reference"],default="auto");p.add_argument("--restore");p.add_argument("--overwrite",action="store_true");p.add_argument("--trust",action="store_true")
    p=sub.add_parser("trace-info");p.add_argument("file");p.add_argument("--verify",action="store_true");p.add_argument("--allow-partial",action="store_true")
    for verb in ("trace-page","trace-preview","trace-export","trace-measure"):
        p=sub.add_parser(verb);p.add_argument("file");p.add_argument("--offset",type=int,default=0);p.add_argument("--count",type=int);p.add_argument("--start");p.add_argument("--end");p.add_argument("--allow-partial",action="store_true")
        if verb!="trace-measure":p.add_argument("--signal",action="append")
        if verb=="trace-preview":p.add_argument("--bins",type=int,default=512)
        if verb=="trace-export":p.add_argument("output");p.add_argument("--overwrite",action="store_true")
        if verb=="trace-measure":p.add_argument("definition")
    p=sub.add_parser("trace-import");p.add_argument("csv");p.add_argument("output");p.add_argument("fields",help='JSON mapping, e.g. {"adc":16,"voltage":"real"}');p.add_argument("--max-bytes",type=int,default=256*1024*1024);p.add_argument("--overwrite",action="store_true")
    p=sub.add_parser("trace-compare");p.add_argument("expected");p.add_argument("observed");p.add_argument("--signal",action="append");p.add_argument("--atol",type=float,default=1e-9);p.add_argument("--rtol",type=float,default=1e-9);p.add_argument("--allow-partial",action="store_true")
    p=sub.add_parser("verify");p.add_argument("path");p.add_argument("reference");p.add_argument("--trust",action="store_true")
    p.add_argument("--engine",choices=["auto","native","hybrid","reference"],default="auto");p.add_argument("--max-events",type=int,default=100000)
    sub.add_parser("accuracy")
    p=sub.add_parser("benchmark");p.add_argument("--cycles",type=int,default=50000);p.add_argument("--repeats",type=int,default=3)
    p=sub.add_parser("benchmark-mixed");p.add_argument("--cycles",type=int,default=50000);p.add_argument("--repeats",type=int,default=3)
    p=sub.add_parser("capture"); p.add_argument("path"); p.add_argument("trigger"); p.add_argument("--duration",default="1us"); p.add_argument("--probe",action="append",default=[]); p.add_argument("--threshold",type=float,default=0.5); p.add_argument("--edge",choices=["rising","falling","either"],default="rising"); p.add_argument("--pre",type=int,default=128); p.add_argument("--post",type=int,default=128); p.add_argument("--trust",action="store_true"); p.add_argument("--csv")
    p=sub.add_parser("spectrum"); p.add_argument("path"); p.add_argument("signal"); p.add_argument("--period",default="10ns"); p.add_argument("--count",type=int,default=1024); p.add_argument("--trust",action="store_true")
    p=sub.add_parser("experiment");p.add_argument("path");p.add_argument("definition");p.add_argument("--trust",action="store_true")
    p=sub.add_parser("serve-tcp");p.add_argument("path");p.add_argument("--port",type=int,default=8767);p.add_argument("--trust",action="store_true")
    p=sub.add_parser("plot");p.add_argument("path");p.add_argument("definition");p.add_argument("--duration");p.add_argument("--sample-period");p.add_argument("--trace-file");p.add_argument("--save-trace");p.add_argument("--offset",type=int,default=0);p.add_argument("--count",type=int);p.add_argument("--start");p.add_argument("--end");p.add_argument("--allow-partial",action="store_true");p.add_argument("--max-events",type=int,default=100000);p.add_argument("--trust",action="store_true")
    p=sub.add_parser("serve"); p.add_argument("path",nargs="?",help="Project folder or project.json (defaults to ./workspace/demo)"); p.add_argument("--port",type=int,default=8765); p.add_argument("--root",help="Workspace root directory for project switching"); p.add_argument("--open",action="store_true",help="Open the browser automatically")
    p=sub.add_parser("catalog");p.add_argument("--kind");p.add_argument("--workspace",choices=["fpga","processor","environment","system"])
    p=sub.add_parser("describe");p.add_argument("kind",choices=CATALOG);p.add_argument("--param",action="append",default=[]);p.add_argument("--project")
    p=sub.add_parser("apply");p.add_argument("path");p.add_argument("definition");p.add_argument("--create",metavar="PROFILE");p.add_argument("--dry-run",action="store_true");p.add_argument("--draft",action="store_true");p.add_argument("--atomic",action="store_true",help="Default: stage, validate and publish once");p.add_argument("--validate",action="store_true",help="Default unless --draft");p.add_argument("--policy",choices=["strict","advisory","unconstrained"]);p.add_argument("--full",action="store_true")
    p=sub.add_parser("diagnose");p.add_argument("path");p.add_argument("--policy",choices=["strict","advisory","unconstrained"]);p.add_argument("--limit",type=int,default=200)
    p=sub.add_parser("inspect");p.add_argument("path");p.add_argument("node",nargs="?")
    p=sub.add_parser("signals");p.add_argument("path");p.add_argument("--filter",default="");p.add_argument("--limit",type=int,default=100);p.add_argument("--offset",type=int,default=0);p.add_argument("--internal",action="store_true")
    p=sub.add_parser("trace-path");p.add_argument("path");p.add_argument("signal");p.add_argument("--direction",choices=["upstream","downstream"],default="upstream");p.add_argument("--depth",type=int,default=8);p.add_argument("--limit",type=int,default=100)
    p=sub.add_parser("suggest");p.add_argument("path");p.add_argument("destination");p.add_argument("--limit",type=int,default=30)
    p=sub.add_parser("diff");p.add_argument("path");p.add_argument("other");p.add_argument("--sources",action="store_true")
    p=sub.add_parser("fingerprint");p.add_argument("path")
    p=sub.add_parser("layout");p.add_argument("path");p.add_argument("--dry-run",action="store_true")
    p=sub.add_parser("measure");p.add_argument("path");p.add_argument("definition");p.add_argument("--offset",type=int,default=0);p.add_argument("--count",type=int);p.add_argument("--start");p.add_argument("--end");p.add_argument("--allow-partial",action="store_true");p.add_argument("--trace-file");p.add_argument("--save-trace");p.add_argument("--duration");p.add_argument("--sample-period");p.add_argument("--max-events",type=int,default=100000);p.add_argument("--trust",action="store_true")
    p=sub.add_parser("session");p.add_argument("path");p.add_argument("--port",type=int,default=8765);p.add_argument("--trust",action="store_true");p.add_argument("--open",action="store_true",help="Open the browser automatically")
    p=sub.add_parser("call");p.add_argument("action");p.add_argument("--args",default="{}");p.add_argument("--port",type=int,default=8765)
    p=sub.add_parser("agent-guide",aliases=["guide"]);p.add_argument("--text",action="store_true");p.add_argument("--commands",action="store_true",help="Return live CLI command signatures")
    a=parser.parse_args(argv)
    exit_code=0
    try:
        if a.command in ("agent-guide","guide"):
            document=Path(__file__).resolve().parents[1]/"docs"/"AGENT_GUIDE.md"
            content=document.read_text(encoding="utf-8")
            if a.text and not a.commands:print(content,end="");return 0
            result={"version":__version__,"format":"markdown","document":str(document),"text":content}
            if a.commands:result["commands"]={name:{"usage":p.format_usage().strip(),"help":p.format_help()} for name,p in sorted(sub.choices.items())}
        elif a.command=="accuracy":
            result=numerical_report();exit_code=0 if result["passed"] else 1
        elif a.command=="benchmark":
            result=benchmark(a.cycles,a.repeats);exit_code=0 if result["passed"] else 1
        elif a.command=="benchmark-mixed":
            from .benchmark import mixed_benchmark
            result=mixed_benchmark(a.cycles,a.repeats);exit_code=0 if result["passed"] else 1
        elif a.command in ("trace-info","trace-page","trace-preview","trace-export","trace-measure","trace-import","trace-compare"):
            from . import tracefile as tf
            if (getattr(a,"start",None) is not None or getattr(a,"end",None) is not None) and (a.offset!=0 or a.count is not None):raise ValidationError("Choose row or absolute-time window")
            if a.command=="trace-import":result=tf.import_csv(a.csv,a.output,json.loads(a.fields),max_bytes=a.max_bytes,overwrite=a.overwrite)
            elif a.command=="trace-compare":
                result=tf.compare_files(a.expected,a.observed,atol=a.atol,rtol=a.rtol,signals=a.signal,allow_partial=a.allow_partial);exit_code=0 if result["passed"] else 1
            elif a.command=="trace-measure":
                result=tf.measure_file(a.file,json.loads(Path(a.definition).read_text()),a.offset,a.count,a.allow_partial,a.start,a.end);exit_code=0 if result["passed"] else 1
            else:
                with tf.TraceReader(a.file,a.allow_partial) as reader:
                    if a.command=="trace-info":result=reader.info(a.verify)
                    else:
                        offset,count=reader.time_span(a.start,a.end) if a.start is not None or a.end is not None else (a.offset,a.count)
                        if a.command=="trace-page":result={"offset":offset,"count":0,"total":reader.count,"remaining":reader.count-offset,"rows":[]} if count==0 else reader.page(offset,100 if count is None else count,a.signal)
                        elif a.command=="trace-preview":result=reader.preview(offset,count,a.signal,a.bins)
                        else:result=reader.export(a.output,offset,count,a.signal,a.overwrite)
        elif a.command=="catalog":
            from .targets import builtin_catalog
            if a.kind:
                from .metadata import block
                result=block(a.kind)
            else:
                blocks=catalog_info()
                if a.workspace:blocks={k:v for k,v in blocks.items() if v["workspace"]==a.workspace}
                result={"blocks":blocks,"profiles":PROFILES,"devices":builtin_catalog()}
        elif a.command=="describe":
            from .metadata import block
            params={}
            for item in a.param:
                k,sep,v=item.partition("=")
                if not sep:raise ValidationError("Use --param KEY=VALUE")
                params[k]=readval(v)
            result=block(a.kind,params,Project.load(a.project).root if a.project else None)
        elif a.command=="apply":
            from .agent_edit import apply
            path=Path(a.definition).resolve()
            result=apply(a.path,json.loads(path.read_text()),base=path.parent,create=a.create,dry_run=a.dry_run,draft=a.draft,policy=a.policy,full=a.full)
        elif a.command=="call":
            from .session import call
            result=call(a.port,a.action,json.loads(a.args))
            if a.command=="call" and isinstance(result,dict) and (result.get("passed") is False or result.get("matched") is False):exit_code=1
        elif a.command=="session":
            from .session import serve_managed
            serve_managed(a.path,a.port,trust=a.trust,open_browser=a.open);return 0
        elif a.command=="new":
            if manifest_path(a.path).exists(): raise ValidationError("Project already exists")
            p=demo(a.path,a.profile) if a.demo else Project.new(a.path,a.profile)
            p.save(); result=p.data
        elif a.command=="serve-tcp":
            from .tcp import serve_control
            try:serve_control(Project.load(a.path),a.port,trust=a.trust)
            except KeyboardInterrupt:pass
            return 0
        elif a.command=="serve":
            from .webserver import serve
            target=a.path
            if target is None:
                base=Path(a.root).resolve() if a.root else Path.cwd()
                target=base/"workspace"/"demo"
                if not manifest_path(target).exists():
                    demo(target,"small").save()
            serve(target,a.port,open_browser=a.open,root=a.root); return 0
        else:
            if a.command in ("plot","measure") and (a.start is not None or a.end is not None):
                from .tracefile import is_trace
                if not a.trace_file or not is_trace(a.trace_file) or a.offset!=0 or a.count is not None:raise ValidationError("Absolute time window requires binary trace and no row offsets")
            p=Project.load(a.path)
            if a.command in ("diagnose","inspect","signals","trace-path","suggest","diff","layout","fingerprint"):
                from . import agent_graph as g
                if a.command=="diagnose":
                    if not 1<=a.limit<=10000:raise ValidationError("Diagnostic limit 1..10000")
                    result=g.diagnose(p,a.policy,a.limit);exit_code=0 if result["valid"] else 1
                elif a.command=="inspect":result=g.inspect_project(p,a.node)
                elif a.command=="signals":result=g.GraphIndex(p).search(a.filter,a.limit,a.offset,a.internal)
                elif a.command=="trace-path":result=g.GraphIndex(p).path(a.signal,a.direction,a.depth,a.limit)
                elif a.command=="suggest":result=g.suggestions(p,a.destination,a.limit)
                elif a.command=="fingerprint":result=g.fingerprint(p)
                elif a.command=="diff":
                    other=Project.load(a.other);result=g.differences(p,other)
                    if a.sources:
                        old=g.fingerprint(p)["authored_files"];new=g.fingerprint(other)["authored_files"]
                        result["authored_files"]={"added":sorted(new.keys()-old.keys()),"removed":sorted(old.keys()-new.keys()),"changed":sorted(k for k in old.keys()&new.keys() if old[k]!=new[k])}
                else:
                    before=Project(p.path,p.data);g.layout(p)
                    if not a.dry_run:p.save()
                    exec_changed=g.executable_identity(before)["executable_identity"]!=g.executable_identity(p)["executable_identity"]
                    result={"applied":not a.dry_run,"executable_changed":exec_changed,"changes":g.differences(before,p),"revision":p.data["revision"]}
            elif a.command=="stream":
                with p.build(trust=a.trust) as sim:
                    if a.restore:sim.restore_checkpoint(a.restore)
                    result=sim.stream(a.output,a.duration,a.probe,sample_period=a.sample_period,max_events=a.max_events,max_samples=a.max_samples,max_bytes=a.max_bytes,history_limit=a.history_limit,engine=a.engine,overwrite=a.overwrite)
            elif a.command=="measure":
                from .measurement import acquire,evaluate
                from .tracefile import is_trace,measure_file
                config=json.loads(Path(a.definition).read_text())
                if a.trace_file:
                    if is_trace(a.trace_file):
                        if a.save_trace:raise ValidationError("Binary capture already saved; use trace-export for CSV")
                        result=measure_file(a.trace_file,config,a.offset,a.count,a.allow_partial,a.start,a.end);trace=None
                    else:
                        trace=json.loads(Path(a.trace_file).read_text());trace=trace[a.offset:] if a.count is None else trace[a.offset:a.offset+a.count]
                        result=evaluate(config,trace)
                else:
                    with p.build(trust=a.trust) as sim:
                        trace,result=acquire(sim,config,duration=a.duration,sample_period=a.sample_period,max_events=a.max_events)
                        result["execution"]=sim.last_run
                if a.save_trace:
                    Path(a.save_trace).write_text(json.dumps(trace,allow_nan=False)+"\n");result["trace_path"]=str(Path(a.save_trace).resolve())
                from .agent_graph import fingerprint
                from .accuracy import digest_json
                result["configuration"]={"project":fingerprint(p),"definition_sha256":digest_json(config),"trace_origin":"offline" if a.trace_file else "acquired"}
                exit_code=0 if result["passed"] else 1
            elif a.command in ("add","edit","import"):
                params={}
                for item in a.param:
                    k,sep,v=item.partition("=")
                    if not sep: raise ValidationError("Use --param KEY=VALUE")
                    params[k]=readval(v)
                if a.command=="add": p.add(a.kind,a.id,**params)
                elif a.command=="import":p.import_source(a.kind,a.id,a.source,**params)
                else: p.edit(a.id,**params)
                p.save(); result=p.data
            elif a.command=="ports":result=p.interfaces()
            elif a.command=="group":p.group(a.id,a.members).save();result=p.data
            elif a.command=="bus":p.add_bus(a.id,a.latency).save();result=p.data
            elif a.command=="map":p.map_register(a.bus,a.address,a.node,a.access).save();result=p.data
            elif a.command=="header":result={"header":str(p.register_header(a.bus,a.output))}
            elif a.command=="clone":result=p.clone(a.destination).data
            elif a.command=="transact":
                with p.build(trust=a.trust) as s:
                    s.run(a.duration,trace=False)
                    result=s.transact(a.bus,a.op,a.address,a.value)
                    result["registers"]=s.registers()
            elif a.command=="registers":
                with p.build(trust=a.trust) as s:
                    s.run(a.duration,trace=False)
                    result={"time_ps":s.time_ps,"registers":s.registers(),"transactions":s.transactions()}
            elif a.command=="remove": p.remove(a.id).save(); result=p.data
            elif a.command=="disconnect": p.disconnect(a.destination).save(); result=p.data
            elif a.command=="connect":
                from .agent_graph import connection
                from .agent_edit import EditError
                verdict=connection(p,a.source,a.destination)
                if a.dry_run:result=verdict;exit_code=0 if verdict["compatible"] else 1
                else:
                    if not a.draft and not verdict["compatible"]:raise EditError(verdict["diagnostic"]["message"],[verdict["diagnostic"]],"CONNECTION_FAILED")
                    p.connect(a.source,a.destination).save();result=p.data
            elif a.command=="device": p.add_device(a.id,a.profile).save(); result=p.data
            elif a.command=="retarget":
                if a.dry_run:
                    result=p.retarget_report(a.id,a.profile)
                    exit_code=0 if result["fits_estimated_budget"] else 1
                else:p.retarget(a.id,a.profile).save();result=p.data
            elif a.command in ("check","resources"): result=p.check(a.policy)
            elif a.command=="capture":
                with p.build(trust=a.trust) as s:
                    result=s.capture(a.duration,a.probe,a.trigger,a.threshold,a.edge,a.pre,a.post)
                    if a.csv and result["trace"]:export_csv(a.csv,result["trace"])
            elif a.command=="spectrum":
                with p.build(trust=a.trust) as s:
                    result={"signal":a.signal,"period_ps":ticks(a.period),"bins":sample_spectrum(s,a.signal,a.period,a.count)}
            elif a.command=="experiment":
                from .experiment import experiment
                result=experiment(p,json.loads(Path(a.definition).read_text()),trust=a.trust);exit_code=0 if result["passed"] else 1
            elif a.command=="plot":
                from .analysis import acquire,evaluate
                config=json.loads(Path(a.definition).read_text())
                if a.trace_file:
                    from .tracefile import TraceReader,is_trace
                    if is_trace(a.trace_file):
                        from .analysis import bindings
                        with TraceReader(a.trace_file,a.allow_partial) as reader:
                            offset,n=reader.time_span(a.start,a.end) if a.start is not None or a.end is not None else reader.span(a.offset,a.count)
                            from .measurement import validate_decode
                            b=bindings(config);fields={f["name"]:f for f in reader.header["signals"]}
                            for k,fmt in validate_decode(config,b).items():
                                f=fields.get(b[k],{})
                                if f.get("type")!="uint" or f.get("width")!=fmt["width"]:raise ValidationError(f"Decode width/type mismatch for {k}")
                            trace=reader.page(offset,n,list(dict.fromkeys(b.values())))["rows"]
                    else:
                        trace=json.loads(Path(a.trace_file).read_text());trace=trace[a.offset:] if a.count is None else trace[a.offset:a.offset+a.count]
                    result=evaluate(config,trace)
                else:
                    with p.build(trust=a.trust) as s:
                        try:trace,result=acquire(s,config,a.duration,a.sample_period,a.max_events)
                        except ValidationError as e:
                            if a.save_trace and hasattr(e,"acquired_trace"):
                                Path(a.save_trace).write_text(json.dumps(e.acquired_trace,allow_nan=False)+"\n")
                                e.details.update(trace_path=str(Path(a.save_trace).resolve()),capture_preserved=True)
                            raise
                        result["execution"]=s.last_run
                if a.save_trace:
                    Path(a.save_trace).write_text(json.dumps(trace,allow_nan=False)+"\n")
                    result["trace_path"]=str(Path(a.save_trace).resolve())
            elif a.command=="verify":
                result=verify(p,json.loads(Path(a.reference).read_text()),trust=a.trust,engine=a.engine,max_events=a.max_events)
                exit_code=0 if result["passed"] else 1
            elif a.command=="replay":
                from .repro import replay,read
                result=replay(p,read(a.record,"record"),a.trust);exit_code=0 if result["passed"] else 1
            elif a.command=="compare-traces":
                from .debug import compare
                result=compare(p,json.loads(Path(a.expected).read_text()),json.loads(Path(a.observed).read_text()),a.atol,a.rtol)
                exit_code=0 if result["passed"] else 1
            elif a.command in ("until","state-inspect"):
                with p.build(trust=a.trust) as s:
                    if a.restore:s.restore_checkpoint(a.restore)
                    if a.command=="until":
                        result=s.until(json.loads(a.condition),a.duration,watch=a.watch,history=a.history,max_events=a.max_events)
                        if a.checkpoint_out:result["checkpoint"]=s.save_checkpoint(a.checkpoint_out)
                        exit_code=0 if result["matched"] else 1
                    else:
                        if ticks(a.duration):s.run(a.duration,trace=False)
                        result=s.inspect_state(a.signal,a.offset,a.limit)
            elif a.command=="run":
                if a.record and (a.restore or a.checkpoint_out):raise ValidationError("Record and live checkpoint modes are separate")
                if a.no_trace and a.csv:raise ValidationError("CSV requires tracing")
                if a.clock and (a.csv or a.sample_period):raise ValidationError("Clock stepping does not collect traces")
                with p.build(a.policy,trust=a.trust,record=bool(a.record)) as s:
                    if a.restore:s.restore_checkpoint(a.restore)
                    if a.clock:
                        result=s.step(a.clock,a.edges,max_events=a.max_events,engine=a.engine,profile_native=a.profile_native)
                    else:
                        trace=s.run(a.duration,a.probe,max_events=a.max_events,sample_period=a.sample_period,
                                    trace=not a.no_trace,engine=a.engine,max_samples=a.max_samples,profile=a.profile_callbacks,profile_native=a.profile_native)
                        if a.csv: export_csv(a.csv,trace)
                        result={"samples":len(trace),"time_ps":s.time_ps}
                        if not a.compact:result.update(final=s.state(),trace=trace if not a.csv else None)
                        if a.csv:result["trace_path"]=str(Path(a.csv).resolve())
                    result["execution"]=s.last_run;result["build"]=s.build_report
                    if a.transactions:result["transactions"]=s.transactions();result["registers"]=s.registers()
                    if a.checkpoint_out:result["checkpoint"]=s.save_checkpoint(a.checkpoint_out)
                    if a.record:result["record"]=s.save_record(a.record)
                    if a.manifest:
                        from .repro import write,manifest
                        result["manifest"]=write(a.manifest,"manifest",manifest(s,{k:v for k,v in vars(a).items() if k not in ("path","command","manifest","record","checkpoint_out","csv")}))
        if a.compact and isinstance(result,dict):
            if {"nodes","connections","revision"}<=result.keys():
                result={"name":result.get("name"),"revision":result["revision"],"nodes":len(result["nodes"]),"connections":len(result["connections"])}
            elif a.command=="run":
                result.pop("trace",None);result.pop("final",None)
        payload={"schema":1,"ok":exit_code==0,"result":result}
        if exit_code==1:
            if a.command in ("diagnose","connect","retarget"):
                payload["code"]="DIAGNOSTIC_FAILED"
                payload["category"]="rejected"
            elif a.command=="until" or (a.command=="call" and isinstance(result,dict) and result.get("matched") is False):
                payload["code"]="CONDITION_UNFULFILLED"
                payload["category"]="assertion_failed"
            else:
                payload["code"]="ASSERTION_FAILED"
                payload["category"]="assertion_failed"
        print(json.dumps(payload,allow_nan=False)); return exit_code
    except (ValidationError,ValueError,OSError,KeyError,TypeError) as e:
        result={"schema":1,"ok":False,"error":str(e),"code":getattr(e,"code","INVALID_REQUEST")}
        if hasattr(e,"category"):result["category"]=e.category
        if hasattr(e,"diagnostics"):result["diagnostics"]=e.diagnostics
        if hasattr(e,"details"):result["execution"]=e.details
        print(json.dumps(result)); return 2
