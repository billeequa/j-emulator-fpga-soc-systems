"""Small, deterministic regressions for simulation and analysis boundaries."""
import hashlib
import json
import os
from pathlib import Path
import py_compile
import sys
import tempfile
import unittest
from unittest.mock import patch

from jem import Project, ValidationError
from jem.agent_edit import apply
from jem.analysis import evaluate
from jem.repro import read, replay
from jem.webserver import Workspace


class SimulationBoundaryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_boolean_concatenation(self):
        (self.root / "m.v").write_text("""
            module m(input [7:0] a,b, output [63:0] hi,mid,lo,rep);
              assign hi = {a==b, 63'b0};
              assign mid = {31'b0, a&&b, 32'b0};
              assign lo = {32'b0, a==b, 31'b0};
              assign rep = {64{a==b}};
            endmodule
        """)
        p = Project.new(self.root).add("constant", "a", width=8, value=1)
        p.add("constant", "b", width=8, value=1).add("verilog", "m", source="m.v")
        p.connect("a.out", "m.a").connect("b.out", "m.b")
        with p.build("strict") as sim:
            for b in (1, 2, 0):
                with self.subTest(b=b):
                    sim.set("b", b)
                    self.assertEqual(tuple(sim.peek("m."+k) for k in ("hi","mid","lo","rep")),
                                     ((b == 1) << 63, bool(b) << 32, (b == 1) << 31,
                                      (2**64 - 1) if b == 1 else 0))

    def test_synchronous_reset_waits_for_read_clock(self):
        for block in ("dual_port_ram", "dual_clock_fifo"):
            p = Project.new(self.root)
            p.add("clock", "a", period="10ns").add("clock", "b", period="25ns")
            for name, width, value in (("data",8,0xAB), ("addr",2,0), ("one",1,1),
                                       ("zero",1,0), ("rst",1,0)):
                p.add("constant", name, width=width, value=value)
            p.add(block, "dut", width=8, depth=4)
            drives = {"clk":"a", "clk2":"b", "reset":"rst", "a":"data"}
            if block == "dual_port_ram":
                drives.update(b="addr", c="one", d="data", e="addr", f="zero")
                port, width, expected, read_time = "dut.q", 8, 0xAB, 25
            else:
                drives.update(valid="one", out_ready="zero")
                port, width, expected, read_time = "dut.valid", 1, 1, 50
            for pin, signal in drives.items():
                p.connect(signal + ".out", "dut." + pin)
            p.add("register", "watch", width=width)
            p.connect(port, "watch.a").connect("b.out", "watch.clk")
            for engine in ("native", "reference"):
                with self.subTest(block=block, engine=engine), p.build("strict") as sim:
                    sim.run(f"{read_time + 1}ns", engine=engine, trace=False)
                    self.assertEqual(sim.peek(port), expected)
                    sim.set("rst", 1)
                    sim.run("10ns", engine=engine, trace=False)
                    held = sim.peek(port)
                    sim.run("14ns", engine=engine, trace=False)
                    self.assertEqual((held, sim.peek("watch"), sim.peek(port)),
                                     (expected, expected, 0))
                    sim.set("one", 0)
                    sim.set("rst", 0)
                    sim.run("75ns", engine=engine, trace=False)
                    self.assertEqual(sim.peek(port), 0xAB if block == "dual_port_ram" else 0)

    def test_read_edge_does_not_reset_fifo_writer(self):
        p = Project.new(self.root).add("clock", "w", period="10ns").add("clock", "r", period="25ns")
        for name, v in (("x",1), ("valid",1), ("sink",0), ("reset",0)):
            p.add("constant", name, width=1, value=v)
        p.add("dual_clock_fifo", "fifo", width=1, depth=2)
        for pin, name in (("clk","w"), ("clk2","r"), ("a","x"), ("valid","valid"),
                          ("out_ready","sink"), ("reset","reset")):
            p.connect(name+".out", "fifo."+pin)
        with p.build("strict") as s:
            s.run("21ns", trace=False)
            self.assertEqual(s.peek("fifo.ready"), 0)
            s.set("reset", 1)
            s.run("4ns", trace=False)
            self.assertEqual(s.peek("fifo.ready"), 0)
            s.run("5ns", trace=False)
            self.assertEqual(s.peek("fifo.ready"), 1)

    def test_same_size_python_edit(self):
        p = Project.new(self.root).add("clock", "clk").add("real_constant", "z")
        p.add("python_state", "model", source="model.py", checkpoint="stateless")
        p.connect("clk.out","model.clk").connect("z.out","model.a").connect("z.out","model.b")
        path = self.root / "model.py"
        def edit(step):
            path.write_text(f"def evaluate(a,b,t,old,p): return old + {step}\n")
            os.utime(path, (1700000000, 1700000000))

        with patch.object(sys, "pycache_prefix", str(self.root / "cache")):
            edit(1)
            py_compile.compile(str(path), doraise=True,
                               invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP)
            edit(2)
            with p.build(trust=True) as warm:
                self.assertEqual(warm.identity["project"]["authored_files"]["model.py"],
                                 hashlib.sha256(path.read_bytes()).hexdigest())
                warm.step("clk")
                warm.save_checkpoint(self.root/"checkpoint.json")
                warm.step("clk")
                actual = warm.peek("model")
        with patch.object(sys, "pycache_prefix", str(self.root / "fresh")):
            with p.build(trust=True) as cold, p.build(trust=True) as resumed:
                cold.step("clk", 2)
                resumed.restore_checkpoint(self.root/"checkpoint.json")
                resumed.step("clk")
                self.assertEqual((actual, cold.peek("model"), resumed.peek("model")), (4,4,4))

    def nested_waveform(self):
        p = Project.new(self.root).add("subsystem", "unit", source="components/u.json").save()
        (self.root/"data").mkdir()
        csv = self.root/"data/stimulus.csv"
        csv.write_text("time_ps,value\n0,0\n1000,1\n2000,2\n")
        definition = {"schema":1, "connections":[], "ports":{"inputs":{}, "outputs":{"out":"x.out"}},
                      "nodes":[{"id":"x", "kind":"waveform", "params":{"source":"data/stimulus.csv"}}]}
        (self.root/"components/u.json").write_text(json.dumps(definition))
        return p, csv

    def test_clone_and_staging_include_nested_input(self):
        p, csv = self.nested_waveform()
        with tempfile.TemporaryDirectory() as dest:
            with self.subTest(operation="clone"):
                q = p.clone(Path(dest)/"copy")
                q.check("strict")
                self.assertEqual((q.root/"data/stimulus.csv").read_bytes(), csv.read_bytes())
            with self.subTest(operation="stage"):
                op = {"op":"attach", "source":str(csv), "destination":"src/note.csv"}
                r = apply(p.root, {"operations":[op]}, dry_run=True)
                self.assertTrue(r["validation"]["valid"])
                self.assertFalse((p.root/"src/note.csv").exists())

    def test_checkpoint_pins_nested_input(self):
        p, csv = self.nested_waveform()
        ckpt, record = self.root/"runs/c.json", self.root/"runs/r.json"
        with p.build() as s:
            s.run("500ps")
            s.save_checkpoint(ckpt)
            s.run("1ns")
            self.assertEqual(s.peek("unit.out"), 1)
        with p.build(record=True) as s:
            s.run("500ps")
            s.save_record(record)
        csv.write_text("time_ps,value\n0,0\n1000,5\n2000,6\n")
        with p.build() as s:
            with self.assertRaisesRegex(ValidationError, "identity mismatch"):
                s.restore_checkpoint(ckpt)
            self.assertEqual(s.time_ps, 0)
        with self.assertRaisesRegex(ValidationError, "identity mismatch"):
            replay(p, read(record, "record"))

    def test_spi_decoder_matches_spi_master(self):
        for mode in range(4):
            p = Project.new(self.root).add("clock","clk",period="10ns")
            for name,w,x in (("tx",8,0xA6), ("rx",8,0x53), ("send",1,1), ("hold",1,0)):
                p.add("constant",name,width=w,value=x)
            p.add("spi_master","m",width=8,mode=mode,half_period_cycles=2)
            p.add("spi_slave","s",width=8,mode=mode)
            for source,pin in (("tx.out","m.a"), ("rx.out","s.a"), ("send.out","m.valid"),
                               ("hold.out","m.out_ready"), ("hold.out","s.out_ready"),
                               ("clk.out","m.clk"), ("clk.out","s.clk"), ("m.sclk","s.sclk"),
                               ("m.cs_n","s.cs_n"), ("m.mosi","s.b"), ("s.miso","m.b")):
                p.connect(source,pin)
            pins = {"d":"m.mosi", "c":"m.sclk", "s":"m.cs_n"}
            cfg = dict(mode="spi", spi_mode=mode, bindings=pins, expression="d", clock="c", select="s")
            with self.subTest(mode=mode), p.build("strict") as s:
                rows = s.run("370ns", list(pins.values()))
                self.assertEqual((s.peek("s"), s.peek("m")), (0xA6, 0x53))
                r = evaluate(cfg, rows)["protocol"]
                self.assertEqual((r["total_words"], r["partial_words"], r["ambiguous_words"]),
                                 (1, 0, mode & 1))
                self.assertEqual(r["words"][0]["value"], 0xA6)
                # Removing the last full clock period must still yield a partial word.
                cut = [row for row in rows if row["time_ps"] < 290000]
                cut.append({**cut[-1], "time_ps":290000, "m.cs_n":1})
                r = evaluate(cfg, cut)["protocol"]
                self.assertEqual((r["total_words"], r["partial_words"]), (0, 1))

    def test_invalid_acquisitions_keep_session_time(self):
        p = Project.new(self.root).add("clock","clk",period="4ns").add("counter","n",width=8)
        p.connect("clk.out","n.clk").save()
        cfg = {"bindings":{"x":"n"}, "measurements":[{"id":"m","metric":"rms","expression":"x"}]}
        for action, args in (("spectrum",{"count":7, "period":"10ns", "signal":"n"}),
                             ("measure",{"duration":"100001ps", "sample_period":"1ps",
                                         "max_events":200000, "definition":cfg})):
            with self.subTest(action=action):
                w = Workspace(p.root)
                self.addCleanup(w.close)
                w.dispatch("run", {"duration":"10ns","probes":["n"]})
                with self.assertRaises(ValidationError):
                    w.dispatch(action, args)
                self.assertEqual(w.sim.time_ps, 10000)


if __name__ == "__main__":
    unittest.main()
