`default_nettype none

module pin_map_formal (
    input wire [14:0] sh_pins_i,
    input wire [15:0] in_sync_i,
    input wire [15:0] out_lvl_i,
    input wire [7:0] dir_lat_i,
    input wire [15:0] rise_i,
    input wire [15:0] fall_i,
    input wire shift_active_i,
    input wire sclk_active_i,
    input wire dout_active_i,
    input wire sclk_val_i,
    input wire dout_val_i,
    input wire [4:0] rd_idx_i
);

    wire [15:0] sh_drive_mask_o;
    wire [15:0] sh_drive_val_o;
    wire sh_din_o;
    wire sh_sclk_in_o;
    wire rd_level_o;
    wire rd_rise_o;
    wire rd_fall_o;
    wire cfg_err_o;

    wire [4:0] sclk_pin = sh_pins_i[4:0];
    wire [4:0] dout_pin = sh_pins_i[9:5];
    wire [4:0] din_pin  = sh_pins_i[14:10];

    wire valid_sclk =
        ((sclk_pin >= 8 && sclk_pin <= 15) ||
         (sclk_pin >= 16 && sclk_pin <= 23));

    wire valid_dout =
        ((dout_pin >= 8 && dout_pin <= 15) ||
         (dout_pin >= 16 && dout_pin <= 23));

    wire valid_din =
        (din_pin <= 7) ||
        (din_pin >= 16 && din_pin <= 23);

    pin_map dut (
        .sh_pins_i(sh_pins_i),
        .in_sync_i(in_sync_i),
        .out_lvl_i(out_lvl_i),
        .dir_lat_i(dir_lat_i),
        .rise_i(rise_i),
        .fall_i(fall_i),
        .shift_active_i(shift_active_i),
        .sclk_active_i(sclk_active_i),
        .dout_active_i(dout_active_i),
        .sclk_val_i(sclk_val_i),
        .dout_val_i(dout_val_i),
        .rd_idx_i(rd_idx_i),
        .sh_drive_mask_o(sh_drive_mask_o),
        .sh_drive_val_o(sh_drive_val_o),
        .sh_din_o(sh_din_o),
        .sh_sclk_in_o(sh_sclk_in_o),
        .rd_level_o(rd_level_o),
        .rd_rise_o(rd_rise_o),
        .rd_fall_o(rd_fall_o),
        .cfg_err_o(cfg_err_o)
    );

    always @* begin
        // P15 maps to drive-mask bit 7 and is valid for SCLK/DOUT.
        assert (sh_drive_mask_o[7] ==
            ((sclk_active_i && sclk_pin == 15) ||
             (dout_active_i && dout_pin == 15)));

        // Drive values must only be asserted on selected drive pins.
        assert ((sh_drive_val_o & ~sh_drive_mask_o) == 16'h0000);

        // Invalid active SCLK configuration must report an error.
        if (sclk_active_i && !valid_sclk)
            assert (cfg_err_o);

        // Invalid active DOUT configuration must report an error.
        if (dout_active_i && !valid_dout)
            assert (cfg_err_o);

        // Invalid active DIN configuration must report an error.
        if (shift_active_i && !valid_din)
            assert (cfg_err_o);

        // DIN on an output-configured UIO pin must report an error.
        if (shift_active_i && din_pin >= 16 && din_pin <= 23 &&
            dir_lat_i[din_pin-16])
            assert (cfg_err_o);

        // SCLK and DOUT cannot use the same physical pin simultaneously.
        if (sclk_active_i && dout_active_i &&
            sclk_pin == dout_pin)
            assert (cfg_err_o);
    end

endmodule

`default_nettype wire
