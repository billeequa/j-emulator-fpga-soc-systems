# Reproducibility and debugging (v0.8.6)

A checkpoint and a recording are distinct. A checkpoint stores an event-boundary
state for continuing the same model; a recording stores effective external
callback exchanges and public operations for replaying from initialization.
Both are local, trusted run artifacts, not authored wiring. Save under runs/.

```sh
python -m jem --compact run examples/storage --duration 53ns --no-trace --checkpoint-out state.json --manifest run.json
python -m jem --compact run examples/storage --restore state.json --duration 100ns --no-trace
python -m jem --compact run examples/mmio --trust --duration 150ns --record record.json
python -m jem replay examples/mmio record.json --trust
python -m jem until examples/digital '{"signal":"count","op":"eq","value":5}' --duration 100ns --watch transform
python -m jem state-inspect examples/storage memory --duration 30ns --limit 16
```

Use distinct file paths for the manifest, checkpoint and record. Artifacts use
schema 1, kind, payload, and an SHA-256 corruption check; file replacement is
atomic. They are limited to 64 MiB; checkpoint arrays contain explicit native
words, not raw pointers or a pickle. Engine version and source hashes, project executable identity (connectivity,
parameters, devices, buses, and executable/referenced files including nested
subsystem definitions), policy, host OS/architecture/Python/byte order and
resolved compiler command/version identity are pinned for restore and replay
compatibility. Authoring metadata (positions, revision, display settings, and
non-referenced layouts/experiments) is still recorded in run identities and
manifests for traceability, while presentation-only layout saves do not
invalidate a running simulation or an otherwise identical checkpoint/replay.
Direct Python callbacks execute the source bytes checked against the recorded
hash. Any executable identity mismatch is rejected.

For example, run to 100 ns, save a new plot in `layouts/`, then save a
checkpoint. Stepping to 110 ns and restoring returns to 100 ns with the new
plot still on disk. Editing or removing the plot changes the authoring
inventory only. A JSON file in the same folder that a subsystem references
as an input still counts toward executable identity.

This is deliberately same-build/host replay, not a portable archival format.
Compiler identity is not a cryptographic identity of every toolchain binary;
untracked dependencies and external programs are not captured. Manifests
include configured initial conditions, explicit seed parameters, actual clock
and solver settings, command settings, transaction counts, build-cache report and final state hash.
Default seeds remain part of the pinned engine and node identity.

## Checkpoint contract

Save only at a settled event boundary in a normal non-recording instance.
Native state includes values, internal words, memory pointers/indices (indices
only), filter and numerical state, noise/jitter counts and rational clock
remainders, pending processor operations and MMIO queues/logs. Restore
validates identity and shape. Checkpoints retain virtual time, not wall time.
History and previous trace captures are not part of the simulation state.

Imported models must either declare `"checkpoint":"stateless"` in their block
parameters (a reviewed assertion that all consequential state is supplied via
the callback interface) or explicitly serialize hidden state:

- Python: `save_state() -> JSON-compatible object` and `load_state(object)`.
- C: export `jem_state_size()`, `jem_save_state(void *, size_t)`,
  `jem_load_state(const void *, size_t)`; return zero on success; max 1 MiB.
  See `jem/include/jem.h`. Serialize values, not host pointers.
- Live TCP peers have no general checkpoint contract. Reject them and use recorded
  response replay instead.

State hooks execute reviewed model code. Session restoration builds a fresh
instance and swaps it in only after successful restore; direct Python restore
can partially change a model if a user hook fails. Do not load untrusted
checkpoint/record files; checksums are not signatures, and internal state words
are not a hardened untrusted-input format.

## Recording and replay

Activate recording before initialization. Each successful run, step, set, timed
transact, until or capture operation is recorded with its end time, result
hash (excluding host timing) and callback count. Effective C, Python and TCP
callback requests and responses are retained, including initial algebraic
evaluations. Replay matches requests exactly, substitutes recorded responses
without importing/running those models or connecting to peers, checks each
result hash and final native/task/bus state hash. The original explicit trust
requirement remains. This reproduces the simulator's observations, not external
side effects or arbitrary model internals. It is not distributed live restore.
Recording is opt-in, bounded to 200,000 records and 32 MiB of transcript
content; a failed action invalidates the recording. It is meant for targeted
debugging, not massive streaming waveforms. Replay currently requires the same
release and engine identity.

The browser and CLI session have the same backend actions:

```sh
python -m jem call record_start --args '{"reset":true}'
python -m jem call run --args '{"duration":"10us","no_trace":true,"compact":true}'
python -m jem call record_save --args '{"name":"trial"}'
python -m jem call checkpoint_save --args '{"name":"state"}'
python -m jem call checkpoint_restore --args '{"name":"state"}'
python -m jem call run_manifest --args '{"name":"manifest"}'
```

The checkpoint commands must be used in a normal session, not a recording
session; reset first. Session names are simple identifiers under runs/; an
existing named artifact is replaced. CLI standalone file arguments are paths.

## Debug readbacks

- `until` accepts a signal, op (eq, ne, lt, le, gt, ge, rising, falling, change)
  and value for level comparisons. Decimal/hex integer strings preserve
  exact wide digital values. Edges mean zero/nonzero transitions at settled
  event boundaries. Result includes matched, termination, time_ps, value,
  bounded last-N changed-watch history, dropped count and execution report.
  A duration timeout returns exit 1, not an execution error. Event-budget
  exhaustion is an error with execution diagnostics. No continuous-time
  root finding; observations occur at event boundaries.
- `state-inspect` (session `state_inspect`) reads one node, value/raw bits,
  next event, task state, and a paged raw internal storage view. Internal
  auxiliary words are engine state, not HDL-visible registers.
- Session/TCP `history` pages completed bus transactions by issuer/bus, with
  total and dropped counts. It is distinct from the bounded condition watch log.
- `compare-traces PROJECT EXPECTED.json OBSERVED.json --atol ... --rtol ...`
  compares equal time grids/columns; digital equality is exact, real error
  uses the declared tolerances. Returns passed, counts, first failures and
  real metrics. These are sampled comparisons, not continuous guarantees.
