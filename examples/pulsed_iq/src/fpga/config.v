// Atomic shadow-bank commit. Words are signed Q2.14 pairs, low I/Kp, high Q/Ki.
// Commit bit 16 is pulse gate, bits 15:0 are a monotonically increasing sequence.
module config(input clk, reset, tick,
    input [31:0] gi, gq, sp, ff, commit,
    output reg [31:0] ack,
    output gate,
    output reg signed [15:0] kp_i, ki_i, kp_q, ki_q, sp_i, sp_q, ff_i, ff_q);
    assign gate = ack[16];
    always @(posedge clk) begin
        if (reset) begin
            ack <= 0;
            kp_i <= 0; ki_i <= 0; kp_q <= 0; ki_q <= 0;
            sp_i <= 0; sp_q <= 0; ff_i <= 0; ff_q <= 0;
        end else if (tick && commit[15:0] != ack[15:0]) begin
            kp_i <= gi[15:0]; ki_i <= gi[31:16];
            kp_q <= gq[15:0]; ki_q <= gq[31:16];
            sp_i <= sp[15:0]; sp_q <= sp[31:16];
            ff_i <= ff[15:0]; ff_q <= ff[31:16];
            ack <= commit;
        end
    end
endmodule
