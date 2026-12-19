# Streaming IP (v0.8)

These are native, clocked IP models. Use `jem catalog` for available kinds, `jem ports PROJECT` for actual typed endpoints, and `jem check PROJECT` for per-instance architecture, clock and resource reports. Every instance lives in the ordinary project graph; connect ports in JSON, Python, CLI or the browser.

## Interface and timing

- Unless stated otherwise, `a` is payload, `valid` is input valid, `ready` is acceptance capacity, `out_ready` is downstream acceptance, and `out` and `valid` outputs describe the result. For dual I/Q results, `q` is the second output. Use endpoint direction to distinguish output and input valid. Connect a constant 1 for an always-ready sink.
- Transfers occur on rising edges when both valid and ready were asserted before the edge. Output data and flags hold under backpressure; producers must hold data while waiting. A one-slot transform cannot receive when that slot was full before the edge, even if consumed on that edge.
- `reset` is an optional active-high synchronous input; reset wins over transfers and discards queued data/state. Assert reset across both clock domains for dual-clock storage. The model does not simulate metastability.
- Arithmetic uses the [explicit fixed-point formats](FIXED_DSP.md): `width`, `fraction`, `signed`, `rounding`, `overflow`. Signed blocks require signed formats. Flags accompany the current result. Bit-vector interfaces require explicit fixed conversions at the boundary. A FIFO or stream register may specify a `format` object to preserve fixed-point typing.
- Reported compute cycles and minimum intervals assume continuously valid input and an always-ready sink. Actual stalls and accepted sample rates are observable from traces; scheduled cycles are not physical timing closure.

## Blocks

| Kind | Configuration and behavior |
|---|---|
| stream_register | One-entry registered stream |
| stream_fifo | `depth` entries; `level` occupancy |
| dual_clock_fifo | Power-of-two `depth` ≥ 2, write `clk`, read `clk2`, Gray-coded pointers with two-stage synchronization. The writer owns `ready`. The reader owns `valid`, data and the estimated `level`. |
| dual_port_ram | `depth`, `width`; A: data/address/write-enable `a,b,c`, clock `clk`, result `out`; B: `d,e,f`, clock `clk2`, result `q`. Synchronous read-first; coincident same-address writes flag `conflict`, A wins in this model only |
| fixed_complex_multiply | (a + ib)(c + id), output `out,q`; signed fixed |
| fixed_cordic | Unsigned 32-bit phase in turns on `a`; sine/cosine pair (`out=cos`, `q=sin`); 4–30 `iterations`, configurable `iterations_per_cycle` |
| fixed_dds | Same CORDIC backend; `a` is phase increment, advances from phase zero on accepted samples, not every wall-clock edge |
| fixed_cic_decimate | `rate` 2–4096, `stages` 1–8, optional `input_format`, `accumulator_width`; R input samples per output; unnormalized DC gain R^N |
| fixed_cic_interpolate | Same options; inserts zeros and yields R outputs per input; unnormalized steady DC gain R^(N−1); backpressure pauses the sequence |
| stream_fir | `coefficients` (newest first), optional `input_format`, `coefficient_format`, `multipliers` (1 to tap count); full wide accumulation then output quantization |
| stream_fft | Inputs `a,b` = real/imaginary; `size` power of two 2–1024, `butterflies_per_cycle` a power of two ≤ size/2; normalized DFT/N, natural-order bins, `last` per frame |
| fixed_pid | Signed fixed error `a`; discrete coefficients `kp,ki,kd`, optional `gain_format`; saturating output, conditional anti-windup and initially zero derivative |
| uart_tx | 8N1, payload `a` byte, `valid,ready,busy`, serial `out`; `cycles_per_bit` ≥ 4 |
| uart_rx | Serial `a`, byte `out`, `valid,out_ready,framing_error,overrun`; same cycles per bit |
| spi_master | `a` transaction word, `b` MISO, `mosi,sclk,cs_n` outputs; received word `out`, stream handshake and `busy`; `width` 1–64, `mode` 0–3, `half_period_cycles` |
| spi_slave | `a` response word, `b` MOSI, `sclk,cs_n` inputs, `miso` output; received word `out`, `valid,out_ready,overrun`; same width/mode; local `clk` oversamples serial pins |

UART and SPI are logical serial wire models, not electrical IO; SPI is MSB-first and slave clocking must resolve each external transition. CIC arithmetic wraps internally in a conservatively bounded integer accumulator (≤64 bits); output follows the declared rounding/overflow policy. DDS frequencies are determined by accepted input phase steps and sample times; no automatic anti-aliasing. The registered fixed IP from v0.7 also accepts optional synchronous `reset` and `enable`: reset clears history and flags, enable=0 holds state.

Hold reset through at least one rising edge of each clock on dual-clock RAM
and FIFOs. Each side resets its outputs on its own edge. RAM contents survive
reset. Resetting both FIFO pointers discards queued words.

For a directly connected SPI master and slave on the same fabric clock,
use `half_period_cycles` of at least 2. At 1 the master samples MISO on the
same edge on which the slave updates it and receives the previous bit.
A faster slave clock can provide the intervening edge.

## Architecture tradeoffs

FIR performs ceil(taps/multipliers) compute edges (including capture) followed by one output-consumption edge. CORDIC/DDS similarly require ceil(iterations/iterations_per_cycle) compute edges plus consumption. FFT captures N inputs, computes (N/2)log2(N)/butterflies_per_cycle edges, then drains N outputs. It uses a single frame buffer modeled as registers, not a continuous pipelined FFT or a proven BRAM banking design. Each radix-2 stage scales by 1/2 and quantizes; overflow/inexact flags accumulate for the frame. If supplied, FIR `sample_period` and FFT `frame_period` are checked against their minimum schedules. Resource estimates reflect multiplier sharing, not the number of arithmetic operations per entire frame.

## Reproducible example

```sh
python3 -m jem check examples/streaming_dsp --policy strict
PYTHONPATH=. python3 examples/streaming_dsp/experiments/reference.py
python3 -m jem plot examples/streaming_dsp examples/streaming_dsp/layouts/fft_output.json
```

An oscillator sends a quantized complex tone across a dual-clock FIFO into a 16-point FFT. A separately imported Verilog module counts frames. The independent analytic reference expects a unit peak at bin 3; the script checks every completed bin and exact native/reference trace agreement. The example also provides a browser-editable graph and an instrument layout. Existing general-purpose experiments and TCP models can use these typed ports.
