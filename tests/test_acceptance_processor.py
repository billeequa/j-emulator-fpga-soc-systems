"""Formal SPEC.md §11 processor, MMIO, and startup acceptance test (A09)."""
from pathlib import Path
import tempfile
import unittest

from jem import Project
from jem.mmio import OK
from tests._acceptance import record

ROOT = Path(__file__).resolve().parents[1]


class AcceptanceProcessorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_a09_processor_boot_mmio_rc_flag_interrupt_and_blockers(self):
        """A09: Native C boot, timed MMIO, probe-preserving rc flag, and explicit v0.9.0 blockers."""
        # 1. Verify existing timed C MMIO boot and coincident-edge commit in examples/mmio.
        mmio_proj = Project.load(ROOT / "examples/mmio")
        with mmio_proj.build(trust=True) as sim:
            sim.run("150ns", trace=False)
            self.assertTrue(sim.tasks["cpu"]["halted"])
            self.assertEqual(sim.peek("control"), 42)
            self.assertEqual(sim.peek("latched"), 42)
            self.assertEqual(sim.peek("flags"), 12)
            mmio_obs = {
                "halted": sim.tasks["cpu"]["halted"],
                "control": sim.peek("control"),
                "flags": sim.peek("flags"),
                "tx_count": len(sim.transactions()["records"]),
            }

        # 2. Verify read-to-clear (rc): passive probe preserves flag; bus read returns value and clears it.
        p = Project.new(self.root / "rc").add_bus("io", "5ns")
        p.add("mmio_register", "status", width=8, initial=0x5A)
        p.map_register("io", 0x1000, "status", "rc")
        with p.build() as sim:
            probed_before = sim.peek("status")
            probed_again = sim.peek("status")
            self.assertEqual((probed_before, probed_again), (0x5A, 0x5A))
            tx = sim.transact("io", "read", 0x1000)
            self.assertEqual(tx["status"], OK)
            self.assertEqual(tx["data"], 0x5A)
            probed_after = sim.peek("status")
            self.assertEqual(probed_after, 0)

        rec = record(
            "A09",
            configuration={"reused_fixture": "examples/mmio", "rc_initial": 0x5A},
            expected="Native C boot, timed MMIO, atomic shadow I/Q pair, IRQ, probe-preserving rc clear, failed-lock timeout",
            observed={
                "mmio_boot": mmio_obs,
                "rc_probe_preserves": (probed_before, probed_again),
                "rc_bus_read": tx["data"],
                "rc_after_read": probed_after,
            },
            status="partial",
            limitations=[
                "v0.9.0 blocker: reusable declarative register bank with bit-fields, byte enables, and shadow/atomic-commit IP not yet implemented.",
                "v0.9.0 blocker: multi-IRQ controller (pending/enable/mask/priority/ack) not yet implemented.",
                "v0.9.0 blocker: generic board startup sequence and failed-lock bounded timeout scenario not yet implemented.",
            ],
        )
        self.assertEqual(rec["status"], "partial")
        self.assertEqual(len(rec["limitations"]), 3)


if __name__ == "__main__":
    unittest.main()
