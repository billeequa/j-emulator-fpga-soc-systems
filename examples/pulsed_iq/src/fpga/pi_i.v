// Sample-enabled positional PI with feedforward-aware conditional anti-windup.
// All input words Q2.14; wide integral and products Q28. Each axis limited to +/-1.
module pi_axis(input clk, reset, tick, gate,
    input signed [15:0] setpoint, measured, kp, ki, feedforward,
    output reg signed [15:0] drive,
    output signed [16:0] error,
    output reg signed [35:0] integral,
    output signed [17:0] p_debug, i_debug,
    output reg saturated);
    wire signed [35:0] proportional, delta, ff_wide;
    wire signed [35:0] trial_integral, bounded_integral, trial, next_integral, total, clipped;
    assign error = setpoint - measured;
    assign proportional = error * kp;
    assign delta = error * ki;
    assign ff_wide = feedforward <<< 14;
    assign trial_integral = integral + delta;
    assign bounded_integral = trial_integral > 36'sd268435456 ? 36'sd268435456 :
                              trial_integral < -36'sd268435456 ? -36'sd268435456 : trial_integral;
    assign trial = proportional + bounded_integral + ff_wide;
    assign next_integral = ((trial > 36'sd268435456 && delta > 0) ||
                            (trial < -36'sd268435456 && delta < 0)) ? integral : bounded_integral;
    assign total = proportional + next_integral + ff_wide;
    assign clipped = total > 36'sd268435456 ? 36'sd268435456 :
                     total < -36'sd268435456 ? -36'sd268435456 : total;
    assign p_debug = proportional >>> 14;
    assign i_debug = integral >>> 14;
    always @(posedge clk) begin
        if (reset || !gate) begin
            drive <= 0; integral <= 0; saturated <= 0;
        end else if (tick) begin
            integral <= next_integral;
            drive <= clipped >>> 14;
            saturated <= (trial > 36'sd268435456 || trial < -36'sd268435456);
        end
    end
endmodule
