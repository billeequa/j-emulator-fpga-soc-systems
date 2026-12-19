"""Reference checks for long traces and virtual instruments."""
import json
import math
from pathlib import Path
import tempfile
import unittest
from jem import Project,ValidationError
from jem.analysis import evaluate,acquire
from jem.benchmark import mixed_project
from jem.measurement import evaluate as measure
from jem.tracefile import TraceReader,compare_files,import_csv,measure_file
from jem.experiment import experiment
from jem.repro import state_digest
from jem.webserver import Workspace

ROOT=Path(__file__).resolve().parents[1]

class TraceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.file=self.root/"trace.jemtrace"
    def tearDown(self):self.tmp.cleanup()
    def test_stream_equivalence(self):
        p=mixed_project(self.root/"mixed",n=4)
        for period in (None,"37ns"):
            with self.subTest(period=period),p.build(trust=True) as a,p.build(trust=True) as b:
                probes=["c0","c1","latched","model","cpu","c0[7..4]"]
                trace=a.run("11.01us",probes,sample_period=period,engine="reference")
                result=b.stream(self.file,"11.01us",probes,sample_period=period,engine="hybrid",overwrite=True)
                with TraceReader(self.file) as r:
                    self.assertTrue(r.info(True)["checksum_verified"])
                    self.assertEqual(trace,list(r.rows()))
                    self.assertEqual(r.page(15,7,["cpu"])["rows"],[{"time_ps":x["time_ps"],"cpu":x["cpu"]} for x in trace[15:22]])
                self.assertEqual(result["events"],a.last_run["events"])
                self.assertEqual(state_digest(a),state_digest(b))
    def test_exact_words_and_csv(self):
        p=Project.new(self.root/"p").add("constant","word",width=64,value=2**64-1).add("real_constant","real",value=-0.125)
        with p.build() as s:s.stream(self.file,"101ps",["word","real"],sample_period="10ps")
        with TraceReader(self.file) as r:
            self.assertEqual(r.page(10,2)["rows"],[{"time_ps":100,"word":2**64-1,"real":-.125},{"time_ps":101,"word":2**64-1,"real":-.125}])
            self.assertEqual(r.preview(bins=3)["bins"][0]["signals"]["word"]["min"],2**64-1)
            self.assertEqual(r.time_span("90ps","100ps"),(9,2))
            r.export(self.root/"capture.csv")
        import_csv(self.root/"capture.csv",self.root/"copy.jemtrace",{"word":64,"real":"real"})
        self.assertTrue(compare_files(self.file,self.root/"copy.jemtrace")["passed"])
    def test_partial_preflight_and_integrity(self):
        p=Project.load(ROOT/"examples/digital")
        with p.build() as s:
            with self.assertRaisesRegex(ValidationError,"grid exceeds"):s.stream(self.file,"1us",["count"],sample_period="1ns",max_samples=3)
            self.assertEqual(s.time_ps,0);self.assertFalse(self.file.exists())
            with self.assertRaisesRegex(ValidationError,"limit reached") as cm:s.stream(self.file,"1us",["count"],max_events=5)
            self.assertIn("partial_trace",cm.exception.details)
        with self.assertRaisesRegex(ValidationError,"partial"):TraceReader(self.file)
        with TraceReader(self.file,True) as r:
            self.assertEqual(r.count,6);self.assertFalse(r.footer["complete"]);pos=r.data_at+8
            self.assertTrue(r.info(True)["checksum_verified"])
        with self.file.open("r+b") as f:f.seek(pos);f.write(b"\x01")
        with TraceReader(self.file,True) as r:
            with self.assertRaisesRegex(ValidationError,"checksum"):r.info(True)
    def test_online_measurement_matches_bounded(self):
        p=Project.load(ROOT/"examples/digital")
        config={"bindings":{"x":"count","c":"clk"},"measurements":[]}
        metrics=("minimum","maximum","mean","rms","final","peak_to_peak","rms_error","max_abs_error","overshoot","settling_time_ps","latency_ps","first_violation_ps","fraction_nonzero")
        for m in metrics:
            item={"id":m,"metric":m,"expression":"x","target":4}
            if m=="settling_time_ps":item["tolerance"]=10
            if m=="latency_ps":item.update(reference="c",threshold=.5)
            if m=="first_violation_ps":item["upper"]=5
            config["measurements"].append(item)
        with p.build() as a,p.build() as b:
            trace=a.run("100ns",["count","clk"],sample_period="5ns")
            b.stream(self.file,"100ns",["count","clk"],sample_period="5ns")
        x=measure(config,trace);y=measure_file(self.file,config)
        self.assertEqual(x["passed"],y["passed"])
        for a,b in zip(x["measurements"],y["measurements"]):
            self.assertEqual(a["passed"],b["passed"])
            if a["value"] is not None:self.assertAlmostEqual(a["value"],b["value"],places=12)
            else:self.assertIsNone(b["value"])
    def test_stream_more_than_memory_limit_and_history_cap(self):
        p=Project.load(ROOT/"examples/digital")
        with p.build() as s:
            r=s.stream(self.file,"600us",["count","clk"],max_events=120001)
            self.assertEqual(r["samples"],120000)
        with TraceReader(self.file) as r:self.assertEqual(r.page(r.count-1,1)["rows"][0]["count"],60000%256)
        p=mixed_project(self.root/"mixed2",n=2)
        with p.build(trust=True) as a,p.build(trust=True) as b:
            expected=a.run("10us",["cfg","cpu"])
            r=b.stream(self.file,"10us",["cfg","cpu"],history_limit=2,overwrite=True)
            self.assertGreater(r["history_dropped"],0);self.assertEqual(len(b.bus.log),2)
            self.assertEqual(b.bus.log_limit,100000)
        with TraceReader(self.file) as r:self.assertEqual(list(r.rows()),expected)
    def test_session_trace_workflow(self):
        p=Project.load(ROOT/"examples/digital").clone(self.root/"project");w=Workspace(p.root)
        try:
            r=w.dispatch("stream",{"name":"test","duration":"100ns","probes":["count"],"sample_period":"5ns"})
            self.assertTrue(r["complete"]);self.assertEqual(w.dispatch("trace_list",{})["names"],["test"])
            self.assertEqual(w.dispatch("trace_page",{"name":"test","offset":10,"count":1})["rows"][0]["count"],5)
            cfg={"bindings":{"a":"count"},"traces":[{"expression":"a"}]}
            self.assertEqual(w.dispatch("trace_plot",{"name":"test","definition":cfg,"offset":2,"count":5})["samples"],5)
            self.assertEqual(w.sim.time_ps,100000)
        finally:w.close()

class InstrumentTests(unittest.TestCase):
    def test_window_amplitude_and_psd(self):
        n=1024;dt=1000;k=32
        rows=[{"time_ps":j*dt,"v":2*math.sin(2*math.pi*k*j/n)} for j in range(n)]
        for kind in ("rectangular","hann","hamming","blackman"):
            cfg={"bindings":{"x":"v"},"expression":"x","mode":"spectrum","window_function":kind}
            r=evaluate(cfg,rows)
            self.assertAlmostEqual(r["peak"]["amplitude"],2,places=10)
            self.assertAlmostEqual(r["peak"]["frequency_hz"],k/(n*dt*1e-12),places=6)
            r=evaluate({**cfg,"mode":"psd","segment":n},rows)
            self.assertAlmostEqual(r["integrated_power"],2,places=10)
    def test_complex_psd_signed_frequency(self):
        n=128;rows=[{"time_ps":j*1000,"i":math.cos(-2*math.pi*16*j/n),"q":math.sin(-2*math.pi*16*j/n)} for j in range(n)]
        cfg={"bindings":{"i":"i","q":"q"},"mode":"spectrum","expression":"i","imaginary":"q"}
        r=evaluate(cfg,rows)
        self.assertAlmostEqual(r["peak"]["amplitude"],1,places=12);self.assertLess(r["peak"]["frequency_hz"],0)
        r=evaluate({**cfg,"mode":"psd","segment":n},rows)
        self.assertAlmostEqual(r["integrated_power"],1,places=12)
    def test_network_transfer_delay(self):
        # Periodic broadband excitation with exact digital sample delay.
        import random
        rng=random.Random(4);n=128;x=[rng.uniform(-1,1) for _ in range(n)]
        d=3;rows=[{"time_ps":j*1000,"x":x[j%n],"y":2*x[(j-d)%n]} for j in range(4*n)]
        cfg={"bindings":{"x":"x","y":"y"},"mode":"network","reference":"x","expression":"y","window_function":"rectangular","segment":n,"hop":n}
        r=evaluate(cfg,rows);series={v["label"]:v for v in r["series"]}
        self.assertTrue(all(abs(v-2)<1e-12 for v in series["Magnitude"]["y"]))
        self.assertTrue(all(abs(v-1)<1e-12 for v in series["Coherence"]["y"]))
        self.assertTrue(all(abs(v-3e-9)<1e-20 for v in series["Group delay"]["y"]))
    def test_iq_and_scope(self):
        rows=[{"time_ps":j*1000,"i":math.cos(j),"q":math.sin(j),"r":(j%16)>=8,"v":float(j%16)} for j in range(64)]
        # JSON boolean is not a mathematical value; model logic is 0/1.
        for row in rows:row["r"]=int(row["r"])
        iq=evaluate({"bindings":{"i":"i","q":"q"},"mode":"iq","expression":"i","imaginary":"q","reference":"i","reference_imaginary":"q"},rows)
        self.assertAlmostEqual(iq["iq"]["magnitude"]["rms"],1,places=12);self.assertEqual(iq["iq"]["rms_evm"],0)
        scope=evaluate({"bindings":{"r":"r","v":"v"},"mode":"scope","trigger":"r","expression":"v","pre":2,"post":2},rows)
        self.assertEqual(scope["segments"],4);self.assertEqual(scope["series"][0]["y"],[6,7,8,9,10])
    def test_protocol_uart_spi(self):
        word=0xA5;bits=[1,0,*[(word>>j)&1 for j in range(8)],1,1]
        rows=[{"time_ps":j*1000,"data":value} for j,value in enumerate(v for v in bits for _ in range(16))]
        r=evaluate({"bindings":{"d":"data"},"mode":"uart","expression":"d","bit_period":"16ns"},rows)
        self.assertEqual(r["protocol"]["total_words"],1);self.assertEqual(r["protocol"]["words"][0]["value"],word);self.assertEqual(r["protocol"]["error_frames"],0)
        rows=[{"time_ps":0,"d":0,"c":0,"s":1}]
        for j in range(8):
            v=(word>>(7-j))&1
            for clk in (0,1,0):rows.append({"time_ps":len(rows)*1000,"d":v,"c":clk,"s":0})
        r=evaluate({"bindings":{"d":"d","c":"c","s":"s"},"mode":"spi","expression":"d","clock":"c","select":"s"},rows)
        self.assertEqual(r["protocol"]["words"][0]["value"],word);self.assertFalse(r["protocol"]["words"][0]["ambiguous"])
    def test_decode_and_analytic_rf_sweep(self):
        rows=[{"time_ps":0,"raw":255},{"time_ps":1,"raw":128}]
        r=evaluate({"bindings":{"v":"raw"},"decode":{"v":{"width":8,"fraction":7,"signed":True}},"traces":[{"expression":"v"}]},rows)
        self.assertEqual(r["series"][0]["y"],[-1/128,-1])
        p=Project.load(ROOT/"examples/rf_lab")
        cfg=json.loads((p.root/"experiments/frequency_response.json").read_text())
        r=experiment(p,cfg)
        self.assertTrue(r["passed"])
        for case in r["cases"]:
            tone=case["tone"];f=tone["frequency_hz"];expected=math.cos(math.pi*f*250e-12)**2
            self.assertLess(abs(tone["gain"]-expected),.001)
            self.assertLess(abs(math.remainder(tone["phase_rad"]+2*math.pi*f*1.5e-9,2*math.pi)),.002)
    def test_tone_sweep_and_invalid_grid(self):
        with tempfile.TemporaryDirectory() as d:
            p=Project.new(Path(d)/"p").add("generator","rf",frequency="1MHz").add("gain","gain",scale=3).connect("rf.out","gain.a")
            cfg={"bindings":{"x":"rf","y":"gain"},"mode":"tone","reference":"x","expression":"y","frequency_parameter":"rf.frequency"}
            out=experiment(p,{"sweep":{"rf.frequency":["1MHz","2MHz","4MHz"]},"capture":{"duration":"9990ns","sample_period":"10ns","instrument":cfg}})
            self.assertTrue(out["passed"])
            for c in out["cases"]:self.assertAlmostEqual(c["tone"]["gain"],3,places=10);self.assertAlmostEqual(c["tone"]["phase_rad"],0,places=10)
            with p.build() as s:
                with self.assertRaisesRegex(ValidationError,"coherent"):acquire(s,{**cfg,"frequency":"1.25MHz"},"9990ns","10ns")
                self.assertEqual(s.time_ps,0)
