`default_nettype none

module out_latches_formal (
    input wire rst_n_i,
    input wire wr_valid_i,
    input wire [1:0] wr_port_i,
    input wire [1:0] wr_op_i,
    input wire [7:0] wr_data_i,
    input wire [15:0] grant_mask_i
);

    (* gclk *) reg clk_i = 1'b0;

    always @($global_clock)
        clk_i <= !clk_i;

    wire [15:0] touch_mask_o;
    wire [7:0] uo_lat_o;
    wire [7:0] uio_lat_o;
    wire [7:0] dir_lat_o;

    out_latches dut (
        .clk_i(clk_i),
        .rst_n_i(rst_n_i),
        .wr_valid_i(wr_valid_i),
        .wr_port_i(wr_port_i),
        .wr_op_i(wr_op_i),
        .wr_data_i(wr_data_i),
        .grant_mask_i(grant_mask_i),
        .touch_mask_o(touch_mask_o),
        .uo_lat_o(uo_lat_o),
        .uio_lat_o(uio_lat_o),
        .dir_lat_o(dir_lat_o)
    );

    function [7:0] apply_op;
        input [7:0] old_value;
        input [1:0] operation;
        input [7:0] data;
        begin
            case (operation)
                2'd0: apply_op = old_value | data;
                2'd1: apply_op = old_value & ~data;
                2'd2: apply_op = old_value ^ data;
                default: apply_op = data;
            endcase
        end
    endfunction

    // Independent reference-model state.
    reg [7:0] expected_uo  = 8'h00;
    reg [7:0] expected_uio = 8'h00;
    reg [7:0] expected_dir = 8'h00;

    // Ignore the initial state until the DUT has received a clock edge.
    reg seen_clock = 1'b0;

    initial assume (!rst_n_i);

    // Update the reference model on the same global-clock step
    // that causes the generated DUT clock to have a rising edge.
    always @($global_clock) begin

        if (!rst_n_i) begin
            expected_uo  <= 8'h00;
            expected_uio <= 8'h00;
            expected_dir <= 8'h00;
        end
        else if (!clk_i) begin
            if (wr_valid_i) begin
                case (wr_port_i)

                    2'd0: begin
                        expected_uo <=
                            (expected_uo & ~grant_mask_i[7:0]) |
                            (apply_op(expected_uo, wr_op_i, wr_data_i)
                             & grant_mask_i[7:0]);
                    end

                    2'd1: begin
                        expected_uio <=
                            (expected_uio & ~grant_mask_i[15:8]) |
                            (apply_op(expected_uio, wr_op_i, wr_data_i)
                             & grant_mask_i[15:8]);
                    end

                    2'd2: begin
                        expected_dir <=
                            (expected_dir & ~grant_mask_i[15:8]) |
                            (apply_op(expected_dir, wr_op_i, wr_data_i)
                             & grant_mask_i[15:8]);
                    end

                    default: begin
                        // Port 3 is invalid: no register changes.
                    end

                endcase
            end
        end

        // Compare after the initial clock edge, whenever reset is inactive.
        if (rst_n_i && seen_clock) begin
            assert (uo_lat_o  == expected_uo);
            assert (uio_lat_o == expected_uio);
            assert (dir_lat_o == expected_dir);
        end

        if (!clk_i)
            seen_clock <= 1'b1;
    end

    // Verify the combinational touch-mask behavior.
    always @* begin
        if (!wr_valid_i || wr_port_i == 2'd3) begin
            assert (touch_mask_o == 16'h0000);
        end
        else if (wr_port_i == 2'd0) begin
            assert (touch_mask_o[7:0] ==
                ((wr_op_i == 2'd3) ? 8'hFF : wr_data_i));
            assert (touch_mask_o[15:8] == 8'h00);
        end
        else begin
            assert (touch_mask_o[15:8] ==
                ((wr_op_i == 2'd3) ? 8'hFF : wr_data_i));
            assert (touch_mask_o[7:0] == 8'h00);
        end
    end

endmodule

`default_nettype wire
