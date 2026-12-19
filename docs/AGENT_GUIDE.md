# J-Emulator agent guide (v0.8.9)

This is the entry point for CLI agents developing a saved project. Run `python -m jem agent-guide --text` for this document; `python -m jem agent-guide --commands` adds live CLI usage and flags in JSON. `python -m jem --version` identifies the installed release. No proprietary simulators or third-party packages are needed.

## Architecture and invariants

| Layer | Responsibility |
|---|---|
| `project.json` | Versioned canonical graph: devices, nodes, typed connections, MMIO maps, parameters and graphical positions. `revision` increments on saved edits. |
| `src/fpga/*.v` | Validated, explicitly limited two-state Verilog subset; compiled into native expressions. |
| `src/processor/*.c,*.py` | Modeled timed processor tasks and independent TCP software. Actual ARM instruction execution is not yet implemented. |
| `src/environment/*.py,*.c` | Environment models, independent TCP peers, ordinary user-authored code. |
| `components/*.json`, `targets/*.json` | Reusable subsystem definitions and pinned device resource assumptions. |
| `experiments/*.json,*.py`, `layouts/*.json` | Reproducible experiments, measurements and mathematical instruments. `experiments/services.json` optionally describes managed peer processes. |
| `runs/` | Generated capture and service logs; not authored source. |
| `jem/project.py`, `graph.py`, `hierarchy.py`, `wiring.py` | Shared project API and final authoritative graph elaboration, flattening and validation. |
| `jem/ip.py`, `metadata.py`, `fixed.py`, `stream.py`, `rf.py` | IP configuration, discoverable parameter descriptions and typed port/timing metadata. |
| `jem/kernel.c`, native C modules, `sim.py`, `execution.py`, `build.py` | Deterministic event kernel, native/hybrid execution, C/Python callbacks, bounded observations and content-addressed C builds. |
| `jem/tracefile.py`, `online.py`, `analysis.py`, `spectral.py`, `protocol.py` | Typed disk acquisition, bounded-window reads, streaming metrics, virtual instruments. |
| `jem/repro.py`, `checkpoint.c`, `debug.py` | Checkpoint/replay contracts, run manifests and bounded debugger. |
| `jem/agent_edit.py`, `agent_graph.py`, `measurement.py` | Transactional project editing, targeted graph queries, diagnostics and sampled verification. |
| `jem/cli.py`, `webserver.py`, `session.py`, `tcp.py` | CLI, browser and external control interfaces; same project/kernel functions. |

Never infer physical hardware timing or fit from resource budgets. Clocks have exact rational periods and integer-picosecond event timestamps. Coincident rising edges sample old state and commit together. Bit vectors are raw unsigned words unless explicitly decoded; fixed-point ports carry a separate signed/unsigned Q format. HDL signed outputs still appear as raw words in traces. No implicit type cast, clock-domain crossing, truncation or numerical scaling is permitted in wiring. `config.ack` may be a public alias of a flattened signal called `config`; use public names for probes and query elaboration for actual MMIO mappings. All sources must remain separate ordinary language files.

Source import, executable models and TCP peers require explicit trust when executed; validation never executes imported source. The local session is not an Internet-facing service. Use `--trust` only with reviewed code and peer manifests.

## Output contract

Normal CLI responses are one versioned JSON object, not human-oriented logs.

| Situation | Exit | Response |
|---|---:|---|
| Success | 0 | `{"schema":1,"ok":true,"result":{...}}` |
| Verification/measurement fails, wait unfulfilled, or diagnostic/dry-run rejects | 1 | `ok:false`, `code` (`ASSERTION_FAILED`, `CONDITION_UNFULFILLED`, or `DIAGNOSTIC_FAILED`), `category`, and structured `result` |
| Invalid request, preflight rejection, execution limit, callback/numeric error, or I/O error | 2 | `{"schema":1,"ok":false,"error":"...","code":"...","category":"..."}`; `diagnostics`/`execution` when available |
| Long-running server | — | Readiness line on stdout; use its local API until stopped |

Argparse syntax errors use its standard usage message and exit 2. Do not assume a failed response means virtual time stayed unchanged: invalid preflight should not advance time, but event limits and runtime failures can leave a partially advanced simulation. Inspect `execution.end_time_ps` where available. A successful transport response from a session can contain a failed engineering measurement (`result.passed:false`); evaluate both. Browser JSON converts integers beyond JavaScript's exact integer range to decimal strings; CLI session calls retain lossless JSON integers. Explicit raw integers/literal strings are appropriate for wide registers.

For older single-operation mutations, full project document is returned for compatibility. Use global `--compact` before the subcommand to get name, node/connection counts and revision; use batch `apply` for concise diffs. `run --no-trace` avoids acquiring traces; `--compact run` omits final state and samples from the returned JSON but still acquires requested traces unless no-trace is also set.

## Preferred authoring workflow

1. `new` or `clone`; choose target with `catalog` / `retarget --dry-run`.
2. `describe KIND` for parameter schema and actual interface; `ports PROJECT` for instance-specific ports.
3. Save native HDL/C/Python as separate files; submit `apply` operations with sources, parameters, connections and MMIO mappings.
4. `diagnose PROJECT` for multiple local errors; `check PROJECT --policy strict` for authoritative resource and timing validation.
5. `inspect`, `signals`, `trace-path` and `suggest` to discover/query exact endpoints.
6. `run`, `measure`, `verify` or `experiment`; use persistent session for repeated configuration, plotting, register transactions and targeted readbacks.
7. Save measurement definitions, references and chosen capture artifacts; use `diff` to compare project variants.

### Atomic batch

```json
{
  "schema": 1,
  "expected_revision": 0,
  "operations": [
    {"op":"add","kind":"clock","id":"clk","params":{"period":"10ns"}},
    {"op":"add","kind":"counter","id":"count","params":{"width":"[15..0]"}},
    {"op":"connect","from":"clk.out","to":"count.clk"},
    {"op":"layout"}
  ]
}
```

```sh
python -m jem apply demo operations.json --create small --dry-run --policy strict
python -m jem apply demo operations.json --create small --policy strict
```

Readback: `applied`, `dry_run`, operation count, `revision_before/after`, `changes.nodes.added/removed/changed/changes`, connection additions/removals, device/bus changes, `files_added`, `validation.valid/diagnostics/resources/limits`. `--full` includes the project document. File sources are relative to the operations file; absolute explicit source paths also work. In a session they are relative to the project folder. `expected_revision` is optional, but use it to reject stale edits. Standard batch validation is final elaboration (project policy unless overridden); `--draft` explicitly allows incomplete graphs. Dry-run never publishes. Failure includes operation index for an operation error or validation diagnostics for final graph errors. File-producing operations stage new source files and never overwrite existing source. Config-only batches mutate a private in-memory graph. Final manifest replacement is atomic; added-file publishing is rolled back on ordinary error, not a crash-safe multi-file filesystem transaction. Simultaneous independent file writers are not locked.

Accepted operations:
- `add {kind,id,params}`, `edit {id,params}`, `import {kind,id,source,params}`, `attach {source,destination}` (new file in authored directory);
- `remove {id}`, `connect {from,to}`, `disconnect {to}`;
- `device {id,profile}`, `retarget {id,profile}`, `bus {id,latency}`, `map {bus,address,node,access}`, `group {id,members}`, `layout`.

`connect PROJECT FROM TO --dry-run` gives `compatible` plus offered/expected port specs or diagnostic; ordinary CLI connect checks local types/width/format/driver overlap immediately. `--draft` bypasses that check. CDC and combinational-cycle checks require final elaboration; `suggest` only suggests exact type/width/format matches, not guaranteed safe wires. Use explicit synchronizers/storage or a reviewed asynchronous interface.

## Discovery and inspection readbacks

| Command | Result fields and use |
|---|---|
| `catalog [--kind KIND] [--workspace fpga]` | All block names, ports, workspaces, target catalogs; targeted kind returns description. |
| `describe KIND [--param KEY=VALUE] [--project PROJECT]` | `parameter_schema`, `example_params`, `instance_params`, `interface` (ports, widths, types, optional inputs, fixed formats, available timing metadata), notes and `interface_error` if source/params missing. Descriptions are discovery aids; validators govern dependent constraints. |
| `ports PROJECT` | Map of authored node IDs to inferred interfaces, including dynamic HDL/subsystem pins. Incomplete invalid blocks may be omitted; use diagnose. |
| `inspect PROJECT [NODE_OR_SIGNAL]` | Project overview or node parameters/interface, connections, detailed flattened signals/consumers and resource estimates. |
| `signals PROJECT --filter 'loop*' --limit 30 --offset 0` | Paginated `total`, signal IDs, public aliases, type, signedness, width, fixed format, clock domains, consumer counts. `--internal` includes generated wiring nodes. Requires valid graph. |
| `trace-path PROJECT SIGNAL --direction upstream --depth 8 --limit 100` | Bounded dependency graph, `nodes`, directed `edges` with destination pin, `truncated`. Stateful feedback is allowed. |
| `suggest PROJECT INPUT` | Candidate exact-type outputs, total count; no implicit CDC or wiring changes. |
| `diagnose PROJECT [--policy strict]` | `valid`, structured `diagnostics[{code,message,severity,...}]`, total/omitted count, resources and limits if valid. Local draft issues plus authoritative elaboration error. |
| `check PROJECT`, `resources PROJECT` | Detailed clocks, solver choices, model limits, component/device resource allocations, fixed and stream schedules, aliases, warnings. |
| `fingerprint PROJECT` | Authoring (`authoring_identity`, `project_sha256`, `authored_files`) and executable (`executable_identity`, `executable_sha256`, `executable_files`) SHA-256 digests; layout-only edits leave `executable_identity` unchanged. |
| `diff PROJECT OTHER [--sources]` | Node additions/removals and parameter/position field differences, wiring additions/removals, changed buses/devices; optional authored file hashes. |
| `layout PROJECT --dry-run` | Proposed deterministic workspace layout. Omit dry run to save; placement is schematic only. |

## Remaining project and execution commands

| Commands | Readback summary |
|---|---|
| `new`, `clone`, `add`, `edit`, `import`, `remove`, `disconnect`, `group`, `device`, `bus`, `map` | Saved project data and revision (or compact counts). |
| `retarget --dry-run` | Before/after target, fit, conflicts and report; no saved mutation. |
| `header` | Generated C register header path. |
| `registers`, `transact` | Address, access, width, current value, timestamp and timed transaction status/log; transaction status 0 is successful. |
| `run --duration 10us --probe X --sample-period 100ns` | Final state, sample count, time-indexed trace and execution report. `--clock CLK --edges N` steps clock edges instead. `--csv FILE` saves traces; `--no-trace` avoids allocation; `--profile-callbacks` reports host callback time/calls; `--profile-native` adds exact evaluation counts and sampled compute timings by node/domain. |
| `capture`, `spectrum`, `plot` | Trigger capture, spectral bins, mathematical instrument plots/measurements. Saved definitions allow later reanalysis from `--trace-file`. |
| `verify PROJECT REFERENCE` | Passed comparisons, failures, observed values, metrics, project/reference/direct-source identities. |
| `experiment PROJECT DEFINITION` | Sweep cases, timed checks and comparison metrics. Capture comparisons default to exact digital equality. Set `atol` or `rtol` explicitly to allow deviations. |
| `accuracy`, `benchmark`, `benchmark-mixed` | Independent analytic convergence tests, correctness, synthetic throughput and memory measurements. |

Execution report: `engine`, `requested_engine`, `fallback_reasons` (may
describe hybrid synchronization), start/end virtual time, events,
native_events, host_events, native_batches, host_boundaries, samples,
wall_seconds, termination and budgets. `--engine auto` chooses native,
hybrid or reference. Hybrid processes native cycles between exclusive host
barriers; algebraic host callbacks remain reference. Explicit native/hybrid
reject ineligible graphs. Session and TCP run/step accept engine and
profile_native; duration runs also accept profile_callbacks. Build readback
includes per-library cache outcome and build timing; see [PERFORMANCE.md](PERFORMANCE.md).
Profile native timing is sampled compute time, not total elapsed time.
Maximum events/samples remain intentional safety limits.

### Measurements without trace payloads

```json
{
  "schema":1,
  "duration":"2us",
  "sample_period":"10ns",
  "bindings":{"y":"plant","r":"reference"},
  "measurements":[
    {"id":"tracking","metric":"rms_error","expression":"y","reference":"r","maximum":0.01,"window":{"start":"1us"}},
    {"id":"peak","metric":"maximum","expression":"abs(y)","maximum":1.1}
  ]
}
```

`python -m jem measure PROJECT measurements.json --trust` acquires one bounded trace, returns only scalar results; `--save-trace FILE` makes the capture available; `--trace-file FILE` reuses one. `bindings` reference probe names; safe mathematical expressions use those bindings and relative `time` in seconds or absolute `time_ps`. For raw signed/fixed data, set `"decode":{"y":{"width":16,"fraction":14,"signed":true}}` (explicit; no guessing). Metrics: minimum, maximum, mean, rms, final, peak_to_peak, rms_error, max_abs_error, overshoot (target/reference, direction), settling_time_ps (target/reference, tolerance), latency_ps (reference expression, threshold), first_violation_ps (lower/upper), fraction_nonzero. Windows are relative to the capture origin. Optional `minimum`/`maximum` assert scalar bounds. First violation passes when no violation occurs; unobserved latency or unachieved settling is null and fails. Readback: `passed`, sample count, origin/end times, maximum sample interval, list of IDs, metrics, scalar values, limits, window and pass/fail. These are sampled estimates, not proof of between-sample behavior.

## Shared session and external programs

```sh
python -m jem session PROJECT --port 8765 --trust
python -m jem call inspect --port 8765
python -m jem call run --port 8765 --args '{"duration":"1us","probes":["count"],"sample_period":"10ns","compact":true}'
python -m jem call peek --port 8765 --args '{"signals":["count"]}'
```

Open http://127.0.0.1:8765 (or pass `--open`) to operate the same simulation. Session actions: `state` (compact optional), `peek`, `set` (id/value), `run`, `step`, `registers`, `transact`, `measure` (definition, last_capture optional), `plot_run`, `plot_analyze`, `reset`, `block`, `inspect`, `signals`, `trace_path`, `diagnose`, `suggest`, `connection`, `apply`, `project_list`, `project_switch`, `project_new`, `project_clone`, `file_list`, `file_read`, `file_write`, `file_create`, and bounded sequential `batch` (`{"actions":[{"action":"peek","args":{"signals":["count"]}}]}`). Projects under `examples/` are read-only via the web/session API (`READ_ONLY_PROJECT`); clone into `workspace/` to edit. Batch session runs are sequential, not reversible; a failed later action does not undo earlier time advancement. Presentation-only layout saves increment revision without resetting an identical running simulation; executable graph or external on-disk source edits invalidate the session and report `stale_reason` / `invalidated_previous_session`. Browser refresh obtains the updated saved graph; a CLI agent should not overwrite a stale GUI revision. For a headless existing JSON-lines endpoint use `serve-tcp` and `jem.tcp.ControlClient` (independent simulator, limited frame sizes); it also supports compact run, measure, block and signal search.

Optional `experiments/services.json` lists explicitly trusted independent Python programs:

```json
{"schema":1,"services":[{"id":"plant","source":"src/environment/model.py","args":["--port","8766"],"ready":"Model ready","timeout_seconds":10}]}
```

The managed session launches them as ordinary Python processes without a shell, waits for the declared stdout readiness marker, saves logs under `runs/services/`, and stops the child processes when it exits. No additional package or agent framework. Review scripts, paths and ports before using --trust. Do not start a second simulator against the same single-session peer. Readiness markers are not a health-monitoring or hard real-time guarantee.

## Reproducibility and debugging

See [REPRODUCIBILITY.md](REPRODUCIBILITY.md) for detailed artifact/API contracts.
`run --checkpoint-out FILE` saves settled native/model/bus state;
`run --restore FILE` continues from its time. Imported models require explicit
stateless opt-in or state hooks; live TCP checkpoint is unsupported.
`run --record FILE` captures effective model exchanges and successful actions;
`replay PROJECT FILE --trust` checks request/result and final state hashes
without running external model code or peers. Recording must start at zero.
`run --manifest FILE` saves pinned identity, timing and final state digest.
Artifacts are trusted and same-build/host only; recording and checkpoint modes
are separate. Files are bounded and integrity checked.
Unreferenced plot JSON under `layouts/` can change without invalidating a
checkpoint or recording. Model inputs in that directory remain pinned.

| Command | Readback |
|---|---|
| `until PROJECT '{"signal":"count","op":"eq","value":3}' --duration 100ns --watch clk` | matched, termination, time_ps, value, bounded change history, dropped count, execution. Timeout exits 1. |
| `state-inspect PROJECT SIGNAL --offset 0 --limit 32` | time, value/raw, next event, paged internal storage + task state. Optionally --restore or --duration. |
| `compare-traces PROJECT A.json B.json` | passed, comparisons, failures, real error metrics; exact digital and time grid. |

Session actions `until`, `state_inspect`, `history` (limit/offset/issuer/bus),
`record_start` (reset=true to replace), `record_save`, `checkpoint_save`,
`checkpoint_restore` and `run_manifest` use common APIs. Named files live
under runs/. Browser debug panel uses the same actions. Restore swaps a fresh
instance into the session only on success.

## Streaming and advanced instruments

See [INSTRUMENTS.md](INSTRUMENTS.md) for typed binary format, all instrument
definitions, numeric conventions and session contracts.

| Command | Readback |
|---|---|
| `stream PROJECT FILE --duration 5ms --probe count --max-events 1000001` | File, byte/sample count, complete, sample/executed end times, SHA-256, execution report, history_dropped. Optional sample-period/max-samples/max-bytes/history-limit/restore/overwrite. |
| `trace-info FILE --verify` | Typed header, capture footer, checksum verified. |
| `trace-page FILE --offset 100 --count 32` | Exact selected rows, count, total, remaining. |
| `trace-preview FILE --signal count --bins 512` | Bounded row-bin min/max values and timestamps (not an FFT grid). |
| `trace-export FILE DATA.csv`, `trace-import DATA.csv FILE '{"count":8}'` | Exact digital/real CSV conversion and count, explicit integer widths or "real". |
| `trace-measure FILE DEFINITION` | Full-window streaming scalar assertion results; no waveform payload. |
| `trace-compare EXPECTED OBSERVED` | Equal-grid exact digital/real-tolerance metrics and first failures. |

Use row offset/count or absolute inclusive --start/--end; choose signal
columns explicitly to minimize readbacks. Partial files are rejected unless
--allow-partial. `plot PROJECT DEFINITION --trace-file FILE --offset ... --count ...`
uses a bounded **exact** window; `measure --trace-file FILE` uses the one-pass
reader. Existing JSON captures remain supported. Trace session actions
`stream`, `trace_list`, `trace_info`, `trace_page`, `trace_preview`,
`trace_plot`, `trace_measure` share common APIs; simple names resolve into
runs/traces/. Standalone CLI for very long synchronous acquisitions.

Check `result.trace_source.status` separately from numeric `passed` when
analyzing a saved capture. Cross-project analysis is allowed. A `mismatch`
includes a warning and the differing fields. Raw JSON and imported CSV report
`unknown`. See [source checks](INSTRUMENTS.md#check-which-project-produced-the-samples).

New plot modes: psd (Welch), network (H1/coherence/phase/group delay), tone
(coherent-bin response), iq (EVM with explicit reference), scope (triggered
averages and min/max envelope), logic (raw bit lanes), uart and spi
(sampled decoders). Spectrum has coherent-gain-normalized window options;
signed/fixed decode explicitly supported. `experiment` can sweep a tone's
frequency_parameter with capture.settle and capture.instrument, or add
capture.measure scalar assertions. All quantities are sampled, not
unobserved physical behavior.

## Boundaries

v0.8.6 hardens correctness, identity separation, preflight diagnostics, acceptance-test coverage (A01–A13), and release CI, not supported HDL or physical models. Full ARM emulation, declarative register banks/multi-IRQ/board startup (v0.9.0), hierarchical HDL elaboration (v0.9.1), parameterized generated hierarchy (v0.9.2), compiled multirate reductions, general live distributed checkpoints, unbounded or asynchronous capture, placement/routing remain future work. Python remains the scripting language; there is no extra agent runtime. Keep numerical verification, resource estimates, and physical validation distinct.
