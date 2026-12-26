`default_nettype none

module pin_ownership_formal (
    input wire [15:0] touch_mask_i,
    input wire [15:0] sh_claim_i,
    input wire [15:0] cpu_claim_i
);

    wire [15:0] grant_mask_o;
    wire conflict_o;

    localparam [15:0] RESERVED_MASK = 16'h0000;

    pin_ownership #(
        .RESERVED_MASK(RESERVED_MASK)
    ) dut (
        .touch_mask_i(touch_mask_i),
        .sh_claim_i(sh_claim_i),
        .cpu_claim_i(cpu_claim_i),
        .grant_mask_o(grant_mask_o),
        .conflict_o(conflict_o)
    );

    always @* begin
        // Granted pins must not be claimed by either engine.
        assert ((grant_mask_o & sh_claim_i) == 16'h0000);
        assert ((grant_mask_o & cpu_claim_i) == 16'h0000);

        // Every requested pin is granted unless claimed by SHIFT or CPU.
        assert (grant_mask_o ==
                (touch_mask_i & ~(sh_claim_i | cpu_claim_i | RESERVED_MASK)));

        // Conflict exactly reflects a requested pin claimed by SHIFT or CPU.
        assert (conflict_o ==
                (|(touch_mask_i & (sh_claim_i | cpu_claim_i | RESERVED_MASK))));
    end

endmodule

`default_nettype wire
