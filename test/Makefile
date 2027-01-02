# Makefile
# See https://docs.cocotb.org/en/stable/quickstart.html for more info

# defaults
SIM ?= icarus
FST ?= -fst # Use more efficient FST format
TOPLEVEL_LANG ?= verilog
SRC_DIR = $(PWD)/../src
PROJECT_SOURCES = sram_bb.v common/reset_sync.v loader/io_imem.v loader/spi_loader.v loader/load_exec_ctrl.v io_engine/io_regs.v io_engine/io_csr.v io_engine/shift_engine.v io_engine/io_core.v pin_controller/in_sync_edge.v pin_controller/pin_ownership.v pin_controller/out_latches.v pin_controller/dir_od_ctrl.v pin_controller/pin_map.v timing/timer_counter.v timing/clk_div_delay.v tt_um_protoemu_top.v

# IHP SRAM behavioural models, used for both RTL and gate-level simulation.
SRAM_MODEL = $(PWD)/sram_model/RM_IHPSG13_1P_256x16_c2_bm_bist.v $(PWD)/sram_model/RM_IHPSG13_1P_core_behavioral_bm_bist.v
VERILOG_SOURCES += $(SRAM_MODEL)
COMPILE_ARGS += -DFUNCTIONAL -DSIM

ifneq ($(GATES),yes)

# RTL simulation:
SIM_BUILD				= sim_build/rtl
VERILOG_SOURCES += $(addprefix $(SRC_DIR)/,$(PROJECT_SOURCES))

else

# Gate level simulation:
SIM_BUILD				= sim_build/gl
COMPILE_ARGS    += -DGL_TEST
COMPILE_ARGS    += -DFUNCTIONAL
COMPILE_ARGS    += -DSIM
# Cell models for the PDK in $(PDK) (ihp-sg13cmos5l or ihp-sg13g2), e.g. sg13cmos5l_stdcell.v
PDK ?= ihp-sg13cmos5l
PDK_CELL_PREFIX = $(patsubst ihp-%,%,$(PDK))
PDK_LIBS_REF = $(PDK_ROOT)/$(PDK)/libs.ref
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_io/verilog/$(PDK_CELL_PREFIX)_io.v
# Newer PDK versions ship the UDP (user-defined primitive) models in a separate file
VERILOG_SOURCES += $(wildcard $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_udp.v)
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_stdcell.v

# this gets copied in by the GDS action workflow
VERILOG_SOURCES += $(PWD)/gate_level_netlist.v

endif

# Allow sharing configuration between design and testbench via `include`:
COMPILE_ARGS 		+= -I$(SRC_DIR)

# Include the testbench sources:
VERILOG_SOURCES += $(PWD)/tb.v
TOPLEVEL = tb

# RTL simulation exercises the complete internal verification suite.
# Gate-level netlists are flattened/optimized, so RTL hierarchy probes are
# unavailable. Run the external-interface gate-level smoke tests only.
ifeq ($(GATES),yes)
COCOTB_TEST_MODULES = test
export COCOTB_TEST_FILTER := .*\.\(test_reset_and_safe_pin_state\|test_external_reset_during_run_preserves_memory\|test_loader_idle_state\|test_spi_write_and_readback\|test_spi_invalid_crc\|test_spi_unknown_command\|test_spi_out_of_range_address\|test_spi_write_cpu_rejected\|test_spi_short_frame_rejected_without_write\|test_spi_overlong_frame_rejected_without_write\|test_spi_partial_frame_cs_abort_rejected_without_write\|test_spi_external_reset_during_partial_frame\|test_reset_command_clears_program_validity\|test_spi_complete_response_alignment\|test_spi_last_valid_memory_address\|test_spi_read_command_rejected_during_run\|test_spi_reset_invalidates_program_while_in_load\|test_repeated_commit_start_stop_cycles\|test_repeated_reset_during_run\|test_spi_loaded_program_executes_to_halt\|test_spi_loaded_program_drives_uo_output\|test_write_after_commit_invalidates_program\|test_loader_memory_integrity_across_run_stop_reset\|test_commit_start_write_protection_stop\)$
else
# List test modules to run, separated by commas and without the .py suffix:
COCOTB_TEST_MODULES = test,test_major,test_major_serial
endif

# include cocotb's make rules to take care of the simulator setup
include $(shell cocotb-config --makefiles)/Makefile.sim
