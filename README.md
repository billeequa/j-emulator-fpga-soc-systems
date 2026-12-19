# J-Emulator-FPGA-SoC-Systems

JEFSS ("Jeeves") is a lightweight, standalone simulation platform for FPGA logic, embedded C software and external dynamical systems. A shared, typed graph connects all three environments; a local browser editor, CLI and Python API operate on the same project files.

**v0.8.9 — development prototype.** New here? Start with the **[Getting Started Guide](GETTING_STARTED.md)**! See also [current status](IMPLEMENTATION.md), [the specification](SPEC.md) and [API notes](docs/API.md).

## Install and run

Requirements: Python 3.11+, a C11 compiler (`CC`, or `cc`/`gcc`/`clang` on `PATH`), and optionally a modern browser. No pip packages, vendor tools, JavaScript build process, or external simulators. Tested on Linux (GCC/Clang) and Windows (MinGW GCC).

### Quick start (Web UI)

- **Windows:** Double-click `start_web.bat` in the repository folder (or drag any project folder onto it, or right-click → **Send to → Desktop (create shortcut)**).
- **macOS / Linux:** Run `./start_web.sh` (or `./start_web.sh examples/rf_lab`).
- **Any terminal:**
  ```sh
  python -m jem serve --open
  ```

Running `serve` without a project path automatically creates and opens a safe local scratch project in `workspace/demo` (git-ignored) and launches `http://127.0.0.1:8765` in your browser. Use the left **Explorer** sidebar to switch between projects in `workspace/` and `examples/`, create new projects, or open/create/edit source files in the side-by-side drawer editor. Projects under `examples/` open read-only with a one-click **Clone to workspace to edit** button so tracked examples stay clean. Click **Preferences** in the top bar for 6 color themes, wire styles, and editor options, and use `Ctrl+Scroll` (or the pinned `−`/`+`/`Fit` controls) to zoom the schematic canvas. Keyboard shortcuts: `Ctrl+S` save, `Ctrl+Z` / `Ctrl+Y` undo/redo, `Delete` remove selected block, `Esc` cancel wire / close drawer. Stop the server with `Ctrl+C`.

### CLI quick start

```sh
git clone https://github.com/billeequa/j-emulator-fpga-soc-systems.git
cd j-emulator-fpga-soc-systems
python3 -m jem new demo --demo --profile small
python3 -m jem check demo --policy strict
python3 -m jem run demo --clock clk --edges 4
python3 -m jem serve demo --open
```

The CLI emits versioned JSON and returns nonzero on errors or failed verification. Use `python3 -m jem --help` and `python3 -m jem catalog` to discover commands and ports.

## Agentic development (v0.8.1)

Start with the [CLI agent guide](docs/AGENT_GUIDE.md), including internal structure, command/readback contracts, units and verification conventions.

```sh
python3 -m jem agent-guide --text
python3 -m jem agent-guide --commands
python3 -m jem describe fixed_pi
python3 -m jem diagnose examples/digital --policy strict
python3 -m jem signals examples/digital --filter '*count*'
```

Use `apply PROJECT operations.json --dry-run` to stage a batch of edits and inspect its diagnostics/diff; omit dry-run to publish one revision. `--create PROFILE` creates a new project, `--full` optionally returns the manifest. `measure` returns bounded scalar metrics and assertions. `session PROJECT --trust` and `call ACTION --args JSON` let a CLI agent operate the same local simulation as the browser, including optional reviewed Python peers. Existing individual commands remain available; `--compact` before a command reduces readback.

## Long captures and virtual instruments

```sh
python -m jem stream examples/digital capture.jemtrace --duration 5ms --probe count --probe clk --max-events 1000001
python -m jem trace-info capture.jemtrace --verify
python -m jem trace-preview capture.jemtrace --signal count
python -m jem plot examples/rf_lab examples/rf_lab/layouts/psd.json
python -m jem experiment examples/rf_lab examples/rf_lab/experiments/frequency_response.json
```

Stream fixed-width, typed records in bounded chunks to a seekable binary
file without retaining whole waveforms. Exact digital values, random row
or timestamp windows, min/max preview, CSV import/export, scalar streaming
measurement and equal-grid trace comparison are available in the CLI.
Windowed FFTs, PSD, transfer/coherence/group delay, coherent tone sweeps,
IQ/EVM, triggered averages, logic lanes and sampled UART/SPI decode are
available through common mathematical instrument APIs. See [instruments and
trace format](docs/INSTRUMENTS.md).

## Reproducible runs and debugging

Use `run --checkpoint-out FILE` and `run --restore FILE` to continue supported
models from an event boundary; `--record FILE` and `replay PROJECT FILE` reproduce
recorded callback inputs/outputs without connecting to live peers. Use
`--manifest FILE`, `until`, `state-inspect` and `compare-traces` for targeted
verification. See [reproducibility and debugging](docs/REPRODUCIBILITY.md) for
trusted state contracts, artifact limits and session actions.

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
  layouts/               # saved instruments and views
  runs/                  # output (not authored source)
```

Create, edit or copy a project using the CLI, Python or ordinary file tools. The browser edits the same JSON and source files, and detects stale edits. Structural saves reset the running simulation. Choose a synthetic or named FPGA profile, or customize its resource limits; independently clock any device.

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
| `examples/rf_lab` | GHz signal source, clocked ADC/DAC, delay and mathematical instruments |
| `examples/control_loop` | C/MMIO-tuned fixed-point PI, sampled ADC/DAC, plant and Python reference |
| `examples/streaming_dsp` | Native DDS, dual-clock FIFO, framed FFT, parameterized HDL, device estimates and spectral reference |
| `examples/tcp_lab` | Independent Python environment and processor over TCP, with modeled MMIO |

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

The default engine batches eligible events in C, including hybrid execution
between clocked Python/TCP/processor callbacks and MMIO completions.
Algebraic host callbacks still use the full-settle reference path.
No required modeled events are skipped. Use `--engine reference` to compare,
`--profile-native` for evaluation counts and sampled component timing, and
`python -m jem benchmark-mixed` for mixed-domain performance. A private
content-addressed C cache reuses unchanged builds while keeping mutable model
instances isolated. See [performance and cache contracts](docs/PERFORMANCE.md).
Clocks support fractional periods without cumulative rounding drift.

Numerical tests compare against independent analytic solutions and check convergence under step refinement. The `verify` command compares exact digital values and real values against supplied time-indexed reference data and tolerances. Failed comparisons return exit status 1; invalid requests and runtime errors return 2. See [API notes](docs/API.md#numerical-verification) for reference format and solver limitations.

## RF, mathematical instruments and Python connectivity

```sh
python3 -m jem plot examples/rf_lab examples/rf_lab/layouts/rf_scope.json
python3 -m jem plot examples/rf_lab examples/rf_lab/layouts/spectrum.json
python3 -m jem experiment examples/rf_lab examples/rf_lab/experiments/amplitude.json
python3 -m jem serve examples/rf_lab
```

Select **Mathematical instruments** in the signal explorer to load/save a plot, bind signals, acquire data, or analyze the previous capture. Plot definitions live in `layouts/`. CLI plots return numeric series and measurements; use `--save-trace FILE` to save samples and `--trace-file FILE` to analyze them again without rerunning the simulation.

The external library includes analytic RF waveforms, CSV/table stimuli, clocked modulation and noise, sampled converters with latency, real delays and filters, and paired-real IQ arithmetic. The function generator supports frequencies up to 500 GHz without carrier-cycle stepping; valid sampling and model bandwidth remain the user's responsibility.

### External Python models

Run these in two separate terminals (from the repository root):

```sh
python3 -m examples.tcp_lab.src.environment.model
python3 -m examples.tcp_lab.src.processor.software
```

Then in another terminal:

```sh
python3 -m jem run examples/tcp_lab --duration 10us --trust --transactions
```

The two peer processes are ordinary Python programs, not extensions bundled into the emulator. Any language can implement the documented JSON-lines protocol.

For a persistent simulation controlled externally, start `python3 -m jem serve-tcp examples/rf_lab` and connect:

```python
from jem.tcp import ControlClient
with ControlClient(port=8767) as sim:
    result = sim.request("run", duration="1ns", probes=["rf"], sample_period="100ps")
    print(result["trace"])
```

TCP is synchronous, loopback by default, and explicitly trusted for outgoing models. Do not expose the plain-text protocol to untrusted networks. See [RF and TCP API](docs/RF_TCP.md) for timing and protocol details.

## Fixed-point DSP and closed-loop verification

```sh
python3 -m jem check examples/control_loop --policy strict
python3 -m jem experiment examples/control_loop examples/control_loop/experiments/compare.json --trust
python3 -m jem plot examples/control_loop examples/control_loop/layouts/response.json --trust
python3 -m jem serve examples/control_loop
```

Fixed-point arithmetic supports explicit signed/unsigned Q formats (1–32 bits), casts, add/subtract, multiply/divide, square root, FIR, first-order IIR and PI with conditional anti-windup. Arithmetic runs natively with deterministic quantization, overflow/domain flags and optional registered stages. The graph requires explicit conversions between ordinary bits and fixed words. CLI reports raw words and decoded values; the browser shows fixed formats and exposes flags as probes. Saved instruments honor their acquisition settings and reject invalid FFT grids before advancing simulation time.

The control example combines timed MMIO, sampled converters and a fixed-point controller with an independent Python floating-point reference. The experiment runner can report windowed comparison metrics and exact or tolerance-based pass/fail for each sweep case. See [fixed-point DSP and experiment API](docs/FIXED_DSP.md) for exact timing, format and numeric rules.

## Streaming hardware and device selection

```sh
python3 -m jem check examples/streaming_dsp --policy strict
python3 -m jem retarget examples/streaming_dsp fpga0 devices/artix7-xc7a35t.json --dry-run
python3 -m jem plot examples/streaming_dsp examples/streaming_dsp/layouts/fft_output.json
PYTHONPATH=. python3 examples/streaming_dsp/experiments/reference.py
python3 -m jem serve examples/streaming_dsp
```

Sixteen new native blocks implement ready/valid streams, single- and dual-clock FIFOs, dual-port RAM, complex multiplication, CORDIC/DDS, CIC rate conversion, resource-shared FIR and framed FFT, PID, UART and SPI. Configurable arithmetic parallelism changes modeled compute latency and resource estimates. The example crosses independent clock domains and compares completed spectra to an analytic reference and the reference scheduler.

Import multi-output, parameterized Verilog with signed expressions, internal nets and registers, continuous assignments and rising-edge nonblocking control flow. Module outputs and internal signals are individually probeable. The built-in Cyclone V SX and Artix-7 profiles provide pinned resource limits, multiplier dimensions and RAM shape estimates alongside custom targets. Use a dry-run retarget to compare resource fit without altering a project. See [streaming IP](docs/STREAMING.md) and [HDL and device profiles](docs/HDL_TARGETS.md).

## Engineering principles

Keep the platform lightweight, well built and concise. Build every part where it belongs: deterministic high-rate execution in C, parsing and project semantics in Python, and presentation in the browser. CLI and browser share project operations; native model sources remain independent files. Prefer small focused modules, explicit interfaces, tests, and no unnecessary dependencies. Extend the existing architecture incrementally rather than rewriting working code solely for structure.

Bit vectors use familiar HDL-style declarations and Quartus-style taps: e.g. `width="[15..0]"` and `word.out[15..8]`. See [API notes](docs/API.md) for exact widths, IP block parameters, startup, target manifests and numerical solvers.

## Scope

The simulator models digital logic and timed transactions, not physical FPGA placement/routing or ARM instructions. C tasks run natively at modeled intervals, and Verilog support is an explicitly validated, two-state subset. Device-aware resource estimates are advisory budgets, not synthesis or timing results. See [status](IMPLEMENTATION.md) for what is implemented and what remains.
