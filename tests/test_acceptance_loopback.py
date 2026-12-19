"""Formal SPEC.md §11 end-to-end SoC loopback acceptance test (A13)."""
from pathlib import Path
import tempfile
import unittest

from jem import Project
from jem.repro import read, replay
from tests._acceptance import record


CPU_SOURCE = """
#include "jem.h"

/* Minimal A13 supervisor task:
 * 0x1000: control_inc (rw)  - counter increment (configured to 1)
 * 0x1004: enable_reg  (rw)  - bit 0 enables counting & capture
 * 0x1008: ready_reg   (rw)  - asserted once enable takes effect
 * 0x100C: cap_status  (ro)  - current capture register byte
 * 0x1010: out_status  (ro)  - current counter output byte
 */
void jem_task(const JemTaskInput *in, JemTaskOutput *out) {
    out->operation = JEM_IDLE;
    out->state = in->state;
    out->output = in->a;
    if (in->state == 0) {
        out->operation = JEM_WRITE;
        out->address = 0x1000u;
        out->value = 1u;
        out->state = 1u;
    } else if (in->state == 1) {
        out->operation = JEM_WRITE;
        out->address = 0x1004u;
        out->value = 1u;
        out->state = 2u;
    } else if (in->state == 2) {
        out->operation = JEM_WRITE;
        out->address = 0x1008u;
        out->value = 1u;
        out->state = 3u;
    } else if (in->state == 3) {
        /* Wait until freeze_req is asserted (after edge 256 wrap). */
        if (in->a) {
            out->operation = JEM_WRITE;
            out->address = 0x1004u;
            out->value = 0u; /* disable counting and freeze capture in one transaction */
            out->state = 4u;
        }
    } else if (in->state == 4) {
        out->operation = JEM_READ;
        out->address = 0x100Cu;
        out->state = 5u;
    } else if (in->state == 5) {
        out->output = in->data;
        out->operation = JEM_HALT;
        out->state = 6u;
    }
}
"""

ENV_SOURCE = """
def evaluate(a, b, time_ps, old, param):
    return (a ^ b) & 0xFF
"""

COUNTER_VERILOG = """
module a13_counter(
    input clk,
    input en,
    input [7:0] inc,
    output reg [7:0] out
);
  always @(posedge clk) begin
    if (en) out <= out + inc;
  end
endmodule
"""


class AcceptanceLoopbackTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def _build_loopback(self, folder, *, extra_return_register=False):
        cpu_c = self.root / "cpu0.c"
        env_py = self.root / "env0.py"
        cnt_v = self.root / "a13_counter.v"
        cpu_c.write_text(CPU_SOURCE)
        env_py.write_text(ENV_SOURCE)
        cnt_v.write_text(COUNTER_VERILOG)

        p = Project.new(folder)
        p.add_bus("soc_bus", latency="5ns")
        p.add("clock", "clk", period="10ns")

        # Mapped control/status registers on fpga0
        p.add("mmio_register", "inc_reg", width=8, initial=0, device="fpga0")
        p.add("mmio_register", "en_reg", width=1, initial=0, device="fpga0")
        p.add("mmio_register", "ready_reg", width=1, initial=0, device="fpga0")
        p.add("constant", "mask", width=8, value=0)
        p.add("constant", "freeze_req", width=8, value=0)

        # FPGA counter & capture register (enabled together by en_reg)
        p.import_source("verilog_seq", "fpga0_counter", cnt_v, device="fpga0")
        p.add("register_enable", "capture", width=8, initial=0, device="fpga0")

        # Separate Python environment returning outgoing byte XOR runtime mask
        p.import_source("python", "env0", env_py, width=8, checkpoint="stateless")

        # Native C supervisor cpu0
        p.import_source("processor_mmio", "cpu0", cpu_c, bus="soc_bus", width=8)

        # Wire clocks and data path
        p.connect("clk.out", "cpu0.clk")
        p.connect("freeze_req.out", "cpu0.a")
        p.connect("clk.out", "fpga0_counter.clk")
        p.connect("en_reg.out", "fpga0_counter.en")
        p.connect("inc_reg.out", "fpga0_counter.inc")

        p.connect("fpga0_counter.out", "env0.a")
        p.connect("mask.out", "env0.b")

        if extra_return_register:
            p.add("register", "extra_pipe", width=8, initial=0, device="fpga0")
            p.connect("clk.out", "extra_pipe.clk")
            p.connect("env0.out", "extra_pipe.a")
            p.connect("extra_pipe.out", "capture.a")
        else:
            p.connect("env0.out", "capture.a")
        p.connect("en_reg.out", "capture.b")
        p.connect("clk.out", "capture.clk")

        p.map_register("soc_bus", 0x1000, "inc_reg", "rw")
        p.map_register("soc_bus", 0x1004, "en_reg", "rw")
        p.map_register("soc_bus", 0x1008, "ready_reg", "rw")
        p.map_register("soc_bus", 0x100C, "capture", "ro")
        p.map_register("soc_bus", 0x1010, "fpga0_counter", "ro")
        p.save()
        return p

    def test_a13_end_to_end_soc_loopback_and_remaining_blockers(self):
        """A13: Prescribed cpu0/fpga0/env0 loopback, mask change, wrap, freeze, clone+replay, and latency negative test."""
        p = self._build_loopback(self.root / "loopback")
        rec_file = self.root / "a13_record.json"

        def run_sequence(project, *, record_path=None):
            with project.build(trust=True, record=record_path is not None) as sim:
                # 1. Boot: counter and capture start at 0; step until first enabled edge completes.
                self.assertEqual((sim.peek("fpga0_counter"), sim.peek("capture")), (0, 0))
                while not sim.peek("en_reg"):
                    sim.step("clk")
                # The write to en_reg completed mid-cycle (at 25 ns), so this edge (30 ns) is enabled edge #1.
                outputs = [sim.peek("fpga0_counter")]
                captures = [sim.peek("capture")]
                for _ in range(3):
                    sim.step("clk")
                    outputs.append(sim.peek("fpga0_counter"))
                    captures.append(sim.peek("capture"))
                ready_seen = sim.peek("ready_reg")

                # 2. Pause after edge 4, set mask to 1, resume for edge 5.
                sim.set("mask", 1)
                sim.step("clk")
                edge5_out = sim.peek("fpga0_counter")
                edge5_cap = sim.peek("capture")  # pre-edge counter=4 XOR mask=1 -> 5

                # 3. Advance through edge 256 (251 more edges) so 8-bit counter wraps to 0.
                sim.step("clk", 251)
                edge256_out = sim.peek("fpga0_counter")
                edge256_cap = sim.peek("capture")  # pre-edge 255 XOR 1 -> 254

                # Trigger C task to disable counting and freeze capture in a single write, then read back.
                sim.set("freeze_req", 1)
                for _ in range(6):
                    sim.step("clk")
                    if sim.tasks["cpu0"]["halted"]:
                        break
                frozen_cap = sim.peek("capture")
                cpu_readback = sim.peek("cpu0")
                txs = sim.transactions()["records"]
                if record_path is not None:
                    sim.save_record(record_path)
                return {
                    "outputs_1_4": outputs,
                    "captures_1_4": captures,
                    "ready_seen": ready_seen,
                    "edge5": (edge5_out, edge5_cap),
                    "edge256": (edge256_out, edge256_cap),
                    "halted": sim.tasks["cpu0"]["halted"],
                    "frozen_cap": frozen_cap,
                    "cpu_readback": cpu_readback,
                    "tx_order": [(r["operation"], r["address"], r["value"], r["result"]) for r in txs],
                }

        obs = run_sequence(p, record_path=rec_file)
        self.assertEqual(obs["outputs_1_4"], [1, 2, 3, 4])
        self.assertEqual(obs["captures_1_4"], [0, 1, 2, 3])
        self.assertEqual(obs["ready_seen"], 1)
        self.assertEqual(obs["edge5"], (5, 5))
        self.assertEqual(obs["edge256"], (0, 254))
        self.assertTrue(obs["halted"])
        self.assertEqual(obs["cpu_readback"], obs["frozen_cap"])

        # 4. Clone to another directory, reopen, re-run and replay recorded transcript.
        reopened_dir = self.root / "relocated_loopback"
        p.clone(reopened_dir)
        reopened = Project.load(reopened_dir)
        obs2 = run_sequence(reopened)
        self.assertEqual(obs, obs2)
        rep = replay(reopened, read(rec_file, "record"), trust=True)
        self.assertTrue(rep["passed"])

        # 5. Negative test: inserting an extra register in the return path breaks original latency assertion.
        p_extra = self._build_loopback(self.root / "loopback_extra", extra_return_register=True)
        obs_extra = run_sequence(p_extra)
        self.assertNotEqual(obs_extra["captures_1_4"], [0, 1, 2, 3])
        self.assertNotEqual(obs_extra["edge5"][1], 5)

        rec = record(
            "A13",
            configuration={"instances": ["cpu0", "fpga0", "env0"], "clock": "10ns", "bus_latency": "5ns"},
            expected={"outputs_1_4": [1, 2, 3, 4], "captures_1_4": [0, 1, 2, 3], "edge5_cap": 5, "wrap_at_256": 0, "negative_latency_fails": True},
            observed=obs,
            status="partial",
            limitations=[
                "v0.9.0 blocker: declarative bit-field register banks (combining independent enable/freeze/ready fields in one typed register map) and formal board startup sequence remain for v0.9.0."
            ],
        )
        self.assertEqual(rec["status"], "partial")


if __name__ == "__main__":
    unittest.main()
