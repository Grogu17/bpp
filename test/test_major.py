# SPDX-License-Identifier: Apache-2.0
# Major integrated and randomized verification campaigns.

import random
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge, Timer

from test import reset_dut, make_frame, spi_frame


async def boot_program(dut, words):
    """Reset, load an I/O program through SPI, commit and start it."""
    await reset_dut(dut)

    for address, instruction in enumerate(words):
        await spi_frame(
            dut,
            make_frame(cmd=0x01, addr=address, data=instruction)
        )

    await spi_frame(dut, make_frame(cmd=0x04, data=0x0001))
    await spi_frame(dut, make_frame(cmd=0x05))
    await ClockCycles(dut.clk, max(12, len(words) * 5 + 12))


def reg_value(dut, index):
    return int(dut.user_project.u_regs.regs[index].value)


@cocotb.test()
async def test_major_cpu_io_csr_wait_bpin(dut):
    """Exercise IN, CSR, WAIT and BPIN through the integrated design."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x125A,  # MOVI R1, 0x5A
        0xD200,  # CSRW R1, PIN_OD
        0xE400,  # CSRR R2, PIN_OD
        0x8600,  # IN R3, ui_in
        0xA0C0,  # WAIT for low level on P3
        0x18A5,  # MOVI R4, 0xA5
        0x0100,  # HALT
    ]

    await boot_program(dut, words)

    core = dut.user_project.u_core

    assert int(core.done_o.value) == 1, "Program did not finish."
    assert int(core.error_o.value) == 0, "Unexpected CPU error."
    assert reg_value(dut, 1) == 0x005A
    assert reg_value(dut, 2) == 0x005A, "CSRR failed."
    assert reg_value(dut, 3) == 0x0002, "IN failed to capture ui_in."
    assert reg_value(dut, 4) == 0x00A5, "WAIT did not resume."
    assert int(dut.user_project.u_csr.pin_od.value) == 0x5A

    dut._log.info("IN/CSR/WAIT integration campaign PASSED")

    # BPIN: branch if P3 is low, skipping the first MOVI.
    bpin_words = [
        0x90C1,  # BPIN polarity=0, pin=3, offset=+1
        0x1211,  # Skipped
        0x1222,  # Executed
        0x0100,  # HALT
    ]

    await boot_program(dut, bpin_words)

    assert int(core.done_o.value) == 1
    assert int(core.error_o.value) == 0
    assert reg_value(dut, 1) == 0x0022, "BPIN branch failed."

    dut._log.info("BPIN control-flow campaign PASSED")


@cocotb.test()
async def test_randomized_alu_reference_campaign(dut):
    """Compare a deterministic random ALU program with a Python model."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    rng = random.Random(0xBEEF2026)
    expected = [0] * 8
    words = []

    # Initialise all eight registers.
    for rd in range(8):
        value = rng.randrange(0, 256)
        expected[rd] = value
        words.append(0x1000 | (rd << 9) | value)

    # Generate 48 dependent operations.
    supported_fns = (0, 1, 2, 3, 4, 7)

    for _ in range(48):
        rd = rng.randrange(8)
        rs = rng.randrange(8)
        fn = rng.choice(supported_fns)

        a = expected[rd]
        b = expected[rs]

        if fn == 0:
            result = (a + b) & 0xFFFF
        elif fn == 1:
            result = (a - b) & 0xFFFF
        elif fn == 2:
            result = a & b
        elif fn == 3:
            result = a | b
        elif fn == 4:
            result = a ^ b
        else:
            result = b

        words.append(
            0x2000 | (rd << 9) | (rs << 6) | (fn << 3)
        )
        expected[rd] = result

    words.append(0x0100)  # HALT

    await boot_program(dut, words)

    core = dut.user_project.u_core

    assert int(core.done_o.value) == 1, "Random program did not halt."
    assert int(core.error_o.value) == 0, "Random program raised an error."

    actual = [reg_value(dut, i) for i in range(8)]

    assert actual == expected, (
        "Random ALU/reference mismatch.\n"
        f"Seed: 0xBEEF2026\n"
        f"Expected: {[hex(x) for x in expected]}\n"
        f"Actual:   {[hex(x) for x in actual]}"
    )

    dut._log.info(
        "Random ALU campaign PASSED: 48 operations, "
        "all eight registers matched."
    )


@cocotb.test()
async def test_major_illegal_instruction_campaign(dut):
    """Verify representative illegal instructions fail safely."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    illegal_programs = [
        (0xF000, "Reserved opcode"),

        # Opcode 0: every invalid sub-opcode (4 through 15).
        *[
            (subop << 8, f"Invalid opcode-0 sub-opcode {subop}")
            for subop in range(4, 16)
        ],

        # NOP, HALT and RET: every reserved low-byte bit.
        *[
            (subop << 8 | (1 << bit),
             f"{name} reserved bit {bit}")
            for subop, name in ((0, "NOP"), (1, "HALT"), (2, "RET"))
            for bit in range(8)
        ],

        # WAITR: every reserved low-five-bit position.
        *[
            (0x0300 | (1 << bit), f"WAITR reserved bit {bit}")
            for bit in range(5)
        ],

        # Conditional branch conditions 3 through 7.
        (0x50C0, "Reserved branch condition 3"),
        (0x5100, "Reserved branch condition 4"),
        (0x5140, "Reserved branch condition 5"),
        (0x5180, "Reserved branch condition 6"),
        (0x51C0, "Reserved branch condition 7"),

        # Immediate PIN invalid port.
        (0x6300, "Invalid immediate PIN port"),

        # IN reserved fields and invalid port.
        (0x8801, "IN reserved bit 0"),
        (0x8802, "IN reserved bit 1"),
        (0x8804, "IN reserved bit 2"),
        (0x8808, "IN reserved bit 3"),
        (0x8810, "IN reserved bit 4"),
        (0x8820, "IN reserved bit 5"),
        # IN: every invalid port value (3 through 7).
        *[
            (0x8200 | (port << 6), f"Invalid IN port {port}")
            for port in range(3, 8)
        ],

        # ALU reserved fields.
        (0x2001, "ALU reserved bit 0"),
        (0x2002, "ALU reserved bit 1"),
        (0x2004, "ALU reserved bit 2"),

        # ADDI malformed encoding.
        (0x3100, "Reserved ADDI bit"),

        # SHIFT reserved fields.
        (0xC001, "SHIFT reserved bit 0"),
        (0xC002, "SHIFT reserved bit 1"),
        (0xC004, "SHIFT reserved bit 2"),

        # CSRW and CSRR reserved fields.
        (0xD001, "CSRW reserved bit 0"),
        (0xD002, "CSRW reserved bit 1"),
        (0xD004, "CSRW reserved bit 2"),
        (0xD008, "CSRW reserved bit 3"),
        (0xE001, "CSRR reserved bit 0"),
        (0xE002, "CSRR reserved bit 1"),
        (0xE004, "CSRR reserved bit 2"),
        (0xE008, "CSRR reserved bit 3"),

        # WAITPIN reserved fields.
        (0xA9D1, "WAITPIN reserved bit 0"),
        (0xA9D2, "WAITPIN reserved bit 1"),
        (0xA9D4, "WAITPIN reserved bit 2"),
        (0xA9D8, "WAITPIN reserved bit 3"),

        # BPIN and WAITPIN: every invalid pin index (24 through 31).
        *[
            (0x9000 | (pin << 6),
             f"BPIN invalid pin index {pin}")
            for pin in range(24, 32)
        ],
        *[
            (0xA000 | (pin << 6),
             f"WAITPIN invalid pin index {pin}")
            for pin in range(24, 32)
        ],
    ]

    for instruction, label in illegal_programs:
        core = dut.user_project.u_core
        illegal_seen = []

        async def monitor_illegal_event():
            while True:
                await RisingEdge(dut.clk)
                await Timer(1, unit="ns")
                if int(core.ev_illegal_o.value):
                    illegal_seen.append(True)

        monitor_task = cocotb.start_soon(monitor_illegal_event())

        await boot_program(dut, [instruction, 0x0100])

        monitor_task.cancel()

        assert illegal_seen, (
            f"{label}: illegal event pulse was never observed."
        )

        assert int(core.done_o.value) == 1, (
            f"{label}: core did not terminate."
        )
        assert int(core.error_o.value) == 1, (
            f"{label}: error flag not raised."
        )
        assert int(core.busy_o.value) == 0, (
            f"{label}: core remained busy."
        )

    dut._log.info(
        f"Illegal-instruction campaign PASSED: "
        f"{len(illegal_programs)} malformed instruction encodings."
    )


@cocotb.test()
async def test_major_csr_readback_and_reserved_addresses(dut):
    """Verify writable CSR readback, coercion, VERSION and reserved addresses."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    def movi16(reg, value):
        value &= 0xFFFF
        return [
            0x1000 | (reg << 9) | (value & 0xFF),
            0x1100 | (reg << 9) | ((value >> 8) & 0xFF),
        ]

    def csrw(reg, addr):
        return 0xD000 | (reg << 9) | (addr << 4)

    def csrr(reg, addr):
        return 0xE000 | (reg << 9) | (addr << 4)

    # Write six writable CSRs and read each one into a separate GPR.
    cases = [
        (0x00, 0x005A, 2, 0x005A),  # PIN_OD
        (0x01, 0x0000, 3, 0x0001),  # SH_DIV: zero coerces to one
        (0x02, 0x0015, 4, 0x0015),  # SH_CFG
        (0x03, 0x4128, 5, 0x4128),  # SH_PINS
        (0x04, 0x1234, 6, 0x1234),  # TMR_CMP
        (0x05, 0x0003, 7, 0x0003),  # TMR_CFG
    ]

    words = []
    for addr, value, read_reg, expected in cases:
        words += movi16(1, value)
        words.append(csrw(1, addr))
        words.append(csrr(read_reg, addr))

    words.append(0x0100)  # HALT

    await boot_program(dut, words)

    core = dut.user_project.u_core
    assert int(core.done_o.value) == 1, "CSR program did not halt."
    assert int(core.error_o.value) == 0, "CSR program raised a CPU error."

    for addr, value, read_reg, expected in cases:
        actual = reg_value(dut, read_reg)
        assert actual == expected, (
            f"CSR 0x{addr:02X}: expected 0x{expected:04X}, "
            f"read 0x{actual:04X}"
        )

    # Reserved CSR writes must be ignored; reads must return zero.
    reserved_words = [
        *movi16(1, 0xBEEF),
        csrw(1, 0x09),
        csrr(2, 0x09),
        csrr(3, 0x1F),  # VERSION
        0x0100,         # HALT
    ]

    await boot_program(dut, reserved_words)

    assert int(core.done_o.value) == 1, "Reserved-CSR program did not halt."
    assert int(core.error_o.value) == 0, "Reserved CSR access raised an error."
    assert reg_value(dut, 2) == 0x0000, "Reserved CSR read did not return zero."
    assert reg_value(dut, 3) == 0x0001, "VERSION CSR did not return 1."

    dut._log.info(
        "CSR campaign PASSED: six writable CSR readbacks, "
        "SH_DIV zero coercion, reserved address and VERSION."
    )


@cocotb.test()
async def test_major_csr_reset_defaults(dut):
    """Verify programmed CSR values return to defaults after hardware reset."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    def movi16(reg, value):
        value &= 0xFFFF
        return [
            0x1000 | (reg << 9) | (value & 0xFF),
            0x1100 | (reg << 9) | ((value >> 8) & 0xFF),
        ]

    def csrw(reg, addr):
        return 0xD000 | (reg << 9) | (addr << 4)

    def csrr(reg, addr):
        return 0xE000 | (reg << 9) | (addr << 4)

    # Phase 1: deliberately program non-default values.
    write_cases = [
        (0x00, 0x005A),
        (0x01, 0x0123),
        (0x02, 0x0015),
        (0x03, 0x4128),
        (0x04, 0x5678),
        (0x05, 0x0003),
        (0x06, 0xCAFE),
    ]

    write_words = []
    for addr, value in write_cases:
        write_words += movi16(1, value)
        write_words.append(csrw(1, addr))

    write_words.append(0xF000)  # Deliberately illegal opcode
    await boot_program(dut, write_words)

    csr = dut.user_project.u_csr
    core = dut.user_project.u_core

    assert int(core.error_o.value) == 1, "Illegal instruction did not raise CPU error."
    assert int(csr.sticky.value) & 0x04, "Illegal-instruction sticky flag was not set."

    assert int(csr.pin_od.value) == 0x5A
    assert int(csr.sh_div.value) == 0x0123
    assert int(csr.sh_cfg.value) == 0x15
    assert int(csr.sh_pins.value) == 0x4128
    assert int(csr.tmr_cmp.value) == 0x5678
    assert int(csr.tmr_en.value) == 1
    assert int(csr.tmr_periodic.value) == 1

    # Phase 2: hardware reset, then read every implemented readable CSR.
    read_words = [
        csrr(addr, addr) for addr in range(8)
    ]
    read_words.append(0x0100)  # HALT

    await boot_program(dut, read_words)

    expected = [
        0x0000,  # PIN_OD
        0x0001,  # SH_DIV
        0x0000,  # SH_CFG
        0x7FFF,  # SH_PINS
        0x0000,  # TMR_CMP
        0x0000,  # TMR_CFG
        0x0000,  # TMR_COUNT
        0x0000,  # STATUS
    ]

    core = dut.user_project.u_core
    assert int(core.done_o.value) == 1, "Reset-readback program did not halt."
    assert int(core.error_o.value) == 0, "Reset-readback program raised an error."

    for addr, value in enumerate(expected):
        actual = reg_value(dut, addr)
        assert actual == value, (
            f"CSR reset default failed at address 0x{addr:02X}: "
            f"expected 0x{value:04X}, got 0x{actual:04X}"
        )

    assert int(csr.sticky.value) == 0, "Sticky status flags survived reset."

    dut._log.info("CSR RESET PASS: all eight readable CSR defaults verified.")

@cocotb.test()
async def test_major_illegal_error_reset_and_recovery(dut):
    """Verify illegal termination, hardware reset, and fresh execution."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    core = dut.user_project.u_core
    regs = dut.user_project.u_regs.regs

    # Phase 1: Populate every GPR, then deliberately execute an illegal opcode.
    initial_values = [
        0x11, 0x22, 0x33, 0x44,
        0x55, 0x66, 0x77, 0x88,
    ]

    error_program = [
        0x1000 | (index << 9) | value
        for index, value in enumerate(initial_values)
    ]
    error_program.append(0xF000)

    await boot_program(dut, error_program)

    assert int(core.error_o.value) == 1, (
        "Illegal instruction did not raise CPU error."
    )
    assert int(core.done_o.value) == 1, (
        "CPU did not terminate after illegal instruction."
    )
    assert int(core.busy_o.value) == 0, (
        "CPU remained busy after illegal instruction."
    )

    for index, expected in enumerate(initial_values):
        actual = int(regs[index].value)
        assert actual == expected, (
            f"Before reset, R{index}: expected 0x{expected:04X}, "
            f"got 0x{actual:04X}"
        )

    # Phase 2: Apply hardware reset and inspect CPU state immediately.
    await reset_dut(dut)

    assert int(core.busy_o.value) == 0, "busy was not cleared by reset."
    assert int(core.done_o.value) == 0, "done was not cleared by reset."
    assert int(core.error_o.value) == 0, "error survived hardware reset."
    assert int(core.pc.value) == 0, "PC was not reset to zero."
    assert int(core.state.value) == 0, "CPU did not return to ST_FETCH."
    assert int(core.ev_illegal_o.value) == 0, (
        "Illegal-instruction event survived reset."
    )

    for index in range(8):
        actual = int(regs[index].value)
        assert actual == 0, (
            f"R{index} survived hardware reset: got 0x{actual:04X}"
        )

    # Phase 3: Load a fresh valid program without another hardware reset.
    recovery_program = [
        0x125A,  # MOVI R1, 0x5A
        0x0100,  # HALT
    ]

    for address, instruction in enumerate(recovery_program):
        await spi_frame(
            dut,
            make_frame(cmd=0x01, addr=address, data=instruction)
        )

    await spi_frame(dut, make_frame(cmd=0x04, data=0x0001))
    await spi_frame(dut, make_frame(cmd=0x05))

    await ClockCycles(dut.clk, 30)

    assert int(core.done_o.value) == 1, (
        "Fresh program did not complete after reset."
    )
    assert int(core.error_o.value) == 0, (
        "CPU error remained asserted during recovery."
    )
    assert int(core.busy_o.value) == 0, (
        "CPU remained busy after recovery program halted."
    )
    assert reg_value(dut, 1) == 0x005A, (
        "Recovery program did not write the expected R1 value."
    )

    for index in [0, 2, 3, 4, 5, 6, 7]:
        assert int(regs[index].value) == 0, (
            f"Unexpected stale value in R{index} after recovery."
        )

    dut._log.info(
        "ERROR RECOVERY PASS: illegal termination, complete GPR/CPU "
        "reset, and successful fresh execution verified."
    )

@cocotb.test()
async def test_major_cpu_reset_during_delay_wait(dut):
    """Verify hardware reset clears an active CPU delay and wait state."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    core = dut.user_project.u_core
    timing = dut.user_project.u_timing

    words = [
        0xBFFF,  # DELAY 4095
        0x125A,  # MOVI R1, 0x5A (must not execute)
        0x0100,  # HALT
    ]

    await boot_program(dut, words)

    # Phase 1: Confirm the CPU is actively waiting on the delay.
    assert int(core.state.value) == 2, (
        "CPU did not enter ST_WAIT during the maximum delay."
    )
    assert int(core.busy_o.value) == 1, (
        "CPU is not busy during the delay."
    )
    assert int(timing.delay_busy_o.value) == 1, (
        "Timing engine is not busy during the delay."
    )
    assert int(timing.delay_count.value) > 0, (
        "Delay counter was not loaded."
    )
    assert reg_value(dut, 1) == 0, (
        "Instruction after DELAY executed prematurely."
    )

    dut._log.info(
        "Active delay confirmed; asserting hardware reset."
    )

    # Phase 2: Assert reset while the CPU is in ST_WAIT.
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)

    assert int(core.state.value) == 0, (
        "CPU did not return to ST_FETCH during reset."
    )
    assert int(core.busy_o.value) == 0, (
        "CPU remained busy during reset."
    )
    assert int(core.done_o.value) == 0, (
        "CPU done flag was not cleared by reset."
    )
    assert int(core.error_o.value) == 0, (
        "CPU error flag was not cleared by reset."
    )
    assert int(core.pc.value) == 0, (
        "CPU program counter was not reset."
    )
    assert int(timing.delay_busy_o.value) == 0, (
        "Delay engine remained busy during reset."
    )
    assert int(timing.delay_count.value) == 0, (
        "Delay counter was not cleared by reset."
    )

    # Phase 3: Release reset and ensure the old operation does not resume.
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 20)

    assert int(core.state.value) == 0, (
        "CPU left ST_FETCH without a new program start."
    )
    assert int(core.busy_o.value) == 0, (
        "CPU restarted unexpectedly after reset."
    )
    assert int(core.done_o.value) == 0, (
        "CPU unexpectedly completed after reset."
    )
    assert int(timing.delay_busy_o.value) == 0, (
        "Old delay resumed after reset release."
    )
    assert int(timing.delay_count.value) == 0, (
        "Old delay counter resumed after reset release."
    )
    assert reg_value(dut, 1) == 0, (
        "Instruction following the interrupted delay executed."
    )

    dut._log.info(
        "CPU DELAY RESET PASS: active ST_WAIT, delay counter, "
        "CPU state, and post-reset recovery verified."
    )

@cocotb.test()
async def test_major_cpu_reset_during_waitpin(dut):
    """Verify reset clears an active WAITPIN and prevents stale resumption."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    core = dut.user_project.u_core

    words = [
        0xA9C0,  # WAIT for P7 HIGH, level-sensitive, timeout disabled
        0x125A,  # MOVI R1, 0x5A (must not execute)
        0x0100,  # HALT
    ]

    await boot_program(dut, words)

    # Phase 1: Confirm that the CPU is blocked in WAITPIN.
    assert int(core.state.value) == 2, (
        "CPU did not enter ST_WAIT during WAITPIN."
    )
    assert int(core.busy_o.value) == 1, (
        "CPU is not busy during WAITPIN."
    )
    assert int(core.wait_is_delay.value) == 0, (
        "WAITPIN was incorrectly identified as a delay."
    )
    assert int(core.wait_armed.value) == 1, (
        "WAITPIN was not armed."
    )
    assert int(core.wait_level.value) == 1, (
        "WAITPIN did not retain the requested HIGH level."
    )
    assert int(core.wait_edge.value) == 0, (
        "WAITPIN was incorrectly configured for edge detection."
    )
    assert int(core.wait_timeout.value) == 0, (
        "WAITPIN timeout should be disabled."
    )
    assert reg_value(dut, 1) == 0, (
        "Instruction following WAITPIN executed prematurely."
    )

    dut._log.info("Active WAITPIN confirmed; asserting hardware reset.")

    # Phase 2: Assert hardware reset while WAITPIN is active.
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)

    assert int(core.state.value) == 0, (
        "CPU did not return to ST_FETCH during reset."
    )
    assert int(core.busy_o.value) == 0, (
        "CPU remained busy during reset."
    )
    assert int(core.done_o.value) == 0, (
        "CPU done flag was not cleared."
    )
    assert int(core.error_o.value) == 0, (
        "CPU error flag was not cleared."
    )
    assert int(core.pc.value) == 0, (
        "CPU program counter was not reset."
    )
    assert int(core.wait_level.value) == 0, (
        "WAITPIN level configuration was not cleared."
    )
    assert int(core.wait_edge.value) == 0, (
        "WAITPIN edge configuration was not cleared."
    )
    assert int(core.wait_timeout.value) == 0, (
        "WAITPIN timeout configuration was not cleared."
    )
    assert int(core.wait_is_delay.value) == 0, (
        "WAIT/delay mode was not cleared."
    )
    assert int(core.wait_armed.value) == 0, (
        "WAITPIN armed state was not cleared."
    )

    # Phase 3: Release reset and generate the old WAITPIN condition.
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 20)

    dut.ui_in.value = 0x82  # P7 HIGH, SPI controls remain idle.
    await ClockCycles(dut.clk, 40)

    assert int(core.state.value) == 0, (
        "CPU left ST_FETCH after reset without a new start."
    )
    assert int(core.busy_o.value) == 0, (
        "CPU restarted unexpectedly after reset."
    )
    assert int(core.done_o.value) == 0, (
        "CPU unexpectedly completed after reset."
    )
    assert int(core.error_o.value) == 0, (
        "CPU error appeared after reset."
    )
    assert reg_value(dut, 1) == 0, (
        "Instruction following interrupted WAITPIN executed."
    )

    dut._log.info(
        "CPU WAITPIN RESET PASS: active wait, wait configuration, "
        "CPU state, and stale-resumption prevention verified."
    )


@cocotb.test()
async def test_major_register_file_read_write_reset(dut):
    """Verify R0 writability, dual reads, and reset of all registers."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    # Initialise all eight registers with distinct values.
    initial = [0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77, 0x88]

    words = []
    for reg, value in enumerate(initial):
        words.append(0x1000 | (reg << 9) | value)

    # ADD R2, R1: R2(0x33) + R1(0x22) = 0x55.
    words.append(0x2000 | (2 << 9) | (1 << 6))

    # MOV R7, R0: verify R0 is independently readable and writable.
    words.append(0x2000 | (7 << 9) | (0 << 6) | (7 << 3))

    words.append(0x0100)  # HALT

    await boot_program(dut, words)

    core = dut.user_project.u_core
    regs = dut.user_project.u_regs.regs

    assert int(core.done_o.value) == 1, "Register program did not halt."
    assert int(core.error_o.value) == 0, "Register program raised an error."

    # Verify initial writes, including R0.
    for index, value in enumerate(initial):
        if index not in (2, 7):
            actual = int(regs[index].value)
            assert actual == value, (
                f"R{index}: expected 0x{value:04X}, got 0x{actual:04X}"
            )

    assert int(regs[2].value) == 0x0055, (
        "Dual-read ADD failed: expected R2=0x0055"
    )
    assert int(regs[7].value) == 0x0011, (
        "R0 read/copy failed: expected R7=0x0011"
    )

    # Apply a fresh hardware reset.
    await reset_dut(dut)

    for index in range(8):
        actual = int(regs[index].value)
        assert actual == 0, (
            f"R{index} was not cleared by reset: got 0x{actual:04X}"
        )

    dut._log.info(
        "REGISTER FILE PASS: R0 writable, dual reads, "
        "all eight registers reset to zero."
    )


@cocotb.test()
async def test_major_waitr_zero_and_nonzero(dut):
    """Verify WAITR skips zero delays and waits for nonzero register values."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x1203,  # MOVI R1, 3
        0x0300,  # WAITR R0: zero, must not start a delay
        0x1411,  # MOVI R2, 0x11
        0x0320,  # WAITR R1: request a three-cycle delay
        0x1622,  # MOVI R3, 0x22
        0x0100,  # HALT
    ]

    delay_requests = []
    timing = dut.user_project.u_timing
    core = dut.user_project.u_core

    async def monitor_delay_requests():
        while True:
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            if int(timing.delay_start_i.value):
                delay_requests.append(
                    int(timing.delay_cycles_i.value)
                )

            if int(core.done_o.value):
                break

    monitor = cocotb.start_soon(monitor_delay_requests())

    await boot_program(dut, words)
    await monitor

    assert int(core.done_o.value) == 1, "WAITR program did not halt."
    assert int(core.error_o.value) == 0, "WAITR raised a CPU error."

    assert reg_value(dut, 1) == 3
    assert reg_value(dut, 2) == 0x0011, "Execution failed after WAITR R0."
    assert reg_value(dut, 3) == 0x0022, "Execution failed after WAITR R1."

    assert delay_requests == [3], (
        f"Expected exactly one three-cycle delay request, "
        f"observed {delay_requests}"
    )

    dut._log.info(
        "WAITR verification PASSED: zero delay skipped, "
        "three-cycle delay requested, execution resumed."
    )


@cocotb.test()
async def test_major_delay_immediate_zero_and_nonzero(dut):
    """Verify immediate DELAY skips zero and waits for nonzero counts."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0xB000,  # DELAY 0: must not start a delay
        0x1211,  # MOVI R1, 0x11
        0xB003,  # DELAY 3: request three cycles
        0x1422,  # MOVI R2, 0x22
        0x0100,  # HALT
    ]

    delay_requests = []
    timing = dut.user_project.u_timing
    core = dut.user_project.u_core

    async def monitor_delay_requests():
        while True:
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            if int(timing.delay_start_i.value):
                delay_requests.append(
                    int(timing.delay_cycles_i.value)
                )

            if int(core.done_o.value):
                break

    monitor = cocotb.start_soon(monitor_delay_requests())

    await boot_program(dut, words)
    await monitor

    assert int(core.done_o.value) == 1, "DELAY program did not halt."
    assert int(core.error_o.value) == 0, "DELAY raised a CPU error."

    assert reg_value(dut, 1) == 0x0011
    assert reg_value(dut, 2) == 0x0022

    assert delay_requests == [3], (
        f"Expected exactly one three-cycle delay request, "
        f"observed {delay_requests}"
    )

    dut._log.info(
        "Immediate DELAY verification PASSED: zero skipped, "
        "three-cycle delay requested, execution resumed."
    )


@cocotb.test()
async def test_major_delay_one_cycle(dut):
    """Verify the minimum nonzero immediate DELAY value."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0xB001,  # DELAY 1
        0x1255,  # MOVI R1, 0x55
        0x0100,  # HALT
    ]

    delay_requests = []
    timing = dut.user_project.u_timing
    core = dut.user_project.u_core

    async def monitor():
        while True:
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            if int(timing.delay_start_i.value):
                delay_requests.append(int(timing.delay_cycles_i.value))

            if int(core.done_o.value):
                break

    monitor_task = cocotb.start_soon(monitor())

    await boot_program(dut, words)
    await monitor_task

    assert int(core.done_o.value) == 1
    assert int(core.error_o.value) == 0
    assert reg_value(dut, 1) == 0x55
    assert delay_requests == [1], (
        f"Expected one one-cycle delay request, observed {delay_requests}"
    )

    dut._log.info("DELAY 1 verification PASSED.")


@cocotb.test()
async def test_major_delay_maximum_4095(dut):
    """Verify maximum immediate DELAY and prevent premature execution."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0xBFFF,  # DELAY 4095
        0x125A,  # MOVI R1, 0x5A
        0x0100,  # HALT
    ]

    delay_requests = []
    timing = dut.user_project.u_timing
    core = dut.user_project.u_core

    async def monitor():
        while True:
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            if int(timing.delay_start_i.value):
                delay_requests.append(int(timing.delay_cycles_i.value))

            if int(core.done_o.value):
                break

    monitor_task = cocotb.start_soon(monitor())

    await boot_program(dut, words)

    assert int(core.done_o.value) == 0, (
        "CPU finished before the maximum delay expired."
    )
    assert int(core.error_o.value) == 0
    assert reg_value(dut, 1) == 0, (
        "Instruction after DELAY executed prematurely."
    )
    assert int(timing.delay_busy_o.value) == 1, (
        "Timing engine is not busy during the maximum delay."
    )

    await ClockCycles(dut.clk, 4100)
    await monitor_task

    assert int(core.done_o.value) == 1, (
        "CPU did not finish after the maximum delay."
    )
    assert int(core.error_o.value) == 0
    assert reg_value(dut, 1) == 0x5A
    assert delay_requests == [4095], (
        f"Expected one 4095-cycle delay request, observed {delay_requests}"
    )

    dut._log.info("DELAY 4095 verification PASSED.")


@cocotb.test()
async def test_major_pin_immediate_all_ports_and_operations(dut):
    """Verify all immediate PIN operations through the integrated CPU."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    def pin_imm(op, port, data):
        return 0x6000 | (op << 10) | (port << 8) | data

    words = [
        # Port 0: UO output latch.
        pin_imm(0, 0, 0x05),  # OR:       00 | 05 = 05
        pin_imm(1, 0, 0x01),  # AND-NOT:  05 & ~01 = 04
        pin_imm(2, 0, 0x06),  # XOR:      04 ^ 06 = 02
        pin_imm(3, 0, 0x25),  # WRITE:    25

        # Port 1: UIO output latch.
        pin_imm(0, 1, 0x03),  # OR:       00 | 03 = 03
        pin_imm(1, 1, 0x01),  # AND-NOT:  03 & ~01 = 02
        pin_imm(2, 1, 0x06),  # XOR:      02 ^ 06 = 04
        pin_imm(3, 1, 0xA5),  # WRITE:    A5

        # Port 2: UIO direction latch.
        pin_imm(0, 2, 0x0F),  # OR:       00 | 0F = 0F
        pin_imm(1, 2, 0x03),  # AND-NOT:  0F & ~03 = 0C
        pin_imm(2, 2, 0x06),  # XOR:      0C ^ 06 = 0A
        pin_imm(3, 2, 0x0F),  # WRITE:    0F

        0x0100,              # HALT
    ]

    await boot_program(dut, words)

    project = dut.user_project
    core = project.u_core

    assert int(core.done_o.value) == 1, "PIN program did not finish."
    assert int(core.error_o.value) == 0, "PIN program raised an error."

    # Check internal latches.
    assert int(project.uo_lat.value) == 0x25
    assert int(project.uio_lat.value) == 0xA5
    assert int(project.dir_lat.value) == 0x0F

    # Check physical outputs.
    assert int(dut.uo_out.value) & 0x7F == 0x25
    assert int(dut.uio_out.value) == 0xA5
    assert int(dut.uio_oe.value) == 0x0F

    dut._log.info(
        "Immediate PIN integration PASSED: "
        "all operations, all three ports, and physical outputs."
    )


@cocotb.test()
async def test_major_pin_immediate_invalid_port_preserves_latches(dut):
    """Invalid immediate PIN port must not alter any pin latch."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    project = dut.user_project
    core = project.u_core
    illegal_seen = []

    async def monitor_illegal_event():
        while True:
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")
            if int(core.ev_illegal_o.value):
                illegal_seen.append(True)

    monitor_task = cocotb.start_soon(monitor_illegal_event())

    words = [
        0x6C25,  # Immediate PIN: WRITE UO = 0x25
        0x6DA5,  # Immediate PIN: WRITE UIO = 0xA5
        0x6E0F,  # Immediate PIN: WRITE direction = 0x0F
        0x6300,  # Invalid immediate PIN port 3
        0x125A,  # MOVI R1, 0x5A -- must not execute
        0x0100,  # HALT -- must not be reached
    ]

    await boot_program(dut, words)
    monitor_task.cancel()

    assert illegal_seen, "Invalid immediate PIN did not raise illegal event."
    assert int(core.done_o.value) == 1, "CPU did not terminate on invalid PIN."
    assert int(core.error_o.value) == 1, "Invalid immediate PIN did not set error."
    assert int(core.busy_o.value) == 0, "CPU remained busy after invalid PIN."

    assert int(project.uo_lat.value) == 0x25, (
        "Invalid immediate PIN changed the UO latch."
    )
    assert int(project.uio_lat.value) == 0xA5, (
        "Invalid immediate PIN changed the UIO latch."
    )
    assert int(project.dir_lat.value) == 0x0F, (
        "Invalid immediate PIN changed the direction latch."
    )

    assert reg_value(dut, 1) == 0, (
        "Instruction after invalid immediate PIN executed unexpectedly."
    )

    dut._log.info(
        "Invalid immediate PIN integration PASSED: "
        "illegal event observed, all latches preserved, execution stopped."
    )


@cocotb.test()
async def test_major_pin_register_all_ports_and_operations(dut):
    """Verify register-based PIN operations on every valid port."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    def movi16(reg, value):
        value &= 0xFFFF
        return [
            0x1000 | (reg << 9) | (value & 0xFF),
            0x1100 | (reg << 9) | ((value >> 8) & 0xFF),
        ]

    def pin_reg(reg, port, op):
        return 0x7000 | (reg << 9) | (port << 7) | (op << 5)

    # Each operation receives its operand from R1.
    cases = [
        # UO: OR, AND-NOT, XOR, WRITE -> 0x25
        (0, 0, 0x05),
        (0, 1, 0x01),
        (0, 2, 0x06),
        (0, 3, 0x25),

        # UIO: OR, AND-NOT, XOR, WRITE -> 0xA5
        (1, 0, 0x03),
        (1, 1, 0x01),
        (1, 2, 0x06),
        (1, 3, 0xA5),

        # Direction: OR, AND-NOT, XOR, WRITE -> 0x0F
        (2, 0, 0x0F),
        (2, 1, 0x03),
        (2, 2, 0x06),
        (2, 3, 0x0F),
    ]

    words = []
    for port, op, data in cases:
        words += movi16(1, data)
        words.append(pin_reg(1, port, op))

    words.append(0x0100)  # HALT

    await boot_program(dut, words)

    assert int(dut.user_project.u_core.done_o.value) == 1, (
        "Core did not finish the register-based PIN program"
    )
    assert int(dut.user_project.u_core.error_o.value) == 0, (
        "Register-based PIN program reported an error"
    )

    assert int(dut.user_project.uo_lat.value) == 0x25, (
        f"UO latch expected 0x25, got "
        f"0x{int(dut.user_project.uo_lat.value):02X}"
    )
    assert int(dut.user_project.uio_lat.value) == 0xA5, (
        f"UIO latch expected 0xA5, got "
        f"0x{int(dut.user_project.uio_lat.value):02X}"
    )
    assert int(dut.user_project.dir_lat.value) == 0x0F, (
        f"Direction latch expected 0x0F, got "
        f"0x{int(dut.user_project.dir_lat.value):02X}"
    )

    assert int(dut.uo_out.value) & 0x7F == 0x25, (
        "Physical UO output does not match the programmed value"
    )
    assert int(dut.uio_out.value) == 0xA5, (
        "Physical UIO output does not match the programmed value"
    )
    assert int(dut.uio_oe.value) == 0x0F, (
        "UIO output-enable does not match the programmed direction"
    )

    dut._log.info(
        "REGISTER PIN PASS: all operations verified on UO, UIO and direction"
    )


@cocotb.test()
async def test_major_register_pin_invalid_encodings(dut):
    """Verify malformed register-PIN instructions terminate safely."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    invalid_cases = [
        (0x7380, "Invalid port 3"),
        (0x7201, "Reserved bit 0 set"),
        (0x7202, "Reserved bit 1 set"),
        (0x7204, "Reserved bit 2 set"),
        (0x7208, "Reserved bit 3 set"),
        (0x7210, "Reserved bit 4 set"),
    ]

    expected_uo = 0x2A
    expected_uio = 0x3C
    expected_dir = 0x0F

    for instruction, label in invalid_cases:
        # Establish nonzero output state before the malformed instruction.
        words = [
            0x6C2A,       # WRITE UO = 0x2A
            0x6D3C,       # WRITE UIO = 0x3C
            0x6E0F,       # WRITE direction = 0x0F
            instruction,
            0x0100,       # HALT must not execute
        ]

        core = dut.user_project.u_core
        illegal_seen = []

        async def monitor_illegal_event():
            while True:
                await RisingEdge(dut.clk)
                await Timer(1, unit="ns")
                if int(core.ev_illegal_o.value):
                    illegal_seen.append(True)

        monitor_task = cocotb.start_soon(monitor_illegal_event())

        await boot_program(dut, words)

        monitor_task.cancel()

        assert illegal_seen, (
            f"{label}: illegal event pulse was never observed"
        )

        assert int(core.done_o.value) == 1, (
            f"{label}: core did not terminate"
        )
        assert int(core.error_o.value) == 1, (
            f"{label}: error flag was not raised"
        )
        assert int(core.busy_o.value) == 0, (
            f"{label}: core remained busy"
        )

        actual_uo = int(dut.user_project.uo_lat.value)
        actual_uio = int(dut.user_project.uio_lat.value)
        actual_dir = int(dut.user_project.dir_lat.value)

        assert actual_uo == expected_uo, (
            f"{label}: UO latch changed to 0x{actual_uo:02X}"
        )
        assert actual_uio == expected_uio, (
            f"{label}: UIO latch changed to 0x{actual_uio:02X}"
        )
        assert actual_dir == expected_dir, (
            f"{label}: direction latch changed to 0x{actual_dir:02X}"
        )

        dut._log.info(f"REGISTER PIN INVALID PASS: {label}")

    dut._log.info(
        "Register-PIN invalid encoding campaign PASSED: "
        "invalid port and all five reserved-bit cases."
    )


@cocotb.test()
async def test_major_in_uio_and_output_latches(dut):
    """Verify IN reads UIO inputs and combined output latches."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0xADC0,  # WAIT until P23 (uio_in[7]) becomes high
        0x8240,  # IN R1, port 1 (UIO inputs)
        0x6C5A,  # WRITE UO latch = 0x5A
        0x6DA5,  # WRITE UIO latch = 0xA5
        0x8480,  # IN R2, port 2 (combined output latches)
        0x0100,  # HALT
    ]

    await boot_program(dut, words)

    core = dut.user_project.u_core

    # The CPU should be waiting for P23 to become high.
    assert int(core.done_o.value) == 0, (
        "Program terminated before the external input was applied."
    )

    # Drive UIO bit 7 high. The input synchronizer needs clock cycles
    # before the CPU can observe the new value.
    dut.uio_in.value = 0x80
    await ClockCycles(dut.clk, 40)

    assert int(core.done_o.value) == 1, "IN program did not finish."
    assert int(core.error_o.value) == 0, "IN program raised an error."

    assert reg_value(dut, 1) == 0x0080, (
        f"IN port 1 failed: expected 0x0080, "
        f"got 0x{reg_value(dut, 1):04X}"
    )

    assert int(dut.user_project.uo_lat.value) == 0x5A
    assert int(dut.user_project.uio_lat.value) == 0xA5

    assert reg_value(dut, 2) == 0xA55A, (
        f"IN port 2 failed: expected 0xA55A, "
        f"got 0x{reg_value(dut, 2):04X}"
    )

    dut._log.info("IN UIO AND OUTPUT-LATCH TEST PASSED")


@cocotb.test()
async def test_major_bpin_p23_low_branch(dut):
    """Verify BPIN branches on low level at P23 (uio_in[7])."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x95C1,  # BPIN P23 LOW, offset +1
        0x1211,  # Skipped when P23 is low
        0x1222,  # Executed when branch is taken
        0x0100,  # HALT
    ]

    await boot_program(dut, words)

    core = dut.user_project.u_core

    assert int(core.done_o.value) == 1, "P23 low-branch program did not finish."
    assert int(core.error_o.value) == 0, "Unexpected CPU error in P23 low branch."
    assert reg_value(dut, 1) == 0x0022, (
        f"P23 low branch failed: expected R1=0x0022, "
        f"got 0x{reg_value(dut, 1):04X}"
    )

    dut._log.info("BPIN P23 LOW-LEVEL BRANCH TEST PASSED")


@cocotb.test()
async def test_major_bpin_p23_high_branch(dut):
    """Verify BPIN branches on high level at P23 (uio_in[7])."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0xADC0,  # WAIT until P23 becomes high
        0x9DC1,  # BPIN P23 HIGH, offset +1
        0x1211,  # Skipped when P23 is high
        0x1222,  # Executed when branch is taken
        0x0100,  # HALT
    ]

    await boot_program(dut, words)

    core = dut.user_project.u_core

    assert int(core.done_o.value) == 0, (
        "CPU should be waiting for P23 before the input is driven."
    )

    # P23 is uio_in[7]. Drive it high and allow synchronization.
    dut.uio_in.value = 0x80
    await ClockCycles(dut.clk, 40)

    assert int(core.done_o.value) == 1, "P23 high-branch program did not finish."
    assert int(core.error_o.value) == 0, "Unexpected CPU error in P23 high branch."
    assert reg_value(dut, 1) == 0x0022, (
        f"P23 high branch failed: expected R1=0x0022, "
        f"got 0x{reg_value(dut, 1):04X}"
    )

    dut._log.info("BPIN P23 HIGH-LEVEL BRANCH TEST PASSED")


@cocotb.test()
async def test_major_bpin_high_level_branch(dut):
    """Verify BPIN branches when the selected pin is high."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0xA9C0,  # WAIT until P7 (ui_in[7]) becomes high
        0x99C1,  # BPIN: branch if P7 is high, offset +1
        0x1211,  # Skipped: MOVI R1, 0x11
        0x1222,  # Executed: MOVI R1, 0x22
        0x0100,  # HALT
    ]

    await boot_program(dut, words)

    core = dut.user_project.u_core

    assert int(core.done_o.value) == 0, (
        "Program terminated before P7 was driven high."
    )

    # Preserve SPI idle controls: CS_N high, SCK low, MOSI low.
    dut.ui_in.value = 0x82

    # Allow the two-stage input synchronizer and CPU to progress.
    await ClockCycles(dut.clk, 40)

    assert int(core.done_o.value) == 1, "BPIN program did not finish."
    assert int(core.error_o.value) == 0, "Unexpected BPIN CPU error."
    assert reg_value(dut, 1) == 0x0022, (
        f"BPIN high branch failed: expected 0x0022, "
        f"got 0x{reg_value(dut, 1):04X}"
    )

    dut._log.info("BPIN HIGH-LEVEL BRANCH TEST PASSED")


@cocotb.test()
async def test_major_bpin_condition_false(dut):
    """Verify BPIN falls through when its branch condition is false."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x99C1,  # BPIN: branch if P7 is high, offset +1
        0x1211,  # Must execute: MOVI R1, 0x11
        0x0100,  # HALT
    ]

    await boot_program(dut, words)

    core = dut.user_project.u_core

    assert int(core.done_o.value) == 1, "BPIN program did not finish."
    assert int(core.error_o.value) == 0, "Unexpected BPIN CPU error."
    assert reg_value(dut, 1) == 0x0011, (
        f"BPIN incorrectly branched: expected R1=0x0011, "
        f"got 0x{reg_value(dut, 1):04X}"
    )

    dut._log.info("BPIN FALSE-CONDITION TEST PASSED")


@cocotb.test()
async def test_major_bpin_negative_offset(dut):
    """Verify BPIN takes a backward branch using a negative offset."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0xA9C0,  # WAIT until P7 becomes high
        0x1222,  # MOVI R1, 0x22 (initial value)
        0x99FE,  # BPIN high P7, offset -2: branch back to address 1
        0x1444,  # MOVI R2, 0x44 (fall-through marker)
        0x0100,  # HALT
    ]

    await boot_program(dut, words)

    core = dut.user_project.u_core

    assert int(core.done_o.value) == 0, (
        "Program should be waiting for P7."
    )

    # Raise P7 while preserving the SPI idle control signals.
    dut.ui_in.value = 0x82

    # Wait until the CPU reaches the BPIN instruction at address 2.
    reached_bpin = False
    for _ in range(100):
        await ClockCycles(dut.clk, 1)
        if int(core.pc.value) == 2:
            reached_bpin = True
            break

    assert reached_bpin, "CPU did not reach the BPIN instruction."

    # Wait until the backward branch returns the PC to address 1.
    backward_branch_taken = False
    for _ in range(100):
        await ClockCycles(dut.clk, 1)
        if int(core.pc.value) == 1:
            backward_branch_taken = True
            break

    assert backward_branch_taken, (
        "BPIN did not take the negative-offset backward branch."
    )

    # Lower P7. The next BPIN evaluation must fall through.
    dut.ui_in.value = 0x02
    await ClockCycles(dut.clk, 50)

    assert int(core.done_o.value) == 1, "Program did not terminate."
    assert int(core.error_o.value) == 0, "Unexpected BPIN CPU error."
    assert reg_value(dut, 1) == 0x0022
    assert reg_value(dut, 2) == 0x0044, (
        "CPU did not execute the instruction after the backward branch."
    )

    dut._log.info("BPIN NEGATIVE-OFFSET TEST PASSED")


@cocotb.test()
async def test_major_bpin_invalid_pin_index(dut):
    """Verify BPIN rejects pin indices above 23."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x9600,  # BPIN: invalid pin index 24
        0x1211,  # Must never execute
        0x0100,  # HALT must never execute
    ]

    core = dut.user_project.u_core
    illegal_seen = []

    async def monitor_illegal():
        while True:
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")
            if int(core.ev_illegal_o.value):
                illegal_seen.append(True)

    monitor_task = cocotb.start_soon(monitor_illegal())

    await boot_program(dut, words)

    monitor_task.cancel()

    assert illegal_seen, "BPIN invalid pin did not raise illegal event."
    assert int(core.done_o.value) == 1, "CPU did not terminate."
    assert int(core.error_o.value) == 1, "CPU error flag was not raised."
    assert int(core.busy_o.value) == 0, "CPU remained busy."
    assert reg_value(dut, 1) == 0, (
        "Instruction after invalid BPIN executed unexpectedly."
    )

    dut._log.info("BPIN INVALID PIN INDEX TEST PASSED")


@cocotb.test()
async def test_major_bpin_branch_target_overflow(dut):
    """Verify BPIN rejects a branch target beyond the instruction memory."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    # Fill addresses 0-254 with NOPs.
    # At address 255, BPIN with offset 0 attempts to branch to address 256.
    words = [0x0000] * 255 + [
        0x90C0,  # BPIN: P3 low, offset 0 -> target 255 + 1 = 256
    ]

    core = dut.user_project.u_core
    illegal_seen = []

    async def monitor_illegal():
        while True:
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")
            if int(core.ev_illegal_o.value):
                illegal_seen.append(True)

    monitor_task = cocotb.start_soon(monitor_illegal())

    await boot_program(dut, words)

    monitor_task.cancel()

    assert illegal_seen, (
        "BPIN branch target overflow did not raise an illegal event."
    )
    assert int(core.done_o.value) == 1, (
        "CPU did not terminate after BPIN branch target overflow."
    )
    assert int(core.error_o.value) == 1, (
        "CPU error flag was not raised for BPIN branch target overflow."
    )
    assert int(core.busy_o.value) == 0, (
        "CPU remained busy after BPIN branch target overflow."
    )
    assert int(core.pc.value) == 255, (
        f"PC unexpectedly changed to {int(core.pc.value)}; "
        "overflowing branch must not be taken."
    )

    dut._log.info("BPIN BRANCH TARGET OVERFLOW TEST PASSED")


@cocotb.test()
async def test_major_invalid_in_preserves_destination(dut):
    """Verify invalid IN does not modify its destination register."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x1200 | 0x005A,  # MOVI R1, 0x5A (low byte)
        0x1300 | 0x0000,  # MOVI high byte into R1
        0x82C0,            # IN R1, invalid port 3
        0x0100,            # HALT (must not execute)
    ]

    await boot_program(dut, words)

    core = dut.user_project.u_core

    assert int(core.done_o.value) == 1
    assert int(core.error_o.value) == 1
    assert int(core.busy_o.value) == 0

    assert reg_value(dut, 1) == 0x005A, (
        "Invalid IN modified R1; expected 0x005A."
    )

    dut._log.info(
        "Invalid IN destination preservation PASSED."
    )

@cocotb.test()
async def test_major_in_sequential_pc_overflow(dut):
    """Verify valid IN at address 255 writes data before PC overflow."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    await reset_dut(dut)

    # Fill addresses 0-254 with NOPs.
    # Place IN R1, port 0 at address 255.
    words = [0x0000] * 255 + [
        0x8200,  # IN R1, port 0
    ]

    for address, instruction in enumerate(words):
        await spi_frame(
            dut,
            make_frame(cmd=0x01, addr=address, data=instruction)
        )

    await spi_frame(dut, make_frame(cmd=0x04, data=0x0001))

    # Start CPU first. The START SPI transaction drives ui_in,
    # so apply the test input after the transaction finishes.
    await spi_frame(dut, make_frame(cmd=0x05))

    # Apply input while the CPU executes the preceding NOPs.
    dut.ui_in.value = 0x5A
    await ClockCycles(dut.clk, 5)

    core = dut.user_project.u_core

    # Wait for the CPU to finish.
    for _ in range(1400):
        await ClockCycles(dut.clk, 1)
        if int(core.done_o.value):
            break

    assert int(core.done_o.value) == 1, (
        "CPU did not terminate after IN sequential PC overflow."
    )
    assert int(core.error_o.value) == 1, (
        "Sequential PC overflow did not raise an error."
    )
    assert int(core.busy_o.value) == 0, (
        "CPU remained busy after sequential PC overflow."
    )
    assert int(core.pc.value) == 255, (
    f"Expected PC=255, got {int(core.pc.value)}."
)

    # Allow the registered register-file write to commit.
    await ClockCycles(dut.clk, 2)

    assert reg_value(dut, 1) == 0x005A, (
        f"Expected R1=0x005A, got 0x{reg_value(dut, 1):04X}."
    )

    dut._log.info("IN SEQUENTIAL PC OVERFLOW TEST PASSED")

@cocotb.test()
async def test_major_waitpin_rising_edge(dut):
    """Verify WAITPIN resumes on a rising edge of P7."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0xA9E0,  # WAIT for rising edge on P7
        0x1255,  # MOVI R1, 0x55
        0x0100,  # HALT
    ]

    await boot_program(dut, words)

    core = dut.user_project.u_core

    assert int(core.done_o.value) == 0, (
        "CPU terminated before the rising edge."
    )

    # Drive P7 high while preserving SPI idle controls.
    dut.ui_in.value = 0x82

    await ClockCycles(dut.clk, 40)

    assert int(core.done_o.value) == 1, (
        "CPU did not resume after the rising edge."
    )
    assert int(core.error_o.value) == 0, (
        "Unexpected CPU error during rising-edge WAITPIN."
    )
    assert reg_value(dut, 1) == 0x0055, (
        "Instruction following WAITPIN did not execute."
    )

    dut._log.info("WAITPIN RISING-EDGE TEST PASSED")

@cocotb.test()
async def test_major_waitpin_falling_edge(dut):
    """Verify WAITPIN resumes on a falling edge of P7."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0xA1E0,  # WAIT for falling edge on P7
        0x1266,  # MOVI R1, 0x66
        0x0100,  # HALT
    ]

    await boot_program(dut, words)

    core = dut.user_project.u_core

    assert int(core.done_o.value) == 0, (
        "CPU terminated before the falling edge."
    )

    # First establish P7 high.
    dut.ui_in.value = 0x82
    await ClockCycles(dut.clk, 10)

    # Now drive P7 low while preserving SPI idle controls.
    dut.ui_in.value = 0x02
    await ClockCycles(dut.clk, 40)

    assert int(core.done_o.value) == 1, (
        "CPU did not resume after the falling edge."
    )
    assert int(core.error_o.value) == 0, (
        "Unexpected CPU error during falling-edge WAITPIN."
    )
    assert reg_value(dut, 1) == 0x0066, (
        "Instruction following WAITPIN did not execute."
    )

    dut._log.info("WAITPIN FALLING-EDGE TEST PASSED")

@cocotb.test()
async def test_major_waitpin_timeout(dut):
    """Verify WAITPIN resumes when the timer times out."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x12C8,  # MOVI R1, 200
        0xD240,  # CSRW R1, TMR_CMP (CSR 0x04)
        0x1201,  # MOVI R1, 1
        0xD250,  # CSRW R1, TMR_CFG: enable timer
        0xA9D0,  # WAIT for P7 high, timeout enabled
        0x1455,  # MOVI R2, 0x55
        0xE670,  # CSRR R3, STATUS (CSR 0x07)
        0x0100,  # HALT
    ]

    await boot_program(dut, words)

    core = dut.user_project.u_core

    assert int(core.done_o.value) == 0, (
        "CPU terminated before the WAITPIN timeout."
    )

    # P7 remains low. The timeout must release WAITPIN.
    dut.ui_in.value = 0x02

    for _ in range(300):
        if int(core.done_o.value):
            break
        await ClockCycles(dut.clk, 1)

    assert int(core.done_o.value) == 1, (
        "CPU did not resume after WAITPIN timeout."
    )
    assert int(core.error_o.value) == 0, (
        "Unexpected CPU error during WAITPIN timeout."
    )
    assert reg_value(dut, 2) == 0x0055, (
        "Instruction following WAITPIN did not execute."
    )
    assert reg_value(dut, 3) & 0x0001, (
        "STATUS timeout sticky flag was not set."
    )

    dut._log.info("WAITPIN TIMEOUT TEST PASSED")

@cocotb.test()
async def test_major_waitpin_timeout_disabled(dut):
    """Verify WAITPIN ignores timer timeout when timeout is disabled."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x1214,  # MOVI R1, 20
        0xD240,  # CSRW R1, TMR_CMP
        0x1201,  # MOVI R1, 1
        0xD250,  # CSRW R1, TMR_CFG: enable timer
        0xA9C0,  # WAIT for P7 high, timeout disabled
        0x1455,  # MOVI R2, 0x55
        0x0100,  # HALT
    ]

    await boot_program(dut, words)

    core = dut.user_project.u_core

    # Keep P7 low even though the timer is enabled and expires.
    dut.ui_in.value = 0x02
    await ClockCycles(dut.clk, 50)

    assert int(core.done_o.value) == 0, (
        "WAITPIN incorrectly resumed despite timeout being disabled."
    )

    # Now generate the required high level on P7.
    dut.ui_in.value = 0x82
    await ClockCycles(dut.clk, 40)

    assert int(core.done_o.value) == 1, (
        "WAITPIN did not resume after P7 became high."
    )
    assert int(core.error_o.value) == 0, (
        "Unexpected CPU error during timeout-disabled WAITPIN."
    )
    assert reg_value(dut, 2) == 0x0055, (
        "Instruction following WAITPIN did not execute."
    )

    dut._log.info("WAITPIN TIMEOUT-DISABLED TEST PASSED")

@cocotb.test()
async def test_major_waitpin_sequential_pc_overflow(dut):
    """Verify WAITPIN at address 255 reports sequential PC overflow."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    await reset_dut(dut)

    # Fill addresses 0-254 with NOPs.
    # Place WAITPIN for P7 high at address 255.
    words = [0x0000] * 255 + [
        0xA9C0,  # WAIT for P7 high, timeout disabled
    ]

    for address, instruction in enumerate(words):
        await spi_frame(
            dut,
            make_frame(cmd=0x01, addr=address, data=instruction)
        )

    await spi_frame(dut, make_frame(cmd=0x04, data=0x0001))
    await spi_frame(dut, make_frame(cmd=0x05))

    # Wait while the CPU executes the NOP instructions.
    await ClockCycles(dut.clk, 1300)

    core = dut.user_project.u_core

    # Generate the required high level on P7.
    dut.ui_in.value = 0x82

    for _ in range(100):
        await ClockCycles(dut.clk, 1)
        if int(core.done_o.value):
            break

    assert int(core.done_o.value) == 1, (
        "CPU did not terminate after WAITPIN sequential PC overflow."
    )
    assert int(core.error_o.value) == 1, (
        "WAITPIN sequential PC overflow did not raise an error."
    )
    assert int(core.busy_o.value) == 0, (
        "CPU remained busy after WAITPIN sequential PC overflow."
    )
    assert int(core.pc.value) == 255, (
        f"Expected PC=255, got {int(core.pc.value)}."
    )

    dut._log.info("WAITPIN SEQUENTIAL PC OVERFLOW TEST PASSED")

@cocotb.test()
async def test_major_nop_execution(dut):
    """Verify consecutive NOPs advance PC without modifying registers."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x125A,  # MOVI R1, 0x5A
        0x0000,  # NOP
        0x0000,  # NOP
        0x0000,  # NOP
        0x14A5,  # MOVI R2, 0xA5
        0x0100,  # HALT
    ]

    await boot_program(dut, words)

    core = dut.user_project.u_core

    assert int(core.done_o.value) == 1, (
        "CPU did not terminate after executing NOPs."
    )
    assert int(core.error_o.value) == 0, (
        "NOP execution unexpectedly raised an error."
    )
    assert int(core.busy_o.value) == 0, (
        "CPU remained busy after HALT."
    )

    assert reg_value(dut, 1) == 0x005A, (
        "NOP modified R1 unexpectedly."
    )
    assert reg_value(dut, 2) == 0x00A5, (
        "Instruction following NOPs did not execute correctly."
    )

    assert int(core.pc.value) == 5, (
        f"Expected PC=5 after HALT, got {int(core.pc.value)}."
    )

    dut._log.info("NOP EXECUTION TEST PASSED")

@cocotb.test()
async def test_major_full_width_alu_reference_campaign(dut):
    """Verify all ALU functions with 16-bit boundaries and random operations."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    rng = random.Random(0xA11F2026)

    expected = [
        0x0000, 0x0001, 0x7FFF, 0x8000,
        0xFFFF, 0x5555, 0xAAAA, 0x1234
    ]

    words = []

    # Initialise all eight registers with full-width boundary values.
    for rd, value in enumerate(expected):
        words.append(0x1000 | (rd << 9) | (value & 0xFF))
        words.append(0x1100 | (rd << 9) | ((value >> 8) & 0xFF))

    # Explicitly exercise all eight ALU operations.
    for fn in range(8):
        rd = fn
        rs = (fn + 1) % 8

        a = expected[rd]
        b = expected[rs]

        if fn == 0:
            result = (a + b) & 0xFFFF
        elif fn == 1:
            result = (a - b) & 0xFFFF
        elif fn == 2:
            result = a & b
        elif fn == 3:
            result = a | b
        elif fn == 4:
            result = a ^ b
        elif fn == 5:
            result = (b << 1) & 0xFFFF
        elif fn == 6:
            result = b >> 1
        else:
            result = b

        words.append(0x2000 | (rd << 9) | (rs << 6) | (fn << 3))
        expected[rd] = result

    # Generate dependent random operations using every ALU function.
    for _ in range(64):
        rd = rng.randrange(8)
        rs = rng.randrange(8)
        fn = rng.randrange(8)

        a = expected[rd]
        b = expected[rs]

        if fn == 0:
            result = (a + b) & 0xFFFF
        elif fn == 1:
            result = (a - b) & 0xFFFF
        elif fn == 2:
            result = a & b
        elif fn == 3:
            result = a | b
        elif fn == 4:
            result = a ^ b
        elif fn == 5:
            result = (b << 1) & 0xFFFF
        elif fn == 6:
            result = b >> 1
        else:
            result = b

        words.append(0x2000 | (rd << 9) | (rs << 6) | (fn << 3))
        expected[rd] = result

    # ADDI boundary cases.
    addi_cases = [
        (1, 0x7FFF, 0x01, 0x8000),
        (2, 0xFFFF, 0x01, 0x0000),
        (3, 0x0000, 0xFF, 0xFFFF),
        (4, 0x8000, 0x80, 0x7F80),
    ]

    for rd, initial, immediate, result in addi_cases:
        words.append(0x1000 | (rd << 9) | (initial & 0xFF))
        words.append(0x1100 | (rd << 9) | ((initial >> 8) & 0xFF))
        words.append(0x3000 | (rd << 9) | immediate)
        expected[rd] = result

    words.append(0x0100)  # HALT

    await boot_program(dut, words)

    core = dut.user_project.u_core

    assert int(core.done_o.value) == 1, "Arithmetic program did not halt."
    assert int(core.error_o.value) == 0, "Arithmetic program raised an error."

    actual = [reg_value(dut, i) for i in range(8)]

    assert actual == expected, (
        "Full-width arithmetic/reference mismatch.\n"
        f"Expected: {[hex(x) for x in expected]}\n"
        f"Actual:   {[hex(x) for x in actual]}"
    )

    dut._log.info(
        "FULL-WIDTH ALU CAMPAIGN PASSED: "
        "all eight functions, 64 randomized operations, "
        "16-bit boundaries and ADDI wraparound."
    )



@cocotb.test()
async def test_major_control_flow_target_boundaries(dut):
    """Verify JMP, CALL/RET and conditional-branch address boundaries."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    core = dut.user_project.u_core

    # Case 1: JMP to the highest valid instruction address (255).
    words = [0x0000] * 256
    words[0] = 0x40FF       # JMP 255
    words[255] = 0x0100     # HALT

    await boot_program(dut, words)

    assert int(core.done_o.value) == 1, "JMP to address 255 did not finish."
    assert int(core.error_o.value) == 0, "JMP to address 255 raised an error."
    assert int(core.pc.value) == 255, "JMP did not reach address 255."

    # Case 2: JMP to address 256 must be rejected.
    await boot_program(dut, [0x4100])  # JMP 256

    assert int(core.done_o.value) == 1, "Invalid JMP did not terminate."
    assert int(core.error_o.value) == 1, "JMP to address 256 was not rejected."

    # Case 3: CALL at address 255 saves return address 256.
    # RET must reject that out-of-range return address.
    words = [0x0000] * 256
    words[0] = 0x40FE        # JMP 254, skip the RET during initial execution
    words[10] = 0x0200       # RET
    words[255] = 0x480A      # CALL 10

    await boot_program(dut, words)

    assert int(core.lr.value) == 256, (
        f"Expected CALL at 255 to save LR=256, got {int(core.lr.value)}."
    )
    assert int(core.done_o.value) == 1, "Invalid RET did not terminate."
    assert int(core.error_o.value) == 1, "RET to address 256 was not rejected."

    # Case 4: A negative BZ offset is taken, then falls through
    # after the branch condition becomes false.
    words = [
        0x1200,  # 0: MOVI R1, 0
        0x4003,  # 1: JMP 3
        0x1201,  # 2: MOVI R1, 1
        0x523E,  # 3: BZ R1, -2 -> address 2
        0x1455,  # 4: MOVI R2, 0x55
        0x0100,  # 5: HALT
    ]

    await boot_program(dut, words)

    assert int(core.done_o.value) == 1, "Negative-branch program did not finish."
    assert int(core.error_o.value) == 0, "Valid negative branch raised an error."
    assert reg_value(dut, 1) == 1, "Negative branch did not execute its target."
    assert reg_value(dut, 2) == 0x55, "Negative branch did not fall through correctly."

    # Case 5: A negative branch from address zero underflows.
    await boot_program(dut, [0x503E])  # BZ R0, -2 -> target -1

    assert int(core.done_o.value) == 1, "Underflowing branch did not terminate."
    assert int(core.error_o.value) == 1, "Negative branch underflow was not rejected."

    # Case 6: A branch at address 255 with offset zero targets 256.
    words = [0x0000] * 256
    words[255] = 0x5000  # BZ R0, 0 -> target 256

    await boot_program(dut, words)

    assert int(core.done_o.value) == 1, "Overflowing branch did not terminate."
    assert int(core.error_o.value) == 1, "Branch target 256 was not rejected."

    dut._log.info("CONTROL-FLOW TARGET BOUNDARY CAMPAIGN PASSED")


@cocotb.test()
async def test_major_djnz_edge_values(dut):
    """Verify DJNZ decrement and branch behaviour for 0, 1 and 2."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    core = dut.user_project.u_core

    cases = [
        # Initial value, relative offset, expected final R1.
        (0,  0, 0xFFFF),  # Decrement wraps; branch is taken.
        (1,  0, 0x0000),  # Decrement reaches zero; branch is not taken.
        (2, -1, 0x0000),  # Branch loops once, then reaches zero.
    ]

    for initial, offset, expected in cases:
        encoded_offset = offset & 0x3F

        words = [
            0x1200 | initial,                  # MOVI R1, initial
            0x5280 | encoded_offset,           # DJNZ R1, offset
            0x145A,                             # MOVI R2, 0x5A
            0x0100,                             # HALT
        ]

        await boot_program(dut, words)

        assert int(core.done_o.value) == 1, (
            f"DJNZ initial value {initial} did not finish."
        )
        assert int(core.error_o.value) == 0, (
            f"DJNZ initial value {initial} raised an error."
        )
        assert reg_value(dut, 1) == expected, (
            f"DJNZ initial value {initial}: expected R1=0x{expected:04X}, "
            f"got 0x{reg_value(dut, 1):04X}."
        )
        assert reg_value(dut, 2) == 0x005A, (
            f"DJNZ initial value {initial} did not reach the following instruction."
        )

    dut._log.info("DJNZ EDGE-VALUE CAMPAIGN PASSED")


@cocotb.test()
async def test_major_long_duration_cpu_execution_stress(dut):
    """Stress repeated arithmetic and conditional looping over 1000 iterations."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    iterations = 1000

    words = [
        0x10E8,  # MOVI R0? No: replaced below with R1 low byte
        0x1303,  # MOVI R1 upper byte = 0x03; R1 becomes 0x03E8
        0x1400,  # MOVI R2, 0
        0x1600,  # MOVI R3, 0
        0x3403,  # ADDI R2, +3
        0x3601,  # ADDI R3, +1
        0x52BD,  # DJNZ R1, -3: repeat addresses 4-6
        0x0100,  # HALT
    ]

    # Correct the first instruction to target R1, not R0.
    words[0] = 0x12E8

    await boot_program(dut, words)

    core = dut.user_project.u_core

    completed = False
    for cycle in range(20000):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if int(core.done_o.value):
            completed = True
            break

    assert completed, (
        f"CPU did not complete the {iterations}-iteration stress program "
        f"within 20000 cycles. PC={int(core.pc.value)}"
    )

    assert int(core.error_o.value) == 0, (
        "CPU raised an error during sustained execution."
    )
    assert int(core.busy_o.value) == 0, (
        "CPU remained busy after completing the stress program."
    )

    expected = {
        1: 0x0000,
        2: 0x0BB8,  # 1000 * 3 = 3000
        3: 0x03E8,  # 1000 * 1 = 1000
    }

    for register, value in expected.items():
        actual = reg_value(dut, register)
        assert actual == value, (
            f"R{register} mismatch: expected 0x{value:04X}, "
            f"got 0x{actual:04X}"
        )

    assert int(core.pc.value) == 7, (
        f"Expected HALT at PC=7, got PC={int(core.pc.value)}."
    )

    dut._log.info(
        "LONG-DURATION CPU STRESS PASSED: "
        "1000 loop iterations, 2000 ADDI operations, "
        "1000 DJNZ operations, all register results correct."
    )



@cocotb.test()
async def test_major_waitpin_invalid_pin_index(dut):
    """Verify WAITPIN rejects pin index 24."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0xA600,  # WAITPIN on invalid pin 24
        0x1255,  # Must not execute
        0x0100,
    ]

    await boot_program(dut, words)

    core = dut.user_project.u_core

    assert int(core.done_o.value) == 1, "Invalid WAITPIN did not terminate."
    assert int(core.error_o.value) == 1, "Invalid WAITPIN did not raise an error."
    assert int(core.busy_o.value) == 0, "CPU remained busy after invalid WAITPIN."
    assert reg_value(dut, 1) == 0, "Instruction after invalid WAITPIN executed."

    dut._log.info("WAITPIN INVALID PIN 24 TEST PASSED")


@cocotb.test()
async def test_major_conditional_branch_signed_offset_extremes(dut):
    """Verify the signed 6-bit branch offset extremes: +31 and -32."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    core = dut.user_project.u_core

    # Positive extreme: PC 0 + 1 + 31 = address 32.
    words = [0x501F] + [0x0000] * 31 + [0x0100]

    await boot_program(dut, words)

    assert int(core.done_o.value) == 1, "Positive +31 branch did not halt."
    assert int(core.error_o.value) == 0, "Positive +31 branch raised an error."
    assert int(core.pc.value) == 32, (
        f"Expected branch to reach address 32, got {int(core.pc.value)}."
    )

    # Negative extreme: PC 0 + 1 - 32 = -31, which must be rejected.
    await boot_program(dut, [0x5020])

    assert int(core.done_o.value) == 1, "Negative -32 underflow did not terminate."
    assert int(core.error_o.value) == 1, "Negative -32 underflow was not rejected."
    assert int(core.busy_o.value) == 0, "CPU remained busy after branch underflow."

    dut._log.info("CONDITIONAL BRANCH SIGNED OFFSET EXTREMES PASSED")


@cocotb.test()
async def test_major_movi_all_registers_and_byte_modes(dut):
    """Verify MOVI lower/upper byte writes across all eight registers."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    values = [
        0x1234, 0xABCD, 0x5678, 0x9ABC,
        0xDEF0, 0x1357, 0x2468, 0xFEDC,
    ]

    words = []
    for reg, value in enumerate(values):
        # Lower-byte MOVI initializes the register and clears its upper byte.
        words.append(0x1000 | (reg << 9) | (value & 0xFF))

        # Upper-byte MOVI must preserve the lower byte.
        words.append(0x1100 | (reg << 9) | ((value >> 8) & 0xFF))

    # A lower-byte write must clear the previous upper byte.
    words.append(0x1000 | (7 << 9) | 0x005A)
    words.append(0x0100)  # HALT

    await boot_program(dut, words)

    core = dut.user_project.u_core
    assert int(core.done_o.value) == 1, "MOVI campaign did not halt."
    assert int(core.error_o.value) == 0, "MOVI campaign raised an error."

    for reg, expected in enumerate(values[:7]):
        actual = reg_value(dut, reg)
        assert actual == expected, (
            f"MOVI R{reg}: expected 0x{expected:04X}, "
            f"received 0x{actual:04X}"
        )

    assert reg_value(dut, 7) == 0x005A, (
        "Lower-byte MOVI did not clear the previous upper byte of R7."
    )

    dut._log.info(
        "MOVI CAMPAIGN PASSED: all eight registers, both byte modes, "
        "and lower-byte overwrite behaviour."
    )


@cocotb.test()
async def test_major_csr_all_reserved_addresses(dut):
    """Verify every reserved CPU-visible CSR address reads as zero."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    def movi16(reg, value):
        value &= 0xFFFF
        return [
            0x1000 | (reg << 9) | (value & 0xFF),
            0x1100 | (reg << 9) | ((value >> 8) & 0xFF),
        ]

    def csrw(reg, addr):
        return 0xD000 | (reg << 9) | (addr << 4)

    def csrr(reg, addr):
        return 0xE000 | (reg << 9) | (addr << 4)

    # Address 0x08 is write-only: its read value must be zero.
    words = [
        csrr(2, 0x08),
        0x0100,
    ]
    await boot_program(dut, words)

    core = dut.user_project.u_core
    assert int(core.done_o.value) == 1, "CSR 0x08 read did not halt."
    assert int(core.error_o.value) == 0, "CSR 0x08 read raised an error."
    assert reg_value(dut, 2) == 0, (
        "Write-only CSR 0x08 unexpectedly returned a nonzero value."
    )

    # Test every reserved address independently.
    for addr in range(0x09, 0x1F):
        words = [
            *movi16(1, 0xBEEF),
            csrw(1, addr),
            csrr(2, addr),
            0x0100,
        ]

        await boot_program(dut, words)

        assert int(core.done_o.value) == 1, (
            f"Reserved CSR 0x{addr:02X}: program did not halt."
        )
        assert int(core.error_o.value) == 0, (
            f"Reserved CSR 0x{addr:02X}: CPU reported an error."
        )

        actual = reg_value(dut, 2)
        assert actual == 0, (
            f"Reserved CSR 0x{addr:02X}: expected zero, "
            f"received 0x{actual:04X}"
        )

    dut._log.info(
        "CSR RESERVED-ADDRESS SWEEP PASSED: 0x08 and 0x09-0x1E."
    )


@cocotb.test()
async def test_i2c_open_drain_sda_scl_electrical_control(dut):
    """Verify software-controlled I2C SDA/SCL open-drain behaviour."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    # UIO0=SDA and UIO1=SCL.
    # External pull-ups hold both lines high when released.
    dut.uio_in.value = 0x03

    words = [
        0x1203,  # MOVI R1, 0x03
        0xD200,  # CSRW R1, PIN_OD: enable OD on UIO0 and UIO1

        0x6E03,  # WRITE direction: UIO0 and UIO1 outputs
        0x6D03,  # WRITE output latch: release SDA and SCL

        0xB0C8,  # DELAY 200 cycles: both lines released

        0x6D02,  # WRITE output latch: SDA low, SCL released
        0xB0C8,  # DELAY 200 cycles

        0x6D00,  # WRITE output latch: SDA low, SCL low
        0xB0C8,  # DELAY 200 cycles

        0x6D03,  # WRITE output latch: release both lines
        0xB0C8,  # DELAY 200 cycles

        0x0100,  # HALT
    ]

    await boot_program(dut, words)

    project = dut.user_project
    core = project.u_core

    observed_oe = []
    previous_oe = None

    # Observe the physical output-enable signals while the CPU
    # progresses through the four programmed bus states.
    for _ in range(950):
        await ClockCycles(dut.clk, 1)

        oe = int(dut.uio_oe.value) & 0x03
        output = int(dut.uio_out.value) & 0x03

        if oe != previous_oe:
            observed_oe.append(oe)
            previous_oe = oe

        assert output == 0, (
            f"Open-drain pins unexpectedly drove high: "
            f"uio_out[1:0]={output:02b}"
        )

    assert int(core.done_o.value) == 1, (
        "I2C open-drain program did not finish."
    )
    assert int(core.error_o.value) == 0, (
        "I2C open-drain program raised a CPU error."
    )

    assert int(project.u_csr.pin_od.value) & 0x03 == 0x03, (
        "Open-drain configuration was not retained."
    )
    assert int(project.dir_lat.value) & 0x03 == 0x03, (
        "SDA/SCL direction was not configured as output."
    )
    assert int(project.uio_lat.value) & 0x03 == 0x03, (
        "SDA/SCL were not finally released."
    )

    assert observed_oe[-3:] == [1, 3, 0], (
        f"Expected SDA-low, SDA/SCL-low, release transitions; "
        f"observed UIO OE states: {observed_oe}"
    )

    dut._log.info(
        "I2C OPEN-DRAIN ELECTRICAL CONTROL PASSED: "
        "SDA/SCL pull-low and release verified."
    )


@cocotb.test()
async def test_i2c_start_stop_conditions(dut):
    """Verify software-generated I2C START and STOP conditions."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    # UIO0 = SDA, UIO1 = SCL.
    # External pull-ups hold released lines HIGH.
    dut.uio_in.value = 0x03

    words = [
        0x1203,  # MOVI R1, 0x03
        0xD200,  # Enable open-drain on SDA and SCL
        0x6E03,  # Configure UIO0 and UIO1 as outputs

        0x6D03,  # Both released: idle HIGH/HIGH
        0xB0C8,  # Hold idle

        0x6D02,  # SDA LOW, SCL HIGH: START
        0xB0C8,  # Hold START state

        0x6D00,  # SDA LOW, SCL LOW
        0xB0C8,  # Hold clock-low state

        0x6D02,  # SDA LOW, SCL HIGH: STOP preparation
        0xB0C8,  # Hold STOP preparation

        0x6D03,  # SDA HIGH, SCL HIGH: STOP
        0xB0C8,  # Hold STOP state

        0x0100,  # HALT
    ]

    await boot_program(dut, words)

    project = dut.user_project
    core = project.u_core

    observed_oe = []
    previous_oe = None

    for _ in range(1250):
        await ClockCycles(dut.clk, 1)

        oe = int(dut.uio_oe.value) & 0x03
        output = int(dut.uio_out.value) & 0x03

        if oe != previous_oe:
            observed_oe.append(oe)
            previous_oe = oe

        assert output == 0, (
            f"Open-drain outputs drove HIGH: {output:02b}"
        )

    assert int(core.done_o.value) == 1, (
        "I2C START/STOP program did not finish."
    )
    assert int(core.error_o.value) == 0, (
        "CPU error during I2C START/STOP generation."
    )

    assert int(project.u_csr.pin_od.value) & 0x03 == 0x03
    assert int(project.dir_lat.value) & 0x03 == 0x03
    assert int(project.uio_lat.value) & 0x03 == 0x03

    assert observed_oe[-5:] == [0, 1, 3, 1, 0], (
        f"Incorrect I2C START/STOP electrical sequence: "
        f"{observed_oe}"
    )

    dut._log.info(
        "I2C START/STOP PASSED: "
        "idle, START, clock-low, STOP preparation and STOP verified."
    )


@cocotb.test()
async def test_i2c_software_transmit_byte_and_slave_ack(dut):
    """Transmit 0xA5 over software I2C and receive a simulated slave ACK."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    # External pull-ups: SDA=1, SCL=1.
    dut.uio_in.value = 0x03

    transmitted_byte = 0xA5
    received_bits = []
    slave_ack_driven = False
    slave_ack_rising_seen = False
    slave_ack_released = False
    start_detected = False

    async def simulated_i2c_slave():
        nonlocal slave_ack_driven
        nonlocal slave_ack_rising_seen
        nonlocal slave_ack_released
        nonlocal start_detected

        previous_scl = 1
        previous_sda = 1
        previous_oe = None

        dut._log.info(
            "I2C MONITOR START: "
            f"PC={int(dut.user_project.u_core.pc.value)}, "
            f"state={int(dut.user_project.u_core.state.value)}, "
            f"busy={int(dut.user_project.u_core.busy_o.value)}, "
            f"OE={int(dut.uio_oe.value):02X}, "
            f"LAT={int(dut.user_project.uio_lat.value):02X}, "
            f"DIR={int(dut.user_project.dir_lat.value):02X}, "
            f"OD={int(dut.user_project.u_csr.pin_od.value):02X}, "
            f"EXT={int(dut.uio_in.value):02X}"
        )

        for cycle in range(5000):
            await ClockCycles(dut.clk, 1)

            oe = int(dut.uio_oe.value)
            external = int(dut.uio_in.value)

            # Resolve the open-drain bus:
            # output-enable means the master actively pulls LOW.
            scl = 0 if (oe & 0x02) else ((external >> 1) & 1)
            sda = 0 if (oe & 0x01) else (external & 1)
            if oe != previous_oe:
                dut._log.info(
                    f"I2C BUS cycle={cycle}: "
                    f"OE={oe:02b}, EXT={external:02b}, "
                    f"SCL={scl}, SDA={sda}, "
                    f"PC={int(dut.user_project.u_core.pc.value)}"
                )
                previous_oe = oe

            # Detect START: SDA falls while SCL remains HIGH.
            if not start_detected:
                if (previous_scl == 1 and scl == 1
                        and previous_sda == 1 and sda == 0):
                    start_detected = True

            else:
                # Capture transmitted data on SCL rising edges.
                if previous_scl == 0 and scl == 1:
                    if len(received_bits) < 8:
                        received_bits.append(sda)
                    elif slave_ack_driven:
                        slave_ack_rising_seen = True

                # After the eighth bit, pull SDA LOW for ACK.
                if previous_scl == 1 and scl == 0:
                    if len(received_bits) == 8 and not slave_ack_driven:
                        dut.uio_in.value = 0x02
                        slave_ack_driven = True

                    # Release SDA after the ninth clock.
                    elif slave_ack_rising_seen and slave_ack_driven:
                        dut.uio_in.value = 0x03
                        slave_ack_released = True
                        break

            previous_scl = scl
            previous_sda = sda

    # Build the software I2C program.
    words = [
        0x1203,  # MOVI R1, 0x03
        0xD200,  # CSRW R1, PIN_OD: enable open-drain on SDA/SCL
        0x6E03,  # Configure UIO0 and UIO1 as outputs
        0x6D03,  # Release both lines: idle bus
        0xB3E8,  # DELAY 1000: allow slave monitor to start

        0x6D02,  # START: SDA LOW while SCL HIGH
        0xB00C,  # DELAY 12
        0x6D00,  # SCL LOW, SDA LOW
        0xB00C,  # DELAY 12
    ]

    # Send 0xA5 MSB first.
    for bit_index in range(7, -1, -1):
        bit_value = (transmitted_byte >> bit_index) & 1

        words.extend([
            0x6D00 | bit_value,       # Set SDA while SCL LOW
            0xB00C,                   # Data setup time
            0x6D02 | bit_value,       # Release SCL HIGH
            0xB00C,                   # Clock high time
            0x6D00 | bit_value,       # Pull SCL LOW, preserve SDA
            0xB00C,                   # Clock low time
        ])

    words.extend([
        0x6D01,  # Release SDA while SCL LOW
        0xB00C,
        0x6D03,  # Release SCL HIGH for ninth ACK clock
        0xB001,  # Short initial delay
        0xB00C,  # Additional settling time

        0x8440,  # IN R2, UIO: sample SDA/SCL during ACK

        0x6D01,  # Pull SCL LOW, release SDA
        0xB00C,
        0x6D02,  # STOP preparation: SDA LOW, SCL HIGH
        0xB00C,
        0x6D03,  # STOP: release SDA while SCL HIGH
        0xB00C,
        0x0100,  # HALT
    ])

    # Boot the CPU first so reset and output signals are initialized.
    # boot_program resets uio_in, so restore external I2C pull-ups afterward.
    await boot_program(dut, words)

    dut.uio_in.value = 0x03

    # The program's initial 1000-cycle delay gives the slave time to start.
    slave_task = cocotb.start_soon(simulated_i2c_slave())

    # Allow the program and slave model to finish.
    await ClockCycles(dut.clk, 3000)

    core = dut.user_project.u_core

    assert start_detected, "Simulated slave did not detect I2C START."

    assert received_bits == [
        (transmitted_byte >> bit_index) & 1
        for bit_index in range(7, -1, -1)
    ], f"Incorrect transmitted bits: {received_bits}"

    assert int("".join(str(bit) for bit in received_bits), 2) == 0xA5

    assert slave_ack_driven, "Slave did not drive ACK."
    assert slave_ack_rising_seen, "Ninth ACK clock was not detected."
    assert slave_ack_released, "Slave did not release SDA after ACK."

    assert int(core.done_o.value) == 1, "I2C CPU program did not finish."
    assert int(core.error_o.value) == 0, "I2C CPU program raised an error."

    assert reg_value(dut, 2) == 0x0002, (
        f"CPU failed to sample ACK: expected R2=0x0002, "
        f"got 0x{reg_value(dut, 2):04X}"
    )

    assert int(dut.user_project.uio_lat.value) & 0x03 == 0x03, (
        "Master did not release SDA and SCL after STOP."
    )

    dut._log.info(
        "I2C SOFTWARE BYTE + ACK PASSED: "
        "transmitted 0xA5 MSB-first; slave ACK detected; "
        "CPU sampled 0x0002."
    )


@cocotb.test()
async def test_i2c_software_multi_byte_transmission(dut):
    """Transmit three I2C bytes in one transaction; verify all ACKs."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    transmitted_bytes = [0xA5, 0x3C, 0xD2]
    received_bits = []
    received_bytes = []
    ack_count = 0
    slave_ack_driven = False
    ack_rising_seen = False
    start_detected = False
    stop_detected = False

    async def simulated_i2c_slave():
        nonlocal ack_count, slave_ack_driven
        nonlocal ack_rising_seen, start_detected, stop_detected

        current_byte_bits = []
        previous_scl = 1
        previous_sda = 1

        for cycle in range(10000):
            await ClockCycles(dut.clk, 1)

            oe = int(dut.uio_oe.value)
            external = int(dut.uio_in.value)

            scl = 0 if (oe & 0x02) else ((external >> 1) & 1)
            sda = 0 if (oe & 0x01) else (external & 1)

            if not start_detected:
                if (previous_scl == 1 and scl == 1
                        and previous_sda == 1 and sda == 0):
                    start_detected = True

            else:
                # Capture each data bit on the rising edge of SCL.
                if previous_scl == 0 and scl == 1:
                    if ack_count < len(transmitted_bytes):
                        if len(current_byte_bits) < 8:
                            current_byte_bits.append(sda)
                            received_bits.append(sda)
                        elif slave_ack_driven:
                            ack_rising_seen = True

                # Drive ACK after the eighth data bit.
                if previous_scl == 1 and scl == 0:
                    if len(current_byte_bits) == 8 and not slave_ack_driven:
                        byte_value = int(
                            "".join(str(bit) for bit in current_byte_bits), 2
                        )
                        received_bytes.append(byte_value)

                        dut.uio_in.value = 0x02
                        slave_ack_driven = True

                        dut._log.info(
                            f"I2C SLAVE: received byte "
                            f"0x{byte_value:02X}; driving ACK #{ack_count + 1}"
                        )

                    # Release SDA after the ninth clock.
                    elif slave_ack_driven and ack_rising_seen:
                        dut.uio_in.value = 0x03
                        ack_count += 1
                        slave_ack_driven = False
                        ack_rising_seen = False
                        current_byte_bits = []

                        dut._log.info(
                            f"I2C SLAVE: ACK #{ack_count} completed"
                        )

                # Detect STOP: SDA rises while SCL remains HIGH.
                if (ack_count == len(transmitted_bytes)
                        and previous_scl == 1 and scl == 1
                        and previous_sda == 0 and sda == 1):
                    stop_detected = True
                    dut._log.info("I2C SLAVE: STOP detected")
                    break

            previous_scl = scl
            previous_sda = sda

    # Configure open-drain SDA/SCL and release both lines.
    words = [
        0x1203,
        0xD200,
        0x6E03,
        0x6D03,
        0xB3E8,
        0x6D02,  # START
        0xB00C,
        0x6D00,
        0xB00C,
    ]

    # Transmit all three bytes, each followed by a ninth ACK clock.
    for transmitted_byte in transmitted_bytes:
        for bit_index in range(7, -1, -1):
            bit_value = (transmitted_byte >> bit_index) & 1

            words.extend([
                0x6D00 | bit_value,  # Set SDA while SCL LOW
                0xB00C,
                0x6D02 | bit_value,  # Release SCL HIGH
                0xB00C,
                0x6D00 | bit_value,  # Pull SCL LOW
                0xB00C,
            ])

        words.extend([
            0x6D01,  # Release SDA for slave ACK
            0xB00C,
            0x6D03,  # Ninth clock HIGH
            0xB001,
            0xB00C,
            0x8440,  # Sample UIO into R2
            0x6D01,  # Ninth clock LOW; release SDA
            0xB00C,
        ])

    # STOP condition.
    words.extend([
        0x6D02,
        0xB00C,
        0x6D03,
        0xB00C,
        0x0100,  # HALT
    ])

    # Reset, restore pull-ups, and load the program without starting it.
    await reset_dut(dut)
    dut.uio_in.value = 0x03

    for address, instruction in enumerate(words):
        await spi_frame(
            dut,
            make_frame(cmd=0x01, addr=address, data=instruction)
        )

    await spi_frame(dut, make_frame(cmd=0x04, data=0x0001))

    # Start the slave monitor BEFORE starting CPU execution.
    slave_task = cocotb.start_soon(simulated_i2c_slave())

    await spi_frame(dut, make_frame(cmd=0x05))
    await ClockCycles(dut.clk, 5000)

    core = dut.user_project.u_core

    assert start_detected, "Slave did not detect I2C START."

    assert received_bytes == transmitted_bytes, (
        f"Incorrect received bytes: "
        f"{[hex(value) for value in received_bytes]}"
    )

    expected_bits = [
        (byte >> bit_index) & 1
        for byte in transmitted_bytes
        for bit_index in range(7, -1, -1)
    ]

    assert len(received_bits) == 24, (
        f"Expected 24 data bits, received {len(received_bits)}. "
        f"Captured={''.join(map(str, received_bits))}; "
        f"Expected={''.join(map(str, expected_bits))}"
    )

    assert ack_count == 3, (
        f"Expected 3 slave ACKs, received {ack_count}"
    )

    assert stop_detected, "Slave did not detect I2C STOP."

    assert int(core.done_o.value) == 1, "CPU did not finish."
    assert int(core.error_o.value) == 0, "CPU reported an execution error."

    assert reg_value(dut, 2) == 0x0002, (
        f"Final ACK sample incorrect: R2=0x{reg_value(dut, 2):04X}"
    )

    assert int(dut.user_project.uio_lat.value) & 0x03 == 0x03, (
        "Master did not release SDA and SCL after STOP."
    )

    dut._log.info(
        "I2C MULTI-BYTE PASSED: "
        "received A5 3C D2; all three ACKs and STOP verified."
    )


@cocotb.test()
async def test_i2c_repeated_start_two_byte_transaction(dut):
    """Verify repeated START between two acknowledged I2C bytes."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    transmitted_bytes = [0xA5, 0x3C]
    received_bytes = []
    current_bits = []

    start_count = 0
    ack_count = 0
    slave_ack_driven = False
    ack_rising_seen = False
    stop_detected = False

    async def simulated_i2c_slave():
        nonlocal start_count, ack_count
        nonlocal slave_ack_driven, ack_rising_seen, stop_detected
        nonlocal current_bits

        previous_scl = 1
        previous_sda = 1

        for cycle in range(10000):
            await ClockCycles(dut.clk, 1)

            oe = int(dut.uio_oe.value)
            external = int(dut.uio_in.value)

            scl = 0 if (oe & 0x02) else ((external >> 1) & 1)
            sda = 0 if (oe & 0x01) else (external & 1)

            # Detect START and repeated START:
            # SDA falls while SCL remains HIGH.
            is_start = (
                previous_scl == 1 and scl == 1
                and previous_sda == 1 and sda == 0
            )

            if is_start:
                start_count += 1

                # Discard any partial bits from the previous bus phase.
                current_bits = []

                dut._log.info(
                    f"I2C SLAVE: START condition #{start_count}"
                )

            elif start_count > 0:
                # Capture data on rising SCL edges.
                if previous_scl == 0 and scl == 1:
                    if len(current_bits) < 8:
                        current_bits.append(sda)
                        dut._log.info(
                            f"I2C DEBUG: START #{start_count}, "
                            f"bit {len(current_bits)} = {sda}"
                        )
                    elif slave_ack_driven:
                        ack_rising_seen = True

                # Drive ACK after the eighth data bit.
                if previous_scl == 1 and scl == 0:
                    if len(current_bits) == 8 and not slave_ack_driven:
                        byte_value = int(
                            "".join(str(bit) for bit in current_bits), 2
                        )
                        received_bytes.append(byte_value)

                        dut.uio_in.value = 0x02
                        slave_ack_driven = True

                        dut._log.info(
                            f"I2C SLAVE: received 0x{byte_value:02X}; "
                            f"driving ACK #{ack_count + 1}"
                        )

                    elif slave_ack_driven and ack_rising_seen:
                        dut.uio_in.value = 0x03
                        ack_count += 1
                        slave_ack_driven = False
                        ack_rising_seen = False
                        current_bits = []

                        dut._log.info(
                            f"I2C SLAVE: ACK #{ack_count} completed"
                        )

                # Detect STOP after the second acknowledged byte.
                if (
                    ack_count == 2
                    and previous_scl == 1 and scl == 1
                    and previous_sda == 0 and sda == 1
                ):
                    stop_detected = True
                    dut._log.info("I2C SLAVE: STOP detected")
                    break

            previous_scl = scl
            previous_sda = sda

    # Configure SDA/SCL as open-drain outputs.
    words = [
        0x1203,
        0xD200,
        0x6E03,
        0x6D03,
        0xB3E8,

        # Initial START.
        0x6D02,
        0xB00C,
        0x6D00,
        0xB00C,
    ]

    # First byte: 0xA5.
    for bit_index in range(7, -1, -1):
        bit_value = (0xA5 >> bit_index) & 1
        words.extend([
            0x6D00 | bit_value,
            0xB00C,
            0x6D02 | bit_value,
            0xB00C,
            0x6D00 | bit_value,
            0xB00C,
        ])

    # First ACK clock.
    words.extend([
        0x6D01,
        0xB00C,
        0x6D03,
        0xB001,
        0xB00C,
        0x8440,
        0x6D01,
        0xB00C,
    ])

    # Repeated START without generating STOP.
    words.extend([
        0x6D03,  # Release SDA and SCL HIGH.
        0xB00C,
        0x6D02,  # Pull SDA LOW while SCL remains HIGH.
        0xB00C,
        0x6D00,  # Pull SCL LOW.
        0xB00C,
    ])

    # Second byte: 0x3C.
    for bit_index in range(7, -1, -1):
        bit_value = (0x3C >> bit_index) & 1
        words.extend([
            0x6D00 | bit_value,
            0xB00C,
            0x6D02 | bit_value,
            0xB00C,
            0x6D00 | bit_value,
            0xB00C,
        ])

    # Second ACK followed by STOP.
    words.extend([
        0x6D01,
        0xB00C,
        0x6D03,
        0xB001,
        0xB00C,
        0x8440,
        0x6D01,
        0xB00C,

        0x6D02,  # STOP preparation.
        0xB00C,
        0x6D03,  # STOP: release SDA while SCL is HIGH.
        0xB00C,
        0x0100,
    ])

    # Reset and load program without starting the CPU.
    await reset_dut(dut)
    dut.uio_in.value = 0x03

    for address, instruction in enumerate(words):
        await spi_frame(
            dut,
            make_frame(cmd=0x01, addr=address, data=instruction)
        )

    await spi_frame(dut, make_frame(cmd=0x04, data=0x0001))

    # Start slave before CPU execution.
    slave_task = cocotb.start_soon(simulated_i2c_slave())

    await spi_frame(dut, make_frame(cmd=0x05))
    await ClockCycles(dut.clk, 5000)

    core = dut.user_project.u_core

    assert start_count == 2, (
        f"Expected initial START and repeated START; got {start_count}"
    )

    assert received_bytes == transmitted_bytes, (
        f"Expected {[hex(x) for x in transmitted_bytes]}, "
        f"received {[hex(x) for x in received_bytes]}"
    )

    assert ack_count == 2, (
        f"Expected two ACKs, received {ack_count}"
    )

    assert stop_detected, "Final STOP condition was not detected."

    assert int(core.done_o.value) == 1, "CPU did not finish."
    assert int(core.error_o.value) == 0, "CPU reported an error."

    assert reg_value(dut, 2) == 0x0002, (
        f"Final ACK sample incorrect: R2=0x{reg_value(dut, 2):04X}"
    )

    assert int(dut.user_project.uio_lat.value) & 0x03 == 0x03, (
        "Master did not release SDA and SCL after STOP."
    )

    dut._log.info(
        "I2C REPEATED START PASSED: "
        "START, A5/ACK, repeated START, 3C/ACK, STOP."
    )


@cocotb.test()
async def test_i2c_clock_stretching_waits_for_slave_release(dut):
    """Verify the I2C master waits when the slave stretches SCL."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    transmitted_byte = 0xA5
    received_bits = []
    received_bytes = []

    start_detected = False
    stretch_asserted = False
    slave_ack_driven = False
    ack_rising_seen = False
    ack_count = 0
    stop_detected = False

    async def simulated_i2c_slave():
        nonlocal start_detected, stretch_asserted
        nonlocal slave_ack_driven, ack_rising_seen
        nonlocal ack_count, stop_detected

        current_bits = []
        previous_scl = 1
        previous_sda = 1
        previous_oe = int(dut.uio_oe.value)

        for cycle in range(12000):
            await ClockCycles(dut.clk, 1)

            oe = int(dut.uio_oe.value)
            external = int(dut.uio_in.value)

            scl = 0 if (oe & 0x02) else ((external >> 1) & 1)
            sda = 0 if (oe & 0x01) else (external & 1)

            is_start = (
                previous_scl == 1 and scl == 1
                and previous_sda == 1 and sda == 0
            )

            if is_start and not start_detected:
                start_detected = True

                dut._log.info("I2C SLAVE: START detected")

            elif start_detected:
                # Stretch the first data clock, not the START condition.
                # Detect the master releasing SCL after pulling it LOW.
                if (
                    not stretch_asserted
                    and (previous_oe & 0x02)
                    and not (oe & 0x02)
                ):
                    # The slave holds SCL LOW while SDA remains released.
                    dut.uio_in.value = 0x01
                    external = 0x01
                    scl = 0
                    stretch_asserted = True

                    dut._log.info(
                        "I2C SLAVE: first data clock detected; "
                        "stretching SCL LOW"
                    )

                if previous_scl == 0 and scl == 1:
                    if len(received_bits) < 8 and len(current_bits) < 8:
                        current_bits.append(sda)
                        received_bits.append(sda)
                    elif slave_ack_driven:
                        ack_rising_seen = True

                if previous_scl == 1 and scl == 0:
                    if len(current_bits) == 8 and not slave_ack_driven:
                        byte_value = int(
                            "".join(str(bit) for bit in current_bits), 2
                        )
                        received_bytes.append(byte_value)

                        # Pull SDA LOW for ACK; keep SCL released.
                        dut.uio_in.value = 0x02
                        slave_ack_driven = True

                        dut._log.info(
                            f"I2C SLAVE: received 0x{byte_value:02X}; "
                            "driving ACK"
                        )

                    elif slave_ack_driven and ack_rising_seen:
                        dut.uio_in.value = 0x03
                        ack_count += 1
                        slave_ack_driven = False
                        ack_rising_seen = False
                        current_bits = []

                        dut._log.info("I2C SLAVE: ACK completed")

                if (
                    ack_count == 1
                    and previous_scl == 1 and scl == 1
                    and previous_sda == 0 and sda == 1
                ):
                    stop_detected = True
                    dut._log.info("I2C SLAVE: STOP detected")
                    break

            previous_scl = scl
            previous_sda = sda
            previous_oe = oe

    # Configure open-drain SDA/SCL.
    words = [
        0x1203,
        0xD200,
        0x6E03,
        0x6D03,
        0xB3E8,

        # START.
        0x6D02,
        0xB00C,
        0x6D00,
        0xB00C,
    ]

    # Transmit 0xA5, MSB first.
    for bit_index in range(7, -1, -1):
        bit_value = (transmitted_byte >> bit_index) & 1

        words.extend([
            0x6D00 | bit_value,  # Set SDA while SCL LOW.
            0xB00C,
            0x6D02 | bit_value,  # Release SCL.
        ])

        if bit_index == 7:
            words.append(0xAC40)  # WAITPIN: wait for UIO1/SCL HIGH.

        words.extend([
            0xB00C,
            0x6D00 | bit_value,  # Pull SCL LOW.
            0xB00C,
        ])

    # Ninth clock and slave ACK.
    words.extend([
        0x6D01,
        0xB00C,
        0x6D03,
        0xB001,
        0xB00C,
        0x8440,  # Sample UIO into R2.
        0x6D01,
        0xB00C,

        # STOP.
        0x6D02,
        0xB00C,
        0x6D03,
        0xB00C,
        0x0100,
    ])

    # Load the program without starting execution.
    await reset_dut(dut)
    dut.uio_in.value = 0x03

    for address, instruction in enumerate(words):
        await spi_frame(
            dut,
            make_frame(cmd=0x01, addr=address, data=instruction)
        )

    await spi_frame(dut, make_frame(cmd=0x04, data=0x0001))

    # Start slave monitoring before starting the CPU.
    slave_task = cocotb.start_soon(simulated_i2c_slave())

    await spi_frame(dut, make_frame(cmd=0x05))

    core = dut.user_project.u_core

    # Wait until the slave detects START and begins stretching.
    for _ in range(2000):
        if stretch_asserted:
            break
        await ClockCycles(dut.clk, 1)

    assert stretch_asserted, "Slave did not begin clock stretching."

    # Allow the CPU time to reach WAITPIN.
    await ClockCycles(dut.clk, 40)

    assert int(core.state.value) == 2, (
        f"CPU did not remain in ST_WAIT during stretching; "
        f"state={int(core.state.value)}"
    )

    assert int(core.done_o.value) == 0, (
        "CPU terminated while SCL was being stretched."
    )

    assert int(core.busy_o.value) == 1, (
        "CPU unexpectedly stopped being busy during clock stretching."
    )

    # Confirm the master has released SCL (open-drain output disabled).
    assert (int(dut.uio_oe.value) & 0x02) == 0, (
        "Master is driving SCL instead of releasing it."
    )

    dut._log.info(
        "I2C TEST: CPU correctly blocked in WAITPIN while SCL was LOW"
    )

    # Release SCL as the slave would after clock stretching.
    dut.uio_in.value = 0x03

    await ClockCycles(dut.clk, 5000)

    assert received_bytes == [transmitted_byte], (
        f"Expected byte 0x{transmitted_byte:02X}; "
        f"received {[hex(value) for value in received_bytes]}"
    )

    expected_bits = [
        (transmitted_byte >> bit_index) & 1
        for bit_index in range(7, -1, -1)
    ]

    assert received_bits == expected_bits, (
        f"Incorrect transmitted bits: {received_bits}"
    )

    assert ack_count == 1, f"Expected one ACK, got {ack_count}"
    assert stop_detected, "Slave did not detect STOP."

    assert int(core.done_o.value) == 1, "CPU did not finish."
    assert int(core.error_o.value) == 0, "CPU reported an execution error."

    assert reg_value(dut, 2) == 0x0002, (
        f"ACK sample incorrect: R2=0x{reg_value(dut, 2):04X}"
    )

    dut._log.info(
        "I2C CLOCK STRETCHING PASS: slave held SCL LOW, "
        "CPU waited, then transmitted 0xA5 with ACK and STOP."
    )


@cocotb.test()
async def test_i2c_bus_contention_prevention_and_recovery(dut):
    """Verify open-drain contention prevention and bus recovery."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    # UIO0 = SDA, UIO1 = SCL.
    # External pull-ups initially release both lines.
    dut.uio_in.value = 0x03

    words = [
        0x1203,  # MOVI R1, 0x03
        0xD200,  # Enable open-drain on SDA and SCL
        0x6E03,  # Configure both pins as outputs

        0x6D03,  # Release SDA and SCL
        0xB0C8,

        0x6D02,  # Pull SDA LOW, release SCL
        0xB0C8,

        0x6D03,  # Release both lines
        0xB0C8,

        0x6D01,  # Release SDA, pull SCL LOW
        0xB0C8,

        0x6D03,  # Release both lines
        0xB0C8,

        0x0100,  # HALT
    ]

    await reset_dut(dut)
    dut.uio_in.value = 0x03

    for address, instruction in enumerate(words):
        await spi_frame(
            dut,
            make_frame(cmd=0x01, addr=address, data=instruction)
        )

    await spi_frame(dut, make_frame(cmd=0x04, data=0x0001))
    await spi_frame(dut, make_frame(cmd=0x05))

    core = dut.user_project.u_core

    async def wait_for_oe(expected, description):
        for _ in range(1500):
            await ClockCycles(dut.clk, 1)

            if (int(dut.uio_oe.value) & 0x03) == expected:
                return

        raise AssertionError(
            f"Timeout waiting for {description}; "
            f"OE={int(dut.uio_oe.value) & 0x03:02b}"
        )

    async def check_external_low(line_mask, external_value, line_name):
        dut.uio_in.value = external_value
        await ClockCycles(dut.clk, 3)

        oe = int(dut.uio_oe.value) & 0x03
        output = int(dut.uio_out.value) & 0x03

        assert (oe & line_mask) == 0, (
            f"Master is actively driving {line_name} "
            "while the slave holds it LOW."
        )

        assert (output & line_mask) == 0, (
            f"Open-drain output unexpectedly drives {line_name} HIGH."
        )

        resolved_level = (
            0 if (oe & line_mask)
            else (int(dut.uio_in.value) & line_mask)
        )

        assert resolved_level == 0, (
            f"{line_name} did not remain LOW under external contention."
        )

    # Wait for the CPU's initial released-bus state.
    for _ in range(1500):
        await ClockCycles(dut.clk, 1)

        if (
            int(core.busy_o.value) == 1
            and (int(dut.uio_oe.value) & 0x03) == 0
            and (int(dut.user_project.uio_lat.value) & 0x03) == 0x03
        ):
            break
    else:
        raise AssertionError("CPU did not reach initial bus-release state.")

    # CASE 1: Slave holds SDA LOW while master releases SDA.
    await check_external_low(
        0x01,
        0x02,
        "SDA",
    )

    dut._log.info(
        "I2C CONTENTION: slave holds SDA LOW; master correctly releases it."
    )

    # Slave releases SDA; pull-up restores HIGH.
    dut.uio_in.value = 0x03
    await ClockCycles(dut.clk, 3)

    assert (int(dut.uio_oe.value) & 0x01) == 0
    assert (int(dut.uio_in.value) & 0x01) == 1

    # Let the CPU pull SDA LOW, then release it again.
    await wait_for_oe(0x01, "master SDA LOW")
    await wait_for_oe(0x00, "master SDA release")

    # CASE 2: Slave holds SCL LOW while master releases SCL.
    await check_external_low(
        0x02,
        0x01,
        "SCL",
    )

    dut._log.info(
        "I2C CONTENTION: slave holds SCL LOW; master correctly releases it."
    )

    # Slave releases SCL; pull-up restores HIGH.
    dut.uio_in.value = 0x03
    await ClockCycles(dut.clk, 3)

    assert (int(dut.uio_oe.value) & 0x02) == 0
    assert (int(dut.uio_in.value) & 0x02) == 0x02

    # Let the CPU pull SCL LOW, then release it again.
    await wait_for_oe(0x02, "master SCL LOW")
    await wait_for_oe(0x00, "master SCL release")

    # Allow the CPU program to finish.
    for _ in range(1500):
        if int(core.done_o.value) == 1:
            break
        await ClockCycles(dut.clk, 1)

    assert int(core.done_o.value) == 1, (
        "CPU did not finish after bus contention was removed."
    )

    assert int(core.error_o.value) == 0, (
        "CPU reported an error during bus recovery."
    )

    assert (int(dut.uio_oe.value) & 0x03) == 0, (
        "Master did not release both I2C lines after recovery."
    )

    assert (int(dut.user_project.uio_lat.value) & 0x03) == 0x03, (
        "Final SDA/SCL output latches are not released."
    )

    dut._log.info(
        "I2C BUS CONTENTION AND RECOVERY PASSED: "
        "SDA/SCL external LOW conditions, release, "
        "master continuation, and final bus release verified."
    )


@cocotb.test()
async def test_i2c_bus_contention_and_recovery(dut):
    """Verify open-drain contention prevention and recovery."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x1203,  # MOVI R1, 0x03
        0xD200,  # Enable open-drain on SDA and SCL
        0x6E03,  # Configure both pins as outputs
        0x6D03,  # Release both lines
        0xBBFF,  # Long delay, allowing external contention tests

        # Generate START after the external device releases the bus.
        0x6D02,
        0xB00C,
        0x6D00,
        0xB00C,

        # Generate STOP.
        0x6D02,
        0xB00C,
        0x6D03,
        0xB00C,
        0x0100,
    ]

    await boot_program(dut, words)

    project = dut.user_project
    core = project.u_core

    # Confirm both lines are initially released.
    assert (int(dut.uio_oe.value) & 0x03) == 0, (
        "Master did not initially release SDA and SCL."
    )

    # External slave holds SDA LOW while SCL remains HIGH.
    dut.uio_in.value = 0x02
    await ClockCycles(dut.clk, 10)

    oe = int(dut.uio_oe.value) & 0x03
    output = int(dut.uio_out.value) & 0x03
    sda = 0 if (oe & 0x01) else (int(dut.uio_in.value) & 0x01)

    assert (oe & 0x01) == 0, (
        "Master enabled its SDA driver while the slave held SDA LOW."
    )
    assert (output & 0x01) == 0, (
        "Open-drain SDA output unexpectedly drove HIGH."
    )
    assert sda == 0, "SDA did not remain LOW under external contention."

    dut._log.info(
        "I2C CONTENTION: slave held SDA LOW; master safely released SDA."
    )

    # Release SDA, then have the external device hold SCL LOW.
    dut.uio_in.value = 0x01
    await ClockCycles(dut.clk, 10)

    oe = int(dut.uio_oe.value) & 0x03
    output = int(dut.uio_out.value) & 0x03
    scl = 0 if (oe & 0x02) else ((int(dut.uio_in.value) >> 1) & 0x01)

    assert (oe & 0x02) == 0, (
        "Master enabled its SCL driver while the slave held SCL LOW."
    )
    assert (output & 0x02) == 0, (
        "Open-drain SCL output unexpectedly drove HIGH."
    )
    assert scl == 0, "SCL did not remain LOW under external contention."

    dut._log.info(
        "I2C CONTENTION: slave held SCL LOW; master safely released SCL."
    )

    # Restore external pull-ups on both lines.
    dut.uio_in.value = 0x03
    await ClockCycles(dut.clk, 5000)

    assert int(core.done_o.value) == 1, (
        "CPU did not finish after the bus was released."
    )
    assert int(core.error_o.value) == 0, (
        "CPU reported an error during bus recovery."
    )

    assert (int(dut.uio_oe.value) & 0x03) == 0, (
        "Master did not release both lines after STOP."
    )
    assert (int(project.uio_lat.value) & 0x03) == 0x03, (
        "Output latch did not retain the released bus state."
    )

    dut._log.info(
        "I2C BUS CONTENTION AND RECOVERY PASSED: "
        "SDA/SCL contention prevented; bus released and execution recovered."
    )


@cocotb.test()
async def test_major_waitpin_level_already_satisfied(dut):
    """Verify WAITPIN completes when its requested level is already present."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    await reset_dut(dut)

    words = [
        0xA9C0,  # WAIT for P7 HIGH, level-sensitive, timeout disabled
        0x125A,  # MOVI R1, 0x5A
        0x0100,  # HALT
    ]

    # Load the program while the CPU is stopped.
    for address, instruction in enumerate(words):
        await spi_frame(
            dut,
            make_frame(cmd=0x01, addr=address, data=instruction)
        )

    # Commit the program.
    await spi_frame(dut, make_frame(cmd=0x04, data=0x0001))

    # Establish P7 HIGH BEFORE the CPU starts executing.
    # Bit 1 remains HIGH to preserve the SPI chip-select idle control.
    dut.ui_in.value = 0x82
    await ClockCycles(dut.clk, 5)

    # Start execution while preserving P7 HIGH throughout the SPI frame.
    # ui_in[7] is P7; ui_in[0:2] remain the SPI loader signals.
    start_frame = make_frame(cmd=0x05)

    dut.ui_in.value = 0x82
    await ClockCycles(dut.clk, 8)

    dut.ui_in.value = 0x80
    await ClockCycles(dut.clk, 8)

    for bit_index in range(47, -1, -1):
        mosi = (start_frame >> bit_index) & 1

        dut.ui_in.value = 0x80 | (mosi << 2)
        await ClockCycles(dut.clk, 4)

        dut.ui_in.value = 0x80 | (mosi << 2) | 0x01
        await ClockCycles(dut.clk, 4)

        dut.ui_in.value = 0x80 | (mosi << 2)
        await ClockCycles(dut.clk, 4)

    dut.ui_in.value = 0x82
    await ClockCycles(dut.clk, 10)

    core = dut.user_project.u_core

    for _ in range(100):
        if int(core.done_o.value):
            break
        await ClockCycles(dut.clk, 1)

    assert int(core.done_o.value) == 1, (
        "CPU did not complete WAITPIN when P7 was already HIGH."
    )
    assert int(core.error_o.value) == 0, (
        "Unexpected CPU error during already-satisfied WAITPIN."
    )
    assert reg_value(dut, 1) == 0x005A, (
        "Instruction following WAITPIN did not execute."
    )

    dut._log.info("WAITPIN ALREADY-SATISFIED LEVEL TEST PASSED")


@cocotb.test()
async def test_major_mixed_instruction_integration_campaign(dut):
    """Verify arithmetic, PIN, IN, branching, CALL/RET and HALT in one program."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x122A,  # 0: MOVI R1, 0x2A
        0x1415,  # 1: MOVI R2, 0x15
        0x2280,  # 2: ADD R1, R2 -> R1 = 0x3F
        0x7260,  # 3: PIN R1, UO, WRITE
        0x8680,  # 4: IN R3, combined output latches
        0x5641,  # 5: BNZ R3, +1 -> address 7
        0x18EE,  # 6: Must be skipped
        0x480A,  # 7: CALL 10
        0x1A55,  # 8: MOVI R5, 0x55 (return address)
        0x400C,  # 9: JMP 12
        0x3201,  # 10: ADDI R1, +1
        0x0200,  # 11: RET
        0x0100,  # 12: HALT
    ]

    await boot_program(dut, words)

    core = dut.user_project.u_core

    assert int(core.done_o.value) == 1, (
        "Mixed-instruction program did not reach HALT."
    )
    assert int(core.error_o.value) == 0, (
        "Mixed-instruction program raised a CPU error."
    )

    expected_registers = {
        1: 0x0040,
        2: 0x0015,
        3: 0x003F,
        4: 0x0000,
        5: 0x0055,
    }

    for index, expected in expected_registers.items():
        actual = reg_value(dut, index)
        assert actual == expected, (
            f"R{index}: expected 0x{expected:04X}, "
            f"received 0x{actual:04X}."
        )

    assert int(dut.user_project.uo_lat.value) == 0x3F, (
        "PIN did not write the arithmetic result to the UO latch."
    )
    assert int(dut.uo_out.value) & 0x7F == 0x3F, (
        "Physical UO output does not match the programmed value."
    )
    assert int(core.lr.value) == 8, (
        f"CALL/RET return address incorrect: LR={int(core.lr.value)}."
    )

    dut._log.info(
        "MIXED INSTRUCTION INTEGRATION PASSED: "
        "MOVI, ALU, PIN, IN, BNZ, CALL, ADDI, RET, JMP and HALT."
    )


@cocotb.test()
async def test_major_mixed_instruction_sequence(dut):
    """Verify arithmetic, PIN, IN, CALL/RET and conditional branch sequencing."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x1210,  # 0: MOVI R1, 0x10
        0x6C5A,  # 1: PIN WRITE UO = 0x5A
        0x6DA5,  # 2: PIN WRITE UIO = 0xA5
        0x8480,  # 3: IN R2, port 2 (combined output latches)
        0x4808,  # 4: CALL 8
        0x5001,  # 5: BZ R0, +1 -> address 7
        0x16EE,  # 6: MOVI R3, 0xEE (must be skipped)
        0x0100,  # 7: HALT
        0x3201,  # 8: ADDI R1, +1
        0x0200,  # 9: RET
    ]

    await boot_program(dut, words)

    core = dut.user_project.u_core
    project = dut.user_project

    assert int(core.done_o.value) == 1, (
        "Mixed-instruction program did not complete."
    )
    assert int(core.error_o.value) == 0, (
        "Mixed-instruction program raised an error."
    )

    assert reg_value(dut, 1) == 0x0011, (
        "CALL/RET subroutine did not update R1 correctly."
    )
    assert reg_value(dut, 2) == 0xA55A, (
        "IN did not read the combined output latches correctly."
    )
    assert reg_value(dut, 3) == 0x0000, (
        "Conditional branch failed to skip the MOVI instruction."
    )
    assert int(core.lr.value) == 5, (
        f"Expected link register 5, got {int(core.lr.value)}."
    )

    assert int(project.uo_lat.value) == 0x5A
    assert int(project.uio_lat.value) == 0xA5

    dut._log.info("MIXED-INSTRUCTION SEQUENCE TEST PASSED")


@cocotb.test()
async def test_major_instruction_memory_fetch_exactly_once(dut):
    """Verify every sequential instruction is read exactly once."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    await reset_dut(dut)

    words = [
        0x1211,  # Address 0: MOVI R1, 0x11
        0x1422,  # Address 1: MOVI R2, 0x22
        0x0100,  # Address 2: HALT
    ]

    for address, instruction in enumerate(words):
        await spi_frame(
            dut,
            make_frame(cmd=0x01, addr=address, data=instruction)
        )

    await spi_frame(dut, make_frame(cmd=0x04, data=1))

    imem = dut.user_project.u_imem
    core = dut.user_project.u_core

    observed_reads = []
    monitor_active = True

    async def monitor_memory_reads():
        while monitor_active:
            await FallingEdge(dut.clk)

            if (int(imem.en_i.value) == 1
                    and int(imem.we_i.value) == 0):
                observed_reads.append(int(imem.addr_i.value))

    monitor_task = cocotb.start_soon(monitor_memory_reads())

    await spi_frame(dut, make_frame(cmd=0x05))

    for _ in range(100):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        if int(core.done_o.value):
            break

    monitor_active = False
    await ClockCycles(dut.clk, 2)
    await monitor_task

    expected_reads = [0, 1, 2]

    assert observed_reads == expected_reads, (
        f"Instruction-memory read sequence incorrect.\n"
        f"Expected: {expected_reads}\n"
        f"Observed: {observed_reads}"
    )

    assert int(core.done_o.value) == 1, "CPU did not finish."
    assert int(core.error_o.value) == 0, "CPU reported an error."
    assert reg_value(dut, 1) == 0x0011
    assert reg_value(dut, 2) == 0x0022

    dut._log.info(f"Instruction-memory reads: {observed_reads}")
    dut._log.info("EXACTLY-ONCE MEMORY FETCH TEST PASSED")


@cocotb.test()
async def test_major_timer_runs_during_spi_shift(dut):
    """Verify the independent timer continues operating during SPI SHIFT."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x12C8,  # MOVI R1, 200
        0xD240,  # CSRW R1, TMR_CMP
        0x1201,  # MOVI R1, 1
        0xD250,  # CSRW R1, TMR_CFG: enable timer
        0x12FF,  # MOVI R1, 255
        0xD210,  # CSRW R1, SH_DIV
        0x1228,  # MOVI R1, 0x28
        0x1341,  # MOVI R2, 0x41
        0xD230,  # CSRW R1/R2 configuration, SH_PINS = 0x4128
        0x1400,  # MOVI R2, 0x00
        0xC4F8,  # SHIFT R2, MSB first, 16 bits
        0x0100,  # HALT
    ]

    await boot_program(dut, words)

    project = dut.user_project
    core = project.u_core
    shift = project.u_shift
    timer = project.u_timer

    # Wait until the SPI engine actually starts.
    shift_started = False
    for _ in range(200):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if int(shift.busy_o.value):
            shift_started = True
            break

    assert shift_started, "SPI SHIFT did not start."

    assert int(core.state.value) == 3, (
        "CPU did not enter ST_SHIFT."
    )
    assert int(core.busy_o.value) == 1

    # Confirm the timer is still counting while SHIFT is active.
    count_before = int(timer.count_o.value)
    await ClockCycles(dut.clk, 20)
    count_after = int(timer.count_o.value)

    assert int(core.state.value) == 3
    assert int(shift.busy_o.value) == 1
    assert count_after > count_before, (
        f"Timer stopped during SHIFT: {count_before} -> {count_after}."
    )

    # Wait for the timer timeout, requiring SHIFT to remain active.
    timeout_seen = False

    for _ in range(300):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if int(timer.timeout_o.value):
            timeout_seen = True
            break

        assert int(core.state.value) == 3, (
            "CPU left ST_SHIFT before the timer timed out."
        )
        assert int(shift.busy_o.value) == 1, (
            "SPI transfer finished before timer timeout."
        )

    assert timeout_seen, "Timer did not time out during SPI SHIFT."
    assert int(core.state.value) == 3, (
        "CPU left ST_SHIFT when timer timed out."
    )
    assert int(shift.busy_o.value) == 1, (
        "SPI transfer unexpectedly ended before timer timeout."
    )

    dut._log.info(
        "Timer continued counting and timed out during active SPI SHIFT."
    )

    # The timer timeout must not abort or corrupt the SPI transfer.
    shift_completed = False

    for _ in range(10000):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if int(core.done_o.value):
            shift_completed = True
            break

    assert shift_completed, "CPU did not finish after SPI SHIFT."
    assert int(core.error_o.value) == 0, (
        "CPU reported an error after concurrent timer/SHIFT operation."
    )
    assert int(shift.busy_o.value) == 0, (
        "SPI engine remained busy after CPU completion."
    )
    assert int(timer.timeout_o.value) == 1, (
        "Timer timeout did not remain asserted."
    )

    dut._log.info(
        "TIMER-DURING-SHIFT TEST PASSED: timer counted and timed out "
        "without interrupting the SPI transfer."
    )


@cocotb.test()
async def test_major_timer_runs_during_long_delay(dut):
    """Verify timer timeout does not prematurely terminate CPU DELAY."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x1264,  # MOVI R1, 100
        0xD240,  # CSRW R1, TMR_CMP
        0x1201,  # MOVI R1, 1
        0xD250,  # CSRW R1, TMR_CFG: enable timer
        0xB1F4,  # DELAY 500 cycles
        0x1422,  # MOVI R2, 0x22: must execute after full delay
        0x0100,  # HALT
    ]

    await boot_program(dut, words)

    project = dut.user_project
    core = project.u_core
    timing = project.u_timing
    timer = project.u_timer

    # Confirm that the CPU has entered the active DELAY.
    delay_started = False
    for _ in range(200):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if int(timing.delay_busy_o.value):
            delay_started = True
            break

    assert delay_started, "CPU DELAY did not start."
    assert int(core.state.value) == 2, (
        "CPU did not enter ST_WAIT during DELAY."
    )
    assert int(core.busy_o.value) == 1
    assert int(core.wait_is_delay.value) == 1, (
        "CPU did not identify the active wait as DELAY."
    )

    # Verify that the timer continues counting during DELAY.
    count_before = int(timer.count_o.value)
    await ClockCycles(dut.clk, 20)
    count_after = int(timer.count_o.value)

    assert count_after > count_before, (
        f"Timer stopped during DELAY: {count_before} -> {count_after}."
    )
    assert int(core.state.value) == 2
    assert int(timing.delay_busy_o.value) == 1

    # Wait for timer timeout while requiring DELAY to remain active.
    timeout_seen = False

    for _ in range(150):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if int(timer.timeout_o.value):
            timeout_seen = True
            break

        assert int(core.state.value) == 2, (
            "CPU left ST_WAIT before timer timeout."
        )
        assert int(timing.delay_busy_o.value) == 1, (
            "DELAY ended before timer timeout."
        )

    assert timeout_seen, "Timer did not time out during DELAY."
    assert int(core.state.value) == 2, (
        "Timer timeout prematurely released the CPU from DELAY."
    )
    assert int(timing.delay_busy_o.value) == 1, (
        "Delay engine stopped when timer timed out."
    )
    assert int(reg_value(dut, 2)) == 0, (
        "Instruction following DELAY executed before delay completion."
    )

    dut._log.info(
        "Timer timed out while the CPU remained in its active DELAY."
    )

    # The CPU must finish the complete delay and execute the next instruction.
    completed = False

    for _ in range(10000):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if int(core.done_o.value):
            completed = True
            break

    assert completed, "CPU did not finish after DELAY."
    assert int(core.error_o.value) == 0, (
        "CPU reported an error after concurrent timer/DELAY operation."
    )
    assert int(core.state.value) == 0, (
        "CPU did not return to ST_FETCH after completion."
    )
    assert int(timing.delay_busy_o.value) == 0, (
        "Delay engine remained busy after CPU completion."
    )
    assert int(reg_value(dut, 2)) == 0x22, (
        "Instruction after DELAY did not execute correctly."
    )
    assert int(timer.timeout_o.value) == 1, (
        "Timer timeout did not remain asserted after DELAY."
    )

    dut._log.info(
        "TIMER-DURING-DELAY TEST PASSED: timer timed out independently, "
        "and the full DELAY completed without interruption."
    )


@cocotb.test()
async def test_major_timer_runs_during_delay(dut):
    """Verify timer timeout does not prematurely terminate CPU DELAY."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x1232,  # MOVI R1, 50
        0xD240,  # CSRW R1, TMR_CMP
        0x1201,  # MOVI R1, 1
        0xD250,  # CSRW R1, TMR_CFG: enable timer
        0xB12C,  # DELAY 300 cycles
        0x125A,  # MOVI R1, 0x5A: must execute after DELAY
        0x0100,  # HALT
    ]

    await boot_program(dut, words)

    project = dut.user_project
    core = project.u_core
    timing = project.u_timing
    timer = project.u_timer

    # Confirm that the CPU is actively executing DELAY.
    assert int(core.state.value) == 2, (
        "CPU did not enter ST_WAIT during DELAY."
    )
    assert int(core.wait_is_delay.value) == 1, (
        "CPU did not identify the active wait as DELAY."
    )
    assert int(timing.delay_busy_o.value) == 1, (
        "Delay engine is not busy."
    )
    assert reg_value(dut, 1) == 1, (
        "Instruction following DELAY executed prematurely."
    )

    count_before = int(timer.count_o.value)

    # Wait long enough for the timer to expire, but not for DELAY 300
    # to finish.
    await ClockCycles(dut.clk, 80)

    assert int(timer.timeout_o.value) == 1, (
        "Timer did not time out during DELAY."
    )
    assert int(timer.count_o.value) > count_before, (
        "Timer did not continue counting during DELAY."
    )
    assert int(core.state.value) == 2, (
        "CPU left ST_WAIT when the timer timed out during DELAY."
    )
    assert int(core.wait_is_delay.value) == 1, (
        "CPU lost its DELAY wait classification."
    )
    assert int(timing.delay_busy_o.value) == 1, (
        "Timer timeout prematurely terminated the active DELAY."
    )
    assert reg_value(dut, 1) == 1, (
        "Instruction following DELAY executed before the delay expired."
    )

    dut._log.info(
        "Timer timed out during DELAY; CPU correctly remained in ST_WAIT."
    )

    # Allow DELAY to finish and the remaining program to execute.
    completed = False

    for _ in range(1000):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if int(core.done_o.value):
            completed = True
            break

    assert completed, "CPU did not finish after DELAY."
    assert int(core.error_o.value) == 0, (
        "CPU reported an error after concurrent timer/DELAY operation."
    )
    assert int(timing.delay_busy_o.value) == 0, (
        "Delay engine remained busy after completion."
    )
    assert reg_value(dut, 1) == 0x005A, (
        "Instruction following DELAY did not execute correctly."
    )
    assert int(timer.timeout_o.value) == 1, (
        "Timer timeout did not remain asserted."
    )

    dut._log.info(
        "TIMER-DURING-DELAY TEST PASSED: timer expired without "
        "prematurely terminating DELAY."
    )


@cocotb.test()
async def test_major_spi_shift_then_delay(dut):
    """Verify SPI SHIFT completes cleanly before a following DELAY."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x12FF,  # MOVI R1, 255
        0xD210,  # CSRW R1, SH_DIV
        0x1228,  # MOVI R1, 0x28
        0x1341,  # MOVI R2, 0x41
        0xD230,  # CSRW R1/R2, SH_PINS = 0x4128
        0x1400,  # MOVI R2, 0x00
        0xC4F8,  # SHIFT R2, MSB first, 16 bits
        0xB12C,  # DELAY 300 cycles
        0x165A,  # MOVI R3, 0x5A: must execute after DELAY
        0x0100,  # HALT
    ]

    await boot_program(dut, words)

    project = dut.user_project
    core = project.u_core
    shift = project.u_shift
    timing = project.u_timing

    assert reg_value(dut, 3) == 0, (
        "Instruction following DELAY executed before SHIFT started."
    )

    # Wait until the SPI engine actually starts.
    shift_started = False

    for _ in range(200):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if int(shift.busy_o.value):
            shift_started = True
            break

    assert shift_started, "SPI SHIFT did not start."
    assert int(core.state.value) == 3, (
        "CPU did not enter ST_SHIFT."
    )
    assert int(timing.delay_busy_o.value) == 0, (
        "DELAY started before SPI SHIFT completed."
    )

    # Keep checking that the CPU remains in SHIFT until the
    # serial engine finishes.
    shift_completed = False

    for _ in range(10000):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if not int(shift.busy_o.value):
            shift_completed = True
            break

        assert int(core.state.value) == 3, (
            "CPU left ST_SHIFT while the SPI engine was busy."
        )
        assert int(timing.delay_busy_o.value) == 0, (
            "DELAY started while SPI SHIFT was still active."
        )

    assert shift_completed, "SPI SHIFT did not complete."
    assert int(shift.busy_o.value) == 0

    # Wait for the CPU to launch the following DELAY.
    delay_started = False

    for _ in range(20):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if int(timing.delay_busy_o.value):
            delay_started = True
            break

    assert delay_started, "DELAY did not start after SPI SHIFT."
    assert int(core.state.value) == 2, (
        "CPU did not enter ST_WAIT for the following DELAY."
    )
    assert int(core.wait_is_delay.value) == 1, (
        "CPU did not classify the wait as DELAY."
    )
    assert int(shift.busy_o.value) == 0
    assert reg_value(dut, 3) == 0, (
        "Instruction following DELAY executed prematurely."
    )

    # Verify DELAY remains active and blocks the next instruction.
    await ClockCycles(dut.clk, 40)

    assert int(timing.delay_busy_o.value) == 1, (
        "DELAY ended prematurely."
    )
    assert int(core.state.value) == 2, (
        "CPU left ST_WAIT before DELAY completed."
    )
    assert reg_value(dut, 3) == 0, (
        "Instruction following DELAY executed before completion."
    )

    # Wait for the complete program to finish.
    completed = False

    for _ in range(1000):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if int(core.done_o.value):
            completed = True
            break

    assert completed, "CPU did not finish after SHIFT followed by DELAY."
    assert int(core.error_o.value) == 0, (
        "CPU reported an error after SHIFT followed by DELAY."
    )
    assert int(shift.busy_o.value) == 0
    assert int(timing.delay_busy_o.value) == 0
    assert reg_value(dut, 3) == 0x005A, (
        "Instruction following DELAY did not execute correctly."
    )

    dut._log.info(
        "SHIFT-THEN-DELAY TEST PASSED: SPI completed first, "
        "DELAY completed fully, and the following instruction executed."
    )


@cocotb.test()
async def test_major_timer_csr_load_clear_and_timeout_w1c(dut):
    """Verify timer load, software clear and timeout W1C through CPU CSRs."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    def movi16(reg, value):
        value &= 0xFFFF
        return [
            0x1000 | (reg << 9) | (value & 0xFF),
            0x1100 | (reg << 9) | ((value >> 8) & 0xFF),
        ]

    def csrw(reg, addr):
        return 0xD000 | (reg << 9) | (addr << 4)

    def csrr(reg, addr):
        return 0xE000 | (reg << 9) | (addr << 4)

    words = [
        # Load TMR_COUNT through CSR 0x06 and read it back.
        *movi16(1, 0x1234),
        csrw(1, 0x06),
        csrr(2, 0x06),

        # TMR_CFG bit 2 generates the software counter-clear pulse.
        *movi16(1, 0x0004),
        csrw(1, 0x05),
        csrr(3, 0x06),

        # Configure and enable a one-shot timer.
        *movi16(1, 200),
        csrw(1, 0x04),
        *movi16(1, 0x0001),
        csrw(1, 0x05),

        # P7 remains low: timeout must release WAITPIN.
        0xA9D0,
        csrr(5, 0x07),       # Capture STATUS before clearing timeout.

        # Clear STATUS.TIMEOUT through write-one-to-clear CSR 0x08.
        *movi16(1, 0x0001),
        csrw(1, 0x08),
        csrr(6, 0x07),       # Capture STATUS after clearing.

        0x1E55,              # MOVI R7, 0x55: prove execution continued.
        0x0100,              # HALT
    ]

    await boot_program(dut, words)

    core = dut.user_project.u_core

    # Keep P7 low so only the timer timeout can release WAITPIN.
    dut.ui_in.value = 0x02

    for _ in range(300):
        if int(core.done_o.value):
            break
        await ClockCycles(dut.clk, 1)

    assert int(core.done_o.value) == 1, (
        "Timer CSR integration program did not halt after timeout."
    )
    assert int(core.error_o.value) == 0, (
        "Timer CSR integration program raised a CPU error."
    )

    assert reg_value(dut, 2) == 0x1234, (
        f"TMR_COUNT load/readback failed: got 0x{reg_value(dut, 2):04X}"
    )
    assert reg_value(dut, 3) == 0, (
        f"TMR_CFG software clear failed: count is 0x{reg_value(dut, 3):04X}"
    )
    assert reg_value(dut, 5) & 0x0001, (
        "Timer timeout was not visible in STATUS before software clear."
    )
    assert not (reg_value(dut, 6) & 0x0001), (
        "STATUS_CLR failed to clear the timeout sticky bit."
    )
    assert reg_value(dut, 7) == 0x0055, (
        "CPU did not execute the instruction following timeout clear."
    )

    dut._log.info(
        "TIMER CSR INTEGRATION PASSED: TMR_COUNT load/readback, "
        "TMR_CFG clear, timeout event and STATUS_CLR W1C."
    )


@cocotb.test()
async def test_major_stop_during_delay_wait(dut):
    """Verify STOP aborts an active DELAY and prevents program resumption."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    core = dut.user_project.u_core
    timing = dut.user_project.u_timing

    words = [
        0xBFFF,  # DELAY 4095
        0x125A,  # MOVI R1, 0x5A (must never execute)
        0x0100,  # HALT
    ]

    await boot_program(dut, words)

    # Confirm the CPU is actively waiting inside DELAY.
    assert int(core.state.value) == 2, (
        "CPU did not enter ST_WAIT during DELAY."
    )
    assert int(core.busy_o.value) == 1, (
        "CPU is not busy during DELAY."
    )
    assert int(timing.delay_busy_o.value) == 1, (
        "Delay engine is not active before STOP."
    )
    assert int(timing.delay_count.value) > 0, (
        "Delay counter was not loaded before STOP."
    )
    assert reg_value(dut, 1) == 0, (
        "Instruction after DELAY executed prematurely."
    )

    dut._log.info("DELAY active; sending STOP command.")

    # STOP command: SPI opcode 0x06.
    await spi_frame(dut, make_frame(cmd=0x06))
    await ClockCycles(dut.clk, 12)

    # Confirm STOP has reset the CPU execution engine.
    assert int(core.state.value) == 0, (
        "CPU did not return to ST_FETCH after STOP."
    )
    assert int(core.busy_o.value) == 0, (
        "CPU remained busy after STOP."
    )
    assert int(core.done_o.value) == 0, (
        "CPU done flag was not cleared after STOP."
    )
    assert int(core.error_o.value) == 0, (
        "CPU error flag unexpectedly asserted after STOP."
    )

    # Confirm the timing engine was also reset.
    assert int(timing.delay_busy_o.value) == 0, (
        "Delay engine remained busy after STOP."
    )
    assert int(timing.delay_count.value) == 0, (
        "Delay counter was not cleared after STOP."
    )

    # The interrupted program must not resume after STOP.
    await ClockCycles(dut.clk, 40)

    assert int(core.busy_o.value) == 0, (
        "CPU unexpectedly resumed after STOP."
    )
    assert int(core.done_o.value) == 0, (
        "CPU unexpectedly completed the interrupted program."
    )
    assert int(timing.delay_busy_o.value) == 0, (
        "Delay engine unexpectedly restarted after STOP."
    )
    assert reg_value(dut, 1) == 0, (
        "Instruction following DELAY executed after STOP."
    )

    dut._log.info(
        "STOP-DURING-DELAY PASS: CPU reset, delay cancelled, "
        "and interrupted program did not resume."
    )


@cocotb.test()
async def test_major_halt_prevents_subsequent_execution(dut):
    """Verify HALT permanently stops instruction execution until restart."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    core = dut.user_project.u_core

    words = [
        0x0100,  # HALT
        0x125A,  # MOVI R1, 0x5A (must never execute)
        0x0100,  # HALT
    ]

    await boot_program(dut, words)

    # Confirm immediate termination.
    assert int(core.done_o.value) == 1, (
        "CPU did not assert done after HALT."
    )
    assert int(core.busy_o.value) == 0, (
        "CPU remained busy after HALT."
    )
    assert int(core.error_o.value) == 0, (
        "HALT unexpectedly raised an error."
    )
    assert reg_value(dut, 1) == 0, (
        "Instruction after HALT executed."
    )

    # Keep the controller in RUN and allow many additional cycles.
    await ClockCycles(dut.clk, 50)

    assert int(core.done_o.value) == 1, (
        "done flag did not remain asserted after HALT."
    )
    assert int(core.busy_o.value) == 0, (
        "CPU unexpectedly restarted after HALT."
    )
    assert int(core.error_o.value) == 0, (
        "CPU error flag changed after HALT."
    )
    assert reg_value(dut, 1) == 0, (
        "Instruction after HALT executed during the extended observation."
    )

    dut._log.info(
        "HALT TERMINATION PASS: completion remained stable and "
        "subsequent instructions were not executed."
    )


@cocotb.test()
async def test_major_wait_states_hold_pc_and_resume(dut):
    """Verify WAITR and WAITPIN hold the PC and resume correctly."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    core = dut.user_project.u_core

    # ---------------------------------------------------------
    # Part 1: WAITR must hold PC while its delay is active.
    # ---------------------------------------------------------
    await reset_dut(dut)

    waitr_program = [
        0x12FF,  # MOVI R1, 0xFF
        0x0320,  # WAITR R1
        0x1455,  # MOVI R2, 0x55 (must wait)
        0x0100,  # HALT
    ]

    for address, instruction in enumerate(waitr_program):
        await spi_frame(
            dut,
            make_frame(cmd=0x01, addr=address, data=instruction)
        )

    await spi_frame(dut, make_frame(cmd=0x04, data=0x0001))
    await spi_frame(dut, make_frame(cmd=0x05))

    # Wait until the CPU enters ST_WAIT.
    for _ in range(40):
        if int(core.state.value) == 2:
            break
        await ClockCycles(dut.clk, 1)

    assert int(core.state.value) == 2, "WAITR did not enter ST_WAIT."
    assert int(core.pc.value) == 1, "WAITR did not hold PC at its instruction."
    assert int(core.busy_o.value) == 1, "CPU stopped being busy during WAITR."
    assert int(core.done_o.value) == 0, "CPU completed during WAITR."
    assert int(core.error_o.value) == 0, "WAITR unexpectedly raised an error."
    assert reg_value(dut, 2) == 0, "Instruction after WAITR executed prematurely."

    # Observe the stalled CPU for several cycles.
    await ClockCycles(dut.clk, 5)

    assert int(core.state.value) == 2, "CPU left ST_WAIT before WAITR completed."
    assert int(core.pc.value) == 1, "PC changed while WAITR was active."
    assert int(core.busy_o.value) == 1, "CPU lost busy status during WAITR."
    assert int(core.done_o.value) == 0, "CPU completed before WAITR expired."
    assert reg_value(dut, 2) == 0, "Following instruction executed during WAITR."

    # WAITR should expire and allow the following instructions to execute.
    for _ in range(400):
        if int(core.done_o.value) == 1:
            break
        await ClockCycles(dut.clk, 1)

    assert int(core.done_o.value) == 1, "CPU did not resume and complete after WAITR."
    assert int(core.busy_o.value) == 0, "CPU remained busy after WAITR program completion."
    assert int(core.error_o.value) == 0, "WAITR program raised an error."
    assert reg_value(dut, 2) == 0x55, "Instruction after WAITR did not execute after resumption."

    dut._log.info("WAITR PC-HOLD/RESUME PASS")

    # ---------------------------------------------------------
    # Part 2: WAITPIN must hold PC until the requested pin level.
    # ---------------------------------------------------------
    await reset_dut(dut)

    waitpin_program = [
        0xA9C0,  # WAITPIN P7 HIGH, level-sensitive, timeout disabled
        0x1266,  # MOVI R1, 0x66 (must wait)
        0x0100,  # HALT
    ]

    for address, instruction in enumerate(waitpin_program):
        await spi_frame(
            dut,
            make_frame(cmd=0x01, addr=address, data=instruction)
        )

    await spi_frame(dut, make_frame(cmd=0x04, data=0x0001))
    await spi_frame(dut, make_frame(cmd=0x05))

    # P7 is low after reset and remains low during SPI loading.
    for _ in range(40):
        if int(core.state.value) == 2:
            break
        await ClockCycles(dut.clk, 1)

    assert int(core.state.value) == 2, "WAITPIN did not enter ST_WAIT."
    assert int(core.pc.value) == 0, "WAITPIN did not hold PC at its instruction."
    assert int(core.busy_o.value) == 1, "CPU stopped being busy during WAITPIN."
    assert int(core.done_o.value) == 0, "CPU completed while WAITPIN was unsatisfied."
    assert int(core.error_o.value) == 0, "WAITPIN unexpectedly raised an error."
    assert reg_value(dut, 1) == 0, "Instruction after WAITPIN executed prematurely."

    # Keep P7 low and confirm that the CPU remains stalled.
    await ClockCycles(dut.clk, 8)

    assert int(core.state.value) == 2, "CPU left ST_WAIT while P7 was still low."
    assert int(core.pc.value) == 0, "PC changed while WAITPIN was unsatisfied."
    assert int(core.busy_o.value) == 1, "CPU lost busy status during WAITPIN."
    assert int(core.done_o.value) == 0, "CPU completed while P7 was still low."
    assert reg_value(dut, 1) == 0, "Following instruction executed before P7 went high."

    # Raise P7 while keeping SPI chip-select inactive.
    dut.ui_in.value = 0x82

    for _ in range(40):
        if int(core.done_o.value) == 1:
            break
        await ClockCycles(dut.clk, 1)

    assert int(core.done_o.value) == 1, "CPU did not resume after P7 went high."
    assert int(core.busy_o.value) == 0, "CPU remained busy after WAITPIN program completion."
    assert int(core.error_o.value) == 0, "WAITPIN program raised an error."
    assert reg_value(dut, 1) == 0x66, "Instruction after WAITPIN did not execute after resumption."

    dut._log.info(
        "WAITPIN PC-HOLD/RESUME PASS: PC remained fixed until P7 became high."
    )
    dut._log.info(
        "WAIT STATE VERIFICATION PASS: WAITR and WAITPIN both held PC "
        "during stalls and resumed correctly."
    )


@cocotb.test()
async def test_major_call_address_boundaries(dut):
    """Verify CALL target and return-address memory boundaries."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    core = dut.user_project.u_core

    # Case 1: CALL target 256 is outside the 256-word instruction memory.
    await boot_program(dut, [
        0x4900,  # CALL 256: invalid target
        0x0100,  # Must never execute
    ])

    assert int(core.done_o.value) == 1, (
        "CPU did not terminate after an out-of-range CALL target."
    )
    assert int(core.busy_o.value) == 0
    assert int(core.error_o.value) == 1, (
        "Out-of-range CALL target was not rejected."
    )

    dut._log.info("CALL TARGET OVERFLOW PASS")

    # Case 2: CALL at address 255 saves return address 256.
    # It jumps to address 254, where RET must reject that return address.
    words = [0x0000] * 256
    words[0] = 0x40FF    # JMP 255: reach CALL without executing RET first
    words[254] = 0x0200  # RET: must reject return address 256
    words[255] = 0x48FE  # CALL 254

    await boot_program(dut, words)

    # The CALL is at address 255, so allow the preceding NOPs to execute.
    for _ in range(1000):
        if int(core.done_o.value) == 1:
            break
        await ClockCycles(dut.clk, 1)

    assert int(core.done_o.value) == 1, (
        "CPU did not terminate after an out-of-range return address."
    )
    assert int(core.busy_o.value) == 0
    assert int(core.error_o.value) == 1, (
        "RET accepted return address 256 outside instruction memory."
    )

    dut._log.info("CALL RETURN-ADDRESS OVERFLOW PASS")
    dut._log.info("CALL ADDRESS BOUNDARY CAMPAIGN PASSED")


@cocotb.test()
async def test_major_register_aliasing_and_dependency_chain(dut):
    """Verify ALU source/destination aliasing and consecutive dependencies."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    expected = [
        0x8001, 0x1234, 0xFFFF, 0x00F0,
        0x8001, 0x0003, 0xAAAA, 0x5555,
    ]

    words = []

    # Initialize all eight registers with distinct 16-bit values.
    for reg, value in enumerate(expected):
        words.append(0x1000 | (reg << 9) | (value & 0xFF))
        words.append(0x1100 | (reg << 9) | ((value >> 8) & 0xFF))

    # (destination, source-B, function)
    # Function 0..7: ADD, SUB, AND, OR, XOR, SHL1, SHR1, MOV.
    operations = [
        (1, 1, 0),  # ADD R1,R1: destination and both sources alias.
        (2, 2, 1),  # SUB R2,R2: result must be zero.
        (3, 3, 4),  # XOR R3,R3: result must be zero.
        (4, 5, 5),  # SHL1 R5 -> R4: destination differs from source.
        (5, 4, 6),  # SHR1 R4 -> R5: consume previous result.
        (6, 6, 7),  # MOV R6,R6: self-copy.
        (1, 2, 3),  # OR R1,R2: destination aliases operand A.
        (2, 1, 2),  # AND R2,R1: destination aliases operand A.
        (7, 2, 0),  # ADD R7,R2: destination differs from both sources.
        (7, 7, 0),  # ADD R7,R7: immediate read-after-write dependency.
        (0, 7, 7),  # MOV R0,R7: verify R0 in a dependent chain.
        (0, 0, 1),  # SUB R0,R0: same-register operation on R0.
    ]

    for rd, rs, fn in operations:
        a = expected[rd]
        b = expected[rs]

        if fn == 0:
            result = (a + b) & 0xFFFF
        elif fn == 1:
            result = (a - b) & 0xFFFF
        elif fn == 2:
            result = a & b
        elif fn == 3:
            result = a | b
        elif fn == 4:
            result = a ^ b
        elif fn == 5:
            result = (b << 1) & 0xFFFF
        elif fn == 6:
            result = b >> 1
        else:
            result = b

        words.append(0x2000 | (rd << 9) | (rs << 6) | (fn << 3))
        expected[rd] = result

    words.append(0x0100)  # HALT

    await boot_program(dut, words)

    core = dut.user_project.u_core

    assert int(core.done_o.value) == 1, (
        "Register aliasing program did not halt."
    )
    assert int(core.error_o.value) == 0, (
        "Register aliasing program raised an error."
    )

    actual = [reg_value(dut, i) for i in range(8)]

    assert actual == expected, (
        "Register aliasing/dependency mismatch.\n"
        f"Expected: {[hex(x) for x in expected]}\n"
        f"Actual:   {[hex(x) for x in actual]}"
    )

    dut._log.info(
        "REGISTER ALIASING PASS: same-register operands, destination "
        "overlap, all ALU source modes, and dependent instruction chain."
    )


@cocotb.test()
async def test_major_spi_shift_rx_msb_16(dut):
    """Verify 16-bit MSB-first SPI reception and CPU register writeback."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    expected = 0xA65C

    words = [
        0x12FF,  # MOVI R1, 255
        0xD210,  # CSRW R1, SH_DIV
        0x1228,  # MOVI R1, 0x28
        0x1341,  # MOVI R2, 0x41
        0xD230,  # Configure SH_PINS = 0x4128
        0x1400,  # MOVI R2, 0x00
        0xC5F8,  # SHIFT R2, RX, MSB first, 16 bits
        0x0100,  # HALT
    ]

    await boot_program(dut, words)

    # reset_dut() clears uio_in, so drive the first bit after boot.
    dut.uio_in.value = (expected >> 15) & 1

    project = dut.user_project
    core = project.u_core
    shift = project.u_shift

    # Confirm the serial engine actually entered its receive operation.
    assert int(shift.busy_o.value) == 1, (
        "SPI RX did not start, or completed unexpectedly early."
    )
    assert int(core.state.value) == 3, (
        "CPU did not enter ST_SHIFT."
    )

    # Observe SCLK rising edges. In SPI mode 0 these are the RX
    # sampling edges. Change the next input bit after each rising edge.
    sampled_edges = 0
    previous_sclk = int(shift.sclk_o.value)

    for _ in range(10000):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        current_sclk = int(shift.sclk_o.value)

        if previous_sclk == 0 and current_sclk == 1:
            sampled_edges += 1

            if sampled_edges < 16:
                next_bit_index = 15 - sampled_edges
                dut.uio_in.value = (expected >> next_bit_index) & 1

        previous_sclk = current_sclk

        if sampled_edges == 16 and int(shift.busy_o.value) == 0:
            break

    assert sampled_edges == 16, (
        f"Expected 16 SPI sampling edges, observed {sampled_edges}."
    )
    assert int(shift.busy_o.value) == 0, (
        "SPI RX did not complete."
    )
    assert int(shift.error_o.value) == 0, (
        "Shift engine reported an RX error."
    )

    # Allow the CPU to commit the received word and execute HALT.
    await ClockCycles(dut.clk, 20)

    assert int(core.done_o.value) == 1, (
        "CPU did not complete after SPI RX."
    )
    assert int(core.error_o.value) == 0, (
        "CPU reported an error after SPI RX."
    )
    assert reg_value(dut, 2) == expected, (
        f"RX data mismatch: expected 0x{expected:04X}, "
        f"received 0x{reg_value(dut, 2):04X}."
    )

    dut._log.info(
        "SPI RX TEST PASSED: received 0x%04X, "
        "sampled 16 rising edges, and committed R2 correctly."
        % expected
    )
