`default_nettype none
module dir_od_ctrl (
    input wire [7:0] uo_lat_i, input wire [7:0] uio_lat_i,
    input wire [7:0] dir_lat_i, input wire [7:0] od_mask_i,
    input wire [15:0] sh_drive_mask_i, input wire [15:0] sh_drive_val_i,
    output wire [7:0] uo_out_o, output wire [7:0] uio_out_o,
    output wire [7:0] uio_oe_o
);
    wire [7:0] uio_level = sh_drive_mask_i[15:8] ? 8'h00 : uio_lat_i;
    wire [7:0] uio_shift_level = (uio_lat_i & ~sh_drive_mask_i[15:8]) | (sh_drive_val_i[15:8] & sh_drive_mask_i[15:8]);
    wire [7:0] uo_shift_level = (uo_lat_i & ~sh_drive_mask_i[7:0]) | (sh_drive_val_i[7:0] & sh_drive_mask_i[7:0]);
    wire [7:0] drive_en = dir_lat_i | sh_drive_mask_i[15:8];
    assign uo_out_o = uo_shift_level;
    assign uio_out_o = uio_shift_level & ~od_mask_i;
    assign uio_oe_o = (drive_en & ~od_mask_i) | (drive_en & od_mask_i & ~uio_shift_level);
endmodule
`default_nettype wire
