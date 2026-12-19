# Implementation map — v0.2

The project is being built incrementally against [SPEC.md](SPEC.md). An executable slice comes before an unimplemented interface. The following map is intended to orient further development and avoid hard coupling to vendor tools.

| Subsystem | Current source / working seam | Next implementation |
|---|---|---|
| Project and persistence | `jem/project.py`, `project.json`, project-folder source import/clone | Versioned reusable subsystem and board manifests, explicit exported ports, project schema migrations |
| Hardware representation | Typed elaborated node/port graph and topological combinational schedule | General expression IR, hierarchical elaboration, generated netlists |
| Time and native kernel | `jem/kernel.c`, `jem/sim.py` | Rational clock periods, priority event queue, reset/power event scheduling, batched observation |
| HDL | Restricted combinational / clocked imports lowered to native operations | Lexer and AST, parameters, slicing, sequential reset and enable, arbitrary hierarchy; eventual portable HDL export |
| Register I/O | `jem/mmio.py`, `jem/include/jem.h`, memory maps, generated address headers | Byte enables, field definitions, hardware-updated flags, shadow/commit groups, memory regions, interrupt routing |
| Processor | `processor_mmio` block and cooperative task ABI with status, result, private state, wait and halt | More general per-instance state, IRQ dispatch and reset handlers, future instruction backend consuming the same bus |
| FPGA resources | Synthetic per-device logic/register/DSP capacity checks | RAM port and shape constraints, physical pin/clock budgets, IP latency/throughput/cost contracts |
| Physical modeling | Real algebraic and clocked scalar callbacks, ideal converters and Euler integrator | Vector state, RK4 and exact linear propagation, discontinuity handling, sampled and delayed converters |
| Experiments | Python API, CSV trace and ordinary scripts under `experiments/` | Named scenario manifests, assertions/sweeps, seed streams and input event replay |
| Instrumentation | Signal values, scoped traces, time plots and address inspector | Trigger buffers, binary trace format, spectrum/logic viewers, virtual instruments |
| UI | Local Python HTTP service, static browser HTML/CSS/JS; token, revision checks | Reusable component palette, source tree, graphical register map and bus edges, additional GUI/CLI parity |
| Verification | `tests/`, generic example project folders | Add acceptance cases from §11 as their corresponding capabilities land |

## Boundary rules for extension

1. Source files remain native files. JSON describes composition, settings and typed connections. Generated headers and engine artifacts derive from that composition.
2. Keep simulation logic accessible without a browser. Browser and CLI clients share the project API.
3. Unsupported HDL and incompatible types must fail explicitly. A resource estimate must never be presented as physical synthesis evidence.
4. Preserve common virtual time. Clocked logic stages changes simultaneously, bus completions ordered before coincident samples. Any additional event source must join that time system.
5. Add runnable examples and regression tests when implementing a new subsystem. Existing generic examples are not special component types.
6. Never load external native programs merely to read or validate project metadata. Simulation must require explicit trust for source imports.

## Remaining design decisions

- Hierarchical block manifest and how generated subsystem parameters persist through GUI edits.
- A broader Verilog AST and which nodes can produce portable synthesizable HDL.
- Register bank field ownership and processor interrupt dispatch.
- State serialization capability for native and Python callbacks, before implementing complete snapshots.
- Efficient observation of fast digital logic without a Python callback or trace allocation for every clock edge.

The initial software is a usable foundation. It does not yet implement the complete R1 contract in SPEC.md.
