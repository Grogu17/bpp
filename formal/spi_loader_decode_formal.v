`default_nettype none

module spi_loader_decode_formal (
    input wire rst_n_i,
    input wire exec_mode_i,
    input wire formal_decode_i,
    input wire [47:0] formal_frame_i,
    input wire [5:0] formal_bit_count_i,
    input wire formal_frame_bad_i
);

    (* gclk *) reg clk_i = 1'b0;

    always @($global_clock)
        clk_i <= !clk_i;

    wire miso;
    wire mem_we;
    wire mem_rd;
    wire mem_target;
    wire [7:0] mem_addr;
    wire [15:0] mem_wdata;
    wire commit_io;
    wire commit_cpu;
    wire cmd_start;
    wire cmd_stop;
    wire cmd_reset;
    wire cs_active;
    wire reject_latched;
    wire response_err;

    spi_loader #(
        .ADDR_W(8)
    ) dut (
        .clk_i(clk_i),
        .rst_n_i(rst_n_i),
        .sck_i(1'b0),
        .cs_n_i(1'b1),
        .mosi_i(1'b0),
        .miso_o(miso),
        .exec_mode_i(exec_mode_i),
        .status_live_i(6'b0),
        .cmd_rejected_i(1'b0),
        .mem_we_o(mem_we),
        .mem_rd_o(mem_rd),
        .mem_target_o(mem_target),
        .mem_addr_o(mem_addr),
        .mem_wdata_o(mem_wdata),
        .mem_rdata_i(16'b0),
        .mem_rvalid_i(1'b0),
        .commit_io_o(commit_io),
        .commit_cpu_o(commit_cpu),
        .cmd_start_o(cmd_start),
        .cmd_stop_o(cmd_stop),
        .cmd_reset_o(cmd_reset),
        .cs_active_o(cs_active),
        .formal_decode_i(formal_decode_i),
        .formal_frame_i(formal_frame_i),
        .formal_bit_count_i(formal_bit_count_i),
        .formal_frame_bad_i(formal_frame_bad_i),
        .formal_reject_latched_o(reject_latched),
        .formal_response_err_o(response_err)
    );

    // Independent CRC reference:
    // polynomial long division by x^8 + x^2 + x + 1 (0x107).
    function [7:0] crc8_reference;
        input [39:0] payload;
        reg [47:0] dividend;
        integer k;
        begin
            dividend = {payload, 8'b0};
            for (k = 47; k >= 8; k = k - 1)
                if (dividend[k])
                    dividend = dividend ^ (48'h107 << (k - 8));
            crc8_reference = dividend[7:0];
        end
    endfunction

    reg exp_mem_we = 1'b0;
    reg exp_mem_rd = 1'b0;
    reg exp_mem_target = 1'b0;
    reg [7:0] exp_mem_addr = 8'b0;
    reg [15:0] exp_mem_wdata = 16'b0;
    reg exp_commit_io = 1'b0;
    reg exp_commit_cpu = 1'b0;
    reg exp_cmd_start = 1'b0;
    reg exp_cmd_stop = 1'b0;
    reg exp_cmd_reset = 1'b0;
    reg exp_reject = 1'b0;
    reg exp_response_err = 1'b0;

    reg [7:0] ref_cmd;
    reg [15:0] ref_addr;
    reg [15:0] ref_data;

    initial assume (!rst_n_i);

    always @($global_clock) begin
        if (!rst_n_i) begin
            exp_mem_we       <= 1'b0;
            exp_mem_rd       <= 1'b0;
            exp_mem_target   <= 1'b0;
            exp_mem_addr     <= 8'b0;
            exp_mem_wdata    <= 16'b0;
            exp_commit_io    <= 1'b0;
            exp_commit_cpu   <= 1'b0;
            exp_cmd_start    <= 1'b0;
            exp_cmd_stop     <= 1'b0;
            exp_cmd_reset    <= 1'b0;
            exp_reject       <= 1'b0;
            exp_response_err <= 1'b0;

            assert (!mem_we);
            assert (!mem_rd);
            assert (!commit_io);
            assert (!commit_cpu);
            assert (!cmd_start);
            assert (!cmd_stop);
            assert (!cmd_reset);
            assert (!reject_latched);
            assert (!response_err);
        end
        else if (clk_i) begin
            assert (mem_we         == exp_mem_we);
            assert (mem_rd         == exp_mem_rd);
            assert (mem_target     == exp_mem_target);
            assert (mem_addr       == exp_mem_addr);
            assert (mem_wdata      == exp_mem_wdata);
            assert (commit_io      == exp_commit_io);
            assert (commit_cpu     == exp_commit_cpu);
            assert (cmd_start      == exp_cmd_start);
            assert (cmd_stop       == exp_cmd_stop);
            assert (cmd_reset      == exp_cmd_reset);
            assert (reject_latched == exp_reject);
            assert (response_err   == exp_response_err);
        end
        else begin
            exp_mem_we     <= 1'b0;
            exp_mem_rd     <= 1'b0;
            exp_commit_io  <= 1'b0;
            exp_commit_cpu <= 1'b0;
            exp_cmd_start  <= 1'b0;
            exp_cmd_stop   <= 1'b0;
            exp_cmd_reset  <= 1'b0;

            if (formal_decode_i) begin
                if ((formal_bit_count_i != 6'd48) ||
                    formal_frame_bad_i) begin
                    exp_response_err <= 1'b1;
                    exp_reject       <= 1'b0;
                end
                else if (
                    crc8_reference(formal_frame_i[47:8])
                    != formal_frame_i[7:0]
                ) begin
                    exp_response_err <= 1'b1;
                    exp_reject       <= 1'b0;
                end
                else begin
                    exp_response_err <= 1'b0;

                    ref_cmd  = formal_frame_i[47:40];
                    ref_addr = formal_frame_i[39:24];
                    ref_data = formal_frame_i[23:8];

                    if (((ref_cmd == 8'h01) ||
                         (ref_cmd == 8'h03)) &&
                        (ref_addr >= 16'h0100)) begin
                        exp_reject <= 1'b1;
                    end
                    else if (exec_mode_i &&
                             !((ref_cmd == 8'h00) ||
                               (ref_cmd == 8'h06) ||
                               (ref_cmd == 8'h07))) begin
                        exp_reject <= 1'b1;
                    end
                    else begin
                        exp_reject <= 1'b0;

                        case (ref_cmd)
                            8'h00: begin end
                            8'h01: begin
                                exp_mem_we     <= 1'b1;
                                exp_mem_target <= 1'b0;
                                exp_mem_addr   <= ref_addr[7:0];
                                exp_mem_wdata  <= ref_data;
                            end
                            8'h02: exp_reject <= 1'b1;
                            8'h03: begin
                                exp_mem_rd     <= 1'b1;
                                exp_mem_target <= 1'b0;
                                exp_mem_addr   <= ref_addr[7:0];
                            end
                            8'h04: begin
                                exp_commit_io  <= ref_data[0];
                                exp_commit_cpu <= ref_data[1];
                            end
                            8'h05: exp_cmd_start <= 1'b1;
                            8'h06: exp_cmd_stop  <= 1'b1;
                            8'h07: exp_cmd_reset <= 1'b1;
                            default: exp_reject <= 1'b1;
                        endcase
                    end
                end
            end
        end
    end

endmodule

`default_nettype wire
