`default_nettype none

module clk_div_delay_formal (
    input wire rst_n_i,
    input wire [15:0] div_i,
    input wire tick_restart_i,
    input wire delay_start_i,
    input wire [15:0] delay_cycles_i
);

    (* gclk *) reg clk_i = 1'b0;

    always @($global_clock)
        clk_i <= !clk_i;

    wire tick_o;
    wire delay_busy_o;

    wire [15:0] formal_div_count;
    wire [15:0] formal_delay_count;
    wire formal_delay_busy;

    clk_div_delay dut (
        .clk_i(clk_i),
        .rst_n_i(rst_n_i),
        .div_i(div_i),
        .tick_restart_i(tick_restart_i),
        .tick_o(tick_o),
        .delay_start_i(delay_start_i),
        .delay_cycles_i(delay_cycles_i),
        .delay_busy_o(delay_busy_o),
        .formal_div_count_o(formal_div_count),
        .formal_delay_count_o(formal_delay_count),
        .formal_delay_busy_o(formal_delay_busy)
    );

    // Independent reference-model state.
    reg [15:0] expected_div_count = 16'h0000;
    reg expected_tick = 1'b0;

    reg [15:0] expected_delay_count = 16'h0000;
    reg expected_delay_busy = 1'b0;

    reg seen_clock = 1'b0;

    initial assume (!rst_n_i);

    always @($global_clock) begin

        // Asynchronous reset behavior.
        if (!rst_n_i) begin
            expected_div_count <= 16'h0000;
            expected_tick <= 1'b0;
            expected_delay_count <= 16'h0000;
            expected_delay_busy <= 1'b0;
        end

        // Update the reference model on the same step
        // that causes the generated DUT clock to rise.
        else if (!clk_i) begin

            // Clock divider model.
            if (tick_restart_i) begin
                expected_div_count <= 16'h0000;
                expected_tick <= 1'b0;
            end
            else if (expected_div_count >= div_i) begin
                expected_div_count <= 16'h0000;
                expected_tick <= 1'b1;
            end
            else begin
                expected_div_count <= expected_div_count + 1'b1;
                expected_tick <= 1'b0;
            end

            // Delay counter model.
            if (delay_start_i) begin
                if (delay_cycles_i == 16'h0000) begin
                    expected_delay_count <= 16'h0000;
                    expected_delay_busy <= 1'b0;
                end
                else begin
                    expected_delay_count <= delay_cycles_i;
                    expected_delay_busy <= 1'b1;
                end
            end
            else if (expected_delay_busy) begin
                if (expected_delay_count <= 16'd1) begin
                    expected_delay_count <= 16'h0000;
                    expected_delay_busy <= 1'b0;
                end
                else begin
                    expected_delay_count <= expected_delay_count - 1'b1;
                end
            end
        end

        // Compare the DUT outputs with the reference model.
        if (rst_n_i && seen_clock) begin
            assert (tick_o == expected_tick);
            assert (delay_busy_o == expected_delay_busy);
            assert (formal_div_count == expected_div_count);
            assert (formal_delay_count == expected_delay_count);
            assert (formal_delay_busy == expected_delay_busy);

        end

        if (!clk_i)
            seen_clock <= 1'b1;

        // Check externally visible reset state.
        if (!rst_n_i) begin
            assert (tick_o == 1'b0);
            assert (delay_busy_o == 1'b0);
        end
    end

endmodule

`default_nettype wire
