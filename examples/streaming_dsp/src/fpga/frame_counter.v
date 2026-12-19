module frame_counter #(parameter integer INDEX_BITS=4) (
    input clk, reset, valid, ready, last,
    output reg [INDEX_BITS-1:0] bin_index,
    output reg [15:0] frames,
    output accepted
);
    wire transfer;
    assign transfer = valid & ready;
    assign accepted = transfer;
    always @(posedge clk) begin
        if (reset) begin
            bin_index <= 0;
            frames <= 0;
        end else if (transfer) begin
            if (last) begin
                bin_index <= 0;
                frames <= frames + 1;
            end else begin
                bin_index <= bin_index + 1;
            end
        end
    end
endmodule
