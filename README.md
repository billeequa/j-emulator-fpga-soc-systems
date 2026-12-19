# J-Emulator

A standalone simulation laboratory for FPGA logic, embedded C software and external systems. Build and inspect projects locally in a browser, through a CLI, or from Python. Save the wiring as JSON and keep every implementation as an ordinary source file.

**Version 0.2.0 — development prototype.** This version implements an initial subset of [SPEC.md](SPEC.md), including folder-based projects and native C memory-mapped register transactions. The full design remains a roadmap. See [IMPLEMENTATION.md](IMPLEMENTATION.md) for the current implementation boundaries.

## Requirements

- Python 3.11+ (standard library only)
- A C11 compiler accessible as `cc` or via the `CC` environment variable
- A modern browser for the optional graphical editor

No vendor FPGA tools, external simulator, Python packages, JavaScript build process or cloud service are required. Use a Linux terminal or WSL on Windows. Tested on Linux with Python 3.12 and GCC; native macOS/Windows builds have not been verified.

## Quick start

```sh
git clone https://github.com/billeequa/j-emulator-fpga-soc-systems.git
cd j-emulator-fpga-soc-systems
python3 -m jem new demo --demo --profile small
python3 -m jem check demo --policy strict
python3 -m jem run demo --clock clk --edges 4
python3 -m jem serve demo
```

The run returns JSON with `time_ps: 40000` and `count: 4`. Open http://127.0.0.1:8765 to use the editor. Stop the local server with Ctrl+C. Select a different port with `--port 9000`.

## Project folders

Creating a project with a folder name produces this structure:

```text
demo/
  project.json
  src/
    processor/
    fpga/
    environment/
  components/
  targets/
  experiments/
  layouts/
  runs/
```

`project.json` holds stable component IDs, named port connections, device profiles, parameters, clock assignments, register maps, relative source paths and diagram positions. Write C, Verilog and Python in real source files. Headers and helper files remain ordinary files under the project. Empty workspace folders are created on new/save; Git does not track empty directories. You can still load an older standalone `.json` project, but new projects default to folders.

```sh
python3 -m jem clone examples/mmio working-copy
python3 -m jem serve working-copy
```

Clone creates a new folder with its authored source and metadata, excludes compiled binaries and run artifacts, and pins the device budgets. It refuses an existing destination. Projects with absolute or escaping source paths are rejected. Copy dependent headers into the appropriate source directory when importing an existing C file.

## Examples

All examples are self-contained folder projects. Run from the repository root.

| Project | Purpose | Command |
|---|---|---|
| [digital](examples/digital/project.json) | Counter, XOR and synchronous capture | `python3 -m jem run examples/digital --clock clk --edges 4` |
| [mixed](examples/mixed/project.json) | Two clocks, imported Verilog, native C task and Python environment | `python3 -m jem run examples/mixed --clock fabric_clk --edges 10 --trust` |
| [physical](examples/physical/project.json) | Clocked real integrator, gain and ideal ADC | `python3 -m jem run examples/physical --clock sample --edges 4` |
| [dynamics](examples/dynamics/project.json) | Imported Python scalar recurrence | `python3 -m jem run examples/dynamics --clock sample --edges 1000 --trust` |
| [mmio](examples/mmio/project.json) | Timed native C register writes, readback and flag acknowledgement | `python3 -m jem run examples/mmio --duration 150ns --trust --transactions` |

You can serve any of these projects. Work on a clone when editing a distributed example.

## Memory-mapped registers

A memory map assigns integer addresses to hardware signals or writable register blocks. A **bus transaction** is one timed read or write request. A processor task submits the request, yields, and receives status/data when it next runs after completion. A bus in this prototype is a named, ordered address space with an explicit transaction latency, not a physical AXI or Avalon signal-level model.

In the [MMIO example](examples/mmio/project.json), the processor clock is 24 ns and the FPGA clock is 10 ns. The first write completes at 30 ns, exactly on an FPGA rising edge. Both the mapped value and the FPGA capture register become 42 at that time. By 150 ns the processor output is 42, the flag register is 12, and the task has halted.

```sh
python3 -m jem run examples/mmio --duration 150ns --trust --transactions --probe control --probe latched
python3 -m jem registers examples/mmio --duration 150ns --trust
python3 -m jem header examples/mmio control_bus
PYTHONPATH=. python3 examples/mmio/experiments/smoke.py
```

### Define a map

```sh
python3 -m jem new registers --profile small
python3 -m jem add registers mmio_register config --param width=32 --param initial=0
python3 -m jem bus registers io --latency 20ns
python3 -m jem map registers io 0x1000 config --access rw
python3 -m jem header registers io
python3 -m jem transact registers io write 0x1000 --value 123
```

The operation returns status 0, advances time by 20 ns and reports the updated register. CLI transactions start a new simulation for each command; use Python or the browser service for successive transactions in one run.

Supported permissions:

| Access | Meaning |
|---|---|
| `rw` | Read/write |
| `ro` | Read an existing unsigned graph signal |
| `wo` | Write only |
| `w1c` | Writing one clears the corresponding bit |
| `rc` | Read returns previous value and clears it |

32-bit aligned address spaces, 1–32-bit register values, reset values, duplicate-address detection, timed completion, access errors, and stable FIFO arbitration are implemented. Writes truncate to register width. Hardware status is read by mapping a graph signal as `ro`; writable mappings require `mmio_register`. Multiple writable aliases are forbidden. Address errors return explicit status values rather than crashing the model. An ideal inspector does not trigger read side effects.

### Program the virtual processor

Import C as a `processor_mmio` block and set its `bus` parameter. Connect an independent clock to its `clk` input; ordinary `a` and `b` inputs are optional. A compiler-provided header [jem.h](jem/include/jem.h) declares the stable task calling convention. Generate the address constants from JSON with `jem header`. The example uses the generated [control_bus_regs.h](examples/mmio/src/processor/control_bus_regs.h).

```c
#include "jem.h"
#include "io_regs.h"

void jem_task(const JemTaskInput *in, JemTaskOutput *out) {
    if (in->status != JEM_OK) {
        out->operation = JEM_HALT;
        return;
    }
    switch (in->state) {
    case 0:
        out->operation = JEM_WRITE;
        out->address = JEM_IO_CONFIG_ADDR;
        out->value = 123;
        out->state = 1;
        break;
    case 1:
        out->operation = JEM_READ;
        out->address = JEM_IO_CONFIG_ADDR;
        out->state = 2;
        break;
    default:
        out->output = in->data;
        out->operation = JEM_HALT;
    }
}
```

Save this as a real `.c` file. Use `JEM_IDLE` to yield for one processor edge, `JEM_WAIT` with `delay_ps` to delay dispatch, and `JEM_HALT` to stop the task. The input's state is the previously committed private 64-bit state. Transaction responses carry status and data; the output field also drives a normal typed graph port. The execution model is cooperative native host C at modeled clock intervals. It does not execute ARM binaries, model instruction timing, or allow host pointer dereferences into virtual memory.

### Python access

```python
from jem import Project

p = Project.load("examples/mmio")
with p.build(trust=True) as sim:
    sim.run("29ns", probes=["control"])
    assert sim.peek("control") == 0
    sim.run("1ns")
    assert sim.peek("latched") == 42
    print(sim.registers())
    print(sim.transactions())
    response = sim.transact("control_bus", "read", 0x1000)
    assert response["data"] == 42
```

The processor and debugger use the same ordered bus. A completion is applied before any coincident FPGA sampling edge; simultaneous task dispatches enqueue in stable instance-ID order. This is a deterministic transaction-level abstraction; byte enables, atomic multiword commits, interrupts, hardware-updated writable fields and real bus protocols are planned.

## GUI and CLI

The local browser editor exposes System, Processor, FPGA and Environment views of the same saved graph. Add and drag components, connect an output to an input, edit parameters, select devices and configure budgets. Select an imported component and use Edit source file to write its actual native source file. The inspector supports JSON memory-map editing and side-effect-free register inspection. Save, validate, run, step and plot traces. A stale project or file edit is rejected rather than silently replacing external changes.

The browser edits the project folder chosen at launch. Structural saves reset the running simulation. The CLI and Python API cover the same flat graph and can operate without the browser.

```sh
python3 -m jem --help
python3 -m jem catalog
python3 -m jem new counter --profile medium
python3 -m jem add counter clock clk --param period=10ns
python3 -m jem add counter counter count --param width=8
python3 -m jem connect counter clk.out count.clk
python3 -m jem check counter
python3 -m jem run counter --duration 100ns --probe count --csv count.csv
python3 -m jem edit counter count --param increment=2
python3 -m jem device counter fpga1 large
python3 -m jem retarget counter fpga0 small
python3 -m jem resources counter --policy strict
```

Use `disconnect PROJECT DESTINATION` and `remove PROJECT ID` to edit connection topology. Commands emit JSON and return nonzero on error.

## Import your own sources

```sh
python3 -m jem import counter verilog transform path/to/transform.v --param width=8
```

This copies a source to `counter/src/fpga/transform.v` and binds it to a block. Likewise, `processor_mmio` imports a `.c` file into `src/processor`, and `python_state` imports a `.py` file into `src/environment`. You can also manually place a source file in the directory and set a block's relative `source` parameter. Connect required ports before validating.

### Source behavior and trust boundary

- `python` / `c`: combinational unsigned behavior with entry point `evaluate` / `jem_evaluate(a,b,time_ps,old,param)`. C uses five `uint64_t` arguments and returns `uint64_t`.
- `processor`: the same C entry point, called at its clock edge for simple tasks without bus access.
- `python_real` / `c_real`: pure algebraic real-valued behavior. C entry point `double jem_evaluate_real(double a,double b,uint64_t time_ps,double old,double param)`.
- `python_state` / `c_state`: real-valued next-state callback with the same signature, invoked on a clock edge. Set the period and any numerical step coefficient consistently.
- `processor_mmio`: task ABI described above.

Execute only reviewed code. Validation and source inspection do not import arbitrary user code. C and Python imports require `--trust`, `build(trust=True)`, or the browser trust checkbox. Native and Python code are not sandboxed; a buggy or malicious callback can crash, stall or affect the host process. Combinational callbacks must be pure and may run repeatedly at the same timestamp.

### Restricted Verilog

Combinational block:

```verilog
module transform(input [7:0] a, input [7:0] b, output [7:0] y);
    assign y = a ^ b;
endmodule
```

Clocked block (`verilog_seq`):

```verilog
module registered_sum(input clk, input [7:0] a, input [7:0] b, output reg [7:0] y);
    always @(posedge clk) y <= a + b;
endmodule
```

Both support unsigned equal-width vectors, the five operators `+`, `^`, `&`, `|`, `*`, fixed port names and explicit widths. These are concrete supported subsets, not a full HDL parser. Unsupported syntax fails. Reset-capable counters/registers and enable-controlled registers are native blocks. General expressions, module hierarchy and bitstream generation remain outside the current implementation.

## Simulation limitations

- Time uses integer picoseconds. Independent clock periods are at least 2 ps; fractional periods and jitter remain planned.
- Coincident rising edges sample old register state and commit together. Combinational cycles, incorrect widths and incompatible types are rejected. Raw cross-clock sampling requires an explicit `allow_async=true` on the receiving block and does not model metastability.
- Digital values are unsigned, 1–64 bits. Real signals are binary64. Built-in ADC/DAC conversions are ideal algebraic conversions; the integrator is fixed-step Euler. More general solvers, vector state and physical delays need further work.
- Device profiles are synthetic logic/register/DSP budgets. Actual FPGA placement, routing, timing and fit are not certified.
- The graph is flat and the editor has workspace filters. Reusable hierarchical blocks, real memory/streaming IP, boot/reset controllers, interrupts, snapshots/replay and detailed instruments remain on the roadmap. Projects already reserve folders for these parts.
- A run is bounded by a host event limit. Large traces and lots of Python callbacks may be slow. No performance claims are made.

## Tests

```sh
python3 -m unittest discover -s tests -v
```

Tests check the core clock and graph behavior, file-backed project cloning, native C and Python imports, real state evolution, MMIO ordering/latency/permissions, generated header use, sequential HDL, synchronous reset, and browser service editing/inspection. The browser JS passes syntax checks; full rendered interaction has not been verified because a working Chromium binary was unavailable in the development environment.

[Full design and acceptance requirements](SPEC.md) · [Implementation map and next interfaces](IMPLEMENTATION.md)
