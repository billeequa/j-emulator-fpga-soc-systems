# J-Emulator

A lightweight, standalone simulation platform for FPGA logic, embedded C software and external dynamical systems. A shared, typed graph connects all three environments; a local browser editor, CLI and Python API operate on the same project files.

**v0.5.0 — development prototype.** See [current status](IMPLEMENTATION.md), [the specification](SPEC.md) and [API notes](docs/API.md).

## Install and run

Requirements: Python 3.11+, a C11 compiler (`cc` or `CC`), and optionally a modern browser. No pip packages, vendor tools, JavaScript build process, or external simulators. Tested on Linux with GCC and Python 3.12; WSL is suggested for Windows.

```sh
git clone https://github.com/billeequa/j-emulator-fpga-soc-systems.git
cd j-emulator-fpga-soc-systems
python3 -m jem new demo --demo --profile small
python3 -m jem check demo --policy strict
python3 -m jem run demo --clock clk --edges 4
python3 -m jem serve demo
```

Open http://127.0.0.1:8765 for the graphical editor; stop with Ctrl+C. The CLI emits versioned JSON and returns nonzero on errors or failed verification. Use `python3 -m jem --help` and `python3 -m jem catalog` to discover commands and ports.

## Projects are folders

```text
demo/
  project.json           # devices, topology, parameters, bus maps, positions
  src/processor/         # .c, .h
  src/fpga/              # .v
  src/environment/       # .py, .c
  components/            # reusable subsystem JSON
  targets/               # versioned device/resource manifests
  experiments/           # experiment scripts
  layouts/               # additional views (reserved)
  runs/                  # output (not authored source)
```

Create, edit or copy a project using the CLI, Python or ordinary file tools. The browser edits the same JSON and source files, and detects stale edits. Structural saves reset the running simulation. Choose a synthetic FPGA profile or customize its resource limits; independently clock any device.

```sh
python3 -m jem clone examples/storage working-copy
python3 -m jem serve working-copy
python3 -m jem add working-copy clock extra_clk --param period=8ns
python3 -m jem device working-copy fpga1 medium
python3 -m jem check working-copy
```

## Runnable examples

| Project | Demonstrates |
|---|---|
| `examples/digital` | Counter, XOR, synchronous register |
| `examples/mixed` | Independent clocks, Verilog, C, Python |
| `examples/physical` | Real integrator, gain, ideal ADC |
| `examples/dynamics` | Python recurrence |
| `examples/mmio` | Timed C register writes and readback |
| `examples/storage` | Reusable FIFO subsystem and synchronous RAM |
| `examples/extended` | Named HDL ports, bus taps, FIR, boot reset, custom target, state space |

```sh
python3 -m jem run examples/mmio --duration 150ns --trust --transactions
python3 -m jem run examples/storage --duration 50ns --probe buffer.level
python3 -m jem capture examples/storage buffer.full --probe memory --pre 4 --post 4
python3 -m jem spectrum examples/digital clk --period 1ns --count 1024
python3 -m jem run examples/extended --duration 100ns --probe filtered
python3 -m unittest discover -s tests -v
```

**Trust:** only execute reviewed C/Python files. Source imports execute on the host without a sandbox; they require explicit `--trust` or `build(trust=True)`. Validation alone does not execute imported code.

## Performance and numerical verification

Run longer simulations without constructing a waveform for every event:

```sh
python3 -m jem run examples/digital --duration 1ms --no-trace --max-events 200000
python3 -m jem run examples/extended --duration 10us --probe oscillator.x0 --sample-period 1us
python3 -m jem accuracy
python3 -m jem verify examples/extended examples/extended/experiments/reference.json
python3 -m jem benchmark --cycles 50000 --repeats 3
```

The default engine automatically batches eligible events in C; `--engine reference` uses host-coordinated, full-settle execution for comparison. No modeled clock cycles are skipped. Python and timed processor transaction callbacks use the reference path. Every run reports its selected engine, event/sample counts, limits, wall time and virtual time. Clocks support fractional periods and rational frequencies without cumulative rounding drift.

Numerical tests compare against independent analytic solutions and check convergence under step refinement. The `verify` command compares exact digital values and real values against supplied time-indexed reference data and tolerances. Failed comparisons return exit status 1; invalid requests and runtime errors return 2. See [API notes](docs/API.md#numerical-verification) for reference format and solver limitations.

## Engineering principles

Keep the platform lightweight, well built and concise. Build every part where it belongs: deterministic high-rate execution in C, parsing and project semantics in Python, and presentation in the browser. CLI and browser share project operations; native model sources remain independent files. Prefer small focused modules, explicit interfaces, tests, and no unnecessary dependencies. Extend the existing architecture incrementally rather than rewriting working code solely for structure.

Bit vectors use familiar HDL-style declarations and Quartus-style taps: e.g. `width="[15..0]"` and `word.out[15..8]`. See [API notes](docs/API.md) for exact widths, IP block parameters, startup, target manifests and numerical solvers.

## Scope

The simulator models digital logic and timed transactions, not physical FPGA placement/routing or ARM instructions. C tasks run natively at modeled intervals, and Verilog support is a small, explicitly validated subset. The resource estimates are synthetic, not synthesis results. See [status](IMPLEMENTATION.md) for what is implemented and what remains.
