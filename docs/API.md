# Practical API notes (v0.8.4)

## Graph and HDL

```python
from jem import Project
p = Project.new("counter", "small")
p.add("clock", "clk", period="10ns")
p.add("counter", "count", width=8)
p.connect("clk.out", "count.clk").save()
with p.build() as s:
    s.step("clk", 4)
    assert s.peek("count") == 4
```

Equivalent CLI: `new`, `add`, `connect`, `check`, `run`. Use `ports PROJECT` for inferred port widths and names. Use `edit`, `remove`, `disconnect`, `device`, `retarget`, `clone` for modifications. Import with `jem import PROJECT KIND ID FILENAME --param width=8`, or set the relative `source` parameter directly.

### Bit vectors and Verilog

Digital signals are raw unsigned 1–64-bit vectors; signed IP explicitly uses two’s-complement representation. Real values are binary64. Clock periods are rational and ≥2 ps; event timestamps remain integer picoseconds.

```python
p.add("constant", "word", width="[15..0]", value="16'hABCD")
p.add("register", "byte", width=8)
p.connect("word.out[15..8]", "byte.a")
p.connect("clk.out", "byte.clk")
```

Widths accept integers or zero-based descending `[15..0]` / `[15:0]` declarations. Source taps and destination ranges accept `[hi..lo]`, `[hi:lo]`, or `[bit]`. Destination bit drivers must be disjoint and cover the entire port. A whole-port connection requires exact width/type. Use `sim.peek("word[15..8]")` or probe that range. The browser can apply a range to the next pin; use decimal/hex/Verilog literal strings for values beyond JavaScript's exact integer range.

```verilog
module op(input [7:0] a, b, input select,
          output [15:0] result);
    assign result = select ? {a, b} : (a + b);
endmodule
```

Both `verilog` and `verilog_seq` support ANSI named ports, signed/unsigned vectors, parameters and internal signals, with named output views and a primary `.out` alias. `verilog_seq` permits rising-edge nonblocking assignments, synchronous `if/else` and `case` control, and continuous assignments; `verilog` accepts continuous assignments only. The compiler validates and lowers the supported two-state subset to native C. See [HDL and targets](HDL_TARGETS.md) for supported syntax and limitations.

Raw asynchronous sampling requires `allow_async=true` and does not model metastability; the explicit single-bit synchronizer models two digital stages.

## Reusable components and storage

Example: [buffer.json](../examples/storage/components/buffer.json). A definition contains `schema: 1`, internal `nodes`, `connections`, and `ports.inputs` / `ports.outputs`. Inputs map a public name to one or more internal input endpoints; outputs map a name to one internal output endpoint. Source paths are project-relative. Instances use `kind: subsystem`, `source: components/buffer.json` and a device; internal FPGA blocks inherit it with `device: "$device"`. Nest definitions but not recursively. Inspect public outputs as `instance.port`. Internals are also visible as flattened IDs. Create definitions from selected same-device FPGA blocks with the browser Group blocks button or `jem group PROJECT INSTANCE BLOCK...`. Open a subsystem diagram in the inspector to edit its internal graph and exposed input/output mappings; the editor saves its JSON definition. Direct editing remains supported. Subsystem port metadata does not yet support parameters or typed declarations independent of the internal graph. MMIO maps name actual flattened signals, not public aliases.

| Block | Inputs | Outputs |
|---|---|---|
| RAM | a=data, b=write address, c=read address, d=write enable, clk | out=read data |
| FIFO | a=data, b=push, c=pop, clk | out=last popped data, level, empty, full |

Set `width` (data width), `depth` (1–1,048,576 words). RAM address width is max(1, ceil(log2(depth))), enables are 1 bit. RAM is zero-initialized, synchronous, read-first; invalid reads give zero, invalid writes are ignored. FIFO is single-clock, non-fallthrough; full rejects a push unless a pop frees a slot on that edge. Empty rejects a pop; output holds. Level width is depth.bit_length(); flags are 1 bit. `sim.memory_word("memory",0)` inspects one RAM location without side effects. Logical memory capacity is counted in `ram_bits`.

## Standard IP and target profiles

Unless specified otherwise, width is the output/data width; the catalog lists actual port names. Logic is unsigned except explicitly signed blocks.

| Block | Configuration and behavior |
|---|---|
| mux | a/b data, c 1-bit selects b when high |
| equal, less_than, signed_less_than | a/b `input_width`, 1-bit output; signed comparator uses two’s complement |
| slice | `input_width`, `width`, `lsb`; zero-based bit extraction |
| concat | a is high, b is low; `a_width + b_width = width` |
| zero_extend, sign_extend | `input_width <= width`; sign extension preserves two’s complement |
| accumulator, nco | a increment on rising clk; wraps at width; NCO is a phase accumulator, not a waveform synthesizer |
| mac | a × b + previous output on clk, c synchronous reset |
| shift_register | serial 1-bit a enters LSB on clk |
| synchronizer | 1-bit a, two receiving-clock stages; no metastability model |
| edge_detect | one-edge pulse for sampled rising a |
| rom | `words` list, a address, asynchronous read (out of range returns 0) |
| pwm | `input_width`-bit duty a, `cycles` period; 1-bit output |
| fir | signed two’s-complement samples, `input_width`, signed 32-bit `coefficients` (newest first), `frac_bits` right shift; 64-bit wrapping accumulation, arithmetic shift, output truncated to width |
| input_pin, output_pin | mutable digital input and pass-through digital output; count toward target pins |

Copy or author a target manifest under `targets/`, then select it by file path:

```sh
python3 -m jem retarget examples/extended fpga0 targets/lab_fpga.json
python3 -m jem check examples/extended --policy strict
```

The manifest contains `schema:1`, `name`, optional `device_info`, `ram_block_bits` and `resources`. Supported resource limits: logic, registers, dsp, ram_bits, ram_blocks, io_pins, clock_domains (null/missing = unlimited). Selection pins the resource limits in project.json; changes to the target file take effect only on explicit retarget. Built-in device profiles also specify multiplier and memory dimensions; `retarget --dry-run` compares budget fit without modifying the project. See [HDL and targets](HDL_TARGETS.md). Estimates are not synthesis results.

### Startup and reset

`power_reset` starts asserted and releases at the configured absolute time (`release="100ns"`, `active=1` or 0). Use separate reset blocks/releases and clock `first_edge` settings for independent startup sequences. A coincident reset release occurs before that rising edge samples the signal. Connect active-high reset to reset-register/counter inputs or the optional processor_mmio reset input; a sampled CPU reset clears task state, pending IRQ and cancels still-queued bus requests. Already completed writes are not undone. New streaming/serial blocks support optional active-high synchronous reset; existing registered fixed-point IP also supports optional synchronous reset and enable. Reset policies for other IP must be modeled explicitly.

## Native models and MMIO

- `python` / `c`: pure combinational `evaluate` / `jem_evaluate(a,b,time_ps,old,param)`; C uses five uint64_t arguments and returns uint64_t.
- `processor`: same C function, invoked on a rising edge.
- `python_real` / `c_real`: real algebraic model, C signature `double jem_evaluate_real(double a,double b,uint64_t time_ps,double old,double param)`.
- `python_state` / `c_state`: same real signature, invoked once per rising clock edge.
- `python_ode` / `c_ode`: same signature returns the derivative, evaluated at the four RK4 stages.
- `processor_mmio`: cooperative C task described in [jem.h](../jem/include/jem.h).

```sh
python3 -m jem new registers
python3 -m jem add registers mmio_register config --param width=32
python3 -m jem bus registers io --latency 20ns
python3 -m jem map registers io 0x1000 config --access rw
python3 -m jem header registers io
python3 -m jem transact registers io write 0x1000 --value 123
```

Maps use aligned 32-bit addresses, 1–32-bit unsigned values and permissions rw, ro, wo, w1c (write-one-clear), rc (read-clear). RO may map an ordinary signal; mutable mappings require an MMIO register. A transaction is a timed request to a named address space, not a signal-level AXI/Avalon cycle. Tasks submit one operation then yield. Completions precede coincident clock edges. Simultaneous requests arbitrate by instance ID.

```c
#include "jem.h"
#include "io_regs.h"
void jem_task(const JemTaskInput *in, JemTaskOutput *out) {
    if (in->irq_pending) {
        out->operation = JEM_IRQ_ACK;
        return;
    }
    if (in->first) {
        out->operation = JEM_WRITE;
        out->address = JEM_IO_CONFIG_ADDR;
        out->value = 123;
    } else {
        out->operation = JEM_WAIT;
        out->delay_ps = 1000000;
    }
}
```

Other operations: JEM_READ, JEM_IDLE, JEM_HALT. A C task connects `clk`, names its `bus`, and optionally connects ordinary a/b and one 1-bit irq signal. ABI v2 appends irq_level and irq_pending; the latter latches a sampled rising edge and wakes a waiting task, but cannot interrupt an in-flight bus operation or halted task. ACK clears the pending latch. Another rising edge is required to rearm. This is modeled interrupt delivery, not instruction emulation.

```python
from jem import Project
with Project.load("examples/mmio").build(trust=True) as s:
    s.run("150ns")
    print(s.registers(), s.transactions())
    print(s.transact("control_bus", "read", 0x1000))
```

Each ordinary CLI invocation starts from reset unless run --restore is used; Python and the browser service maintain a running instance. Do not dereference modeled addresses as host pointers. Execute only trusted source; models are not sandboxed. Combinational callbacks may be called repeatedly at the same timestamp and must be pure.

## Dynamical systems

- `integrator`: fixed-step forward Euler.
- `linear_state`: exact scalar update of x′ = coefficient × x + gain × a, sampling and holding a over the modeled step.
- `python_ode` / `c_ode`: scalar RK4, derivative takes a,b,time_ps,state,param. Inputs held during each step; callback must be pure.
- `state_space`: joint RK4 update of x′ = A x + B a (one scalar input a, 1–32 real states). Define A as square array, B and x0 as equal-length arrays. Outputs `x0`, `x1`, …; out is the first state. All stages treat the coupled state together.

All four solver families advance over the actual elapsed time between rising edges, starting at virtual time zero. Inputs are sampled initially and at the preceding settled rising edge, then held over the next integration interval. This causal convention replaces the previous completing-edge input convention. A host `set` at a sample boundary refreshes the held drive; changes between samples are acquired at the next sample. Outputs update only at rising edges. This is a sampled-data model, not continuous interpolation or adaptive event localization. Independently clocked scalar ODE blocks do not form a joint nonlinear RK4 state vector.

Set optional `max_step="10us"` on a solver to reject configurations whose first or subsequent intervals exceed that bound. It does not automatically subdivide steps or guarantee stability. `jem check` reports solver method, precision, expected order, clock, maximum step and sampling policy. Nonfinite results (including invalid RK4 intermediate stages) stop execution even when no probe is attached. Binary64 errors depend on model conditioning, timestep, and host floating-point behavior. Explicit timestep refinement and reference comparisons remain necessary.

### Clock configuration

Either `period="1000/3ns"` or `frequency="3MHz"` describes the same exact rational period. Decimal periods are accepted too. Each exact ideal clock-edge time is floored to a picosecond; fractional remainders are carried so error stays below 1 ps rather than accumulating. The nominal duty cycle is 50%. The default first rising edge is one period after time zero; optional `first_edge` is an integer-picosecond time. `check` reports exact rational periods and startup phase.

## Execution performance

```python
with Project.load("examples/digital").build() as s:
    s.run("1ms", trace=False, max_events=200000)
    print(s.last_run)
    sparse = s.run("1us", ["count"], sample_period="100ns")
```

- `auto` (default) batches eligible graphs in C; `native` requires that path; `reference` uses Python event coordination and recomputes all combinational nodes. Clocked Python/TCP callbacks, processor MMIO tasks and pending host bus events select hybrid execution: native batches stop before the complete coincident host timestamp. Algebraic Python callbacks remain reference. Explicit hybrid rejects such callbacks. All engines share native arithmetic and solver implementations; comparing them checks scheduling and optimization equivalence, not independent mathematical correctness. See [performance](PERFORMANCE.md).
- With no `sample_period`, traces contain the initial state and each event (including the final endpoint). Uniform sampling observes initial state, the requested grid and final endpoint, while processing intervening edges. `trace=False` omits trace allocation. A C batch collects raw trace values before converting them to Python rows. Source imports remain separate files; only the bundled kernel and generated stateless expressions share loaded native handles. The private disk build cache also reuses compiled user C binaries, loading them into separate instance-local temporary images.
- `max_events` bounds advancement operations (including final or observation boundaries); `max_samples` and a 2-million-cell trace cap bound trace allocation. Limits fail explicitly rather than silently dropping observations. `last_run` reports engine selection, fallback reason, virtual time, elapsed wall time, event/edge/sample counts, native/host event counts and termination. CLI exposes the same controls. Edge count is reported for explicit clock stepping.
- The current scheduler scans compact timed-source and clocked-node arrays and uses dependency-dirty combinational settling. It is not a priority queue or a compiled multirate reduction.

## Numerical verification

```sh
python3 -m jem accuracy
python3 -m jem verify examples/extended examples/extended/experiments/reference.json
python3 -m jem benchmark --cycles 50000 --repeats 3
```

Reference files are plain JSON; take expected values from an analytic solution, a measured reference, or an independently trusted model. Example (digital project):

```json
{
  "schema": 1,
  "tolerance": {"atol": 1e-9, "rtol": 1e-9},
  "samples": [
    {"time_ps": 0, "values": {"count": 0}},
    {"time": "40ns", "values": {"count": 4, "capture": 0}}
  ]
}
```

Each timestamp is an absolute, nondecreasing virtual time from reset. Digital values and bit taps compare exactly; wide values may be literal strings. Reals pass if absolute error ≤ atol + rtol × abs(expected). Supply a value object such as `{"value": 0.5, "atol": 1e-6, "rtol": 0}` to override tolerances per comparison. Reference values and tolerances use the signal's own units. Relative errors omit zero reference values. The result reports max/RMS/relative error, pass/fail counts, up to 32 detailed failures (with omitted count), timestamps, active engines, clock/solver configurations, initial values, and project/reference/direct-source SHA-256 identities. These hashes do not yet constitute a full replay manifest, e.g. transitive C headers or external Python dependencies are not recorded. A failed comparison exits 1 and an invalid/runtime failure exits 2.

The built-in suite uses an analytic scalar relaxation at four step sizes, a coupled harmonic oscillator over 10 seconds, and independent unit tests of mixed clocks, integer DSP and conversion boundaries. The benchmark separately times native/reference counters without traces, with one event probe and with sparse sampling, plus one actual Python callback; it checks counter outputs and runs the analytic suite. It reports host, runtime, build and run timing, cycles/events per second and process peak RSS where supported (whole benchmark high-water mark, not isolated model memory).

## Observation

```python
from jem.instrument import capture, sample, spectrum
with Project.load("examples/storage").build() as s:
    event = capture(s, "100ns", ["memory"], "buffer.full", pre=4, post=2)
    print(event["trigger_time_ps"], event["trace"])
    print(spectrum(sample(s, "clk", "1ns", 1024), "1ns"))
```

Capture uses bounded event-sample buffers and a threshold crossing (rising, falling, either). It returns a null trigger time if no crossing occurs. Uniform sampling advances through intervening events. FFT count must be a power of two; output is a one-sided rectangular-window amplitude spectrum, not a power spectral density. CLI commands `capture` and `spectrum` and equivalent local browser service endpoints are available. Event limits bound long simulations.

## RF, external processes and programmable instruments

See [RF and TCP API](RF_TCP.md) for v0.6 source, sampled converter, IQ, virtual instrument, experiment and synchronous TCP interfaces.


## Fixed-point DSP (v0.7)

See [fixed-point DSP and experiment API](FIXED_DSP.md) for signed/unsigned fixed formats, rounding and saturation, native arithmetic/filter/controller blocks, latency and flags, and comparative capture metrics. `check` returns fixed configuration metadata and `state` provides raw/decoded fixed values; all traces and MMIO remain raw integer words unless explicitly converted to real.

## Streaming, serial and storage IP (v0.8)

See [streaming IP](STREAMING.md) for ready/valid timing, resource sharing, clocks, fixed formats and peripheral behavior. `catalog`, `ports`, `check`, `resources` and `run` expose machine-readable interfaces, estimates, scheduling parameters and state.

## Agent interfaces (v0.8.1)

See [the agent guide](AGENT_GUIDE.md) or run `python -m jem agent-guide --commands`. Batch construction, targeted IP/schema and graph queries, preflight diagnostics, scalar measurements, fingerprint/diff, and a shared local browser/CLI session use the same project and simulator operations. Legacy single mutation response shapes remain compatible; the new batch returns compact changes by default.


## Run-state APIs (v0.8.2–0.8.3)

`Project.build(record=True, trust=True)` starts a bounded recording; use
`sim.save_record(path)` and `python -m jem replay PROJECT FILE --trust`.
`sim.save_checkpoint(path)` and `sim.restore_checkpoint(path)` require a
normal instance with supported model state contracts. For live session restore
the backend builds a fresh instance before replacing the old one.
`sim.until(condition, duration, watch=[...], history=100)` runs to a settled
condition; `sim.inspect_state(signal, offset=0, limit=32)` and
`sim.transaction_history(...)` give bounded side-effect-free readbacks.
See [reproducibility](REPRODUCIBILITY.md).
`sim.run(..., engine="hybrid", profile_native=True)` profiles opt-in exact
evaluation counts and sampled compute time by node/domain. Build statistics
are in `sim.build_report`; `last_run` reports native and host event counts.


## Disk-backed instruments (v0.8.4)

`sim.stream(path, duration, probes, sample_period=..., max_events=...)`
uses bounded typed chunks; `jem.tracefile.TraceReader` supports info, rows,
page, time_span, preview and CSV export. `measure_file` and `compare_files`
process entire binary captures in bounded memory. `jem.analysis.evaluate`
accepts windowed spectral/network/trigger/IQ/logic/protocol definitions on
bounded exact windows. See [INSTRUMENTS.md](INSTRUMENTS.md).
