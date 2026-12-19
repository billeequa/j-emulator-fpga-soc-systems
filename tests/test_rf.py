"""Independent RF, sampled converter and filter vectors."""
import math
from pathlib import Path
import tempfile
import unittest
from jem import Project,ValidationError

class RFTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)/"p"
    def tearDown(self):self.temp.cleanup()
    def test_rf_on_demand_and_long_time(self):
        p=Project.new(self.root).add("generator","rf",frequency="10GHz",phase=0.2,amplitude=2)
        with p.build() as s:
            tr=s.run("300ps",["rf"],sample_period="5ps")
            for r in tr:self.assertAlmostEqual(r["rf"],2*math.sin(2*math.pi*r["time_ps"]/100+.2),places=13)
            s.run("1000s",trace=False)
            self.assertAlmostEqual(s.peek("rf"),2*math.sin(.2),places=13)
            self.assertEqual(s.last_run["events"],1)
    def test_chirp_and_waveform(self):
        p=Project.new(self.root).add("generator","g",wave="chirp",frequency="1MHz",end_frequency="2MHz",sweep_duration="10us")
        p.add("waveform","seq",points=[[0,1],["3us",4],["7us",-2]])
        with p.build() as s:
            seq=s.run("20us",["g","seq"])
            self.assertEqual([r["time_ps"] for r in seq],[0,3000000,7000000,20000000])
            self.assertEqual([r["seq"] for r in seq],[1,4,-2,-2])
            for r in seq:
                t=r["time_ps"]*1e-12;h=min(t,1e-5)
                phi=2*math.pi*(1e6*t+1e6*(h*h/(2e-5)+max(0,t-1e-5)))
                self.assertAlmostEqual(r["g"],math.sin(phi),places=12)
    def test_real_filters_and_delay(self):
        p=Project.new(self.root).add("clock","clk",period="10ns").add("real_constant","u",value=1)
        p.add("real_delay","d",cycles=2).add("real_fir","f",coefficients=[.25,.5,.25]).add("real_iir","i",b=[.5],a=[1,-.5])
        for name in ("d","f","i"):p.connect("u.out",name+".a").connect("clk.out",name+".clk")
        with p.build() as a,p.build() as b:
            for n in range(1,7):
                a.step("clk");b.step("clk",engine="reference")
                self.assertEqual(a.state(),b.state())
                self.assertEqual(a.peek("d"),int(n>2))
                self.assertEqual(a.peek("f"),(.25,.75,1)[min(n,3)-1])
                self.assertAlmostEqual(a.peek("i"),1-.5**n)
    def test_sampled_codec_and_valid(self):
        p=Project.new(self.root).add("clock","clk",period="10ns").add("real_constant","u",value=1)
        p.add("sampled_adc","adc",width=12,latency_cycles=2,encoding="twos_complement")
        p.add("sampled_dac","dac",width=12,latency_cycles=1,encoding="twos_complement")
        p.connect("u.out","adc.a").connect("clk.out","adc.clk").connect("adc.out","dac.a").connect("clk.out","dac.clk")
        with p.build() as s:
            s.step("clk",2);self.assertEqual(s.peek("adc.valid"),0)
            s.step("clk");self.assertEqual((s.peek("adc"),s.peek("adc.valid")),(2047,1))
            # DAC captures pre-edge ADC output, and publishes after one more cycle.
            s.step("clk",2);self.assertEqual(s.peek("dac"),1)
            s.set("u",-1);s.step("clk",3);self.assertEqual(s.peek("adc"),2048)
    def test_noise_jitter_and_iq(self):
        p=Project.new(self.root).add("clock","clk",period="100ps",jitter="5ps",seed=17)
        p.add("noise","n",seed=99).connect("clk.out","n.clk")
        p.add("real_constant","i",value=3).add("real_constant","q",value=4).add("iq_polar","p")
        p.connect("i.out","p.a").connect("q.out","p.b").add("iq_cartesian","cart")
        p.connect("p.out","cart.a").connect("p.phase","cart.b")
        with p.build() as a,p.build() as b:
            tr=a.run("100ns",["clk","n"]);self.assertEqual(tr,b.run("100ns",["clk","n"],engine="reference"))
            edges=[r["time_ps"] for old,r in zip(tr,tr[1:]) if old["clk"]!=r["clk"]]
            self.assertTrue(all(abs(t-(100+50*k))<=5 for k,t in enumerate(edges)))
            self.assertAlmostEqual(a.peek("p"),5)
            self.assertAlmostEqual(a.peek("cart"),3)
            self.assertAlmostEqual(a.peek("cart.q"),4)
            # phase change with identical magnitude propagates side output.
            a.set("q",-4);self.assertAlmostEqual(a.peek("cart.q"),-4)
    def test_expression_validation(self):
        p=Project.new(self.root).add("real_constant","a",value=3).add("real_constant","b",value=4)
        p.add("real_expression","x",expression="hypot(a,b)+t").connect("a.out","x.a").connect("b.out","x.b")
        with p.build() as s:s.run("1s",trace=False);self.assertEqual(s.peek("x"),6)
        p.edit("x",expression="__import__('os')")
        with self.assertRaises(ValidationError):p.check()
    def test_time_delay_and_converter_noise(self):
        p=Project.new(self.root).add("clock","clk",period="10ns").add("real_constant","u",value=0.1)
        p.add("real_delay","delay",delay="20ns").connect("u.out","delay.a").connect("clk.out","delay.clk")
        p.add("sampled_adc","adc",noise_rms=.01,seed=11,latency_cycles=0)
        p.connect("u.out","adc.a").connect("clk.out","adc.clk")
        with p.build() as s,p.build() as r:
            a=s.run("100ns",["adc","delay"],sample_period="10ns")
            self.assertEqual(a,r.run("100ns",["adc","delay"],sample_period="10ns",engine="reference"))
            self.assertEqual([v["delay"] for v in a[:4]],[0,0,0,.1])
            self.assertGreater(len(set(v["adc"] for v in a)),2)
        p.edit("delay",delay="21ns")
        with self.assertRaises(ValidationError):p.check()
