# J-Emulator

A lightweight local simulation laboratory for digital logic, embedded C tasks and external systems. Build a project in a browser or with Python and the command line, allocate its blocks to virtual FPGA devices, and execute the same saved design without a browser.

**Version 0.1.0 — initial prototype.** The software implements an initial subset of [SPEC.md](SPEC.md). It is deliberately independent of commercial FPGA tools and external simulators. The specification remains the longer-term design, not a list of already implemented features.

## Requirements

- Python 3.11 or newer
- A C11 compiler accessible as `cc` (or set the environment variable `CC`, e.g. `CC=gcc`)
- A modern browser for the optional graphical editor

No Python packages, FPGA SDK, Node.js installation or cloud service are required. Use a Linux or macOS terminal (Windows users can use WSL). The implementation was tested on Linux with Python 3.12 and GCC. Native Windows and macOS have not been tested.

## Quick start

Clone the repository using your GitHub account with access, then enter it:

```sh
git clone https://github.com/billeequa/j-emulator-fpga-soc-systems.git
cd j-emulator-fpga-soc-systems
python3 -m jem new demo.json --demo --profile small
python3 -m jem check demo.json --policy strict
python3 -m jem run demo.json --clock clk --edges 4
python3 -m jem serve demo.json
```

The four-edge run returns a JSON result containing `time_ps: 40000` and `count: 4`. The final capture register is 0 because it samples the previous counter value XOR 3 on the fourth edge.

Open **http://127.0.0.1:8765** in your browser after the server starts. Stop it with Ctrl+C. A different port can be selected using `--port 9000`. The C kernel is built on demand into a temporary directory. The browser is served from the local machine, and no remote connection is needed.

### Browser editor

- Choose System, Processor, FPGA or Environment to filter the shared project graph. System shows all connections, including cross-workspace ones.
- Add a block from the component palette. Drag its header to arrange it. Choose an output port and then an input port to connect them.
- Select a block to edit its parameters (JSON), assign its FPGA device, disconnect wires or remove it.
- Add FPGA instances and select or edit their resource limits in the Devices section.
- Save the project; Validate checks the wiring and budgets. Run advances virtual time by the selected duration, Step edge advances the selected clock, and Reset discards simulation state.
- Select signals under Signal explorer. The plot shows values from the most recent run or stepped samples. Each selected signal has its own vertical scale.

The server edits the JSON file selected at launch. Create and open other projects using the CLI. A saved graph is the same graph the CLI and Python API load. Reload after an external edit. A stale browser save is rejected instead of overwriting a newer revision. Structural saves reset the running simulation.

### CLI construction and experiments

All commands return a single JSON result with `ok` and either `result` or `error`. Nonzero exit status indicates an error.

```sh
python3 -m jem --help
python3 -m jem catalog
python3 -m jem new counter.json --profile medium
python3 -m jem add counter.json clock clk --param period=10ns
python3 -m jem add counter.json counter count --param width=8
python3 -m jem connect counter.json clk.out count.clk
python3 -m jem check counter.json
python3 -m jem run counter.json --duration 100ns --probe count --csv count.csv
python3 -m jem edit counter.json count --param increment=2
python3 -m jem device counter.json fpga1 large
python3 -m jem retarget counter.json fpga0 small
python3 -m jem resources counter.json --policy strict
```

Use `disconnect PROJECT DESTINATION` to remove an input connection and `remove PROJECT ID` to remove a block and its wires. Each CLI run starts from the saved initial conditions. Use the Python API or the persistent browser session for a sequence of runs and live changes. To copy a project with imported files, copy its containing directory and retain its relative source paths. Device budgets are pinned in each JSON project; changing a profile in code will not change existing projects.

### Python API

From the repository root:

```python
from jem import Project

p = Project.new("experiment.json", profile="medium")
p.add("clock", "clk", period="10ns")
p.add("counter", "count", width=8)
p.connect("clk.out", "count.clk")
p.save()

with p.build() as sim:
    sim.step("clk", 4)
    assert sim.peek("count") == 4
    trace = sim.run("20ns", probes=["count"])
    print(sim.state())
    assert sim.peek("count") == 6
```

A block exposes `ID.out`. Input ports are `a`, `b` and/or `clk`, as listed by `catalog`. Python can call `add_device`, `retarget`, `add`, `edit`, `connect`, `disconnect`, `remove`, `check`, `save`, `load`, `build`, `run`, `step`, `peek` and `set`. The current runtime permits `set` on constants. Changes to structural parameters need a rebuild.

## Included examples

Run from the repository root.

| Project | Purpose | Command |
|---|---|---|
| [digital.json](examples/digital.json) | Clock, counter, XOR and capture register | `python3 -m jem run examples/digital.json --clock clk --edges 4` |
| [mixed.json](examples/mixed.json) | Two clock sources, actual imported Verilog, native C processor task, Python environment and capture register | `python3 -m jem run examples/mixed.json --clock fabric_clk --edges 10 --trust` |
| [physical.json](examples/physical.json) | Real-valued source, clocked Euler integrator, gain and ideal quantizer | `python3 -m jem run examples/physical.json --clock sample --edges 4` |
| [dynamics.json](examples/dynamics.json) | Imported Python scalar state recurrence | `python3 -m jem run examples/dynamics.json --clock sample --edges 1000 --trust` |

Serve any example to inspect it graphically, e.g. `python3 -m jem serve examples/mixed.json`. Enable the reviewed-imports checkbox before executing the mixed or dynamics examples through the browser. Work on copies if you want to modify the distributed example files.

## Bringing your own code

Imports require **trusted local source code**. Validation of a graph does not execute imported C/Python. Run with `--trust`, `build(trust=True)` or the browser checkbox only after reviewing the source. Native code and Python run with the simulator process's permissions. They are not sandboxed. A runaway plugin can hang or crash a simulation; stop the process if necessary. File names must be relative to the project directory and resolve inside it.

Each import currently has two value inputs and one output. Bind unused inputs to constants.

### Digital Python

Use the `python` block (combinational). Write a pure function that returns an unsigned integer. The callback can be evaluated more than once at a timestamp.

```python
def evaluate(a, b, time_ps, old, param):
    return a ^ b
```

Select the desired unsigned bit width and provide `source` in the block parameters. Outputs truncate to the selected width.

### Native C and processor tasks

Use `c` for a pure combinational operation or `processor` for a clocked task. Put the file next to the project or in a subdirectory and set `source` to its relative path. The native C11 entry point is:

```c
#include <stdint.h>
uint64_t jem_evaluate(uint64_t a, uint64_t b, uint64_t time_ps,
                      uint64_t old, uint64_t param) {
    return a + param;
}
```

`processor` calls this function on its independent clock's rising edge and commits the returned value simultaneously with other clocked registers at that timestamp. The `old` argument is the previous output. The task's output can feed a fabric register; fabric outputs can feed task inputs. This is native host execution at modeled task intervals. There is no ARM binary instruction execution or full memory-mapped bus yet.

### Real-valued Python/C and discrete state

`python_real` and `c_real` evaluate real-valued algebraic functions. `python_state` and `c_state` update a scalar real state at a clock edge. In Python use the same entry point signature as above but accept and return floating-point values for `a`, `b`, `old` and `param`. For C use:

```c
#include <stdint.h>
double jem_evaluate_real(double a, double b, uint64_t time_ps,
                         double old, double param) {
    return old + param * (a - b * old);
}
```

For state models, the callback computes the next state using the previous state and sampled inputs. Set `param` to the time step or other coefficient as appropriate. Use a clock period matching the recurrence. A general ODE solver and vector-valued state API are future extensions. The built-in `integrator` uses an Euler update over one configured period at each rising edge.

### Restricted Verilog

The `verilog` block accepts a source file in the following exact structural subset and lowers it to the matching native arithmetic/logic operation. Set `width=8` for this example.

```verilog
module transform(input [7:0] a, input [7:0] b, output [7:0] y);
    assign y = a ^ b;
endmodule
```

The supported operators are `+`, `^`, `&`, `|` and `*` between the two unsigned inputs of identical explicit width. Other Verilog syntax is rejected with a diagnostic. Registers and counters are available as native graph blocks. General expressions, sequential HDL, hierarchy and export remain planned.

## Execution and device model

- The C kernel advances one global integer picosecond time, with independent clock sources and explicit first edges. Integer periods of at least 2 ps are supported. Clock duty cycle is approximately 50%; noninteger periods are not supported in v0.1.
- Coincident rising edges sample old register state and commit new state together. Combinational networks are evaluated in dependency order, and cycles or multiple writers are rejected.
- Unsigned hardware quantities have widths of 1–64 bits. Real signals are binary64 values; use explicit ADC/DAC blocks to connect the two. Converters are ideal algebraic models in this version. Enclose them in clocked logic when modeling hold/latency yourself.
- Connections reject incompatible widths or types. Cross-domain dependencies feeding a clocked block are rejected unless the receiving block explicitly sets `allow_async=true`. This opt-in models a raw sampled crossing only. It is not a metastability, handshake or asynchronous FIFO model.
- Built-in profiles (small, medium, large, unconstrained) are deliberately hypothetical. Each device has saved logic/register/DSP budgets. Estimated usage depends on width and operator kind. Strict enforces known capacity, advisory warns, and unconstrained ignores limits. These estimates cannot certify real-device fit or timing closure. Physical memory, I/O budgets and accurate DSP mapping are future work.
- Batch runs have a default 100,000-event safety limit, browser runs 20,000. Large designs and per-edge traces will consume host memory. This initial scheduler has a linear scan over active clock nodes and no performance claims.

## Design status

This is the first executable milestone plus a limited browser UI, native task and model imports, a small Verilog front end, and profile checks. The complete architecture, roadmap and acceptance requirements remain in [SPEC.md](SPEC.md).

| Implemented and exercised | Still planned |
|---|---|
| Native scheduler, simultaneous updates, independent integer-period clocks | Fractional periods, jitter, independent reset sequencing, efficient event queue |
| Typed flat graph with workspaces, JSON persistence, CLI and browser service | Hierarchical subgraphs, reusable boards, richer visual editor, full command parity, terminal UI |
| Native digital and real C/Python callbacks with scalar state | Timed register bus, address maps, interrupts, actual ARM emulation |
| Small Verilog combinational subset | More complete restricted Verilog parsing and eventual HDL export |
| Capacity estimates, built-in arithmetic, counters, registers and converters | Realistic IP resource profiles, FIFOs, memory, throughput scheduling |
| Run/step, constant writes, traces, CSV, basic plots | Triggered instruments, spectrum and logic analyzers, snapshot/replay, full numerical verification |

### Tests

```sh
python3 -m unittest discover -s tests -v
```

The tests exercise independent and coincident clocks, wraparound, typed wiring, budget policies, source imports, real-state models, CSV and browser HTTP operations including save/revision checks and run/step. The browser JavaScript also passes a syntax check. Full rendered browser interaction could not be tested in the initial development environment because a working Chromium binary was unavailable.

See the [acceptance tests](SPEC.md#11-acceptance-tests) for the larger release. Passing the initial regression suite does not establish completion of all specification milestones.
