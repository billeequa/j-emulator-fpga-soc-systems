"""Independent regressions for hidden state, replay and bounded debugging."""
import json
from pathlib import Path
import queue
import tempfile
import threading
import unittest
from jem import Project,ValidationError
from jem.debug import compare
from jem.repro import read,replay,state_digest,write
from jem.tcp import serve_model
from jem.webserver import Workspace

ROOT=Path(__file__).resolve().parents[1]

class ReproTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.file=self.root/"run.json"
    def tearDown(self):self.temp.cleanup()
    def test_native_restore_hidden_state(self):
        for name,t,d in (("storage","53ns","400ns"),("extended","123ns","2us"),("streaming_dsp","167ns","2us"),("rf_lab","21ns","80ns")):
            with self.subTest(name=name):
                p=Project.load(ROOT/"examples"/name)
                with p.build() as a,p.build() as b:
                    a.run(t,trace=False);a.save_checkpoint(self.file)
                    b.restore_checkpoint(self.file)
                    self.assertEqual(state_digest(a),state_digest(b))
                    self.assertEqual(a.run(d),b.run(d))
                    self.assertEqual(state_digest(a),state_digest(b))
    def test_fractional_clock_random_restore(self):
        p=Project.new(self.root/"p").add("clock","clk",frequency="3MHz",jitter="5ps",seed=17)
        p.add("counter","count",width=64).connect("clk.out","count.clk")
        p.add("noise","noise",seed=99).connect("clk.out","noise.clk")
        with p.build() as a,p.build() as b:
            a.step("clk",11);a.save_checkpoint(self.file);b.restore_checkpoint(self.file)
            self.assertEqual(a.run("10us"),b.run("10us"))
    def test_snapshot_with_pending_mmio(self):
        p=Project.load(ROOT/"examples/mmio").clone(self.root/"mmio")
        p.edit("cpu",checkpoint="stateless").save()
        with p.build(trust=True) as a,p.build(trust=True) as b:
            a.run("25ns");self.assertTrue(a.tasks["cpu"]["pending"])
            a.save_checkpoint(self.file);b.restore_checkpoint(self.file)
            self.assertEqual(a.run("100ns"),b.run("100ns"))
            self.assertEqual(a.transactions(),b.transactions())
            self.assertEqual(a.tasks,b.tasks)
    def test_python_state_hooks_and_refusal(self):
        source=self.root/"m.py"
        source.write_text("n=0\ndef evaluate(a,b,t,old,p):\n    global n\n    n+=1\n    return n\n")
        p=Project.new(self.root/"p").add("clock","clk",period="10ns")
        p.add("real_constant","zero",value=0)
        p.import_source("python_state","m",source,width=8).connect("clk.out","m.clk")
        p.connect("zero.out","m.a").connect("zero.out","m.b").save()
        with p.build(trust=True) as a:
            a.step("clk")
            with self.assertRaisesRegex(ValidationError,"without explicit state contract"):a.save_checkpoint(self.file)
        model=p.root/p.data["nodes"][-1]["params"]["source"]
        model.write_text(source.read_text()+"\ndef save_state():return n\ndef load_state(x):\n    global n\n    n=x\n")
        with p.build(trust=True) as a,p.build(trust=True) as b:
            a.step("clk",5);a.save_checkpoint(self.file);b.restore_checkpoint(self.file)
            self.assertEqual(a.run("60ns"),b.run("60ns"))
            self.assertEqual(a.peek("m"),11)
    def test_c_model_state_hooks(self):
        source=self.root/"m.c"
        source.write_text('#include "jem.h"\n#include <string.h>\nstatic uint64_t n;\nuint64_t jem_evaluate(uint64_t a,uint64_t b,uint64_t t,uint64_t old,uint64_t p){return ++n;}\nsize_t jem_state_size(void){return sizeof n;}\nint jem_save_state(void *p,size_t z){memcpy(p,&n,z);return 0;}\nint jem_load_state(const void *p,size_t z){memcpy(&n,p,z);return 0;}\n')
        p=Project.new(self.root/"p").add("clock","clk",period="10ns").add("constant","zero",width=8,value=0)
        p.import_source("processor","m",source,width=8).connect("clk.out","m.clk").connect("zero.out","m.a").connect("zero.out","m.b").save()
        with p.build(trust=True) as a,p.build(trust=True) as b:
            a.step("clk",5);a.save_checkpoint(self.file);b.restore_checkpoint(self.file)
            self.assertEqual(a.run("60ns"),b.run("60ns"))
    def test_replay_mixed_and_integrity(self):
        p=Project.load(ROOT/"examples/mmio")
        with p.build(trust=True,record=True) as s:
            s.run("25ns");s.transact("control_bus" if "control_bus" in s.bus.buses else next(iter(s.bus.buses)),"read",0)
            s.until({"signal":"cpu","op":"change"},"100ns",watch=["control"])
            s.save_record(self.file)
        doc=read(self.file,"record");self.assertTrue(replay(p,doc,True)["passed"])
        doc["callbacks"][0]["request"]["task"]["time_ps"]+=1
        with self.assertRaisesRegex(ValidationError,"replay callback mismatch"):replay(p,doc,True)
        artifact=json.loads(self.file.read_text());artifact["payload"]["time_ps"]+=1;self.file.write_text(json.dumps(artifact))
        with self.assertRaisesRegex(ValidationError,"integrity"):read(self.file,"record")
    def test_tcp_record_replay_offline(self):
        ready=queue.Queue()
        def handler(r):
            return {} if r["op"]=="reset" else {"outputs":{"out":r["time_ps"]/1000}}
        thread=threading.Thread(target=serve_model,args=(handler,),kwargs={"port":0,"once":True,"ready":ready.put},daemon=True)
        thread.start()
        p=Project.new(self.root/"p").add("clock","clk",period="10ns").add("tcp_component","remote",inputs={},port=ready.get(timeout=3))
        p.connect("clk.out","remote.clk")
        with p.build(trust=True,record=True) as sim:
            sim.run("20ns");sim.step("clk",2);sim.save_record(self.file)
        thread.join(timeout=2);self.assertFalse(thread.is_alive())
        self.assertTrue(replay(p,read(self.file,"record"),True)["passed"])
    def test_debug_comparison_and_session(self):
        p=Project.load(ROOT/"examples/digital").clone(self.root/"p")
        w=Workspace(p.root)
        try:
            r=w.dispatch("until",{"condition":{"signal":"count","op":"eq","value":5},"duration":"100ns","watch":["clk"],"history":3})
            self.assertEqual(r["time_ps"],50000);self.assertTrue(r["matched"]);self.assertGreater(r["history_dropped"],0)
            self.assertEqual(w.dispatch("state_inspect",{"signal":"count"})["raw"],5)
            w.dispatch("checkpoint_save",{"name":"saved"});w.dispatch("run",{"duration":"20ns"})
            w.dispatch("checkpoint_restore",{"name":"saved"});self.assertEqual(w.sim.peek("count"),5)
            w.dispatch("record_start",{"reset":True});w.dispatch("step",{"clock":"clk","edges":2});w.dispatch("record_save",{"name":"rec"})
            self.assertTrue(replay(p,read(p.root/"runs/rec.json","record"))["passed"])
        finally:w.close()
        rows=[{"time_ps":0,"count":2**8-1}];bad=[{"time_ps":0,"count":2**8-2}]
        self.assertTrue(compare(p,rows,rows,1,1)["passed"])
        self.assertEqual(compare(p,rows,bad,1,1)["failed"],1)
    def test_identity_reject_changed_project(self):
        p=Project.load(ROOT/"examples/digital").clone(self.root/"p")
        with p.build() as a:a.run("23ns");a.save_checkpoint(self.file)
        p.edit("count",increment=2).save()
        with p.build() as b:
            with self.assertRaisesRegex(ValidationError,"identity mismatch"):b.restore_checkpoint(self.file)
            self.assertEqual(b.time_ps,0)
