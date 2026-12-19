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
                correct &= sim.peek("py")==cycles and sim.last_run["engine"]=="reference"
        wall=median(times)
        python_case={"model":"one clocked Python callback","cycles":cycles,"median_seconds":wall,
                     "cycles_per_second":cycles/wall,"events_per_second":(cycles*2-1)/wall,
                     "median_build_seconds":median(builds),"correct":bool(correct)}
    accuracy=numerical_report()
    return {"passed":all(r["correct"] for r in rows) and python_case["correct"] and accuracy["passed"],"host":platform.platform(),
            "python":platform.python_version(),"repeats":repeats,"clock_period_ps":10000,
            "counter_width":32,"peak_process_rss_bytes":peak_rss_bytes(),"results":rows,
            "python_callback":python_case,"accuracy":accuracy}
