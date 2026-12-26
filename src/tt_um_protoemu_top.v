`default_nettype none
module tt_um_protoemu_top #(
    parameter integer ADDR_W=8,
    parameter integer CPU_PRESENT=0
) (
    input wire [7:0] ui_in, output wire [7:0] uo_out,
    input wire [7:0] uio_in, output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input wire ena, input wire clk, input wire rst_n
);
    wire rst_n_s, eng_rst_n;
    reset_sync u_reset_sync(.clk_i(clk),.rst_n_i(rst_n),.rst_n_o(rst_n_s));
    wire load_mode,exec_mode,io_start,io_stop,soft_reset;
    wire valid_io,valid_cpu,cmd_rejected;
    wire [2:0] mode_status;
    wire cpu_start_unused, cpu_stop_unused;
    reg eng_reset_reg;
    always @(posedge clk or negedge rst_n_s) begin
        if(!rst_n_s) eng_reset_reg<=1'b0;
        else eng_reset_reg<=~soft_reset;
    end
    assign eng_rst_n=eng_reset_reg;
    wire loader_miso,cs_active;
    wire mem_we,mem_rd,mem_target;
    wire [ADDR_W-1:0] mem_addr;
    wire [15:0] mem_wdata,mem_rdata;
    wire imem_rvalid;
    wire shift_error;
    wire commit_io,commit_cpu,cmd_start,cmd_stop,cmd_reset;
    wire io_busy,io_done,io_error;
    wire [5:0] status_live={valid_io,valid_cpu,exec_mode,io_busy,io_done,io_error};
    spi_loader #(.ADDR_W(ADDR_W)) u_loader(
        .clk_i(clk),.rst_n_i(rst_n_s),.sck_i(ui_in[0]),.cs_n_i(ui_in[1]),.mosi_i(ui_in[2]),
        .miso_o(loader_miso),.exec_mode_i(exec_mode),.status_live_i(status_live),.cmd_rejected_i(cmd_rejected),
        .mem_we_o(mem_we),.mem_rd_o(mem_rd),.mem_target_o(mem_target),.mem_addr_o(mem_addr),.mem_wdata_o(mem_wdata),
        .mem_rdata_i(mem_rdata),.mem_rvalid_i(imem_rvalid),
        .commit_io_o(commit_io),.commit_cpu_o(commit_cpu),
        .cmd_start_o(cmd_start),.cmd_stop_o(cmd_stop),.cmd_reset_o(cmd_reset),.cs_active_o(cs_active));
    load_exec_ctrl #(.CPU_PRESENT(CPU_PRESENT)) u_mode(
        .clk_i(clk),.rst_n_i(rst_n_s),.commit_io_i(commit_io),.commit_cpu_i(commit_cpu),
        .cmd_start_i(cmd_start),.cmd_stop_i(cmd_stop),.cmd_reset_i(cmd_reset),.mem_we_i(mem_we),.mem_target_i(mem_target),
        .io_busy_i(io_busy),.io_done_i(io_done),.io_error_i(io_error),.load_mode_o(load_mode),.exec_mode_o(exec_mode),
        .io_start_o(io_start),.io_stop_o(io_stop),.soft_reset_o(soft_reset),.cpu_start_o(cpu_start_unused),.cpu_stop_o(cpu_stop_unused),
        .program_valid_io_o(valid_io),.program_valid_cpu_o(valid_cpu),.cmd_rejected_o(cmd_rejected),.status_o(mode_status));
    wire imem_en_core;
    wire [ADDR_W-1:0] imem_addr_core;
    wire [15:0] imem_rdata;
    wire imem_en_mux = load_mode ? (mem_we|mem_rd) : imem_en_core;
    wire imem_we_mux = load_mode && mem_we;
    wire [ADDR_W-1:0] imem_addr_mux = load_mode ? mem_addr : imem_addr_core;
    io_imem #(.ADDR_W(ADDR_W)) u_imem(.clk_i(clk),.rst_n_i(rst_n_s),.en_i(imem_en_mux),.we_i(imem_we_mux),.addr_i(imem_addr_mux),.wdata_i(mem_wdata),.rdata_o(imem_rdata),.rvalid_o(imem_rvalid));
    assign mem_rdata=imem_rdata;
    wire [2:0] rf_wa,rf_ra,rf_rb; wire rf_we; wire [15:0] rf_wd,rf_da,rf_db;
    wire csr_we; wire [4:0] csr_addr; wire [15:0] csr_wd,csr_rd;
    wire [7:0] od_mask; wire [15:0] sh_div,tmr_cmp; wire [4:0] sh_cfg; wire [14:0] sh_pins;
    wire tmr_en,tmr_periodic,tmr_clear,tmr_load,timeout_clr; wire [15:0] tmr_load_val,tmr_count; wire tmr_match,tmr_timeout;
    wire ev_illegal,ev_timeout;
    wire pin_conflict;
    wire sh_sclk,sh_dout,sh_sclk_active,sh_dout_active;
    wire pin_wr_valid; wire [1:0] pin_wr_port,pin_wr_op; wire [7:0] pin_wr_data;
    wire [4:0] pin_rd_idx; wire pin_rd_level,pin_rd_rise,pin_rd_fall; wire [1:0] port_sel; wire [15:0] port_data;
    wire dly_start,dly_busy; wire [15:0] dly_cycles; wire sh_start,sh_abort,sh_dir,sh_msb; wire [3:0] sh_width; wire [15:0] sh_tx,sh_rx; wire sh_busy,sh_done,sh_error;
    io_regs u_regs(.clk_i(clk),.rst_n_i(eng_rst_n),.we_i(rf_we),.waddr_i(rf_wa),.wdata_i(rf_wd),.raddr_a_i(rf_ra),.raddr_b_i(rf_rb),.rdata_a_o(rf_da),.rdata_b_o(rf_db));
    io_csr u_csr(.clk_i(clk),.rst_n_i(eng_rst_n),.csr_we_i(csr_we),.csr_addr_i(csr_addr),.csr_wdata_i(csr_wd),.tmr_count_i(tmr_count),.sh_busy_i(sh_busy),
        .ev_timeout_i(ev_timeout),.ev_conflict_i(pin_conflict),.ev_illegal_i(ev_illegal),.ev_shift_err_i(shift_error),.csr_rdata_o(csr_rd),
        .od_mask_o(od_mask),.sh_div_o(sh_div),.sh_cfg_o(sh_cfg),.sh_pins_o(sh_pins),.tmr_cmp_o(tmr_cmp),.tmr_en_o(tmr_en),.tmr_periodic_o(tmr_periodic),
        .tmr_clear_o(tmr_clear),.tmr_load_o(tmr_load),.tmr_load_val_o(tmr_load_val),.timeout_clr_o(timeout_clr));
    timer_counter u_timer(.clk_i(clk),.rst_n_i(eng_rst_n),.enable_i(tmr_en),.clear_i(tmr_clear),.load_i(tmr_load),.load_value_i(tmr_load_val),
        .compare_value_i(tmr_cmp),.periodic_i(tmr_periodic),.timeout_clr_i(timeout_clr),.count_o(tmr_count),.match_o(tmr_match),.timeout_o(tmr_timeout));
    wire tick; wire tick_restart;
    clk_div_delay u_timing(.clk_i(clk),.rst_n_i(eng_rst_n),.div_i(sh_div),.tick_restart_i(tick_restart),.tick_o(tick),.delay_start_i(dly_start),.delay_cycles_i(dly_cycles),.delay_busy_o(dly_busy));
    wire [15:0] in_sync,rise,fall;
    in_sync_edge u_input_sync(.clk_i(clk),.rst_n_i(eng_rst_n),.in_raw_i({uio_in,ui_in}),.in_sync_o(in_sync),.rise_o(rise),.fall_o(fall));
    wire [7:0] uo_lat,uio_lat,dir_lat; wire [15:0] touch_mask,grant_mask;
    wire [15:0] sh_drive_mask,sh_drive_val; wire sh_din,sh_sclk_in; wire cfg_err;
    reg cfg_err_latched;
    assign shift_error = sh_error | cfg_err | cfg_err_latched;

    always @(posedge clk or negedge eng_rst_n) begin
        if (!eng_rst_n)
            cfg_err_latched <= 1'b0;
        else if (sh_start)
            cfg_err_latched <= 1'b0;
        else if (sh_done && !sh_busy)
            cfg_err_latched <= 1'b0;
        else if (cfg_err)
            cfg_err_latched <= 1'b1;
    end

    pin_map u_pin_map(.sh_pins_i(sh_pins),.in_sync_i(in_sync),.out_lvl_i({uio_lat,uo_lat}),.dir_lat_i(dir_lat),.rise_i(rise),.fall_i(fall),
        .shift_active_i(sh_busy && (!sh_cfg[0] || sh_dir)),.sclk_active_i(sh_sclk_active),.dout_active_i(sh_dout_active),.sclk_val_i(sh_sclk),.dout_val_i(sh_dout),.rd_idx_i(pin_rd_idx),
        .sh_drive_mask_o(sh_drive_mask),.sh_drive_val_o(sh_drive_val),.sh_din_o(sh_din),.sh_sclk_in_o(sh_sclk_in),
        .rd_level_o(pin_rd_level),.rd_rise_o(pin_rd_rise),.rd_fall_o(pin_rd_fall),.cfg_err_o(cfg_err));
    pin_ownership u_ownership(.touch_mask_i(touch_mask),.sh_claim_i(sh_drive_mask),.cpu_claim_i(16'h0),.grant_mask_o(grant_mask),.conflict_o(pin_conflict));
    out_latches u_latches(.clk_i(clk),.rst_n_i(eng_rst_n),.wr_valid_i(pin_wr_valid),.wr_port_i(pin_wr_port),.wr_op_i(pin_wr_op),.wr_data_i(pin_wr_data),.grant_mask_i(grant_mask),
        .touch_mask_o(touch_mask),.uo_lat_o(uo_lat),.uio_lat_o(uio_lat),.dir_lat_o(dir_lat));
    wire [7:0] uo_pin,uio_pin,uio_oe_pin;
    dir_od_ctrl u_pin_drive(.uo_lat_i(uo_lat),.uio_lat_i(uio_lat),.dir_lat_i(dir_lat),.od_mask_i(od_mask),.sh_drive_mask_i(sh_drive_mask),.sh_drive_val_i(sh_drive_val),
        .uo_out_o(uo_pin),.uio_out_o(uio_pin),.uio_oe_o(uio_oe_pin));
    shift_engine u_shift(.clk_i(clk),.rst_n_i(eng_rst_n),.start_i(sh_start),.abort_i(sh_abort),.mode_i(sh_cfg[0]),.cpol_i(sh_cfg[1]),.cpha_i(sh_cfg[2]),
        .stretch_en_i(sh_cfg[3]),.stop2_i(sh_cfg[4]),.dir_i(sh_dir),.msb_first_i(sh_msb),.width_i(sh_width),.tx_data_i(sh_tx),.rx_data_o(sh_rx),
        .tick_i(tick),.tick_restart_o(tick_restart),.sclk_o(sh_sclk),.dout_o(sh_dout),.sclk_active_o(sh_sclk_active),.dout_active_o(sh_dout_active),
        .din_i(sh_din),.sclk_in_i(sh_sclk_in),.busy_o(sh_busy),.done_o(sh_done),.error_o(sh_error));
    io_core #(.ADDR_W(ADDR_W)) u_core(.clk_i(clk),.rst_n_i(eng_rst_n),.run_i(exec_mode),.start_i(io_start),.stop_i(io_stop),.busy_o(io_busy),.done_o(io_done),.error_o(io_error),
        .imem_en_o(imem_en_core),.imem_addr_o(imem_addr_core),.instr_i(imem_rdata),.imem_rvalid_i(imem_rvalid),
        .rf_we_o(rf_we),.rf_waddr_o(rf_wa),.rf_wdata_o(rf_wd),.rf_raddr_a_o(rf_ra),.rf_raddr_b_o(rf_rb),.rf_rdata_a_i(rf_da),.rf_rdata_b_i(rf_db),
        .csr_we_o(csr_we),.csr_addr_o(csr_addr),.csr_wdata_o(csr_wd),.csr_rdata_i(csr_rd),.pin_wr_valid_o(pin_wr_valid),.pin_wr_port_o(pin_wr_port),.pin_wr_op_o(pin_wr_op),.pin_wr_data_o(pin_wr_data),
        .pin_rd_idx_o(pin_rd_idx),.pin_rd_level_i(pin_rd_level),.pin_rd_rise_i(pin_rd_rise),.pin_rd_fall_i(pin_rd_fall),.port_sel_o(port_sel),.port_data_i(port_data),
        .dly_start_o(dly_start),.dly_cycles_o(dly_cycles),.dly_busy_i(dly_busy),.tmr_timeout_i(tmr_timeout),.sh_start_o(sh_start),.sh_abort_o(sh_abort),.sh_dir_o(sh_dir),.sh_msb_o(sh_msb),
        .sh_width_o(sh_width),.sh_tx_data_o(sh_tx),.sh_rx_data_i(sh_rx),.sh_rx_writeback_i(!sh_cfg[0] || sh_dir),.sh_busy_i(sh_busy),.sh_done_i(sh_done),.sh_error_i(shift_error),.ev_illegal_o(ev_illegal),.ev_timeout_o(ev_timeout));
    assign port_data = (port_sel==0) ? {8'h00,in_sync[7:0]} : (port_sel==1) ? {8'h00,in_sync[15:8]} : {uio_lat,uo_lat};
    assign uo_out = {(cs_active ? loader_miso : uo_pin[7]),uo_pin[6:0]};
    assign uio_out = uio_pin;
    assign uio_oe = uio_oe_pin;
    wire _unused = ena ^ io_done ^ io_error ^ tmr_match ^ cfg_err ^ sh_busy ^ (|mode_status) ^ cpu_start_unused ^ cpu_stop_unused;
endmodule
`default_nettype wire
