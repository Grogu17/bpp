`default_nettype none
module spi_loader #(
    parameter integer ADDR_W=8
) (
    input wire clk_i, input wire rst_n_i,
    input wire sck_i, input wire cs_n_i, input wire mosi_i,
    output reg miso_o,
    input wire exec_mode_i, input wire [5:0] status_live_i,
    input wire cmd_rejected_i,
    output reg mem_we_o, output reg mem_rd_o, output reg mem_target_o,
    output reg [ADDR_W-1:0] mem_addr_o, output reg [15:0] mem_wdata_o,
    input wire [15:0] mem_rdata_i,
    input wire mem_rvalid_i,
    output reg commit_io_o, output reg commit_cpu_o,
    output reg cmd_start_o, output reg cmd_stop_o, output reg cmd_reset_o,
    output wire cs_active_o
`ifdef FORMAL
    , input wire formal_decode_i
    , input wire [47:0] formal_frame_i
    , input wire [5:0] formal_bit_count_i
    , input wire formal_frame_bad_i
    , output wire formal_reject_latched_o
    , output wire formal_response_err_o
    , output wire formal_physical_decode_event_o
    , output wire [47:0] formal_physical_frame_o
    , output wire [5:0] formal_physical_bit_count_o
    , output wire formal_physical_frame_bad_o
`endif
);
    reg sck_meta,sck_sync,sck_prev,cs_meta,cs_sync,cs_prev,mosi_meta,mosi_sync;
    wire sck_rise=sck_sync & ~sck_prev;
    wire sck_fall=~sck_sync & sck_prev;
    wire cs_fall=~cs_sync & cs_prev;
    wire cs_rise=cs_sync & ~cs_prev;
    assign cs_active_o=~cs_sync;
    reg [47:0] frame_shift;
    reg [5:0] bit_count;
    reg frame_bad, response_err, reject_latched;
    reg [23:0] response_shift;
    reg [15:0] rdata_hold;
    reg read_pending;
    reg [7:0] cmd; reg [15:0] addr,data;
    reg [7:0] crc_calc;
    integer j;
`ifdef FORMAL
    assign formal_reject_latched_o = reject_latched;
    assign formal_response_err_o = response_err;

    // Observe the physical capture path; these do not drive the design.
    assign formal_physical_decode_event_o = cs_rise;
    assign formal_physical_frame_o = frame_shift;
    assign formal_physical_bit_count_o = bit_count;
    assign formal_physical_frame_bad_o = frame_bad;
`endif
    function [7:0] crc8_40;
        input [39:0] bits_in;
        integer n,b;
        reg [7:0] c;
        begin
            c=0;
            for(n=39;n>=0;n=n-1) begin
                if(c[7]^bits_in[n]) c={c[6:0],1'b0} ^ 8'h07;
                else c={c[6:0],1'b0};
            end
            crc8_40=c;
        end
    endfunction
`ifdef FORMAL
    wire decode_event = cs_rise | formal_decode_i;
    wire [47:0] decode_frame = formal_decode_i ? formal_frame_i : frame_shift;
    wire [5:0] decode_bit_count = formal_decode_i ? formal_bit_count_i : bit_count;
    wire decode_frame_bad = formal_decode_i ? formal_frame_bad_i : frame_bad;
`else
    wire decode_event = cs_rise;
    wire [47:0] decode_frame = frame_shift;
    wire [5:0] decode_bit_count = bit_count;
    wire decode_frame_bad = frame_bad;
`endif
    always @(posedge clk_i or negedge rst_n_i) begin
        if(!rst_n_i) begin
            sck_meta<=0;sck_sync<=0;sck_prev<=0;cs_meta<=1;cs_sync<=1;cs_prev<=1;mosi_meta<=0;mosi_sync<=0;
            frame_shift<=0;bit_count<=0;frame_bad<=0;response_err<=0;reject_latched<=0;response_shift<=0;
            rdata_hold<=0;read_pending<=0;miso_o<=0;
            mem_we_o<=0;mem_rd_o<=0;mem_target_o<=0;mem_addr_o<=0;mem_wdata_o<=0;
            commit_io_o<=0;commit_cpu_o<=0;cmd_start_o<=0;cmd_stop_o<=0;cmd_reset_o<=0;
        end else begin
            sck_meta<=sck_i; sck_sync<=sck_meta; sck_prev<=sck_sync;
            cs_meta<=cs_n_i; cs_sync<=cs_meta; cs_prev<=cs_sync;
            mosi_meta<=mosi_i; mosi_sync<=mosi_meta;
            mem_we_o<=0;mem_rd_o<=0;commit_io_o<=0;commit_cpu_o<=0;cmd_start_o<=0;cmd_stop_o<=0;cmd_reset_o<=0;
            if(read_pending && mem_rvalid_i) begin
                rdata_hold <= mem_rdata_i;
                read_pending <= 1'b0;
            end
            if(cmd_rejected_i) reject_latched<=1'b1;
            if(cs_fall) begin
                response_shift <= {{status_live_i[5:0],reject_latched,response_err},rdata_hold};
                bit_count<=0; frame_shift<=0; frame_bad<=0; miso_o<=status_live_i[5];
            end
            if(cs_active_o && sck_rise) begin
                if(bit_count<48) begin frame_shift<={frame_shift[46:0],mosi_sync}; bit_count<=bit_count+1'b1; end
                else frame_bad<=1;
            end
            if(cs_active_o && sck_fall && bit_count<24) begin
                miso_o<=response_shift[22]; response_shift<={response_shift[22:0],1'b0};
            end
            if(decode_event) begin
                if(decode_bit_count!=48 || decode_frame_bad) begin response_err<=1; reject_latched<=0; end
                else if(crc8_40(decode_frame[47:8]) != decode_frame[7:0]) begin response_err<=1; reject_latched<=0; end
                else begin
                    response_err<=0;
                    cmd=decode_frame[47:40]; addr=decode_frame[39:24]; data=decode_frame[23:8];
                    if ((cmd==8'h01 || cmd==8'h03) && (addr >= (1<<ADDR_W))) reject_latched<=1;
                    else if(exec_mode_i && !(cmd==8'h00 || cmd==8'h06 || cmd==8'h07)) reject_latched<=1;
                    else begin
                        reject_latched<=0;
                        case(cmd)
                            8'h00: ;
                            8'h01: begin mem_we_o<=1;mem_target_o<=0;mem_addr_o<=addr[ADDR_W-1:0];mem_wdata_o<=data;end
                            8'h02: reject_latched<=1;
                            8'h03: begin mem_rd_o<=1;mem_target_o<=0;mem_addr_o<=addr[ADDR_W-1:0];read_pending<=1;end
                            8'h04: begin commit_io_o<=data[0];commit_cpu_o<=data[1];end
                            8'h05: cmd_start_o<=1;
                            8'h06: cmd_stop_o<=1;
                            8'h07: cmd_reset_o<=1;
                            default: reject_latched<=1;
                        endcase
                    end
                end
            end
        end
    end
endmodule
`default_nettype wire
