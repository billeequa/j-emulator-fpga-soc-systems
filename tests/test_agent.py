"""Agent interface contracts: transactions, discovery, measurements and shared sessions."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from jem import CATALOG, Project, ValidationError
from jem.agent_edit import apply, EditError
from jem.agent_graph import GraphIndex, diagnose, connection, fingerprint, suggestions
from jem.measurement import acquire, evaluate
from jem.metadata import block
from jem.session import call, peers
from jem.cli import demo

OPS=[
    {"op":"add","kind":"clock","id":"clk","params":{"period":"10ns"}},
    {"op":"add","kind":"counter","id":"ct","params":{"width":8}},
    {"op":"connect","from":"clk.out","to":"ct.clk"}]

class TestAgent(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()
    def cli(self,*args):
        result=subprocess.run([sys.executable,"-m","jem",*map(str,args)],capture_output=True,text=True)
        return result.returncode,json.loads(result.stdout)
    def test_batch_create_preview_commit_and_stale(self):
        dest=self.root/"build_project"
        d={"operations":OPS,"expected_revision":0}
        r=apply(dest,d,create="small",dry_run=True)
        self.assertFalse(dest.exists());self.assertTrue(r["validation"]["valid"]);self.assertFalse(r["applied"])
        r=apply(dest,d,create="small")
        self.assertEqual((r["revision_after"],Project.load(dest).data["revision"]),(1,1))
        before=(dest/"project.json").read_bytes()
        with self.assertRaises(EditError):apply(dest,{"operations":[{"op":"remove","id":"clk"}]})
        self.assertEqual((dest/"project.json").read_bytes(),before)
        with self.assertRaises(EditError):apply(dest,d)
        r=apply(dest,{"operations":[{"op":"add","kind":"constant","id":"n","params":{"value":1}}]})
        self.assertEqual(r["changes"]["nodes"]["added"],["n"])
    def test_batch_source_staging_rollback(self):
        p=demo(self.root/"p").save()
        src=self.root/"m.v";src.write_text("module m(input a,output y);assign y=a;endmodule")
        op={"op":"import","kind":"verilog","id":"h","source":str(src)}
        before=p.path.read_bytes()
        with self.assertRaises(EditError):apply(p.path,{"operations":[op]})
        self.assertEqual(p.path.read_bytes(),before);self.assertFalse((p.root/"src/fpga/h.v").exists())
        ops=[op,{"op":"add","kind":"constant","id":"s","params":{"width":1}},{"op":"connect","from":"s.out","to":"h.a"}]
        r=apply(p.path,{"operations":ops},dry_run=True)
        self.assertEqual(r["files_added"],["src/fpga/h.v"]);self.assertFalse((p.root/"src/fpga/h.v").exists())
        apply(p.path,{"operations":ops})
        self.assertTrue((p.root/"src/fpga/h.v").exists())
        self.assertIn("src/fpga/h.v",fingerprint(Project.load(p.path))["authored_files"])
    def test_diagnostics_multi_and_cli_connection(self):
        p=Project.new(self.root/"p").add("constant","c",width=4).add("add","a",width=8).add("register","r",width=8).connect("c.out","a.a").save()
        errors=diagnose(p)
        self.assertFalse(errors["valid"])
        self.assertIn("WIDTH_MISMATCH",{d["code"] for d in errors["diagnostics"]})
        self.assertGreaterEqual(sum(d["code"]=="UNCONNECTED_INPUT" for d in errors["diagnostics"]),3)
        before=p.path.read_bytes()
        rc,r=self.cli("connect",p.root,"c.out","r.a")
        self.assertEqual(rc,2);self.assertEqual(r["diagnostics"][0]["code"],"WIDTH_MISMATCH");self.assertEqual(before,p.path.read_bytes())
        rc,r=self.cli("connect",p.root,"c.out","r.a","--dry-run")
        self.assertEqual(rc,1);self.assertFalse(r["result"]["compatible"])
    def test_discovery_graph_and_guide(self):
        for kind in CATALOG:
            r=block(kind)
            self.assertIn("parameter_schema",r)
            if kind not in ("verilog","verilog_seq","subsystem"):self.assertIn("interface",r,kind)
        p=demo(self.root/"p")
        idx=GraphIndex(p);r=idx.search("count")
        self.assertEqual(r["signals"][0]["clock_domains"],["clk"])
        path=idx.path("capture",depth=4)
        self.assertIn("count",{n["signal"] for n in path["nodes"]})
        self.assertIn("count.out",suggestions(p,"capture.a")["compatible_type_only"])
        rc,r=self.cli("agent-guide","--commands")
        self.assertEqual(rc,0);self.assertIn("apply",r["result"]["commands"]);self.assertIn("Output contract",r["result"]["text"])
    def test_measurements_and_preflight(self):
        p=demo(self.root/"p")
        config={"bindings":{"x":"count"},"duration":"40ns","sample_period":"10ns","measurements":[
            {"id":"peak","metric":"maximum","expression":"x","maximum":4},
            {"id":"settle","metric":"settling_time_ps","expression":"x","target":4,"tolerance":0,"maximum":40000},
            {"id":"fault","metric":"first_violation_ps","expression":"x","upper":4}]}
        with p.build() as sim:
            bad=json.loads(json.dumps(config));bad["measurements"][0]["window"]={"start":"50ns"}
            with self.assertRaises(ValidationError):acquire(sim,bad)
            self.assertEqual(sim.time_ps,0)
            rows,result=acquire(sim,config)
        self.assertTrue(result["passed"]);self.assertEqual([m["value"] for m in result["measurements"]],[4,40000,None])
        config["measurements"][0]["maximum"]=3
        self.assertFalse(evaluate(config,rows)["passed"])
        q={"bindings":{"x":"raw"},"decode":{"x":{"width":16,"fraction":14,"signed":True}},
            "measurements":[{"id":"min","metric":"minimum","expression":"x","minimum":-1}]}
        self.assertEqual(evaluate(q,[{"time_ps":0,"raw":49152}])["measurements"][0]["value"],-1)
    def test_browser_cli_shared_session(self):
        p=demo(self.root/"p").save()
        process=subprocess.Popen([sys.executable,"-m","jem","session",str(p.root),"--port","0"],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            line=process.stdout.readline()
            self.assertIn("J-Emulator:",line)
            port=int(line.strip().rsplit(":",1)[1])
            r=call(port,"run",{"duration":"20ns","probes":["count"],"sample_period":"10ns","compact":True})
            self.assertEqual(r["samples"],3);self.assertNotIn("trace",r)
            self.assertEqual(call(port,"peek",{"signals":["count"]})["values"]["count"],2)
            r=call(port,"measure",{"last_capture":True,"definition":{"bindings":{"x":"count"},"measurements":[{"id":"m","metric":"maximum","expression":"x"}]}})
            self.assertEqual(r["measurements"][0]["value"],2)
            with self.assertRaises(ValidationError):call(port,"apply",{"definition":{"operations":[{"op":"remove","id":"clk"}]}})
            self.assertEqual(call(port,"state",{"compact":True})["time_ps"],20000)
        finally:
            process.terminate();process.wait(timeout=5);process.stdout.close();process.stderr.close()
    def test_managed_peer_and_profile(self):
        p=Project.new(self.root/"p").add("clock","clk",period="10ns").save()
        src=p.root/"src/environment/peer.py";src.write_text("import time\nprint('READY',flush=True)\ntime.sleep(60)\n")
        (p.root/"experiments/services.json").write_text(json.dumps({"services":[{"id":"p","source":"src/environment/peer.py","ready":"READY"}]}))
        with self.assertRaises(ValidationError):
            with peers(p):pass
        with peers(p,trust=True) as ids:self.assertEqual(len(ids),1)
        self.assertIn("READY",(p.root/"runs/services/p.log").read_text())
        source=p.root/"src/environment/model.py";source.write_text("def evaluate(a,b,t,old,p): return a+b\n")
        p.add("real_constant","a",value=1).add("real_constant","b",value=2).add("python_state","x",source="src/environment/model.py").connect("a.out","x.a").connect("b.out","x.b").connect("clk.out","x.clk")
        with p.build(trust=True) as sim:
            sim.run("30ns",trace=False,profile=True)
            self.assertEqual(sim.last_run["callback_profile"]["nodes"][0]["calls"],3)

if __name__=="__main__":unittest.main()
