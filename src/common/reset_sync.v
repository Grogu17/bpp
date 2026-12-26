`default_nettype none
module reset_sync (
    input wire clk_i,
    input wire rst_n_i,
    output wire rst_n_o
`ifdef FORMAL
    , output wire [1:0] formal_sync_ff_o
`endif
);
    reg [1:0] sync_ff;
    always @(posedge clk_i or negedge rst_n_i) begin
        if (!rst_n_i) sync_ff <= 2'b00;
        else          sync_ff <= {sync_ff[0], 1'b1};
    end
    assign rst_n_o = sync_ff[1];

`ifdef FORMAL
    assign formal_sync_ff_o = sync_ff;
`endif
endmodule
`default_nettype wire
