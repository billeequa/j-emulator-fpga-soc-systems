"""Local, optional browser interface. No dependencies outside the stdlib."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import secrets
from .project import Project, ValidationError, CATALOG, PROFILES
from .sim import Simulation

ASSETS=Path(__file__).with_name("web")
class Workspace:
    def __init__(self,path):
        self.path=Path(path).resolve()
        self.sim=None
        self.revision=None
    def close(self):
        if self.sim: self.sim.close()
        self.sim=None
        self.revision=None
    def dispatch(self,action,body):
        p=Project.load(self.path)
        if action=="save":
            data=body["project"]
            if data.get("revision")!=p.data.get("revision"): raise ValidationError("Project changed on disk; reload before saving")
            # Incomplete graphs are valid drafts; basic shape must still be valid.
            if data.get("schema")!=1 or not isinstance(data.get("nodes"),list) or not isinstance(data.get("connections"),list) or not isinstance(data.get("devices"),dict):
                raise ValidationError("Invalid project document")
            p=Project(self.path,data); p.save(); self.close(); return p.data
        if action=="check": return p.check()
        if action=="reset":
            self.close(); return {"time_ps":0,"values":{}}
        if action in ("run","step","set"):
            rev=p.data["revision"]
            if not self.sim or self.revision!=rev:
                self.close(); self.sim=p.build(trust=body.get("trust") is True); self.revision=rev
            assert self.sim
            if action=="step": return {"final":self.sim.step(body["clock"],body.get("edges",1))}
            if action=="set":
                self.sim.set(body["id"],body["value"]); return {"final":self.sim.state()}
            return {"trace":self.sim.run(body.get("duration","100ns"),body.get("probes"),max_events=20_000),"final":self.sim.state()}
        raise ValidationError("Unknown action")
def serve(path,port=8765):
    workspace=Workspace(path)
    # Fail before binding if the document is missing or malformed.
    Project.load(path)
    token=secrets.token_urlsafe(32)
    class Handler(BaseHTTPRequestHandler):
        def local(self):
            return self.headers.get("Host") in {f"127.0.0.1:{self.server.server_port}",f"localhost:{self.server.server_port}"}
        def reply(self,obj,status=200,mime="application/json"):
            data=json.dumps(obj,allow_nan=False).encode() if mime=="application/json" else obj
            self.send_response(status); self.send_header("Content-Type",mime)
            self.send_header("Content-Length",str(len(data)))
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("Content-Security-Policy","default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'")
            self.end_headers(); self.wfile.write(data)
        def do_GET(self):
            if not self.local(): return self.reply({"ok":False,"error":"Invalid host"},403)
            try:
                if self.path=="/":
                    return self.reply((ASSETS/"index.html").read_text().replace("__TOKEN__",token).encode(),mime="text/html; charset=utf-8")
                if self.path in ("/app.js","/style.css"):
                    return self.reply((ASSETS/self.path[1:]).read_bytes(),mime="application/javascript" if self.path.endswith(".js") else "text/css")
                if self.path=="/api/project":
                    return self.reply({"ok":True,"result":{"project":Project.load(workspace.path).data,"catalog":{k:{"ports":v[1],"workspace":v[2]} for k,v in CATALOG.items()},"profiles":PROFILES}})
                self.reply({"ok":False,"error":"Not found"},404)
            except Exception as e: self.reply({"ok":False,"error":str(e)},400)
        def do_POST(self):
            if not self.local() or self.headers.get("X-Jem-Token")!=token or self.headers.get("Origin")!=f"http://{self.headers.get('Host')}":
                return self.reply({"ok":False,"error":"Invalid session"},403)
            try:
                if not self.path.startswith("/api/"): raise ValidationError("Unknown endpoint")
                n=int(self.headers.get("Content-Length","0"))
                if not 0<n<=2_000_000: raise ValidationError("Invalid request size")
                body=json.loads(self.rfile.read(n))
                result=workspace.dispatch(self.path[5:],body)
                self.reply({"ok":True,"result":result})
            except Exception as e:
                self.reply({"ok":False,"error":str(e)},400)
    server=HTTPServer(("127.0.0.1",port),Handler)
    print(f"J-Emulator: http://127.0.0.1:{server.server_port}",flush=True)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: workspace.close(); server.server_close()
