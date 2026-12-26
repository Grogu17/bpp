`default_nettype none

module reset_sync_formal (
    input wire rst_n_i
);

    (* gclk *) reg clk_i = 1'b0;

    always @($global_clock)
        clk_i <= !clk_i;

    wire rst_n_o;
    wire [1:0] formal_sync_ff;

    reset_sync dut (
        .clk_i(clk_i),
        .rst_n_i(rst_n_i),
        .rst_n_o(rst_n_o),
        .formal_sync_ff_o(formal_sync_ff)
    );

    // Independent reference model.
    reg [1:0] expected_sync_ff = 2'b00;
    reg seen_clock = 1'b0;

    // Begin in reset so the initial state is defined.
    initial assume (!rst_n_i);

    always @($global_clock) begin

        // Asynchronous reset assertion.
        if (!rst_n_i)
            expected_sync_ff <= 2'b00;

        // Model the rising edge of the generated clock.
        else if (!clk_i)
            expected_sync_ff <= {expected_sync_ff[0], 1'b1};

        // Compare after the synchronizer has received a clock.
        if (rst_n_i && seen_clock) begin
            assert (formal_sync_ff == expected_sync_ff);
            assert (rst_n_o == expected_sync_ff[1]);
        end

        // Check asynchronous reset state.
        if (!rst_n_i) begin
            assert (formal_sync_ff == 2'b00);
            assert (rst_n_o == 1'b0);
        end

        if (!clk_i)
            seen_clock <= 1'b1;
    end

endmodule

`default_nettype wire
