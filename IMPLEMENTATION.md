# Implementation status — v0.3

Working standalone prototype; [SPEC.md](SPEC.md) remains the longer-term contract.

| Area | Implemented | Next |
|---|---|---|
| Projects | Folder persistence, native sources, clone, JSON wiring, nested subsystem definitions | Parameters, visual subsystem authoring, migrations |
| Digital execution | Native C kernel, independent clocks, typed signals, staged edges, reset/enable blocks | Boot/reset sequences, more IP, faster scheduler |
| Memory | Synchronous RAM, FIFO with full/empty/level, capacity accounting | Dual-clock FIFO, additional RAM modes, streaming interfaces |
| CPU / bus | Host C task ABI, timed 32-bit MMIO, permissions, one sampled interrupt per task | Multiple interrupt lines, field ownership, byte enables, eventually ARM execution |
| HDL | Small native Verilog subset, combinational and clocked | Expression AST, arbitrary ports, larger synthesizable subset |
| FPGA targets | Per-device synthetic logic, register, DSP, RAM-bit limits | Actual device manifests, I/O budgets and latency models |
| Environment | Real scalars, C/Python models, ideal converters, Euler integrator | Vector state, additional ODE solvers and delays |
| Instrumentation | Event traces, CSV, bounded trigger capture, uniform sampling, FFT, register inspector | Multi-trigger logic, GUI instruments, scenario replay |
| Interface | CLI/Python APIs, local browser graph editor, source editor, subsystem pins | Full GUI workflow parity and testing |

## Design boundaries

- JSON is the source of connectivity, not executable code. Native source files stay separate.
- All components share integer-picosecond virtual time. Clocked outputs commit together; due bus writes precede coincident sampling.
- Unsupported HDL and incompatible ports fail explicitly. Resource estimates are not device fit or timing guarantees.
- No vendor-specific runtime, third-party packages, external emulator, or mandatory GUI.
- Executable source requires explicit trust. Keep extensions small and tested.

Verification: automated regression suite covers timing, typing, adapters, MMIO, hierarchy, storage, interrupt and instrumentation behavior. Browser service and JavaScript syntax are tested; visual browser interaction still needs manual verification.
