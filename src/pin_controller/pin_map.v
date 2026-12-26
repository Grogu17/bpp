`default_nettype none
module pin_map (
    input wire [14:0] sh_pins_i,
    input wire [15:0] in_sync_i, input wire [15:0] out_lvl_i,
    input wire [7:0] dir_lat_i,
    input wire [15:0] rise_i, input wire [15:0] fall_i,
    input wire shift_active_i, input wire sclk_active_i, input wire dout_active_i,
    input wire sclk_val_i, input wire dout_val_i,
    input wire [4:0] rd_idx_i,
    output reg [15:0] sh_drive_mask_o, output reg [15:0] sh_drive_val_o,
    output reg sh_din_o, output reg sh_sclk_in_o,
    output reg rd_level_o, output reg rd_rise_o, output reg rd_fall_o,
    output reg cfg_err_o
);
    wire [4:0] sclk_pin = sh_pins_i[4:0];
    wire [4:0] dout_pin = sh_pins_i[9:5];
    wire [4:0] din_pin  = sh_pins_i[14:10];
    always @* begin
        sh_drive_mask_o = 16'h0000;
        sh_drive_val_o = 16'h0000;
        sh_din_o = 1'b1;
        sh_sclk_in_o = 1'b1;
        rd_level_o = 1'b0;
        rd_rise_o = 1'b0;
        rd_fall_o = 1'b0;
        cfg_err_o = 1'b0;
        if (sclk_active_i) begin
            if ((sclk_pin >= 8 && sclk_pin <= 15) || (sclk_pin >= 16 && sclk_pin <= 23)) begin
                sh_drive_mask_o[sclk_pin-8] = 1'b1;
                sh_drive_val_o[sclk_pin-8] = sclk_val_i;
            end else cfg_err_o = 1'b1;
        end
        if (dout_active_i) begin
            if ((dout_pin >= 8 && dout_pin <= 15) || (dout_pin >= 16 && dout_pin <= 23)) begin
                sh_drive_mask_o[dout_pin-8] = 1'b1;
                sh_drive_val_o[dout_pin-8] = dout_val_i;
            end else cfg_err_o = 1'b1;
        end
        if (shift_active_i) begin
            if (din_pin <= 7) sh_din_o = in_sync_i[din_pin[3:0]];
            else if (din_pin >= 16 && din_pin <= 23) begin
                sh_din_o = in_sync_i[{1'b1, din_pin[2:0]}];
                if (dir_lat_i[din_pin[2:0]]) cfg_err_o = 1'b1;
            end
            else cfg_err_o = 1'b1;
        end
        if (sclk_active_i) begin
            if (sclk_pin <= 7) sh_sclk_in_o = in_sync_i[sclk_pin[3:0]];
            else if (sclk_pin >= 16 && sclk_pin <= 23) sh_sclk_in_o = in_sync_i[{1'b1, sclk_pin[2:0]}];
            else if (sclk_pin >= 8 && sclk_pin <= 15) sh_sclk_in_o = out_lvl_i[sclk_pin-8];
            else cfg_err_o = 1'b1;
        end
        if (sclk_active_i && dout_active_i && (sclk_pin == dout_pin)) cfg_err_o = 1'b1;
        if (rd_idx_i <= 7) begin rd_level_o=in_sync_i[{1'b0, rd_idx_i[2:0]}]; rd_rise_o=rise_i[{1'b0, rd_idx_i[2:0]}]; rd_fall_o=fall_i[{1'b0, rd_idx_i[2:0]}]; end
        else if (rd_idx_i <= 15) begin rd_level_o=out_lvl_i[{1'b0, rd_idx_i[2:0]}]; end
        else if (rd_idx_i <= 23) begin rd_level_o=in_sync_i[{1'b1, rd_idx_i[2:0]}]; rd_rise_o=rise_i[{1'b1, rd_idx_i[2:0]}]; rd_fall_o=fall_i[{1'b1, rd_idx_i[2:0]}]; end
    end
endmodule
`default_nettype wire
