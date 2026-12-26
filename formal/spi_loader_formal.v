`default_nettype none

module spi_loader_formal (
    input wire rst_n_i,
    input wire sck_i,
    input wire cs_n_i,
    input wire mosi_i,
    input wire exec_mode_i,
    input wire [5:0] status_live_i,
    input wire cmd_rejected_i,
    input wire [15:0] mem_rdata_i,
    input wire mem_rvalid_i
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
    wire physical_decode_event;
    wire [47:0] physical_frame;
    wire [5:0] physical_bit_count;
    wire physical_frame_bad;
    wire reject_latched;
    wire response_err;

    spi_loader #(
        .ADDR_W(8)
    ) dut (
        .clk_i(clk_i),
        .rst_n_i(rst_n_i),
        .sck_i(sck_i),
        .cs_n_i(cs_n_i),
        .mosi_i(mosi_i),
        .miso_o(miso),
        .exec_mode_i(exec_mode_i),
        .status_live_i(status_live_i),
        .cmd_rejected_i(cmd_rejected_i),
        .mem_we_o(mem_we),
        .mem_rd_o(mem_rd),
        .mem_target_o(mem_target),
        .mem_addr_o(mem_addr),
        .mem_wdata_o(mem_wdata),
        .mem_rdata_i(mem_rdata_i),
        .mem_rvalid_i(mem_rvalid_i),
        .commit_io_o(commit_io),
        .commit_cpu_o(commit_cpu),
        .cmd_start_o(cmd_start),
        .cmd_stop_o(cmd_stop),
        .cmd_reset_o(cmd_reset),
        .cs_active_o(cs_active),
        .formal_decode_i(1'b0),
        .formal_frame_i(48'b0),
        .formal_bit_count_i(6'b0),
        .formal_frame_bad_i(1'b0),
        .formal_reject_latched_o(reject_latched),
        .formal_response_err_o(response_err),
        .formal_physical_decode_event_o(physical_decode_event),
        .formal_physical_frame_o(physical_frame),
        .formal_physical_bit_count_o(physical_bit_count),
        .formal_physical_frame_bad_o(physical_frame_bad)
    );


    // Independent CRC reference using polynomial long division by 0x107.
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
            // Outputs registered by the preceding physical CS-rise event.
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
            // Command outputs are one-cycle pulses.
            exp_mem_we     <= 1'b0;
            exp_mem_rd     <= 1'b0;
            exp_commit_io  <= 1'b0;
            exp_commit_cpu <= 1'b0;
            exp_cmd_start  <= 1'b0;
            exp_cmd_stop   <= 1'b0;
            exp_cmd_reset  <= 1'b0;

            // Only the real synchronized physical CS-rise event is used.
            if (cmd_rejected_i)
                exp_reject <= 1'b1;

            if (physical_decode_event) begin
                if ((physical_bit_count != 6'd48) ||
                    physical_frame_bad) begin
                    exp_response_err <= 1'b1;
                    exp_reject       <= 1'b0;
                end
                else if (
                    crc8_reference(physical_frame[47:8])
                    != physical_frame[7:0]
                ) begin
                    exp_response_err <= 1'b1;
                    exp_reject       <= 1'b0;
                end
                else begin
                    exp_response_err <= 1'b0;

                    ref_cmd  = physical_frame[47:40];
                    ref_addr = physical_frame[39:24];
                    ref_data = physical_frame[23:8];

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

`ifdef FORMAL_COVER
    // Reach a valid WRITE decoded from the physical SPI pins.
    // formal_decode_i is tied low in this harness.
    always @($global_clock) begin
        if (clk_i) begin
            cover (
                mem_we &&
                physical_bit_count == 6'd48 &&
                !physical_frame_bad &&
                physical_frame[47:40] == 8'h01 &&
                crc8_reference(physical_frame[47:8]) ==
                    physical_frame[7:0]
            );

            // Reach a malformed physical frame rejected without a write.
            cover (
                response_err &&
                !mem_we &&
                ((physical_bit_count != 6'd48) || physical_frame_bad)
            );
        end
    end
`endif

endmodule

`default_nettype wire
