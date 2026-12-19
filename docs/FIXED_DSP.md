# Fixed-point DSP (v0.8)

## Formats and interfaces

Each fixed-point word is a two's-complement (signed) or unsigned bit vector of 1–32 bits, with 0–width fractional bits. Its mathematical value is the signed or unsigned integer divided by 2^fraction. The output format is given by the block parameters:

```json
{"width":"[15..0]","signed":true,"fraction":14,"rounding":"nearest_even","overflow":"saturate","latency_cycles":2}
```

Defaults: 16 bits, signed, min(12,width−1) fractional bits, nearest-even rounding, saturation, and combinational arithmetic. `input_format` specifies input **a**; `b_format` specifies **b** (and **c** on PI). If absent, each defaults to the output format. Format objects contain width, fraction and signedness, not rounding or latency. Equal bit width alone does not imply compatible fixed formats. Graph validation enforces these formats on whole-port connections (including nested subsystems); use an explicit cast to change format or explicit raw bits conversions to connect ordinary digital buses. A selected bit range is a raw vector, not a fixed-point value.

Raw values in CLI traces, MMIO and `peek()` remain exact integer bits; `state()["fixed_values"]` contains both raw and decoded values, format and diagnostic flags. `check` includes a `fixed_point` configuration report and `ports` provides concrete interface metadata. The browser pin label `s16.14` denotes signed 16-bit words with 14 fractional bits. Use `fixed_to_real` for plotting decoded signals; otherwise instruments see raw integers.

Rounding policies: **nearest_even**, **toward_zero**, **floor** (toward negative infinity). Overflow policies: **saturate** to the representable range or **wrap** modulo 2^width. Arithmetic uses exact integer sign/magnitude intermediates in portable C11, full 32×32 products, aligned addition, integer division and digit-by-digit integer square root, with one final rounding at the destination (PI has its own specified internal quantization). FIR and IIR configurations reject worst-case accumulations exceeding 64 magnitude bits; PI validates its intermediate bound too. Constant/coefficient literals are converted from their decimal spelling with rational arithmetic; live real-valued inputs are binary64.

## Native blocks

| Block | Ports (excluding optional clock) | Operation |
|---|---|---|
| `fixed_constant` | — | Decimal `value` encoded in the format; reject out-of-range constants. |
| `fixed_from_bits`, `fixed_to_bits` | a | Explicit raw bus ↔ fixed word; no scaling. Specify the format directly in the parameters. |
| `fixed_from_real`, `fixed_to_real` | a | Quantize real ↔ decode to real; simulation boundary adapters, not synthesizable converter models. |
| `fixed_cast` | a | Change format, optionally register/delay the result. |
| `fixed_add`, `fixed_subtract` | a, b | Align binary points before exact addition/subtraction. |
| `fixed_multiply`, `fixed_divide` | a, b | Exact product or rounded quotient at destination format. Division by zero yields 0 and sets flag. |
| `fixed_negate`, `fixed_abs`, `fixed_sqrt` | a | Unary operations; square root of negative input yields 0 and sets domain error flag. |
| `fixed_fir` | a, clk | 1–4096 taps, `coefficients` with `coefficient_format` (defaults to output format). One final rounding of sum of full products. Zero history initially. |
| `fixed_iir` | a, clk | First order: y[n] = b0·x[n] + b1·x[n−1] − a1·y[n−1]. `coefficients:[b0,b1,a1]`, `coefficient_format`; same input and output format; quantized |a1| < 1. Zero history initially. |
| `fixed_pi` | a, b, c, clk | Error, Kp, discrete Ki (includes sample interval). Signed/unsigned formats; output must saturate. Products round to the output binary point before addition; integrated state saturates at output rails. Conditional anti-windup holds integral if its increment drives proposed output farther outside the rails. Integral starts at zero. |

The PI is deliberately a simple discrete controller, not a dynamically retimed continuous controller. IIR recursion uses the most recent internal quantized result; extra pipeline stages delay **publication**, not the recursive internal state. Fixed input clocked state is sampled on rising edges. Stateful DSP requires `latency_cycles >= 1`; combinational arithmetic permits zero. A latency of L > 0 means L registered stages: sample at edge k, publish at edge k+L−1; a downstream register on that clock samples the published word on the following edge. New samples are accepted every edge (no backpressure). Bridge blocks other than `fixed_from_real` are combinational; use a cast for registered boundaries. Initial raw output defaults to zero (optional raw `initial` for registered blocks), history/integral initially zero; registered blocks accept optional synchronous active-high reset (clears output/history/flags) and enable (holds state when low). Reset has priority. Ready/valid is available in the separate streaming library. This registered-stage convention differs from sampled ADC/DAC blocks, whose latency is explicitly an extra edge delay.

Every nonconstant block exposes the following 1-bit ports; flags travel with pipeline outputs, not with input samples:

- `overflow`: a mathematically rounded intermediate/result exceeded its allowed range (PI also reports limited integration).
- `inexact`: fractional information was discarded at an arithmetic rounding point. Overflow is reported separately.
- `divide_by_zero`, `domain_error`: invalid quotient or square-root argument.
- `valid`: result is populated after pipeline fill (always true for combinational blocks). This is **local** to the block, not a propagated stream handshake; explicit validity gating is necessary if downstream consumers must reject initial values.

Bare `set` of a fixed constant takes the raw word because it is a digital vector; edit the project `value` for decimal configuration. The Python helpers `jem.fixed.encode(value, fmt)` and `decode(raw, fmt)` provide exact rational reference conversion. The formats and resource estimates do not imply a synthesized or timing-closed design. Real bridges have no fabric cost estimate; other costs are rough structural estimates, not device mappings.

## Reproducible closed-loop example

```sh
python3 -m jem check examples/control_loop --policy strict
python3 -m jem run examples/control_loop --duration 31us --no-trace --trust --transactions
python3 -m jem plot examples/control_loop examples/control_loop/layouts/response.json --trust
python3 -m jem plot examples/control_loop examples/control_loop/layouts/error.json --trust
python3 -m jem experiment examples/control_loop examples/control_loop/experiments/compare.json --trust
python3 -m jem serve examples/control_loop
```

The C processor writes a gain and setpoint at modeled times, then reads back the gain. A clocked ADC, fixed subtract/PI and DAC close a loop around a generic first-order plant. A separate Python binary64 PI controls another copy of the plant with equivalent sample delays but no converter or controller quantization. The experiment compares the two outputs and checks controller overflow; it is a model-level test, not a guarantee of physical control or hardware fidelity. Trust the reviewed C/Python sources to execute the example.

The experiment runner supports an optional final capture after timed events/checks, for each sweep case:

```json
{"capture":{"duration":"30us","sample_period":"100ns","comparisons":[
  {"actual":"plant","reference":"reference_plant","atol":0.001,"rtol":0},
  {"actual":"pi.overflow","expected":0}
]}}
```

The type of `actual` sets the defaults for each capture comparison. Digital
words, including raw fixed-point values and bit selections, require exact
agreement by default. Supply an unsigned integer or integer literal string
that fits the selected width for `expected`, or use a `reference` signal.
For instance, `0xffffffff` differs from `0xfffffffe` by one and fails by
default. Setting `"atol": 1` accepts a one-count error. Each omitted tolerance
defaults to zero on digital signals and `1e-9` on real signals. Timed digital
`checks` always require exact equality.

Each result reports the effective `atol` and `rtol`, sample count, maximum
absolute/RMS/relative error, failed sample count and first failure. The CLI
exits with status 1 if any error exceeds `atol + rtol * abs(reference)`.
A capture has a bounded uniform time grid, and the events and capture share
the same event budget. To compare fixed signals as physical quantities, connect
decoded views or use model-generated real reference traces.

## Next

The v0.8 [streaming library](STREAMING.md) adds fixed PID, complex arithmetic, CORDIC/DDS, CIC, resource-shared FIR and framed FFT, ready/valid flow control, dual-clock storage and serial IP. General biquads, wider fixed-point formats and continuous pipelined FFT architectures remain follow-on items. Existing integer NCO/ROM, MAC, RAM/FIFO and valid bits can already be composed with explicit bit interfaces. Numerical validation must precede accelerated or reduced-rate models.
