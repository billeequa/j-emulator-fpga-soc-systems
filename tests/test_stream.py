"""Cycle-exact ready/valid, clock crossings and native DSP validation."""
import cmath
import math
import random
import tempfile
from pathlib import Path
import unittest
from jem import Project,ValidationError
from jem.fixed import encode,decode

F={"width":16,"fraction":12,"signed":True}
def raw(v,f=F):return encode(v,f)[0]

def pin(p,name,w=1,value=0):p.add("constant",name,width=w,value=value)
def bind(p,src,dst):p.connect(src+".out",dst)
def fixed_pin(p,name,f=F):
    pin(p,name+"_raw",f["width"]);p.add("fixed_from_bits",name,**f);bind(p,name+"_raw",name+".a")
def stream(p,k,id="ip",fmt=None,**params):
    p.add("clock","clk",period="10ns")
    for x in ("valid","ready","reset"):pin(p,x,1,1 if x=="ready" else 0)
    p.add(k,id,**(fmt or {}),**params)
    bind(p,"clk",id+".clk")
    ports=p.interfaces()[id]["ports"]
    for x,target in (("valid","valid"),("ready","out_ready"),("reset","reset")):
        if target in ports:bind(p,x,id+"."+target)
    return p
def exchange(s,values,outputs=("ip",),stall=False):
    """Collect pre-edge transfers. Source holds until ready; sink may stall."""
    result=[];sent=0;cycle=0
    while cycle<20000:
        s.set("ready",int(not stall or cycle%5 not in (2,3)))
        has=sent<len(values)
        s.set("valid",int(has))
        if has:
            for name,v in values[sent].items():s.set(name,v)
        if s.peek("ip.valid") and s.peek("ready"):result.append(tuple(s.peek(x) for x in outputs))
        if has and s.peek("ip.ready"):sent+=1
        s.step("clk");cycle+=1
        if sent==len(values) and s.peek("ip.ready") and not s.peek("ip.valid"):break
    assert sent==len(values) and cycle<20000
    return result

class StreamTests(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()
    def project(self):return Project.new(self.root)

    def test_fifo_stalls_and_reset(self):
        p=stream(self.project(),"stream_fifo",width=8,depth=4);pin(p,"x",8);bind(p,"x","ip.a")
        with p.build() as s:
            self.assertEqual(exchange(s,[{"x":i} for i in range(30)],stall=True),[(i,) for i in range(30)])
            s.set("ready",0);s.set("valid",1);s.set("x",99);s.step("clk")
            self.assertEqual(s.peek("ip.valid"),1);s.set("reset",1);s.step("clk")
            self.assertEqual(s.peek("ip.valid"),0);self.assertEqual(s.peek("ip.level"),0);self.assertEqual(s.peek("ip.ready"),1)

    def test_async_fifo_order_and_sync_delay(self):
        p=self.project().add("clock","wclk",period="10ns").add("clock","rclk",period="15ns")
        for x in ("valid","ready","reset"):pin(p,x,1,1 if x=="ready" else 0)
        pin(p,"x",8);p.add("dual_clock_fifo","ip",width=8,depth=4)
        for a,b in (("wclk","clk"),("rclk","clk2"),("valid","valid"),("ready","out_ready"),("reset","reset"),("x","a")):bind(p,a,"ip."+b)
        with p.build() as s:
            sent=received=0;seen=[];pending=[]
            # Observe settled outputs just before each rising edge, not after it.
            for ns in range(5,3001,5):
                if ns%10==0:
                    s.set("valid",int(sent<80));s.set("x",sent%256)
                if ns%15==0:s.set("ready",int(ns%75!=0))
                if ns%10==0 and s.peek("ip.ready") and sent<80:pending.append(sent);sent+=1
                if ns%15==0 and s.peek("ip.valid") and s.peek("ready"):
                    seen.append(s.peek("ip"));received+=1
                s.run("5ns",trace=False)
                if ns==15:self.assertEqual(s.peek("ip.valid"),0)
                if ns==30:self.assertEqual(s.peek("ip.valid"),1)
                if len(seen)==80:break
            self.assertEqual(seen,list(range(80)))
            self.assertEqual(p.check()["resources"]["fpga0"]["clock_domains"],2)

    def test_dual_port_ram_read_first_and_conflict(self):
        p=self.project().add("clock","clk",period="10ns")
        for x,w,v in (("a",8,9),("b",2,1),("c",1,1),("d",8,5),("e",2,1),("f",1,1)):
            pin(p,x,w,v)
        p.add("dual_port_ram","ram",width=8,depth=4)
        for x in "abcdef":bind(p,x,"ram."+x)
        bind(p,"clk","ram.clk");bind(p,"clk","ram.clk2")
        with p.build() as s:
            s.step("clk");self.assertEqual((s.peek("ram"),s.peek("ram.q"),s.peek("ram.conflict")),(0,0,1))
            s.set("c",0);s.set("f",0);s.step("clk")
            self.assertEqual((s.peek("ram"),s.peek("ram.q"),s.peek("ram.conflict")),(9,9,0))

    def test_complex_cordic_dds(self):
        p=stream(self.project(),"fixed_complex_multiply",fmt=F)
        for name in "abcd":fixed_pin(p,name);bind(p,name,"ip."+name)
        with p.build() as s:
            r=exchange(s,[{name+"_raw":raw(v) for name,v in zip("abcd",(1.5,-.5,-.25,2))}],("ip","ip.q"))
            self.assertEqual(tuple(float(decode(v,F)) for v in r[0]),(.625,3.125))
        for k in ("fixed_cordic","fixed_dds"):
            p=stream(self.project(),k,fmt=F,iterations_per_cycle=3);pin(p,"phase",32);bind(p,"phase","ip.a")
            values=[{"phase":i*(1<<28) if k=="fixed_cordic" else 1<<28} for i in range(16)]
            with p.build() as s:
                r=exchange(s,values,("ip","ip.q"),stall=True)
                self.assertEqual(len(r),16)
                for i,(x,y) in enumerate(r):
                    self.assertAlmostEqual(float(decode(x,F)),math.cos(2*math.pi*i/16),delta=2**-11)
                    self.assertAlmostEqual(float(decode(y,F)),math.sin(2*math.pi*i/16),delta=2**-11)

    def test_cic_decimate_and_interpolate(self):
        for k in ("fixed_cic_decimate","fixed_cic_interpolate"):
            p=stream(self.project(),k,fmt=F,rate=4,stages=2,overflow="wrap");fixed_pin(p,"x");bind(p,"x","ip.a")
            seq=[raw(.125)]+[0]*11
            with p.build() as s:r=exchange(s,[{"x_raw":x} for x in seq],stall=True)
            # independent impulse response of two cascaded rectangular filters
            impulse=[1,2,3,4,3,2,1]
            expect=([impulse[j] if j<len(impulse) else 0 for j in range(3,12,4)] if k.endswith("decimate") else impulse+[0]*(48-len(impulse)))
            self.assertEqual([float(decode(x[0],F)) for x in r],[.125*v for v in expect])

    def test_stream_fir_actual_multiplier_schedule(self):
        p=stream(self.project(),"stream_fir",fmt=F,coefficients=[.25,.5,.25],multipliers=1,sample_period="40ns")
        fixed_pin(p,"x");bind(p,"x","ip.a")
        with p.build() as s:
            r=exchange(s,[{"x_raw":raw(v)} for v in (1,0,0,0)],stall=True)
            self.assertEqual([decode(v[0],F) for v in r],[.25,.5,.25,0])
        self.assertEqual(p.check()["resources"]["fpga0"]["dsp"],1)
        p.edit("ip",sample_period="30ns")
        with self.assertRaisesRegex(ValidationError,"throughput"):p.check()
        p.edit("ip",multipliers=2);self.assertEqual(p.check()["resources"]["fpga0"]["dsp"],2)

    def test_fft_complex_reference_and_equivalence(self):
        p=stream(self.project(),"stream_fft",fmt=F,size=16,butterflies_per_cycle=2)
        for x in "ab":fixed_pin(p,x);bind(p,x,"ip."+x)
        seq=[complex(.5*math.cos(2*math.pi*3*i/16),.5*math.sin(2*math.pi*3*i/16)) for i in range(16)]
        seq2=[complex(random.Random(i).uniform(-.5,.5),random.Random(i+42).uniform(-.5,.5)) for i in range(16)]
        values=[{"a_raw":raw(x.real),"b_raw":raw(x.imag)} for x in seq+seq2]
        with p.build() as s:r=exchange(s,values,("ip","ip.q","ip.last"),stall=True)
        self.assertEqual(len(r),32)
        for frame in range(2):
            words=values[frame*16:(frame+1)*16]
            for k,(x,y,last) in enumerate(r[frame*16:(frame+1)*16]):
                ref=sum(complex(float(decode(v["a_raw"],F)),float(decode(v["b_raw"],F)))*cmath.exp(-2j*math.pi*k*j/16) for j,v in enumerate(words))/16
                self.assertLess(abs(complex(float(decode(x,F)),float(decode(y,F)))-ref),.001)
                self.assertEqual(last,k==15)

    def test_pid_and_fixed_reset_enable(self):
        p=stream(self.project(),"fixed_pid",fmt=F,kp=1,ki=.25,kd=.5);fixed_pin(p,"x");bind(p,"x","ip.a")
        with p.build() as s:
            r=exchange(s,[{"x_raw":raw(v)} for v in (1,1,0,-1)],stall=True)
            self.assertEqual([float(decode(x[0],F)) for x in r],[1.25,1.5,0,-1.25])
        p=self.project().add("clock","clk",period="10ns");fixed_pin(p,"x");pin(p,"reset");pin(p,"enable",1,1)
        p.add("fixed_cast","p",**F,latency_cycles=2)
        for x,y in (("x","a"),("clk","clk"),("reset","reset"),("enable","enable")):bind(p,x,"p."+y)
        with p.build() as s:
            s.set("x_raw",raw(1));s.step("clk");s.set("enable",0);s.step("clk",3)
            self.assertEqual(s.peek("p.valid"),0);s.set("enable",1);s.step("clk");self.assertEqual(s.peek("p"),raw(1))
            s.set("reset",1);s.step("clk");self.assertEqual(s.peek("p.valid"),0)

    def test_uart_loopback(self):
        p=self.project().add("clock","clk",period="10ns")
        pin(p,"x",8,0xa6);pin(p,"send",1,1);pin(p,"ready",1,0)
        p.add("uart_tx","tx",cycles_per_bit=8).add("uart_rx","rx",cycles_per_bit=8)
        for a,b in (("x","tx.a"),("send","tx.valid"),("clk","tx.clk"),("clk","rx.clk"),("tx","rx.a"),("ready","rx.out_ready")):bind(p,a,b)
        with p.build() as s:
            s.step("clk");s.set("send",0);s.step("clk",85)
            self.assertEqual((s.peek("rx"),s.peek("rx.valid"),s.peek("rx.framing_error")),(0xa6,1,0))
            s.set("ready",1);s.step("clk");self.assertEqual(s.peek("rx.valid"),0)

    def test_spi_modes(self):
        for mode in range(4):
            p=self.project().add("clock","clk",period="10ns")
            pin(p,"x",8,0xa6);pin(p,"y",8,0x53);pin(p,"send",1,1);pin(p,"ready",1,0)
            p.add("spi_master","master",width=8,mode=mode,half_period_cycles=3).add("spi_slave","slave",width=8,mode=mode)
            for a,b in (("x.out","master.a"),("y.out","slave.a"),("send.out","master.valid"),("ready.out","master.out_ready"),("ready.out","slave.out_ready"),
                        ("clk.out","master.clk"),("clk.out","slave.clk"),("master.sclk","slave.sclk"),("master.cs_n","slave.cs_n"),("master.mosi","slave.b"),("slave.miso","master.b")):p.connect(a,b)
            with p.build() as s:
                s.step("clk");s.set("send",0);s.step("clk",52)
                self.assertEqual((s.peek("master"),s.peek("master.valid"),s.peek("slave"),s.peek("slave.valid")),(0x53,1,0xa6,1),mode)
