`default_nettype none

module io_csr_formal (
    input wire rst_n_i,
    input wire csr_we_i,
    input wire [4:0] csr_addr_i,
    input wire [15:0] csr_wdata_i,
    input wire [15:0] tmr_count_i,
    input wire sh_busy_i,
    input wire ev_timeout_i,
    input wire ev_conflict_i,
    input wire ev_illegal_i,
    input wire ev_shift_err_i
);

    (* gclk *) reg clk_i = 1'b0;

    always @($global_clock)
        clk_i <= !clk_i;

    wire [15:0] csr_rdata;
    wire [7:0] od_mask;
    wire [15:0] sh_div;
    wire [4:0] sh_cfg;
    wire [14:0] sh_pins;
    wire [15:0] tmr_cmp;
    wire tmr_en;
    wire tmr_periodic;
    wire tmr_clear;
    wire tmr_load;
    wire [15:0] tmr_load_val;
    wire timeout_clr;
    wire [3:0] dut_sticky;

    io_csr dut (
        .clk_i(clk_i),
        .rst_n_i(rst_n_i),
        .csr_we_i(csr_we_i),
        .csr_addr_i(csr_addr_i),
        .csr_wdata_i(csr_wdata_i),
        .tmr_count_i(tmr_count_i),
        .sh_busy_i(sh_busy_i),
        .ev_timeout_i(ev_timeout_i),
        .ev_conflict_i(ev_conflict_i),
        .ev_illegal_i(ev_illegal_i),
        .ev_shift_err_i(ev_shift_err_i),
        .csr_rdata_o(csr_rdata),
        .od_mask_o(od_mask),
        .sh_div_o(sh_div),
        .sh_cfg_o(sh_cfg),
        .sh_pins_o(sh_pins),
        .tmr_cmp_o(tmr_cmp),
        .tmr_en_o(tmr_en),
        .tmr_periodic_o(tmr_periodic),
        .tmr_clear_o(tmr_clear),
        .tmr_load_o(tmr_load),
        .tmr_load_val_o(tmr_load_val),
        .timeout_clr_o(timeout_clr),
        .formal_sticky_o(dut_sticky)
    );

    // Independent reference state.
    reg [7:0] ref_pin_od;
    reg [15:0] ref_sh_div;
    reg [4:0] ref_sh_cfg;
    reg [14:0] ref_sh_pins;
    reg [15:0] ref_tmr_cmp;
    reg ref_tmr_en;
    reg ref_tmr_periodic;
    reg [3:0] ref_sticky;

    reg ref_tmr_clear;
    reg ref_tmr_load;
    reg [15:0] ref_tmr_load_val;
    reg ref_timeout_clr;

    reg [15:0] expected_rdata;

    initial assume (!rst_n_i);

    // Independent combinational readback model.
    always @* begin
        expected_rdata = 16'h0000;
        case (csr_addr_i)
            5'h00: expected_rdata = {8'h00, ref_pin_od};
            5'h01: expected_rdata = ref_sh_div;
            5'h02: expected_rdata = {11'h000, ref_sh_cfg};
            5'h03: expected_rdata = {1'b0, ref_sh_pins};
            5'h04: expected_rdata = ref_tmr_cmp;
            5'h05: expected_rdata = {
                13'h0000, 1'b0, ref_tmr_periodic, ref_tmr_en
            };
            5'h06: expected_rdata = tmr_count_i;
            5'h07: expected_rdata = {
                11'h000, sh_busy_i, ref_sticky
            };
            5'h1f: expected_rdata = 16'h0001;
            default: expected_rdata = 16'h0000;
        endcase
    end

    // Reference sequential model and output comparisons.
    always @($global_clock) begin
        if (!rst_n_i) begin
            ref_pin_od       <= 8'h00;
            ref_sh_div       <= 16'h0001;
            ref_sh_cfg       <= 5'h00;
            ref_sh_pins      <= 15'h7fff;
            ref_tmr_cmp      <= 16'h0000;
            ref_tmr_en       <= 1'b0;
            ref_tmr_periodic <= 1'b0;
            ref_sticky       <= 4'h0;

            ref_tmr_clear    <= 1'b0;
            ref_tmr_load     <= 1'b0;
            ref_tmr_load_val <= 16'h0000;
            ref_timeout_clr  <= 1'b0;

            assert (od_mask == 8'h00);
            assert (sh_div == 16'h0001);
            assert (sh_cfg == 5'h00);
            assert (sh_pins == 15'h7fff);
            assert (tmr_cmp == 16'h0000);
            assert (!tmr_en);
            assert (!tmr_periodic);
            assert (!tmr_clear);
            assert (!tmr_load);
            assert (tmr_load_val == 16'h0000);
            assert (!timeout_clr);
        end
        else if (!clk_i) begin
            // Default one-cycle pulse behaviour.
            ref_tmr_clear   <= 1'b0;
            ref_tmr_load    <= 1'b0;
            ref_timeout_clr <= 1'b0;

            // Hardware events set sticky flags.
            // A simultaneous software clear cannot override an event.
            if (ev_timeout_i)
                ref_sticky[0] <= 1'b1;
            else if (csr_we_i && csr_addr_i == 5'h08 &&
                     csr_wdata_i[0])
                ref_sticky[0] <= 1'b0;

            if (ev_conflict_i)
                ref_sticky[1] <= 1'b1;
            else if (csr_we_i && csr_addr_i == 5'h08 &&
                     csr_wdata_i[1])
                ref_sticky[1] <= 1'b0;

            if (ev_illegal_i)
                ref_sticky[2] <= 1'b1;
            else if (csr_we_i && csr_addr_i == 5'h08 &&
                     csr_wdata_i[2])
                ref_sticky[2] <= 1'b0;

            if (ev_shift_err_i)
                ref_sticky[3] <= 1'b1;
            else if (csr_we_i && csr_addr_i == 5'h08 &&
                     csr_wdata_i[3])
                ref_sticky[3] <= 1'b0;

            if (csr_we_i) begin
                case (csr_addr_i)
                    5'h00: ref_pin_od <= csr_wdata_i[7:0];

                    5'h01:
                        ref_sh_div <= (csr_wdata_i == 16'h0000)
                                    ? 16'h0001 : csr_wdata_i;

                    5'h02: ref_sh_cfg <= csr_wdata_i[4:0];
                    5'h03: ref_sh_pins <= csr_wdata_i[14:0];
                    5'h04: ref_tmr_cmp <= csr_wdata_i;

                    5'h05: begin
                        ref_tmr_en       <= csr_wdata_i[0];
                        ref_tmr_periodic <= csr_wdata_i[1];
                        if (csr_wdata_i[2])
                            ref_tmr_clear <= 1'b1;
                    end

                    5'h06: begin
                        ref_tmr_load     <= 1'b1;
                        ref_tmr_load_val <= csr_wdata_i;
                    end

                    5'h08: begin
                        if (csr_wdata_i[0])
                            ref_timeout_clr <= 1'b1;
                    end

                    default: ;
                endcase
            end
        end

        // Compare settled state and combinational readback.
        if (rst_n_i && clk_i) begin
            assert (od_mask == ref_pin_od);
            assert (sh_div == ref_sh_div);
            assert (sh_cfg == ref_sh_cfg);
            assert (sh_pins == ref_sh_pins);
            assert (tmr_cmp == ref_tmr_cmp);
            assert (tmr_en == ref_tmr_en);
            assert (tmr_periodic == ref_tmr_periodic);
            assert (tmr_clear == ref_tmr_clear);
            assert (tmr_load == ref_tmr_load);
            assert (tmr_load_val == ref_tmr_load_val);
            assert (timeout_clr == ref_timeout_clr);
            assert (dut_sticky == ref_sticky);
            assert (csr_rdata == expected_rdata);
        end
    end

endmodule

`default_nettype wire
