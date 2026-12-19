"""Regressions for v0.8.6 hardening: identity separation, preflight, and diagnostics."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from jem import Project, ValidationError
from jem.accuracy import verify
from jem.agent_edit import apply
from jem.agent_graph import executable_identity, fingerprint, layout
from jem.cli import demo
from jem.execution import CallbackError, ExecutionLimit, PreflightError, RuntimeNumericError
from jem.repro import read, replay
from jem.webserver import Workspace

ROOT = Path(__file__).resolve().parents[1]


class HardeningTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def _cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "jem", *map(str, args)],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )

    def test_layout_save_preserves_live_session_and_checkpoints(self):
        """Moving a block or running layout increments revision without resetting time or state."""
        p = Project.load(ROOT / "examples/digital").clone(self.root / "digital")
        fp0 = fingerprint(p)
        w = Workspace(p.root)
        self.addCleanup(w.close)

        r4 = w.dispatch("step", {"clock": "clk", "edges": 4})
        self.assertEqual(r4["final"]["time_ps"], 40000)
        self.assertEqual(r4["final"]["values"]["count"], 4)

        # Move a block and save via the shared browser API.
        moved = copy.deepcopy(Project.load(p.root).data)
        moved["nodes"][0]["x"] += 120
        moved["nodes"][0]["y"] += 45
        saved = w.dispatch("save", {"project": moved})
        self.assertEqual(saved["revision"], moved["revision"] + 1)

        fp1 = fingerprint(Project.load(p.root))
        self.assertNotEqual(fp1["authoring_identity"], fp0["authoring_identity"])
        self.assertEqual(fp1["executable_identity"], fp0["executable_identity"])

        # Stepping once must advance from 40 ns -> 50 ns (count 4 -> 5), not reset to 10 ns.
        r5 = w.dispatch("step", {"clock": "clk", "edges": 1})
        self.assertEqual(r5["final"]["time_ps"], 50000)
        self.assertEqual(r5["final"]["values"]["count"], 5)
        self.assertNotIn("invalidated_previous_session", r5)

        # Auto-layout via batch apply also keeps executable identity and live state intact.
        res = w.dispatch("apply", {"definition": {"schema": 1, "operations": [{"op": "layout"}]}})
        self.assertTrue(res["applied"])
        self.assertFalse(res["executable_changed"])
        self.assertEqual(w.dispatch("peek", {"signals": ["count"]})["time_ps"], 50000)
        self.assertEqual(w.dispatch("peek", {"signals": ["count"]})["values"]["count"], 5)

        # Stale-revision protection still rejects outdated writes.
        with self.assertRaisesRegex(ValidationError, "changed on disk"):
            w.dispatch("save", {"project": moved})

        # Checkpoint saved before a layout edit remains restorable after layout edit.
        w.dispatch("checkpoint_save", {"name": "before_layout"})
        moved2 = copy.deepcopy(Project.load(p.root).data)
        moved2["nodes"][1]["x"] += 80
        w.dispatch("save", {"project": moved2})
        w.dispatch("step", {"clock": "clk", "edges": 2})
        self.assertEqual(w.sim.peek("count"), 7)
        restored = w.dispatch("checkpoint_restore", {"name": "before_layout"})
        self.assertTrue(restored["restored"])
        self.assertEqual(w.sim.time_ps, 50000)
        self.assertEqual(w.sim.peek("count"), 5)

    def test_executable_change_and_external_source_edit_invalidate_session(self):
        """Changing a parameter, wire, or external source changes executable identity and invalidates sim."""
        p = Project.load(ROOT / "examples/extended").clone(self.root / "ext")
        exec0 = executable_identity(p)["executable_identity"]

        w = Workspace(p.root)
        self.addCleanup(w.close)
        w.dispatch("run", {"duration": "30ns", "probes": ["filtered"]})
        self.assertEqual(w.sim.time_ps, 30000)

        # Edit external Verilog source directly on disk (without going through Workspace).
        hdl = p.root / "src/fpga/decode.v"
        hdl.write_text(hdl.read_text() + "\n/* external edit */\n")
        exec1 = executable_identity(Project.load(p.root))["executable_identity"]
        self.assertNotEqual(exec0, exec1)

        # Artifact save must refuse a stale simulation whose source changed on disk.
        with self.assertRaisesRegex(ValidationError, "changed on disk"):
            w.dispatch("checkpoint_save", {"name": "stale"})

        # Next simulation action rebuilds cleanly and reports the invalidation (even on peek!).
        peeked = w.dispatch("peek", {"signals": ["filtered"]})
        self.assertEqual(peeked["time_ps"], 0)
        self.assertIn("invalidated_previous_session", peeked)
        self.assertIn("src/fpga/decode.v", peeked["invalidated_previous_session"])

        # Changing a coefficient parameter also changes executable identity and resets session.
        w.dispatch("run", {"duration": "20ns", "probes": ["filtered"]})
        self.assertEqual(w.sim.time_ps, 20000)
        edited = copy.deepcopy(Project.load(p.root).data)
        for n in edited["nodes"]:
            if n["id"] == "word":
                n["params"]["value"] = 0x4321
        w.dispatch("save", {"project": edited})
        self.assertIsNone(w.sim)
        r = w.dispatch("step", {"clock": "fabric_clk", "edges": 1})
        self.assertEqual(r["final"]["time_ps"], 10000)
        self.assertIn("invalidated_previous_session", r)

    def test_component_layout_save_preserves_session_but_logic_edit_invalidates(self):
        """Layout-only edits inside a subsystem component preserve live sim; semantic edits invalidate."""
        p = Project.load(ROOT / "examples/storage").clone(self.root / "storage")
        w = Workspace(p.root)
        self.addCleanup(w.close)
        w.dispatch("run", {"duration": "30ns", "probes": ["buffer.level"]})
        self.assertEqual(w.sim.time_ps, 30000)

        comp = w.dispatch("component_read", {"source": "components/buffer.json"})
        moved = copy.deepcopy(comp["definition"])
        moved["nodes"][0]["x"] = moved["nodes"][0].get("x", 0) + 55
        r = w.dispatch("component_save", {
            "source": "components/buffer.json",
            "revision": comp["revision"],
            "hash": comp["hash"],
            "definition": moved,
        })
        self.assertIsNotNone(w.sim)
        self.assertEqual(w.sim.time_ps, 30000)

        # Now change a functional parameter inside the component -> must invalidate.
        changed = copy.deepcopy(moved)
        for n in changed["nodes"]:
            if n["kind"] == "fifo":
                n["params"]["depth"] = 32
        w.dispatch("component_save", {
            "source": "components/buffer.json",
            "revision": r["revision"],
            "hash": r["hash"],
            "definition": changed,
        })
        self.assertIsNone(w.sim)

    def test_record_replay_survives_layout_edit_but_rejects_semantic_edit(self):
        p = Project.load(ROOT / "examples/digital").clone(self.root / "rec")
        rec_file = self.root / "rec.json"
        with p.build(record=True) as sim:
            sim.step("clk", 3)
            sim.save_record(rec_file)
        # Layout-only edit should remain compatible with replay.
        layout(p).save()
        self.assertTrue(replay(Project.load(p.root), read(rec_file, "record"))["passed"])
        # Functional edit must be rejected.
        p.edit("count", increment=2).save()
        with self.assertRaisesRegex(ValidationError, "identity mismatch"):
            replay(Project.load(p.root), read(rec_file, "record"))

    def test_preflight_rejects_invalid_acquisitions_without_advancing_time(self):
        """All acquisition/execution paths reject invalid configs with time unchanged and phase=preflight."""
        p = Project.new(self.root / "pf")
        p.add("clock", "clk", period="10ns")
        p.add("counter", "count", width=8)
        p.add("real_constant", "v", value=1.5)
        p.connect("clk.out", "count.clk").save()

        w = Workspace(p.root)
        self.addCleanup(w.close)
        w.dispatch("run", {"duration": "20ns", "probes": ["count"]})
        t0 = w.sim.time_ps
        self.assertEqual(t0, 20000)

        bad_calls = [
            ("run", {"duration": "10ns", "probes": ["does_not_exist"]}),
            ("run", {"duration": "10ns", "max_events": 0}),
            ("step", {"clock": "count", "edges": 1}),
            ("capture", {"trigger": "missing", "duration": "10ns"}),
            ("capture", {"trigger": "count", "threshold": True, "duration": "10ns"}),
            ("spectrum", {"signal": "count", "period": "10ns", "count": 6}),
            ("plot_run", {"definition": {"bindings": {"x": "count"}, "mode": "uart", "expression": "x", "bit_period": "100ns"}, "duration": "1us", "sample_period": "10ns"}),
            ("plot_run", {"definition": {"bindings": {"x": "v"}, "mode": "logic", "expression": "x", "width": 8}, "duration": "100ns", "sample_period": "10ns"}),
            ("plot_run", {"definition": {"bindings": {"x": "count"}, "mode": "spi", "expression": "x", "clock": "clk", "select": "clk", "spi_mode": True}}),
            ("plot_run", {"definition": {"bindings": {"x": "count"}, "mode": "tone", "expression": "x", "reference": "x"}, "duration": "100ns", "sample_period": "10ns"}),
            ("plot_run", {"definition": {"bindings": {"x": "missing"}, "traces": [{"expression": "x"}]}, "duration": "100ns", "sample_period": "10ns"}),
            ("measure", {"definition": {"bindings": {"x": "count"}, "measurements": [{"id": "m1", "metric": "rms"}]}}),
            ("measure", {"definition": {"bindings": {"x": "missing"}, "measurements": [{"id": "m1", "metric": "rms", "expression": "x"}]}}),
            ("until", {"condition": {"op": "eq", "value": 5}, "duration": "50ns"}),
            ("until", {"condition": {"signal": "count", "op": "eq"}, "duration": "50ns"}),
            ("until", {"condition": {"signal": "missing", "op": "eq", "value": 5}, "duration": "50ns"}),
            ("stream", {"name": "bad", "duration": "100ns", "probes": ["missing"]}),
        ]
        for action, args in bad_calls:
            with self.subTest(action=action, args=args):
                with self.assertRaises(ValidationError) as ctx:
                    w.dispatch(action, args)
                self.assertEqual(w.sim.time_ps, t0)
                self.assertEqual(getattr(ctx.exception, "category", None), "rejected")
                self.assertEqual(ctx.exception.details["phase"], "preflight")
                self.assertEqual(ctx.exception.details["end_time_ps"], t0)
                self.assertEqual(ctx.exception.details["events"], 0)

    def test_failure_categories_limit_callback_and_assertion(self):
        """Distinguish preflight, execution limit, callback error, and assertion failure via CLI."""
        p = Project.new(self.root / "cats")
        p.add("clock", "clk", period="10ns").add("counter", "count", width=8)
        p.connect("clk.out", "count.clk").save()

        # 1. Rejected before execution (preflight).
        r_pre = self._cli("run", p.root, "--duration", "100ns", "--probe", "missing")
        self.assertEqual(r_pre.returncode, 2)
        d_pre = json.loads(r_pre.stdout)
        self.assertEqual(d_pre["category"], "rejected")
        self.assertEqual(d_pre["code"], "PREFLIGHT_REJECTED")
        self.assertEqual(d_pre["execution"]["end_time_ps"], 0)

        # 2. Execution stopped by limit.
        r_lim = self._cli("run", p.root, "--duration", "1000ns", "--max-events", "5", "--no-trace")
        self.assertEqual(r_lim.returncode, 2)
        d_lim = json.loads(r_lim.stdout)
        self.assertEqual(d_lim["category"], "limit")
        self.assertEqual(d_lim["code"], "EXECUTION_LIMIT")
        self.assertEqual(d_lim["execution"]["termination"], "limit")
        self.assertGreater(d_lim["execution"]["end_time_ps"], 0)

        # 3. Execution failed in a model callback.
        bad_py = self.root / "boom.py"
        bad_py.write_text("def evaluate(a, b, t, old, p):\n    if t >= 20000: raise RuntimeError('model fault')\n    return a\n")
        pc = Project.new(self.root / "cb")
        pc.add("clock", "clk", period="10ns").add("counter", "count", width=8)
        pc.import_source("python", "mod", bad_py, width=8)
        pc.connect("clk.out", "count.clk").connect("count.out", "mod.a").connect("count.out", "mod.b").save()
        r_cb = self._cli("run", pc.root, "--duration", "50ns", "--trust", "--no-trace")
        self.assertEqual(r_cb.returncode, 2)
        d_cb = json.loads(r_cb.stdout)
        self.assertEqual(d_cb["category"], "callback_error")
        self.assertEqual(d_cb["code"], "CALLBACK_ERROR")
        self.assertEqual(d_cb["execution"]["phase"], "callback")
        self.assertEqual(d_cb["execution"]["end_time_ps"], 20000)

        # 4. Completed with failed assertion & unfulfilled wait.
        m_path = self.root / "m.json"
        m_path.write_text(json.dumps({
            "schema": 1, "duration": "50ns", "sample_period": "10ns",
            "bindings": {"c": "count"},
            "measurements": [{"id": "max_c", "metric": "maximum", "expression": "c", "maximum": 2}],
        }))
        r_assert = self._cli("measure", p.root, m_path)
        self.assertEqual(r_assert.returncode, 1)
        d_assert = json.loads(r_assert.stdout)
        self.assertFalse(d_assert["ok"])
        self.assertEqual(d_assert["category"], "assertion_failed")
        self.assertEqual(d_assert["code"], "ASSERTION_FAILED")
        self.assertFalse(d_assert["result"]["passed"])

        r_wait = self._cli("until", p.root, '{"signal":"count","op":"eq","value":99}', "--duration", "30ns")
        self.assertEqual(r_wait.returncode, 1)
        d_wait = json.loads(r_wait.stdout)
        self.assertEqual(d_wait["category"], "assertion_failed")
        self.assertEqual(d_wait["code"], "CONDITION_UNFULFILLED")
        self.assertFalse(d_wait["result"]["matched"])

    def test_combinational_cycle_reports_cycle_path_and_posix_source_keys(self):
        """A05 cycle diagnostic includes the full cycle path; verify source keys are POSIX."""
        p = Project.new(self.root / "cyc")
        p.add("not", "a", width=4).add("not", "b", width=4)
        p.connect("a.out", "b.a").connect("b.out", "a.a")
        with self.assertRaises(ValidationError) as ctx:
            p.check()
        msg = str(ctx.exception)
        self.assertIn("Combinational cycle", msg)
        self.assertIn("a", msg)
        self.assertIn("b", msg)
        self.assertIn("->", msg)

        ext = Project.load(ROOT / "examples/extended")
        ref = json.loads((ROOT / "examples/extended/experiments/reference.json").read_text())
        res = verify(ext, ref)
        self.assertTrue(res["passed"])
        for key in res["configuration"]["direct_source_sha256"]:
            self.assertNotIn("\\", key)


if __name__ == "__main__":
    unittest.main()
