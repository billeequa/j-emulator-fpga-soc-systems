"""Regression tests for the optimized path and the full-settle reference."""
from pathlib import Path
import tempfile
import unittest
from jem import Project, ValidationError
from jem.benchmark import benchmark

ROOT=Path(__file__).resolve().parents[1]

class ExecutionTests(unittest.TestCase):
    def test_native_reference_examples(self):
        for name,duration in (("digital","100ns"),("storage","100ns"),("extended","10us")):
            with self.subTest(example=name):
                p=Project.load(ROOT/"examples"/name)
                with p.build() as fast,p.build() as ref:
                    self.assertEqual(fast.run(duration,engine="native"),ref.run(duration,engine="reference"))
                    self.assertEqual(fast.last_run["events"],ref.last_run["events"])
                    self.assertEqual(fast.state(),ref.state())
                    self.assertEqual(fast.run(duration,sample_period="37ns",engine="native"),
                                     ref.run(duration,sample_period="37ns",engine="reference"))
                    self.assertEqual(fast.state(),ref.state())

    def test_dirty_storage_and_host_write(self):
        p=Project.load(ROOT/"examples/storage")
        with p.build() as a,p.build() as b:
            for name,value in (("data",1),("pop",1),("data",22),("push",0),("pop",0)):
                for s in (a,b):s.set(name,value)
                self.assertEqual(a.run("50ns",engine="native"),b.run("50ns",engine="reference"))
                self.assertEqual(a.state(),b.state())

    def test_fractional_clocks(self):
        with tempfile.TemporaryDirectory() as d:
            p=Project.new(Path(d)/"p").add("clock","a",frequency="3MHz").add("clock","b",period="1000/3ns")
            p.add("counter","ca",width=32).connect("a.out","ca.clk")
            p.add("counter","cb",width=32).connect("b.out","cb.clk")
            with p.build() as s:
                trace=s.run("1ms",["a","b","ca","cb"])
                rises=[r["time_ps"] for prev,r in zip(trace,trace[1:]) if not prev["a"] and r["a"]]
                self.assertEqual(rises,[k*1000000//3 for k in range(1,3001)])
                self.assertTrue(all(r["ca"]==r["cb"] and r["a"]==r["b"] for r in trace))
                self.assertEqual(s.last_run["engine"],"native")
                s.step("a",3);self.assertEqual(s.time_ps,3003*1000000//3)
            p.add("clock","c",period="10/3ps",first_edge="1ps")
            with p.build() as s:
                tr=s.run("20ps",["c"])
                self.assertEqual([r["time_ps"] for prev,r in zip(tr,tr[1:]) if not prev["c"] and r["c"]],
                                 [1+k*10//3 for k in range(6)])

    def test_sparse_final_and_limits(self):
        p=Project.load(ROOT/"examples/digital")
        with p.build() as s:
            self.assertEqual([r["time_ps"] for r in s.run("23ns",["clk"],sample_period="7ns")],
                             [0,7000,14000,21000,23000])
            self.assertEqual(s.run("10ns",trace=False),[])
            self.assertEqual(s.last_run["samples"],0)
            with self.assertRaisesRegex(ValidationError,"Event limit"):
                s.run("100ns",trace=False,max_events=2)
            self.assertEqual(s.last_run["events"],2)
            self.assertEqual(s.last_run["termination"],"limit")
            with self.assertRaisesRegex(ValidationError,"Trace limit"):
                s.run("1us",["clk"],max_samples=3)
            self.assertEqual(s.last_run["samples"],3)

    def test_host_fallback(self):
        for name in ("mixed","mmio"):
            with self.subTest(example=name):
                p=Project.load(ROOT/"examples"/name)
                with p.build(trust=True) as s:
                    with self.assertRaisesRegex(ValidationError,"Native batching unavailable"):
                        s.run("50ns",engine="native")
                    s.run("50ns",trace=False)
                    self.assertEqual(s.last_run["engine"],"reference" if name=="mixed" else "hybrid")
                    self.assertTrue(s.last_run["fallback_reasons"])

    def test_benchmark_smoke(self):
        report=benchmark(cycles=5,repeats=1)
        self.assertTrue(report["passed"])
        self.assertEqual(len(report["results"]),18)
