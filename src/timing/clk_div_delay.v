`default_nettype none
module clk_div_delay (
    input wire clk_i, input wire rst_n_i,
    input wire [15:0] div_i, input wire tick_restart_i,
    output reg tick_o,
    input wire delay_start_i, input wire [15:0] delay_cycles_i,
    output wire delay_busy_o
`ifdef FORMAL
    , output wire [15:0] formal_div_count_o
    , output wire [15:0] formal_delay_count_o
    , output wire formal_delay_busy_o
`endif
);
    reg [15:0] div_count, delay_count;
    reg delay_busy;
    assign delay_busy_o = delay_busy;

`ifdef FORMAL
    assign formal_div_count_o = div_count;
    assign formal_delay_count_o = delay_count;
    assign formal_delay_busy_o = delay_busy;
`endif
    always @(posedge clk_i or negedge rst_n_i) begin
        if (!rst_n_i) begin div_count<=0; tick_o<=0; delay_count<=0; delay_busy<=0; end
        else begin
            tick_o <= 1'b0;
            if (tick_restart_i) div_count <= 0;
            else if (div_count >= div_i) begin div_count<=0; tick_o<=1'b1; end
            else div_count <= div_count + 1'b1;
            if (delay_start_i) begin
                if (delay_cycles_i == 0) begin delay_busy<=0; delay_count<=0; end
                else begin delay_busy<=1; delay_count<=delay_cycles_i; end
            end else if (delay_busy) begin
                if (delay_count <= 1) begin delay_count<=0; delay_busy<=0; end
                else delay_count<=delay_count-1'b1;
            end
        end
    end
endmodule
`default_nettype wire
