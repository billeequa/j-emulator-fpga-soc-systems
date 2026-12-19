# Pulsed I/Q PI controller — standalone application example

A closed-loop simulation of a detuned resonator with coherent 20 MHz IF transmission and reception, signed fixed-point FPGA PI, and an independent Python ARM-like task. This is a normalized laboratory model, **not commissioned RF firmware or a device-specific hardware design**. The emulator itself is unchanged.

The graph was originally built with individual J-Emulator commands. v0.8.1 rebuilds all 84 operations through one transactional `jem apply` followed by targeted port and strict checks (three CLI calls total); pass `--legacy` to use the original individual operations. No project manifest was hand-authored. Recreate it from the repository root:

```sh
PYTHONPATH=. python3 examples/pulsed_iq/experiments/build.py /tmp/my-pulsed-iq
python3 -m jem check /tmp/my-pulsed-iq --policy strict
```

## Architecture

```mermaid
flowchart TD
    PC["Outside Python client"] -->|TCP| ARM["ARM task: pulse and ramp scheduling"]
    ARM -->|Timed MMIO| REG["Shadow bank and coherent commit"]
    REG --> PI["I/Q PI plus feedforward"]
    PI --> DUC["SSB DUC and DAC"]
    DUC --> MODEL["Python resonator: complex envelope"]
    MODEL --> DDC["ADC and coherent DDC"]
    DDC --> PI
```

- **ARM workspace:** calculates both I/Q setpoint and independent I/Q feedforward envelopes in **virtual time** every 400 ns. Pulse shape and gains are external TCP parameters. The task writes changed 32-bit shadow registers over a timed MMIO bus and polls the read-only ACK over that bus. The FPGA applies all words atomically at the next 20 MHz controller sample. No outside client writes FPGA registers directly.
- **FPGA workspace:** four small supported Verilog modules, signed Q2.14 arithmetic with 36-bit Q28 integral/product state, independent gains per axis, per-axis +/-1 drive limit and feedforward-aware conditional anti-windup. A gate clears the integrators between pulses. The DUC captures I/Q together at a four-sample boundary. Phase is continuous through the pulse.
- **Environment workspace:** sampled 16-bit ADC/DAC, and an independent Python resonator. The plant receives the actual scalar DAC waveform; it recovers the drive from four coherent IF samples. It integrates its complex envelope exactly over each held-drive interval, then remodulates the pickup to the same IF. ADC latency and phase-tag delay are explicit.

Conventions:

`v_IF = I cos(theta) - Q sin(theta)`, so Q is positive for the positive imaginary part of the envelope. At 80 MS/s and 20 MHz IF, the four samples are exactly `I, -Q, -I, Q`. DDC averages opposite phases and publishes one I/Q pair per four samples. This Fs/4 architecture is deliberately simple; other carrier ratios need a general NCO/mixer/filter. The plant implements

```text
dV/dt = (-gamma + j*delta) V + gamma U
gamma = 2*pi*half_bandwidth_hz
delta = 2*pi*detuning_hz
```

using the exact complex exponential recurrence and a one-frame reconstructed-drive hold. The controller uses

```text
e = setpoint - measured
integral_trial = clamp(integral + Ki*e)
drive_trial = Kp*e + integral_trial + feedforward
integral = hold if trial saturates and Ki*e would worsen it; otherwise integral_trial
drive = clamp(Kp*e + integral + feedforward)
```

Ki is a **discrete gain per 50 ns update**, not a continuous gain in inverse seconds. Gain changes do not reset the integral while the pulse is active. Each axis is separately clipped; no circular/vector power limit or hardware protection interlocks are modeled.

## Run the complete test (recommended)

From the repository root, with ports 8871–8874 free:

```sh
PYTHONPATH=. python3 examples/pulsed_iq/experiments/verify.py --save examples/pulsed_iq/runs/verification
```

This launches the plant, ARM, and emulator service as separate processes, sends configuration and live gain changes to the ARM via TCP, runs two pulses and an intentional saturation test, checks exact PI words and SSB samples, and checks closed-loop tracking and analytic free ringdown. It prints JSON and exits nonzero on failure. The saved captures can be used with `jem plot --trace-file` or external analysis.

## Managed session (v0.8.1)

Launch the reviewed plant and ARM peers and shared browser/CLI service with one command. Leave ports 8871–8873 free.

```sh
python3 -m jem session examples/pulsed_iq --trust
```

In a separate terminal:

```sh
python3 examples/pulsed_iq/experiments/control.py configure '{"enable":true}'
python3 -m jem call measure --args "$(python3 -c 'import json; print(json.dumps({"definition":json.load(open("examples/pulsed_iq/experiments/measurements.json"))}))')"
```

The resulting compact JSON contains three assertions (complex flat-top RMS, drive bound, off-state residual) and no waveform payload. Start this measurement from reset. The browser at http://127.0.0.1:8765 uses that same simulation. Ctrl+C stops the session and its peers.

## Interactive operation

Start three separate terminals at the repository root:

```sh
PYTHONPATH=. python3 examples/pulsed_iq/src/environment/plant.py
```
```sh
PYTHONPATH=. python3 examples/pulsed_iq/src/processor/arm.py
```
```sh
python3 -m jem serve examples/pulsed_iq
```

Open http://127.0.0.1:8765. The plant and ARM must be running; enable execution of reviewed TCP peers in the browser. In another terminal send configuration:

```sh
python3 examples/pulsed_iq/experiments/control.py configure '{"enable":true,"kp_i":0.8,"ki_i":0.025,"kp_q":0.8,"ki_q":0.025,"sp_i":0.35,"sp_q":0.10,"ff_i":0.35,"ff_q":0.10}'
python3 examples/pulsed_iq/experiments/control.py status
```

Run or advance simulation in the browser. Changes are queued until virtual time advances. Gains and ramp parameters may be changed with a partial configure request. `"enable":false` turns off the pulse after the next ARM update/commit. The ARM process reports the generation accepted, the generation actually acknowledged, MMIO activity and last pulse phase. It uses only virtual time; pausing the emulator pauses the ramps. A reset restarts task timing but preserves the externally requested settings.

For scripted operation, replace the browser server with:

```sh
python3 -m jem serve-tcp examples/pulsed_iq --trust --port 8874
```

```python
from jem.tcp import ControlClient
with ControlClient(port=8874) as sim:
    print(sim.request("run", duration="32us", probes=["config.gate", "plant.i", "plant.q"],
                      sample_period="100ns"))
```

The TCP services are loopback-only, synchronous and unauthenticated. The browser and TCP control service own separate simulators; run only one against these two model processes.

## Defaults and adjustment

| Setting | Value |
|---|---:|
| FPGA / converter sample clock | 80 MHz |
| IF / PI update rate | 20 MHz |
| Modeled CPU task dispatch clock | 40 MHz |
| ARM ramp update grid | 400 ns |
| Setpoint rise / flat / fall / off | 3.2 / 12.8 / 3.2 / 12.8 us |
| Feedforward rise / fall | 3.2 / 3.2 us |
| Half bandwidth / detuning | 100 kHz / +20 kHz |
| Setpoint and feedforward I/Q targets | 0.35 / 0.10 |
| Kp / discrete Ki | 0.8 / 0.025 per axis |

Use `ramp_up_us`, `flat_us`, `ramp_down_us`, `off_us`, `ff_ramp_up_us`, `ff_ramp_down_us` and the four gain and four target values through the client. Ramps are staircases on the ARM grid, followed by MMIO/commit delay. Timing changes in flight may change the current pulse phase; change timing during off periods for unambiguous pulse shape. A 0.4 us minimum segment is enforced. The plant's bandwidth/detuning are independent startup arguments. The carrier is fixed to Fs/4 in this example.

## Register map

All words are 32-bit; each pair is two raw signed Q2.14 words. The high word is Q (or Ki), the low word is I (or Kp).

| Address | Name | Access |
|---|---|---|
| 0x1000 | I-axis gains (Ki, Kp) | RW shadow |
| 0x1004 | Q-axis gains (Ki, Kp) | RW shadow |
| 0x1008 | Setpoint (Q, I) | RW shadow |
| 0x100c | Feedforward (Q, I) | RW shadow |
| 0x1010 | Commit: bit 16 gate, bits 15:0 sequence | RW |
| 0x1014 | Active commit ACK | RO |

Writes take 10 ns modeled bus latency. The task waits for the matching ACK before staging another update. This is a modeled transactional interface, not a verified AXI/Avalon implementation.

## Debugging

Open the saved instrument layouts: `tracking`, `controller_i`, `controller_q`, `if_scope`. Observe raw ports using CLI probes or the graph signal explorer. The plots convert signed values to physical normalized quantities.

| Probe | Meaning |
|---|---|
| `config.gate, config.ack` | Pulse window and active coherent update |
| `config.sp_i, config.sp_q, config.ff_i, config.ff_q` | ARM-generated ramps |
| `config.kp_i, config.ki_i, config.kp_q, config.ki_q` | Latched gains |
| `ddc.i, ddc.q, ddc.tick` | Measured I/Q and update strobe |
| `pi_i.error, pi_i.p_debug, pi_i.i_debug, pi_i.integral, pi_i.drive, pi_i.saturated` | I error, P, I, full Q28 state, drive and saturation attempt; same for Q |
| `duc.held_i, duc.held_q, phase, duc.out, dac` | Transmit phase, coherent IQ and actual IF |
| `plant.i, plant.q, plant.drive_i, plant.drive_q, plant` | Physical envelope, reconstructed drive and IF pickup |
| `adc, adc_phase2` | ADC word and matched receive phase |

Example offline plotting (after verification):

```sh
python3 -m jem plot examples/pulsed_iq examples/pulsed_iq/layouts/tracking.json --trace-file examples/pulsed_iq/runs/verification/first_pulse.json
```

## Verification status

The end-to-end test passed all 12 checks: 80 exact PI-axis updates; 162 exact SSB samples; 179 MMIO reads/writes with 37 commits; normalized flat-top complex RMS errors of 0.00261 (first pulse) and 0.000307 (retuned pulse); analytic free-ringdown error approximately 1.2e-17 for the chosen isolated interval. Strict resource check passed without warnings. All four layouts evaluate on captured data. These are tests of this model and selected cases, **not** physical validation, general loop-stability guarantees, HDL synthesis, ARM instruction emulation or real-time RF performance.
