# Implementation status — v0.6

Working standalone prototype; [SPEC.md](SPEC.md) remains the longer-term contract.

| Area | Implemented | Next |
|---|---|---|
| Projects | Folder persistence, separate source files, JSON wiring, nested subsystems, shared component editor | Parameterized definitions, migrations |
| Digital execution | Independent rational clocks, staged edges, bit vectors/taps, reset, native batching, dirty dependency settling | Scheduler scaling, more timing fidelity |
| Standard IP | RAM/FIFO/ROM, mux, comparators, extension, concat, accumulator, MAC, FIR, NCO, PWM, synchronizer, shift/edge blocks | Dual-clock FIFO, streaming/DMA, additional DSP |
| CPU / bus | Native C tasks, timed 32-bit MMIO, permissions, sampled interrupt and reset | Field ownership, byte enables, multiple IRQs, eventually ARM execution |
| HDL | Validated unsigned expression AST; named mixed-width inputs, one output, rising-edge assignments | Multiple outputs, internal nets, parameters, signed/four-state logic |
| Targets | Pinned project-local resource manifests and capacity limits | Verified specific-device profiles and detailed constraints |
| Environment | Binary64, analytic RF and arbitrary waveforms, noise, IQ arithmetic, real FIR/IIR, sampled delays and converters, Euler/exact scalar/RK4 solvers | Continuous delay, richer RF channels, nonlinear vector/adaptive dynamics |
| Verification | Analytic error/convergence, exact digital/real comparisons, reference fixtures, execution equivalence, experiments and sweeps | Full replay manifests, sweeps, independent hardware comparisons |
| Instrumentation | Bounded traces, FFT, mathematical XY/time/FFT/transfer/spectrogram/latency instruments and saved layouts | Streaming capture, replay, richer GUI |
| Clients | JSON CLI, Python API, browser editor, mathematical plot panel, persistent loopback TCP control | Manual GUI testing and parity |
| External processes | Synchronous named typed TCP ports; separate Python processor with MMIO; versioned framed protocol | Asynchronous and real-time pacing, bulk transfer and replay |

## Verification and performance

- Native execution processes every eligible modeled event inside C; imported Python and timed processor MMIO use host-coordinated reference execution. Compact arrays and dirty settling replace unnecessary per-event work. No subsystem reduction yet.
- Rational clocks carry fractional remainders; timing quantization stays below 1 ps. Numerical solvers now integrate the actual interval with previously sampled, held inputs (a deliberate change from the previous completing-edge convention).
- Independent reference tests measure absolute/RMS/relative errors and observed orders. The runtime rejects nonfinite results even in untraced batches. Fixed-step solvers remain modeler-controlled.
- v0.5 baseline example benchmark (Linux x86-64, Python 3.12, 50,000 cycles, median of three): untraced native throughput ~37M / 2.15M / 0.50M modeled cycles/s for 1 / 64 / 256 counters, versus ~0.19M / 0.17M / 0.13M with reference execution. With one event-probe: ~1.12M / 0.68M / 0.34M. One Python callback: ~0.15M cycles/s. Peak RSS across the entire benchmark, including traced cases: ~68 MiB. These are small synthetic workloads, not hardware guarantees; short-run timings vary.
- v0.6 regression benchmark passed on the same host: ~29M / 1.69M / 0.41M native untraced cycles/s for 1 / 64 / 256 counters; host variability and added clock handling may affect small benchmarks. Whole benchmark peak RSS ~68 MiB.
- Analytic suite: exact relaxation max error ~7e-16; observed Euler order 1.01–1.04, RK4 order 4.02–4.07; oscillator max component error ~8e-10 over 10 s at 10 ms steps. Run `python3 -m jem benchmark` and `python3 -m jem accuracy` to reproduce; see the [API notes](docs/API.md) for limitations and reference format.

## Engineering boundaries

- Lightweight, well built and concise: place each feature in its appropriate layer; preserve working architecture. C11, Python standard library and optional local browser only.
- JSON is connectivity/configuration, not executable code; native source files remain separate. Imported executable source requires explicit trust.
- Shared integer-picosecond event time; coincident rising edges sample old register outputs and commit together.
- Unsupported HDL and incompatible ports fail explicitly. Resource estimates are not placement, routing or timing results.
- Deferred: multirate/compiled subsystem reductions, full ARM instruction emulation, general HDL and adaptive continuous solvers.

Verification: 68 automated tests cover timing, types, imported code, buses, storage, hierarchy, native/reference equivalence, numerical regression and bounds. Browser service and JavaScript syntax are tested; visual interaction still needs manual verification. RF and TCP examples were executed end to end. The RF source is analytic/on-demand, not a full electromagnetic solver. Delay and converter models are sampled. I/Q is paired-real, and the synchronous TCP protocol is a trusted-loopback interface, not a general network service. Streaming hardware FFT IP, adaptive continuous models, authenticated remote control and asynchronous co-simulation remain future work. See [RF and TCP API](docs/RF_TCP.md).
