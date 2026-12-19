"""Plot edits must leave a saved run usable without hiding changes to model inputs."""
import json
from pathlib import Path
import tempfile
import unittest

from jem import Project, ValidationError
from jem.agent_graph import fingerprint
from jem.repro import read, replay
from jem.webserver import Workspace


class PlotIdentityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.p = Project.new(self.root).add("clock", "clk", period="10ns")
        self.p.add("counter", "count", width=8).connect("clk.out", "count.clk").save()
        self.plot = {"bindings": {"x": "count"}, "traces": [{"expression": "x"}]}
        self.checkpoint = self.root / "runs/state.json"

    def test_save_plot_during_run_then_restore(self):
        w = Workspace(self.root)
        self.addCleanup(w.close)
        w.dispatch("run", {"duration": "100ns", "probes": ["count"]})
        w.dispatch("plot_save", {"name": "scope", "definition": self.plot})
        w.dispatch("checkpoint_save", {"name": "state"})
        w.dispatch("step", {"clock": "clk"})
        self.assertEqual(w.sim.peek("count"), 11)
        w.dispatch("checkpoint_restore", {"name": "state"})
        self.assertEqual((w.sim.time_ps, w.sim.peek("count")), (100000, 10))
        self.assertEqual(w.dispatch("plot_read", {"name": "scope"}), self.plot)

    def test_edit_and_remove_plot_keep_state_and_authored_history(self):
        layout = self.root / "layouts/scope.json"
        layout.write_text(json.dumps(self.plot))
        before = fingerprint(self.p)
        with self.p.build() as s:
            s.run("17ns")
            s.save_checkpoint(self.checkpoint)
            expected = s.run("60ns", ["count"])
        record = self.root / "runs/record.json"
        with self.p.build(record=True) as s:
            s.run("30ns")
            s.save_record(record)
        layout.write_text(json.dumps({**self.plot, "name": "Edited"}))
        for operation in ("edit", "remove"):
            with self.subTest(operation=operation):
                if operation == "remove":
                    layout.unlink()
                after = fingerprint(self.p)
                self.assertNotEqual(before["authored_files"], after["authored_files"])
                with self.p.build() as s:
                    s.restore_checkpoint(self.checkpoint)
                    self.assertEqual(s.run("60ns", ["count"]), expected)
                self.assertTrue(replay(self.p, read(record, "record"))["passed"])

    def test_nested_json_in_layouts_is_still_a_model_input(self):
        def component(kind, params):
            return json.dumps({"schema": 1, "nodes": [{"id": "data", "kind": kind, "params": params}],
                               "connections": [], "ports": {"inputs": {}, "outputs": {"out": "data.out"}}})

        inner = self.root / "layouts/used.json"
        inner.write_text(component("constant", {"width": 8, "value": 1}))
        outer = self.root / "components/outer.json"
        outer.write_text(component("subsystem", {"source": "layouts/used.json"}))
        self.p.add("subsystem", "unit", source="components/outer.json").save()
        with self.p.build() as s:
            self.assertEqual(s.peek("unit.out"), 1)
            s.save_checkpoint(self.checkpoint)
        inner.write_text(component("constant", {"width": 8, "value": 2}))
        with self.p.build() as s:
            self.assertEqual(s.peek("unit.out"), 2)
            with self.assertRaisesRegex(ValidationError, "identity mismatch"):
                s.restore_checkpoint(self.checkpoint)
            self.assertEqual(s.peek("unit.out"), 2)


if __name__ == "__main__":
    unittest.main()
