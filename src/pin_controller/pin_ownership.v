`default_nettype none
module pin_ownership #(
    parameter [15:0] RESERVED_MASK = 16'h0000
) (
    input wire [15:0] touch_mask_i,
    input wire [15:0] sh_claim_i,
    input wire [15:0] cpu_claim_i,
    output wire [15:0] grant_mask_o,
    output wire conflict_o
);
    wire [15:0] claimed = sh_claim_i | cpu_claim_i | RESERVED_MASK;
    assign grant_mask_o = touch_mask_i & ~claimed;
    assign conflict_o = |(touch_mask_i & claimed);
endmodule
`default_nettype wire
