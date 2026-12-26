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
    output reg [15:0] rdata_o,
    output reg rvalid_o
`ifdef FORMAL
    , output wire [((1 << ADDR_W)*16)-1:0] formal_mem_flat_o
`endif
);
    localparam integer DEPTH = (1 << ADDR_W);
    reg [15:0] mem [0:DEPTH-1];

`ifdef FORMAL
    // Verification-only visibility of every memory word.
    genvar formal_i;
    generate
        for (formal_i = 0; formal_i < DEPTH; formal_i = formal_i + 1) begin: gen_formal_mem
            assign formal_mem_flat_o[formal_i*16 +: 16] = mem[formal_i];
        end
    endgenerate
`endif

    always @(posedge clk_i or negedge rst_n_i) begin
        if (!rst_n_i) rvalid_o <= 1'b0;
        else rvalid_o <= en_i && !we_i;
    end
    always @(posedge clk_i) begin
        if (en_i) begin
            if (we_i) mem[addr_i] <= wdata_i;
            else      rdata_o <= mem[addr_i];
        end
    end
endmodule
`default_nettype wire
