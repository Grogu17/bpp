`default_nettype none
module shift_engine (
    input wire clk_i, input wire rst_n_i,
    input wire start_i, input wire abort_i,
    input wire mode_i, input wire cpol_i, input wire cpha_i,
    input wire stretch_en_i, input wire stop2_i,
    input wire dir_i, input wire msb_first_i, input wire [3:0] width_i,
    input wire [15:0] tx_data_i,
    output reg [15:0] rx_data_o,
    input wire tick_i, output reg tick_restart_o,
    output reg sclk_o, output reg dout_o,
    output reg sclk_active_o, output reg dout_active_o,
    input wire din_i, input wire sclk_in_i,
    output reg busy_o, output reg done_o, output reg error_o
`ifdef FORMAL
    , output wire [2:0] formal_state_o
    , output wire [1:0] formal_phase_o
    , output wire [4:0] formal_bits_left_o
    , output wire [1:0] formal_stop_left_o
`endif
);
    localparam IDLE=3'd0, SYNC_SHIFT=3'd1, ASYNC_WAIT=3'd2,
               ASYNC_START=3'd3, ASYNC_DATA=3'd4, ASYNC_STOP=3'd5;
    reg [2:0] state;
    reg [4:0] bits_left;
    reg [1:0] phase;
    reg [15:0] tx_shift, rx_shift;
    reg [1:0] stop_left;
    reg din_prev;

`ifdef FORMAL
    assign formal_state_o = state;
    assign formal_phase_o = phase;
    assign formal_bits_left_o = bits_left;
    assign formal_stop_left_o = stop_left;
`endif

    wire [4:0] width_count = {1'b0,width_i}+1'b1;
    wire [15:0] rx_shifted = msb_first_i ? {rx_shift[14:0],din_i} : ((rx_shift >> 1) | ({{15{1'b0}},din_i} << width_i));
    wire [15:0] tx_shifted = msb_first_i ? {tx_shift[14:0],1'b0} : {1'b0,tx_shift[15:1]};

    always @(posedge clk_i or negedge rst_n_i) begin
        if (!rst_n_i) begin
            state<=IDLE; bits_left<=0; phase<=0; tx_shift<=0; rx_shift<=0; rx_data_o<=0;
            stop_left<=0; din_prev<=1; sclk_o<=0; dout_o<=1; sclk_active_o<=0;
            dout_active_o<=0; busy_o<=0; done_o<=0; error_o<=0; tick_restart_o<=0;
        end else begin
            din_prev<=din_i;
            done_o<=0;
            tick_restart_o<=0;
            if (abort_i) begin
                state<=IDLE; busy_o<=0; sclk_active_o<=0; dout_active_o<=0;
                sclk_o<=cpol_i; dout_o<=1; phase<=0;
            end else if (start_i && state==IDLE) begin
                error_o<=0; busy_o<=1; bits_left<=width_count; phase<=0;
                tx_shift<=tx_data_i; rx_shift<=0; stop_left<=stop2_i?2:1;
                if (!mode_i) begin
                    state<=SYNC_SHIFT; sclk_o<=cpol_i; sclk_active_o<=1; dout_active_o<=1;
                    dout_o<=msb_first_i ? tx_data_i[15] : tx_data_i[0];
                    tick_restart_o<=1;
                end else if (!dir_i) begin
                    state<=ASYNC_START; sclk_active_o<=0; dout_active_o<=1; dout_o<=1'b0;
                    tick_restart_o<=1;
                end else begin
                    state<=ASYNC_WAIT; sclk_active_o<=0; dout_active_o<=0; dout_o<=1'b1;
                end
            end else if (state==ASYNC_WAIT) begin
                // UART RX aligns its half-bit timer to the synchronized start edge.
                if (din_prev && !din_i) begin
                    state<=ASYNC_START; phase<=0; tick_restart_o<=1;
                end
            end else if (state==IDLE && sclk_active_o) begin
                // Release SCLK one system clock after restoring its idle polarity.
                sclk_active_o<=0;
            end else if (tick_i && busy_o && !tick_restart_o) begin
                // Stretching holds the complete SPI phase while the external clock is low.
                if (!(stretch_en_i && !mode_i && sclk_o && !sclk_in_i)) begin
                    case (state)
                        SYNC_SHIFT: begin
                            sclk_o<=~sclk_o;
                            if ((sclk_o==cpol_i) ^ cpha_i) begin
                                if (bits_left<=1) rx_data_o<=rx_shifted;
                                rx_shift<=rx_shifted;
                            end else begin
                                tx_shift<=tx_shifted;
                                dout_o<=cpha_i
                                    ? (msb_first_i ? tx_shift[15] : tx_shift[0])
                                    : (msb_first_i ? tx_shifted[15] : tx_shifted[0]);
                            end
                            if (phase==0) phase<=1;
                            else begin
                                phase<=0;
                                if (bits_left<=1) begin
                                    state<=IDLE; busy_o<=0; done_o<=1;
                                    // Keep SCLK ownership while the final idle level
                                    // propagates to the physical output pin.
                                    sclk_o<=cpol_i; dout_active_o<=0;
                                end else bits_left<=bits_left-1'b1;
                            end
                        end
                        ASYNC_START: begin
                            if (dir_i) begin
                                // RX validates the start bit at its midpoint.
                                if (din_i) begin
                                    error_o<=1; state<=IDLE; busy_o<=0; done_o<=1;
                                end else begin
                                    state<=ASYNC_DATA; bits_left<=width_count; phase<=0;
                                end
                            end else begin
                                // TX holds the start bit for one complete bit period.
                                if (phase==0) phase<=1;
                                else begin
                                    phase<=0;
                                    state<=ASYNC_DATA; bits_left<=width_count;
                                    dout_o<=msb_first_i ? tx_shift[15] : tx_shift[0];
                                    tx_shift<=tx_shifted;
                                end
                            end
                        end
                        ASYNC_DATA: begin
                            if (phase==0) phase<=1;
                            else begin
                                phase<=0;
                                if (dir_i) begin
                                    rx_shift<=rx_shifted;
                                    if (bits_left<=1) begin
                                        rx_data_o<=rx_shifted; state<=ASYNC_STOP; bits_left<={3'b000,stop_left};
                                    end else bits_left<=bits_left-1'b1;
                                end else begin
                                    if (bits_left<=1) begin state<=ASYNC_STOP;bits_left<={3'b000,stop_left};dout_o<=1'b1;end
                                    else begin bits_left<=bits_left-1'b1;tx_shift<=tx_shifted;dout_o<=msb_first_i ? tx_shift[15] : tx_shift[0];end
                                end
                            end
                        end
                        ASYNC_STOP: begin
                            if (phase==0) phase<=1;
                            else begin
                                phase<=0;
                                if (dir_i && !din_i) error_o<=1;
                                if (bits_left<=1) begin state<=IDLE;busy_o<=0;done_o<=1;dout_active_o<=0;end
                                else bits_left<=bits_left-1'b1;
                            end
                        end
                        default: begin state<=IDLE;busy_o<=0;error_o<=1;done_o<=1;end
                    endcase
                end
            end
        end
    end
endmodule
`default_nettype wire
