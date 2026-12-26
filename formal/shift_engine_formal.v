`default_nettype none

module shift_engine_formal (
    input wire rst_n_i,
    input wire start_i,
    input wire abort_i,
    input wire mode_i,
    input wire cpol_i,
    input wire cpha_i,
    input wire stretch_en_i,
    input wire stop2_i,
    input wire dir_i,
    input wire msb_first_i,
    input wire [3:0] width_i,
    input wire [15:0] tx_data_i,
    input wire tick_i,
    input wire din_i,
    input wire sclk_in_i
);

    (* gclk *) reg clk_i = 1'b0;

    always @($global_clock)
        clk_i <= !clk_i;

    wire [15:0] rx_data;
    wire tick_restart;
    wire sclk;
    wire dout;
    wire sclk_active;
    wire dout_active;
    wire busy;
    wire done;
    wire error;
    wire [2:0] formal_state;
    wire [1:0] formal_phase;
    wire [4:0] formal_bits_left;
    wire [1:0] formal_stop_left;

    shift_engine dut (
        .clk_i(clk_i),
        .rst_n_i(rst_n_i),
        .start_i(start_i),
        .abort_i(abort_i),
        .mode_i(mode_i),
        .cpol_i(cpol_i),
        .cpha_i(cpha_i),
        .stretch_en_i(stretch_en_i),
        .stop2_i(stop2_i),
        .dir_i(dir_i),
        .msb_first_i(msb_first_i),
        .width_i(width_i),
        .tx_data_i(tx_data_i),
        .rx_data_o(rx_data),
        .tick_i(tick_i),
        .tick_restart_o(tick_restart),
        .sclk_o(sclk),
        .dout_o(dout),
        .sclk_active_o(sclk_active),
        .dout_active_o(dout_active),
        .din_i(din_i),
        .sclk_in_i(sclk_in_i),
        .busy_o(busy),
        .done_o(done),
        .error_o(error),
        .formal_state_o(formal_state),
        .formal_phase_o(formal_phase),
        .formal_bits_left_o(formal_bits_left),
        .formal_stop_left_o(formal_stop_left)
    );

    initial assume (!rst_n_i);

    always @($global_clock) begin
        if (!rst_n_i) begin
            assert (formal_state == 3'd0);
            assert (formal_phase == 2'd0);
            assert (busy == 1'b0);
            assert (done == 1'b0);
            assert (error == 1'b0);
            assert (rx_data == 16'b0);
        end
        else begin
            assert (formal_state <= 3'd5);
            assert (formal_phase <= 2'd1);
            assert (formal_bits_left <= 5'd16);
            assert (formal_stop_left <= 2'd2);

            assert (busy == (formal_state != 3'd0));
            assert (!(done && busy));
        end
    end

endmodule

`default_nettype wire
