"""Independent digital and Verilog arithmetic correctness tests across width boundaries.

All expected values are derived directly in arbitrary-precision Python arithmetic
rather than comparing two executions of the same emitter. Optional cross-checking
against Icarus Verilog runs only when iverilog/vvp are installed on the host.
"""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from jem import Project

BOUNDARY_WIDTHS = (1, 2, 7, 8, 16, 31, 32, 33, 63, 64)


def mask(w):
    return (1 << w) - 1


def to_signed(v, w):
    v &= mask(w)
    sign = 1 << (w - 1)
    return v - (1 << w) if v & sign else v


def samples_for(w):
    m = mask(w)
    half = 1 << (w - 1)
    vals = [0, 1, m, half, (half - 1) & m, (m - 1) & m]
    if w >= 4:
        vals.extend([0x5 & m, (half + 3) & m])
    return list(dict.fromkeys(vals))


class DigitalCorrectnessTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self._case = 0

    def _run_verilog(self, source, inputs, *, params=None, sequential=False):
        self._case += 1
        case_dir = self.root / f"case_{self._case}"
        case_dir.mkdir()
        path = case_dir / "dut.v"
        path.write_text(source)
        p = Project.new(case_dir / "proj")
        if sequential:
            p.add("clock", "clk", period="10ns")
        for name, (w, val) in inputs.items():
            p.add("constant", name, width=w, value=val)
        p.import_source("verilog_seq" if sequential else "verilog", "dut", path, **(dict(parameters=params) if params else {}))
        if sequential:
            p.connect("clk.out", "dut.clk")
        for name in inputs:
            p.connect(f"{name}.out", f"dut.{name}")
        return p

    def test_boundary_widths_unsigned_and_signed_arithmetic(self):
        """Test +, -, *, unary ~/-, and wraparound across 1..64 bit boundaries."""
        for w in BOUNDARY_WIDTHS:
            m = mask(w)
            src = f"""
            module dut(
                input [{w-1}:0] ua, ub,
                input signed [{w-1}:0] sa, sb,
                output [{w-1}:0] uadd, usub, umul, unot, uneg,
                output signed [{w-1}:0] sadd, ssub, smul, sneg,
                output u_lt, s_lt, u_eq, s_eq
            );
              assign uadd = ua + ub;
              assign usub = ua - ub;
              assign umul = ua * ub;
              assign unot = ~ua;
              assign uneg = -ua;
              assign sadd = sa + sb;
              assign ssub = sa - sb;
              assign smul = sa * sb;
              assign sneg = -sa;
              assign u_lt = ua < ub;
              assign s_lt = sa < sb;
              assign u_eq = ua == ub;
              assign s_eq = sa == sb;
            endmodule
            """
            p = self._run_verilog(src, {"ua": (w, 0), "ub": (w, 0), "sa": (w, 0), "sb": (w, 0)})
            vals = samples_for(w)
            with self.subTest(width=w), p.build("strict") as sim:
                for a in vals:
                    for b in vals[:4]:
                        sim.set("ua", a); sim.set("ub", b)
                        sim.set("sa", a); sim.set("sb", b)
                        sa_i, sb_i = to_signed(a, w), to_signed(b, w)
                        self.assertEqual(sim.peek("dut.uadd"), (a + b) & m)
                        self.assertEqual(sim.peek("dut.usub"), (a - b) & m)
                        self.assertEqual(sim.peek("dut.umul"), (a * b) & m)
                        self.assertEqual(sim.peek("dut.unot"), (~a) & m)
                        self.assertEqual(sim.peek("dut.uneg"), (-a) & m)
                        self.assertEqual(sim.peek("dut.sadd"), (sa_i + sb_i) & m)
                        self.assertEqual(sim.peek("dut.ssub"), (sa_i - sb_i) & m)
                        self.assertEqual(sim.peek("dut.smul"), (sa_i * sb_i) & m)
                        self.assertEqual(sim.peek("dut.sneg"), (-sa_i) & m)
                        self.assertEqual(sim.peek("dut.u_lt"), int(a < b))
                        self.assertEqual(sim.peek("dut.s_lt"), int(sa_i < sb_i))
                        self.assertEqual(sim.peek("dut.u_eq"), int(a == b))
                        self.assertEqual(sim.peek("dut.s_eq"), int(sa_i == sb_i))

    def test_logical_and_arithmetic_shifts_across_boundaries(self):
        """Test <<, >>, <<<, >>> across 1..64 bits and shift counts including 0, w-1, w, >=64."""
        for w in (1, 7, 8, 31, 32, 33, 63, 64):
            m = mask(w)
            src = f"""
            module dut(
                input [{w-1}:0] u,
                input signed [{w-1}:0] s,
                input [7:0] sh,
                output [{w-1}:0] shl_u, shr_u,
                output signed [{w-1}:0] sra_s, shl_s, shr_s
            );
              assign shl_u = u << sh;
              assign shr_u = u >> sh;
              assign sra_s = s >>> sh;
              assign shl_s = s <<< sh;
              assign shr_s = s >> sh;
            endmodule
            """
            p = self._run_verilog(src, {"u": (w, 0), "s": (w, 0), "sh": (8, 0)})
            shifts = list(dict.fromkeys([0, 1, max(0, w - 1), w, min(63, w + 1), 64, 127]))
            with self.subTest(width=w), p.build("strict") as sim:
                for val in samples_for(w)[:5]:
                    sval = to_signed(val, w)
                    sim.set("u", val); sim.set("s", val)
                    for sh in shifts:
                        sim.set("sh", sh)
                        exp_shl = ((val << sh) & m) if sh < 64 else 0
                        exp_shr = (val >> sh) if sh < 64 else 0
                        exp_sra = ((sval >> sh) & m) if sh < 64 else (m if sval < 0 else 0)
                        self.assertEqual(sim.peek("dut.shl_u"), exp_shl, (w, val, sh))
                        self.assertEqual(sim.peek("dut.shr_u"), exp_shr, (w, val, sh))
                        self.assertEqual(sim.peek("dut.sra_s"), exp_sra, (w, val, sh))
                        self.assertEqual(sim.peek("dut.shl_s"), exp_shl, (w, val, sh))
                        self.assertEqual(sim.peek("dut.shr_s"), exp_shr, (w, val, sh))

    def test_sign_and_zero_extension_and_truncation(self):
        """Verify sign/zero extension and truncation in Verilog and native IP blocks."""
        pairs = ((1, 8), (1, 64), (7, 32), (8, 33), (31, 32), (32, 33), (32, 64), (33, 64), (63, 64))
        for src_w, dst_w in pairs:
            src = f"""
            module dut(
                input [{src_w-1}:0] u,
                input signed [{src_w-1}:0] s,
                output [{dst_w-1}:0] zext,
                output signed [{dst_w-1}:0] sext,
                output [{src_w-1}:0] trunc_back
            );
              assign zext = u;
              assign sext = s;
              assign trunc_back = sext[{src_w-1}:0];
            endmodule
            """
            p = self._run_verilog(src, {"u": (src_w, 0), "s": (src_w, 0)})
            p.add("zero_extend", "ze", input_width=src_w, width=dst_w)
            p.add("sign_extend", "se", input_width=src_w, width=dst_w)
            p.connect("u.out", "ze.a").connect("s.out", "se.a")
            with self.subTest(src_w=src_w, dst_w=dst_w), p.build("strict") as sim:
                for val in samples_for(src_w):
                    sim.set("u", val); sim.set("s", val)
                    exp_z = val & mask(dst_w)
                    exp_s = to_signed(val, src_w) & mask(dst_w)
                    self.assertEqual(sim.peek("dut.zext"), exp_z)
                    self.assertEqual(sim.peek("dut.sext"), exp_s)
                    self.assertEqual(sim.peek("dut.trunc_back"), val & mask(src_w))
                    self.assertEqual(sim.peek("ze"), exp_z)
                    self.assertEqual(sim.peek("se"), exp_s)

    def test_wide_multiplication_intermediate_widths(self):
        """Signed and unsigned multiplication assigned to 2*W outputs up to 64 bits."""
        for w in (2, 7, 8, 16, 31, 32):
            out_w = 2 * w
            src = f"""
            module dut(
                input [{w-1}:0] ua, ub,
                input signed [{w-1}:0] sa, sb,
                output [{out_w-1}:0] up,
                output signed [{out_w-1}:0] sp,
                output [{out_w-1}:0] mixed
            );
              assign up = ua * ub;
              assign sp = sa * sb;
              assign mixed = sa * ub;
            endmodule
            """
            p = self._run_verilog(src, {"ua": (w, 0), "ub": (w, 0), "sa": (w, 0), "sb": (w, 0)})
            with self.subTest(width=w), p.build("strict") as sim:
                for a in samples_for(w)[:5]:
                    for b in samples_for(w)[:5]:
                        sim.set("ua", a); sim.set("ub", b)
                        sim.set("sa", a); sim.set("sb", b)
                        self.assertEqual(sim.peek("dut.up"), (a * b) & mask(out_w))
                        self.assertEqual(sim.peek("dut.sp"), (to_signed(a, w) * to_signed(b, w)) & mask(out_w))
                        # In Verilog, mixing signed and unsigned yields unsigned operands.
                        self.assertEqual(sim.peek("dut.mixed"), (a * b) & mask(out_w))

    def test_concatenation_replication_and_embedded_comparisons(self):
        """Comparisons embedded in wide concatenations, shifts, negations and conditionals."""
        src = """
        module dut(
            input signed [7:0] a, b,
            input [31:0] w32,
            input sel,
            output [63:0] pack_cmp,
            output [63:0] cmp_shift,
            output [63:0] cmp_neg,
            output [63:0] rep_high,
            output signed [15:0] mux_signed,
            output [15:0] mux_mixed
        );
          assign pack_cmp = {a < b, w32, {31{a == b}}};
          assign cmp_shift = (a < b) << 63;
          assign cmp_neg = -(a < b);
          assign rep_high = {2{w32}};
          assign mux_signed = sel ? a : b;
          assign mux_mixed = sel ? a : 8'h05;
        endmodule
        """
        p = self._run_verilog(src, {"a": (8, 0), "b": (8, 0), "w32": (32, 0), "sel": (1, 0)})
        with p.build("strict") as sim:
            cases = [
                (0xFE, 0x03, 0xA5A55A5A, 1),  # -2 < 3
                (0x03, 0xFE, 0x80000001, 0),  # 3 > -2
                (0x80, 0x80, 0xFFFFFFFF, 1),  # -128 == -128
                (0x7F, 0x80, 0x00000001, 0),  # 127 > -128
            ]
            for a, b, w32, sel in cases:
                sim.set("a", a); sim.set("b", b); sim.set("w32", w32); sim.set("sel", sel)
                lt = int(to_signed(a, 8) < to_signed(b, 8))
                eq = int(a == b)
                exp_pack = (lt << 63) | (w32 << 31) | (mask(31) if eq else 0)
                self.assertEqual(sim.peek("dut.pack_cmp"), exp_pack)
                self.assertEqual(sim.peek("dut.cmp_shift"), lt << 63)
                self.assertEqual(sim.peek("dut.cmp_neg"), (-lt) & mask(64))
                self.assertEqual(sim.peek("dut.rep_high"), (w32 << 32) | w32)
                self.assertEqual(sim.peek("dut.mux_signed"), to_signed(a if sel else b, 8) & 0xFFFF)
                # Mixed signed/unsigned conditional zero-extends the selected branch in Verilog.
                self.assertEqual(sim.peek("dut.mux_mixed"), (a if sel else 5) & 0xFFFF)

    def test_simultaneous_nonblocking_assignments_and_priority(self):
        """Simultaneous NBAs sample pre-edge state; later NBAs override earlier ones."""
        src = """
        module dut(
            input clk,
            input [1:0] mode,
            input signed [7:0] din,
            output reg [15:0] x,
            output reg [15:0] y,
            output reg signed [15:0] acc
        );
          always @(posedge clk) begin
            x <= y;
            y <= x;
            case (mode)
              2'd0: begin
                x <= 16'h1234;
                y <= 16'h5678;
                acc <= din;
              end
              2'd1: begin
                acc <= acc + din;
              end
              2'd2: begin
                x <= y + 16'd1;
                x <= y + 16'd2;
              end
              default: begin
                acc <= -acc;
              end
            endcase
          end
        endmodule
        """
        p = self._run_verilog(src, {"mode": (2, 0), "din": (8, 0)}, sequential=True)
        with p.build("strict") as sim:
            # Independent cycle-by-cycle Python reference model.
            x, y, acc = 0, 0, 0
            steps = [
                (0, 0xFE),  # load x=0x1234, y=0x5678, acc=-2
                (1, 0x05),  # swap x/y, acc = -2 + 5 = 3
                (1, 0x80),  # swap x/y, acc = 3 + (-128) = -125
                (2, 0x00),  # x overridden to old_y + 2, y = old_x, acc held
                (3, 0x00),  # swap x/y, acc = -acc = +125
            ]
            for mode, din in steps:
                sim.set("mode", mode); sim.set("din", din)
                sim.step("clk")
                nx, ny, nacc = y, x, acc
                sdin = to_signed(din, 8)
                if mode == 0:
                    nx, ny, nacc = 0x1234, 0x5678, sdin & 0xFFFF
                elif mode == 1:
                    nacc = (to_signed(acc, 16) + sdin) & 0xFFFF
                elif mode == 2:
                    nx = (y + 2) & 0xFFFF
                else:
                    nacc = (-to_signed(acc, 16)) & 0xFFFF
                x, y, acc = nx, ny, nacc
                self.assertEqual((sim.peek("dut.x"), sim.peek("dut.y"), sim.peek("dut.acc")), (x, y, acc))

    @unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "optional iverilog dev cross-check")
    def test_optional_iverilog_cross_check(self):
        """Optional development-only cross-check against Icarus Verilog when installed."""
        dut_src = """
        module dut(
            input signed [15:0] a, b,
            input [3:0] sh,
            output signed [31:0] prod,
            output signed [15:0] sra,
            output [63:0] packed
        );
          assign prod = a * b;
          assign sra = a >>> sh;
          assign packed = {a < b, 15'd0, prod, a};
        endmodule
        """
        dut_path = self.root / "dut.v"
        dut_path.write_text(dut_src)
        vectors = [(0xFFFE, 0x0007, 1), (0x8000, 0x8000, 15), (0x7FFF, 0xFFFF, 4), (0x0000, 0x1234, 0)]
        tb_lines = [
            "module tb;",
            "  reg signed [15:0] a, b; reg [3:0] sh;",
            "  wire signed [31:0] prod; wire signed [15:0] sra; wire [63:0] packed;",
            "  dut u(.a(a), .b(b), .sh(sh), .prod(prod), .sra(sra), .packed(packed));",
            "  initial begin",
        ]
        for a, b, sh in vectors:
            tb_lines.append(f"    a=16'h{a:04x}; b=16'h{b:04x}; sh=4'd{sh}; #1; $display(\"%h %h %h\", prod, sra, packed);")
        # Keep vvp's $finish diagnostic out of the hexadecimal output.
        tb_lines.extend(["    $finish(0);", "  end", "endmodule"])
        tb_path = self.root / "tb.v"
        tb_path.write_text("\n".join(tb_lines) + "\n")
        sim_bin = self.root / "sim.vvp"
        subprocess.run(["iverilog", "-g2001", "-o", str(sim_bin), str(dut_path), str(tb_path)], check=True)
        out = subprocess.run(["vvp", str(sim_bin)], capture_output=True, text=True, check=True).stdout.strip().splitlines()
        self.assertEqual(len(out), len(vectors))
        iv_results = [tuple(int(tok, 16) for tok in line.split()) for line in out]

        p = self._run_verilog(dut_src, {"a": (16, 0), "b": (16, 0), "sh": (4, 0)})
        with p.build("strict") as sim:
            for (a, b, sh), expected in zip(vectors, iv_results):
                sim.set("a", a); sim.set("b", b); sim.set("sh", sh)
                self.assertEqual((sim.peek("dut.prod"), sim.peek("dut.sra"), sim.peek("dut.packed")), expected)


if __name__ == "__main__":
    unittest.main()
