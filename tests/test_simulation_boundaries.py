"""Small, deterministic regressions for simulation and analysis boundaries."""
from pathlib import Path
import tempfile
import unittest

from jem import Project


class SimulationBoundaryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_boolean_concatenation(self):
        (self.root / "m.v").write_text("""
            module m(input [7:0] a,b, output [63:0] hi,mid,lo,rep);
              assign hi = {a==b, 63'b0};
              assign mid = {31'b0, a&&b, 32'b0};
              assign lo = {32'b0, a==b, 31'b0};
              assign rep = {64{a==b}};
            endmodule
        """)
        p = Project.new(self.root).add("constant", "a", width=8, value=1)
        p.add("constant", "b", width=8, value=1).add("verilog", "m", source="m.v")
        p.connect("a.out", "m.a").connect("b.out", "m.b")
        with p.build("strict") as sim:
            for b in (1, 2, 0):
                with self.subTest(b=b):
                    sim.set("b", b)
                    self.assertEqual(tuple(sim.peek("m."+k) for k in ("hi","mid","lo","rep")),
                                     ((b == 1) << 63, bool(b) << 32, (b == 1) << 31,
                                      (2**64 - 1) if b == 1 else 0))


if __name__ == "__main__":
    unittest.main()
