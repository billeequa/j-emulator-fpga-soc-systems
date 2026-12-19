# Practical API notes (v0.3)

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

Equivalent CLI: `new`, `add`, `connect`, `check`, `run`. Use `edit`, `remove`, `disconnect`, `device`, `retarget`, `clone` for modifications. Import with `jem import PROJECT KIND ID FILENAME --param width=8`, or set the relative `source` parameter directly.

Digital signals are unsigned 1–64 bits. Real values are binary64. Cross-domain synchronous sampling requires `allow_async=true` on the receiver and does not model metastability. Clock periods are integer picoseconds, at least 2 ps.

Valid Verilog modules have equal-width, unsigned, fixed ports `a,b,y`:

```verilog
module op(input [7:0] a, input [7:0] b, output [7:0] y);
    assign y = a - b;
endmodule
```

`verilog_seq` adds `input clk`, `output reg [7:0] y`, and `always @(posedge clk) y <= a - b;`. Supported expressions: `a OP b` (operators + - * & | ^ << >>), `a`, `b`, `~a`. Both inputs are wired even if unused. Unsupported expressions, arbitrary hierarchy, signed values and arbitrary names are rejected.

## Reusable components and storage

Example: [buffer.json](../examples/storage/components/buffer.json). A definition contains `schema: 1`, internal `nodes`, `connections`, and `ports.inputs` / `ports.outputs`. Inputs map a public name to one or more internal input endpoints; outputs map a name to one internal output endpoint. Source paths are project-relative. Instances use `kind: subsystem`, `source: components/buffer.json` and a device; internal FPGA blocks inherit it with `device: "$device"`. Nest definitions but not recursively. Inspect public outputs as `instance.port`. Internals are also visible as flattened IDs. Definitions currently authored as JSON, with their exposed pins wired in the browser. Subsystem port metadata does not yet support parameters or typed declarations independent of the internal graph. MMIO maps name actual flattened signals, not public aliases.

| Block | Inputs | Outputs |
|---|---|---|
| RAM | a=data, b=write address, c=read address, d=write enable, clk | out=read data |
| FIFO | a=data, b=push, c=pop, clk | out=last popped data, level, empty, full |

Set `width` (data width), `depth` (1–1,048,576 words). RAM address width is max(1, ceil(log2(depth))), enables are 1 bit. RAM is zero-initialized, synchronous, read-first; invalid reads give zero, invalid writes are ignored. FIFO is single-clock, non-fallthrough; full rejects a push unless a pop frees a slot on that edge. Empty rejects a pop; output holds. Level width is depth.bit_length(); flags are 1 bit. `sim.memory_word("memory",0)` inspects one RAM location without side effects. Logical memory capacity is counted in `ram_bits`.

## Native models and MMIO

- `python` / `c`: pure combinational `evaluate` / `jem_evaluate(a,b,time_ps,old,param)`; C uses five uint64_t arguments and returns uint64_t.
- `processor`: same C function, invoked on a rising edge.
- `python_real` / `c_real`: real algebraic model, C signature `double jem_evaluate_real(double a,double b,uint64_t time_ps,double old,double param)`.
- `python_state` / `c_state`: same real signature, invoked once per rising clock edge.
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

## Observation

```python
from jem.instrument import capture, sample, spectrum
with Project.load("examples/storage").build() as s:
    event = capture(s, "100ns", ["memory"], "buffer.full", pre=4, post=2)
    print(event["trigger_time_ps"], event["trace"])
    print(spectrum(sample(s, "clk", "1ns", 1024), "1ns"))
```

Capture uses bounded event-sample buffers and a threshold crossing (rising, falling, either). It returns a null trigger time if no crossing occurs. Uniform sampling advances through intervening events. FFT count must be a power of two; output is a one-sided rectangular-window amplitude spectrum, not a power spectral density. CLI commands `capture` and `spectrum` and equivalent local browser service endpoints are available. Event limits bound long simulations.
