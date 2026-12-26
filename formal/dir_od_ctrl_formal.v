`default_nettype none

module dir_od_ctrl_formal (
    input wire [7:0] uo_lat_i,
    input wire [7:0] uio_lat_i,
    input wire [7:0] dir_lat_i,
    input wire [7:0] od_mask_i,
    input wire [15:0] sh_drive_mask_i,
    input wire [15:0] sh_drive_val_i
);

    wire [7:0] uo_out_o;
    wire [7:0] uio_out_o;
    wire [7:0] uio_oe_o;

    wire [7:0] effective_uio_level =
        (uio_lat_i & ~sh_drive_mask_i[15:8]) |
        (sh_drive_val_i[15:8] & sh_drive_mask_i[15:8]);

    dir_od_ctrl dut (
        .uo_lat_i(uo_lat_i),
        .uio_lat_i(uio_lat_i),
        .dir_lat_i(dir_lat_i),
        .od_mask_i(od_mask_i),
        .sh_drive_mask_i(sh_drive_mask_i),
        .sh_drive_val_i(sh_drive_val_i),
        .uo_out_o(uo_out_o),
        .uio_out_o(uio_out_o),
        .uio_oe_o(uio_oe_o)
    );

    always @* begin
        // Open-drain pins must never present a HIGH output value.
        assert ((uio_out_o & od_mask_i) == 8'h00);

        // Open-drain pins must never actively drive a HIGH level.
        assert ((uio_oe_o & od_mask_i & effective_uio_level) == 8'h00);
    end

endmodule

`default_nettype wire
