"""Native/host barrier equivalence, profiling and isolated cached C images."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from jem import Project,ValidationError
from jem.benchmark import mixed_project,mixed_benchmark
from jem.repro import state_digest

ROOT=Path(__file__).resolve().parents[1]

class HybridTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()
    def test_mixed_equivalence_all_observation_modes(self):
        p=mixed_project(self.root,n=6)
        with p.build(trust=True) as a,p.build(trust=True) as b:
            # Includes the C task's write at 1us and completion at 1.01us,
            # exactly coincident with a fabric edge; both see the new register.
            for d,kwargs in (("1009ns",{}),("1ns",{}),("10.7us",{"sample_period":"27ns"}),("10ns",{"trace":False})):
                ta=a.run(d,engine="hybrid",**kwargs);tb=b.run(d,engine="reference",**kwargs)
                self.assertEqual(ta,tb);self.assertEqual(a.state(),b.state())
                self.assertEqual(a.last_run["events"],b.last_run["events"])
                self.assertEqual(a.last_run["events"],a.last_run["native_events"]+a.last_run["host_events"])
                self.assertEqual(state_digest(a),state_digest(b))
                if a.time_ps==1010000:self.assertEqual(a.peek("latched"),1)
            self.assertGreater(a.last_run["native_events"],0)
            for clock in ("fast_a","fast_b","cpu_clk","model_clk"):
                self.assertEqual(a.step(clock,3,engine="hybrid"),b.step(clock,3,engine="reference"))
                self.assertEqual(a.last_run["events"],b.last_run["events"])
            self.assertEqual(a.transactions(),b.transactions())
    def test_barrier_limits_and_profiling(self):
        p=mixed_project(self.root,n=2)
        with p.build(trust=True) as a,p.build(trust=True) as b:
            for sim,engine in ((a,"hybrid"),(b,"reference")):
                with self.assertRaisesRegex(ValidationError,"Event limit"):sim.run("10us",trace=False,max_events=151,engine=engine)
            self.assertEqual(a.time_ps,b.time_ps);self.assertEqual(state_digest(a),state_digest(b))
            with self.assertRaisesRegex(ValidationError,"Trace limit"):a.run("10us",["c0"],max_samples=4,engine="hybrid")
            with self.assertRaisesRegex(ValidationError,"Trace limit"):b.run("10us",["c0"],max_samples=4,engine="reference")
            self.assertEqual(state_digest(a),state_digest(b))
        with p.build(trust=True) as s:
            s.run("2us",trace=False,profile_native=True,profile=True)
            profile=s.last_run["native_profile"];nodes={r["node"]:r for r in profile["nodes"]}
            self.assertEqual(nodes["c0"]["evaluations"],200)
            self.assertEqual(nodes["cpu"]["evaluations"],2)
            self.assertEqual(profile["domains"]["fast_a"]["evaluations"],400) # counter + latched register
            self.assertEqual(next(r for r in s.last_run["callback_profile"]["nodes"] if r["node"]=="cpu")["calls"],2)
            self.assertEqual(s.peek("c0"),200)
            s.step("fast_a",2,profile_native=True)
            self.assertEqual(next(r for r in s.last_run["native_profile"]["nodes"] if r["node"]=="c0")["evaluations"],2)
    def test_algebraic_host_safe_fallback(self):
        p=Project.load(ROOT/"examples/mixed")
        with p.build(trust=True) as s:
            with self.assertRaisesRegex(ValidationError,"Hybrid batching unavailable"):s.run("10ns",engine="hybrid")
            self.assertEqual(s.time_ps,0)
            s.run("30ns",trace=False)
            self.assertEqual(s.last_run["engine"],"reference")
    def test_callback_fault_boundary(self):
        py=self.root/"bad.py";py.write_text("def evaluate(a,b,time_ps,old,param):\n    if time_ps>=30000:raise RuntimeError('fault')\n    return a+old\n")
        p=Project.new(self.root/"p").add("clock","fast",period="2ns").add("clock","slow",period="10ns")
        p.add("counter","count",width=32).connect("fast.out","count.clk").add("real_constant","zero",value=0)
        p.import_source("python_state","bad",py).connect("slow.out","bad.clk").connect("zero.out","bad.a").connect("zero.out","bad.b").save()
        with p.build(trust=True) as a,p.build(trust=True) as b:
            for sim,engine in ((a,"hybrid"),(b,"reference")):
                with self.assertRaisesRegex(ValidationError,"fault"):sim.run("100ns",trace=False,engine=engine)
                self.assertEqual(sim.time_ps,30000)
                self.assertEqual(sim.last_run["termination"],"error")
            self.assertEqual(a.state(),b.state())
            self.assertEqual(a.last_run["events"],b.last_run["events"])
    def test_c_cache_transitive_headers_and_instances(self):
        c=self.root/"m.c"
        c.write_text('#include "outer.h"\n#include <stdint.h>\nstatic uint64_t counter;\nuint64_t jem_evaluate(uint64_t a,uint64_t b,uint64_t t,uint64_t o,uint64_t p){counter+=STEP;return counter;}\n')
        p=Project.new(self.root/"p").add("clock","clk",period="10ns").add("constant","zero",width=32,value=0)
        p.import_source("processor","m",c,width=32).connect("clk.out","m.clk").connect("zero.out","m.a").connect("zero.out","m.b").save()
        src=p.root/p.data["nodes"][-1]["params"]["source"];(src.parent/"outer.h").write_text('#include "inner.h"\n')
        header=src.parent/"inner.h";header.write_text("#define STEP 1\n")
        env={"JEM_CACHE_DIR":str(self.root/"cache"),"JEM_CACHE":"on"}
        with patch.dict(os.environ,env):
            with p.build(trust=True) as a,p.build(trust=True) as b:
                self.assertEqual(a.build_report["libraries"][-1]["cache"],"compiled")
                self.assertEqual(b.build_report["libraries"][-1]["cache"],"disk")
                a.step("clk",5);b.step("clk")
                self.assertEqual((a.peek("m"),b.peek("m")),(5,1))
            data=json.loads(subprocess.check_output([sys.executable,"-m","jem","--compact","run",str(p.root),"--trust","--duration","10ns","--no-trace"],cwd=ROOT))
            self.assertEqual(data["result"]["build"]["libraries"][-1]["cache"],"disk")
            header.write_text("#define STEP 7\n")
            with p.build(trust=True) as s:
                self.assertEqual(s.build_report["libraries"][-1]["cache"],"compiled")
                s.step("clk");self.assertEqual(s.peek("m"),7)
            for file in (self.root/"cache").glob("*.bin"):file.write_bytes(b"corrupt")
            with p.build(trust=True) as s:
                self.assertEqual(s.build_report["libraries"][-1]["cache"],"compiled")
                s.step("clk");self.assertEqual(s.peek("m"),7)
    def test_mixed_benchmark_smoke(self):
        r=mixed_benchmark(10,1)
        self.assertTrue(r["passed"]);self.assertEqual(len(r["results"]),8)
