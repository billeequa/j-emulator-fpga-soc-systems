module decode(input clock, reset,
    input [7:0] high, low, output reg [15:0] result);
    always @(posedge clock)
        result <= reset ? 16'h0 : {high, low};
endmodule
