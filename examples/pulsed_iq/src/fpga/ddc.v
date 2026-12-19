// Coherent four-sample mixer/image rejection and decimation at Fs/4.
// Average opposing phases; equivalent to 2*x*cos and -2*x*sin followed
// by a four-tap rectangular low-pass and decimation by four.
module ddc(input clk, reset, valid, input [1:0] phase,
    input signed [15:0] sample,
    output reg signed [15:0] i, q,
    output reg tick);
    reg signed [15:0] x0, x1, x2;
    wire signed [16:0] di, dq;
    assign di = x0 - x2;
    assign dq = sample - x1;
    always @(posedge clk) begin
        if (reset) begin
            x0 <= 0; x1 <= 0; x2 <= 0;
            i <= 0; q <= 0; tick <= 0;
        end else begin
            tick <= 0;
            if (valid) begin
                case (phase)
                    2'd0: x0 <= sample;
                    2'd1: x1 <= sample;
                    2'd2: x2 <= sample;
                    2'd3: begin
                        i <= di >>> 1; q <= dq >>> 1; tick <= 1;
                    end
                endcase
            end
        end
    end
endmodule
