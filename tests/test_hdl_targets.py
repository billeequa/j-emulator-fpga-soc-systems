"""Multi-driver HDL elaboration, signed arithmetic and pinned device budgets."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest
from jem import Project,ValidationError
from jem.targets import builtin_catalog,ram_tiles,dsp_tiles

class HDLTargets(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()
    def source(self,text,name="m.v"):
        path=self.root/name;path.write_text(text);return name
    def test_signed_parameterized_multi_output(self):
        p=Project.new(self.root).add("constant","a",width=8,value=0xfe).add("constant","b",width=8,value=3)
        v=self.source("""module m #(parameter integer W=4)(input signed [W-1:0] a,b, output signed [2*W-1:0] product,
                     output signed [W-1:0] shifted, output less, output [W-1:0] repeated);
                     wire signed [W-1:0] temp; assign temp=a[W-1:0];
                     assign product=a*b; assign shifted=a>>>1; assign less=a<b;
                     assign repeated={W{1'b1}}; endmodule""")
        p.add("verilog","h",source=v,parameters={"W":8}).connect("a.out","h.a").connect("b.out","h.b")
        with p.build() as s:self.assertEqual((s.peek("h.product"),s.peek("h.shifted"),s.peek("h.less"),s.peek("h.repeated")),(65530,255,1,255))
        self.assertEqual(p.interfaces()["h"]["parameters"]["W"],8)
        self.assertEqual(p.interfaces()["h"]["signed_ports"]["product"],True)
    def test_sequential_multi_reg_mixed_and_case(self):
        p=Project.new(self.root).add("clock","clk",period="10ns")
        for n,w,v in (("reset",1,1),("en",1,1),("data",8,0xfe),("sel",2,0)):
            p.add("constant",n,width=w,value=v)
        src=self.source("""module m(input clk,reset,en,input signed [7:0] data,input [1:0] sel,
             output reg signed [15:0] out, output reg [15:0] prev, output [7:0] lo);
             reg signed [15:0] delay; assign lo=out[7:0];
             always @(posedge clk) begin
               if(reset) begin out<=0;prev<=0;delay<=0;end
               else if(en) begin
                 prev<=out;delay<=data;
                 case(sel)
                 0: out<=data;
                 1,2: out<=delay+16'sd1;
                 default: out<=out+16'sd2;
                 endcase
                 if(sel==2) out<=16'd5;
               end
             end endmodule""")
        p.add("verilog_seq","h",source=src)
        for n in ("clk","reset","en","data","sel"):p.connect(n+".out","h."+n)
        with p.build() as s:
            s.step("clk");s.set("reset",0);s.step("clk");self.assertEqual((s.peek("h"),s.peek("h.prev"),s.peek("h.lo")),(65534,0,254))
            self.assertEqual(s.peek("h.delay"),65534)
            s.set("sel",1);s.step("clk");self.assertEqual((s.peek("h"),s.peek("h.prev")),(65535,65534))
            s.set("sel",2);s.step("clk");self.assertEqual(s.peek("h"),5)
            s.set("en",0);s.step("clk");self.assertEqual(s.peek("h"),5)
    def test_independent_hdl_clocks_and_crossing(self):
        p=Project.new(self.root).add("clock","a",period="10ns").add("clock","b",period="15ns")
        src=self.source("module m(input ca,cb,output reg [7:0] q,output reg [7:0] r); always @(posedge ca) q<=q+1; always @(posedge cb) r<=r+1; endmodule")
        p.add("verilog_seq","h",source=src).connect("a.out","h.ca").connect("b.out","h.cb")
        with p.build() as s:
            s.run("30ns",trace=False);self.assertEqual((s.peek("h.q"),s.peek("h.r")),(3,2))
        self.assertEqual(p.check()["resources"]["fpga0"]["clock_domains"],2)
    def test_hdl_reject_undriven_multiple_drivers_and_cycle(self):
        for body in ("wire x; assign q=x;", "assign q=a;assign q=~a;","wire x; assign x=q; assign q=x;"):
            p=Project.new(self.root).add("constant","a",width=1)
            src=self.source("module m(input a,output q); "+body+" endmodule")
            p.add("verilog","h",source=src).connect("a.out","h.a")
            with self.assertRaises(ValidationError):p.check()
    def test_target_shape_dsp_and_pinning_dry_run(self):
        targets=builtin_catalog();intel=targets["devices/cyclone-v-sx-c6.json"];amd=targets["devices/artix7-xc7a35t.json"]
        self.assertEqual(ram_tiles(300,30,intel)["blocks"],2)
        self.assertEqual(dsp_tiles(24,16,amd),1);self.assertEqual(dsp_tiles(24,16,intel),2)
        p=Project.new(self.root,"devices/cyclone-v-sx-c6.json").add("clock","clk")
        for name,w in (("a",30),("b",9),("c",9),("d",1)):p.add("constant",name,width=w)
        p.add("ram","ram",width=30,depth=300)
        for name in ("a","b","c","d","clk"):p.connect(name+".out","ram."+name)
        p.save();r=p.check("strict")
        self.assertEqual(r["resources"]["fpga0"]["ram_blocks"],2)
        self.assertEqual(r["resource_components"]["ram"]["ram_allocation"]["blocks"],2)
        report=p.retarget_report("fpga0","devices/artix7-xc7a35t.json")
        self.assertTrue(report["fits_estimated_budget"]);self.assertEqual(report["report"]["resources"]["fpga0"]["ram_blocks"],1)
        self.assertEqual(Project.load(p.root).data["devices"]["fpga0"]["target"],"devices/cyclone-v-sx-c6.json")
        before=p.path.read_bytes()
        cli=subprocess.run([sys.executable,"-m","jem","retarget",str(p.root),"fpga0","devices/artix7-xc7a35t.json","--dry-run"],capture_output=True,text=True,check=True)
        self.assertTrue(json.loads(cli.stdout)["result"]["fits_estimated_budget"])
        self.assertEqual(before,p.path.read_bytes())
