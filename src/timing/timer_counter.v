`default_nettype none
module timer_counter (
    input wire clk_i, input wire rst_n_i,
    input wire enable_i, input wire clear_i, input wire load_i,
    input wire [15:0] load_value_i, input wire [15:0] compare_value_i,
    input wire periodic_i, input wire timeout_clr_i,
    output reg [15:0] count_o, output reg match_o, output reg timeout_o
);
    always @(posedge clk_i or negedge rst_n_i) begin
        if (!rst_n_i) begin count_o<=0; match_o<=0; timeout_o<=0; end
        else begin
            match_o <= 1'b0;
            if (timeout_clr_i) timeout_o <= 1'b0;
            if (clear_i) count_o <= 16'h0000;
            else if (load_i) count_o <= load_value_i;
            else if (enable_i) begin
                if (count_o == compare_value_i) begin
                    match_o <= 1'b1;
                    timeout_o <= 1'b1;
                    if (periodic_i) count_o <= 16'h0000;
                    else count_o <= count_o + 16'h0001;
                end else count_o <= count_o + 16'h0001;
            end
        end
    end
endmodule
`default_nettype wire
