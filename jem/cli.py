"""CLI and dependency-free JSON output."""
import argparse
import json
from pathlib import Path
import sys
from .project import Project, ValidationError, CATALOG, PROFILES, manifest_path, ticks, catalog_info
from .sim import export_csv
from .instrument import capture, sample, spectrum
from .accuracy import verify, numerical_report
from .benchmark import benchmark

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
    parser=argparse.ArgumentParser(prog="python -m jem",description="Standalone virtual hardware lab v0.8")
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
    p=sub.add_parser("connect"); p.add_argument("path"); p.add_argument("source"); p.add_argument("destination")
    p=sub.add_parser("device"); p.add_argument("path"); p.add_argument("id"); p.add_argument("profile")
    p=sub.add_parser("retarget"); p.add_argument("path"); p.add_argument("id"); p.add_argument("profile");p.add_argument("--dry-run",action="store_true")
    p=sub.add_parser("check",aliases=["resources"]); p.add_argument("path"); p.add_argument("--policy",choices=["strict","advisory","unconstrained"])
    p=sub.add_parser("run"); p.add_argument("path"); p.add_argument("--duration",default="100ns"); p.add_argument("--clock"); p.add_argument("--edges",type=int,default=1); p.add_argument("--probe",action="append"); p.add_argument("--csv"); p.add_argument("--transactions",action="store_true"); p.add_argument("--trust",action="store_true"); p.add_argument("--policy",choices=["strict","advisory","unconstrained"])
    p.add_argument("--engine",choices=["auto","native","reference"],default="auto")
    p.add_argument("--max-events",type=int,default=100000);p.add_argument("--max-samples",type=int,default=100001)
    p.add_argument("--sample-period");p.add_argument("--no-trace",action="store_true")
    p=sub.add_parser("verify");p.add_argument("path");p.add_argument("reference");p.add_argument("--trust",action="store_true")
    p.add_argument("--engine",choices=["auto","native","reference"],default="auto");p.add_argument("--max-events",type=int,default=100000)
    sub.add_parser("accuracy")
    p=sub.add_parser("benchmark");p.add_argument("--cycles",type=int,default=50000);p.add_argument("--repeats",type=int,default=3)
    p=sub.add_parser("capture"); p.add_argument("path"); p.add_argument("trigger"); p.add_argument("--duration",default="1us"); p.add_argument("--probe",action="append",default=[]); p.add_argument("--threshold",type=float,default=0.5); p.add_argument("--edge",choices=["rising","falling","either"],default="rising"); p.add_argument("--pre",type=int,default=128); p.add_argument("--post",type=int,default=128); p.add_argument("--trust",action="store_true"); p.add_argument("--csv")
    p=sub.add_parser("spectrum"); p.add_argument("path"); p.add_argument("signal"); p.add_argument("--period",default="10ns"); p.add_argument("--count",type=int,default=1024); p.add_argument("--trust",action="store_true")
    p=sub.add_parser("experiment");p.add_argument("path");p.add_argument("definition");p.add_argument("--trust",action="store_true")
    p=sub.add_parser("serve-tcp");p.add_argument("path");p.add_argument("--port",type=int,default=8767);p.add_argument("--trust",action="store_true")
    p=sub.add_parser("plot");p.add_argument("path");p.add_argument("definition");p.add_argument("--duration");p.add_argument("--sample-period");p.add_argument("--trace-file");p.add_argument("--save-trace");p.add_argument("--max-events",type=int,default=100000);p.add_argument("--trust",action="store_true")
    p=sub.add_parser("serve"); p.add_argument("path"); p.add_argument("--port",type=int,default=8765)
    sub.add_parser("catalog")
    a=parser.parse_args(argv)
    exit_code=0
    try:
        if a.command=="accuracy":
            result=numerical_report();exit_code=0 if result["passed"] else 1
        elif a.command=="benchmark":
            result=benchmark(a.cycles,a.repeats);exit_code=0 if result["passed"] else 1
        elif a.command=="catalog":
            from .targets import builtin_catalog
            result={"blocks":catalog_info(),"profiles":PROFILES,"devices":builtin_catalog()}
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
            serve(a.path,a.port); return 0
        else:
            p=Project.load(a.path)
            if a.command in ("add","edit","import"):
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
            elif a.command=="connect": p.connect(a.source,a.destination).save(); result=p.data
            elif a.command=="device": p.add_device(a.id,a.profile).save(); result=p.data
            elif a.command=="retarget":
                if a.dry_run:
                    result=p.retarget_report(a.id,a.profile)
                    exit_code=0 if result["fits_estimated_budget"] else 1
                else:p.retarget(a.id,a.profile).save();result=p.data
            elif a.command in ("check","resources"): result=p.check(a.policy)
            elif a.command=="capture":
                with p.build(trust=a.trust) as s:
                    result=capture(s,a.duration,a.probe,a.trigger,a.threshold,a.edge,a.pre,a.post)
                    if a.csv and result["trace"]:export_csv(a.csv,result["trace"])
            elif a.command=="spectrum":
                with p.build(trust=a.trust) as s:
                    result={"signal":a.signal,"period_ps":ticks(a.period),"bins":spectrum(sample(s,a.signal,a.period,a.count),a.period)}
            elif a.command=="experiment":
                from .experiment import experiment
                result=experiment(p,json.loads(Path(a.definition).read_text()),trust=a.trust);exit_code=0 if result["passed"] else 1
            elif a.command=="plot":
                from .analysis import acquire,evaluate
                config=json.loads(Path(a.definition).read_text())
                if a.trace_file:
                    trace=json.loads(Path(a.trace_file).read_text())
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
            elif a.command=="run":
                if a.no_trace and a.csv:raise ValidationError("CSV requires tracing")
                if a.clock and (a.csv or a.sample_period):raise ValidationError("Clock stepping does not collect traces")
                with p.build(a.policy,trust=a.trust) as s:
                    if a.clock:
                        result=s.step(a.clock,a.edges,max_events=a.max_events,engine=a.engine)
                    else:
                        trace=s.run(a.duration,a.probe,max_events=a.max_events,sample_period=a.sample_period,
                                    trace=not a.no_trace,engine=a.engine,max_samples=a.max_samples)
                        if a.csv: export_csv(a.csv,trace)
                        result={"final":s.state(),"samples":len(trace),"trace":trace if not a.csv else None}
                        if a.csv:result["trace_path"]=str(Path(a.csv).resolve())
                    result["execution"]=s.last_run
                    if a.transactions:result["transactions"]=s.transactions();result["registers"]=s.registers()
        print(json.dumps({"schema":1,"ok":exit_code==0,"result":result},allow_nan=False)); return exit_code
    except (ValidationError,ValueError,OSError,KeyError,TypeError) as e:
        result={"schema":1,"ok":False,"error":str(e)}
        if hasattr(e,"details"):result["execution"]=e.details
        print(json.dumps(result)); return 2
