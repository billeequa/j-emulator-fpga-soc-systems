# Execution performance (v0.8.3)

The nominal timebase and event semantics do not depend on wall time. Every
required FPGA edge, numerical update and observable transaction still executes.
Native batching is **not** multirate model reduction or physical timing closure.

## Execution selection

| Engine | Behavior |
|---|---|
| `auto` | Native for eligible graphs; hybrid for clocked host callbacks or queued bus work; reference for algebraic host callbacks. |
| `native` | Require wholly native execution; reject incompatible workload before advancing. |
| `hybrid` | Native batches between host barriers, one host-coordinated timestamp at each clocked callback/bus completion. Reject algebraic host models. |
| `reference` | Host coordinates every event; full combinational settle, useful for comparison. |

The C batch detects rising host clocks and the **exclusive** next bus completion
time. It returns before the entire coincident group, with no artificial
intermediate timestamp. The host completes due bus work before sampling, handles
every coincident edge together, commits, then resumes native execution. Clock
falling edges remain simulated; the scheduler avoids scanning clocked blocks
when no clock rises. Callback errors stop at the same boundary as reference.
Sparse sampling, event-traced runs, clock stepping and explicit debugger bus
transactions use the same barriers and budgets. Algebraic Python callbacks may
be evaluated on every settle; they remain on the reference path. Very fast
host/TCP models can dominate runtime; acceleration is workload-dependent.

```sh
python -m jem --compact run examples/mmio --trust --duration 150ns --no-trace --engine hybrid --profile-native --profile-callbacks
python -m jem benchmark --cycles 50000 --repeats 3
python -m jem benchmark-mixed --cycles 50000 --repeats 3
```

Execution readback: engine, requested_engine, fallback_reasons (includes
synchronization reasons for hybrid), event counts, native_events, host_events,
native_batches, host_boundaries, start/end time, wall_seconds, samples,
termination and budgets. Native/host event counts sum to events. Native
batches count invocations, including a batch that stops immediately at a
barrier. Host boundaries count transfers from the native batch to host
coordination. Explicit engine/profile options are also available on shared
session and TCP run/step actions.

## Profiling and build cache

`--profile-native` adds exact compute evaluation counts, sampled timings (first
and every 64th evaluation) and grouped clock-domain totals; works for duration
and clock-step runs. `--profile-callbacks` separately reports measured host
callback counts/timing for duration runs. The native timing covers compute
calls, including any callback inside them; it excludes traversal, commit,
observation and bus coordination. Do not add the two timing totals. Sampling
is low-resolution, uses C11 wall time, and adds overhead. No profiler changes
simulated time or state. Compare unprofiled runs for throughput.

A user-private, bounded content-addressed native build cache avoids repeated
compilation. User C is preprocessed on every cached build, so relative
transitive headers, preprocessor values and compiler settings affect the
key. Cached binaries are copied into a unique temporary library per mutable
model instance, preserving private static data. Only the bundled engine
and generated stateless expressions share loaded handles. Build readback
reports libraries, source, cache (compiled/disk/memory), build_key and
wall_seconds, cache_hits and compiled count.

Default disk cache is `$XDG_CACHE_HOME/jem/native-v1` (or
`~/.cache/jem/native-v1`); set `JEM_CACHE_DIR` to a private alternative or
`JEM_CACHE=off` to bypass both caches. It is best-effort bounded to 64 binaries
and 128 MiB (per-file maximum 32 MiB); corrupt entries are rebuilt. No authored
project binary is trusted as a cache. This is not a hermetic build system:
compiler command/version/executable metadata and relevant environment are
hashed; external system libraries/toolchains and mutable host dependencies
are not fully frozen. GCC/Clang-compatible flags remain the intended baseline.

## Measured verification

On Linux x86-64, Python 3.12, 50,000 fast-domain cycles, median of three:

| Workload | Observation | Reference | Hybrid | Speedup |
|---|---|---:|---:|---:|
| Slow host (2 devices/64 counters + 1 us CPU + 1.3 us Python) | None | 0.564 s | 0.0447 s | 12.6x |
| Same | Sparse | 0.574 s | 0.0760 s | 7.5x |
| Host rates comparable to fabric | None | 1.150 s | 0.940 s | 1.22x |
| Same | Sparse | 1.163 s | 1.035 s | 1.12x |

All comparisons matched complete native/task/bus state hashes and trace hashes
exactly, including 178,377 events in slow-host untraced runs (177,032 native,
1,345 host). Host callbacks at comparable rates reduce the benefit. Entire
mixed benchmark peak process RSS ~166 MiB (includes retained MMIO logs,
state/trace hashing and repeated runs); standalone benchmark ~70 MiB.
The untraced native counter benchmark achieved approximately 36.6M / 2.18M /
0.50M modeled cycles/s for 1 / 64 / 256 counters. These are synthetic workload
and host measurements, not physical or real-time performance guarantees.

In a separate cold/warm CLI experiment on examples/mmio (including kernel
and one C task), uncached build took ~0.96 s; median warm cross-process build
~0.037 s on this host. Total CLI wall time was ~1.04 s cold vs ~0.103 s warm.
The full mixed-system controller example passed all 12 checks under both
hybrid and reference, with all four exported traces identical, including
independent integer control and analytic dynamics comparisons.
