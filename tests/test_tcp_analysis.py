"""Loopback Python peer and CLI/GUI-independent instrument regressions."""
import math
from pathlib import Path
import queue
import tempfile
import threading
import unittest
from jem import Project,ValidationError
from jem.tcp import serve_model
from jem.analysis import evaluate,acquire
from jem.webserver import Workspace

def worker(handler):
    ready=queue.Queue()
    t=threading.Thread(target=serve_model,args=(handler,),kwargs={"port":0,"once":True,"ready":ready.put},daemon=True)
    t.start();return ready.get(timeout=3),t

class TCPAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)/"p"
    def tearDown(self):self.temp.cleanup()
    def test_python_peer_named_ports_and_time(self):
        seen=[]
        def handler(r):
            if r["op"]=="reset":seen.append(0);return {}
            seen.append(r["time_ps"]);return {"outputs":{"out":r["inputs"]["drive"]*2,"count":r["seq"]-1,"dt":r["dt_ps"]*1e-12}}
        port,thread=worker(handler)
        p=Project.new(self.root).add("clock","clk",period="1us").add("real_constant","u",value=2)
        p.add("tcp_component","remote",port=port,inputs={"drive":"real"},outputs={"out":"real","count":{"type":"uint","width":64},"dt":"real"})
        p.connect("u.out","remote.drive").connect("clk.out","remote.clk")
        self.assertEqual(p.interfaces()["remote"]["ports"],["drive","clk"])
        with self.assertRaises(ValidationError):p.build()
        with p.build(trust=True) as s:
            s.step("clk",3);self.assertEqual(s.peek("remote"),4);self.assertEqual(s.peek("remote.count"),3)
            self.assertAlmostEqual(s.peek("remote.dt"),1e-6)
            self.assertEqual(s.last_run["engine"],"reference")
        thread.join(timeout=2);self.assertFalse(thread.is_alive());self.assertEqual(seen,[0,1000000,2000000,3000000])
    def test_python_tcp_processor_mmio(self):
        def handler(r):
            if r["op"]=="reset":return {}
            inp=r["task"]
            return {"operation":"write","address":16,"value":123,"output":9} if inp["first"] else {"operation":"halt"}
        port,thread=worker(handler)
        p=Project.new(self.root).add_bus("io","2ns").add("clock","clk",period="10ns")
        p.add("mmio_register","reg",width=32).map_register("io",16,"reg").add("tcp_processor","cpu",port=port,bus="io",width=32)
        p.connect("clk.out","cpu.clk")
        with p.build(trust=True) as s:
            s.run("30ns",trace=False);self.assertEqual(s.peek("reg"),123);self.assertEqual(s.peek("cpu"),9)
        thread.join(timeout=2);self.assertFalse(thread.is_alive())
    def test_peer_rejects_response(self):
        port,thread=worker(lambda r:{} if r["op"]=="reset" else {"outputs":{"out":"bad"}})
        p=Project.new(self.root).add("clock","clk").add("tcp_component","remote",inputs={},port=port)
        p.connect("clk.out","remote.clk")
        with p.build(trust=True) as s:
            with self.assertRaisesRegex(ValidationError,"remote at"):s.step("clk")
        thread.join(timeout=2);self.assertFalse(thread.is_alive())
    def test_plot_modes(self):
        rows=[{"time_ps":i*1000,"i":math.sin(2*math.pi*i/8),"q":math.cos(2*math.pi*i/8),
               "src":float(i>=10),"out":float(i>=13)} for i in range(64)]
        b={"I":"i","Q":"q","a":"src","b":"out"}
        r=evaluate({"bindings":b,"traces":[{"expression":"hypot(I,Q)"}]},rows)
        self.assertAlmostEqual(r["series"][0]["metrics"]["minimum"],1)
        r=evaluate({"bindings":b,"mode":"spectrum","expression":"I"},rows)
        self.assertAlmostEqual(r["peak"]["frequency_hz"],125e6)
        r=evaluate({"bindings":b,"mode":"latency","reference":"a","expression":"b"},rows)
        self.assertEqual(r["delay"]["delay_ps"],3000)
        r=evaluate({"bindings":b,"mode":"spectrogram","expression":"I","window":16},rows)
        self.assertEqual(len(r["heatmap"]["frequency_hz"]),9)
        r=evaluate({"bindings":b,"mode":"transfer","expression":"2*I","reference":"I"},rows)
        self.assertAlmostEqual(r["series"][0]["y"][0],2)
        with self.assertRaises(ValidationError):evaluate({"bindings":b,"traces":[{"expression":"I.__class__"}]},rows)
    def test_browser_plot_save_reanalyze(self):
        p=Project.new(self.root).add("generator","rf",frequency="1GHz").save()
        cfg={"bindings":{"a":"rf"},"traces":[{"expression":"a"}]}
        w=Workspace(p.root)
        try:
            w.dispatch("plot_save",{"name":"rf_view","definition":cfg})
            self.assertEqual(w.dispatch("plot_read",{"name":"rf_view"}),cfg)
            r=w.dispatch("plot_run",{"definition":cfg,"duration":"1ns","sample_period":"100ps"})
            t=w.sim.time_ps
            self.assertEqual(r["plot"],w.dispatch("plot_analyze",{"definition":cfg}))
            self.assertEqual(w.sim.time_ps,t)
        finally:w.close()
    def test_control_client_and_experiment(self):
        from jem.tcp import serve_control,ControlClient
        from jem.experiment import experiment
        p=Project.new(self.root).add("clock","clk",period="10ns").add("counter","counter",width=8).connect("clk.out","counter.clk").save()
        ready=queue.Queue()
        t=threading.Thread(target=serve_control,args=(p,),kwargs={"port":0,"once":True,"ready":ready.put},daemon=True);t.start()
        with ControlClient(port=ready.get(timeout=3)) as c:
            self.assertEqual(c.request("step",clock="clk",edges=3)["final"]["values"]["counter"],3)
            self.assertEqual(c.request("peek",signals=["counter"])["values"]["counter"],3)
        t.join(timeout=2);self.assertFalse(t.is_alive())
        r=experiment(p,{"sweep":{"counter.increment":[1,2]},"checks":[{"time":"20ns","signal":"counter","expected":2}]})
        self.assertFalse(r["passed"]);self.assertTrue(r["cases"][0]["passed"]);self.assertFalse(r["cases"][1]["passed"])
    def test_fft2(self):
        rows=[]
        for slow in range(8):
            for fast in range(8):
                phi=2*math.pi*(fast/8+2*slow/8)
                rows.append({"time_ps":len(rows)*1000,"i":math.cos(phi),"q":math.sin(phi)})
        r=evaluate({"bindings":{"I":"i","Q":"q"},"mode":"fft2","expression":"I","imaginary":"Q","row_size":8},rows)["heatmap"]
        self.assertAlmostEqual(r["values"][5][6],1)
        self.assertAlmostEqual(r["x"][5],125e6)
        self.assertAlmostEqual(r["y"][6],31.25e6)

    def test_acquisition_preflight_preserves_time(self):
        p=Project.new(self.root).add("generator","rf",frequency="1GHz").save()
        cfg={"bindings":{"a":"rf"},"mode":"spectrum","expression":"a","duration":"15.75ns","sample_period":"250ps"}
        w=Workspace(p.root)
        try:
            for duration,period in [("100ns","250ps"),("15.76ns","250ps"),("10ns",None)]:
                with self.assertRaises(ValidationError):
                    w.dispatch("plot_run",{"definition":cfg,"duration":duration,"sample_period":period})
                self.assertEqual(w.sim.time_ps,0)
            r=w.dispatch("plot_run",{"definition":cfg})
            self.assertEqual(r["plot"]["samples"],64)
            self.assertEqual(r["final"]["time_ps"],15750)
            self.assertAlmostEqual(r["plot"]["peak"]["frequency_hz"],1e9,delta=1e-5)
            bad={**cfg,"expression":"a.__class__"}
            with self.assertRaises(ValidationError):w.dispatch("plot_run",{"definition":bad})
            self.assertEqual(w.sim.time_ps,15750)
        finally:w.close()


    def test_signal_dependent_analysis_failure_keeps_capture(self):
        p=Project.new(self.root).add("real_constant","zero",value=0).save()
        w=Workspace(p.root)
        try:
            cfg={"bindings":{"x":"zero"},"mode":"transfer","expression":"x","reference":"x",
                 "duration":"7ns","sample_period":"1ns"}
            with self.assertRaises(ValidationError) as error:w.dispatch("plot_run",{"definition":cfg})
            self.assertEqual(error.exception.details["phase"],"analysis")
            self.assertEqual(error.exception.final["time_ps"],7000)
            self.assertEqual(len(w.trace),8)
            self.assertEqual(w.dispatch("plot_analyze",{"definition":{"bindings":cfg["bindings"],"traces":[{"expression":"x"}]}})["samples"],8)
        finally:w.close()
