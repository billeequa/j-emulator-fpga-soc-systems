"""Independent exact/rational fixed-point tests, including wide intermediates."""
from fractions import Fraction
from pathlib import Path
import itertools
import random
import tempfile
import unittest
from jem import Project,ValidationError
from jem.fixed import encode,decode

def fmt(w=16,f=12,s=True):return dict(width=w,fraction=f,signed=s)

def source(p,name,f):
    p.add("constant",name+"_raw",width=f["width"]).add("fixed_from_bits",name,**f)
    p.connect(name+"_raw.out",name+".a")

class FixedTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()
    def test_exact_random_arithmetic(self):
        rng=random.Random(0xC011)
        operations={"fixed_add":lambda a,b:a+b,"fixed_subtract":lambda a,b:a-b,
                    "fixed_multiply":lambda a,b:a*b,"fixed_divide":lambda a,b:a/b}
        formats=[(fmt(32,0,False),fmt(32,32,False),fmt(32,32,True)),
                 (fmt(32,32,True),fmt(32,0,False),fmt(32,0,False)),
                 (fmt(32,0,False),fmt(32,0,False),fmt(32,32,False)),
                 (fmt(18,13),fmt(24,21),fmt(12,7)),
                 (fmt(8,3),fmt(7,4),fmt(8,2,False))]
        for af,bf,of in formats:
            p=Project.new(self.root);source(p,"x",af);source(p,"y",bf)
            blocks=[]
            for op,r,o in itertools.product(operations,("nearest_even","toward_zero","floor"),("saturate","wrap")):
                id=f"{op}_{r}_{o}";blocks.append((id,op,r,o))
                p.add(op,id,**of,input_format=af,b_format=bf,rounding=r,overflow=o)
                p.connect("x.out",id+".a").connect("y.out",id+".b")
            with p.build() as s:
                av=[0,1,(1<<af["width"])-1,1<<(af["width"]-1)]
                bv=[0,1,(1<<bf["width"])-1,1<<(bf["width"]-1)]
                for a,b in [*itertools.product(av,bv),*((rng.randrange(1<<af["width"]),rng.randrange(1<<bf["width"])) for _ in range(64))]:
                    s.set("x_raw",a);s.set("y_raw",b)
                    for id,op,r,o in blocks:
                        x,y=decode(a,af),decode(b,bf)
                        if op=="fixed_divide" and not y:
                            self.assertEqual(s.peek(id),0);self.assertEqual(s.peek(id+".divide_by_zero"),1);continue
                        expected,flags=encode(operations[op](x,y),of,r,o)
                        self.assertEqual(s.peek(id),expected,(id,af,bf,of,a,b))
                        for flag,v in flags.items():self.assertEqual(s.peek(id+"."+flag),v,(id,flag,a,b))
                        self.assertEqual(s.peek(id+".divide_by_zero"),0)
    def test_real_conversion_ties_flags_and_large_wrap(self):
        p=Project.new(self.root).add("real_constant","x")
        f=fmt(8,2)
        for r,o in itertools.product(("nearest_even","toward_zero","floor"),("saturate","wrap")):
            id=r+"_"+o;p.add("fixed_from_real",id,**f,rounding=r,overflow=o).connect("x.out",id+".a")
        p.add("fixed_to_real","unpack",**f).connect("nearest_even_saturate.out","unpack.a")
        with p.build() as s:
            for x in [-1e300,-32.125,-1.625,-.375,-.125,0,.125,.375,31.875,1e300]:
                s.set("x",x)
                for r,o in itertools.product(("nearest_even","toward_zero","floor"),("saturate","wrap")):
                    id=r+"_"+o;raw,flags=encode(Fraction(x),f,r,o)
                    self.assertEqual(s.peek(id),raw)
                    for flag,v in flags.items():self.assertEqual(s.peek(id+"."+flag),v)
                self.assertEqual(s.peek("unpack"),float(decode(s.peek("nearest_even_saturate"),f)))
    def test_pipeline_fir_and_reference_equivalence(self):
        p=Project.new(self.root).add("clock","clk",period="10ns")
        f=fmt(8,4);source(p,"x",f)
        p.add("fixed_fir","fir",**f,coefficients=[.5,.25,-.25],latency_cycles=2)
        p.add("fixed_cast","pipeline",**f,latency_cycles=3)
        for k in ("fir","pipeline"):p.connect("x.out",k+".a").connect("clk.out",k+".clk")
        def run(engine):
            with p.build() as s:
                x=[16,32,240,0,0,0];hist=[0,0,0];pending=[(0,0)];out=[]
                for j,v in enumerate(x):
                    s.set("x_raw",v);s.step("clk",engine=engine)
                    hist=[v,*hist[:2]]
                    result,_=encode(sum(decode(a,f)*b for a,b in zip(hist,[Fraction(1,2),Fraction(1,4),Fraction(-1,4)])),f)
                    pending.append((result,1));raw,valid=pending.pop(0)
                    self.assertEqual((s.peek("fir"),s.peek("fir.valid")),(raw,valid))
                    self.assertEqual((s.peek("pipeline"),s.peek("pipeline.valid")),(x[j-2] if j>=2 else 0,j>=2))
                    out.append(s.state())
                return out
        self.assertEqual(run("native"),run("reference"))
    def test_sqrt_exact_rounding_and_domain(self):
        f=fmt(16,8);p=Project.new(self.root);source(p,"x",f)
        p.add("fixed_sqrt","sqrt",**f).connect("x.out","sqrt.a")
        with p.build() as s:
            for x in [0,1,2,17,64,127,255,256,257,32767,32768,65535]:
                s.set("x_raw",x)
                if x>=32768:self.assertEqual(s.peek("sqrt.domain_error"),1);self.assertEqual(s.peek("sqrt"),0)
                else:
                    import math
                    self.assertEqual(s.peek("sqrt"),round(math.sqrt(x*256)))
                    self.assertEqual(s.peek("sqrt.inexact"),math.isqrt(x*256)**2!=x*256)
    def test_iir_and_pi(self):
        f=fmt(8,4);p=Project.new(self.root).add("clock","clk",period="10ns");source(p,"x",f)
        p.add("fixed_iir","iir",**f,coefficients=[.5,0,-.5]).connect("x.out","iir.a").connect("clk.out","iir.clk")
        p.add("fixed_constant","kp",**f,value=1).add("fixed_constant","ki",**f,value=.5)
        p.add("fixed_pi","pi",**f).connect("x.out","pi.a").connect("kp.out","pi.b").connect("ki.out","pi.c").connect("clk.out","pi.clk")
        with p.build() as s:
            s.set("x_raw",16)
            for expected in (8,12,14,15):
                s.step("clk");self.assertEqual(s.peek("iir"),expected)
            self.assertEqual(s.peek("pi"),48)
            s.set("x_raw",112);s.step("clk",edges=5)
            self.assertEqual(s.peek("pi"),127);self.assertEqual(s.peek("pi.overflow"),1)
            s.set("x_raw",0);s.step("clk");self.assertEqual(s.peek("pi"),32) # integral did not wind up
    def test_format_rejected_and_explicit_bridge(self):
        p=Project.new(self.root);source(p,"x",fmt(16,12))
        p.add("fixed_cast","cast",**fmt(16,8)).connect("x.out","cast.a")
        with self.assertRaisesRegex(ValidationError,"Fixed format mismatch"):p.build()
        p.edit("cast",input_format=fmt(16,12))
        p.add("fixed_to_bits","raw",**fmt(16,8)).connect("cast.out","raw.a")
        p.add("register","r",width=16).add("clock","clk").connect("raw.out","r.a").connect("clk.out","r.clk")
        with p.build() as s:
            s.set("x_raw",0xf000);self.assertEqual(s.peek("cast"),0xff00);self.assertEqual(s.state()["fixed_values"]["cast"]["value"],-1)
        self.assertEqual(p.interfaces()["cast"]["fixed_inputs"]["a"],fmt(16,12))
        self.assertEqual(p.interfaces()["cast"]["ports"],["a"])
    def test_accumulator_bounds(self):
        f=fmt(32,0,False);p=Project.new(self.root);source(p,"x",f)
        p.add("clock","clk").add("fixed_fir","fir",**f,coefficients=[2**32-1,2**32-1]).connect("x.out","fir.a").connect("clk.out","fir.clk")
        with self.assertRaisesRegex(ValidationError,"accumulator"):p.build()

    def test_control_example_comparative_measurements(self):
        from jem.experiment import experiment
        import json
        root=Path(__file__).resolve().parents[1]/"examples/control_loop"
        p=Project.load(root)
        cfg=json.loads((root/"experiments/compare.json").read_text())
        result=experiment(p,cfg,trust=True)
        self.assertTrue(result["passed"])
        measure=result["cases"][0]["measurements"][0]
        self.assertEqual(measure["samples"],301)
        self.assertLess(measure["max_abs_error"],1e-3)
        cfg["capture"]["comparisons"][0]["atol"]=0
        failed=experiment(p,cfg,trust=True)["cases"][0]["measurements"][0]
        self.assertGreater(failed["failed_samples"],0)
        self.assertIsNotNone(failed["first_failure"])

    def test_grouped_fixed_port_metadata_and_execution(self):
        f=fmt();p=Project.new(self.root);source(p,"x",f)
        p.add("fixed_cast","q",**f).connect("x.out","q.a").group("sub",["q"])
        self.assertEqual(p.interfaces()["sub"]["fixed_inputs"]["q_a"],f)
        self.assertEqual(p.interfaces()["sub"]["fixed_outputs"]["q_out"],f)
        with p.build() as s:
            s.set("x_raw",4096);self.assertEqual(s.peek("sub.q_out"),4096)
