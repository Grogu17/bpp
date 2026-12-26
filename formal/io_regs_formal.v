`default_nettype none

module io_regs_formal (
    input wire rst_n_i,
    input wire we_i,
    input wire [2:0] waddr_i,
    input wire [15:0] wdata_i,
    input wire [2:0] raddr_a_i,
    input wire [2:0] raddr_b_i
);

    (* gclk *) reg clk_i = 1'b0;

    always @($global_clock)
        clk_i <= !clk_i;

    wire [15:0] rdata_a;
    wire [15:0] rdata_b;
    wire [127:0] dut_regs_flat;

    io_regs dut (
        .clk_i(clk_i),
        .rst_n_i(rst_n_i),
        .we_i(we_i),
        .waddr_i(waddr_i),
        .wdata_i(wdata_i),
        .raddr_a_i(raddr_a_i),
        .raddr_b_i(raddr_b_i),
        .rdata_a_o(rdata_a),
        .rdata_b_o(rdata_b),
        .formal_regs_flat_o(dut_regs_flat)
    );

    // Independent reference register file.
    reg [15:0] ref_regs [0:7];
    wire [127:0] ref_regs_flat;
    integer i;
    genvar g;

    generate
        for (g = 0; g < 8; g = g + 1) begin: gen_ref_flat
            assign ref_regs_flat[g*16 +: 16] = ref_regs[g];
        end
    endgenerate

    initial assume (!rst_n_i);

    always @($global_clock) begin
        if (!rst_n_i) begin
            for (i = 0; i < 8; i = i + 1)
                ref_regs[i] <= 16'h0000;
        end
        else begin
            // Compare every DUT register against the independent model.
            assert (dut_regs_flat == ref_regs_flat);

            // Check both asynchronous read ports.
            assert (rdata_a == ref_regs[raddr_a_i]);
            assert (rdata_b == ref_regs[raddr_b_i]);

            // Model the DUT's synchronous write on the rising edge.
            if (!clk_i && we_i)
                ref_regs[waddr_i] <= wdata_i;
        end
    end

endmodule

`default_nettype wire
