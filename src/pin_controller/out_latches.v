`default_nettype none
module out_latches (
    input wire clk_i, input wire rst_n_i,
    input wire wr_valid_i, input wire [1:0] wr_port_i,
    input wire [1:0] wr_op_i, input wire [7:0] wr_data_i,
    input wire [15:0] grant_mask_i,
    output reg [15:0] touch_mask_o,
    output reg [7:0] uo_lat_o, output reg [7:0] uio_lat_o,
    output reg [7:0] dir_lat_o
);
    reg [7:0] old_value, next_value;
    integer k;
    always @* begin
        case (wr_port_i)
            2'd0: old_value = uo_lat_o;
            2'd1: old_value = uio_lat_o;
            default: old_value = dir_lat_o;
        endcase
        case (wr_op_i)
            2'd0: next_value = old_value | wr_data_i;
            2'd1: next_value = old_value & ~wr_data_i;
            2'd2: next_value = old_value ^ wr_data_i;
            default: next_value = wr_data_i;
        endcase
    end
    always @* begin
        touch_mask_o = 16'h0000;
        if (wr_valid_i && wr_port_i != 2'd3) begin
            if (wr_port_i == 0) touch_mask_o[7:0] = (wr_op_i == 2'd3) ? 8'hFF : wr_data_i;
            else if (wr_port_i == 1) touch_mask_o[15:8] = (wr_op_i == 2'd3) ? 8'hFF : wr_data_i;
            else touch_mask_o[15:8] = (wr_op_i == 2'd3) ? 8'hFF : wr_data_i;
        end
    end
    always @(posedge clk_i or negedge rst_n_i) begin
        if (!rst_n_i) begin uo_lat_o<=0; uio_lat_o<=0; dir_lat_o<=0; end
        else begin
            if (wr_valid_i && wr_port_i != 2'd3) begin
                case (wr_port_i)
                    2'd0: for (k=0;k<8;k=k+1) if (grant_mask_i[k]) uo_lat_o[k] <= next_value[k];
                    2'd1: for (k=0;k<8;k=k+1) if (grant_mask_i[k+8]) uio_lat_o[k] <= next_value[k];
                    2'd2: for (k=0;k<8;k=k+1) if (grant_mask_i[k+8]) dir_lat_o[k] <= next_value[k];
                    default: begin end
                endcase
            end

        end
    end
endmodule
`default_nettype wire
