"""Exercise the local browser service with stdlib HTTP clients."""
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from jem.cli import demo

class TestWeb(unittest.TestCase):
    def test_local_api_save_run_step_and_stale_revision(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"web.json"
            demo(path).save()
            process=subprocess.Popen([sys.executable,"-m","jem","serve",str(path),"--port","0"],
                                     stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
            try:
                url=process.stdout.readline().strip().split("J-Emulator: ")[1]
                def get(route):
                    with urlopen(url+route,timeout=5) as r:return r.read(),r.headers.get("Content-Type","")
                from jem import __version__
                raw_html,html_ct=get("/")
                self.assertIn("charset=utf-8",html_ct.lower())
                html=raw_html.decode("utf-8")
                self.assertIn(f"v{__version__}",html)
                self.assertIn(f"/style.css?v={__version__}",html)
                self.assertIn(f"/app.js?v={__version__}",html)
                self.assertNotIn("__VERSION__",html)
                self.assertIn(">−</button>",html)
                self.assertIn("<polygon",html)
                self.assertIn('id="trust" checked',html)
                self.assertIn('id="prefsBtn"',html)
                self.assertIn('id="canvasSizer"',html)
                self.assertIn('id="signalFilter"',html)
                for mojibake in ("âˆ’","â–¶","â†¶","â†·","Â·"):
                    self.assertNotIn(mojibake,html)
                token=re.search(r'name="jem-token" content="([^"]+)"',html)[1]
                js_bytes,js_ct=get(f"/app.js?v={__version__}")
                css_bytes,css_ct=get(f"/style.css?v={__version__}")
                self.assertIn("charset=utf-8",js_ct.lower())
                self.assertIn("charset=utf-8",css_ct.lower())
                self.assertIn(b"function render",js_bytes)
                self.assertIn(b"BLOCK_CATEGORIES",js_bytes)
                self.assertIn(b"preferencesDialog",js_bytes)
                self.assertIn(b".workspace",css_bytes)
                self.assertIn(b'data-theme="paper"',css_bytes)
                # Ensure static web assets never hardcode a semver/release string that could go stale.
                web_dir=Path(__file__).resolve().parents[1]/"jem"/"web"
                for asset in ("index.html","app.js","style.css"):
                    text=(web_dir/asset).read_text(encoding="utf-8")
                    self.assertNotIn(__version__,text)
                    self.assertNotRegex(text,r"(?<![.\d])\bv?\d+\.\d+\.\d+\b(?!\.\d)")
                def post(route,body,authorized=True):
                    headers={"Content-Type":"application/json","Origin":url,"X-Jem-Token":token if authorized else "wrong"}
                    request=Request(url+"/api/"+route,data=json.dumps(body).encode(),headers=headers)
                    with urlopen(request,timeout=10) as r:return json.load(r)["result"]
                proj_payload=json.loads(get("/api/project")[0])["result"]
                self.assertEqual(proj_payload["version"],__version__)
                project=proj_payload["project"]
                self.assertTrue(post("check",{})["resources"])
                before=path.read_bytes()
                draft=json.loads(json.dumps(project))
                draft["devices"]["fpga0"]["resources"]["logic"]=1
                self.assertTrue(post("check",{"project":draft})["warnings"])
                self.assertEqual(path.read_bytes(),before)
                self.assertEqual(post("step",{"clock":"clk","edges":2})["final"]["values"]["count"],2)
                self.assertEqual(post("run",{"duration":"20ns"})["final"]["values"]["count"],4)
                with self.assertRaises(HTTPError) as denied: post("reset",{},False)
                denied.exception.close()
                self.assertEqual(denied.exception.code,403)
                project["nodes"][2]["params"]["value"]=5
                saved=post("save",{"project":project})
                self.assertEqual(saved["revision"],project["revision"]+1)
                self.assertEqual(post("step",{"clock":"clk","edges":1})["final"]["values"]["mask"],5)
                with self.assertRaises(HTTPError) as stale:post("save",{"project":project})
                stale.exception.close()
                post("reset",{})
            finally:
                process.terminate();process.wait(timeout=5)
                process.stdout.close()

    def test_serve_default_workspace_auto_creates_demo(self):
        with tempfile.TemporaryDirectory() as directory:
            env = {**__import__("os").environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
            process = subprocess.Popen(
                [sys.executable, "-m", "jem", "serve", "--port", "0"],
                cwd=directory,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
            )
            try:
                line = process.stdout.readline().strip()
                self.assertTrue(line.startswith("J-Emulator: http://127.0.0.1:"), line)
                url = line.split("J-Emulator: ")[1]
                with urlopen(url + "/api/project", timeout=5) as r:
                    data = json.load(r)
                self.assertTrue(data["ok"])
                self.assertEqual(data["result"]["project"]["name"], "demo")
                self.assertTrue((Path(directory) / "workspace" / "demo" / "project.json").is_file())
            finally:
                process.terminate(); process.wait(timeout=5)
                process.stdout.close()

    def test_workspace_project_switching_readonly_examples_and_file_apis(self):
        from jem import Project, ValidationError
        from jem.webserver import Workspace
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            # Populate a synthetic workspace + examples layout under root.
            demo(root / "workspace" / "scratch", "small").save()
            ex = demo(root / "examples" / "sample_ex", "small")
            (ex.root / "src" / "fpga").mkdir(parents=True, exist_ok=True)
            (ex.root / "src" / "fpga" / "logic.v").write_text(
                "module logic1(input [7:0] a, output [7:0] out); assign out = a; endmodule\n"
            )
            ex.save()

            w = Workspace(root / "workspace" / "scratch", root=root)
            self.addCleanup(w.close)

            # List projects sees both workspace/scratch (editable) and examples/sample_ex (read-only).
            listed = w.dispatch("project_list", {})
            by_path = {p["path"]: p for p in listed["projects"]}
            self.assertIn("workspace/scratch", by_path)
            self.assertIn("examples/sample_ex", by_path)
            self.assertFalse(by_path["workspace/scratch"]["read_only"])
            self.assertTrue(by_path["examples/sample_ex"]["read_only"])

            # Switch to read-only example: can run & read files, cannot save or write files.
            sw = w.dispatch("project_switch", {"path": "examples/sample_ex"})
            self.assertTrue(sw["read_only"])
            self.assertEqual(w.dispatch("step", {"clock": "clk", "edges": 2})["final"]["values"]["count"], 2)
            fl = w.dispatch("file_list", {})
            self.assertTrue(fl["read_only"])
            file_paths = [f["path"] for f in fl["files"]]
            self.assertIn("project.json", file_paths)
            self.assertIn("src/fpga/logic.v", file_paths)
            rd = w.dispatch("file_read", {"path": "src/fpga/logic.v"})
            self.assertTrue(rd["read_only"])
            self.assertIn("module logic1", rd["text"])

            for action, payload in (
                ("save", {"project": Project.load(ex.path).data}),
                ("file_write", {"path": "src/fpga/logic.v", "text": "// nope\n", "hash": rd["hash"], "revision": rd["revision"]}),
                ("file_create", {"path": "src/fpga/new.v", "text": ""}),
                ("plot_save", {"name": "p1", "definition": {"bindings": {"c": "count"}}}),
            ):
                with self.assertRaises(ValidationError) as ctx:
                    w.dispatch(action, payload)
                self.assertEqual(getattr(ctx.exception, "code", None), "READ_ONLY_PROJECT")

            # Clone read-only example into workspace -> switches to editable copy.
            cl = w.dispatch("project_clone", {"source": "examples/sample_ex", "name": "my_clone"})
            self.assertFalse(cl["read_only"])
            self.assertEqual(cl["project"], "workspace/my_clone")

            # Create a new file, read it, edit it, and verify stale-hash conflict protection.
            created = w.dispatch("file_create", {"path": "src/fpga/custom.v", "text": "module c(input a, output out); assign out = ~a; endmodule\n"})
            self.assertEqual(created["path"], "src/fpga/custom.v")
            w.dispatch("step", {"clock": "clk", "edges": 3})
            self.assertEqual(w.sim.time_ps, 30000)

            rd2 = w.dispatch("file_read", {"path": "src/fpga/custom.v"})
            self.assertFalse(rd2["read_only"])
            wr = w.dispatch("file_write", {
                "path": "src/fpga/custom.v",
                "text": "module c(input a, output out); assign out = a; endmodule\n",
                "hash": rd2["hash"],
                "revision": rd2["revision"],
            })
            self.assertIn("stale_reason", wr)
            self.assertIsNone(w.sim)  # Executable source write invalidated active sim

            # Stale hash/revision must be rejected.
            with self.assertRaisesRegex(ValidationError, "changed on disk"):
                w.dispatch("file_write", {"path": "src/fpga/custom.v", "text": "x", "hash": rd2["hash"], "revision": rd2["revision"]})

            # Path traversal rejected.
            with self.assertRaises(ValidationError):
                w.dispatch("file_read", {"path": "../scratch/project.json"})
            with self.assertRaises(ValidationError):
                w.dispatch("project_switch", {"path": "../outside"})

            # Create a brand new project in workspace/.
            nw = w.dispatch("project_new", {"name": "fresh_lab", "profile": "small", "template": "blank"})
            self.assertEqual(nw["project"], "workspace/fresh_lab")
            self.assertFalse(nw["read_only"])
            self.assertEqual(Project.load(w.path).data["nodes"], [])

if __name__=="__main__":unittest.main()
