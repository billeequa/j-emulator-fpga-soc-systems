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
                    with urlopen(url+route,timeout=5) as r:return r.read()
                html=get("/").decode()
                token=re.search(r'name="jem-token" content="([^"]+)"',html)[1]
                self.assertIn(b"function render",get("/app.js"))
                self.assertIn(b".workspace",get("/style.css"))
                def post(route,body,authorized=True):
                    headers={"Content-Type":"application/json","Origin":url,"X-Jem-Token":token if authorized else "wrong"}
                    request=Request(url+"/api/"+route,data=json.dumps(body).encode(),headers=headers)
                    with urlopen(request,timeout=10) as r:return json.load(r)["result"]
                project=json.loads(get("/api/project"))["result"]["project"]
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

if __name__=="__main__":unittest.main()
