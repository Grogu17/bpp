`default_nettype none
module io_regs (
    input wire clk_i, input wire rst_n_i,
    input wire we_i, input wire [2:0] waddr_i, input wire [15:0] wdata_i,
    input wire [2:0] raddr_a_i, input wire [2:0] raddr_b_i,
    output wire [15:0] rdata_a_o, output wire [15:0] rdata_b_o
);
    reg [15:0] regs [0:7];
    integer i;
    always @(posedge clk_i or negedge rst_n_i) begin
        if (!rst_n_i) for (i=0; i<8; i=i+1) regs[i] <= 16'h0000;
        else if (we_i) regs[waddr_i] <= wdata_i;
    end
    assign rdata_a_o = regs[raddr_a_i];
    assign rdata_b_o = regs[raddr_b_i];
endmodule
`default_nettype wire
