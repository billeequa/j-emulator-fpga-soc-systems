# RF, programmable instruments and external processes

The v0.6 external library uses real binary64 values and typed digital bit vectors. Ports carry actual values, rather than inferred physical units; the project author chooses consistent units. Frequencies are in Hz, phases in radians, virtual timestamps in integer picoseconds. No RF sample lattice is created implicitly.

## External blocks

| Kind | Ports | Parameters / behavior |
|---|---|---|
| generator | out | wave (sine, square, triangle, saw, pulse, chirp), frequency (e.g. 10GHz), amplitude, offset, phase, duty, pulse_width, delay, end_frequency, sweep_duration |
| waveform | out | points [time,value] pairs, or source CSV with time_ps,value headings; hold or linear interpolation; endpoints held; knots schedule events |
| real_expression | a,b → out | expression using a,b,t (absolute seconds), numeric operations and safe math functions |
| modulator | a,b,c,clk → out | amplitude multiplier, frequency offset (Hz), phase offset (rad); same base waveform settings, sampled at rising edges |
| noise | clk → out | distribution normal or uniform; amplitude is RMS for normal or peak for uniform; offset, seed |
| real_delay | a,clk → out | cycles or delay (integer multiple of unjittered clock period), initial; sampled queue |
| real_fir | a,clk → out | coefficients, initially zero history |
| real_iir | a,clk → out | a and b coefficient arrays, a[0] nonzero; direct-form II transposed, initially zero state |
| real_clip | a → out | minimum, maximum |
| real_sin, real_cos | a → out | radians |
| real_hypot, real_atan2 | a,b → out | hypot(a,b), atan2(a,b) |
| iq_multiply | a,b,c,d → out,q | (a+ib)(c+id) |
| iq_rotate | a,b,c → out,q | rotate (a+ib) by c radians |
| iq_conjugate | a,b → out,q | conjugate (a+ib) |
| iq_polar | a,b → out,phase | magnitude, phase of a+ib |
| iq_cartesian | a,b → out,q | convert magnitude a and phase b to I/Q |
| sampled_adc | a,clk → out,valid | width (1–32), minimum, maximum, gain, offset, encoding, latency_cycles, noise_rms, seed |
| sampled_dac | a,clk → out | same range, code convention and optional noise; held output |

The first IQ output is I (or magnitude for polar conversion); the second is Q (or phase). Both are ordinary real ports. Choose and document a shared carrier/reference convention; the graph does not yet enforce carrier metadata. The old ideal combinational ADC/DAC are unchanged.

The generator accepts constant rational frequencies 0–500 GHz; it computes modular phase from integer time without accumulating carrier-cycle roundoff. Sine convention is offset + amplitude × sin(phase); square and pulse are bipolar. Chirp integrates a linear frequency ramp and holds the ending frequency after the sweep. Chirps and modulator phase use floating-point arithmetic and need separate long-time precision validation. The generator is evaluated at scheduled events and observation points, not on an automatically oversampled RF grid. Pulses can be missed unless the sample grid resolves them; waveform knots, in contrast, are actual scheduled events.

The modulator advances phase with the previously held frequency command, then samples new commands. It gives sampled output, not a continuous RF oscillator. For analytic custom signals use generator, real_expression or reviewed C/Python callbacks.

### Sampling and accuracy

A clock accepts optional jitter such as `jitter="2ps", seed=12`: independently seeded, bounded uniform integer-picosecond edge displacement from the ideal rational schedule; no accumulated jitter drift. Twice the jitter must be smaller than the minimum ideal half-period. This models timing variation, not colored phase noise or continuous aperture effects.

Sampled converter latency L means an input captured on rising edge k becomes available after edge k+L. ADC valid is initially low and stays high after the first output is published. Consecutive clocked blocks capture pre-edge outputs. The ADC clips to code range and rounds ties upward in offset-binary space; two's complement flips the sign bit. The DAC maps code endpoints linearly to the configured voltage range, applies gain/offset/noise, and holds the result until the next output. Pair it with a real FIR or linear dynamical block for reconstruction filtering. Deterministic noise uses a per-instance seed unless overridden. A delay block is a sampled delay, not a general continuous transmission-line solver.

A 500 GHz source request is not a claim that a model can resolve 500 GHz accurately. Choose actual observation/sampling times and solver steps appropriate to the desired bandwidth; ideal clock timestamp quantization is 1 ps before jitter. Complex envelope modeling avoids carrier-scale computation but requires a consistent reference. Physical field solvers, adaptive discontinuity localization, detailed RF channel/antenna models and transistor-level converters are not part of this release.

## Mathematical instruments

Example definition in `layouts/rf_scope.json`:

```json
{
  "schema": 1,
  "name": "Signal",
  "duration": "15.75ns",
  "sample_period": "250ps",
  "bindings": {"I": "rf", "Q": "dac"},
  "x": "time",
  "traces": [
    {"label": "Magnitude", "expression": "hypot(I,Q)", "unit": "V"}
  ]
}
```

Binding names are identifiers and refer to any exported signal, including subsystem aliases and bit taps. Internal C/Python variables must be explicitly exported; ordinary locals are not magically visible. Expressions use safe arithmetic, pi/e, abs/min/max, sin/cos/tan, atan2, sqrt/hypot, exp/log/log10, floor/ceil and fabs. `time` is seconds relative to the initial capture timestamp; `time_ps` is absolute. Traces can specify `style:"step"` or `transform:"unwrap"`, "integral" or "derivative". All acquisition and mathematics run in the backend; JavaScript only renders the result. Very wide integer values remain exact in the backend, although numerical graph coordinates are approximate in the browser.

Modes:
- plot (default): arbitrary x and y expressions, minimum/maximum/mean/RMS, relative time or XY.
- spectrum: expression, optional imaginary expression for two-sided complex FFT. Uniform grid, power-of-two sample count.
- transfer: expression and reference; magnitude and phase at excited FFT bins only.
- spectrogram: expression, optional imaginary, power-of-two window and hop; rectangular-window amplitude heatmap.
- fft2: expression, optional imaginary, row_size; general two-dimensional FFT of uniformly sampled rows (power-of-two dimensions). Reports fast/slow frequency axes and amplitude heatmap; the user defines any physical coordinate conversion.
- delay: expression and reference, max_lag; bounded mean-removed cross-correlation reports the signed estimated sample lag and seconds. Positive lag means expression is delayed relative to reference. Periodic signals can have ambiguous peaks.
- latency: expression and reference, threshold; first observed rising crossings in chronological order. Measurement resolution is limited by acquisition timestamps; choose event traces to observe registered events.

FFT modes require uniform sample intervals. For N samples choose duration=(N−1)×sample_period, because both initial and final timestamps are included. These are amplitude spectra, not PSD. Transfer magnitude and phase share the numerical dataset but are not a calibrated network analyzer. Capture and analysis are bounded; long trace streaming remains future work.

`jem plot PROJECT DEFINITION [--duration 1us] [--sample-period 10ns] [--save-trace trace.json]` emits series and metrics. `--trace-file trace.json` reanalyzes a saved capture. The browser instrument panel loads/saves project-local plot JSON, acquires signals or analyzes the last server capture. Plot configuration does not consume modeled hardware resources or alter timing.

## Experiments

`jem experiment PROJECT DEFINITION` runs bounded sweeps over component parameters (up to 128 cases), applies scheduled host writes to mutable signals, and checks exact digital or tolerance-bounded real values.

```json
{
  "schema": 1,
  "sweep": {"rf.amplitude": [0.5, 1]},
  "events": [],
  "checks": [
    {"time": "500ps", "signal": "rf", "expected": 0, "atol": 1e-12, "rtol": 0}
  ]
}
```

Events are `{time, signal, value}`; checks use `{time, signal, expected, atol, rtol}`. Each case starts from reset. Host writes at a timestamp occur after advancing through that timestamp's edge; checks follow all writes at that time. Failed checks exit 1, invalid/runtime failures exit 2. This is a small experiment runner, not an adaptive optimizer.

## Synchronous TCP components

A model may run as any independent process; Python is a first-class option with no extra dependencies.

```python
from jem.tcp import serve_model
def model(request):
    if request["op"] == "reset":
        return {}
    return {"outputs": {"out": 2 * request["inputs"]["a"]}}
serve_model(model, port=8766)
```

```python
p.add("tcp_component", "external", host="127.0.0.1", port=8766,
      inputs={"a": "real"}, outputs={"out": "real", "status": {"type": "uint", "width": 8}})
```

The declaration above requires the peer to return both out and status. For the preceding minimal handler declare only out. Connect clk and every declared input. The primary output is out; additional named outputs are exported as normal typed ports. Up to 32 input and output ports. Model initial primary output is configurable; all auxiliary outputs initialize to zero.

Simulation connects **as a client** to the user model server. At first dispatch it sends a reset handshake, then one request per rising clock edge. All inputs are pre-commit settled values; returned outputs are staged and committed with other clocked nodes. Model handler uses dt_ps to advance its own state. Different peer components can have different clocks. There are no real-time guarantees; wall-clock latency affects performance, not virtual time. Clocked TCP blocks participate in hybrid execution: the complete rising-edge timestamp is coordinated by the host and native events between exchanges batch in C. Explicit reference remains available. A model needing fast dynamics should integrate internally between exchange points, respecting sampling and held-input assumptions.

Frames are UTF-8 newline-delimited JSON, maximum 1 MiB. Requests:

```json
{"schema":1,"seq":2,"op":"step","time_ps":1000000,"dt_ps":1000000,"inputs":{"a":2.0}}
```

Replies:

```json
{"schema":1,"seq":2,"time_ps":1000000,"ok":true,"outputs":{"out":4.0}}
```

Sequence and timestamp must match; outputs must match names/types exactly. 64-bit unsigned values can be decimal strings in replies. Invalid data, peer errors, timeouts and disconnects stop execution with instance and virtual timestamp diagnostics. Reset handshake starts with seq=1/time_ps=0 and includes component name, kind, input/output type declarations. Peer-side state should reset then. The helper closes a failed session and accepts a new one. Endpoint timeout is .05–60 seconds (default 5). Remote numeric IP requires explicit allow_remote=true and trusted execution; protocol is not authenticated or encrypted. Keep it on loopback or a trusted isolated transport.

### Python processor

`tcp_processor` uses the same task scheduler and timed MMIO as processor_mmio. It has a clk input, optional a/b/irq/reset and a named bus. Instead of loading a C shared library, its peer receives a task object (ABI v2 fields) and current output. Return optional output, state, operation (idle, read, write, wait, halt, irq_ack), address, value and delay_ps. Transactions obey the normal bus latency, permissions and arbitration; the next task dispatch sees completion data. The peer must not attempt to recursively drive the same simulator while a step is pending.

See `examples/tcp_lab/src/environment/model.py` and `examples/tcp_lab/src/processor/software.py` for fully independent Python processes. Other languages can implement the same JSON-lines messages; no packaged C runtime is required outside the emulator.

### Persistent control

`jem serve-tcp PROJECT --port 8767 [--trust]` starts a separate persistent loopback service. Use `from jem.tcp import ControlClient` and `client.request(action, **args)`. Actions: describe, state, peek, set, run, step, registers, transact, plot, analyze, reset. The service is sequential and preserves state between requests. Control frames use schema, seq, action and args; responses contain schema, seq, ok and result or error. Large responses must use fewer probes or samples. The control server owns a separate simulation, not a browser session. Stop with Ctrl+C. Asynchronous transport, real-time pacing, network authentication, automatic model replay and binary bulk buffers are deferred.
