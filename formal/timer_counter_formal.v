`default_nettype none

module timer_counter_formal (
    input wire rst_n_i,
    input wire enable_i,
    input wire clear_i,
    input wire load_i,
    input wire [15:0] load_value_i,
    input wire [15:0] compare_value_i,
    input wire periodic_i,
    input wire timeout_clr_i
);

    (* gclk *) reg clk_i = 1'b0;

    always @($global_clock)
        clk_i <= !clk_i;

    wire [15:0] count;
    wire match;
    wire timeout;

    timer_counter dut (
        .clk_i(clk_i),
        .rst_n_i(rst_n_i),
        .enable_i(enable_i),
        .clear_i(clear_i),
        .load_i(load_i),
        .load_value_i(load_value_i),
        .compare_value_i(compare_value_i),
        .periodic_i(periodic_i),
        .timeout_clr_i(timeout_clr_i),
        .count_o(count),
        .match_o(match),
        .timeout_o(timeout)
    );

    // Independent reference model.
    reg [15:0] exp_count = 16'b0;
    reg exp_match = 1'b0;
    reg exp_timeout = 1'b0;

    initial assume (!rst_n_i);

    always @($global_clock) begin
        if (!rst_n_i) begin
            exp_count   <= 16'b0;
            exp_match   <= 1'b0;
            exp_timeout <= 1'b0;

            assert (count == 16'b0);
            assert (!match);
            assert (!timeout);
        end
        else if (clk_i) begin
            assert (count   == exp_count);
            assert (match   == exp_match);
            assert (timeout == exp_timeout);
        end
        else begin
            exp_match <= 1'b0;

            if (timeout_clr_i)
                exp_timeout <= 1'b0;

            if (clear_i) begin
                exp_count <= 16'b0;
            end
            else if (load_i) begin
                exp_count <= load_value_i;
            end
            else if (enable_i) begin
                if (exp_count == compare_value_i) begin
                    exp_match   <= 1'b1;
                    exp_timeout <= 1'b1;

                    if (periodic_i)
                        exp_count <= 16'b0;
                    else
                        exp_count <= exp_count + 16'h0001;
                end
                else begin
                    exp_count <= exp_count + 16'h0001;
                end
            end
        end
    end

endmodule

`default_nettype wire
