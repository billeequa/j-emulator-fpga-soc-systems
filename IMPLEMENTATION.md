# Implementation status — v0.4

Working standalone prototype; [SPEC.md](SPEC.md) remains the longer-term contract.

| Area | Implemented | Next |
|---|---|---|
| Projects | Folder persistence, native files, JSON wiring, nested subsystems, grouping and component-diagram editing | Parameterized reusable definitions, migrations |
| Digital execution | Independent clocks, staged edges, typed bit vectors, bus taps and packed input ranges, reset sequencing | More timing fidelity and efficient queues |
| Standard IP | RAM/FIFO/ROM, mux, comparators, extension, concat, accumulator, MAC, FIR, NCO phase accumulator, PWM, synchronizer, shift/edge blocks | Dual-clock FIFO, streaming/DMA, additional DSP cores |
| CPU / bus | Native C task ABI, timed 32-bit MMIO, permissions, sampled interrupt and reset | Field ownership, byte enables, multiple IRQs, eventually ARM execution |
| HDL | Validated unsigned expression AST, named mixed-width inputs and one named output, rising-edge assignments | Multiple outputs, parameters, internal nets, module instantiation, signed/four-state logic |
| Targets | Pinned project-local resource manifests; logic/register/DSP/RAM/pin/clock limits | Manufacturer-specific verified profiles, detailed pin/clock constraints |
| Environment | Real scalars, callbacks, converters, Euler, exact held-input linear solver, scalar RK4, coupled linear state-space RK4 | General nonlinear vector dynamics, delay and adaptive integrators |
| Instrumentation | Event traces, CSV, trigger, uniform sampling, FFT, register inspector | Replay, richer GUI instruments |
| Clients | CLI/Python APIs, local browser graph and component editor | Manual GUI testing and additional parity |

## Engineering boundaries

- Lightweight, well built, concise: add each feature in its appropriate layer. Preserve working architecture.
- JSON is connectivity and configuration, not executable code. Native source files remain separate.
- Common virtual time, integer picoseconds; coincident rising edges sample old register outputs and commit together.
- Unsupported HDL and incompatible ports fail explicitly. Estimates are not placement, routing or timing results.
- No vendor-specific runtime, extra package dependencies, external emulator or mandatory GUI.
- Imported executable source requires explicit trust.

Verification: 38 automated tests cover legacy timing, types, callbacks, buses, storage, hierarchy and the new features. Browser service and JavaScript syntax are tested; visual interaction still needs manual verification.
