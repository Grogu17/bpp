`default_nettype none
module io_csr (
    input wire clk_i, input wire rst_n_i,
    input wire csr_we_i, input wire [4:0] csr_addr_i, input wire [15:0] csr_wdata_i,
    input wire [15:0] tmr_count_i, input wire sh_busy_i,
    input wire ev_timeout_i, input wire ev_conflict_i, input wire ev_illegal_i, input wire ev_shift_err_i,
    output reg [15:0] csr_rdata_o,
    output wire [7:0] od_mask_o, output wire [15:0] sh_div_o,
    output wire [4:0] sh_cfg_o, output wire [14:0] sh_pins_o,
    output wire [15:0] tmr_cmp_o, output wire tmr_en_o, output wire tmr_periodic_o,
    output reg tmr_clear_o, output reg tmr_load_o, output reg [15:0] tmr_load_val_o,
    output reg timeout_clr_o
`ifdef FORMAL
    , output wire [3:0] formal_sticky_o
`endif
);
    reg [7:0] pin_od;
    reg [15:0] sh_div, tmr_cmp;
    reg [4:0] sh_cfg;
    reg [14:0] sh_pins;
    reg tmr_en, tmr_periodic;
    reg [3:0] sticky;
    assign od_mask_o=pin_od; assign sh_div_o=sh_div; assign sh_cfg_o=sh_cfg;
    assign sh_pins_o=sh_pins; assign tmr_cmp_o=tmr_cmp;
    assign tmr_en_o=tmr_en; assign tmr_periodic_o=tmr_periodic;

`ifdef FORMAL
    assign formal_sticky_o = sticky;
`endif
    always @* begin
        csr_rdata_o=16'h0000;
        case (csr_addr_i)
            5'h00: csr_rdata_o={8'h00,pin_od};
            5'h01: csr_rdata_o=sh_div;
            5'h02: csr_rdata_o={11'h000,sh_cfg};
            5'h03: csr_rdata_o={1'b0,sh_pins};
            5'h04: csr_rdata_o=tmr_cmp;
            5'h05: csr_rdata_o={13'h0,1'b0,tmr_periodic,tmr_en};
            5'h06: csr_rdata_o=tmr_count_i;
            5'h07: csr_rdata_o={11'h0,sh_busy_i,sticky};
            5'h1f: csr_rdata_o=16'h0001;
            default: csr_rdata_o=16'h0000;
        endcase
    end
    always @(posedge clk_i or negedge rst_n_i) begin
        if (!rst_n_i) begin
            pin_od<=0; sh_div<=16'd1; sh_cfg<=0; sh_pins<=15'h7fff;
            tmr_cmp<=0; tmr_en<=0; tmr_periodic<=0; sticky<=0;
            tmr_clear_o<=0; tmr_load_o<=0; tmr_load_val_o<=0; timeout_clr_o<=0;
        end else begin
            tmr_clear_o<=0; tmr_load_o<=0; timeout_clr_o<=0;
            if (ev_timeout_i) sticky[0]<=1'b1;
            if (ev_conflict_i) sticky[1]<=1'b1;
            if (ev_illegal_i) sticky[2]<=1'b1;
            if (ev_shift_err_i) sticky[3]<=1'b1;
            if (csr_we_i) case (csr_addr_i)
                5'h00: pin_od<=csr_wdata_i[7:0];
                5'h01: sh_div<=(csr_wdata_i==0) ? 16'd1 : csr_wdata_i;
                5'h02: sh_cfg<=csr_wdata_i[4:0];
                5'h03: sh_pins<=csr_wdata_i[14:0];
                5'h04: tmr_cmp<=csr_wdata_i;
                5'h05: begin tmr_en<=csr_wdata_i[0]; tmr_periodic<=csr_wdata_i[1]; if(csr_wdata_i[2]) tmr_clear_o<=1'b1; end
                5'h06: begin tmr_load_o<=1'b1; tmr_load_val_o<=csr_wdata_i; end
                5'h08: begin  // Hardware events take priority over simultaneous software clears.
                    if(csr_wdata_i[0] && !ev_timeout_i)
                    sticky[0] <= 1'b0;

                    if(csr_wdata_i[1] && !ev_conflict_i)
                    sticky[1] <= 1'b0;

                    if(csr_wdata_i[2] && !ev_illegal_i)
                    sticky[2] <= 1'b0;

                    if(csr_wdata_i[3] && !ev_shift_err_i)
                    sticky[3] <= 1'b0;

                    if(csr_wdata_i[0])
                    timeout_clr_o <= 1'b1;
                end
                default: ;
            endcase
        end
    end
endmodule
`default_nettype wire
