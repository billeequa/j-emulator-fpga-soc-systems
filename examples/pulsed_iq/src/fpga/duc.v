// Exact quadrature at Fs/4: Re{(I+jQ) exp(j*pi*phase/2)}.
// Capture each pair just before phase zero, so the four RF samples are coherent.
module duc(input clk, reset, gate, input [1:0] phase,
    input signed [15:0] i, q,
    output signed [15:0] out,
    output reg signed [15:0] held_i, held_q);
    assign out = phase == 2'd0 ? held_i : phase == 2'd1 ? -held_q :
                 phase == 2'd2 ? -held_i : held_q;
    always @(posedge clk) begin
        if (reset) begin
            held_i <= 0; held_q <= 0;
        end else if (phase == 2'd3) begin
            held_i <= gate ? i : 16'sd0; held_q <= gate ? q : 16'sd0;
        end
    end
endmodule
