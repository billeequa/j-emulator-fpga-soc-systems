"""Formal SPEC.md §11 acceptance tests for installation, clients, and project portability (A01–A03)."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from jem import Project
from jem.agent_graph import executable_identity, layout
from jem.webserver import Workspace
from tests._acceptance import record

ROOT = Path(__file__).resolve().parents[1]


class AcceptanceProjectTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_a01_offline_dependency_light_headless_run(self):
        """A01: Build and run headless offline using only Python stdlib and a C11 compiler."""
        # Run in an isolated Python subprocess without third-party site packages (-S is too
        # strict for stdlib pathlib/encodings on some setups, so check sys.modules against stdlib).
        code = (
            "import json, sys\n"
            "before = set(sys.modules)\n"
            "from pathlib import Path\n"
            "import jem\n"
            "p = jem.Project.load(Path('examples/digital'))\n"
            "with p.build() as sim:\n"
            "    s = sim.step('clk', 4)\n"
            "added = sorted(\n"
            "    m.split('.')[0] for m in (set(sys.modules) - before)\n"
            "    if m.split('.')[0] not in sys.stdlib_module_names\n"
            "    and not m.startswith(('_', 'jem'))\n"
            ")\n"
            "print(json.dumps({'count': s['values']['count'], 'time_ps': s['time_ps'], 'non_stdlib': added}))\n"
        )
        res = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True)
        obs = json.loads(res.stdout)
        self.assertEqual(obs["count"], 4)
        self.assertEqual(obs["time_ps"], 40000)
        self.assertEqual(obs["non_stdlib"], [])
        rec = record(
            "A01",
            configuration={"example": "examples/digital", "edges": 4, "headless": True},
            expected={"count": 4, "time_ps": 40000, "third_party_modules": []},
            observed=obs,
            status="partial",
            limitations=["Clean-host verification currently covers Linux/Windows CI; broader OS matrix remains incremental."],
        )
        self.assertEqual(rec["spec_id"], "A01")

    def test_a02_client_construction_equivalence_and_layout_invariance(self):
        """A02: Python, CLI, browser Workspace API, and restricted Verilog build equivalent 1,2,3,4 counters."""
        # 1. Python API
        py_proj = Project.new(self.root / "py_counter")
        py_proj.add("clock", "clk", period="10ns").add("counter", "count", width=8)
        py_proj.connect("clk.out", "count.clk").save()

        # 2. CLI batch apply
        ops_path = self.root / "ops.json"
        ops_path.write_text(json.dumps({
            "schema": 1,
            "operations": [
                {"op": "add", "kind": "clock", "id": "clk", "params": {"period": "10ns"}},
                {"op": "add", "kind": "counter", "id": "count", "params": {"width": 8}},
                {"op": "connect", "from": "clk.out", "to": "count.clk"},
            ],
        }))
        cli_dir = self.root / "cli_counter"
        subprocess.run(
            [sys.executable, "-m", "jem", "apply", str(cli_dir), str(ops_path), "--create", "unconstrained"],
            cwd=ROOT, capture_output=True, text=True, check=True,
        )
        cli_proj = Project.load(cli_dir)

        # 3. Browser shared Workspace API save
        web_dir = self.root / "web_counter"
        Project.new(web_dir).save()
        w = Workspace(web_dir)
        self.addCleanup(w.close)
        draft = copy.deepcopy(Project.load(web_dir).data)
        draft["nodes"] = [
            {"id": "clk", "kind": "clock", "device": None, "params": {"period": "10ns"}, "x": 120, "y": 90},
            {"id": "count", "kind": "counter", "device": "fpga0", "params": {"width": 8}, "x": 420, "y": 210},
        ]
        draft["connections"] = [{"from": "clk.out", "to": "count.clk"}]
        w.dispatch("save", {"project": draft})
        web_proj = Project.load(web_dir)

        # 4. Restricted Verilog counter
        v_src = self.root / "counter.v"
        v_src.write_text(
            "module counter8(input clk, output reg [7:0] out);\n"
            "  always @(posedge clk) out <= out + 8'd1;\n"
            "endmodule\n"
        )
        hdl_proj = Project.new(self.root / "hdl_counter")
        hdl_proj.add("clock", "clk", period="10ns")
        hdl_proj.import_source("verilog_seq", "count", v_src)
        hdl_proj.connect("clk.out", "count.clk").save()

        # All three graph clients agree on canonical executable identity.
        id_py = executable_identity(py_proj)["executable_identity"]
        id_cli = executable_identity(cli_proj)["executable_identity"]
        id_web = executable_identity(web_proj)["executable_identity"]
        self.assertEqual(id_py, id_cli)
        self.assertEqual(id_py, id_web)

        def step4(proj):
            with Project.load(proj.root).build() as sim:
                return [sim.step("clk")["values"]["count"] for _ in range(4)]

        traces = {
            "python": step4(py_proj),
            "cli": step4(cli_proj),
            "browser_api": step4(web_proj),
            "verilog": step4(hdl_proj),
        }
        for name, seq in traces.items():
            self.assertEqual(seq, [1, 2, 3, 4], name)

        # Layout changes leave traces and executable identity unchanged.
        layout(py_proj).save()
        self.assertEqual(executable_identity(Project.load(py_proj.root))["executable_identity"], id_py)
        self.assertEqual(step4(py_proj), [1, 2, 3, 4])

        rec = record(
            "A02",
            configuration={"clients": ["python", "cli", "browser_api", "verilog"], "edges": 4},
            expected={"canonical_clients_equal": True, "sequence": [1, 2, 3, 4], "layout_invariant": True},
            observed={"traces": traces, "executable_identity_match": True},
            status="partial",
            limitations=[
                "Browser undo/redo, explicit port-exposure editor, and manual visual GUI acceptance remain for v0.9.2."
            ],
        )
        self.assertEqual(rec["spec_id"], "A02")

    def test_a03_generated_hierarchy_detachment_and_portability(self):
        """A03: Static subsystem portability works; parameterized generator provenance/detachment tracked as v0.9.2 blocker."""
        src = Project.load(ROOT / "examples/storage")
        moved = src.clone(self.root / "relocated_copy")
        self.assertTrue((moved.root / "components/buffer.json").is_file())
        with src.build() as s1, Project.load(moved.root).build() as s2:
            t1 = s1.run("50ns", ["buffer.level", "memory"])
            t2 = s2.run("50ns", ["buffer.level", "memory"])
            self.assertEqual(t1, t2)

        rec = record(
            "A03",
            configuration={"reused_fixture": "examples/storage", "cloned_to": str(moved.root)},
            expected="4 generated channels, graphical override, 1 detached channel, portable copy with intact generator",
            observed={"static_subsystem_clone_trace_match": True, "parameterized_generators": False, "detachment": False},
            status="blocked",
            limitations=[
                "v0.9.2 blocker: parameterized component definitions are not yet implemented in jem/hierarchy.py.",
                "v0.9.2 blocker: Python generator provenance metadata and single-instance detachment are not yet implemented.",
                "v0.9.2 blocker: versioned schema migrations and portable archive bundle export/import are not yet implemented.",
            ],
        )
        self.assertEqual(rec["status"], "blocked")
        self.assertGreaterEqual(len(rec["limitations"]), 3)


if __name__ == "__main__":
    unittest.main()
