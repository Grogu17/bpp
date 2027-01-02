`default_nettype none

module io_imem #(
    parameter integer ADDR_W = 8
) (
    input wire clk_i,
    input wire rst_n_i,
    input wire en_i,
    input wire we_i,
    input wire [ADDR_W-1:0] addr_i,
    input wire [15:0] wdata_i,
    output wire [15:0] rdata_o,
    output reg rvalid_o
`ifdef FORMAL
    , output wire [((1 << ADDR_W)*16)-1:0] formal_mem_flat_o
`endif
);

    localparam integer DEPTH = (1 << ADDR_W);

`ifdef FORMAL

    // Keep the original inferred memory for formal verification.
    reg [15:0] mem [0:DEPTH-1];
    reg [15:0] rdata_reg;

    assign rdata_o = rdata_reg;

    // Verification-only visibility of every memory word.
    genvar formal_i;
    generate
        for (formal_i = 0; formal_i < DEPTH; formal_i = formal_i + 1) begin: gen_formal_mem
            assign formal_mem_flat_o[formal_i*16 +: 16] = mem[formal_i];
        end
    endgenerate

    always @(posedge clk_i) begin
        if (en_i) begin
            if (we_i) mem[addr_i] <= wdata_i;
            else      rdata_reg <= mem[addr_i];
        end
    end

`else

    generate
        if (ADDR_W == 8) begin: gen_sram

            // Physical IHP 256 x 16 SRAM.
            RM_IHPSG13_1P_256x16_c2_bm_bist u_imem_sram (
                .A_CLK       (clk_i),
                .A_MEN       (en_i),
                .A_WEN       (we_i),
                .A_REN       (~we_i),
                .A_ADDR      (addr_i),
                .A_DIN       (wdata_i),
                .A_DLY       (1'b1),
                .A_DOUT      (rdata_o),
                .A_BM        (16'hFFFF),

                // BIST is not used by this design.
                .A_BIST_CLK  (1'b0),
                .A_BIST_EN   (1'b0),
                .A_BIST_MEN  (1'b0),
                .A_BIST_WEN  (1'b0),
                .A_BIST_REN  (1'b0),
                .A_BIST_ADDR (8'h00),
                .A_BIST_DIN  (16'h0000),
                .A_BIST_BM   (16'h0000)
            );

        end else begin: gen_inferred

            // Preserve support for non-8-bit configurations.
            reg [15:0] mem [0:DEPTH-1];
            reg [15:0] rdata_reg;

            assign rdata_o = rdata_reg;

            always @(posedge clk_i) begin
                if (en_i) begin
                    if (we_i) mem[addr_i] <= wdata_i;
                    else      rdata_reg <= mem[addr_i];
                end
            end

        end
    endgenerate

`endif

    // Preserve the original read-valid timing and reset behaviour.
    always @(posedge clk_i or negedge rst_n_i) begin
        if (!rst_n_i) rvalid_o <= 1'b0;
        else          rvalid_o <= en_i && !we_i;
    end

endmodule

`default_nettype wire
