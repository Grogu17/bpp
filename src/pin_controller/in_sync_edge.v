`default_nettype none
module in_sync_edge (
    input wire clk_i, input wire rst_n_i,
    input wire [15:0] in_raw_i,
    output reg [15:0] in_sync_o,
    output wire [15:0] rise_o, output wire [15:0] fall_o
);
    reg [15:0] sync_meta, prev;
    always @(posedge clk_i or negedge rst_n_i) begin
        if (!rst_n_i) begin sync_meta<=0; in_sync_o<=0; prev<=0; end
        else begin sync_meta<=in_raw_i; in_sync_o<=sync_meta; prev<=in_sync_o; end
    end
    assign rise_o = in_sync_o & ~prev;
    assign fall_o = ~in_sync_o & prev;
endmodule
`default_nettype wire
