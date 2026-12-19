"""Project folders, MMIO permissions, timing and native task ABI."""
import tempfile
import unittest
from pathlib import Path
from jem import Project, ValidationError
from jem.mmio import OK, UNMAPPED, ALIGNMENT, ACCESS
ROOT=Path(__file__).resolve().parents[1]

class TestMMIO(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()

    def test_task_and_coincident_write(self):
        p=Project.load(ROOT/"examples/mmio")
        with p.build(trust=True) as sim:
            sim.run("29ns")
            self.assertEqual(sim.peek("control"),0)
            self.assertEqual(sim.peek("latched"),0)
            # Processor issued at 24 ns; bus completes exactly on a fabric edge.
            sim.run("1ns")
            self.assertEqual(sim.peek("control"),42)
            self.assertEqual(sim.peek("latched"),42)
            sim.run("120ns")
            self.assertTrue(sim.tasks["cpu"]["halted"])
            self.assertEqual(sim.peek("cpu"),42)
            self.assertEqual(sim.peek("flags"),12)
            self.assertEqual([r["time_ps"] for r in sim.transactions()["records"]],[30000,54000,78000,102000])

    def map(self):
        p=Project.new(self.root/"project").add_bus("io","7ns")
        p.add("mmio_register","cfg",initial=4,width=8)
        p.add("mmio_register","clear",initial=9,width=8)
        p.add("mmio_register","flags",initial=15,width=8)
        p.add("mmio_register","command",initial=0,width=8)
        p.add("constant","sensor",value=123,width=8)
        p.map_register("io","0x1000","cfg","rw").map_register("io",0x1004,"clear","rc")
        p.map_register("io",0x1008,"sensor","ro").map_register("io",0x100c,"flags","w1c")
        p.map_register("io",0x1010,"command","wo")
        return p

    def test_permissions_and_alignment(self):
        with self.map().build() as s:
            self.assertEqual(s.peek("clear"),9)
            self.assertEqual(s.registers()[1]["value"],9)  # no effect
            r=s.transact("io","read",0x1004);self.assertEqual(r,{"status":OK,"data":9,"time_ps":7000})
            self.assertEqual(s.peek("clear"),0)
            self.assertEqual(s.transact("io","write",0x100c,3)["status"],OK)
            self.assertEqual(s.peek("flags"),12)
            self.assertEqual(s.transact("io","write",0x100c,3)["status"],OK)
            self.assertEqual(s.peek("flags"),12)
            self.assertEqual(s.transact("io","write",0x1000,0x1ff)["status"],OK)
            self.assertEqual(s.peek("cfg"),255)
            self.assertEqual(s.transact("io","write",0x1008,0)["status"],ACCESS)
            self.assertEqual(s.transact("io","write",0x1008+0x100,1)["status"],UNMAPPED)
            self.assertEqual(s.transact("io","read",0x1001)["status"],ALIGNMENT)
            self.assertEqual(s.transact("io","write",0x1004,1)["status"],ACCESS)
            self.assertEqual(s.transact("io","write",0x1008,0)["status"],ACCESS)
            self.assertEqual(s.transact("io","write",0x1010,77)["status"],OK)
            self.assertEqual(s.peek("command"),77)
            self.assertEqual(s.transact("io","read",0x1010)["status"],ACCESS)
            self.assertEqual(s.transact("io","read",0x100c)["data"],12)
            self.assertEqual(s.transact("io","read",0x1004)["data"],0)
            self.assertEqual(s.transact("io","write",0x1008,1)["status"],ACCESS)


    def test_map_validation(self):
        p=self.map()
        with self.assertRaisesRegex(ValidationError,"aligned"):p.map_register("io",0x1001,"cfg")
        with self.assertRaisesRegex(ValidationError,"unique"):p.map_register("io",0x1000,"cfg")
        p.map_register("io",0x2000,"sensor","rw")
        with self.assertRaisesRegex(ValidationError,"mmio_register"):p.check()

    def test_task_arbitration_and_error(self):
        path=self.root/"main.c"
        path.write_text('#include "jem.h"\nvoid jem_task(const JemTaskInput *in,JemTaskOutput *out){ if(in->first){out->operation=JEM_WRITE;out->address=(uint32_t)in->param;out->value=7;}else{out->operation=JEM_HALT;out->output=in->status;} }\n')
        p=Project.new(self.root/"sim").add_bus("io","15ns")
        p.add("clock","clk",period="10ns")
        p.add("mmio_register","reg",width=8)
        p.map_register("io",0x1000,"reg")
        # Reverse creation order; tie-break must be stable by ID.
        p.import_source("processor_mmio","z",path,bus="io",param=0x1001)
        p.import_source("processor_mmio","a",path,bus="io",param=0x1000)
        p.connect("clk.out","z.clk").connect("clk.out","a.clk").save()
        with p.build(trust=True) as s:
            s.run("20ns");self.assertTrue(s.tasks["a"]["pending"])
            s.run("50ns")
            logs=s.transactions()["records"]
            self.assertEqual([r["issuer"] for r in logs],["a","z"])
            self.assertEqual([r["time_ps"] for r in logs],[25000,40000])
            self.assertEqual(s.peek("reg"),7)
            self.assertEqual(s.peek("z"),ALIGNMENT)

    def test_folder_clone_and_header(self):
        p=Project.load(ROOT/"examples/mmio")
        clone=p.clone(self.root/"new-project")
        self.assertTrue((clone.root/"src/processor/main.c").is_file())
        self.assertTrue((clone.root/"experiments/smoke.py").is_file())
        self.assertEqual(clone.path.name,"project.json")
        header=clone.register_header("control_bus")
        self.assertIn("UINT32_C(0x00001000)",header.read_text())
        with clone.build(trust=True) as s:
            s.run("150ns");self.assertEqual(s.peek("cpu"),42)

    def test_browser_source_files_and_mmio(self):
        from jem.webserver import Workspace
        clone=Project.load(ROOT/"examples/mmio").clone(self.root/"work")
        w=Workspace(clone.root)
        try:
            original=w.dispatch("source_read",{"node":"cpu"})
            result=w.dispatch("source_write",{"node":"cpu","revision":original["revision"],"hash":original["hash"],
                                               "text":original["text"]+"\n/* Edited in browser */\n"})
            self.assertTrue((clone.root/original["source"]).read_text().endswith("/* Edited in browser */\n"))
            self.assertGreater(result["project"]["revision"],original["revision"])
            with self.assertRaisesRegex(ValidationError,"changed on disk"):
                w.dispatch("source_write",{"node":"cpu","revision":original["revision"],"hash":original["hash"],"text":original["text"]})
            data=w.dispatch("transact",{"bus":"control_bus","op":"write","address":0x1000,"value":55,"trust":True})
            self.assertEqual(data["result"]["time_ps"],6000)
            self.assertEqual(w.dispatch("registers",{})["registers"][0]["value"],55)
        finally:w.close()

    def test_sequential_verilog_and_sync_reset(self):
        src=self.root/"logic.v"
        src.write_text("module logic1(input clk, input [7:0] a,input [7:0] b,output reg [7:0] y); always @(posedge clk) y <= a + b; endmodule\n")
        p=Project.new(self.root/"seq")
        p.add("clock","clk").add("constant","a",value=4).add("constant","b",value=5)
        p.add("constant","reset",width=1,value=0).add("reset_counter","count",initial=1)
        p.import_source("verilog_seq","seq",src,width=8)
        p.connect("clk.out","seq.clk").connect("a.out","seq.a").connect("b.out","seq.b")
        p.connect("clk.out","count.clk").connect("reset.out","count.b").save()
        with p.build() as s:
            self.assertEqual(s.peek("seq"),0);s.step("clk");self.assertEqual(s.peek("seq"),9);self.assertEqual(s.peek("count"),2)
            s.set("reset",1);s.step("clk");self.assertEqual(s.peek("count"),1)
