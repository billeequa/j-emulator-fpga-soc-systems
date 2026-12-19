"""Independent complex-envelope resonator with coherent scalar IF ports."""
import argparse
import cmath
import math

from jem.tcp import serve_model

class Resonator:
    def __init__(self, half_bandwidth_hz=100_000, detuning_hz=20_000):
        self.gamma = 2 * math.pi * half_bandwidth_hz
        self.pole = complex(-self.gamma, 2 * math.pi * detuning_hz)
        self.reset()

    def reset(self):
        self.field = self.drive = 0j
        self.samples = [0.0] * 4
        self.seen = 0

    def step(self, request):
        if request["op"] == "reset":
            self.reset()
            return {}
        x = request["inputs"]
        phase = x["phase"]
        dt = request["dt_ps"] * 1e-12
        # Exact zero-order-hold update, using the previous complete drive frame.
        a = cmath.exp(self.pole * dt)
        self.field = a * self.field + self.gamma * (a - 1) / self.pole * self.drive
        self.samples[phase] = x["drive"]
        self.seen |= 1 << phase
        if phase == 3 and self.seen == 15:
            s = self.samples
            self.drive = complex((s[0] - s[2]) / 2, (s[3] - s[1]) / 2)
            self.seen = 0
        v = self.field
        pick = (v.real, -v.imag, -v.real, v.imag)[phase]
        return {"outputs": {"out": pick, "phase": phase, "i": v.real, "q": v.imag,
                            "drive_i": self.drive.real, "drive_q": self.drive.imag}}

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8871)
    parser.add_argument("--half-bandwidth-hz", type=float, default=100_000)
    parser.add_argument("--detuning-hz", type=float, default=20_000)
    args = parser.parse_args()
    if not math.isfinite(args.half_bandwidth_hz) or args.half_bandwidth_hz <= 0 or not math.isfinite(args.detuning_hz):
        parser.error("Finite positive half bandwidth and finite detuning required")
    serve_model(Resonator(args.half_bandwidth_hz, args.detuning_hz).step, port=args.port,
                ready=lambda port: print(f"Plant ready {port}", flush=True))
