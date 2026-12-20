`default_nettype none
module load_exec_ctrl #(
    parameter CPU_PRESENT = 0
) (
    input wire clk_i, input wire rst_n_i,
    input wire commit_io_i, input wire commit_cpu_i,
    input wire cmd_start_i, input wire cmd_stop_i, input wire cmd_reset_i,
    input wire mem_we_i, input wire mem_target_i,
    input wire io_busy_i, input wire io_done_i, input wire io_error_i,
    output wire load_mode_o, output wire exec_mode_o,
    output reg io_start_o, output reg io_stop_o, output reg soft_reset_o,
    output reg cpu_start_o, output reg cpu_stop_o,
    output reg program_valid_io_o, output reg program_valid_cpu_o,
    output reg cmd_rejected_o, output reg [2:0] status_o
);
    localparam LOAD=3'd0, RUN=3'd1, STOPPING=3'd2, STARTING=3'd3;
    reg [2:0] state;
    reg [2:0] count;
    wire _unused = io_busy_i ^ io_done_i ^ io_error_i;
    assign load_mode_o = (state==LOAD);
    assign exec_mode_o = (state==RUN);
    always @(posedge clk_i or negedge rst_n_i) begin
        if (!rst_n_i) begin
            state<=LOAD; count<=0; io_start_o<=0; io_stop_o<=0; soft_reset_o<=0;
            cpu_start_o<=0; cpu_stop_o<=0; program_valid_io_o<=0; program_valid_cpu_o<=0;
            cmd_rejected_o<=0; status_o<=LOAD;
        end else begin
            io_start_o<=0; io_stop_o<=0; cpu_start_o<=0; cpu_stop_o<=0;
            soft_reset_o<=0; cmd_rejected_o<=0;
            if (mem_we_i) begin
                if (!mem_target_i) program_valid_io_o<=0;
                else program_valid_cpu_o<=0;
            end
            if (commit_io_i) program_valid_io_o<=1;
            if (commit_cpu_i && CPU_PRESENT) program_valid_cpu_o<=1;
            case (state)
                LOAD: begin
                    if (cmd_start_i) begin
                        if (program_valid_io_o && (!CPU_PRESENT || program_valid_cpu_o)) begin state<=STARTING; count<=0; soft_reset_o<=1; end
                        else cmd_rejected_o<=1;
                    end
                    if (cmd_stop_i || cmd_reset_i) begin
                        if (cmd_reset_i) begin program_valid_io_o<=0; program_valid_cpu_o<=0; end
                    end
                end
                STARTING: begin
                    if (cmd_start_i || cmd_stop_i || cmd_reset_i) cmd_rejected_o<=1'b1;
                    if (count==2) begin io_start_o<=1; if(CPU_PRESENT) cpu_start_o<=1; state<=RUN; count<=0; end
                    else begin count<=count+1'b1; if(count==0) soft_reset_o<=1; end
                end
                RUN: begin
                    if (cmd_stop_i || cmd_reset_i) begin
                        io_stop_o<=1; if(CPU_PRESENT) cpu_stop_o<=1;
                        if (cmd_reset_i) begin program_valid_io_o<=0; program_valid_cpu_o<=0; end
                        state<=STOPPING; count<=0; soft_reset_o<=1;
                    end
                end
                STOPPING: begin
                    if (cmd_start_i || cmd_stop_i || cmd_reset_i) cmd_rejected_o<=1'b1;
                    if (count==3) begin state<=LOAD; count<=0; end
                    else begin count<=count+1'b1; if(count==0) soft_reset_o<=1; end
                end
                default: state<=LOAD;
            endcase
            status_o<=state;
        end
    end
endmodule
`default_nettype wire
