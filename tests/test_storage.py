from pathlib import Path
import json
import math
import tempfile
import unittest
from jem import Project, ValidationError
from jem.instrument import capture, sample, spectrum
from jem.webserver import Workspace

ROOT=Path(__file__).resolve().parents[1]
class TestStorage(unittest.TestCase):
    def test_fifo_and_ram(self):
        p=Project.load(ROOT/"examples/storage")
        self.assertEqual(p.check()["resources"]["fpga0"]["ram_bits"],64)
        with p.build() as s:
            self.assertEqual(s.peek("buffer.empty"),1)
            s.step("clk")
            self.assertEqual(s.peek("memory"),0)
            self.assertEqual(s.memory_word("memory",0),42)
            s.step("clk",4)
            self.assertEqual(s.peek("memory"),42)
            self.assertEqual(s.peek("buffer.full"),1)
            s.set("data",77);s.set("pop",1)
            s.step("clk")
            self.assertEqual(s.peek("buffer.out"),42)
            self.assertEqual(s.peek("buffer.level"),4)
            s.set("push",0);s.step("clk",4)
            self.assertEqual(s.peek("buffer.out"),77)
            self.assertEqual(s.peek("buffer.empty"),1)
            s.step("clk")
            self.assertEqual(s.peek("buffer.out"),77)
        p.data["devices"]["fpga0"]["resources"]["ram_bits"]=63
        with self.assertRaisesRegex(ValidationError,"ram_bits"):p.check("strict")

    def test_nested_and_cycle(self):
        with tempfile.TemporaryDirectory() as d:
            p=Project.load(ROOT/"examples/storage").clone(Path(d)/"copy")
            base=p.root/"components"
            outer={"schema":1,"nodes":[{"id":"inner","kind":"subsystem","params":{"source":"components/buffer.json"}}],"connections":[],"ports":{"inputs":{k:"inner."+k for k in ("data","push","pop","clk")},"outputs":{k:"inner."+k for k in ("out","empty","full","level")}}}
            (base/"outer.json").write_text(json.dumps(outer))
            p.edit("buffer",source="components/outer.json").save()
            with p.build() as s:
                s.step("clk",3)
                self.assertEqual(s.peek("buffer.level"),3)
            outer["nodes"][0]["params"]["source"]="components/outer.json"
            (base/"outer.json").write_text(json.dumps(outer))
            with self.assertRaisesRegex(ValidationError,"Recursive"):p.check()

    def test_irq_wait_ack_and_rearm(self):
        with tempfile.TemporaryDirectory() as d:
            p=Project.new(Path(d)/"irq")
            p.add_bus("bus").add("clock","clk",period="10ns").add("constant","irq",width=1,value=0)
            p.add("processor_mmio","cpu",source="src/processor/irq.c",bus="bus")
            p.connect("clk.out","cpu.clk").connect("irq.out","cpu.irq").save()
            (p.root/"src/processor/irq.c").write_text('''#include "jem.h"
void jem_task(const JemTaskInput *in,JemTaskOutput *out) {
  if(in->irq_pending){out->output++;out->operation=JEM_IRQ_ACK;}
  else {out->operation=JEM_WAIT;out->delay_ps=1000000;}
}''')
            with p.build(trust=True) as s:
                s.step("clk"); s.set("irq",1);s.step("clk")
                self.assertEqual(s.peek("cpu"),1)
                s.step("clk",3); self.assertEqual(s.peek("cpu"),1)
                s.set("irq",0);s.step("clk");s.set("irq",1);s.step("clk")
                self.assertEqual(s.peek("cpu"),2)

    def test_capture_and_fft(self):
        p=Project.load(ROOT/"examples/storage")
        with p.build() as s:
            r=capture(s,"100ns",["buffer.level"],"buffer.full",pre=2,post=1)
            self.assertEqual(r["trigger_time_ps"],40000)
            self.assertEqual(len(r["trace"]),4)
        with p.build() as s:
            self.assertEqual(sample(s,"clk","5ns",4),[0,0,1,0])
        bins=spectrum([math.sin(2*math.pi*3*i/32) for i in range(32)],"10ns")
        peak=max(bins,key=lambda b:b["amplitude"])
        self.assertAlmostEqual(peak["frequency_hz"],9375000)
        self.assertAlmostEqual(peak["amplitude"],1)

    def test_hdl_extension(self):
        with tempfile.TemporaryDirectory() as d:
            p=Project.new(Path(d)/"hdl")
            p.add("constant","a",value=3).add("constant","b",value=5)
            p.add("verilog","hdl",source="src/fpga/op.v")
            p.connect("a.out","hdl.a").connect("b.out","hdl.b").save()
            for expr,expect in (("a-b",254),("a<<b",96),("b",5),("~a",252)):
                (p.root/"src/fpga/op.v").write_text(f"module op(input [7:0] a,input [7:0] b,output [7:0] y); assign y={expr}; endmodule")
                with p.build() as s:self.assertEqual(s.peek("hdl"),expect)
    def test_browser_capture(self):
        w=Workspace(ROOT/"examples/storage")
        try:
            r=w.dispatch("capture",{"trigger":"buffer.full","duration":"100ns","pre":2,"post":0})
            self.assertEqual(r["trigger_time_ps"],40000)
        finally:w.close()
