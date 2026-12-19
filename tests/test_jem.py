from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest
from jem import Project, ValidationError
from jem.cli import demo

ROOT=Path(__file__).resolve().parents[1]
class TestJem(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)/"project.json"
    def tearDown(self): self.temp.cleanup()
    def test_counter_demo_save_reload(self):
        demo(self.path).save()
        p=Project.load(self.path)
        with p.build() as s:
            self.assertEqual(s.step("clk",4)["values"]["count"],4)
            self.assertEqual(s.peek("capture"),0)
            s.set("mask",0)
            self.assertEqual(s.step("clk")["values"]["capture"],4)
    def test_coincident_swap(self):
        for ids in [("a","b"),("b","a")]:
            p=Project.new(self.path).add("clock","clk",period="10ns")
            for id in ids:p.add("register",id,initial={"a":3,"b":9}[id]).connect("clk.out",id+".clk")
            p.connect("b.out","a.a").connect("a.out","b.a")
            with p.build() as s:
                s.step("clk")
                self.assertEqual((s.peek("a"),s.peek("b")),(9,3))
                s.step("clk")
                self.assertEqual((s.peek("a"),s.peek("b")),(3,9))
    def test_two_clocks(self):
        p=Project.new(self.path).add_device("fpga1","medium")
        p.add("clock","a",period="10ns").add("clock","b",period="8ns")
        p.add("counter","x").add("counter","y",device="fpga1")
        p.connect("a.out","x.clk").connect("b.out","y.clk")
        with p.build() as s:
            s.run("40ns")
            self.assertEqual((s.peek("x"),s.peek("y")),(4,5))
    def test_wrapping(self):
        p=Project.new(self.path).add("clock","clk",period="10ns").add("counter","c",width=2)
        p.connect("clk.out","c.clk")
        with p.build() as s:
            s.step("clk",5);self.assertEqual(s.peek("c"),1)
    def test_validation(self):
        p=Project.new(self.path).add("constant","x",width=7).add("not","y").connect("x.out","y.a")
        with self.assertRaisesRegex(ValidationError,"Width mismatch"):p.check()
        q=Project.new(self.path).add("not","a").add("not","b").connect("a.out","b.a").connect("b.out","a.a")
        with self.assertRaisesRegex(ValidationError,"Combinational cycle"):q.check()
        q=Project.new(self.path).add("real_constant","a").add("not","b").connect("a.out","b.a")
        with self.assertRaisesRegex(ValidationError,"Type mismatch"):q.check()
    def test_crossing(self):
        p=Project.new(self.path).add("clock","a").add("clock","b",period="8ns")
        p.add("counter","x").add("register","y").connect("a.out","x.clk").connect("b.out","y.clk").connect("x.out","y.a")
        with self.assertRaisesRegex(ValidationError,"clock domains"):p.check()
        p.edit("y",allow_async=True)
        self.assertTrue(p.check()["warnings"])
    def test_resource_and_pinning(self):
        p=demo(self.path,"small")
        p.data["devices"]["fpga0"]["resources"]["logic"]=1
        self.assertTrue(p.check("advisory")["warnings"])
        with self.assertRaisesRegex(ValidationError,"exceeds"):p.check("strict")
        p.save(); self.assertEqual(Project.load(self.path).data["devices"]["fpga0"]["resources"]["logic"],1)
        p.retarget("fpga0","large");self.assertFalse(p.check("strict")["warnings"])
    def test_mixed_imports(self):
        p=Project.load(ROOT/"examples/mixed.json")
        with self.assertRaisesRegex(ValidationError,"trust"):p.build()
        with p.build(trust=True) as s:
            result=s.step("fabric_clk",10)
            self.assertEqual(result["values"]["logic"],9)
            self.assertEqual(result["values"]["external"],10)
            self.assertEqual(result["values"]["config"],5)
    def test_untrusted_preview_and_bad_verilog(self):
        (self.path.parent/"bad.py").write_text("raise RuntimeError('executed')")
        p=Project.new(self.path).add("constant","a").add("python","p",source="bad.py")
        p.connect("a.out","p.a").connect("a.out","p.b")
        p.check() # declaration validation must never import this module
        (self.path.parent/"bad.v").write_text("module bad; initial $display(1); endmodule")
        q=Project.new(self.path).add("verilog","v",source="bad.v")
        with self.assertRaisesRegex(ValidationError,"unsupported Verilog"):q.check()
    def test_physical(self):
        with Project.load(ROOT/"examples/physical.json").build() as s:
            s.step("sample",4);self.assertAlmostEqual(s.peek("state"),4);self.assertEqual(s.peek("digitized"),8)
    def test_imported_real_state(self):
        with Project.load(ROOT/"examples/dynamics.json").build(trust=True) as s:
            s.step("sample",1000)
            self.assertAlmostEqual(s.peek("state"),1-.999**1000,places=12)
    def test_native_real_state(self):
        (self.path.parent/"model.c").write_text("#include <stdint.h>\ndouble jem_evaluate_real(double a,double b,uint64_t t,double old,double p) { return old + p*(a-b*old); }\n")
        p=Project.new(self.path).add("clock","clk",period="1ms").add("real_constant","a",value=1).add("real_constant","b",value=1)
        p.add("c_state","state",source="model.c",param=.001)
        p.connect("a.out","state.a").connect("b.out","state.b").connect("clk.out","state.clk")
        with p.build(trust=True) as s:
            s.step("clk",1000)
            self.assertAlmostEqual(s.peek("state"),1-.999**1000,places=12)
    def test_cli_json_and_csv(self):
        def cli(*args):
            return subprocess.run([sys.executable,"-m","jem",*map(str,args)],cwd=ROOT,capture_output=True,text=True,check=True)
        cli("new",self.path,"--demo")
        data=json.loads(cli("run",self.path,"--duration","40ns","--probe","count","--csv",self.path.parent/"out.csv").stdout)
        self.assertEqual(data["result"]["final"]["values"]["count"],4)
        self.assertIn("time_ps,count",(self.path.parent/"out.csv").read_text())
    def test_exact_time_limit(self):
        p=demo(self.path)
        with p.build() as s:
            s.run("9ns");self.assertEqual(s.peek("count"),0)
            s.run("1ns");self.assertEqual(s.peek("count"),1)
            s.run("5ns");self.assertEqual(s.peek("clk"),0)

if __name__=="__main__": unittest.main()
