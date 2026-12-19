# Practical API notes (v0.4)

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

Digital signals are raw unsigned 1–64-bit vectors; signed IP explicitly uses two’s-complement representation. Real values are binary64. Clocks have integer-picosecond periods ≥2 ps.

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

`verilog_seq` uses an arbitrary named scalar clock, `output reg`, and one `always @(posedge clock) result <= expression;` (optional begin/end). Ports and output width are inferred from the ANSI declaration; the named output and compatibility `.out` both work. Supported expressions: parentheses, sized literals, small decimal literals, + - * & | ^ ~ ! << >>, comparisons, logical operators, constant bit/part selection, concatenation and conditional expressions. Clocked expressions can read their previous output and implement synchronous reset/enable with conditionals. Parsed HDL is lowered to generated native C, not executed as arbitrary source. Unsupported constructs fail validation. The subset is unsigned two-state; one output and one assignment per module; no arbitrary internal nets, parameters, signed Verilog, division, or general module instantiation.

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

The manifest contains `schema:1`, `name`, optional `device_info`, `ram_block_bits` and `resources`. Supported resource limits: logic, registers, dsp, ram_bits, ram_blocks, io_pins, clock_domains (null/missing = unlimited). Selection pins the resource limits in project.json; changes to the target file take effect only on explicit retarget. These are illustrative resource budgets; packing and timing estimates are not synthesis results.

### Startup and reset

`power_reset` starts asserted and releases at the configured absolute time (`release="100ns"`, `active=1` or 0). Use separate reset blocks/releases and clock `first_edge` settings for independent startup sequences. A coincident reset release occurs before that rising edge samples the signal. Connect active-high reset to reset-register/counter inputs or the optional processor_mmio reset input; a sampled CPU reset clears task state, pending IRQ and cancels still-queued bus requests. Already completed writes are not undone. Reset policies for other IP must be modeled explicitly.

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

Each CLI invocation starts from reset; Python and the browser service maintain a running instance. Do not dereference modeled addresses as host pointers. Execute only trusted source; models are not sandboxed. Combinational callbacks may be called repeatedly at the same timestamp and must be pure.

## Dynamical systems

- `integrator`: fixed-step forward Euler.
- `linear_state`: exact scalar update of x′ = coefficient × x + gain × a, sampling and holding a over the modeled step.
- `python_ode` / `c_ode`: scalar RK4, derivative takes a,b,time_ps,state,param. Inputs held during each step; callback must be pure.
- `state_space`: joint RK4 update of x′ = A x + B a (one scalar input a, 1–32 real states). Define A as square array, B and x0 as equal-length arrays. Outputs `x0`, `x1`, …; out is the first state. All stages treat the coupled state together.

The newer solvers integrate between successive rising edges from virtual time zero; inputs are sampled at the completing edge and held for the numerical interval. Step size and stability are the modeler's responsibility. Independently clocked scalar ODE blocks do not form a joint nonlinear RK4 state vector.

## Observation

```python
from jem.instrument import capture, sample, spectrum
with Project.load("examples/storage").build() as s:
    event = capture(s, "100ns", ["memory"], "buffer.full", pre=4, post=2)
    print(event["trigger_time_ps"], event["trace"])
    print(spectrum(sample(s, "clk", "1ns", 1024), "1ns"))
```

Capture uses bounded event-sample buffers and a threshold crossing (rising, falling, either). It returns a null trigger time if no crossing occurs. Uniform sampling advances through intervening events. FFT count must be a power of two; output is a one-sided rectangular-window amplitude spectrum, not a power spectral density. CLI commands `capture` and `spectrum` and equivalent local browser service endpoints are available. Event limits bound long simulations.
