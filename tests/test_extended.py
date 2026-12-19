from pathlib import Path
import json
import math
import tempfile
import unittest
from jem import Project, ValidationError
from jem.cli import demo
from jem.webserver import Workspace, browser_safe, interfaces

class Extended(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)/"project"
    def tearDown(self):self.temp.cleanup()

    def test_bit_ranges_and_packing(self):
        p=Project.new(self.root).add("constant","bus",width="[15..0]",value="16'hABCD")
        p.add("not","invert",width="7:0").add("output_pin","port",width=8)
        p.connect("bus.out[15..12]","invert.a[7..4]").connect("bus.out[3:0]","invert.a[3:0]")
        p.connect("invert.out","port.a")
        with p.build() as s:
            self.assertEqual(s.peek("port"),0x52)
            self.assertEqual(s.peek("bus.out[11..8]"),0xB)
            self.assertEqual(s.run(0,["bus[0]"])[0]["bus[0]"],1)
        p.connect("bus.out[3:0]","invert.a[3:0]")
        with self.assertRaisesRegex(ValidationError,"Multiple writers"):p.check()
        p.data["connections"]=p.data["connections"][:1]
        with self.assertRaisesRegex(ValidationError,"Unconnected bits"):p.check()

    def test_wide_exact(self):
        p=Project.new(self.root).add("input_pin","wide",width=64,value="64'hFEDCBA9876543210")
        with p.build() as s:
            self.assertEqual(s.peek("wide"),0xFEDCBA9876543210)
            self.assertEqual(browser_safe(s.state())["values"]["wide"],str(0xFEDCBA9876543210))
            s.set("wide","0xffffffffffffffff")
            self.assertEqual(s.peek("wide[63]"),1)

    def test_hdl_general(self):
        p=Project.new(self.root).add("constant","l",width=4,value=10).add("constant","r",width=4,value=5).add("constant","en",width=1,value=1)
        p.add("verilog","logic",source="src/fpga/logic.v").connect("l.out","logic.left").connect("r.out","logic.right").connect("en.out","logic.flag").save()
        path=p.root/"src/fpga/logic.v"
        path.write_text("module m(input [3:0] left, right, input flag, output [11:0] result); assign result = {left[3:0], right[3:0]} + (flag ? 12'h100 : 12'h0); endmodule")
        with p.build() as s:
            self.assertEqual(s.peek("logic.result"),0x1A5)
            self.assertEqual(s.peek("logic.out"),0x1A5)
            s.set("en",0);self.assertEqual(s.peek("logic"),0xA5)
        self.assertEqual(interfaces(p.data["nodes"],p.root)["logic"]["widths"],{"result":12})

    def test_hdl_clock_and_boot(self):
        p=Project.new(self.root).add("clock","clk",period="10ns").add("power_reset","reset",release="30ns")
        p.add("constant","inc",width=8,value=3).add("verilog_seq","counter",source="src/fpga/count.v")
        p.connect("clk.out","counter.clock").connect("reset.out","counter.rst").connect("inc.out","counter.step").save()
        (p.root/"src/fpga/count.v").write_text("module m(input clock, rst, input [7:0] step, output reg [7:0] q); always @(posedge clock) q <= rst ? 8'd0 : q + step; endmodule")
        with p.build() as s:
            s.step("clk",2);self.assertEqual(s.peek("counter.q"),0)
            s.step("clk");self.assertEqual(s.peek("reset"),0);self.assertEqual(s.peek("counter.q"),3)

    def test_standard_ip(self):
        p=Project.new(self.root).add("clock","clk").add("constant","a",value=0xFE).add("constant","b",value=2).add("constant","sel",width=1,value=1)
        p.add("mux","mux").add("signed_less_than","cmp",input_width=8).add("sign_extend","extend",width=16,input_width=8)
        p.add("rom","rom",width=8,words=[8,9,10,11]).add("fir","filter",width=8,input_width=8,coefficients=[1,1],frac_bits=1)
        p.add("nco","phase",width=8).add("mac","mac",width=8).add("synchronizer","sync").add("shift_register","shift",width=4)
        p.add("pwm","pwm",input_width=8,cycles=4).add("edge_detect","edge").add("accumulator","acc",width=8)
        for src,dst in [("a.out","mux.a"),("b.out","mux.b"),("sel.out","mux.c"),("a.out","cmp.a"),("b.out","cmp.b"),("a.out","extend.a"),("b.out[1..0]","rom.a"),("a.out","filter.a"),("b.out","phase.a"),("b.out","mac.a"),("b.out","mac.b"),("sel.out","mac.c"),("sel.out","sync.a"),("sel.out","shift.a"),("b.out","pwm.a"),("sel.out","edge.a"),("b.out","acc.a")]:
            p.connect(src,dst)
        for block in ("filter","phase","mac","sync","shift","pwm","edge","acc"):p.connect("clk.out",block+".clk")
        with p.build() as s:
            self.assertEqual((s.peek("mux"),s.peek("cmp"),s.peek("extend"),s.peek("rom")),(2,1,0xFFFE,10))
            s.step("clk")
            self.assertEqual((s.peek("filter"),s.peek("phase"),s.peek("sync"),s.peek("edge"),s.peek("pwm")),(255,2,0,1,1))
            s.set("sel",0);s.step("clk")
            self.assertEqual((s.peek("filter"),s.peek("phase"),s.peek("sync"),s.peek("shift"),s.peek("acc"),s.peek("mac")),(254,4,1,2,4,4))
            s.step("clk");self.assertEqual(s.peek("pwm"),0)

    def test_target_pinning(self):
        p=Project.new(self.root).save()
        target=p.root/"targets"/"test.json"
        target.write_text(json.dumps({"schema":1,"name":"test target","ram_block_bits":64,"resources":{"io_pins":7,"clock_domains":1,"ram_blocks":2}}))
        p.retarget("fpga0","targets/test.json").add("input_pin","pins",width=8).save()
        self.assertEqual(p.check()["resources"]["fpga0"]["io_pins"],8)
        with self.assertRaisesRegex(ValidationError,"io_pins"):p.check("strict")
        target.write_text(json.dumps({"schema":1,"name":"changed","resources":{"io_pins":16}}))
        self.assertEqual(Project.load(self.root).data["devices"]["fpga0"]["resources"]["io_pins"],7)
        p.retarget("fpga0","targets/test.json");p.check("strict")

    def test_group_and_component_edit(self):
        p=demo(self.root).save()
        w=Workspace(self.root)
        try:
            d=w.dispatch("group",{"id":"logic","members":["transform","capture"],"revision":p.data["revision"]})
            with Project.load(self.root).build() as s:
                s.step("clk",4);self.assertEqual(s.peek("logic.capture_out"),0)
            self.assertEqual(Project.load(self.root).interfaces()["logic"]["widths"]["capture_out"],8)
            source="components/logic.json"
            r=w.dispatch("component_read",{"source":source})
            definition=r["definition"]
            definition["ports"]["outputs"]["extra"]="transform.out"
            w.dispatch("component_save",{"source":source,"hash":r["hash"],"revision":r["revision"],"definition":definition})
            with Project.load(self.root).build() as s:self.assertEqual(s.peek("logic.extra"),3)
            with self.assertRaisesRegex(ValidationError,"changed on disk"):
                w.dispatch("component_save",{"source":source,"hash":r["hash"],"revision":r["revision"],"definition":definition})
        finally:w.close()

    def test_ode_solvers(self):
        p=Project.new(self.root).add("clock","sample",period="10ms").add("real_constant","u",value=1).add("real_constant","rate",value=2)
        p.add("linear_state","exact",coefficient=-2,gain=2).add("python_ode","rk",source="src/environment/model.py")
        for block in ("exact","rk"):p.connect("sample.out",block+".clk").connect("u.out",block+".a")
        p.connect("rate.out","rk.b").save()
        (p.root/"src/environment/model.py").write_text("def evaluate(a,b,time_ps,old,param):\n    return b*(a-old)\n")
        with p.build(trust=True) as s:
            s.step("sample",50)
            self.assertAlmostEqual(s.peek("exact"),1-math.exp(-1),places=12)
            self.assertAlmostEqual(s.peek("rk"),1-math.exp(-1),places=8)

    def test_coupled_state_space(self):
        p=Project.new(self.root).add("clock","clk",period="10ms").add("real_constant","zero",value=0)
        p.add("state_space","oscillator",A=[[0,1],[-1,0]],B=[0,0],x0=[1,0])
        p.connect("clk.out","oscillator.clk").connect("zero.out","oscillator.a")
        with p.build() as s:
            s.step("clk",100)
            self.assertAlmostEqual(s.peek("oscillator.x0"),math.cos(1),places=8)
            self.assertAlmostEqual(s.peek("oscillator.x1"),-math.sin(1),places=8)

    def test_cpu_boot(self):
        p=Project.new(self.root).add_bus("io").add("clock","clk",period="10ns").add("power_reset","rst",release="25ns")
        p.add("processor_mmio","cpu",source="src/processor/task.c",bus="io").connect("clk.out","cpu.clk").connect("rst.out","cpu.reset").save()
        (p.root/"src/processor/task.c").write_text('#include "jem.h"\nvoid jem_task(const JemTaskInput *in,JemTaskOutput *out){out->output=in->first?9:10;}\n')
        with p.build(trust=True) as s:
            s.step("clk",2);self.assertEqual(s.peek("cpu"),0)
            s.run("5ns");self.assertEqual(s.peek("rst"),0);self.assertEqual(s.peek("cpu"),0)
            s.step("clk");self.assertEqual(s.peek("cpu"),9)
