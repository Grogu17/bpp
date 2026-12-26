`default_nettype none

module mem_write_protect_formal (
    input wire rst_n_i,
    input wire commit_io_i,
    input wire commit_cpu_i,
    input wire cmd_start_i,
    input wire cmd_stop_i,
    input wire cmd_reset_i,
    input wire mem_we_i,
    input wire mem_rd_i,
    input wire mem_target_i,
    input wire core_en_i,
    input wire [1:0] mem_addr_i,
    input wire [1:0] core_addr_i,
    input wire [15:0] mem_wdata_i,
    input wire io_busy_i,
    input wire io_done_i,
    input wire io_error_i
);

    (* gclk *) reg clk_i = 1'b0;

    always @($global_clock)
        clk_i <= !clk_i;

    wire load_mode;
    wire exec_mode;
    wire io_start, io_stop, soft_reset;
    wire cpu_start, cpu_stop;
    wire valid_io, valid_cpu;
    wire cmd_rejected;
    wire [2:0] mode_status;

    load_exec_ctrl #(
        .CPU_PRESENT(0)
    ) u_mode (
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
        .load_mode_o(load_mode),
        .exec_mode_o(exec_mode),
        .io_start_o(io_start),
        .io_stop_o(io_stop),
        .soft_reset_o(soft_reset),
        .cpu_start_o(cpu_start),
        .cpu_stop_o(cpu_stop),
        .program_valid_io_o(valid_io),
        .program_valid_cpu_o(valid_cpu),
        .cmd_rejected_o(cmd_rejected),
        .status_o(mode_status)
    );

    // Same memory multiplexing logic as the actual top level.
    wire imem_en_mux =
        load_mode ? (mem_we_i | mem_rd_i) : core_en_i;

    wire imem_we_mux = load_mode && mem_we_i;

    wire [1:0] imem_addr_mux =
        load_mode ? mem_addr_i : core_addr_i;

    wire [15:0] imem_rdata;
    wire imem_rvalid;
    wire [63:0] formal_mem_flat;

    io_imem #(
        .ADDR_W(2)
    ) u_imem (
        .clk_i(clk_i),
        .rst_n_i(rst_n_i),
        .en_i(imem_en_mux),
        .we_i(imem_we_mux),
        .addr_i(imem_addr_mux),
        .wdata_i(mem_wdata_i),
        .rdata_o(imem_rdata),
        .rvalid_o(imem_rvalid),
        .formal_mem_flat_o(formal_mem_flat)
    );

    // The write-enable must be exactly the LOAD-mode gated request.
    always @($global_clock) begin
        assert (imem_we_mux == (load_mode && mem_we_i));

        // No loader write may reach memory outside LOAD mode.
        if (!load_mode)
            assert (!imem_we_mux);

        // A write request must also enable the memory.
        if (imem_we_mux)
            assert (imem_en_mux);
    end

    // Independent reference model for all four memory words.
    reg [15:0] expected_mem [0:3];
    reg [3:0] expected_valid = 4'b0000;
    reg seen_clock = 1'b0;

    genvar i;
    generate
        for (i = 0; i < 4; i = i + 1) begin: gen_mem_check
            always @($global_clock) begin
                if (seen_clock && expected_valid[i])
                    assert (
                        formal_mem_flat[i*16 +: 16]
                        == expected_mem[i]
                    );
            end
        end
    endgenerate

    initial assume (!rst_n_i);

    always @($global_clock) begin
        if (!seen_clock)
            assert (expected_valid == 4'b0000);

        // Model writes using the pre-edge mode and actual memory enable.
        if (!clk_i) begin
            if (imem_en_mux && imem_we_mux) begin
                expected_mem[imem_addr_mux] <= mem_wdata_i;
                expected_valid[imem_addr_mux] <= 1'b1;
            end

            seen_clock <= 1'b1;
        end
    end

endmodule

`default_nettype wire
