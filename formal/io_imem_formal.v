`default_nettype none

module io_imem_formal (
    input wire rst_n_i,
    input wire en_i,
    input wire we_i,
    input wire [1:0] addr_i,
    input wire [15:0] wdata_i
);

    (* gclk *) reg clk_i = 1'b0;

    always @($global_clock)
        clk_i <= !clk_i;

    wire [15:0] rdata_o;
    wire rvalid_o;
    wire [63:0] formal_mem_flat;

    io_imem #(
        .ADDR_W(2)
    ) dut (
        .clk_i(clk_i),
        .rst_n_i(rst_n_i),
        .en_i(en_i),
        .we_i(we_i),
        .addr_i(addr_i),
        .wdata_i(wdata_i),
        .rdata_o(rdata_o),
        .rvalid_o(rvalid_o),
        .formal_mem_flat_o(formal_mem_flat)
    );

    // Reference model: memory starts unknown.
    reg [15:0] expected_mem [0:3];
    reg [3:0] expected_valid = 4'b0000;

    reg expected_rvalid = 1'b0;
    reg [15:0] expected_rdata = 16'b0;
    reg expected_read_valid = 1'b0;

    reg seen_clock = 1'b0;

    // Memory consistency invariant: every written word matches the DUT.
    genvar check_i;
    generate
        for (check_i = 0; check_i < 4; check_i = check_i + 1) begin: gen_mem_invariant
            always @($global_clock) begin
                if (seen_clock && expected_valid[check_i])
                    assert (formal_mem_flat[check_i*16 +: 16] == expected_mem[check_i]);
            end
        end
    endgenerate

    // Start in reset to establish the initial read-valid state.
    initial assume (!rst_n_i);

    always @($global_clock) begin

        // Induction invariants: before the first clock edge,
        // no memory word or read-data value has been validated.
        if (!seen_clock) begin
            assert (expected_valid == 4'b0000);
            assert (expected_read_valid == 1'b0);
            assert (expected_rvalid == 1'b0);
        end

        // Read data is not reset, so its reference relationship
        // must remain valid even while reset is asserted.
        if (seen_clock && expected_read_valid)
            assert (rdata_o == expected_rdata);

        // Read-valid is asynchronously reset in the DUT.
        if (seen_clock && rst_n_i)
            assert (rvalid_o == expected_rvalid);

        // Asynchronous reset affects read-valid, not memory contents.
        if (!rst_n_i)
            assert (rvalid_o == 1'b0);

        // Model asynchronous reset independently of the clock.
        if (!rst_n_i)
            expected_rvalid <= 1'b0;
        else if (!clk_i)
            expected_rvalid <= en_i && !we_i;

        // Model the rising edge of the generated clock.
        if (!clk_i) begin

            // Memory reference model.
            // The memory itself is not reset in the DUT.
            if (en_i) begin
                if (we_i) begin
                    expected_mem[addr_i] <= wdata_i;
                    expected_valid[addr_i] <= 1'b1;
                end else begin
                    expected_rdata <= expected_mem[addr_i];
                    expected_read_valid <= expected_valid[addr_i];
                end
            end

            seen_clock <= 1'b1;
        end
    end

endmodule

`default_nettype wire
