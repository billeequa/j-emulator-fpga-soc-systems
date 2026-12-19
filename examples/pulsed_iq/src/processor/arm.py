"""Modeled ARM firmware task: live TCP configuration, virtual-time pulse ramps, MMIO."""
import argparse
from collections import deque
import json
import math
import socketserver
import threading

from jem.tcp import serve_model

ADDR = {"gi": 0x1000, "gq": 0x1004, "sp": 0x1008, "ff": 0x100C, "commit": 0x1010, "ack": 0x1014}
DEFAULT = {"kp_i": .8, "ki_i": .025, "kp_q": .8, "ki_q": .025,
           "sp_i": .35, "sp_q": .10, "ff_i": .35, "ff_q": .10,
           "ramp_up_us": 3.2, "flat_us": 12.8, "ramp_down_us": 3.2,
           "off_us": 12.8, "ff_ramp_up_us": 3.2, "ff_ramp_down_us": 3.2, "enable": False}
UPDATE_PS = 400_000  # 400 ns: ARM virtual-time update grid, not the 50 ns FPGA PI clock.

def q14(x):
    return round(x * 16384) & 0xffff

def pair(a, b):
    return q14(a) | (q14(b) << 16)

def validate(data):
    for key, value in data.items():
        if key not in DEFAULT:
            raise ValueError(f"Unknown parameter: {key}")
        if key == "enable":
            if type(value) is not bool: raise ValueError("enable must be boolean")
        elif type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError(f"{key} must be finite numeric")
        elif key.startswith(("kp_", "ki_")) and not 0 <= value <= 1.5:
            raise ValueError(f"{key} must be within 0..1.5")
        elif key.startswith(("sp_", "ff_")) and not key.endswith("_us") and abs(value) > 1:
            raise ValueError(f"{key} must be within -1..1")
        elif key.endswith("_us") and not .4 <= value <= 10000:
            raise ValueError(f"{key}: duration must be within 0.4..10000 us")
    total = data["ramp_up_us"] + data["flat_us"] + data["ramp_down_us"]
    if data["ff_ramp_up_us"] + data["ff_ramp_down_us"] > total:
        raise ValueError("Feedforward ramps overlap")

def envelope(t, up, end, down):
    if t < 0 or t >= end: return 0.0
    return min(1.0, t / up, (end - t) / down)

class Arm:
    def __init__(self):
        self.lock = threading.RLock()
        self.desired = DEFAULT.copy()
        self.generation = 0
        self.reset()

    def reset(self):
        self.queue = deque()
        self.origin = None
        self.enabled = False
        self.next_due = 0
        self.seq = 0
        self.waiting = None
        self.read_pending = False
        self.last_words = {}
        self.last_generation = -1
        self.applied_generation = -1
        self.applied_commit = 0
        self.time_ps = 0
        self.writes = 0
        self.reads = 0
        self.pulse_phase_us = None
        self.sp_scale = self.ff_scale = 0.0

    def control(self, request):
        with self.lock:
            if request.get("op") == "configure":
                changes = request.get("values")
                if not isinstance(changes, dict): raise ValueError("values must be an object")
                data = self.desired | changes
                validate(data)
                self.desired = data
                self.generation += 1
            elif request.get("op") != "status":
                raise ValueError("Expected configure or status")
            return {"generation": self.generation, "applied_generation": self.applied_generation,
                    "ack": self.applied_commit, "desired": self.desired.copy(), "time_ps": self.time_ps,
                    "mmio_writes": self.writes, "mmio_reads": self.reads, "pulse_phase_us": self.pulse_phase_us,
                    "setpoint_scale": self.sp_scale, "feedforward_scale": self.ff_scale,
                    "pending": bool(self.queue or self.waiting)}

    def step(self, request):
        with self.lock:
            if request["op"] == "reset":
                self.reset()
                return {}
            task = request["task"]
            t = self.time_ps = request["time_ps"]
            if task["status"] != 0:
                raise RuntimeError(f"MMIO transaction failed: {task['status']}")
            if self.read_pending:
                self.read_pending = False
                if self.waiting is not None and task["data"] == self.waiting[0]:
                    self.applied_commit, self.applied_generation = self.waiting
                    self.waiting = None
            if self.queue:
                key, value = self.queue.popleft()
                self.writes += 1
                return {"operation": "write", "address": ADDR[key], "value": value, "output": self.writes}
            if self.waiting is not None:
                self.read_pending = True
                self.reads += 1
                return {"operation": "read", "address": ADDR["ack"]}
            if t < self.next_due:
                return {"operation": "idle"}
            self.next_due = (t // UPDATE_PS + 1) * UPDATE_PS
            p = self.desired
            if p["enable"] and not self.enabled:
                self.origin = self.next_due + 2 * UPDATE_PS  # allow initial gain commit before first ramp
            if not p["enable"]: self.origin = None
            self.enabled = p["enable"]
            end = p["ramp_up_us"] + p["flat_us"] + p["ramp_down_us"]
            period_ps = round((end + p["off_us"]) * 1e6)
            # Virtual time only. Sampling at a finite ARM update rate creates steps.
            phase = ((t - self.origin) % period_ps) / 1e6 if self.origin is not None and t >= self.origin else -1
            gate = 0 <= phase < end
            self.pulse_phase_us = phase if phase >= 0 else None
            self.sp_scale = envelope(phase, p["ramp_up_us"], end, p["ramp_down_us"])
            self.ff_scale = envelope(phase, p["ff_ramp_up_us"], end, p["ff_ramp_down_us"])
            words = {"gi": pair(p["kp_i"], p["ki_i"]), "gq": pair(p["kp_q"], p["ki_q"]),
                     "sp": pair(p["sp_i"] * self.sp_scale, p["sp_q"] * self.sp_scale),
                     "ff": pair(p["ff_i"] * self.ff_scale, p["ff_q"] * self.ff_scale)}
            if words != self.last_words or gate != bool(self.applied_commit & 0x10000) or self.generation != self.last_generation:
                self.seq = (self.seq + 1) & 0xffff
                commit = self.seq | (int(gate) << 16)
                self.queue.extend((key, value) for key, value in words.items() if self.last_words.get(key) != value)
                self.queue.append(("commit", commit))
                self.last_words = words
                self.last_generation = self.generation
                self.waiting = (commit, self.generation)
                key, value = self.queue.popleft()
                self.writes += 1
                return {"operation": "write", "address": ADDR[key], "value": value, "output": self.writes}
            return {"operation": "idle"}

class ControlHandler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(5)
        try:
            raw = self.rfile.readline(16385)
            if len(raw) > 16384 or not raw.endswith(b"\n"): raise ValueError("Invalid control frame")
            request = json.loads(raw)
            result = self.server.arm.control(request)
            reply = {"ok": True, "result": result}
        except Exception as e:
            reply = {"ok": False, "error": str(e)}
        self.wfile.write(json.dumps(reply, allow_nan=False).encode() + b"\n")

class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-port", type=int, default=8872)
    parser.add_argument("--control-port", type=int, default=8873)
    opts = parser.parse_args()
    arm = Arm()
    with Server(("127.0.0.1", opts.control_port), ControlHandler) as control:
        control.arm = arm
        thread = threading.Thread(target=control.serve_forever, daemon=True)
        thread.start()
        try:
            serve_model(arm.step, port=opts.model_port,
                        ready=lambda port: print(f"ARM ready {port}; control {opts.control_port}", flush=True))
        finally:
            control.shutdown()
