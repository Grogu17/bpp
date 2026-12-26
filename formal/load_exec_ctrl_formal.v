`default_nettype none

module load_exec_ctrl_formal #(
    parameter integer CPU_PRESENT = 0
) (
    input wire rst_n_i,
    input wire commit_io_i,
    input wire commit_cpu_i,
    input wire cmd_start_i,
    input wire cmd_stop_i,
    input wire cmd_reset_i,
    input wire mem_we_i,
    input wire mem_target_i,
    input wire io_busy_i,
    input wire io_done_i,
    input wire io_error_i
);

    (* gclk *) reg clk_i = 1'b0;

    always @($global_clock)
        clk_i <= !clk_i;

    wire load_mode_o, exec_mode_o;
    wire io_start_o, io_stop_o, soft_reset_o;
    wire cpu_start_o, cpu_stop_o;
    wire program_valid_io_o, program_valid_cpu_o;
    wire cmd_rejected_o;
    wire [2:0] status_o;

    load_exec_ctrl #(
        .CPU_PRESENT(CPU_PRESENT)
    ) dut (
        .clk_i(clk_i),
        .rst_n_i(rst_n_i),
        .commit_io_i(commit_io_i),
        .commit_cpu_i(commit_cpu_i),
        .cmd_start_i(cmd_start_i),
        .cmd_stop_i(cmd_stop_i),
        .cmd_reset_i(cmd_reset_i),
        .mem_we_i(mem_we_i),
        .mem_target_i(mem_target_i),
        .io_busy_i(io_busy_i),
        .io_done_i(io_done_i),
        .io_error_i(io_error_i),
        .load_mode_o(load_mode_o),
        .exec_mode_o(exec_mode_o),
        .io_start_o(io_start_o),
        .io_stop_o(io_stop_o),
        .soft_reset_o(soft_reset_o),
        .cpu_start_o(cpu_start_o),
        .cpu_stop_o(cpu_stop_o),
        .program_valid_io_o(program_valid_io_o),
        .program_valid_cpu_o(program_valid_cpu_o),
        .cmd_rejected_o(cmd_rejected_o),
        .status_o(status_o)
    );

    localparam LOAD     = 3'd0;
    localparam RUN      = 3'd1;
    localparam STOPPING = 3'd2;
    localparam STARTING = 3'd3;

    reg [2:0] ref_state = LOAD;
    reg [2:0] ref_count = 0;

    reg ref_io_start = 0;
    reg ref_io_stop = 0;
    reg ref_soft_reset = 0;
    reg ref_cpu_start = 0;
    reg ref_cpu_stop = 0;

    reg ref_valid_io = 0;
    reg ref_valid_cpu = 0;
    reg ref_rejected = 0;
    reg [2:0] ref_status = LOAD;

    reg seen_clock = 0;

    initial assume (!rst_n_i);

    // Compare the reference model after reset has been released.
    // Asynchronous reset is checked independently below.
    always @($global_clock) begin
        if (seen_clock && rst_n_i) begin
            assert (load_mode_o == (ref_state == LOAD));
            assert (exec_mode_o == (ref_state == RUN));

            assert (io_start_o == ref_io_start);
            assert (io_stop_o == ref_io_stop);
            assert (soft_reset_o == ref_soft_reset);
            assert (cpu_start_o == ref_cpu_start);
            assert (cpu_stop_o == ref_cpu_stop);

            assert (program_valid_io_o == ref_valid_io);
            assert (program_valid_cpu_o == ref_valid_cpu);
            assert (cmd_rejected_o == ref_rejected);
            assert (status_o == ref_status);
        end

        // Verify the DUT's asynchronous reset values directly.
        if (!rst_n_i) begin
            assert (load_mode_o);
            assert (!exec_mode_o);

            assert (!io_start_o);
            assert (!io_stop_o);
            assert (!soft_reset_o);
            assert (!cpu_start_o);
            assert (!cpu_stop_o);

            assert (!program_valid_io_o);
            assert (!program_valid_cpu_o);
            assert (!cmd_rejected_o);
            assert (status_o == LOAD);
        end

        if (!rst_n_i) begin
            ref_state <= LOAD;
            ref_count <= 0;

            ref_io_start <= 0;
            ref_io_stop <= 0;
            ref_soft_reset <= 0;
            ref_cpu_start <= 0;
            ref_cpu_stop <= 0;

            ref_valid_io <= 0;
            ref_valid_cpu <= 0;
            ref_rejected <= 0;
            ref_status <= LOAD;
        end else if (!clk_i) begin
            // Default one-cycle pulse outputs.
            ref_io_start <= 0;
            ref_io_stop <= 0;
            ref_cpu_start <= 0;
            ref_cpu_stop <= 0;
            ref_soft_reset <= 0;
            ref_rejected <= 0;

            // Memory writes invalidate the corresponding program.
            if (mem_we_i) begin
                if (!mem_target_i)
                    ref_valid_io <= 0;
                else
                    ref_valid_cpu <= 0;
            end

            // Commit operations take priority over memory invalidation.
            if (commit_io_i)
                ref_valid_io <= 1;

            if (commit_cpu_i && CPU_PRESENT)
                ref_valid_cpu <= 1;

            case (ref_state)

                LOAD: begin
                    if (cmd_start_i) begin
                        if (ref_valid_io &&
                            (!CPU_PRESENT || ref_valid_cpu)) begin
                            ref_state <= STARTING;
                            ref_count <= 0;
                            ref_soft_reset <= 1;
                        end else begin
                            ref_rejected <= 1;
                        end
                    end

                    if (cmd_stop_i || cmd_reset_i) begin
                        if (cmd_reset_i) begin
                            ref_valid_io <= 0;
                            ref_valid_cpu <= 0;
                        end
                    end
                end

                STARTING: begin
                    if (cmd_start_i || cmd_stop_i || cmd_reset_i)
                        ref_rejected <= 1;

                    if (ref_count == 2) begin
                        ref_io_start <= 1;
                        if (CPU_PRESENT)
                            ref_cpu_start <= 1;

                        ref_state <= RUN;
                        ref_count <= 0;
                    end else begin
                        ref_count <= ref_count + 1'b1;
                        if (ref_count == 0)
                            ref_soft_reset <= 1;
                    end
                end

                RUN: begin
                    if (cmd_stop_i || cmd_reset_i) begin
                        ref_io_stop <= 1;
                        if (CPU_PRESENT)
                            ref_cpu_stop <= 1;

                        if (cmd_reset_i) begin
                            ref_valid_io <= 0;
                            ref_valid_cpu <= 0;
                        end

                        ref_state <= STOPPING;
                        ref_count <= 0;
                        ref_soft_reset <= 1;
                    end
                end

                STOPPING: begin
                    if (cmd_start_i || cmd_stop_i || cmd_reset_i)
                        ref_rejected <= 1;

                    if (ref_count == 3) begin
                        ref_state <= LOAD;
                        ref_count <= 0;
                    end else begin
                        ref_count <= ref_count + 1'b1;
                        if (ref_count == 0)
                            ref_soft_reset <= 1;
                    end
                end

                default: begin
                    ref_state <= LOAD;
                end

            endcase

            // The RTL reports the state from before this clock edge.
            ref_status <= ref_state;

            seen_clock <= 1;
        end
    end

endmodule

`default_nettype wire
