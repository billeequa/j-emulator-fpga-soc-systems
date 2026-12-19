"""Numerical checks against analytic and independently calculated results."""
from pathlib import Path
import math
import tempfile
import unittest
from jem import Project, ValidationError
from jem.accuracy import numerical_report,verify
from jem.project import ticks

class AccuracyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)/"p"
    def tearDown(self):self.tmp.cleanup()

    def test_analytic_regression(self):
        r=numerical_report()
        self.assertTrue(r["passed"],r)

    def test_spec_a10(self):
        p=Project.new(self.root).add("clock","clk",period="10us").add("real_constant","u",value=1)
        p.add("linear_state","exact",coefficient=-1000,gain=1000)
        p.add("state_space","rk4",A=[[-1000]],B=[1000],x0=[0])
        for k in ("exact","rk4"):
            p.connect("clk.out",k+".clk").connect("u.out",k+".a")
        with p.build() as s:
            s.run("1ms",trace=False)
            expected=1-math.exp(-1)
            self.assertLess(abs(s.peek("exact")-expected),1e-9)
            self.assertLess(abs(s.peek("rk4")-expected),1e-8)

    def test_held_input_and_step_bound(self):
        p=Project.new(self.root).add("clock","clk",period="1s").add("real_constant","u",value=1)
        p.add("linear_state","x",coefficient=0,gain=1,max_step="1s")
        p.connect("clk.out","x.clk").connect("u.out","x.a")
        for engine in ("native","reference"):
            with p.build() as s:
                s.run("500ms",trace=False,engine=engine);s.set("u",2)
                s.step("clk",engine=engine);self.assertEqual(s.peek("x"),1)
                s.step("clk",engine=engine);self.assertEqual(s.peek("x"),3)
                s.set("u",4);s.step("clk",engine=engine);self.assertEqual(s.peek("x"),7)
        p.edit("x",max_step="999ms")
        with self.assertRaisesRegex(ValidationError,"max_step"):p.check()

    def test_fractional_actual_elapsed_euler(self):
        p=Project.new(self.root).add("clock","clk",period="10/3ps").add("real_constant","u",value=1e12)
        p.add("integrator","x").connect("clk.out","x.clk").connect("u.out","x.a")
        with p.build() as s:
            for k in range(1,101):
                s.step("clk")
                self.assertAlmostEqual(s.peek("x"),k*10//3,places=10)

    def test_unobserved_nonfinite_stops_at_first_event(self):
        p=Project.new(self.root).add("clock","clk",period="1ms").add("real_constant","u",value=1)
        p.add("linear_state","x",coefficient=1e8,gain=1)
        p.connect("clk.out","x.clk").connect("u.out","x.a")
        for engine in ("native","reference"):
            with p.build() as s:
                with self.assertRaisesRegex(ValidationError,"(?i)non.?finite"):
                    s.run("10ms",trace=False,engine=engine)
                self.assertEqual(s.time_ps,1000000000)
                self.assertEqual(s.last_run["termination"],"error")

    def test_exact_time_parser(self):
        self.assertEqual(ticks("18446744073709551614ps"),18446744073709551614)
        with self.assertRaises(ValidationError):ticks("1000000000000000000.00000000000000000001ps")

    def test_scalar_imported_rk4_and_invalid_stage(self):
        p=Project.new(self.root).add("clock","clk",period="10ms").add("real_constant","a",value=0)
        p.add("c_ode","x",source="src/environment/model.c").connect("clk.out","x.clk")
        p.connect("a.out","x.a").connect("a.out","x.b").save()
        path=p.root/"src/environment/model.c"
        path.write_text("""#include "jem.h"
double jem_evaluate_real(double a,double b,uint64_t t,double x,double p){
    return t*1e-12;
}
""")
        with p.build(trust=True) as a,p.build(trust=True) as b:
            self.assertEqual(a.run("1s",["x"],engine="native"),b.run("1s",["x"],engine="reference"))
            self.assertAlmostEqual(a.peek("x"),.5,places=14)
        path.write_text("""#include "jem.h"
#include <math.h>
double jem_evaluate_real(double a,double b,uint64_t t,double x,double p){
    return t==5000000000ULL ? NAN : 1;
}
""")
        with p.build(trust=True) as s:
            with self.assertRaisesRegex(ValidationError,"nonfinite"):s.run("20ms",trace=False)
            self.assertEqual(s.time_ps,10000000000)

    def test_adc_quantization_boundaries(self):
        p=Project.new(self.root).add("real_constant","x",value=0)
        p.add("adc","adc",width=8,scale=1).connect("x.out","adc.a")
        with p.build() as s:
            for x,expected in ((-10,0),(math.nextafter(.5,0),0),(.5,1),
                               (math.nextafter(.5,1),1),(254.49,254),(254.5,255),(1e100,255)):
                s.set("x",x);self.assertEqual(s.peek("adc"),expected)

    def test_integer_fir_reference(self):
        p=Project.new(self.root).add("clock","clk",period="10ns").add("constant","a",width=8,value=0)
        coeffs=[3,-2,5];p.add("fir","f",width=8,input_width=8,coefficients=coeffs,frac_bits=2)
        p.connect("a.out","f.a").connect("clk.out","f.clk")
        history=[0,0,0]
        with p.build() as s:
            for a in [127,-128,-1,63,-79,100,0,33]:
                history=[a]+history[:2];s.set("a",a&255);s.step("clk")
                expected=(sum(c*x for c,x in zip(coeffs,history))//4)&255
                self.assertEqual(s.peek("f"),expected)

    def test_external_reference(self):
        p=Project.new(self.root).add("real_constant","r",value=1.01)
        p.add("constant","wide",width=64,value="0xffffffffffffffff")
        ref={"schema":1,"tolerance":{"atol":.02,"rtol":0},"samples":[
            {"time_ps":0,"values":{"r":1,"wide":"18446744073709551615"}},
            {"time":"10ns","values":{"r":{"value":1,"atol":.001},"wide[63]":1}}]}
        result=verify(p,ref)
        self.assertFalse(result["passed"]);self.assertEqual(result["failed"],1)
        self.assertEqual(result["failures"][0]["signal"],"r")
        ref["samples"][1]["values"]["r"]["atol"]=.02
        self.assertTrue(verify(p,ref)["passed"])
