# J-Emulator system specification

**Draft 0.2 · Living specification**  
This document defines the first usable release and its acceptance tests. Names, file formats and commands below are design interfaces. See [IMPLEMENTATION.md](IMPLEMENTATION.md) for the currently implemented subset.

## 1. Purpose and release boundary

Build a standalone laboratory for designing, connecting and testing digital hardware, embedded C software and physical systems. A user can draw a circuit in a browser, let a script extend it, run the result from a terminal and inspect the same experiment interactively. A project may contain only a physical model, only logic, or any number of devices in any combination.

A device profile sets the hardware budget for a project. The same application must support an unconstrained experiment, a custom board and a saved design with pinned hardware limits. No example project defines a privileged component type, connection topology or clock.

**Release contract.** “Must” and “shall” describe requirements for the first usable release (R1). The milestones in §12 are incremental development checkpoints. Items marked later are outside R1. Interface spellings and engineering defaults are provisional until the first working example exercises them.

| Area | R1 | Later |
|---|---|---|
| Authoring | Local browser editor, complete CLI, Python construction and automation API | Optional terminal UI |
| Processor | Native C callbacks, explicit virtual timing, modeled memory and peripherals | ARM instruction execution against the same device interfaces |
| FPGA | Typed logic graph, standard blocks, restricted Verilog-2001 input, resource budgets | Wider HDL coverage, eventual synthesizable Verilog export |
| Environment | Imported C and Python models, built-in signal and state-space blocks | Additional numerical solvers and model libraries |
| Observation | Deterministic stepping, triggers, traces, assertions, sweeps, replay and compatible snapshots | Extended instrument models and hardware connections |

R1 excludes vendor tools, physical synthesis, bitstreams, placement, routing, timing closure, analog transistor simulation, Linux boot and automatic conversion of arbitrary programs into circuits. A successful build means the simulator can execute the specified model under the selected policy.

## 2. Standalone architecture

The baseline installation requires a C11 compiler and CPython 3.11+ with its standard library. A browser is needed only for interactive graphical use. Ship the UI as local HTML, CSS and JavaScript. No required package downloads, JavaScript build chain, vendor SDK, separate HDL simulator, remote service or network access beyond loopback. User models may declare optional dependencies. The bundled projects must run without them.

**Engineering principle: lightweight, well built, and concise.** Build every part where it ought to go. Put deterministic execution, fixed-width operations and high-rate numerical work in the native kernel; put project semantics, validation, parsing and orchestration in the shared Python layer; put interaction and presentation in the browser. Keep the CLI thin, the native C/Python/HDL sources separate from JSON topology, and interfaces explicit. Prefer compact, focused, testable modules and readable status documentation over duplicative abstractions, oversized files or unnecessary dependencies. Add features incrementally to the working architecture; this principle is not a mandate to rewrite existing working parts solely for organizational purity.

| Part | Responsibility |
|---|---|
| C kernel | Event queue, clock generation, fixed-width arithmetic, logic evaluation, memory, signal routing, native models and trace buffers |
| Python library | Project I/O, graph operations, validation, Verilog parsing, elaboration, build cache, test runner and native library loading |
| CLI and browser service | Two clients of the same project operations and session commands |
| Local browser | Hierarchical editing, source navigation, inspection, instruments and run controls |

Use a small versioned C interface with fixed-width scalar types and explicit buffer lengths. Python can bind it through `ctypes`. Keep high-rate native signal paths inside the kernel. Only scheduled Python callbacks and requested observations cross into Python. A headless batch run starts no web server. An interactive session may accept both CLI and browser clients.

Allocate memory according to instantiated components and active buffers. Selecting a device with a large unused fabric must not allocate one object per available LUT. Bound trace buffers, stream long captures to disk and report dropped samples. Benchmark elapsed time, peak memory and events per second separately for native, Python and traced runs. Record the host and model with each result.

## 3. Projects, devices and workspaces

### 3.1 Object model

- A **device profile** defines a reusable FPGA, processor or integrated SoC. It describes available resources, legal configurations, clocks, reset inputs, memory regions and peripheral interfaces.
- A **board** instantiates one or more devices and fixes their onboard wiring, oscillators, converters, external memory and connectors. A board can expose named ports and be saved as a template.
- A **component definition** declares ports, parameters, state, timing and an implementation. An **instance** owns its state and parameter values. A **subsystem** groups instances and exports selected ports. Nesting and reuse must preserve isolation between copies.
- A **project** saves the selected targets, application and hardware sources, environment, interconnections, experiments, probes and layouts. A **run** binds one project revision to a parameter set, initial conditions and seed.

New Project offers a board, individual device, custom profile, template or unconstrained target. Open Project restores the complete saved design. Users can save, save as, clone, retarget and export portable project bundles. Retargeting shows a dry-run report of resource, pin, clock, peripheral and address conflicts before changing the project. Preserve unresolved connections for repair.

The editor presents System, Processor, FPGA and Environment views into one hierarchy. System exposes cross-domain wiring. Each other view supports block placement, connections, parameters, source editing, inspection and independent tests. A processor view can contain tasks, memories, timers, interrupt routes and devices. Source files remain editable outside the application.

### 3.2 Durable representation

Use versioned UTF-8 JSON, stable object IDs, project-relative paths, reproducible ordering and atomic saves. Keep display coordinates separate from behavior. A proposed project tree follows.

```text
experiment/
  project.json              # hierarchy, instances, parameters, connections
  targets/                  # pinned device and board definitions
  components/               # local block definitions and register maps
  src/processor/            # C application and headers
  src/fpga/                 # Verilog and Python graph builders
  src/environment/          # C and Python physical models
  experiments/              # scenarios, assertions, probes and seeds
  layouts/                  # view state keyed by stable IDs
  build/                    # disposable generated files and native libraries
  runs/                     # run manifests, logs, traces and snapshots
```

Copy selected profile definitions into the project. A library update must never silently retarget an existing experiment. A portable save includes referenced sources and assets, reports unresolved external dependencies and excludes host binaries by default. Reject unknown incompatible schema versions with a migration diagnostic.

### 3.3 Equivalence of graphical and scripted design

The CLI, Python API and browser issue the same validated graph operations. Support create, delete, move, group, expose port, connect, disconnect, edit, inspect and undo as transactions. A stale revision fails with a conflict diagnostic. Display-only edits leave the executable model unchanged.

A Python builder can generate a hierarchy programmatically. Preserve its source and the origin of generated objects. Expose its parameters in the GUI. For changes to generated internals, let users edit the generator or explicitly detach a materialized copy. Never overwrite hand-written source to reflect a graphical edit. Arbitrary C, Python and HDL behavior appears as a block with ports, source and inspectable state. Supported HDL can also expose its elaborated logic as a read-only diagram.

## 4. Components and typed interconnection

Any compatible endpoints can communicate regardless of workspace, device or implementation language. Enforce compatibility at the port boundary. Component code may access other components only through declared interfaces. Debug probes use a separate observation API and cannot implicitly feed values into the design.

| Interface | Required information | Example |
|---|---|---|
| Digital value | Direction, width, signedness, fractional bits, clock domain or asynchronous designation | Signed 16-bit I/Q pair |
| Sample stream | Payload type, valid/ready rules or continuous rate, clock, overflow policy | Decimator to FIFO |
| Physical signal | Real or complex value, unit, sample/hold convention, direct dependence on inputs | Sensor output in V |
| Clock and reset | Edge, period or frequency, phase, polarity, reset synchronization | Independent DAC strobe |
| Event or interrupt | Payload, trigger, priority and acknowledgement behavior | Fault interrupt |
| Transaction | Initiator, target, address and data widths, ordering and latency | Processor register read |

Allow fan-out. Require a declared arbiter or resolution rule for multiple writers. Validate required connections, direction, units, ranges, representation, ownership, address overlap and timing. Require explicit casts, rescaling, converters, clock-domain crossings and protocol adapters where semantics differ. A real voltage entering a digital port must pass through an ADC model. Diagnose unbroken zero-delay feedback cycles with the path through the graph. Stateful feedback with a defined delay is legal.

A component manifest declares its version, entry points, dependencies, port schema, parameter constraints, initialization, direct feedthrough, clocks or wake conditions, timing, resource model and snapshot capability. A proposed connection record uses stable instance and port identifiers.

```json
{
  "from": {"instance": "adc0", "port": "sample"},
  "to": {"instance": "controller0", "port": "measurement"},
  "delay": "0ns"
}
```

Import existing source files by reference or copy. Use a small adapter when existing functions lack the component calling convention. Parse supported Verilog ports automatically. Binding a file must never require changes to the kernel. Reject unsupported declarations with a path, location and remedy.

For C and Python models, provide callbacks for initialization, reset, evaluation, state update, optional event delivery, cleanup and optional state serialization. Evaluation may read inputs and state but must be free of side effects. State updates and scheduled effects commit at defined event boundaries. Each instance receives private state, typed I/O, parameters, virtual time and a seeded random stream. Use integer status codes and structured errors at the C boundary. Capture Python exceptions with component path and virtual time.

## 5. Virtual time and execution

### 5.1 Clocks

One event scheduler orders virtual time. Each clock source has its own frequency, phase, duty cycle and start/stop state. A device may use several clocks. Sharing a time coordinate implies no phase lock. Support fixed frequency error in parts per million and deterministic, seeded jitter models. Separate clock sources remain distinct even at equal nominal frequencies.

Use integer timestamps with a project time quantum. Default to 1 ps. Represent rational periods by carrying fractional remainders between edges, or compute each edge from its absolute index. Avoid accumulating rounded periods. Reject configurations that collapse distinct edges of one clock into the same tick or overflow the time range. Store the quantization policy in the run manifest.

### 5.2 Ordering at a timestamp

The kernel must process simultaneous edges as a group. The following order defines the default sampling convention.

1. Advance continuous states to the next event time using previously held drives. Split integration steps at input discontinuities and scheduled events.
2. Apply scheduled external input changes, asynchronous resets and transaction completions due before sampling. Settle combinational paths. A transaction accepted on this edge can only affect a later sampling edge unless an explicit combinational bypass exists.
3. Capture one common input and old-state image for every coincident clock edge. Evaluate clocked blocks against that image, staging register, memory and output changes.
4. Commit all staged changes together. Settle combinational paths again, propagate converter outputs and enqueue generated events. Derived events at the same timestamp use subsequent zero-time iterations. Detect nonconvergence with an iteration bound and diagnostic.
5. Publish settled observations, evaluate triggers and allow a pause. A request to step one named clock must also process every other event up to and including that edge.

External drives at an exact sampling timestamp are visible before sampling. Two registers on coincident edges see each other's old values. Define reset precedence and RAM read-during-write behavior in each block. Use stable identifiers for otherwise equivalent event ties. Multiple effects that need arbitration must have an explicit policy.

A crossing between unrelated clocks must use an explicit model such as a two-register synchronizer for a level, a handshake for a command, or a dual-clock FIFO for streams. Permit an explicitly marked raw crossing for fault experiments with a warning. Deterministic sampling does not establish freedom from metastability.

### 5.3 Startup and control

Allow independent power, clock, reset and readiness events. A board profile defines the power-on scenario. A typical sequence starts oscillators, waits for modeled PLL lock, completes virtual FPGA configuration, releases resets, starts the C application and enables outputs after initialization. Support processor-first startup, late devices, failed lock, timeouts and independent warm resets. Define whether each state element resets or retains its value. Record transitions in the event log.

Each run supports initialize, pause, continue, stop, step by time or clock, run until a condition with a time limit, and restart. Live commands enter at a recorded event boundary. Structural edits require a new build. Runtime parameters declare when changes take effect.

### 5.4 Future objective: verified multirate subsystem acceleration

**Deferred beyond the current implementation milestones; do not implement in the initial execution engine.** Once a fast subsystem has been verified in cycle-accurate mode, permit an interchangeable accelerated representation with the same typed interface and common virtual time. The goal is to evaluate the net state transition over many fast clock cycles when interaction with slower subsystems allows it, rather than requiring every internal cycle to be simulated.

Distinguish three modes: (1) cycle-accurate reference execution; (2) compiled, behavior-preserving transition operators where equivalence can be established, such as counter or phase-accumulator advancement and bounded linear state-space lifting; and (3) explicitly approximate mathematical or behavioral models with declared validity conditions and errors. Ordinary native batching is a separate, nearer-term optimization that still executes all required cycles.

An accelerated model must preserve the state, externally observable signals, relevant latency and phase, and events needed at its interface. Advance only to a safe synchronization boundary (including input discontinuities, transactions, interrupts, reset events or required observations); never skip consequential interactions between timescales. Account for fixed-point rounding, saturation, overflow, and feedback when claiming equivalence. Keep the cycle-accurate model as the reference and validate accelerated representations against it, with exact comparisons or documented tolerances. Allow independent selection and fallback to reference execution by subsystem. Favor lightweight, specialized reductions and explicit user models before attempting general automatic reduction of arbitrary HDL.

## 6. Digital hardware

### 6.1 Hardware representation and language

Lower graphical logic, Python hardware construction and supported Verilog into one typed representation. Preserve hierarchy, source locations, widths, signedness, constants, combinational dependencies, clock and reset domains, enables, storage and memory port rules. Compile a reusable evaluation schedule. Combinational logic must settle without dependence on diagram order.

The R1 Verilog-2001 subset is deliberately small.

- Modules, named port connections, constant parameters and statically resolved hierarchy.
- Scalar and bounded packed vectors, signed and unsigned declarations, wires, registers, explicitly sized literals, selections and concatenation.
- Continuous assignments, arithmetic, comparisons, bitwise logic, shifts and conditional expressions.
- Fully assigned combinational `always @*` blocks with blocking assignments, `if` and `case`.
- Single-clock edge-triggered blocks with nonblocking assignments and synchronous reset. Supply RAM, asynchronous-reset primitives and dual-clock FIFOs as built-ins first.

Signals shall support explicit bit widths and zero-based descending bus declarations, including HDL-style `[15:0]` and schematic-style `[15..0]`. Wiring shall permit source bit/part selection and disjoint destination ranges, reject overlap or incomplete required vectors, and require explicit extension or truncation rather than ambiguous implicit width conversion. Preserve exact digital values in the CLI, Python and graphical interfaces. Display inferred port widths and expose source-defined port names.

Use two-state digital values initially. Require defined initial state or an explicit initialization policy. Reject unsupported X/Z values, implicit nets, inferred latches, user delays, multiple procedural drivers, ambiguous widths and unsupported syntax. For accepted expressions follow Verilog sizing and signedness. Reject unsupported cases instead of quietly changing their meaning. Define bit truncation and shifts independently of host C overflow. Verify the accepted subset with documented input/output vectors.

Tag each hardware node with export capability and provenance. Simulation-only plugins and probes must be identifiable. Preserve enough information for eventual synthesizable Verilog generation for eligible subgraphs. R1 does not require an exporter.

### 6.2 Standard blocks and budgets

Start with registers, counters, muxes, adders, multipliers, shifts, comparators, delays, ROM/RAM, FIFOs, synchronizers, register banks, ADC/DAC interfaces, an NCO, I/Q mixing, a configurable FIR and PI control with saturation. Extend the library with CIC, IIR, CORDIC, FFT, DMA and serial peripherals as applications require.

Every applicable block declares bit format, rounding, overflow, reset, latency, initiation interval, backpressure and parameterized cost. Distinguish pipeline latency from sustainable input rate. Verify resource sharing against the actual schedule and available memory ports.

Track logic, registers, DSP modes and operand widths, RAM capacity and legal block shapes, PLLs, clock networks, pins and dedicated peripherals per device. Charge each physical instance once. Report hierarchical totals and distinguish exact virtual costs, estimates and unknowns. Never count unknown costs as zero. Track board-level constraints separately from fabric capacity.

| Policy | Effect on a build |
|---|---|
| Unconstrained | Show known usage without enforcing capacity |
| Advisory | Warn on excess or unknown costs and allow a run |
| Strict | Reject excess, incompatible allocations or incomplete cost data |

All policies enforce functional interface rules. A profile may model a real part approximately. Reports must label the assumptions and cannot certify physical fit or achievable clock frequency.

**Worked budget test.** A 16-tap FIR with four one-product-per-cycle multipliers needs at least four cycles per output. At 100 MHz and 20 MS/s the budget is five cycles. Accept a four-cycle schedule only if data movement and accumulation also fit. One multiplier requires at least 16 cycles and cannot sustain that stream. A larger device alone does not change the chosen architecture.

## 7. Processor and shared registers

Compile C sources into a host library behind a small board support API. The processor owns its modeled address space, memory, timers, pending interrupts and reset state. A profile may describe an ARM-based board. R1 executes host instructions and assigns virtual time explicitly. It cannot infer ARM instruction timing, cache effects or binary compatibility.

Use cooperative callbacks for startup, timer expiration, interrupt handling and transaction completion. A callback runs to completion in host time, then yields a request such as wait, read, write or halt. The scheduler advances virtual time and resumes the task with a result. Charge configured task costs and bus latencies. Execute an interrupt at the next allowed dispatch boundary according to priority and masks. A busy loop in imported C cannot advance simulated time. Provide adapters for existing functions and a watchdog that can terminate a stalled simulation worker.

A minimal proposed C interface for an application task follows. The step number belongs to the instance. The next callback is dispatched after completion of the returned request.

```c
#include "jem.h"
#include "controller_regs.h"

typedef struct { unsigned step; } App;

JemRequest supervisor(App *app, JemResult last) {
    if (last.failed) return jem_halt(1);
    switch (app->step++) {
    case 0: return jem_write32(CTRL_SETPOINT, 12000u);
    case 1: return jem_write32(CTRL_ENABLE, 1u);
    case 2: return jem_read32(CTRL_STATUS);
    default: return jem_halt((last.value & CTRL_FAULT_MASK) != 0u);
    }
}
```

Initialize the application state and first result to zero. Supply generated addresses and masks from a single register description shared by the C header, FPGA bank, CLI and browser. Each entry defines offset, width, bit fields, reset value, access permissions, units, fixed-point scaling, read/write effects and simultaneous hardware/software update priority.

R1 uses a simple ordered memory-mapped transaction interface with configurable completion time, alignment, byte order, byte enables, address bounds and explicit errors. Distinguish a real bus read from a side-effect-free debugger peek. Support interrupt acknowledgement and write-one-to-clear fields. For multiword I/Q updates, allow shadow registers with an atomic commit strobe. A profile can later select a bus adapter with detailed AXI or Avalon handshakes.

The future ARM execution engine must use the same address map, peripheral models and event interface. Instruction support, ABI, boot ROM fidelity and execution timing will need a separate target specification.

## 8. Physical systems

Permit environment-only experiments. Accept signal generators, algebraic functions, continuous state derivatives, discrete recurrences and event-driven models. Support real and complex quantities, explicit units, independent sample rates and held inputs. Include gain, sum, product, integrator, state space, transfer functions, saturation, noise, waveform generators and configurable delays.

Provide fixed-step Euler and RK4 with a per-model maximum step. Support exact zero-order-hold updates for selected linear blocks. Numerical solvers may evaluate derivatives several times in a step. Keep derivatives pure and draw random disturbances only at defined sample events. Models declare discontinuities and direct feedthrough. R1 rejects implicit algebraic loops requiring a simultaneous solver.

An ADC samples a defined physical range at a specified aperture, quantizes with a declared code format and rounding rule, clips and presents the result after a specified latency. A DAC updates after its latency and holds the output between updates. Allow gain, offset, noise and delay to be varied independently. Report clipping and missed samples.

### Numerical verification

Numerical accuracy is a first-class, measurable design requirement, not merely a visual resemblance to expected behavior. Every solver must expose its method, step size, precision, supported input interpolation, output sampling policy and known stability or applicability limits. Do not silently claim exactness or guaranteed accuracy for an approximate method.

- **Reference verification:** exercise scalar decay/relaxation, oscillators, coupled linear state-space systems and discrete recurrences against analytical solutions or independently computed, documented reference values. Use the same port and probe interfaces as user models; include transient and long-duration behavior.
- **Convergence:** support systematic timestep refinement (for example, h, h/2, h/4), reporting absolute and relative errors, maximum/RMS error and observed convergence order when meaningful. Verify expected first-order Euler and fourth-order RK4 behavior on smooth, well-conditioned problems. Provide a testable exact held-input linear update. Do not interpret stability or step refinement alone as proof of accuracy.
- **Mixed-domain fidelity:** test fixed-width bit arithmetic, rounding, saturation, wraparound, signedness, FIR/NCO fixed-point behavior, ADC/DAC quantization boundaries, latency, clock phase and event ordering. Separate numerical integration error from physical-model approximation, finite-word-length error, sampling/aliasing, time quantization and measurement error. Split steps at consequential discontinuities according to the declared time-ordering policy.
- **Error controls:** allow users and automated tests to specify meaningful absolute and relative tolerances, initial conditions, reference time points, time windows, and applicable units. Report the failing signal, timestamp, expected/observed value, error and tolerance in machine-readable form, returning a failing test status when the criterion is exceeded. Detect nonfinite values, invalid solver settings and known numerical failure conditions; do not hide them by silently clipping or changing the method.
- **Regression and reproducibility:** retain independent reference fixtures and run numerical tests after kernel, scheduler, model, solver or optimization changes. Record solver settings, clock/sample rates, initial conditions, model/build identities and seeds. Deterministic digital results must match exactly; floating-point comparisons use declared tolerances. Report benchmark accuracy alongside speed so performance improvements cannot pass by quietly degrading fidelity.

The acceptance test in §11 uses normalized dimensionless state and time in seconds. Extend it with coupled-system, timestep-refinement, fixed-point/converter boundary and mixed-clock numerical regression tests. Deferred multirate representations (§5.4) must also be compared to the cycle-accurate reference at their declared observation times and synchronization events, with exact agreement or explicit error tolerances. Keep the test suite lightweight and executable offline with baseline dependencies.

## 9. User interfaces and automation

### Browser

Launch an optional local server. The start screen supports create, open, recent projects, profile editing and templates. The editor combines a component palette, hierarchical canvas, typed port wiring, parameter inspector, source view, build diagnostics and a synchronized trace cursor. Enable keyboard navigation, search by path, undo/redo, automatic layout, grouping and cross-probing between a signal, source location and trace.

Show clock domains, conversion points, latency and resource use on demand. Highlight invalid connections at both endpoints and explain the required adapter. Expose build, run, pause, step, reset, breakpoints, register access, probes and experiment controls in each relevant workspace. All functional operations must work headlessly. Layout and presentation choices may remain client-specific.

Bind only to loopback by default. Validate request origins and require a per-session secret for control. Opening or previewing a project must not execute imported scripts or compile native code. Make the trust boundary explicit before the first build or run of imported code. A separate worker protects the editor from crashes but does not sandbox user code.

### CLI and Python

Use `jem` as a provisional executable name. The following proposed session assumes a bundled template and a working directory containing the new project after `cd`.

```sh
jem new loopback-test --template loopback --board generic-soc
cd loopback-test
jem check --json
jem build --policy strict
jem resources --device fpga0 --json
jem session start --seed 17
jem probe add fpga0.output env0.return_data
jem run --until fpga0.ready --timeout 1ms
jem step --clock fpga0.clk --edges 100
jem set env0.xor_mask 1
jem run --duration 2ms
jem trace export capture.csv
jem session stop
jem test --json
```

Provide equivalent project, device, component, wiring, parameter, source binding, layout, validation, build, session, probe, snapshot and test operations. Support noninteractive batch jobs and attaching to a named persistent session. Commands default to the sole local session and require a selector when ambiguous. Support bounded runs and cancellation. The browser can attach without taking exclusive ownership.

The Python API should be usable from ordinary source files. The example assumes the named built-ins and a free-running clock starting with its first rising edge at 10 ns.

```python
from jem import Project

p = Project.new("counter-test", target="unconstrained")
p.add("clock", "clk", period="10ns", first_edge="10ns")
p.add("counter", "count", width=8, initial=0)
p.connect("clk.out", "count.clk")
p.save()
with p.build().session(seed=17) as sim:
    sim.step(clock="clk", edges=4)
    assert sim.peek("count.value") == 4
```

For `--json`, emit a single versioned object on stdout, keep human logs on stderr and return stable exit codes. Suggested codes are 0 success, 1 failed assertion, 2 invalid request/project, 3 build failure, 4 runtime failure and 5 timeout. Include component path, port, virtual time, source location and corrective detail where available.

```json
{
  "schema": 1,
  "ok": false,
  "diagnostics": [{
    "code": "E_CLOCK_CROSSING",
    "from": "fpga_a.valid",
    "to": "fpga_b.capture",
    "message": "Declare a handshake or asynchronous FIFO between clk_a and clk_b."
  }]
}
```

### Agent-oriented CLI contract

The CLI is a first-class automation interface for both human operators and coding agents. Every functional operation must be possible without a browser, interactive prompt, or dependence on visual interpretation. Return enough information for a client to discover the system, select an operation, understand its result, correct failures and verify a design independently. Do not require an agent-specific framework or service.

- **Discoverability:** expose machine-readable command capabilities, accepted arguments, defaults, types, units, constraints and examples; list available components, device profiles, IP blocks, ports (direction, type, width, clock domain, optionality), parameters and supported source formats. Return stable hierarchical identifiers and project-relative source paths.
- **Inspection:** provide structured queries for project topology, connected and unconnected ports, inferred types and widths, source bindings, register maps and access permissions, clocks, reset state, resource consumption/limits and model capabilities. Support filtering by device, subsystem, signal or time interval.
- **Action results:** report the operation, resolved target, project/build/session identity and revision, what changed, resulting identifiers and relevant before/after values. For validation and build, return individual checks, warnings, errors, build status and resource estimates; distinguish unsupported features, unknown estimates and actual failures.
- **Execution results:** include start/end virtual time, requested and achieved stopping conditions, event/edge counts, termination reason, selected signal values, transaction results, assertion outcomes and trace statistics. Distinguish success, timeout, cancellation, assertion failure and partial execution. Preserve exact wide integers and explicit units in machine-readable output.
- **Actionable diagnostics:** use stable diagnostic codes, severity, affected component/port/address, conflicting values or constraints, source path/line/column and virtual timestamp where applicable. Include corrective options when known. Never substitute a silent approximation for unsupported behavior or imply a successful change when it failed.
- **Bounded responses:** return concise summaries by default; offer detailed inspection, selectors, limits and pagination, and CSV/JSON trace or log artifact paths for large data. Explicitly report truncation, dropped records and continuation information. Do not overwhelm the client with every signal value on every clock edge unless requested.
- **Reliability:** maintain documented, versioned JSON response schemas, consistent exit codes and predictable stdout/stderr separation. Support noninteractive operation, explicit trust and mutation controls, revision checks, deterministic seeds, repeatable experiments and testable outputs. Keep GUI and CLI semantics aligned through the shared project/API layer.

Acceptance: an agent given only the CLI help and machine-readable results must be able to create a project, choose a device, discover compatible ports, wire and validate a design, diagnose and fix an intentional type/width error, run a bounded experiment, inspect values and register transactions, verify an assertion, and save a reproducible project without opening the GUI. Test both successful and failing responses against the documented schemas.

## 10. Instruments, tests and reproducibility

A probe observes without changing model behavior. A modeled instrument has ordinary ports, sampling, bandwidth and loading. Keep these distinct in both interfaces. R1 must provide a triggered time-domain viewer, logic traces, register and memory inspection, event logs, I/Q plots, spectrum analysis and resource reports. Build frequency-response measurements from scripted excitation and capture. Share traces and calculations with CLI exports. Record units, sample times, decimation, window and normalization with measurement results.

Support breakpoints on conditions and edges, scheduled disturbances, seeded fault injection, parameter sweeps and assertions with absolute/relative tolerances and time windows. Allow fixed-capacity pre-trigger buffers. Capture the first failure, its virtual time and a reproducible command. A failed assertion must cause a nonzero batch exit.

Every run saves a manifest containing model and source hashes, pinned profiles, build settings, compiler and runtime versions, initial conditions, solver choices, clocks, seed, external commands with timestamps and result paths. Assign reproducible independent random streams by stable instance ID. Replay uses recorded input events in virtual time. Require identical digital results for deterministic models on the same build and host. Cross-host floating-point comparisons use recorded tolerances. Flag uncontrolled wall-clock, file or network inputs as outside deterministic replay.

A project save persists design intent. A snapshot additionally captures kernel time, pending events, clock phases and fractional remainders, RAM, registers, solver state, random generators, task state and component-private state. Snapshot only at settled boundaries. Require matching builds and state schemas. Refuse incomplete snapshots with a list of incompatible components and offer restart plus replay when possible.

## 11. Acceptance tests

Treat these as executable test requirements. Fixtures are synthetic. The numerical settings below are proposed regression values and carry no claim about a commercial FPGA.

| ID | Experiment | Required observation |
|---|---|---|
| A01 | Build and run the reference suite offline on a clean host with the baseline dependencies. | No third-party Python packages, vendor tools, browser or web service required for the headless run. |
| A02 | Create the same counter in the browser, CLI, Python and restricted Verilog. Reload and step four rising edges. | The three construction clients agree on canonical structure for equivalent edits. All four paths produce 1, 2, 3, 4. Layout changes leave traces unchanged. |
| A03 | Generate four channels in Python, edit a parameter graphically, detach one channel and save a portable copy. | The generator source remains intact. Reopening in a new directory preserves the detached channel, other instances and pinned targets. |
| A04 | Connect incompatible widths, voltage to a digital input, and unrelated clocks without an adapter. | Diagnostics identify each endpoint. Explicit conversion and crossing blocks resolve the errors. A legal processor-to-environment link needs no FPGA intermediary. |
| A05 | Two 8-bit registers initialized to 3 and 9 exchange values on the same edge. Reverse instance creation order. | Both orders yield 9 and 3 after one edge, then 3 and 9. A combinational cycle fails with a path. |
| A06 | Run two FPGAs at 100 and 125 MHz, first rising edge one period after zero. Stop at 40 ns inclusive. | Counts are 4 and 5. At the coincident edge both sample old state. Reset one device and verify that the other clock continues unchanged. |
| A07 | Run a 3 MHz clock for 1 ms with 1 ps resolution and first edge at one period. | Exactly 3,000 rising edges. The final edge is at 1 ms and no edge drifts by more than one tick. |
| A08 | Apply a strict budget of four multipliers to the FIR case in §6. Retarget to three. | A feasible four-multiplier schedule passes on the first target and fails capacity on the second. A one-multiplier schedule fails throughput on both. Unknown cost fails strict mode. |
| A09 | Boot native C, perform timed MMIO, update a shadow I/Q pair, trigger an interrupt and inspect a read-to-clear register. | No partially updated pair is visible. A probe preserves the flag, a bus read clears it, and a failed-lock scenario reports a bounded timeout. |
| A10 | Integrate dx/dt = 1000(1 − x) from x(0) = 0 for 1 ms with time in seconds. | The output equals 1 − exp(−1) within 1e−9 for the exact update. RK4 at 10 µs steps agrees within 1e−8. |
| A11 | Save a snapshot mid-run, continue, restore and repeat with the same faults. | Digital traces and event order match. A nonserializable component prevents snapshot creation with an actionable error. |
| A12 | Submit an unsupported HDL construct, an invalid register access, an intentionally failing assertion and an unfulfilled wait. | Each fails for its own reason with structured diagnostics and a nonzero exit. No silent fallback, hang or false success. |

### A13. End-to-end loopback

Use one generic SoC with a native C application, an FPGA counter and a separately imported Python environment block. The template names the instances `cpu0`, `fpga0` and `env0`. The environment returns the outgoing byte XOR a runtime mask through typed 8-bit ports. The digital path has one capture register. The mask defaults to zero.

1. Boot the board with the counter and capture register reset to zero. Have C configure an increment of one, then enable counting through the mapped registers. Assert the ready flag when the enable write takes effect.
2. Count from the first enabled rising edge. At each edge the capture register samples the pre-edge output after the XOR operation. After four edges the settled output bytes must be 1, 2, 3, 4 and the captured bytes 0, 1, 2, 3.
3. Pause after edge four. Set the mask to 1 and resume. On edge five the capture must be 5. After edge 256 the output must wrap to 0. Have C disable counting and freeze capture in a single transaction. Read back the held byte and compare it against the trace at the freeze boundary.
4. Save the project, reopen it from another directory, and replay the same scripted change. Compare the digital traces and recorded transaction order. Insert an extra register in the return path as a negative test. The original latency assertion must fail.

The template also supports the longer interactive command sequence in §9. In that scenario the mask changes after 100 stepped edges. Record the actual change timestamp in both runs.

## 12. Implementation sequence

| Milestone | Working result | Exit evidence |
|---|---|---|
| M1 — Executable graph | C scheduler, JSON model, Python and CLI construction, clocks, registers and probes | Counter, swap, clock and invalid graph tests |
| M2 — First integrated run | Native C supervisor, timed register bank, digital loopback and independent numerical tests | Boot log, analytic solver check and reproducible headless trace |
| M3 — Browser authoring | Shared project commands, editable hierarchy, source bindings, save/reopen and live traces | Rebuild M2 graphically and compare traces with the CLI run |
| M4 — Configurable hardware | Profile editor, retargeting, resource accounting, Verilog front end and library expansion | HDL counter, arithmetic vectors, FIR budgets and rejected unsupported input |
| M5 — Multi-device validation | Independent devices, crossing blocks, converters, advanced probes, sweeps, replay and snapshots | All A01–A13 tests, offline installation check and benchmark report |

Keep the loopback and independent numerical tests running throughout development. No milestone depends on ARM binary execution or HDL export. Preserve the processor transaction interface and the hardware representation so each can be added independently.


## 13. RF, virtual instrumentation and external-process interfaces

### 13.1 General external signal library

The environment must support analytic RF signal generation (sine, square, pulse, triangular and swept-frequency waveforms), arbitrary time-indexed waveform data, programmable modulation, seeded noise, stimulus sequences, gain, mixing, clipping, filtering and delays. Analytic sources should evaluate at actual simulation or observation times rather than forcing carrier-rate global scheduler events. Distinguish analytic evaluation, sampled state updates and explicitly scheduled discontinuities. Record frequency and phase conventions and warn about sampling/solver bandwidth limitations. Preserve causal sample timing and numerical reproducibility.

Provide paired-real I/Q interfaces and operations for complex multiplication, conjugation, polar conversion and rotation. Longer-term complex-aware interfaces may add reference-frequency metadata validation and efficient joint envelope propagation. The user may model direct RF or complex envelopes; neither representation implicitly guarantees accuracy. Clocked ADC/DAC models should independently specify sample clock, resolution, voltage range, digital encoding, quantization, gain/offset error, noise, jitter, conversion/output latency, and validity or hold behavior. Reconstruction filters and physical propagation models remain composable external components. Distinguish sampled delay from continuous propagation and support progressively richer channel models without changing the core architecture.

### 13.2 Virtual instruments and experiments

Virtual instruments are nonintrusive subscribers to exported typed signals across all workspaces, devices, nested blocks and external peers. Use a common acquisition timebase with explicit sample policy. A saved instrument in the project layout folder binds named signals to mathematical expressions for axes and series, and can be evaluated without modifying the graph or advancing simulation time. Include time/logic plots, XY and IQ trajectories, spectrum, transfer and phase, spectrogram and general two-dimensional analysis, correlation/latency measurement, and basic statistics. Preserve raw exact digital values and timestamp semantics in machine-readable output. A mathematical expression must not execute arbitrary host code; independent trusted Python scripts may perform unrestricted offline analysis. GUI and CLI must use the same backend mathematics. Report measurement limitations, absent excitation, aliasing/sampling limits and errors explicitly.

Support scripted timed stimulus, parameter sweeps and automated exact/tolerance comparisons. Do not tie experiments to a specific physical application. More elaborate DSP hardware models (e.g. streaming FFT) and longer trace streaming can be developed independently of analytical FFT instruments.

### 13.3 Language-neutral external process interface

External physical models, processor applications and other components may run as independent processes in any language. Python is a first-class supported client and model implementation language, not an afterthought to C. Provide a small documented versioned transport protocol and standard-library Python helpers; do not require any third-party simulator or framework. A TCP component declares named typed ports and a synchronization clock; it is presented in the same graphical and CLI representation as other components. External processors may issue the same modeled, permission-checked MMIO transactions as built-in tasks and receive timed completions; host pointer dereferences are not virtual bus transactions.

Start with synchronous request/response at explicit virtual-time boundaries: sequence numbers, timestamps, elapsed virtual time, reset handshake and typed values. Output updates stage and commit with other clocked components. Wall-clock delays must not affect virtual time. Bound messages, timeouts and response sizes; invalid or stale responses, disconnections and failed external models must stop with actionable diagnostics. External communication requires explicit trust; use loopback by default and opt in to remote endpoints. A separate persistent control interface may expose signal inspection, set, run/step, reset, register transactions and instrumentation to agents and Python or other clients. Treat external participants as potentially nondeterministic unless they explicitly satisfy the replay contract.

Do not exchange TCP messages for every carrier oscillation unnecessarily. Use synchronization clocks and exchange only observable interface state; remote models may integrate internal dynamics independently. Async streaming, real-time/hardware-in-the-loop pacing, authenticated remote transport, binary bulk buffers and complete distributed snapshot/replay are later capabilities; design the typed API so these can be added without replacing the simulator. Keep the C11/Python-standard-library/browser-only baseline and the goal of lightweight, concise implementation.

## 14. Fixed-point DSP and comparative verification

Represent fixed-point signals as explicitly declared raw bit vectors with width, signedness and binary-point location. Port compatibility includes the numerical format; a reinterpretation of ordinary bits and a change of numeric scaling are distinct operations. Preserve raw bit patterns for bus/register inspection and HDL-style slicing, while exposing decoded values and format metadata to GUI, CLI and instruments. Require a documented rounding and overflow policy at every precision-reducing boundary. Full-width products and aligned sums should retain mathematically necessary intermediate precision before quantization; reject unsupported intermediate bounds rather than silently lose accuracy.

Model common arithmetic, filters and control structures with explicit clock and pipeline stages, including valid/overflow/inexact/domain indicators. Distinguish a registered stage count from extra clock-delay conventions, and distinguish latency from initiation interval. Stateful recurrences specify where their state quantizes, its initialization and saturation/anti-windup behavior. Additional register stages may delay publication without representing a physical critical-path implementation; any hardware synthesis/retiming claim requires separate verification. Progressive library development should include typed arithmetic, FIR/IIR, PI/PID, DDS/NCO, complex operations/CORDIC, CIC and rate changes, streaming FFT, clock/enable/reset/ready interfaces and realistic storage and serial IO. Keep each module small and native where high-rate computation requires it; implementation status documents supported subsets and limits.

Provide independent numerical references for exact digital arithmetic, quantization, clipping, pipeline latency and clock ordering. Allow parallel floating-point and finite-word-length model paths on the same virtual timebase, and support repeatable time-window comparison under parameter sweeps. Return sample count, error bounds/metrics, failures and first failing timestamp in machine-readable results. Instruments should validate declared sample grids and analysis parameters before advancing the simulation, and expose acquisition failures clearly; errors depending on acquired signal contents may only be detected after acquisition. Preserve the original project format and standalone C11/Python/browser baseline.

## 15. Streaming, HDL elaboration and resource-aware architecture

Use typed ready/valid interfaces for elastic data paths, with synchronous optional reset and explicit clock ownership. Coincident edges read old state and commit together. A dual-clock FIFO must model synchronization delay and preserve payload order; its digital abstraction does not claim metastability fidelity. Dual-port storage must define simulated conflicting operations and distinguish those policies from actual hardware guarantees.

Expose arithmetic schedule parameters, storage architecture, throughput limits, latency, numerical formats, and flags through project validation and machine-readable CLI responses. Resource sharing changes the actual schedule: configurable multiplier count, CORDIC iterations per edge, and FFT parallelism must affect modeled execution, not just reported resources. Frame buffering and continuous pipelines are distinct architectures. Validate sample/frame rate constraints against the schedule; stalls may reduce effective throughput. Verify against independent numeric references and exact clock/handshake sequences.

Import portable HDL incrementally: multiple typed ports, signed arithmetic, named internal signals, parameters, continuous logic and clocked nonblocking control flow. Explicitly reject unsupported constructs. HDL, C and Python remain separate source files. Project connections, parameters and graphical positions are JSON; a compiled representation is derived, never the only authored design.

Provide manufacturer-source-linked, revisioned device profiles and custom profiles. Pin all chosen capacities and shape assumptions within a saved project. Model per-instance RAM geometry and DSP operand width, resource-sharing schedules and independent clock domains; report component-level costs, fit and violations. Provide a nonmutating retarget preview. Device-specific estimates are not placement, routing, timing closure or vendor synthesis. Support both GUI and machine-readable CLI workflows through common project and simulator APIs, keeping the standalone implementation lightweight.

## 16. Agent-first operation and readback

Treat the versioned CLI and common project APIs as first-class authoring interfaces. Provide an in-repository, CLI-readable guide to internal layers, operations, typed endpoints, units, errors and readback contracts. Discover block parameter schemas and actual configured port/timing metadata without examining implementation code. Keep source files in their language workspaces; batch graph mutations, validate their final result, make revision checks explicit and publish one saved manifest. Provide nonmutating previews, structured local diagnostics including offered/expected types, and concise mutation results. Report unsupported/elaboration failures explicitly; do not silently cast or wire signals.

Support bounded graph queries, public aliases, consumer and dependency inspection, device resources and clock domains, deterministic graphical layouts, diffs and authored source identities. Keep simulation measurements, comparisons and assertions near the simulator; expose counts, windows, time/error limits, pass/fail and execution diagnostics without requiring raw trace transfer. Preserve bounded trace export and allow reproducible reanalysis. A local shared session should let GUI and CLI act on the same running state, and optionally manage explicitly trusted independent model processes. Keep these facilities dependency-free and separate from native scheduling optimization (§18), checkpoint/replay (§17) and future validated multirate reductions. Distinguish sampled results from continuous guarantees and ensure numerical tests accompany new behavior.


## 17. Reproducible execution and debugging

Save explicit, versioned settled-event state, including native node/storage
state, exact clock event schedules and remainders, numerical held inputs,
noise state, pending modeled processor transactions, queues and interrupt/task
state. Never serialize native pointers as durable state. Imported models must
either assert that all state is in their typed interface or provide explicit
state hooks; arbitrary host process state is not inferred. Record the engine
and authored model identities, clock/solver settings, initial conditions,
seeds and virtual time. Reject incompatible identities and corrupt data.
Checkpoint restore need not be cross-version or cross-platform.

Separately support bounded deterministic replay using recorded effective
external model requests and responses and logged runtime mutating operations,
checking action boundaries and result/state hashes without re-running external
peers. This does not reproduce undisclosed external side effects or constitute
live distributed checkpointing. Use event-boundary conditional breakpoints and
watch history, targeted internal-state queries and exact-digital/tolerance
real trace comparisons. Provide shared CLI/browser/Python readbacks with
termination reason, limits, dropped records and failure location. Keep all
generated run artifacts outside authored sources; do not make instrumentation
silently change the execution model. Explicitly document trusted artifact and
state contracts and retention limits. Maintain independent numerical and
mixed-domain regressions including restored-vs-uninterrupted traces.


## 18. Cycle-preserving mixed-domain performance

Batch all eligible native events between consequential host synchronization
boundaries, including timed bus completions and rising clocks of host
callbacks. Stop before a coincident boundary; complete pending transactions
before sampling and commit the whole edge group according to §5.2. Do not
invent extra time events or skip falling edges, numerical updates or required
observations. Algebraic time-dependent host models can require reference
execution at every settle. Retain an explicit full-settle reference engine.
Report native/host event counts, boundaries, limits and wall time, and test
exact trace/state equivalence including clocks, bus ordering, fault times and
sparse observations.

Provide opt-in profiling of evaluation counts and sampled compute timing by
component and clock-domain grouping, separately from host callback diagnostics;
do not claim precise scheduler time from sampled compute measurements.
Cache C translation units based on source/includes and compiler settings in a
bounded private cache; only immutable engine/generated code may share loaded
handles. Mutable imported model instances must have independent private
state even when their compiled binaries are identical. Bypass the cache on
request and rebuild invalid artifacts. This optimization remains C11/Python
standard-library/browser only; no external simulation framework. Benchmark
both slow-host and comparable-rate mixed systems with reference accuracy and
memory reporting before claiming a speedup. Multirate reductions (§5.4)
remain a separate future objective.


## 19. Bounded-memory virtual acquisition

Stream settled typed samples to a portable, versioned seekable file using
integer virtual timestamps, exact unsigned words and binary64 real values.
Store signal metadata, acquisition policy, project/engine identity, explicit
sample and file budgets, termination reason and integrity checksum. Preserve
the exact event and sample order of ordinary run, including host barriers.
Use bounded write/read chunks; random-access row/time windows, display-only
min/max envelopes, scalar online measurements and CSV exchange must not
require retaining the entire capture. A partial result must be explicitly
marked and must not pass as a complete acquisition. Keep captured/generated
files outside authored graph/source folders. Bound retained MMIO history
independently; dropped records must be reported without changing bus behavior.
Recording/replay and durable streaming acquisition are distinct operations.

Provide shared virtual instruments with explicit normalization and sample
grid: coherent-gain amplitude spectra, window-power-normalized one/two-sided
PSD, averaged transfer/coherence and adjacent-bin group delay, coherent
frequency sweep, IQ reference error, sample-aligned trigger averages,
digital lanes and sampled serial protocol decoders. Require explicit
signed/fixed formats for numerical interpretation. Preflight invalid grids,
framing and work limits when possible; disclose sampling and excitation
limitations rather than infer unseen timing or continuous-time fidelity.
Support independent reference tests for amplitude/power, phase/delay,
trigger and protocol ordering, exact integer round-trip and long-run
bounded-memory verification. Keep plotting and numeric acquisition backend
independent of GUI; agent-facing commands must give compact, precise
readbacks. Preserve the lightweight C11/Python-standard-library/browser
architecture.
