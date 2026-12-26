`default_nettype none

module io_core_formal (
    input wire rst_n_i,
    input wire run_i,
    input wire start_i,
    input wire stop_i,

    input wire [15:0] instr_i,
    input wire imem_rvalid_i,

    input wire [15:0] rf_rdata_a_i,
    input wire [15:0] rf_rdata_b_i,
    input wire [15:0] csr_rdata_i,

    input wire pin_rd_level_i,
    input wire pin_rd_rise_i,
    input wire pin_rd_fall_i,
    input wire [15:0] port_data_i,

    input wire dly_busy_i,
    input wire tmr_timeout_i,

    input wire [15:0] sh_rx_data_i,
    input wire sh_busy_i,
    input wire sh_done_i,
    input wire sh_error_i,
    input wire sh_rx_writeback_i
);

    (* gclk *) reg clk_i = 1'b0;

    always @($global_clock)
        clk_i <= !clk_i;

    localparam integer ADDR_W = 3;
    localparam [ADDR_W:0] IMEM_DEPTH = (1 << ADDR_W);

    wire busy;
    wire done;
    wire error;

    wire [1:0] formal_state;
    wire [ADDR_W:0] formal_pc;
    wire formal_fetch_pending;
    wire formal_imem_en;
    wire [ADDR_W-1:0] formal_imem_addr;
    wire [2:0] formal_shift_rd;
    wire rf_we;
    wire [2:0] rf_waddr;
    wire [15:0] rf_wdata;

    io_core #(
        .ADDR_W(ADDR_W)
    ) dut (
        .clk_i(clk_i),
        .rst_n_i(rst_n_i),

        .run_i(run_i),
        .start_i(start_i),
        .stop_i(stop_i),

        .busy_o(busy),
        .done_o(done),
        .error_o(error),

        .instr_i(instr_i),
        .imem_rvalid_i(imem_rvalid_i),
        .rf_we_o(rf_we),
        .rf_waddr_o(rf_waddr),
        .rf_wdata_o(rf_wdata),

        .rf_rdata_a_i(rf_rdata_a_i),
        .rf_rdata_b_i(rf_rdata_b_i),
        .csr_rdata_i(csr_rdata_i),

        .pin_rd_level_i(pin_rd_level_i),
        .pin_rd_rise_i(pin_rd_rise_i),
        .pin_rd_fall_i(pin_rd_fall_i),
        .port_data_i(port_data_i),

        .dly_busy_i(dly_busy_i),
        .tmr_timeout_i(tmr_timeout_i),

        .sh_rx_data_i(sh_rx_data_i),
        .sh_rx_writeback_i(sh_rx_writeback_i),
        .sh_busy_i(sh_busy_i),
        .sh_done_i(sh_done_i),
        .sh_error_i(sh_error_i),

        .formal_state_o(formal_state),
        .formal_pc_o(formal_pc),
        .formal_fetch_pending_o(formal_fetch_pending),
        .formal_imem_en_o(formal_imem_en),
        .formal_imem_addr_o(formal_imem_addr),
        .formal_shift_rd_o(formal_shift_rd)
    );

    initial assume (!rst_n_i);

    always @($global_clock) begin
        if (!rst_n_i) begin
            assert (formal_state == 2'd0);
            assert (formal_pc == 0);
            assert (!formal_fetch_pending);
            assert (!busy);
            assert (!done);
            assert (!error);
        end
        else begin
            // The program counter may reach the depth sentinel,
            // but must never exceed it.
            assert (formal_pc <= IMEM_DEPTH);

            // A pending memory request belongs to the FETCH state.
            if (formal_fetch_pending)
                assert (formal_state == 2'd0);

            // A memory enable is valid only for a pending fetch.
            if (formal_imem_en) begin
                assert (formal_fetch_pending);
                assert (formal_state == 2'd0);
                assert (formal_imem_addr < IMEM_DEPTH);
            end

            // Execution cannot be simultaneously busy and complete.
            assert (!(busy && done));

`ifdef FORMAL_COVER
            // Successful SHIFT completion with received-data writeback.
            cover (
                formal_state == 2'd3 && busy &&
                run_i && !start_i && !stop_i &&
                sh_done_i && !sh_busy_i &&
                !sh_error_i && sh_rx_writeback_i
            );

            // Successful SHIFT completion without received-data writeback.
            cover (
                formal_state == 2'd3 && busy &&
                run_i && !start_i && !stop_i &&
                sh_done_i && !sh_busy_i &&
                !sh_error_i && !sh_rx_writeback_i
            );

            // Failed SHIFT completion.
            cover (
                formal_state == 2'd3 && busy &&
                run_i && !start_i && !stop_i &&
                sh_done_i && !sh_busy_i && sh_error_i
            );
`endif
        end
    end

endmodule

`default_nettype wire
