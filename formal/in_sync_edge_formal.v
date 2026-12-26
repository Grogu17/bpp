`default_nettype none

module in_sync_edge_formal (
    input wire rst_n_i,
    input wire [15:0] in_raw_i
);

    (* gclk *) reg clk_i = 1'b0;

    always @($global_clock)
        clk_i <= !clk_i;

    wire [15:0] in_sync;
    wire [15:0] rise;
    wire [15:0] fall;

    in_sync_edge dut (
        .clk_i(clk_i),
        .rst_n_i(rst_n_i),
        .in_raw_i(in_raw_i),
        .in_sync_o(in_sync),
        .rise_o(rise),
        .fall_o(fall)
    );

    // Independent reference model.
    reg [15:0] exp_meta = 16'b0;
    reg [15:0] exp_sync = 16'b0;
    reg [15:0] exp_prev = 16'b0;

    initial assume (!rst_n_i);

    always @($global_clock) begin
        if (!rst_n_i) begin
            exp_meta <= 16'b0;
            exp_sync <= 16'b0;
            exp_prev <= 16'b0;

            assert (in_sync == 16'b0);
            assert (rise == 16'b0);
            assert (fall == 16'b0);
        end
        else if (clk_i) begin
            assert (in_sync == exp_sync);
            assert (rise == (exp_sync & ~exp_prev));
            assert (fall == (~exp_sync & exp_prev));

            // A channel cannot report rising and falling together.
            assert ((rise & fall) == 16'b0);
        end
        else begin
            exp_meta <= in_raw_i;
            exp_sync <= exp_meta;
            exp_prev <= exp_sync;
        end
    end

endmodule

`default_nettype wire
