`default_nettype none
module io_core #(
    parameter integer ADDR_W=8
) (
    input wire clk_i, input wire rst_n_i,
    input wire run_i, input wire start_i, input wire stop_i,
    output reg busy_o, output reg done_o, output reg error_o,
    output reg imem_en_o, output reg [ADDR_W-1:0] imem_addr_o,
    input wire [15:0] instr_i, input wire imem_rvalid_i,
    output reg rf_we_o, output reg [2:0] rf_waddr_o, output reg [15:0] rf_wdata_o,
    output reg [2:0] rf_raddr_a_o, output reg [2:0] rf_raddr_b_o,
    input wire [15:0] rf_rdata_a_i, input wire [15:0] rf_rdata_b_i,
    output reg csr_we_o, output reg [4:0] csr_addr_o, output reg [15:0] csr_wdata_o,
    input wire [15:0] csr_rdata_i,
    output reg pin_wr_valid_o, output reg [1:0] pin_wr_port_o, output reg [1:0] pin_wr_op_o, output reg [7:0] pin_wr_data_o,
    output reg [4:0] pin_rd_idx_o, input wire pin_rd_level_i, input wire pin_rd_rise_i, input wire pin_rd_fall_i,
    output reg [1:0] port_sel_o, input wire [15:0] port_data_i,
    output reg dly_start_o, output reg [15:0] dly_cycles_o, input wire dly_busy_i,
    input wire tmr_timeout_i,
    output reg sh_start_o, output reg sh_abort_o, output reg sh_dir_o, output reg sh_msb_o,
    output reg [3:0] sh_width_o, output reg [15:0] sh_tx_data_o,
    input wire [15:0] sh_rx_data_i, input wire sh_rx_writeback_i, input wire sh_busy_i, input wire sh_done_i, input wire sh_error_i,
    output reg ev_illegal_o, output reg ev_timeout_o
`ifdef FORMAL
    , output wire [1:0] formal_state_o
    , output wire [ADDR_W:0] formal_pc_o
    , output wire formal_fetch_pending_o
    , output wire formal_imem_en_o
    , output wire [ADDR_W-1:0] formal_imem_addr_o
    , output wire [2:0] formal_shift_rd_o
`endif
);
    localparam ST_FETCH=2'd0, ST_EXEC=2'd1, ST_WAIT=2'd2, ST_SHIFT=2'd3;
    reg [1:0] state;
    reg fetch_pending;
    reg [ADDR_W:0] pc;
    reg [ADDR_W:0] next_pc;
    reg [15:0] ir;
    reg [15:0] lr;
    reg [2:0] rd,rs;
    reg wait_level, wait_edge, wait_timeout;
    reg wait_is_delay, wait_armed;
    reg [15:0] target;
    reg branch_taken;

`ifdef FORMAL
    // Shadow the previous SHIFT completion and verify its registered writeback.
    reg formal_wb_check_pending;
    reg formal_wb_expected;
    reg [2:0] formal_wb_rd;
    reg [15:0] formal_wb_data;

    assign formal_state_o = state;
    assign formal_pc_o = pc;
    assign formal_fetch_pending_o = fetch_pending;
    assign formal_imem_en_o = imem_en_o;
    assign formal_imem_addr_o = imem_addr_o;
    assign formal_shift_rd_o = ir[11:9];
`endif

    always @* begin
        rd=ir[11:9]; rs=ir[8:6];
        rf_raddr_a_o = ((ir[15:12]==4'h0) && (ir[11:8]==4'h3)) ? ir[7:5] : rd;
        rf_raddr_b_o=rs;
        csr_addr_o=ir[8:4];
        port_sel_o=ir[7:6];
        pin_rd_idx_o=ir[10:6];
    end
    always @(posedge clk_i or negedge rst_n_i) begin
        if(!rst_n_i) begin
            state<=ST_FETCH;pc<=0;next_pc<=0;ir<=0;lr<=0;busy_o<=0;done_o<=0;error_o<=0;
            fetch_pending<=0;
            imem_en_o<=0;imem_addr_o<=0;rf_we_o<=0;rf_waddr_o<=0;rf_wdata_o<=0;
            csr_we_o<=0;csr_wdata_o<=0;pin_wr_valid_o<=0;pin_wr_port_o<=0;pin_wr_op_o<=0;pin_wr_data_o<=0;dly_start_o<=0;dly_cycles_o<=0;sh_start_o<=0;sh_abort_o<=0;
            sh_dir_o<=0;sh_msb_o<=0;sh_width_o<=0;sh_tx_data_o<=0;ev_illegal_o<=0;ev_timeout_o<=0;
            wait_level<=0;wait_edge<=0;wait_timeout<=0;wait_is_delay<=0;wait_armed<=0;
`ifdef FORMAL
            formal_wb_check_pending <= 1'b0;
            formal_wb_expected <= 1'b0;
            formal_wb_rd <= 3'b0;
            formal_wb_data <= 16'b0;
`endif
        end else begin
`ifdef FORMAL
            // Check the writeback registered by the preceding clock edge.
            if (formal_wb_check_pending) begin
                assert (rf_we_o == formal_wb_expected);
                if (formal_wb_expected) begin
                    assert (rf_waddr_o == formal_wb_rd);
                    assert (rf_wdata_o == formal_wb_data);
                end
            end

            // Observe only a SHIFT completion actually consumed by the DUT.
            formal_wb_check_pending <=
                !start_i && !stop_i && run_i && busy_o &&
                (state == ST_SHIFT) && sh_done_i && !sh_busy_i;

            formal_wb_expected <=
                !sh_error_i && sh_rx_writeback_i;
            formal_wb_rd <= ir[11:9];
            formal_wb_data <= sh_rx_data_i;
`endif
            rf_we_o<=0;csr_we_o<=0;pin_wr_valid_o<=0;dly_start_o<=0;sh_start_o<=0;sh_abort_o<=0;ev_illegal_o<=0;ev_timeout_o<=0;
            if(start_i) begin
                pc<=0;
                state<=ST_FETCH;
                busy_o<=1;
                done_o<=0;
                error_o<=0;
                imem_en_o<=0;
                imem_addr_o<=0;
                fetch_pending<=0;
            end
            else if(stop_i) begin
                state<=ST_FETCH;
                busy_o<=0;
                done_o<=0;
                imem_en_o<=0;
                fetch_pending<=0;
                sh_abort_o<=1;
            end
            else if(run_i && busy_o) begin
                case(state)
                    ST_FETCH: begin
                        if(pc >= (1<<ADDR_W)) begin
                            imem_en_o<=0;
                            fetch_pending<=0;
                            error_o<=1;
                            done_o<=1;
                            busy_o<=0;
                            ev_illegal_o<=1;
                        end
                        else if(!fetch_pending) begin
                        // Issue exactly one instruction-memory request.
                            imem_en_o<=1;
                            imem_addr_o<=pc[ADDR_W-1:0];
                            fetch_pending<=1;
                        end
                        else if(fetch_pending) begin
                            // Keep the request pending, but pulse memory enable only once.
                            imem_en_o<=0;
                            if(imem_rvalid_i) begin
                                // Accept the response to the pending request exactly once.
                                ir<=instr_i;
                                state<=ST_EXEC;
                                fetch_pending<=0;
                            end
                        end
                    end
                    ST_EXEC: begin
                        imem_en_o<=0; next_pc=pc+1'b1; state<=ST_FETCH;
                        case(ir[15:12])
                            4'h0: begin
                                if ((ir[11:8]!=4'h3 && ir[7:0]!=0) || (ir[11:8]==4'h3 && ir[4:0]!=0)) begin error_o<=1;ev_illegal_o<=1;done_o<=1;busy_o<=0; end
                                else case(ir[11:8])
                                    4'h0: ;
                                    4'h1: begin
                                        done_o <= 1;
                                        busy_o <= 0;
                                        next_pc = pc;
                                    end
                                    4'h2: begin if(lr >= (1<<ADDR_W)) begin error_o<=1;ev_illegal_o<=1;done_o<=1;busy_o<=0;end else next_pc=lr[ADDR_W:0]; end
                                    4'h3: begin if (rf_rdata_a_i!=0) begin dly_start_o<=1;dly_cycles_o<=rf_rdata_a_i;state<=ST_WAIT;wait_is_delay<=1;wait_armed<=0;wait_timeout<=0;wait_edge<=0;next_pc=pc;end end
                                    default: begin error_o<=1;ev_illegal_o<=1;done_o<=1;busy_o<=0;end
                                endcase
                            end
                            4'h1: begin rf_we_o<=1;rf_waddr_o<=ir[11:9]; if(ir[8]) rf_wdata_o<={ir[7:0],rf_rdata_a_i[7:0]}; else rf_wdata_o<={8'h00,ir[7:0]}; end
                            4'h2: begin
                                if (ir[2:0]!=0) begin error_o<=1;ev_illegal_o<=1;done_o<=1;busy_o<=0; end
                                else begin
                                rf_we_o<=1;rf_waddr_o<=ir[11:9];
                                case(ir[5:3])
                                    0: rf_wdata_o<=rf_rdata_a_i+rf_rdata_b_i;
                                    1: rf_wdata_o<=rf_rdata_a_i-rf_rdata_b_i;
                                    2: rf_wdata_o<=rf_rdata_a_i&rf_rdata_b_i;
                                    3: rf_wdata_o<=rf_rdata_a_i|rf_rdata_b_i;
                                    4: rf_wdata_o<=rf_rdata_a_i^rf_rdata_b_i;
                                    5: rf_wdata_o<=rf_rdata_b_i<<1;
                                    6: rf_wdata_o<=rf_rdata_b_i>>1;
                                    7: rf_wdata_o<=rf_rdata_b_i;
                                endcase
                                end
                            end
                            4'h3: begin if(ir[8]) begin error_o<=1;ev_illegal_o<=1;done_o<=1;busy_o<=0;end else begin rf_we_o<=1;rf_waddr_o<=ir[11:9];rf_wdata_o<=rf_rdata_a_i+{{8{ir[7]}},ir[7:0]}; end end
                            4'h4: begin target={5'b0,ir[10:0]}; if(target >= (1<<ADDR_W)) begin error_o<=1;ev_illegal_o<=1;done_o<=1;busy_o<=0;end else begin if(ir[11]) lr<={{(15-ADDR_W){1'b0}},pc}+16'd1;next_pc=target[ADDR_W:0];end end
                            4'h5: begin
                                branch_taken=0;
                                case(ir[8:6])
                                    0: branch_taken=(rf_rdata_a_i==0);
                                    1: branch_taken=(rf_rdata_a_i!=0);
                                    2: begin rf_we_o<=1;rf_waddr_o<=ir[11:9];rf_wdata_o<=rf_rdata_a_i-1'b1;branch_taken=(rf_rdata_a_i!=1);end
                                    default: begin error_o<=1;ev_illegal_o<=1;done_o<=1;busy_o<=0;end
                                endcase
                                if(branch_taken) begin target={{(15-ADDR_W){1'b0}},pc}+16'd1+{{10{ir[5]}},ir[5:0]};if(target >= (1<<ADDR_W)) begin error_o<=1;ev_illegal_o<=1;done_o<=1;busy_o<=0;end else next_pc=target[ADDR_W:0];end
                            end
                            4'h6: begin
                                if (ir[9:8] == 2'b11) begin
                                    error_o <= 1;
                                    ev_illegal_o <= 1;
                                    done_o <= 1;
                                    busy_o <= 0;
                                end
                                else begin
                                    pin_wr_valid_o <= 1;
                                    pin_wr_op_o <= ir[11:10];
                                    pin_wr_port_o <= ir[9:8];
                                    pin_wr_data_o <= ir[7:0];
                                end
                            end
                            4'h7: begin if(ir[4:0]!=0 || ir[8:7]==3) begin error_o<=1;ev_illegal_o<=1;done_o<=1;busy_o<=0;end else begin pin_wr_valid_o<=1;pin_wr_op_o<=ir[6:5];pin_wr_port_o<=ir[8:7];pin_wr_data_o<=rf_rdata_a_i[7:0];end end
                            4'h8: begin if(ir[5:0]!=0 || ir[8:6]>2) begin error_o<=1;ev_illegal_o<=1;done_o<=1;busy_o<=0;end else begin rf_we_o<=1;rf_waddr_o<=ir[11:9];rf_wdata_o<=port_data_i;end end
                            4'h9: begin if(ir[10:6]>23) begin error_o<=1;ev_illegal_o<=1;done_o<=1;busy_o<=0;end else if(pin_rd_level_i==ir[11]) begin target={{(15-ADDR_W){1'b0}},pc}+16'd1+{{10{ir[5]}},ir[5:0]};if(target >= (1<<ADDR_W)) begin error_o<=1;ev_illegal_o<=1;done_o<=1;busy_o<=0;end else next_pc=target[ADDR_W:0];end end
                            4'hA: begin if(ir[10:6]>23 || ir[3:0]!=0) begin error_o<=1;ev_illegal_o<=1;done_o<=1;busy_o<=0;end else begin wait_level<=ir[11];wait_edge<=ir[5];wait_timeout<=ir[4];wait_is_delay<=0;wait_armed<=1;state<=ST_WAIT;next_pc=pc;end end
                            4'hB: begin if (ir[11:0]!=0) begin dly_start_o<=1;dly_cycles_o<={4'h0,ir[11:0]};state<=ST_WAIT;wait_is_delay<=1;wait_armed<=0;wait_timeout<=0;wait_edge<=0;next_pc=pc;end end
                            4'hC: begin if(ir[2:0]!=0) begin error_o<=1;ev_illegal_o<=1;done_o<=1;busy_o<=0;end else begin sh_start_o<=1;sh_dir_o<=ir[8];sh_msb_o<=ir[7];sh_width_o<=ir[6:3];sh_tx_data_o<=rf_rdata_a_i;state<=ST_SHIFT;next_pc=pc;end end
                            4'hD: begin if(ir[3:0]!=0) begin error_o<=1;ev_illegal_o<=1;done_o<=1;busy_o<=0;end else begin csr_we_o<=1;csr_wdata_o<=rf_rdata_a_i;end end
                            4'hE: begin if(ir[3:0]!=0) begin error_o<=1;ev_illegal_o<=1;done_o<=1;busy_o<=0;end else begin rf_we_o<=1;rf_waddr_o<=ir[11:9];rf_wdata_o<=csr_rdata_i;end end
                            default: begin error_o<=1;ev_illegal_o<=1;done_o<=1;busy_o<=0;end
                        endcase
                        if (busy_o) begin
                            if (next_pc >= (1<<ADDR_W)) begin error_o<=1'b1;ev_illegal_o<=1'b1;done_o<=1'b1;busy_o<=1'b0;state<=ST_FETCH;end
                            else pc<=next_pc;
                        end
                    end
                    ST_WAIT: begin
                        if (wait_is_delay && !wait_armed) wait_armed<=1'b1;
                        else if(wait_timeout && tmr_timeout_i) begin ev_timeout_o<=1;if(pc+1 >= (1<<ADDR_W)) begin error_o<=1;ev_illegal_o<=1;done_o<=1;busy_o<=0;end else pc<=pc+1'b1;state<=ST_FETCH;wait_is_delay<=0;end
                        else if(wait_is_delay && !dly_busy_i) begin if(pc+1 >= (1<<ADDR_W)) begin error_o<=1;ev_illegal_o<=1;done_o<=1;busy_o<=0;end else pc<=pc+1'b1;state<=ST_FETCH;wait_is_delay<=0;end
                        else if(!wait_is_delay && !wait_edge && pin_rd_level_i==wait_level) begin if(pc+1 >= (1<<ADDR_W)) begin error_o<=1;ev_illegal_o<=1;done_o<=1;busy_o<=0;end else pc<=pc+1'b1;state<=ST_FETCH;end
                        else if(!wait_is_delay && wait_edge && ((wait_level && pin_rd_rise_i)||(!wait_level && pin_rd_fall_i))) begin if(pc+1 >= (1<<ADDR_W)) begin error_o<=1;ev_illegal_o<=1;done_o<=1;busy_o<=0;end else pc<=pc+1'b1;state<=ST_FETCH;end
                    end
                    ST_SHIFT: begin
                        if (sh_done_i && !sh_busy_i) begin
                            if (sh_error_i) begin
                                // Failed shift: stop without committing received data.
                                error_o <= 1'b1;
                                done_o <= 1'b1;
                                busy_o <= 1'b0;
                                state <= ST_FETCH;
                            end else begin
                                // Commit received data only when RX data is valid.
                                if (sh_rx_writeback_i) begin
                                    rf_we_o <= 1'b1;
                                    rf_waddr_o <= ir[11:9];
                                    rf_wdata_o <= sh_rx_data_i;
                                end

                                if (pc + 1 >= (1 << ADDR_W)) begin
                                    error_o <= 1'b1;
                                    ev_illegal_o <= 1'b1;
                                    done_o <= 1'b1;
                                    busy_o <= 1'b0;
                                end else begin
                                    pc <= pc + 1'b1;
                                end
                                state <= ST_FETCH;
                            end
                        end
                    end
                    default: begin state<=ST_FETCH;end
                endcase
            end
        end
    end
endmodule
`default_nettype wire
