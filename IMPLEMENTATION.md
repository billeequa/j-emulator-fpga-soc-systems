# Implementation status — v0.8.9

Working standalone prototype; [SPEC.md](SPEC.md) remains the longer-term contract.

| Area | Implemented | Next |
|---|---|---|
| Projects | Folder persistence, separate source files, JSON wiring, nested subsystems, shared component editor | Parameterized definitions, migrations |
| Digital execution | Independent rational clocks, staged edges, bit vectors/taps, reset, native/hybrid batching, dirty dependency settling | Scheduler scaling, more timing fidelity |
| Standard IP | RAM/FIFO/ROM, mux, comparators, extension, concat, accumulator, MAC, FIR, NCO, PWM, synchronizer, shift/edge blocks; typed fixed arithmetic, pipelining, FIR/IIR/PI/PID, complex, CORDIC/DDS, CIC, shared FIR/framed FFT, UART/SPI, dual-clock FIFO and RAM | Continuous FFT, biquads, richer protocols |
| CPU / bus | Native C tasks, timed 32-bit MMIO, permissions, sampled interrupt and reset | Field ownership, byte enables, multiple IRQs, eventually ARM execution |
| HDL | Validated two-state Verilog subset; signed expressions, parameters, multiple outputs/internal nets, continuous assignments and clocked nonblocking control flow | Instances, generate and four-state logic |
| Targets | Pinned custom and named Cyclone V SX/Artix-7 profiles; shape-aware RAM/DSP estimates and nonmutating retarget | More devices, physical constraints and timing |
| Environment | Binary64, analytic RF and arbitrary waveforms, noise, IQ arithmetic, real FIR/IIR, sampled delays and converters, Euler/exact scalar/RK4 solvers | Continuous delay, richer RF channels, nonlinear vector/adaptive dynamics |
| Verification | Analytic error/convergence, exact digital/real comparisons, reference fixtures, execution equivalence, experiments, sweeps and windowed comparison metrics; independent rational fixed-point tests | Cross-version replay and independent hardware comparisons |
| Instrumentation | Bounded traces and disk streaming, typed seekable files, PSD/network/IQ/scope/logic/UART/SPI, tone sweeps, scalar online measurements, CSV exchange | Richer GUI, live acquisition controls, protocol expansion |
| Clients | JSON CLI, Python API, browser editor, shared browser/CLI session, TCP control; transactional batches, live IP descriptions, graph queries and scalar measurements | Manual GUI testing, richer runtime interaction |
| External processes | Synchronous named typed TCP ports; separate Python processor with MMIO; managed reviewed Python peer startup/logs/cleanup | Asynchronous and real-time pacing, bulk transfer and replay |

## Verification and performance

- Native execution processes eligible events in C; hybrid execution stops before host rising edges or MMIO completions, processes the whole coincident group, and resumes batching. Algebraic host callbacks remain reference. Compact arrays and dirty settling preserve cycles. No subsystem reduction yet.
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

## v0.8.9 verification, trace provenance, and live version cache-busting

- Merged PR #2 (`tristanmcpherson/fix/verification-and-trace-provenance`):
  - Experiment captures now compare raw digital words exactly by default (omitted tolerances default to `0` for digital words while keeping `1e-9` for real signals), preserve exact 64-bit integer vs. binary64 comparisons, and expose effective tolerances in results (`jem/experiment.py`, `tests/test_experiment_comparisons.py`).
  - Saved-trace analysis (`measure`, `plot`, `compare`, browser & TCP session actions) reports `trace_source` provenance (`match`, `mismatch`, `unknown`, `unpaired`) with differing fields separately from numeric pass/fail results, and surfaces warnings in browser plots and envelope previews (`jem/tracefile.py`, `jem/repro.py`, `jem/cli.py`, `jem/tcp.py`, `jem/webserver.py`, `jem/web/app.js`, `tests/test_trace_sources.py`).
  - Added regression coverage for saving, editing, and removing unreferenced plot definitions under `layouts/` across checkpoint restore and replay (`tests/test_checkpoint_plots.py`), and fixed Icarus Verilog 12 `$finish(0)` output filtering (`tests/test_digital_correctness.py`).
- Hardened web UI version display and asset serving so `index.html`, `/style.css?v=__VERSION__`, `/app.js?v=__VERSION__`, browser tab title, and `/api/project` all derive dynamically from `jem.__version__` with zero hardcoded versions in web assets.

## v0.8.8 browser UI polish, themes, zoom/scrollbars and UTF-8 serving

- Fixed Windows UTF-8 mojibake in `jem/webserver.py` by reading HTML/JSON with explicit `encoding="utf-8"` and serving `/`, `/app.js`, and `/style.css` with explicit `; charset=utf-8` headers, plus replaced the Run glyph with a crisp inline SVG play triangle.
- Added visible horizontal + vertical scrollbars on the schematic canvas via a scaled `#canvasSizer` wrapper, pinned the `− / 100% / + / Fit` zoom controls to the canvas viewport, and added cursor-anchored `Ctrl+Scroll` canvas zooming that does not zoom the surrounding browser page.
- Added a **Preferences** dialog in the top ribbon with 6 selectable color themes (`Midnight Slate`, `Obsidian Dark`, `Nordic Frost`, `Solarized Dark`, `CAD Blueprint`, and `Paper Light`), wire routing style (`Curved` / `Orthogonal`), canvas dot-grid toggle, and `Auto-enable Trust` preference persisted in `localStorage`.
- Grouped the **Blocks** palette into 10 collapsible functional categories alphabetized within each category, and converted the **Signal Explorer** into a compact, filterable, scrollable, alphabetized list beside the waveform canvas (`All` / `None` quick toggles).
- Moved the **Trust code** toggle directly into the top toolbar (enabled by default, configurable in Preferences) and added a live version pill in the top header ribbon (served in both HTML and `/api/project`).

## v0.8.7 browser workspace, file drawer, and editor parity

- Added left-hand **Explorer** sidebar in the web editor (`jem/web/index.html`, `style.css`, `app.js`) with workspace/example project switching, new project creation (`demo` or `blank`), project cloning into `workspace/`, and a project file tree (`project.json`, `src/`, `components/`, `targets/`, `experiments/`, `layouts/`).
- Enforced server- and UI-level **read-only protection** for `examples/*` projects (`READ_ONLY_PROJECT`) with a one-click **Clone to workspace to edit** banner while allowing full inspection, stepping, running, plotting, and debugging.
- Added a side-by-side **Drawer Editor** for viewing, creating, and editing project source/config files with stale-hash/revision conflict protection and live session invalidation feedback.
- Added client-side **Undo / Redo** history stack (up to 50 steps) and keyboard shortcuts (`Ctrl+S`, `Ctrl+Z`, `Ctrl+Y`/`Ctrl+Shift+Z`, `Delete`, `Esc`, `Tab` indent in drawer).
- Added one-click launchers (`start_web.bat`, `start_web.sh`), `--open` and `--root` flags on `jem serve`, and auto-created `workspace/demo` default startup.
- Interactive live-browser visual check still requires a Chrome/DevTools-enabled browser on the host (HTTP/API service tests and CI `node --check jem/web/app.js` pass).

## v0.8.6 hardening and acceptance infrastructure

- Formal SPEC.md §11 acceptance suite covering A01–A13 in `tests/test_acceptance_project.py`, `tests/test_acceptance_core.py`, `tests/test_acceptance_processor.py`, and `tests/test_acceptance_loopback.py`, with explicit remaining blockers tracked for v0.9.0–v0.9.3 rather than overstated compliance.
- Separated **authoring identity** from **executable identity** (`jem/agent_graph.py`, `jem/agent_edit.py`, `jem/repro.py`, `jem/webserver.py`, `jem/web/app.js`). Presentation-only layout saves increment revision without resetting live simulation state or breaking compatible checkpoints/replays; external on-disk source edits invalidate the active session and report `stale_reason` / `invalidated_previous_session`.
- Expanded independent arbitrary-precision digital/Verilog correctness tests across boundary widths `1, 2, 7, 8, 16, 31, 32, 33, 63, 64` (`tests/test_digital_correctness.py`), plus optional dev-only Icarus Verilog cross-check; emitted Verilog boolean subexpressions now explicitly widen to `uint64_t`.
- Completed preflight validation and structured failure taxonomy (`PREFLIGHT_REJECTED` / `rejected`, `EXECUTION_LIMIT` / `limit`, `CALLBACK_ERROR` / `callback_error`, `NUMERIC_ERROR` / `runtime_error`, `ASSERTION_FAILED` / `CONDITION_UNFULFILLED` / `DIAGNOSTIC_FAILED`) across `run`, `step`, `capture`, `sample`, `spectrum`, `plot`, `measure`, `stream`, and `until`.
- Reported full cycle paths for combinational cycles (`jem/graph.py`), normalized POSIX source paths on Windows (`jem/agent_edit.py`, `jem/accuracy.py`), added default `cc`/`gcc`/`clang` toolchain discovery and Windows `CC` path handling (`jem/build.py`), and added GitHub Actions CI (`.github/workflows/ci.yml`).
- Manual interactive visual GUI acceptance remains outstanding.

## v0.8.5 corrections

- Widen Verilog concatenation operands before shifting. Apply synchronous
  reset on each storage port's clock. Keep the final ambiguous SPI sample
  when modes 1 and 3 deselect on that edge.
- Include nested sources in fingerprints, clones and batch staging. Load direct Python
  callbacks from verified source bytes. Reject invalid FFT lengths and
  oversized uniform measurement grids before advancing time.
- Regression cases live in `tests/test_simulation_boundaries.py`.

## v0.8.4 verification

- 129 automated tests and independent numerical accuracy suite passed.
  Exact native/hybrid/reference streamed row/state/event comparison,
  64-bit words, partial/integrity handling, CSV round-trip, row/time seeks,
  streaming scalar measurement, capped MMIO history and shared session.
- One million digital event samples (three probes, 32 MB) captured in ~1.22 s,
  peak RSS ~16.4 MiB, same observed peak as 100,000 samples. Full min/max/RMS
  pass peak ~17.7 MiB; checksum and analytical final time/word matched.
- Independently tested window gain and PSD normalization, broadband H1
  gain/phase/coherence/group delay, signed IQ spectra, EVM, triggered averaging,
  UART/SPI decode and coherent RF tone sweep. No new runtime dependency.
- Shared browser trace controls and instrument series selector; JS/API
  checked, interactive visual testing outstanding. Streaming is synchronous,
  raw trace files distinct from live peer snapshots; measurements observe
  samples only. See [instrument contracts](docs/INSTRUMENTS.md).

## v0.8.3 verification
- 116 automated tests and the independent numerical accuracy suite passed. Browser JavaScript syntax checked; interactive visual verification remains outstanding.

- Hybrid scheduler executes native events between exclusive host barriers
  (clocked C tasks, Python, TCP, bus completions). Exact native/reference trace,
  event and state comparisons including clock-step, fractional clocks,
  coincident writes, callback failure and event/trace budgets.
- Optional exact evaluation counts and sampled native compute timing by
  component/clock-domain group; private, bounded transitive-header-aware C
  binary cache across CLI invocations; distinct mutable library instances.
- 50,000-cycle, median-of-three mixed two-FPGA benchmark: 12.6x untraced and
  7.5x sparse speedup with slow host; 1.22x/1.12x at comparable rates. All
  state/trace hashes match. Whole mixed benchmark RSS ~166 MiB including MMIO
  logs; native benchmark ~70 MiB. Untraced native throughput
  ~36.6M / 2.18M / 0.50M cycles/s for 1 / 64 / 256 counters.
- All 12 mixed controller integration checks passed in both engines, all
  four saved traces identical. Cold/warm CLI build ~0.96 s / 0.037 s.
  See [performance contracts](docs/PERFORMANCE.md); host-specific numbers,
  not physical timing or speed guarantees.

## v0.8.2 verification
- 110 automated tests passed, including restored-vs-uninterrupted traces across storage, DSP, RF, fractional/jittered clocks, native task state, Python/C hooks, offline TCP replay and bounded debugging. Independent numerical suite passed; browser JS syntax checked, visual testing outstanding.

- Native/event-boundary checkpoints restore storage, rational clocks, held
  numerical state, pipeline state, jitter/noise and pending MMIO. Explicit
  C/Python state hooks or reviewed stateless opt-in; live TCP state is rejected.
- Bounded recording/replay compares request/response sequences, action results
  and final state hash. Tested offline after the TCP peer exits. Artifacts pin
  model/engine/host identity; no cross-release portability or hidden state claims.
- Conditional execution, bounded watch history, paged raw storage inspection,
  exact-time trace comparison, manifests, CLI and shared browser debug actions.
  See [contracts and limitations](docs/REPRODUCIBILITY.md).

## v0.8.1 verification

- 101 automated tests pass, including atomic/dry-run/stale-revision edits, staged source rollback, diagnostics, all IP schemas, scalar measurement preflight, exact signed decoding, shared session, peer lifecycle and callback profiling.
- A mixed-system example rebuilt with 84 batched operations and only three CLI invocations (apply, ports, check), versus 85 individual calls; 0.28 s versus 6.12 s on this host, including Python startup, with identical strict resource estimates. Its 12 original end-to-end checks and three new managed-session measurement assertions all pass.
- CLI-readable [agent guide](docs/AGENT_GUIDE.md) describes layers, typed interfaces, commands and response contracts. Browser service and JS syntax checks pass; interactive visual verification remains outstanding.
- Batches validate once and publish one manifest revision; draft diagnostics collect local port issues before authoritative elaboration. Source additions roll back on ordinary error; filesystem-wide crash-atomicity and lock-free concurrent editing are not claimed. Scalar measurements use bounded captured samples; they do not certify between-sample behavior. Host callback profiling is opt-in, not native per-node profiling.

## v0.8 verification

- 94 automated tests cover existing behavior plus independent spectral/impulse references, streaming flow control, resource sharing, fixed-point reset/enable, dual-domain storage, UART/SPI, signed parameterized multi-output HDL and device tiling.
- End-to-end DDS → dual-clock FIFO → FFT example: 36 frames, 576 complex bins compared, zero observed complex error for the selected bin-centered tone at this quantization; exact native/reference traces. This narrowly chosen signal is not a general FFT accuracy bound.
- v0.8 counter benchmark (50,000 cycles, median of three): 33.81M / 1.83M / 0.42M native untraced cycles/s for 1 / 64 / 256 counters; entire benchmark peak RSS 69 MiB. Synthetic workload, host-dependent.
- Browser service and JS syntax checked; new GUI features still need manual visual testing. The framed FFT is not a continuous pipelined FFT; HDL remains a limited two-state subset and target estimates are not synthesis.

## v0.7 baseline

- 79 automated tests cover timing, types, imported code, buses, storage, hierarchy, native/reference equivalence, numerical regression, fixed-point arithmetic and plot grid preflight. The independent rational oracle tests mixed signed/unsigned formats, full-width intermediates, rounding modes, overflow policies and divide-by-zero; clocked FIR/IIR/PI, pipeline flags and fixed-format wiring are tested separately.
- Generic control-loop experiment: 301 samples, maximum plant difference 6.05e-5 and RMS difference 3.08e-5 against an independent Python floating-point loop, with 1e-3 absolute tolerance; no PI overflow. Both the C task and plant models execute; this is simulation verification, not hardware validation.
- v0.7 benchmark (same 50,000-cycle workload, median of three): ~36.5M / 1.84M / 0.38M native untraced cycles/s for 1 / 64 / 256 counters; whole benchmark peak RSS ~68 MiB. Host-dependent, not a performance guarantee.
- Browser service and JavaScript syntax tests pass. Saved FFT acquisition and time-preserving rejection are tested at the service level; visual GUI verification remains outstanding (local browser executable unavailable).
- RF and TCP examples remain general, sampled/analytic models; no full electromagnetic solver, complete HDL, authenticated asynchronous co-simulation, or real ARM execution. See [RF and TCP API](docs/RF_TCP.md) and [fixed-point DSP](docs/FIXED_DSP.md).
