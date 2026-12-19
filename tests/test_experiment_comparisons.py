"""Captured digital words are exact unless a tolerance is requested."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import jem
from jem import Project, ValidationError
from jem.experiment import experiment


def capture(*comparisons):
    return {"capture": {"duration": "20ns", "sample_period": "10ns",
                        "comparisons": list(comparisons)}}


class ExperimentComparisons(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.p = Project.new(self.root / "p").add("constant", "word", width=32, value=0xffffffff)

    def test_cli_reports_one_bit_difference(self):
        self.p.save()
        path = self.root / "experiment.json"
        path.write_text(json.dumps(capture({"actual": "word", "expected": 0xfffffffe})))
        proc = subprocess.run([sys.executable, "-m", "jem", "experiment", self.p.root, path],
                              cwd=Path(jem.__file__).resolve().parents[1], text=True, capture_output=True)
        self.assertEqual(proc.returncode, 1, proc.stderr or proc.stdout)
        response = json.loads(proc.stdout)
        self.assertFalse(response["ok"])
        result = response["result"]["cases"][0]["measurements"][0]
        self.assertEqual((result["failed_samples"], result["max_abs_error"]), (3, 1))
        self.assertEqual(result["first_failure"],
                         {"time_ps": 0, "actual": 0xffffffff, "expected": 0xfffffffe})

    def test_wide_alias_tap_and_reference_signal(self):
        full = 2**64 - 1
        self.p.add("constant", "wide", width=64, value=full).group("unit", ["wide"])
        self.p.add("constant", "other", width=64, value=full-2)
        self.p.add("real_constant", "rounded", value=float(full))
        config = capture({"actual": "unit.wide_out", "expected": full-1},
                         {"actual": "unit.wide_out[63..1]", "reference": "other[63..1]"},
                         {"actual": "unit.wide_out", "reference": "rounded"},
                         {"actual": "rounded", "reference": "unit.wide_out", "atol": 0, "rtol": 0})
        results = experiment(self.p, config)["cases"][0]["measurements"]
        for m in results:
            with self.subTest(comparison=m):
                self.assertEqual((m["failed_samples"], m["max_abs_error"]), (3, 1))

    def test_explicit_digital_and_default_real_tolerances(self):
        self.p.add("real_constant", "voltage", value=1+5e-10)
        word = {"actual": "word", "expected": 0xfffffffe}
        config = capture({**word, "atol": 0.5}, {**word, "atol": 1}, {**word, "rtol": 1e-9},
                         {"actual": "voltage", "expected": 1},
                         {"actual": "voltage", "expected": 1, "atol": 0, "rtol": 0})
        config["checks"] = [{"time": 0, "signal": "word", "expected": 0xfffffffe, "atol": 1}]
        case = experiment(self.p, config)["cases"][0]
        self.assertFalse(case["observations"][0]["passed"])
        results = case["measurements"]
        self.assertEqual([m["passed"] for m in results], [False, True, True, True, False])
        self.assertEqual([(m["atol"], m["rtol"]) for m in results],
                         [(0.5, 0), (1, 0), (0, 1e-9), (1e-9, 1e-9), (0, 0)])

    def test_expected_word_uses_selected_width(self):
        tap = {"actual": "word[7..0]"}
        self.assertTrue(experiment(self.p, capture({**tap, "expected": "8'hff"}))["passed"])
        for invalid in (256, -1, True, 255.5):
            with self.subTest(expected=invalid), self.assertRaises(ValidationError):
                experiment(self.p, capture({**tap, "expected": invalid}))


if __name__ == "__main__":
    unittest.main()
