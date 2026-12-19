# Virtual instruments and streamed acquisition (v0.8.5)

The same typed observations serve CLI, browser, local TCP and Python. Analysis
does not change a completed capture or advance virtual time. Instrument
definitions are ordinary JSON in layouts/; source and project wiring are
unchanged.

## Streaming trace workflow

```sh
python -m jem stream examples/digital capture.jemtrace --duration 5ms --probe count --probe clk --max-events 1000001
python -m jem trace-info capture.jemtrace --verify
python -m jem trace-page capture.jemtrace --start 4999us --end 5ms --signal count
python -m jem trace-preview capture.jemtrace --signal count --bins 512
python -m jem trace-export capture.jemtrace capture.csv
python -m jem trace-import capture.csv copy.jemtrace '{"count":8,"clk":1}'
python -m jem trace-compare capture.jemtrace copy.jemtrace
```

The output is a single seekable `.jemtrace` file. Header: magic `JEMTRC1\n`,
little-endian uint32 JSON header length, JSON header (fields, types, widths,
fixed format where applicable, source identity, time policy). Rows are fixed
width little-endian uint64 timestamp in ps followed by uint64 raw words or
binary64 real fields. Trailer: JSON capture footer (complete/partial, count,
last sample and executed time, SHA-256 of header+rows, event counts), uint32
footer length and magic `JEMEND1\n`. No host pointers, pickle, dependency or
database. The SHA-256 is an integrity check, not a signature. Verify with
trace-info --verify; ordinary seeks don't scan/hash the whole file.

Acquisition uses the same event boundaries and sample grid as run: initial
state, every settled event or specified sample interval, and final endpoint.
A shorter final sample interval is possible; a spectral tool rejects a
nonuniform grid rather than inventing samples. No simulated events are skipped.
The event-traced native/hybrid path writes bounded chunks (up to 65,536 cells);
uniform acquisition writes as it advances each sample time. Explicit probes
(1..64) are required. Default 1M event budget, 256 MiB disk budget, maximum
100M rows, selectable disk budget up to 16 GiB. A known-too-large uniform grid
fails before execution. An event/sample/model limit publishes the successfully
written prefix with complete=false and nonzero exit, unless I/O fails.
Executed end time can differ from last captured timestamp after an error;
partial captures require --allow-partial (also on the info command). Files
publish via same-directory replacement, existing names require explicit
overwrite; independent writers are not locked. Crash before publication or
I/O error may leave no usable final capture. Streaming and callback recording
are separate modes.

Optional --history-limit limits retained MMIO history (0..100000) during the
capture, drops excess log entries explicitly and reports history_dropped.
The setting is restored afterward; dropped entries are not recovered.
It does not suppress bus transactions or change signal state. MMIO history
and capture are distinct; transaction logs are not streamed losslessly to
the binary file.

## Working with long records

- trace-info: header, capture footer, size and optional checksum verification.
- trace-page: bounded exact row read, offset, count, total, remaining.
- trace-preview: min/max and their absolute timestamps per row-count bin for
  selected signals, retaining extrema. This is a display envelope, **not**
  a uniformly sampled waveform for FFTs.
- trace-export and trace-import: bounded-memory CSV exchange. CSV requires an
  exact integer time_ps column, increasing timestamps, and specified real
  columns or unsigned widths 1..64. No implicit unit/grid conversion.
- trace-compare: exact digital and equal time grids; real values compare using
  atol + rtol*abs(expected). Counts, RMS/max error and first 32 failures.
- trace-measure: same measurement definition as measure, one pass over
  selected rows, including all existing scalar metrics and assertions. Uses
  scaled accumulation to avoid avoidable overflow; real mean/RMS can differ
  from the bounded implementation by floating-point rounding.
- plot PROJECT DEFINITION --trace-file CAPTURE [--offset N --count N] or
  [--start TIME --end TIME]: exact selected window (not the preview), capped
  at 100001 rows and 2M cells. Omit count to use the remaining window if within
  cap. measure --trace-file also accepts binary captures without the page cap.
  Absolute inclusive time bounds use picoseconds or standard time units and
  binary search. Row ranges are zero-based. Measurement expression time and
  relative windows start at the **selected window's** first sample.

JSON trace files still work as before (row ranges only). With --save-trace,
plot may export the selected bounded window to JSON. Streaming imports/exports
remain ordinary files. Side-effect-free reads do not execute model code.

### Check which project produced the samples

Inspect `result.trace_source.status` when using `measure` or `plot` with
`--trace-file`. The source check is separate from `passed` and the exit code.
For example, a capture from a board with a register set to 42 can pass a
minimum-of-42 assertion while the open project sets the register to zero.
The result still describes the saved samples and reports `mismatch`.

| Status | Meaning |
|---|---|
| `match` | The executable graph, its inputs, engine version and engine source agree. |
| `mismatch` | At least one of those fields differs. Inspect `differences` and `warning` before accepting the result. |
| `unknown` | A source identity is missing or incomplete. Raw JSON rows and CSV imports cannot establish their project of origin. |
| `unpaired` | The trace has an identity but no project or second trace was supplied, as with standalone `trace-measure`. |

`trace_source.capture` identifies the recorded data and `trace_source.analysis`
identifies the project used to analyze it. In `measure`, `configuration.project`
continues to describe the selected project. `trace-compare` reports the two
sources as `expected` and `observed`. The JSON-only `compare-traces` command
reports `unknown` for bare rows.

With `basis: "executable"`, plot saves, revision changes and block positions
can make `authoring_match` false while the model still matches. A changed
parameter or input file changes the executable identity. For captures that
predate executable identities, `basis: "authoring"` indicates a conservative
comparison of the complete graph and authored files, including layouts.
File inventories are summarized by their digests in both modes.
Use `trace-info` for the capture's full header and
`trace-info --verify` to check file integrity separately. A source match
doesn't certify equal samples, initial state or external callback behavior.

The browser and TCP sessions check saved windows against their project. The
browser displays warnings with the plot and preview. Offline checks need
neither a compiler nor a running simulator. In Python, pass
`analysis_identity=jem.repro.trace_identity(project)` to `measure_file` or
`plot_file` to check against a project.

```sh
python -m jem trace-measure capture.jemtrace metrics.json --start 1ms --end 4ms
python -m jem plot examples/rf_lab examples/rf_lab/layouts/psd.json
python -m jem plot examples/rf_lab examples/rf_lab/layouts/averaged_scope.json
python -m jem experiment examples/rf_lab examples/rf_lab/experiments/frequency_response.json
```

## Instrument JSON modes

All expressions use named bindings and the existing safe numeric language;
explicit decode can map raw signed/fixed words to values before analysis:
`"decode":{"i":{"width":16,"fraction":14,"signed":true}}`.
Bit-level logic expects undecoded raw words.

| mode | Required and optional settings | Readback |
|---|---|---|
| plot | traces, optional x, derivative/integral/unwrap | Mathematical series, scalar metrics. |
| spectrum | expression, optional imaginary, window_function | Coherent-gain-corrected amplitude, peak, bin width, ENBW. |
| psd | expression, optional imaginary; segment, hop, window_function, detrend | Welch averaged power spectral density, integrated power, segment count. |
| transfer | reference, expression, optional imaginary, window_function | Legacy single-frame magnitude/phase quotient. |
| network | reference, expression; optional imaginary, reference_imaginary, segment, hop, window_function, detrend, excitation_floor | H1 cross/auto-spectrum gain, unwrapped phase, coherence, group delay over adjacent excited bins. |
| spectrogram / fft2 | Existing window/hop or row_size settings | Heatmap; spectrogram additionally supports window_function. |
| tone | reference, expression, frequency; optional imaginary/reference_imaginary | Coherent-bin complex ratio: gain, phase, input/output amplitude. |
| iq | expression (I), imaginary (Q); optional reference/reference_imaginary | IQ scatter, magnitude/phase statistics, RMS EVM relative to supplied reference. |
| scope | expression, trigger, pre/post in samples, threshold, edge, holdoff, max_segments | Trigger-aligned mean and min/max persistence envelope for complete segments. |
| logic | expression, width 1..32 | Raw bit lanes, word transition count. |
| uart | expression, bit_period, data_bits 5..9, parity none/even/odd, stop_bits 1/2, max_words | Sampled frame words, timestamps, parity/framing errors, incomplete/omitted count. |
| spi | expression (data), clock, select, spi_mode 0..3, word_bits 1..64, msb_first, select_active, max_words | Sampled words and timestamps, partial/omitted count, ambiguous data/select changes. |
| delay / latency | reference, expression, max_lag or threshold | Sampled correlation lag or observed edge delay. |

Uniform sampling required for spectrum, PSD, network, spectrogram, FFT2,
tone, scope, delay and UART. FFT size is power of two (2..65536); window
options rectangular, periodic Hann/Hamming/Blackman. Real power is one-sided
with interior positive bins doubled; IQ is two-sided and signed frequency.
PSD normalization uses sample rate and window power, not coherent gain.
Integrated PSD is the segment-averaged window-weighted mean-square power.
H1 uses sum(conj(X)*Y)/sum(abs(X)^2); coherence is bounded [0,1], but a
single segment does not provide useful statistical coherence. Bins with
insufficient reference excitation or zero output power are omitted. Group
delay uses adjacent excited bins and phase unwrapping; sparse bins and phase
aliasing can make delay ambiguous. Tone requires an exactly coherent bin at
positive frequency below Nyquist (N*dt*f is integer), not an arbitrary
noncoherent projection. IQ EVM requires an explicit nonzero reference; no
carrier/timing recovery or constellation decisions are inferred.

UART requires at least eight observations per bit; samples near bit centers,
with start detection uncertain by an acquisition interval. SPI takes the
selected sampled clock edge and reports ambiguity when data/select change
at the same observed timestamp. In modes 1 and 3, a final sampling edge
coincident with deselection completes the word and marks it ambiguous.
Begin the capture with select inactive.
Neither decoder establishes analog/protocol timing compliance or detects
transitions between samples. Scope averaging is sample-aligned, with min/max
envelope rather than analog intensity persistence. Digital trigger capture
and mathematical series are bounded; no continuous root-finding.

Frequency sweeps use existing experiment sweep axes and a capture.instrument
of mode tone. Set frequency_parameter to a sweep axis, choose a coherent
sample grid for all cases, optionally capture.settle before recording; every
case returns scalar gain/phase/amplitude. capture.measure can specify a
normal measurement definition for each case; existing comparison tests can
be combined with these. Sweeps don't infer steady state; choose settle and
bandwidth based on the model. The RF example includes a sampled converter/
FIR chain compared to its independent FIR magnitude and latency.

## Shared browser/CLI/TCP workflow

Use `stream` with name, duration, probes, sample_period, max_events,
max_samples, max_bytes, history_limit, engine, overwrite. Local session
files are in runs/traces/NAME.jemtrace (safe simple names; no symlinks).
`trace_list`, `trace_info`, `trace_page`, `trace_preview`, `trace_measure`,
`trace_plot` access these files without running a simulator. Pass name and
optional offset/count or start/end, signals, bins, allow_partial, definition
as appropriate. Browser's instrument panel can stream bound signals and
select/preview/analyze saved windows; choose individual series for distinct
units. Wide digital values retain lossless CLI/readback strings where
browser numbers cannot represent them; browser rendering is illustrative,
not exact integer measurement. Long captures are synchronous; use standalone
CLI/Python for runs exceeding client timeout. CSV import/export is CLI/Python.

## Measured acceptance

On Linux x86-64/Python 3.12 with a digital 3-probe event trace: 100,000 rows
(3.2 MB) in ~0.13 s and 1,000,000 rows (32.0 MB) in ~1.22 s, each with
peak process RSS ~16.4 MiB. A complete checksum verified, last raw counter word
and time matched analytically, and a sampled min/max/RMS pass over the full
record used ~17.7 MiB peak RSS. Host-specific measurements, not general
throughput guarantees. Hybrid/reference streaming compared exact rows, event
counts and final state hashes. Independent tests cover PSD power normalization
and amplitude, signed IQ spectra, broadband gain/coherence/delay, coherent RF
sweeps, signed decoding, EVM, scope averaging and UART/SPI. Browser backend
and JS syntax are checked; interactive visual inspection is outstanding.
