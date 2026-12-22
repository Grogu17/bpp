# SPDX-License-Identifier: Apache-2.0
# Major integrated and randomized verification campaigns.

import random
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles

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
        (0x50C0, "Reserved branch condition"),
        (0x6300, "Invalid PIN port"),
        (0x8801, "Reserved IN encoding"),
        (0x2001, "Reserved ALU bits"),
    ]

    for instruction, label in illegal_programs:
        await boot_program(dut, [instruction, 0x0100])

        core = dut.user_project.u_core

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
        "Illegal-instruction campaign PASSED: "
        "five malformed instruction classes."
    )
