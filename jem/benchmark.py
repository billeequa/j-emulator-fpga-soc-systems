"""Repeatable native/reference benchmarks with correctness checks."""
from pathlib import Path
from statistics import median
import platform
import tempfile
import time
import sys
from .accuracy import numerical_report
from .project import Project, ValidationError

def peak_rss_bytes():
    try:
        import resource
        rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return rss if sys.platform=="darwin" else rss*1024
    except (ImportError,AttributeError):return None
def benchmark(cycles=50000,repeats=3):
    if type(cycles)!=int or not 1<=cycles<=200000 or type(repeats)!=int or not 1<=repeats<=10:
        raise ValidationError("cycles must be 1..200000, repeats 1..10")
    rows=[]
    with tempfile.TemporaryDirectory(prefix="jem-bench-") as d:
        for n in (1,64,256):
            p=Project.new(Path(d)/"p").add("clock","clk",period="10ns")
            for i in range(n):p.add("counter",f"c{i}",width=32).connect("clk.out",f"c{i}.clk")
            for mode in ("reference","native"):
                for observation in ("none","one_probe","sparse"):
                    times=[];builds=[];correct=True
                    for _ in range(repeats):
                        t=time.perf_counter()
                        with p.build() as sim:
                            builds.append(time.perf_counter()-t)
                            options={"trace":False} if observation=="none" else {"probes":["c0"]}
                            if observation=="sparse":options["sample_period"]="100ns"
                            t=time.perf_counter()
                            trace=sim.run(cycles*10000,max_events=cycles*2+1,max_samples=cycles*2+1,engine=mode,**options)
                            times.append(time.perf_counter()-t)
                            correct &= sim.time_ps==cycles*10000 and all(sim.peek(f"c{i}")==cycles for i in range(n))
                            correct &= all(r["c0"]==r["time_ps"]//10000 for r in trace)
                    wall=median(times)
                    rows.append({"counters":n,"engine":mode,"observation":observation,"cycles":cycles,
                        "median_seconds":wall,"cycles_per_second":cycles/wall,"events_per_second":(cycles*2-1)/wall,
                        "median_build_seconds":median(builds),
                        "samples":len(trace),"correct":bool(correct)})
        # Actual host/Python callback workload, not just the reference coordinator.
        p=Project.new(Path(d)/"python").add("clock","clk",period="10ns")
        p.add("real_constant","a",value=0).add("real_constant","b",value=0)
        p.add("python_state","py",source="src/environment/counter.py",width=32)
        p.connect("a.out","py.a").connect("b.out","py.b").connect("clk.out","py.clk").save()
        (p.root/"src/environment/counter.py").write_text("def evaluate(a,b,time_ps,old,param):\n    return old+1\n")
        times=[];builds=[];correct=True
        for _ in range(repeats):
            t=time.perf_counter()
            with p.build(trust=True) as sim:
                builds.append(time.perf_counter()-t);t=time.perf_counter()
                sim.run(cycles*10000,trace=False,max_events=cycles*2+1)
                times.append(time.perf_counter()-t)
                correct &= sim.peek("py")==cycles and sim.last_run["engine"]=="hybrid"
        wall=median(times)
        python_case={"model":"one clocked Python callback","cycles":cycles,"median_seconds":wall,
                     "cycles_per_second":cycles/wall,"events_per_second":(cycles*2-1)/wall,
                     "median_build_seconds":median(builds),"correct":bool(correct)}
    accuracy=numerical_report()
    return {"passed":all(r["correct"] for r in rows) and python_case["correct"] and accuracy["passed"],"host":platform.platform(),
            "python":platform.python_version(),"repeats":repeats,"clock_period_ps":10000,
            "counter_width":32,"peak_process_rss_bytes":peak_rss_bytes(),"results":rows,
            "python_callback":python_case,"accuracy":accuracy}


def mixed_project(root,n=64,fast_host=False):
    """Two independently clocked devices, a timed C task and Python dynamics."""
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    p=Project.new(root/"project").add_device("fpga1","unconstrained")
    p.add("clock","fast_a",period="10ns").add("clock","fast_b",period="37/3ns")
    p.add("clock","cpu_clk",period="10ns" if fast_host else "1us")
    p.add("clock","model_clk",period="17ns" if fast_host else "1.3us")
    p.add_bus("io","10ns").add("mmio_register","cfg",width=32).map_register("io",0,"cfg")
    p.add("register","latched",width=32).connect("cfg.out","latched.a").connect("fast_a.out","latched.clk")
    for i in range(n):
        p.add("counter",f"c{i}",width=32,device="fpga0" if i%2==0 else "fpga1")
        p.connect(("fast_a" if i%2==0 else "fast_b")+".out",f"c{i}.clk")
    c=root/"task.c"
    c.write_text('#include "jem.h"\nvoid jem_task(const JemTaskInput *in,JemTaskOutput *out){out->state=in->state+1;out->operation=JEM_WRITE;out->value=(uint32_t)out->state;out->output=out->state;}\n')
    py=root/"model.py"
    py.write_text("def evaluate(a,b,time_ps,old,param):\n    return .99*old + a\n")
    p.import_source("processor_mmio","cpu",c,bus="io",checkpoint="stateless",width=32).connect("cpu_clk.out","cpu.clk")
    p.add("real_constant","drive",value=.25).add("real_constant","zero",value=0)
    p.import_source("python_state","model",py,checkpoint="stateless")
    p.connect("drive.out","model.a").connect("zero.out","model.b").connect("model_clk.out","model.clk")
    return p.save()

def mixed_benchmark(cycles=50000,repeats=3):
    """Compare identical mixed-domain runs, including sparse observations."""
    if type(cycles)!=int or not 1<=cycles<=200000 or type(repeats)!=int or not 1<=repeats<=10:
        raise ValidationError("cycles must be 1..200000, repeats 1..10")
    from .repro import state_digest,digest
    rows=[]
    with tempfile.TemporaryDirectory(prefix="jem-mixed-bench-") as d:
        for fast in (False,True):
            p=mixed_project(Path(d)/str(fast),fast_host=fast)
            for observation in ("none","sparse"):
                baseline=None
                for engine in ("reference","hybrid"):
                    times=[];builds=[];consistent=True;reports=[];hashes=[]
                    for _ in range(repeats):
                        with p.build(trust=True) as sim:
                            builds.append(sim.build_report["wall_seconds"])
                            kwargs={"trace":False} if observation=="none" else {"probes":["c0","c1","latched","model","cpu"],"sample_period":"100ns"}
                            trace=sim.run(cycles*10000,engine=engine,max_events=cycles*8+10,max_samples=cycles+1,**kwargs)
                            rep=sim.last_run;times.append(rep["wall_seconds"])
                            hashes.append((state_digest(sim),digest(trace),rep["events"]))
                            consistent &= sim.peek("c0")==cycles and sim.time_ps==cycles*10000
                            reports.append(rep)
                    if baseline is None:baseline=hashes[0]
                    consistent &= all(h==baseline for h in hashes)
                    wall=median(times);last=reports[-1]
                    rows.append({"workload":"comparable_host_rates" if fast else "slow_host","engine":engine,"observation":observation,
                                 "cycles":cycles,"events":last["events"],"native_events":last["native_events"],"host_events":last["host_events"],
                                 "samples":last["samples"],"median_seconds":wall,"events_per_second":last["events"]/wall,
                                 "median_build_seconds":median(builds),"state_sha256":hashes[0][0],"trace_sha256":hashes[0][1],"correct":bool(consistent)})
    speedups=[]
    for a,b in zip(rows[::2],rows[1::2]):
        speedups.append({"workload":a["workload"],"observation":a["observation"],"hybrid_over_reference":a["median_seconds"]/b["median_seconds"]})
    return {"passed":all(r["correct"] for r in rows),"results":rows,"speedups":speedups,"host":platform.platform(),
            "python":platform.python_version(),"cycles":cycles,"repeats":repeats,"peak_process_rss_bytes":peak_rss_bytes(),
            "model":"64 counters across two FPGA devices, C MMIO writes, clocked Python recurrence; exact final native/task/bus and trace hash comparison"}
