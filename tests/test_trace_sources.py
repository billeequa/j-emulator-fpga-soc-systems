"""Trace origin and numeric assertions are independent results."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import queue
import tempfile
import threading
import unittest
from unittest.mock import patch

from jem import Project
from jem.agent_graph import fingerprint
from jem.cli import main
from jem.tcp import ControlClient, serve_control
from jem.tracefile import compare_files, import_csv, measure_file
from jem.webserver import Workspace


MEASURE = {"bindings": {"x": "word"}, "measurements": [
    {"id": "high", "metric": "minimum", "expression": "x", "minimum": 42}
]}
PLOT = {"bindings": {"x": "word"}, "traces": [{"expression": "x"}]}


class TraceSourceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.a = Project.new(self.root / "a").add("constant", "word", value=42).save()
        self.b = Project.new(self.root / "b").add("constant", "word", value=0).save()
        self.trace = self.b.root / "runs/traces/from_a.jemtrace"
        self.measure = self.root / "measure.json"
        self.plot = self.root / "plot.json"
        self.measure.write_text(json.dumps(MEASURE))
        self.plot.write_text(json.dumps(PLOT))

    def stream(self, project, dest):
        with project.build() as s:
            s.stream(dest, "20ns", ["word"], sample_period="10ns")

    def cli(self, *args, code=0):
        output = io.StringIO()
        with redirect_stdout(output):
            actual = main(list(map(str, args)))
        self.assertEqual(actual, code, output.getvalue())
        return json.loads(output.getvalue())["result"]

    def test_cross_project_measurement_flags_source_without_changing_assertion(self):
        self.stream(self.a, self.trace)
        self.assertFalse(self.cli("measure", self.b.root, self.measure, code=1)["passed"])
        with patch("jem.build.compiler_identity", side_effect=AssertionError("offline build")):
            result = self.cli("measure", self.b.root, self.measure, "--trace-file", self.trace)
        self.assertTrue(result["passed"])
        self.assertEqual(result["measurements"][0]["value"], 42)
        source = result["trace_source"]
        self.assertEqual(source["status"], "mismatch")
        self.assertIn("executable_sha256", source["differences"])
        self.assertEqual(source["basis"], "executable")
        self.assertIn("mismatch", source["warning"].lower())
        self.assertEqual(source["capture"]["project_sha256"], fingerprint(self.a)["project_sha256"])
        self.assertEqual(source["analysis"]["project_sha256"], fingerprint(self.b)["project_sha256"])
        self.measure.write_text(json.dumps({"bindings": MEASURE["bindings"], "measurements": [
            {**MEASURE["measurements"][0], "minimum": 43}]}))
        failed = self.cli("measure", self.b.root, self.measure, "--trace-file", self.trace, code=1)
        self.assertEqual((failed["passed"], failed["trace_source"]["status"]), (False, "mismatch"))

    def test_plot_only_changes_match_but_changed_input_bytes_do_not(self):
        csv = self.a.root / "stimulus.csv"
        csv.write_text("time_ps,value\n0,1\n")
        self.a.add("waveform", "input", source=csv.name).save()
        self.stream(self.a, self.trace)
        (self.a.root / "layouts/plot.json").write_text(json.dumps(PLOT))
        self.a.data["nodes"][0]["x"] += 25
        self.a.save()
        args = ("plot", self.a.root, self.plot, "--trace-file", self.trace)
        result = self.cli(*args)
        self.assertEqual(result["trace_source"]["status"], "match")
        self.assertFalse(result["trace_source"]["authoring_match"])
        self.assertFalse(result["trace_source"].get("warning"))
        csv.write_text("time_ps,value\n0,2\n")
        exported = self.root / "window.json"
        result = self.cli(*args, "--start", "10ns", "--save-trace", exported)
        self.assertEqual(result["trace_source"]["status"], "mismatch")
        self.assertEqual(result["trace_source"]["differences"], ["executable_files_sha256"])
        self.assertEqual(json.loads(exported.read_text()), [
            {"time_ps": 10000, "word": 42}, {"time_ps": 20000, "word": 42}])

    def test_unidentified_json_and_csv_are_never_attributed_to_current_project(self):
        raw = self.root / "external.json"
        raw.write_text('[{"time_ps":0,"word":42}]')
        csv = self.root / "external.csv"
        csv.write_text("time_ps,word\n0,42\n")
        import_csv(csv, self.trace, {"word": 8})
        for file in (raw, self.trace):
            for command, config in (("measure", self.measure), ("plot", self.plot)):
                with self.subTest(file=file.name, command=command):
                    r = self.cli(command, self.b.root, config, "--trace-file", file)
                    self.assertEqual(r["trace_source"]["status"], "unknown")
                    self.assertIsNone(r["trace_source"]["capture"])
        compared = self.cli("compare-traces", self.b.root, raw, raw)
        self.assertTrue(compared["passed"])
        self.assertEqual(compared["trace_source"]["status"], "unknown")

    def test_trace_compare_keeps_source_separate_from_sample_equality(self):
        self.stream(self.a, self.trace)
        other = self.root / "other.jemtrace"
        # The probes match exactly even though the executable graphs differ.
        self.b.edit("word", value=42).add("clock", "extra").save()
        self.stream(self.b, other)
        self.assertEqual(measure_file(self.trace, MEASURE)["trace_source"]["status"], "unpaired")
        self.assertEqual(compare_files(self.trace, self.trace)["trace_source"]["status"], "match")
        r = self.cli("trace-compare", self.trace, other)
        self.assertTrue(r["passed"])
        self.assertEqual(r["trace_source"]["status"], "mismatch")
        for side, p in (("expected", self.a), ("observed", self.b)):
            self.assertEqual(r["trace_source"][side]["project_sha256"], fingerprint(p)["project_sha256"])

    def test_session_reads_warn_without_building_or_advancing(self):
        self.stream(self.a, self.trace)
        w = Workspace(self.b.root)
        self.addCleanup(w.close)
        with patch("jem.build.compiler_identity", side_effect=AssertionError("offline build")):
            for action in ("trace_info", "trace_page", "trace_preview", "trace_measure", "trace_plot"):
                with self.subTest(action=action):
                    cfg = MEASURE if action == "trace_measure" else PLOT
                    r = w.dispatch(action, {"name": "from_a", "definition": cfg})
                    self.assertEqual(r["trace_source"]["status"], "mismatch")
        self.assertIsNone(w.sim)
        w.dispatch("run", {"duration": "15ns", "probes": ["word"]})
        self.b.edit("word", value=42).save()
        for action, cfg in (("plot_analyze", PLOT), ("measure", MEASURE)):
            with self.subTest(action=action):
                r = w.dispatch(action, {"definition": cfg, "last_capture": True})
                self.assertEqual(r["trace_source"]["status"], "mismatch")
        self.assertEqual(w.sim.time_ps, 15000)

    def test_incomplete_identical_headers_do_not_establish_a_match(self):
        with self.a.build() as s:
            project = s.identity["project"]
            for bad in ({"project_sha256": "NA"}, {"revision": None}, {"executable_identity": "0"*64},
                        {"authored_files": {"src/a.py": "unknown"}}):
                with self.subTest(bad=bad), patch.dict(project, bad):
                    s.stream(self.trace, "10ns", ["word"], overwrite=True)
                    result = compare_files(self.trace, self.trace)
                    self.assertTrue(result["passed"])
                    self.assertEqual(result["trace_source"]["status"], "unknown")

    def test_older_headers_compare_the_available_authoring_identity(self):
        with self.a.build() as s:
            fp = s.identity["project"]
            legacy = {key: fp[key] for key in ("project_sha256", "revision", "authored_files")}
            with patch.dict(s.identity, {"project": legacy}):
                s.stream(self.trace, "10ns", ["word"])
        for p, status in ((self.a, "match"), (self.b, "mismatch")):
            with self.subTest(status=status):
                r = self.cli("plot", p.root, self.plot, "--trace-file", self.trace)
                self.assertEqual(r["trace_source"]["status"], status)
                self.assertEqual(r["trace_source"]["basis"], "authoring")

    def test_tcp_uses_saved_source_for_offline_analysis(self):
        self.stream(self.a, self.trace)
        ready = queue.Queue()
        server = threading.Thread(target=serve_control, args=(self.b,),
                                  kwargs={"port": 0, "ready": ready.put, "once": True}, daemon=True)
        server.start()
        with ControlClient(port=ready.get(timeout=5)) as client:
            r = client.request("trace_measure", name="from_a", definition=MEASURE)
            self.assertTrue(r["passed"])
            self.assertEqual(r["trace_source"]["status"], "mismatch")
        server.join(timeout=3)
        self.assertFalse(server.is_alive())


if __name__ == "__main__":
    unittest.main()
