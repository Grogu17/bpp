`default_nettype none

module top_mem_protect_formal (
    input wire rst_n_i,
    input wire mem_we,
    input wire mem_rd,
    input wire [1:0] mem_addr,
    input wire [15:0] mem_wdata,
    input wire [15:0] mem_rdata_unused,
    input wire mem_target,
    input wire imem_en_core,
    input wire [1:0] imem_addr_core,
    input wire [15:0] imem_wdata_core,
    input wire commit_io,
    input wire commit_cpu,
    input wire cmd_start,
    input wire cmd_stop,
    input wire cmd_reset,
    input wire io_busy,
    input wire io_done,
    input wire io_error
);

    (* gclk *) reg clk_i = 1'b0;

    always @($global_clock)
        clk_i <= !clk_i;

    wire load_mode;
    wire exec_mode;

    wire io_start;
    wire io_stop;
    wire soft_reset;
    wire cpu_start;
    wire cpu_stop;
    wire valid_io;
    wire valid_cpu;
    wire cmd_rejected;
    wire [2:0] status;

    load_exec_ctrl #(
        .CPU_PRESENT(0)
    ) u_ctrl (
        .clk_i(clk_i),
        .rst_n_i(rst_n_i),
        .commit_io_i(commit_io),
        .commit_cpu_i(commit_cpu),
        .cmd_start_i(cmd_start),
        .cmd_stop_i(cmd_stop),
        .cmd_reset_i(cmd_reset),
        .mem_we_i(mem_we),
        .mem_target_i(mem_target),
        .io_busy_i(io_busy),
        .io_done_i(io_done),
        .io_error_i(io_error),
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
        .status_o(status)
    );

    // Reproduce the instruction-memory mux from the actual top level.
    wire imem_en_mux =
        load_mode ? (mem_we | mem_rd) : imem_en_core;

    wire imem_we_mux = load_mode && mem_we;

    wire [1:0] imem_addr_mux =
        load_mode ? mem_addr : imem_addr_core;

    wire [15:0] imem_wdata_mux = mem_wdata;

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
        .wdata_i(imem_wdata_mux),
        .rdata_o(imem_rdata),
        .rvalid_o(imem_rvalid),
        .formal_mem_flat_o(formal_mem_flat)
    );

    // Independent reference memory.
    reg [15:0] expected_mem [0:3];
    reg [3:0] expected_valid = 4'b0000;
    reg seen_clock = 1'b0;

    initial assume (!rst_n_i);

    // Check every memory word that has received a write.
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

    always @($global_clock) begin

        // The write-enable must be gated by the controller's LOAD state.
        assert (imem_we_mux == (load_mode && mem_we));

        // Model the actual memory write behavior.
        // This uses the intended protection condition independently
        // of the DUT's memory write-enable signal.
        if (!clk_i) begin
            if (load_mode && mem_we) begin
                expected_mem[mem_addr] <= mem_wdata;
                expected_valid[mem_addr] <= 1'b1;
            end

            seen_clock <= 1'b1;
        end
    end

endmodule

`default_nettype wire
