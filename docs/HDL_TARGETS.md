# Verilog and FPGA targets (v0.8)

The HDL importer is a small deterministic compiler, not a wrapper around external simulation or vendor tooling. Original `.v` files stay in `src/fpga`; the project stores their paths and parameter overrides. Validated logic lowers to generated C and executes with ordinary staged events.

```verilog
module counter #(parameter WIDTH=8)(
    input clk, input reset, input enable,
    output reg [WIDTH-1:0] count,
    output done
);
    localparam LAST = 7;
    assign done = count == LAST;
    always @(posedge clk) begin
        if (reset) count <= 0;
        else if (enable) count <= count + 1;
    end
endmodule
```

Use `kind=verilog_seq` for clocked or mixed modules, or `verilog` for continuous-only modules. Refer to `examples/streaming_dsp/src/fpga/` for a working imported module. Named outputs and internal signals are exposed as `instance.signal`; the first declared output is also available as `instance.out` when there is no conflicting named output. Clocked registers start at zero (or explicitly configured raw `initials`). Parameter overrides are supplied as `parameters` in block params.

Supported: ANSI input/output declarations, 1–64-bit descending zero-based vectors, `signed`, sized literals, parameters/localparams and constant expressions, internal wires/registers, continuous assignments, arithmetic/bitwise/comparison/logical expressions, shifts (including signed arithmetic shift), constant bit/part selects, concatenation/replication and ternaries. Clocked blocks use rising-edge nonblocking assignments, including begin/end, if/else and case with constant labels. Multiple clocked blocks sample pre-edge state; domain crossings must use appropriate explicit interfaces.

Unsupported constructs fail validation: arbitrary Verilog/SystemVerilog hierarchies or instances, loops/generate, behavioral testbenches, division, X/Z/four-state values, delays, asynchronous-reset sensitivities, and general synthesis. Reusable J-Emulator subsystems cover graph hierarchy. This subset is not guaranteed compliant with every Verilog sizing corner case.

## Device selection and resource estimates

```sh
python3 -m jem catalog
python3 -m jem retarget examples/streaming_dsp fpga0 devices/artix7-xc7a35t.json --dry-run
python3 -m jem clone examples/streaming_dsp new-project
python3 -m jem retarget new-project fpga0 devices/artix7-xc7a35t.json
python3 -m jem resources new-project
python3 -m jem check new-project --policy strict
```

The built-in device-profile catalog includes Cyclone V SX 5CSXFC6D6F31C6 and Artix-7 XC7A35T alongside synthetic profiles. Each named manifest has manufacturer source links, resource capacities, multiplier operand dimensions and RAM shape tables. Pin the selected manifest into the project; later library/catalog changes cannot silently change its limits. Custom project-local manifests remain supported. The browser device inspector offers the same catalog and can check draft wiring and budgets before saving.

Resource reports give device totals and limits, component contributions, and memory shape/tiling selections. The SRAM estimate tiles individual memories rather than just dividing total bits by block size; true dual-port shapes can differ. DSP estimates use configured parallel units and operand dimensions. A manifest's reported DSP units are explicitly defined (e.g. multiplier positions vs physical slices). These are model-based estimates, not actual synthesis, packing, pin assignment or timing closure. Logic-unit estimates are approximate; the profiles do not emulate an associated ARM at instruction level. Additional vendor profiles can be authored without installing any vendor program.
