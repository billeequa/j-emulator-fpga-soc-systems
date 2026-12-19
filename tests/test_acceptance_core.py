"""Formal SPEC.md §11 core simulation acceptance tests (A04–A08, A10–A12)."""
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from jem import Project, ValidationError
from jem.mmio import ACCESS, ALIGNMENT, UNMAPPED
from jem.repro import state_digest
from tests._acceptance import record

ROOT = Path(__file__).resolve().parents[1]


class AcceptanceCoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def _cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "jem", *map(str, args)],
            cwd=ROOT, capture_output=True, text=True,
        )

    def test_a04_typed_wiring_cdc_and_direct_processor_environment_link(self):
        """A04: Reject width/type/CDC mismatches; explicit adapters and direct CPU<->env links succeed."""
        # 1. Width mismatch rejected.
        p1 = Project.new(self.root / "w").add("constant", "a", width=8, value=1).add("not", "b", width=16)
        p1.connect("a.out", "b.a")
        with self.assertRaisesRegex(ValidationError, "width|8|16"):
            p1.check()

        # 2. Real voltage -> digital input rejected, ADC resolves it.
        p2 = Project.new(self.root / "t").add("real_constant", "v", value=2.5).add("not", "d", width=8)
        p2.connect("v.out", "d.a")
        with self.assertRaisesRegex(ValidationError, "real|type|uint"):
            p2.check()
        p2.disconnect("d.a").add("adc", "conv", width=8, scale=1.0)
        p2.connect("v.out", "conv.a").connect("conv.out", "d.a")
        self.assertTrue(p2.check()["resources"])

        # 3. Unrelated clocks without adapter rejected; synchronizer resolves it.
        p3 = Project.new(self.root / "cdc")
        p3.add("clock", "c1", period="10ns").add("clock", "c2", period="13ns")
        p3.add("counter", "cnt", width=1).add("register", "dst", width=1)
        p3.connect("c1.out", "cnt.clk").connect("c2.out", "dst.clk").connect("cnt.out", "dst.a")
        with self.assertRaisesRegex(ValidationError, "clock domain"):
            p3.check()
        p3.disconnect("dst.a").add("synchronizer", "sync")
        p3.connect("cnt.out", "sync.a").connect("c2.out", "sync.clk").connect("sync.out", "dst.a")
        self.assertTrue(p3.check()["resources"])

        # 4. Legal processor <-> environment link without FPGA intermediary.
        proc_c = self.root / "cpu.c"
        proc_c.write_text("#include <stdint.h>\nuint64_t jem_evaluate(uint64_t a,uint64_t b,uint64_t t,uint64_t old,uint64_t p){return a+1;}\n")
        env_py = self.root / "env.py"
        env_py.write_text("def evaluate(a,b,t,old,p): return (a ^ 3) & 0xFF\n")
        p4 = Project.new(self.root / "direct")
        p4.add("clock", "clk", period="10ns")
        p4.import_source("processor", "cpu", proc_c, width=8)
        p4.import_source("python", "env", env_py, width=8)
        p4.connect("clk.out", "cpu.clk").connect("env.out", "cpu.a").connect("cpu.out", "cpu.b")
        p4.connect("cpu.out", "env.a").connect("cpu.out", "env.b")
        with p4.build(trust=True) as sim:
            # t=0: cpu=0, env=0^3=3; edge 1: cpu=4, env=4^3=7; edge 2: cpu=8, env=8^3=11.
            sim.step("clk", 2)
            obs_direct = (sim.peek("cpu"), sim.peek("env"))
        self.assertEqual(obs_direct, (8, 11))

        rec = record(
            "A04",
            configuration={"checks": ["width", "type+adc", "cdc+synchronizer", "direct_cpu_env"]},
            expected={"mismatches_rejected": True, "adapters_pass": True, "direct_cpu_env": (8, 11)},
            observed={"direct_cpu_env": obs_direct},
            status="passed",
        )
        self.assertEqual(rec["status"], "passed")

    def test_a05_coincident_edge_swap_and_combinational_cycle_path(self):
        """A05: Coincident register swap is creation-order invariant; combinational cycles report a path."""
        results = {}
        for order in (("a", "b"), ("b", "a")):
            p = Project.new(self.root / f"swap_{order[0]}{order[1]}").add("clock", "clk", period="10ns")
            for name in order:
                p.add("register", name, width=8, initial={"a": 3, "b": 9}[name]).connect("clk.out", f"{name}.clk")
            p.connect("b.out", "a.a").connect("a.out", "b.a")
            with p.build() as sim:
                sim.step("clk"); e1 = (sim.peek("a"), sim.peek("b"))
                sim.step("clk"); e2 = (sim.peek("a"), sim.peek("b"))
                results[order] = (e1, e2)
                self.assertEqual(e1, (9, 3))
                self.assertEqual(e2, (3, 9))

        cyc = Project.new(self.root / "cycle").add("not", "n0", width=8).add("not", "n1", width=8)
        cyc.connect("n0.out", "n1.a").connect("n1.out", "n0.a")
        with self.assertRaises(ValidationError) as ctx:
            cyc.check()
        msg = str(ctx.exception)
        self.assertIn("Combinational cycle", msg)
        self.assertIn("n0", msg)
        self.assertIn("n1", msg)
        self.assertIn("->", msg)

        rec = record(
            "A05",
            configuration={"initial": {"a": 3, "b": 9}, "orders": [("a", "b"), ("b", "a")]},
            expected={"edge1": (9, 3), "edge2": (3, 9), "cycle_path_reported": True},
            observed={"swaps": results, "cycle_diagnostic": msg},
            status="passed",
        )
        self.assertEqual(rec["status"], "passed")

    def test_a06_independent_fpga_clocks_coincident_edge_and_device_reset(self):
        """A06: Two FPGAs at 100/125 MHz run to 40 ns -> counts 4 and 5; independent reset preserves other device."""
        p = Project.new(self.root / "dual_fpga").add_device("fpga1", "medium")
        p.add("clock", "clk0", period="10ns")  # 100 MHz
        p.add("clock", "clk1", period="8ns")   # 125 MHz
        p.add("constant", "rst0", width=1, value=0)
        p.add("constant", "rst1", width=1, value=0)
        p.add("reset_counter", "c0", width=8, device="fpga0")
        p.add("register", "cap0", width=8, device="fpga0")
        p.add("reset_counter", "c1", width=8, device="fpga1")
        p.add("register", "cap1", width=8, device="fpga1")
        p.connect("clk0.out", "c0.clk").connect("rst0.out", "c0.b")
        p.connect("clk0.out", "cap0.clk").connect("c0.out", "cap0.a")
        p.connect("clk1.out", "c1.clk").connect("rst1.out", "c1.b")
        p.connect("clk1.out", "cap1.clk").connect("c1.out", "cap1.a")

        with p.build("strict") as sim:
            sim.run("40ns", trace=False)
            at_40ns = (sim.peek("c0"), sim.peek("c1"), sim.peek("cap0"), sim.peek("cap1"))
            # Coincident edge at 40 ns: counters reach 4 & 5 while capture registers sampled pre-edge 3 & 4.
            self.assertEqual(at_40ns, (4, 5, 3, 4))

            # Reset fpga0 only; fpga1 must continue incrementing unaffected.
            sim.set("rst0", 1)
            sim.run("40ns", trace=False)  # to 80 ns (4 more clk0 edges, 5 more clk1 edges)
            after_reset = (sim.peek("c0"), sim.peek("c1"))
            self.assertEqual(after_reset, (0, 10))

        rec = record(
            "A06",
            configuration={"fpga0_hz": 100e6, "fpga1_hz": 125e6, "duration": "40ns"},
            expected={"at_40ns": (4, 5, 3, 4), "after_fpga0_reset_to_80ns": (0, 10)},
            observed={"at_40ns": at_40ns, "after_fpga0_reset_to_80ns": after_reset},
            status="passed",
        )
        self.assertEqual(rec["status"], "passed")

    def test_a07_exact_fractional_3mhz_clock_1ms(self):
        """A07: 3 MHz clock for 1 ms at 1 ps resolution yields exactly 3,000 edges ending at 1 ms (<1 ps drift)."""
        p = Project.new(self.root / "frac3m").add("clock", "clk", frequency="3MHz")
        p.add("counter", "edges", width=16).connect("clk.out", "edges.clk")
        with p.build() as sim:
            trace = sim.run("1ms", ["clk", "edges"], max_events=10000)
            rising = [r["time_ps"] for a, r in zip(trace, trace[1:]) if a["clk"] == 0 and r["clk"] == 1]
            self.assertEqual(len(rising), 3000)
            self.assertEqual(sim.peek("edges"), 3000)
            self.assertEqual(rising[-1], 1_000_000_000)
            max_drift = max(abs(t - (k * 10**12) / 3_000_000) for k, t in enumerate(rising, 1))
            self.assertLess(max_drift, 1.0)

        rec = record(
            "A07",
            configuration={"frequency": "3MHz", "duration": "1ms", "resolution_ps": 1},
            expected={"rising_edges": 3000, "final_edge_ps": 1_000_000_000, "max_drift_ps_lt": 1.0},
            observed={"rising_edges": len(rising), "final_edge_ps": rising[-1], "max_drift_ps": max_drift},
            status="passed",
        )
        self.assertEqual(rec["status"], "passed")

    def test_a08_resource_constrained_16tap_fir_and_retarget(self):
        """A08: 16-tap FIR @ 100 MHz / 20 MS/s: 4-DSP passes, 3-DSP fails capacity, 1-mul fails throughput."""
        target4 = self.root / "t4.json"
        target3 = self.root / "t3.json"
        base_target = {"schema": 1, "name": "fir_test", "resources": {"logic": 50000, "registers": 50000, "dsp": 4, "ram_bits": 100000}}
        target4.write_text(json.dumps(base_target))
        target3.write_text(json.dumps({**base_target, "resources": {**base_target["resources"], "dsp": 3}}))

        def build_fir(folder, multipliers, target_file):
            p = Project.new(folder)
            p.data["devices"]["fpga0"]["resources"] = json.loads(target_file.read_text())["resources"]
            p.add("clock", "clk", period="10ns")  # 100 MHz
            p.add("fixed_constant", "x", width=16, fraction=12, signed=True, value=0.25)
            p.add("constant", "v", width=1, value=1)
            p.add("constant", "rdy", width=1, value=1)
            p.add(
                "stream_fir", "fir",
                width=16, fraction=12, signed=True,
                coefficients=[0.0625] * 16,
                multipliers=multipliers,
                sample_period="50ns",  # 20 MS/s = 5 cycles at 100 MHz
            )
            p.connect("clk.out", "fir.clk").connect("x.out", "fir.a")
            p.connect("v.out", "fir.valid").connect("rdy.out", "fir.out_ready")
            return p

        p4 = build_fir(self.root / "fir4", 4, target4)
        report = p4.check("strict")
        self.assertEqual(report["resources"]["fpga0"]["dsp"], 4)
        # Verify exact input-accept schedule: cycles 1, 6, 11, 16, 21, 26.
        accepted = []
        with p4.build("strict") as sim:
            for cyc in range(1, 27):
                if sim.peek("fir.ready"):
                    accepted.append(cyc)
                sim.step("clk")
        self.assertEqual(accepted, [1, 6, 11, 16, 21, 26])

        # Retarget to 3 DSPs -> fails strict capacity.
        p4_on_3 = build_fir(self.root / "fir4_on_3", 4, target3)
        with self.assertRaisesRegex(ValidationError, "dsp"):
            p4_on_3.check("strict")

        # 1 multiplier -> fails throughput on both targets.
        for name, tgt in (("4dsp", target4), ("3dsp", target3)):
            p1 = build_fir(self.root / f"fir1_{name}", 1, tgt)
            with self.assertRaisesRegex(ValidationError, "throughput"):
                p1.check("strict")

        rec = record(
            "A08",
            configuration={"taps": 16, "clock": "100MHz", "sample_rate": "20MS/s", "multipliers": [4, 1], "dsp_budgets": [4, 3]},
            expected={"accepted_cycles": [1, 6, 11, 16, 21, 26], "4dsp_pass": True, "3dsp_fail": True, "1mul_fail": True},
            observed={"accepted_cycles": accepted, "4dsp_used": report["resources"]["fpga0"]["dsp"]},
            status="partial",
            limitations=["v0.9.3 blocker: explicit known/estimated/unknown resource-cost classification (rejecting unknown cost in strict mode) is not yet implemented."],
        )
        self.assertEqual(rec["status"], "partial")

    def test_a10_independent_numerical_integration_accuracy(self):
        """A10: dx/dt = 1000(1 - x), x(0)=0, 1 ms @ 10 us steps: exact < 1e-9, RK4 < 1e-8."""
        p = Project.new(self.root / "a10").add("clock", "clk", period="10us").add("real_constant", "u", value=1.0)
        p.add("linear_state", "exact", coefficient=-1000.0, gain=1000.0)
        p.add("state_space", "rk4", A=[[-1000.0]], B=[1000.0], x0=[0.0])
        for k in ("exact", "rk4"):
            p.connect("clk.out", f"{k}.clk").connect("u.out", f"{k}.a")
        with p.build() as sim:
            sim.run("1ms", trace=False)
            ref = 1.0 - math.exp(-1.0)
            err_exact = abs(sim.peek("exact") - ref)
            err_rk4 = abs(sim.peek("rk4") - ref)
            self.assertLess(err_exact, 1e-9)
            self.assertLess(err_rk4, 1e-8)

        rec = record(
            "A10",
            configuration={"ode": "dx/dt=1000*(1-x)", "duration": "1ms", "step": "10us"},
            expected={"exact_err_lt": 1e-9, "rk4_err_lt": 1e-8},
            observed={"exact_err": err_exact, "rk4_err": err_rk4},
            status="passed",
        )
        self.assertEqual(rec["status"], "passed")

    def test_a11_snapshot_restore_reproducibility_and_nonserializable_rejection(self):
        """A11: Mid-run snapshot restores exact traces under seeded jitter/noise; nonserializable model rejected."""
        p = Project.new(self.root / "snap").add("clock", "clk", frequency="3MHz", jitter="5ps", seed=42)
        p.add("counter", "cnt", width=32).connect("clk.out", "cnt.clk")
        p.add("noise", "n", seed=123).connect("clk.out", "n.clk")
        ckpt = self.root / "mid.json"
        with p.build() as a, p.build() as b:
            a.step("clk", 17)
            a.save_checkpoint(ckpt)
            b.restore_checkpoint(ckpt)
            self.assertEqual(state_digest(a), state_digest(b))
            ta = a.run("5us", ["cnt", "n"])
            tb = b.run("5us", ["cnt", "n"])
            self.assertEqual(ta, tb)
            self.assertEqual(state_digest(a), state_digest(b))

        # Nonserializable imported Python model without state hooks or stateless opt-in must fail snapshot.
        py_src = self.root / "stateful.py"
        py_src.write_text("hidden = 0.0\ndef evaluate(a,b,t,old,p):\n    global hidden\n    hidden += 1.0\n    return a + hidden\n")
        p_bad = Project.new(self.root / "nonser").add("clock", "clk", period="10ns").add("real_constant", "c", value=1.0)
        p_bad.import_source("python_state", "m", py_src)
        p_bad.connect("clk.out", "m.clk").connect("c.out", "m.a").connect("c.out", "m.b")
        with p_bad.build(trust=True) as sim:
            sim.step("clk", 2)
            with self.assertRaisesRegex(ValidationError, "state contract"):
                sim.save_checkpoint(self.root / "bad.json")

        rec = record(
            "A11",
            configuration={"jitter_ps": 5, "seed": 42, "steps_before_snapshot": 17},
            expected={"restored_trace_identical": True, "nonserializable_rejected": True},
            observed={"trace_samples": len(ta), "state_match": True, "nonserializable_rejected": True},
            status="passed",
        )
        self.assertEqual(rec["status"], "passed")

    def test_a12_structured_failures_and_bounded_execution(self):
        """A12: Unsupported HDL, invalid MMIO access, failing assertion, and unfulfilled wait fail cleanly."""
        # 1. Unsupported HDL construct (initial block)
        bad_v = self.root / "bad.v"
        bad_v.write_text("module m(input a, output reg y); initial y = 0; endmodule\n")
        p_hdl = Project.new(self.root / "hdl_bad").add("constant", "a", width=1)
        p_hdl.import_source("verilog", "m", bad_v).connect("a.out", "m.a").save()
        r_hdl = self._cli("check", p_hdl.root)
        self.assertEqual(r_hdl.returncode, 2)
        d_hdl = json.loads(r_hdl.stdout)
        self.assertFalse(d_hdl["ok"])
        self.assertIn("unsupported Verilog", d_hdl["error"])

        # 2. Invalid register accesses (RO write, unaligned, unmapped)
        p_bus = Project.new(self.root / "bus_bad").add_bus("b", "5ns").add("constant", "ro_reg", width=8, value=7)
        p_bus.map_register("b", 0x1000, "ro_reg", "ro")
        with p_bus.build() as sim:
            self.assertEqual(sim.transact("b", "write", 0x1000, 1)["status"], ACCESS)
            self.assertEqual(sim.transact("b", "read", 0x1002)["status"], ALIGNMENT)
            self.assertEqual(sim.transact("b", "read", 0x2000)["status"], UNMAPPED)

        # 3. Failing assertion & 4. Unfulfilled wait
        p_dig = Project.load(ROOT / "examples/digital").clone(self.root / "dig")
        m_file = self.root / "fail_measure.json"
        m_file.write_text(json.dumps({
            "schema": 1, "duration": "50ns", "sample_period": "10ns",
            "bindings": {"c": "count"},
            "measurements": [{"id": "bound", "metric": "maximum", "expression": "c", "maximum": 1}],
        }))
        r_m = self._cli("measure", p_dig.root, m_file)
        self.assertEqual(r_m.returncode, 1)
        d_m = json.loads(r_m.stdout)
        self.assertEqual(d_m["code"], "ASSERTION_FAILED")
        self.assertFalse(d_m["result"]["passed"])

        r_u = self._cli("until", p_dig.root, '{"signal":"count","op":"eq","value":200}', "--duration", "40ns")
        self.assertEqual(r_u.returncode, 1)
        d_u = json.loads(r_u.stdout)
        self.assertEqual(d_u["code"], "CONDITION_UNFULFILLED")
        self.assertFalse(d_u["result"]["matched"])

        rec = record(
            "A12",
            configuration={"cases": ["unsupported_hdl", "invalid_mmio", "failing_assertion", "unfulfilled_wait"]},
            expected={"distinct_structured_failures": True, "nonzero_exits": True},
            observed={"hdl_rc": r_hdl.returncode, "measure_rc": r_m.returncode, "until_rc": r_u.returncode},
            status="passed",
        )
        self.assertEqual(rec["status"], "passed")


if __name__ == "__main__":
    unittest.main()
