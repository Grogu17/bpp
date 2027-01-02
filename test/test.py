# SPDX-FileCopyrightText: © 2024 Tiny Tapeout
# SPDX-License-Identifier: Apache-2.0

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge, Timer
from cocotb.handle import Force, Release


# ------------------------------------------------------------
# SPI host utilities
# ------------------------------------------------------------

async def reset_dut(dut):
    """Apply reset and initialise external pins."""

    dut.ena.value = 1
    dut.ui_in.value = 0b00000010  # CS_N high, SCK low
    dut.uio_in.value = 0
    dut.rst_n.value = 0

    await ClockCycles(dut.clk, 10)

    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 10)


def crc8(data):
    """CRC-8, polynomial 0x07, initial value 0."""

    crc = 0

    for bit_index in range(39, -1, -1):
        incoming = (data >> bit_index) & 1

        feedback = ((crc >> 7) & 1) ^ incoming
        crc = (crc << 1) & 0xFF

        if feedback:
            crc ^= 0x07

    return crc


def make_frame(cmd, addr=0, data=0, corrupt_crc=False):
    """Create a 48-bit loader frame."""

    payload = (
        ((cmd & 0xFF) << 32)
        | ((addr & 0xFFFF) << 16)
        | (data & 0xFFFF)
    )

    checksum = crc8(payload)

    if corrupt_crc:
        checksum ^= 0x01

    return (payload << 8) | checksum

def response_status(response):
    """Extract the 8-bit status field from the 24-bit SPI response."""
    return (response >> 16) & 0xFF


async def spi_frame(dut, frame):
    """
    Send one 48-bit SPI mode-0 frame.

    Returns the 24-bit response transmitted by the loader
    during this frame.

    The clock uses four system-clock cycles per half-period,
    giving SCK = clk/8 as specified by the interface.
    """

    response = 0

    # Ensure SCK is low and CS_N is high.
    dut.ui_in.value = 0b00000010
    await ClockCycles(dut.clk, 8)

    # Assert chip select.
    dut.ui_in.value = 0
    await ClockCycles(dut.clk, 8)

    for bit_index in range(47, -1, -1):

        mosi = (frame >> bit_index) & 1

        # Set MOSI while SCK is low.
        dut.ui_in.value = (mosi << 2)
        await ClockCycles(dut.clk, 4)

        # Rising SCK edge: sample MISO.
        dut.ui_in.value = (mosi << 2) | 0b00000001
        await ClockCycles(dut.clk, 4)

        if bit_index >= 24:
            response = (response << 1) | int(dut.uo_out.value[7])

        # Falling SCK edge.
        dut.ui_in.value = (mosi << 2)
        await ClockCycles(dut.clk, 4)

    # Release chip select.
    dut.ui_in.value = 0b00000010
    await ClockCycles(dut.clk, 10)

    return response


# ------------------------------------------------------------
# Existing smoke tests
# ------------------------------------------------------------

@cocotb.test()
async def test_reset_and_safe_pin_state(dut):
    """Verify reset and safe external pin states."""

    dut._log.info("Starting reset and safe-pin test")

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())

    await reset_dut(dut)

    assert int(dut.uio_oe.value) == 0
    assert int(dut.uio_out.value) == 0
    assert int(dut.uo_out.value) == 0

    dut._log.info("Reset and safe-pin test PASSED")


@cocotb.test()
async def test_external_reset_during_run_preserves_memory(dut):
    """Verify external reset during RUN, safe pins, and memory retention."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    await reset_dut(dut)

    address = 0x20
    original_data = 0xA55A

    # Load HALT at address zero and known data at a separate address.
    await spi_frame(dut, make_frame(0x01, addr=0x00, data=0x0100))
    await spi_frame(dut, make_frame(0x01, addr=address, data=original_data))
    await spi_frame(dut, make_frame(0x04, data=0x0001))
    await spi_frame(dut, make_frame(0x05))

    response = await spi_frame(dut, make_frame(0x00))
    status = response_status(response)
    assert (status >> 5) & 1 == 1, (
        f"Controller did not enter RUN before external reset: 0x{status:02X}"
    )

    # Assert the actual external reset while the controller is in RUN.
    dut.ui_in.value = 0x02  # Keep SPI CS_N high.
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)

    assert int(dut.uio_oe.value) == 0, "UIO outputs not disabled during reset"
    assert int(dut.uio_out.value) == 0, "UIO output not at reset value"
    assert int(dut.uo_out.value) == 0, "UO output not at reset value"

    # Release reset and allow the synchronizer to release internal reset.
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 10)

    # External reset must return the controller to LOAD and invalidate
    # the program, while leaving instruction memory contents intact.
    response = await spi_frame(dut, make_frame(0x00))
    status = response_status(response)

    assert (status >> 5) & 1 == 0, (
        f"External reset did not return controller to LOAD: 0x{status:02X}"
    )
    assert (status >> 7) & 1 == 0, (
        f"External reset did not invalidate program: 0x{status:02X}"
    )

    await spi_frame(dut, make_frame(0x03, addr=address))
    response = await spi_frame(dut, make_frame(0x00))
    assert response & 0xFFFF == original_data, (
        f"External reset changed instruction memory: "
        f"expected 0x{original_data:04X}, got 0x{response & 0xFFFF:04X}"
    )

    # START must be rejected until a new COMMIT.
    await spi_frame(dut, make_frame(0x05))
    response = await spi_frame(dut, make_frame(0x00))
    status = response_status(response)

    assert (status >> 5) & 1 == 0, (
        "Execution restarted after external reset without COMMIT"
    )
    assert (status >> 1) & 1 == 1, (
        f"START was not rejected after external reset: 0x{status:02X}"
    )

    # Recommit and confirm that execution can start again.
    await spi_frame(dut, make_frame(0x04, data=0x0001))
    await spi_frame(dut, make_frame(0x05))
    response = await spi_frame(dut, make_frame(0x00))
    status = response_status(response)

    assert (status >> 7) & 1 == 1, "Program recommit failed after external reset"
    assert (status >> 5) & 1 == 1, "Execution did not restart after recommit"

    await spi_frame(dut, make_frame(0x06))
    dut._log.info(
        "EXTERNAL RESET DURING RUN PASS: returned to LOAD, "
        "program invalidated, memory retained, and recommit/restart succeeded"
    )


@cocotb.test()
async def test_loader_idle_state(dut):
    """Verify that the design remains idle without a loader command."""

    dut._log.info("Starting loader idle test")

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())

    await reset_dut(dut)

    await ClockCycles(dut.clk, 10)

    assert int(dut.uio_oe.value) == 0
    assert int(dut.uo_out.value) == 0

    dut._log.info("Loader idle test PASSED")


# ------------------------------------------------------------
# SPI loader tests
# ------------------------------------------------------------

@cocotb.test()
async def test_spi_write_and_readback(dut):
    """Write an instruction and read it back through SPI."""

    dut._log.info("Starting SPI write/readback test")

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())

    await reset_dut(dut)

    address = 0x2A
    expected_data = 0xA65C

    # Command 1: WRITE_IO
    write_frame = make_frame(
        cmd=0x01,
        addr=address,
        data=expected_data
    )

    await spi_frame(dut, write_frame)

    # Command 3: READ_IO
    read_frame = make_frame(
        cmd=0x03,
        addr=address,
        data=0
    )

    await spi_frame(dut, read_frame)

    # The read result is returned during the following frame.
    nop_frame = make_frame(cmd=0x00)

    response = await spi_frame(dut, nop_frame)

    received_data = response & 0xFFFF

    dut._log.info(
        f"Readback: expected=0x{expected_data:04X}, "
        f"received=0x{received_data:04X}"
    )

    assert received_data == expected_data, (
        f"Memory readback mismatch: "
        f"expected 0x{expected_data:04X}, "
        f"received 0x{received_data:04X}"
    )

    dut._log.info("SPI write/readback test PASSED")


@cocotb.test()
async def test_spi_invalid_crc(dut):
    """Verify that a frame with an invalid CRC is rejected."""

    dut._log.info("Starting invalid CRC test")

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())

    await reset_dut(dut)

    # Deliberately corrupt the CRC.
    bad_frame = make_frame(
        cmd=0x01,
        addr=0x10,
        data=0x1234,
        corrupt_crc=True
    )

    await spi_frame(dut, bad_frame)

    # The loader reports the previous frame's status
    # during the next frame.
    response = await spi_frame(dut, make_frame(cmd=0x00))

    frame_error = (response >> 16) & 0x01

    assert frame_error == 1, (
        f"Expected CRC/frame error flag, "
        f"received response 0x{response:06X}"
    )

    dut._log.info("Invalid CRC test PASSED")

@cocotb.test()
async def test_spi_unknown_command(dut):
    """Verify that an unsupported command is rejected."""

    dut._log.info("Starting unknown-command test")

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())

    await reset_dut(dut)

    # Command 0x08 is not defined in our loader protocol.
    invalid_frame = make_frame(
        cmd=0x08,
        addr=0,
        data=0
    )

    await spi_frame(dut, invalid_frame)

    # Status for the previous frame is returned during this NOP.
    response = await spi_frame(dut, make_frame(cmd=0x00))

    status = response_status(response)

    frame_error = status & 0x01
    rejected = (status >> 1) & 0x01

    dut._log.info(
        f"Unknown command response: status=0x{status:02X}"
    )

    assert rejected == 1, (
        f"Expected REJECT=1, received status 0x{status:02X}"
    )

    assert frame_error == 0, (
        f"Expected FRAME_ERR=0 for a valid-CRC frame, "
        f"received status 0x{status:02X}"
    )

    dut._log.info("Unknown-command test PASSED")

@cocotb.test()
async def test_spi_out_of_range_address(dut):
    """Verify SPI memory boundaries, rejection, and protection against address wraparound."""

    dut._log.info("Starting SPI memory-boundary campaign")

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())
    await reset_dut(dut)

    valid_words = {
        0x00: 0x1357,
        0x2A: 0xBEEF,
        0xFF: 0xB72D,
    }

    # Initialise three valid locations, including address zero and the
    # final valid address. Distinct values help expose address aliasing.
    for address, data in valid_words.items():
        await spi_frame(
            dut,
            make_frame(cmd=0x01, addr=address, data=data)
        )

    # Invalid writes must be rejected. In particular, 0x0100 must not
    # truncate to 0x00, and 0xFFFF must not wrap into valid memory.
    for invalid_address in (0x0100, 0xFFFF):
        await spi_frame(
            dut,
            make_frame(
                cmd=0x01,
                addr=invalid_address,
                data=0xA000 | (invalid_address & 0x0FFF)
            )
        )

        response = await spi_frame(dut, make_frame(cmd=0x00))
        status = response_status(response)

        assert ((status >> 1) & 1) == 1, (
            f"Expected REJECT=1 for write address 0x{invalid_address:04X}, "
            f"received status 0x{status:02X}"
        )

    # Invalid reads must also be rejected rather than silently reading
    # a truncated or wrapped address.
    for invalid_address in (0x0100, 0xFFFF):
        await spi_frame(
            dut,
            make_frame(cmd=0x03, addr=invalid_address)
        )

        response = await spi_frame(dut, make_frame(cmd=0x00))
        status = response_status(response)

        assert ((status >> 1) & 1) == 1, (
            f"Expected REJECT=1 for read address 0x{invalid_address:04X}, "
            f"received status 0x{status:02X}"
        )

    # Read back every valid location. This detects corruption caused by
    # invalid writes wrapping around to a valid 8-bit memory address.
    for address, expected_data in valid_words.items():
        await spi_frame(
            dut,
            make_frame(cmd=0x03, addr=address)
        )

        response = await spi_frame(dut, make_frame(cmd=0x00))
        received_data = response & 0xFFFF
        status = response_status(response)

        assert ((status >> 1) & 1) == 0, (
            f"Valid read at 0x{address:02X} was unexpectedly rejected; "
            f"status 0x{status:02X}"
        )
        assert received_data == expected_data, (
            f"Memory mismatch at 0x{address:02X}: "
            f"expected 0x{expected_data:04X}, "
            f"received 0x{received_data:04X}"
        )

    dut._log.info("SPI memory-boundary campaign PASSED")

@cocotb.test()
async def test_spi_write_cpu_rejected(dut):
    """Verify WRITE_CPU is rejected when CPU_PRESENT=0."""

    dut._log.info("Starting WRITE_CPU rejection test")

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())

    await reset_dut(dut)

    cpu_write_frame = make_frame(
        cmd=0x02,
        addr=0x10,
        data=0xCAFE
    )

    await spi_frame(dut, cpu_write_frame)

    response = await spi_frame(dut, make_frame(cmd=0x00))
    status = response_status(response)

    rejected = (status >> 1) & 1
    frame_error = status & 1

    assert rejected == 1, (
        f"Expected WRITE_CPU rejection, status=0x{status:02X}"
    )

    assert frame_error == 0, (
        f"Expected valid frame, status=0x{status:02X}"
    )

    dut._log.info("WRITE_CPU rejection test PASSED")

@cocotb.test()
async def test_commit_start_write_protection_stop(dut):
    """Verify COMMIT, START, write protection and STOP."""

    dut._log.info("Starting execution-control test")

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())

    await reset_dut(dut)

    # -------------------------------------------------
    # 1. START without COMMIT must be rejected
    # -------------------------------------------------

    await spi_frame(dut, make_frame(cmd=0x05))
    response = await spi_frame(dut, make_frame(cmd=0x00))

    status = response_status(response)

    assert (status >> 1) & 1 == 1, (
        f"START without COMMIT should be rejected. "
        f"Status=0x{status:02X}"
    )

    dut._log.info("START without COMMIT correctly rejected")

    # -------------------------------------------------
    # 2. Load a known HALT instruction before START.
    # The hard SRAM model is intentionally uninitialised,
    # so starting an empty program can propagate X values
    # into the status path in gate-level simulation.
    # -------------------------------------------------

    await spi_frame(dut, make_frame(cmd=0x01, addr=0x0000, data=0x0100))

    # -------------------------------------------------
    # 3. COMMIT the I/O program
    # -------------------------------------------------

    await spi_frame(
        dut,
        make_frame(cmd=0x04, data=0x0001)
    )

    response = await spi_frame(dut, make_frame(cmd=0x00))
    status = response_status(response)

    assert (status >> 7) & 1 == 1, (
        f"I/O program should be marked valid after COMMIT. "
        f"Status=0x{status:02X}"
    )

    dut._log.info("COMMIT successfully marked I/O program valid")

    # -------------------------------------------------
    # 3. START the committed program
    # -------------------------------------------------

    await spi_frame(dut, make_frame(cmd=0x05))

    response = await spi_frame(dut, make_frame(cmd=0x00))
    status = response_status(response)

    assert (status >> 5) & 1 == 1, (
        f"Execution mode should be active after START. "
        f"Status=0x{status:02X}"
    )

    dut._log.info("START successfully entered execution mode")

    # -------------------------------------------------
    # 4. WRITE_IO must be rejected during execution
    # -------------------------------------------------

    await spi_frame(
        dut,
        make_frame(cmd=0x01, addr=0x2A, data=0x1234)
    )

    response = await spi_frame(dut, make_frame(cmd=0x00))
    status = response_status(response)

    assert (status >> 1) & 1 == 1, (
        f"WRITE_IO during execution should be rejected. "
        f"Status=0x{status:02X}"
    )

    dut._log.info("WRITE_IO correctly rejected during execution")

    # -------------------------------------------------
    # 5. STOP should return to LOAD mode
    # -------------------------------------------------

    await spi_frame(dut, make_frame(cmd=0x06))

    response = await spi_frame(dut, make_frame(cmd=0x00))
    status = response_status(response)

    assert (status >> 5) & 1 == 0, (
        f"Execution mode should be inactive after STOP. "
        f"Status=0x{status:02X}"
    )

    assert (status >> 7) & 1 == 1, (
        f"Program validity should remain set after STOP. "
        f"Status=0x{status:02X}"
    )

    dut._log.info("STOP successfully returned the design to LOAD mode")
    dut._log.info("Execution-control test PASSED")

@cocotb.test()
async def test_instruction_fetch_exactly_once(dut):
    """Verify that each instruction is fetched and executed exactly once."""

    dut._log.info("Starting instruction fetch test")

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())

    await reset_dut(dut)

    # Program:
    # Address 0: MOVI R1, 0x11
    # Address 1: MOVI R2, 0x22
    # Address 2: HALT

    program = [
        (0x00, 0x1211),
        (0x01, 0x1422),
        (0x02, 0x0100),
    ]

    # Load the program into instruction memory.
    for address, instruction in program:
        frame = make_frame(
            cmd=0x01,
            addr=address,
            data=instruction
        )
        await spi_frame(dut, frame)

    # Commit the I/O program.
    await spi_frame(dut, make_frame(cmd=0x04, data=1))

    # Record every register-file write during execution.
    core = dut.user_project.u_core
    writes = []
    stop_monitor = False

    async def monitor_register_writes():
        while not stop_monitor:
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            if int(core.rf_we_o.value):
                writes.append((
                    int(core.rf_waddr_o.value),
                    int(core.rf_wdata_o.value)
                ))

    monitor_task = cocotb.start_soon(monitor_register_writes())

    # Start execution.
    await spi_frame(dut, make_frame(cmd=0x05))

    # Allow execution to finish and the final register write to settle.
    await ClockCycles(dut.clk, 10)

    stop_monitor = True
    await ClockCycles(dut.clk, 2)

    # Check register contents.
    registers = dut.user_project.u_regs.regs

    r1 = int(registers[1].value)
    r2 = int(registers[2].value)

    assert r1 == 0x0011, (
        f"R1 mismatch: expected 0x0011, received 0x{r1:04X}"
    )

    assert r2 == 0x0022, (
        f"R2 mismatch: expected 0x0022, received 0x{r2:04X}"
    )

    # Each MOVI must generate exactly one register write.
    expected_writes = [
        (1, 0x0011),
        (2, 0x0022),
    ]

    assert writes == expected_writes, (
        f"Instruction execution/write sequence incorrect.\n"
        f"Expected: {expected_writes}\n"
        f"Received: {writes}"
    )

    assert int(core.done_o.value) == 1, (
        "Processor did not finish after HALT."
    )

    assert int(core.error_o.value) == 0, (
        "Processor reported an error during valid program execution."
    )

    dut._log.info(f"Register writes observed: {writes}")
    dut._log.info("Instruction fetch test PASSED")

@cocotb.test()
async def test_halt_at_final_memory_address(dut):
    """Verify HALT at address 255 completes without an error."""

    dut._log.info("Starting final-address HALT test")

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())

    await reset_dut(dut)

    # Address 0: JMP 255
    # Address 255: HALT
    program = [
        (0x00, 0x40FF),
        (0xFF, 0x0100),
    ]

    for address, instruction in program:
        await spi_frame(
            dut,
            make_frame(
                cmd=0x01,
                addr=address,
                data=instruction
            )
        )

    # Commit and start.
    await spi_frame(dut, make_frame(cmd=0x04, data=1))
    await spi_frame(dut, make_frame(cmd=0x05))

    await ClockCycles(dut.clk, 20)

    core = dut.user_project.u_core

    done = int(core.done_o.value)
    busy = int(core.busy_o.value)
    error = int(core.error_o.value)

    dut._log.info(
        f"Final HALT result: done={done}, busy={busy}, error={error}"
    )

    assert done == 1, "HALT did not complete execution."
    assert busy == 0, "Core is still busy after HALT."
    assert error == 0, "HALT at address 255 incorrectly raised an error."

    dut._log.info("Final-address HALT test PASSED")

@cocotb.test()
async def test_illegal_pin_does_not_write(dut):
    """Illegal PIN port must stop execution without writing pins."""

    dut._log.info("Starting illegal PIN instruction test")

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())

    await reset_dut(dut)

    # Address 0: PIN instruction using reserved port 3.
    # Address 1: HALT (must never execute).
    program = [
        (0x00, 0x6300),
        (0x01, 0x0100),
    ]

    for address, instruction in program:
        await spi_frame(
            dut,
            make_frame(cmd=0x01, addr=address, data=instruction)
        )

    await spi_frame(dut, make_frame(cmd=0x04, data=1))
    await spi_frame(dut, make_frame(cmd=0x05))

    core = dut.user_project.u_core
    pin_write_seen = False

    # Observe the core throughout execution.
    for _ in range(30):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if int(core.pin_wr_valid_o.value):
            pin_write_seen = True

        if int(core.done_o.value):
            break

    error = int(core.error_o.value)
    done = int(core.done_o.value)
    busy = int(core.busy_o.value)

    dut._log.info(
        f"Illegal PIN result: done={done}, busy={busy}, "
        f"error={error}, pin_write_seen={pin_write_seen}"
    )

    assert error == 1, "Illegal PIN instruction did not raise an error."
    assert done == 1, "Core did not stop after illegal PIN instruction."
    assert busy == 0, "Core remained busy after illegal PIN instruction."
    assert not pin_write_seen, "Illegal PIN instruction generated a pin write."

    dut._log.info("Illegal PIN instruction test PASSED")

@cocotb.test()
async def test_shift_error_does_not_commit_data(dut):
    """Failed SHIFT must not overwrite its destination register."""

    dut._log.info("Starting SHIFT error-handling test")

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())

    await reset_dut(dut)

    # Program:
    # Address 0: MOVI R1, 0x5A
    # Address 1: SHIFT R1 (valid instruction)
    # Address 2: HALT (must never execute)

    program = [
        (0x00, 0x125A),
        (0x01, 0xC200),
        (0x02, 0x0100),
    ]

    for address, instruction in program:
        await spi_frame(
            dut,
            make_frame(cmd=0x01, addr=address, data=instruction)
        )

    await spi_frame(dut, make_frame(cmd=0x04, data=1))

    core = dut.user_project.u_core
    shift_tick = dut.user_project.tick

    # Freeze the shift engine timing before execution.
    shift_tick.value = Force(0)

    # Start execution.
    await spi_frame(dut, make_frame(cmd=0x05))

    # Wait until the core enters ST_SHIFT (state == 3).
    shift_started = False

    for _ in range(100):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if int(core.state.value) == 3:
            shift_started = True
            break

    assert shift_started, "Core never entered ST_SHIFT."

    # Inject a completed shift with an error.
    dut.user_project.sh_done.value = Force(1)
    dut.user_project.sh_busy.value = Force(0)
    dut.user_project.sh_error.value = Force(1)

    await RisingEdge(dut.clk)
    await Timer(1, unit="ns")

    # Release the forced signals.
    dut.user_project.sh_done.value = Release()
    dut.user_project.sh_busy.value = Release()
    dut.user_project.sh_error.value = Release()
    shift_tick.value = Release()

    # Allow the CSR to capture the sticky event.
    await ClockCycles(dut.clk, 3)

    # Verify core termination.
    assert int(core.done_o.value) == 1, (
        "Core did not terminate after SHIFT failure."
    )

    assert int(core.busy_o.value) == 0, (
        "Core remained busy after SHIFT failure."
    )

    assert int(core.error_o.value) == 1, (
        "Core did not report the SHIFT failure."
    )

    assert int(core.ev_illegal_o.value) == 0, (
        "SHIFT failure was incorrectly classified as an illegal instruction."
    )

    # R1 must retain the value written by MOVI.
    r1 = int(dut.user_project.u_regs.regs[1].value)

    assert r1 == 0x005A, (
        f"Failed SHIFT corrupted R1: expected 0x005A, got 0x{r1:04X}"
    )

    # CSR STATUS.SHIFT_ERR is sticky bit 3.
    sticky = int(dut.user_project.u_csr.sticky.value)

    assert sticky & 0x08, (
        f"CSR SHIFT_ERR was not recorded. Sticky=0x{sticky:02X}"
    )

    dut._log.info(
        f"SHIFT failure verified: R1=0x{r1:04X}, "
        f"sticky=0x{sticky:02X}"
    )

    dut._log.info("SHIFT error-handling test PASSED")

@cocotb.test()
async def test_csr_event_priority_over_clear(dut):
    """A simultaneous hardware event and software clear must set the sticky bit."""

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())
    await reset_dut(dut)

    csr = dut.user_project.u_csr

    event_inputs = [
        csr.ev_timeout_i,
        csr.ev_conflict_i,
        csr.ev_illegal_i,
        csr.ev_shift_err_i,
    ]

    dut._log.info("Starting CSR event-priority test")

    # Initialize all event inputs inactive.
    for event in event_inputs:
        event.value = Force(0)

    csr.csr_we_i.value = Force(0)
    csr.csr_addr_i.value = Force(0)
    csr.csr_wdata_i.value = Force(0)

    await RisingEdge(dut.clk)
    await Timer(1, unit="ns")

    for bit in range(4):
        mask = 1 << bit

        # Assert one hardware event while software clears the same bit.
        for event in event_inputs:
            event.value = Force(0)

        event_inputs[bit].value = Force(1)

        csr.csr_we_i.value = Force(1)
        csr.csr_addr_i.value = Force(0x08)  # STATUS_CLR
        csr.csr_wdata_i.value = Force(mask)

        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        sticky = int(csr.sticky.value)

        assert sticky & mask, (
            f"Event bit {bit} was lost during simultaneous clear. "
            f"Sticky register = 0x{sticky:X}"
        )

        dut._log.info(
            f"Event bit {bit}: simultaneous clear correctly lost; "
            f"sticky=0x{sticky:X}"
        )

        # Now clear the flag without a simultaneous hardware event.
        event_inputs[bit].value = Force(0)

        csr.csr_we_i.value = Force(1)
        csr.csr_addr_i.value = Force(0x08)
        csr.csr_wdata_i.value = Force(mask)

        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        sticky = int(csr.sticky.value)

        assert not (sticky & mask), (
            f"Software could not clear event bit {bit}. "
            f"Sticky register = 0x{sticky:X}"
        )

        dut._log.info(
            f"Event bit {bit}: normal software clear passed; "
            f"sticky=0x{sticky:X}"
        )

    # Release all forced signals.
    for event in event_inputs:
        event.value = Release()

    csr.csr_we_i.value = Release()
    csr.csr_addr_i.value = Release()
    csr.csr_wdata_i.value = Release()

    dut._log.info("CSR event-priority test PASSED")

# ------------------------------------------------------------
# Timer counter verification
# ------------------------------------------------------------

@cocotb.test()
async def test_timer_counter_behaviour(dut):
    """Verify timer counting, priority, timeout and periodic operation."""

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())
    await reset_dut(dut)

    timer = dut.user_project.u_timer

    # Directly control the timer inputs to isolate the timer.
    inputs = {
        "enable_i": timer.enable_i,
        "clear_i": timer.clear_i,
        "load_i": timer.load_i,
        "load_value_i": timer.load_value_i,
        "compare_value_i": timer.compare_value_i,
        "periodic_i": timer.periodic_i,
        "timeout_clr_i": timer.timeout_clr_i,
    }

    def drive(**values):
        for name, value in values.items():
            inputs[name].value = Force(value)

    async def tick():
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

    drive(
        enable_i=0,
        clear_i=0,
        load_i=0,
        load_value_i=0,
        compare_value_i=0xFFFF,
        periodic_i=0,
        timeout_clr_i=0,
    )

    await tick()

    assert int(timer.count_o.value) == 0
    assert int(timer.match_o.value) == 0
    assert int(timer.timeout_o.value) == 0

    # 1. Basic counting.
    drive(enable_i=1)
    await tick()
    assert int(timer.count_o.value) == 1

    await tick()
    assert int(timer.count_o.value) == 2

    # 2. Load must take priority over counting.
    drive(load_i=1, load_value_i=0x1234)
    await tick()
    assert int(timer.count_o.value) == 0x1234

    drive(load_i=0)
    await tick()
    assert int(timer.count_o.value) == 0x1235

    # 3. Clear must take priority over both load and counting.
    drive(clear_i=1, load_i=1, load_value_i=0x0055)
    await tick()
    assert int(timer.count_o.value) == 0

    drive(clear_i=0, load_i=0, enable_i=0)

    # 4. One-shot comparison and timeout.
    drive(
        compare_value_i=2,
        load_i=1,
        load_value_i=2,
    )
    await tick()
    assert int(timer.count_o.value) == 2
    assert int(timer.match_o.value) == 0

    drive(load_i=0, enable_i=1)
    await tick()

    assert int(timer.match_o.value) == 1
    assert int(timer.timeout_o.value) == 1
    assert int(timer.count_o.value) == 3

    # Match is a pulse; timeout remains sticky.
    await tick()

    assert int(timer.match_o.value) == 0
    assert int(timer.timeout_o.value) == 1
    assert int(timer.count_o.value) == 4

    # 5. Clear sticky timeout.
    drive(enable_i=0, timeout_clr_i=1)
    await tick()

    assert int(timer.timeout_o.value) == 0

    drive(timeout_clr_i=0)

    # 6. Periodic mode: match resets counter to zero.
    drive(
        compare_value_i=2,
        load_i=1,
        load_value_i=2,
        periodic_i=1,
    )
    await tick()

    assert int(timer.count_o.value) == 2

    drive(load_i=0, enable_i=1)
    await tick()

    assert int(timer.match_o.value) == 1
    assert int(timer.count_o.value) == 0
    assert int(timer.timeout_o.value) == 1

    await tick()
    assert int(timer.count_o.value) == 1
    assert int(timer.match_o.value) == 0

    await tick()
    assert int(timer.count_o.value) == 2

    await tick()
    assert int(timer.match_o.value) == 1
    assert int(timer.count_o.value) == 0

    # 7. A new match must win over simultaneous timeout clear.
    drive(
        enable_i=0,
        periodic_i=0,
        timeout_clr_i=1,
        compare_value_i=0x0010,
    )
    await tick()

    assert int(timer.timeout_o.value) == 0

    drive(
        timeout_clr_i=0,
        load_i=1,
        load_value_i=0x0010,
    )
    await tick()

    assert int(timer.count_o.value) == 0x0010

    drive(
        load_i=0,
        enable_i=1,
        timeout_clr_i=1,
    )
    await tick()

    assert int(timer.match_o.value) == 1
    assert int(timer.timeout_o.value) == 1
    assert int(timer.count_o.value) == 0x0011

    # Release forced signals.
    for signal in inputs.values():
        signal.value = Release()

    dut._log.info("Timer counter verification PASSED")


# ------------------------------------------------------------
# Programmable clock divider and delay verification
# ------------------------------------------------------------

@cocotb.test()
async def test_clock_divider_and_delay(dut):
    """Verify divider interval, restart, pulse width and delay timing."""

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())
    await reset_dut(dut)

    timing = dut.user_project.u_timing

    # Directly control timing module inputs.
    inputs = {
        "div_i": timing.div_i,
        "tick_restart_i": timing.tick_restart_i,
        "delay_start_i": timing.delay_start_i,
        "delay_cycles_i": timing.delay_cycles_i,
    }

    def drive(**values):
        for name, value in values.items():
            inputs[name].value = Force(value)

    async def tick():
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

    drive(
        div_i=2,
        tick_restart_i=1,
        delay_start_i=0,
        delay_cycles_i=0,
    )
    await tick()

    # --------------------------------------------------------
    # 1. Divider interval: div=2 means one tick every 3 clocks.
    # --------------------------------------------------------

    drive(tick_restart_i=0)

    await tick()
    assert int(timing.tick_o.value) == 0

    await tick()
    assert int(timing.tick_o.value) == 0

    await tick()
    assert int(timing.tick_o.value) == 1

    # Tick must be a one-cycle pulse.
    await tick()
    assert int(timing.tick_o.value) == 0

    # --------------------------------------------------------
    # 2. Restart must restart the divider counter.
    # --------------------------------------------------------

    drive(div_i=4, tick_restart_i=1)
    await tick()
    assert int(timing.tick_o.value) == 0

    drive(tick_restart_i=0)

    for _ in range(4):
        await tick()
        assert int(timing.tick_o.value) == 0

    await tick()
    assert int(timing.tick_o.value) == 1

    # --------------------------------------------------------
    # 3. Delay must remain busy for exactly N cycles.
    # --------------------------------------------------------

    drive(delay_start_i=1, delay_cycles_i=3)
    await tick()
    assert int(timing.delay_busy_o.value) == 1

    drive(delay_start_i=0)

    await tick()
    assert int(timing.delay_busy_o.value) == 1

    await tick()
    assert int(timing.delay_busy_o.value) == 1

    await tick()
    assert int(timing.delay_busy_o.value) == 0

    # --------------------------------------------------------
    # 4. Zero-cycle delay must not become busy.
    # --------------------------------------------------------

    drive(delay_start_i=1, delay_cycles_i=0)
    await tick()
    assert int(timing.delay_busy_o.value) == 0

    drive(delay_start_i=0)

    # --------------------------------------------------------
    # 5. A new delay request must reload an active delay.
    # --------------------------------------------------------

    drive(delay_start_i=1, delay_cycles_i=4)
    await tick()
    assert int(timing.delay_busy_o.value) == 1

    drive(delay_start_i=0)
    await tick()
    assert int(timing.delay_busy_o.value) == 1

    # Reload with a shorter two-cycle delay.
    drive(delay_start_i=1, delay_cycles_i=2)
    await tick()
    assert int(timing.delay_busy_o.value) == 1

    drive(delay_start_i=0)

    await tick()
    assert int(timing.delay_busy_o.value) == 1

    await tick()
    assert int(timing.delay_busy_o.value) == 0

    # Release all forced inputs.
    for signal in inputs.values():
        signal.value = Release()

    dut._log.info("Clock divider and delay verification PASSED")


@cocotb.test()
async def test_input_synchronizer_and_edge_pulses(dut):
    """Verify two-stage input synchronization and one-cycle edge pulses."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    await reset_dut(dut)

    sync = dut.user_project.u_input_sync
    bit_mask = 1 << 8  # UIO0 in {uio_in, ui_in}.

    def check(value, expected, label):
        actual = int(value)
        assert actual == expected, (
            f"{label}: expected {expected}, got {actual}"
        )

    check(int(sync.sync_meta.value) & bit_mask, 0, "Reset sync_meta")
    check(int(sync.in_sync_o.value) & bit_mask, 0, "Reset in_sync_o")
    check(int(sync.prev.value) & bit_mask, 0, "Reset prev")
    check(int(sync.rise_o.value) & bit_mask, 0, "Reset rise_o")
    check(int(sync.fall_o.value) & bit_mask, 0, "Reset fall_o")

    async def tick():
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

    # Rising transition.
    dut.uio_in.value = 0x01
    await tick()
    check(int(sync.sync_meta.value) & bit_mask, bit_mask, "Rising edge 1: sync_meta")
    check(int(sync.in_sync_o.value) & bit_mask, 0, "Rising edge 1: in_sync_o")
    check(int(sync.rise_o.value) & bit_mask, 0, "Rising edge 1: rise_o")

    await tick()
    check(int(sync.in_sync_o.value) & bit_mask, bit_mask, "Rising edge 2: in_sync_o")
    check(int(sync.rise_o.value) & bit_mask, bit_mask, "Rising edge 2: rise_o")
    check(int(sync.fall_o.value) & bit_mask, 0, "Rising edge 2: fall_o")

    await tick()
    check(int(sync.rise_o.value) & bit_mask, 0, "Rising edge 3: rise pulse ended")
    check(int(sync.in_sync_o.value) & bit_mask, bit_mask, "Rising edge 3: input remains high")

    # Falling transition.
    dut.uio_in.value = 0x00
    await tick()
    check(int(sync.sync_meta.value) & bit_mask, 0, "Falling edge 1: sync_meta")
    check(int(sync.in_sync_o.value) & bit_mask, bit_mask, "Falling edge 1: in_sync_o")
    check(int(sync.fall_o.value) & bit_mask, 0, "Falling edge 1: fall_o")

    await tick()
    check(int(sync.in_sync_o.value) & bit_mask, 0, "Falling edge 2: in_sync_o")
    check(int(sync.fall_o.value) & bit_mask, bit_mask, "Falling edge 2: fall_o")
    check(int(sync.rise_o.value) & bit_mask, 0, "Falling edge 2: rise_o")

    await tick()
    check(int(sync.fall_o.value) & bit_mask, 0, "Falling edge 3: fall pulse ended")
    check(int(sync.in_sync_o.value) & bit_mask, 0, "Falling edge 3: input remains low")

    dut._log.info("INPUT SYNCHRONIZER AND EDGE-PULSE TEST PASSED")


# ------------------------------------------------------------
# Pin mapping, ownership, latches and open-drain verification
# ------------------------------------------------------------

@cocotb.test()
async def test_pin_controller_behaviour(dut):
    """Verify pin mapping, ownership, output operations and OD safety."""

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())
    await reset_dut(dut)

    pin_map = dut.user_project.u_pin_map
    ownership = dut.user_project.u_ownership
    latches = dut.user_project.u_latches
    drive_ctrl = dut.user_project.u_pin_drive

    async def settle():
        await Timer(1, unit="ns")

    async def tick():
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

    # ========================================================
    # 1. PIN MAPPING
    # ========================================================

    map_inputs = {
        "sh_pins_i": pin_map.sh_pins_i,
        "in_sync_i": pin_map.in_sync_i,
        "out_lvl_i": pin_map.out_lvl_i,
        "dir_lat_i": pin_map.dir_lat_i,
        "rise_i": pin_map.rise_i,
        "fall_i": pin_map.fall_i,
        "shift_active_i": pin_map.shift_active_i,
        "sclk_active_i": pin_map.sclk_active_i,
        "dout_active_i": pin_map.dout_active_i,
        "sclk_val_i": pin_map.sclk_val_i,
        "dout_val_i": pin_map.dout_val_i,
        "rd_idx_i": pin_map.rd_idx_i,
    }

    def drive_map(**values):
        for name, value in values.items():
            map_inputs[name].value = Force(value)

    # SCLK=P8, DOUT=P16, DIN=P3.
    sh_pins = 8 | (16 << 5) | (3 << 10)

    drive_map(
        sh_pins_i=sh_pins,
        in_sync_i=(1 << 3),
        out_lvl_i=1,
        rise_i=(1 << 3),
        fall_i=0,
        shift_active_i=1,
        sclk_active_i=1,
        dout_active_i=1,
        sclk_val_i=1,
        dout_val_i=0,
        rd_idx_i=3,
    )

    await settle()

    assert int(pin_map.sh_din_o.value) == 1
    assert int(pin_map.sh_sclk_in_o.value) == 1
    assert int(pin_map.sh_drive_mask_o.value) == ((1 << 0) | (1 << 8))
    assert int(pin_map.sh_drive_val_o.value) == (1 << 0)
    assert int(pin_map.rd_level_o.value) == 1
    assert int(pin_map.rd_rise_o.value) == 1
    assert int(pin_map.cfg_err_o.value) == 0

    # Exercise every legal SCLK output pin, P8-P23.
    # P8-P15 use dedicated output-latch feedback.
    # P16-P23 use synchronized bidirectional input feedback.
    for sclk_pin in range(8, 24):
        sclk_bit = sclk_pin - 8
        sh_pins = sclk_pin | (16 << 5) | (3 << 10)

        drive_map(
            sh_pins_i=sh_pins,
            in_sync_i=(1 << sclk_bit),
            out_lvl_i=(1 << sclk_bit),
            shift_active_i=1,
            sclk_active_i=1,
            dout_active_i=0,
            sclk_val_i=1,
        )
        await settle()

        assert int(pin_map.sh_drive_mask_o.value) == (1 << sclk_bit), (
            f"SCLK P{sclk_pin}: incorrect SHIFT drive-mask mapping"
        )
        assert int(pin_map.sh_drive_val_o.value) == (1 << sclk_bit), (
            f"SCLK P{sclk_pin}: drive value did not map to the correct bit"
        )
        assert int(pin_map.sh_sclk_in_o.value) == 1, (
            f"SCLK P{sclk_pin}: HIGH feedback was not read correctly"
        )
        assert int(pin_map.cfg_err_o.value) == 0, (
            f"SCLK P{sclk_pin}: valid pin raised a configuration error"
        )

        # Verify the feedback path also recognizes LOW.
        drive_map(
            in_sync_i=0,
            out_lvl_i=0,
            sclk_val_i=0,
        )
        await settle()

        assert int(pin_map.sh_drive_val_o.value) == 0, (
            f"SCLK P{sclk_pin}: LOW drive value was not mapped correctly"
        )
        assert int(pin_map.sh_sclk_in_o.value) == 0, (
            f"SCLK P{sclk_pin}: LOW feedback was not read correctly"
        )

    # P24 and P31 are outside the supported SCLK pin range.
    for invalid_sclk_pin in (24, 31):
        drive_map(
            sh_pins_i=invalid_sclk_pin | (16 << 5) | (3 << 10),
            shift_active_i=1,
            sclk_active_i=1,
            dout_active_i=0,
        )
        await settle()

        assert int(pin_map.cfg_err_o.value) == 1, (
            f"Invalid SCLK P{invalid_sclk_pin} was not rejected"
        )

    # Restore the original P8 SCLK / P16 DOUT / P3 DIN mapping.
    drive_map(
        sh_pins_i=8 | (16 << 5) | (3 << 10),
        shift_active_i=1,
        sclk_active_i=1,
        dout_active_i=1,
        sclk_val_i=1,
        dout_val_i=0,
        rd_idx_i=3,
        in_sync_i=(1 << 3),
        out_lvl_i=1,
        rise_i=(1 << 3),
        fall_i=0,
    )
    await settle()

    # Reading output latch P8 maps to out_lvl[0].
    drive_map(rd_idx_i=8, out_lvl_i=1)
    await settle()
    assert int(pin_map.rd_level_o.value) == 1

    # Reading output latch P15 maps to out_lvl[7].
    drive_map(rd_idx_i=15, out_lvl_i=(1 << 7))
    await settle()
    assert int(pin_map.rd_level_o.value) == 1, (
        "P15 readback did not return out_lvl_i[7] when HIGH."
    )

    drive_map(out_lvl_i=0)
    await settle()
    assert int(pin_map.rd_level_o.value) == 0, (
        "P15 readback did not return out_lvl_i[7] when LOW."
    )

    # P16 configured as an input must be accepted as SHIFT DIN.
    # P16 maps to synchronized input bit 8 and direction bit 0.
    drive_map(
        sh_pins_i=8 | (16 << 5) | (16 << 10),
        in_sync_i=(1 << 8),
        dir_lat_i=0,
        shift_active_i=1,
        sclk_active_i=0,
        dout_active_i=0,
    )
    await settle()
    assert int(pin_map.sh_din_o.value) == 1, (
        "P16 configured as input was not accepted as SHIFT DIN."
    )
    assert int(pin_map.cfg_err_o.value) == 0, (
        "P16 configured as input incorrectly raised a configuration error."
    )

    # The same P16 configured as an output must be rejected as SHIFT DIN.
    drive_map(dir_lat_i=1)
    await settle()
    assert int(pin_map.cfg_err_o.value) == 1, (
        "P16 configured as output was incorrectly accepted as SHIFT DIN."
    )

    # P24 is invalid for a shift input.
    drive_map(
        sh_pins_i=8 | (16 << 5) | (24 << 10),
        dir_lat_i=0,
        shift_active_i=1,
    )
    await settle()
    assert int(pin_map.cfg_err_o.value) == 1

    # SCLK and DOUT cannot claim the same physical pin.
    drive_map(
        sh_pins_i=8 | (8 << 5) | (3 << 10),
        shift_active_i=0,
        sclk_active_i=1,
        dout_active_i=1,
    )
    await settle()
    assert int(pin_map.cfg_err_o.value) == 1

    for signal in map_inputs.values():
        signal.value = Release()

    # ========================================================
    # 2. PIN OWNERSHIP
    # ========================================================

    own_inputs = {
        "touch_mask_i": ownership.touch_mask_i,
        "sh_claim_i": ownership.sh_claim_i,
        "cpu_claim_i": ownership.cpu_claim_i,
    }

    own_inputs["touch_mask_i"].value = Force(
        (1 << 0) | (1 << 7) | (1 << 8) | (1 << 9)
    )
    own_inputs["sh_claim_i"].value = Force(1 << 8)
    own_inputs["cpu_claim_i"].value = Force(1 << 9)

    await settle()

    # P7 is available; P8 belongs to shift, P9 belongs to CPU.
    assert int(ownership.grant_mask_o.value) == ((1 << 0) | (1 << 7))
    assert int(ownership.conflict_o.value) == 1

    # Unclaimed P0 and P1 should both be granted.
    own_inputs["touch_mask_i"].value = Force(0x0003)
    own_inputs["sh_claim_i"].value = Force(0)
    own_inputs["cpu_claim_i"].value = Force(0)

    await settle()

    assert int(ownership.grant_mask_o.value) == 0x0003
    assert int(ownership.conflict_o.value) == 0

    for signal in own_inputs.values():
        signal.value = Release()

    # ========================================================
    # 3. OUTPUT LATCH OPERATIONS
    # ========================================================

    latch_inputs = {
        "wr_valid_i": latches.wr_valid_i,
        "wr_port_i": latches.wr_port_i,
        "wr_op_i": latches.wr_op_i,
        "wr_data_i": latches.wr_data_i,
        "grant_mask_i": latches.grant_mask_i,
    }

    def drive_latch(**values):
        for name, value in values.items():
            latch_inputs[name].value = Force(value)

    # Grant all pins for isolated latch testing.
    drive_latch(
        wr_valid_i=0,
        wr_port_i=0,
        wr_op_i=0,
        wr_data_i=0,
        grant_mask_i=0xFFFF,
    )
    await tick()

    # SET: 00000000 | 00000101 = 00000101.
    drive_latch(wr_valid_i=1, wr_op_i=0, wr_data_i=0x05)
    await tick()
    assert int(latches.uo_lat_o.value) == 0x05

    # CLR: clear bit 0.
    drive_latch(wr_op_i=1, wr_data_i=0x01)
    await tick()
    assert int(latches.uo_lat_o.value) == 0x04

    # TOGGLE: toggle bits 2 and 1.
    drive_latch(wr_op_i=2, wr_data_i=0x06)
    await tick()
    assert int(latches.uo_lat_o.value) == 0x02

    # WRITE: replace the complete latch value.
    drive_latch(wr_op_i=3, wr_data_i=0xA5)
    await tick()
    assert int(latches.uo_lat_o.value) == 0xA5

    # Direction register uses port 2.
    drive_latch(wr_port_i=2, wr_op_i=3, wr_data_i=0x0F)
    await tick()
    assert int(latches.dir_lat_o.value) == 0x0F

    # Invalid port 3 must not change any latch.
    drive_latch(wr_port_i=3, wr_op_i=3, wr_data_i=0xFF)
    await tick()
    assert int(latches.uo_lat_o.value) == 0xA5
    assert int(latches.dir_lat_o.value) == 0x0F

    for signal in latch_inputs.values():
        signal.value = Release()

    # ========================================================
    # 4. OPEN-DRAIN ELECTRICAL SAFETY
    # ========================================================

    drive_inputs = {
        "uo_lat_i": drive_ctrl.uo_lat_i,
        "uio_lat_i": drive_ctrl.uio_lat_i,
        "dir_lat_i": drive_ctrl.dir_lat_i,
        "od_mask_i": drive_ctrl.od_mask_i,
        "sh_drive_mask_i": drive_ctrl.sh_drive_mask_i,
        "sh_drive_val_i": drive_ctrl.sh_drive_val_i,
    }

    def drive_pin_output(**values):
        for name, value in values.items():
            drive_inputs[name].value = Force(value)

    # All UIO pins are outputs and open-drain.
    # Logical HIGH must release every pin.
    drive_pin_output(
        uo_lat_i=0xA5,
        uio_lat_i=0xFF,
        dir_lat_i=0xFF,
        od_mask_i=0xFF,
        sh_drive_mask_i=0,
        sh_drive_val_i=0,
    )

    await settle()

    assert int(drive_ctrl.uo_out_o.value) == 0xA5
    assert int(drive_ctrl.uio_out_o.value) == 0x00
    assert int(drive_ctrl.uio_oe_o.value) == 0x00

    # Logical LOW must actively pull the open-drain pins LOW.
    drive_pin_output(uio_lat_i=0x00)
    await settle()

    assert int(drive_ctrl.uio_out_o.value) == 0x00
    assert int(drive_ctrl.uio_oe_o.value) == 0xFF

    # Mixed push-pull and open-drain behaviour.
    drive_pin_output(
        uio_lat_i=0xF0,
        dir_lat_i=0xFF,
        od_mask_i=0x0F,
    )
    await settle()

    assert int(drive_ctrl.uio_out_o.value) == 0xF0
    assert int(drive_ctrl.uio_oe_o.value) == 0xFF

    # ========================================================
    # 5. SHIFT DRIVE PRIORITY AND SOFTWARE-LATCH RESTORATION
    # ========================================================

    # Dedicated output UO0: SHIFT overrides the software latch.
    drive_pin_output(
        uo_lat_i=0x00, uio_lat_i=0x00, dir_lat_i=0x00,
        od_mask_i=0x00, sh_drive_mask_i=0x0001,
        sh_drive_val_i=0x0001,
    )
    await settle()
    assert int(drive_ctrl.uo_out_o.value) & 0x01

    drive_pin_output(sh_drive_val_i=0x0000)
    await settle()
    assert (int(drive_ctrl.uo_out_o.value) & 0x01) == 0

    drive_pin_output(sh_drive_mask_i=0x0000)
    await settle()
    assert (int(drive_ctrl.uo_out_o.value) & 0x01) == 0, (
        "UO0 software latch was not restored after SHIFT release"
    )

    # UIO0 push-pull: SHIFT must enable the driver even when the
    # software direction register configures UIO0 as an input.
    drive_pin_output(
        uio_lat_i=0x01, dir_lat_i=0x00, od_mask_i=0x00,
        sh_drive_mask_i=0x0100, sh_drive_val_i=0x0000,
    )
    await settle()
    assert (int(drive_ctrl.uio_out_o.value) & 0x01) == 0
    assert (int(drive_ctrl.uio_oe_o.value) & 0x01) == 1

    drive_pin_output(sh_drive_val_i=0x0100)
    await settle()
    assert (int(drive_ctrl.uio_out_o.value) & 0x01) == 1
    assert (int(drive_ctrl.uio_oe_o.value) & 0x01) == 1

    drive_pin_output(sh_drive_mask_i=0x0000)
    await settle()
    assert (int(drive_ctrl.uio_out_o.value) & 0x01) == 1
    assert (int(drive_ctrl.uio_oe_o.value) & 0x01) == 0, (
        "UIO0 output-enable remained asserted after SHIFT release"
    )

    # UIO0 open-drain: SHIFT LOW pulls down; SHIFT HIGH releases.
    # After release, the software LOW latch and output direction
    # must regain control.
    drive_pin_output(
        uio_lat_i=0x00, dir_lat_i=0x01, od_mask_i=0x01,
        sh_drive_mask_i=0x0100, sh_drive_val_i=0x0000,
    )
    await settle()
    assert (int(drive_ctrl.uio_out_o.value) & 0x01) == 0
    assert (int(drive_ctrl.uio_oe_o.value) & 0x01) == 1

    drive_pin_output(sh_drive_val_i=0x0100)
    await settle()
    assert (int(drive_ctrl.uio_out_o.value) & 0x01) == 0
    assert (int(drive_ctrl.uio_oe_o.value) & 0x01) == 0, (
        "Open-drain SHIFT HIGH did not release UIO0"
    )

    drive_pin_output(sh_drive_mask_i=0x0000)
    await settle()
    assert (int(drive_ctrl.uio_out_o.value) & 0x01) == 0
    assert (int(drive_ctrl.uio_oe_o.value) & 0x01) == 1, (
        "UIO0 did not resume software-controlled open-drain LOW"
    )

    dut._log.info(
        "SHIFT drive priority, open-drain behavior, and latch restoration PASSED"
    )

    for signal in drive_inputs.values():
        signal.value = Release()

    dut._log.info("Pin controller verification PASSED")

@cocotb.test()
async def test_alu_instruction_group(dut):
    """Verify all eight ALU operations and MOVI."""

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())

    await reset_dut(dut)

    program = [
        0x1212,  # MOVI R1, 0x12
        0x1403,  # MOVI R2, 0x03
        0x2280,  # ADD R1, R2
        0x2288,  # SUB R1, R2
        0x2290,  # AND R1, R2
        0x2298,  # OR R1, R2
        0x22A0,  # XOR R1, R2
        0x22A8,  # SHL1 R2
        0x22B0,  # SHR1 R2
        0x22B8,  # MOV R1, R2
        0x0100,  # HALT
    ]

    for address, instruction in enumerate(program):
        await spi_frame(
            dut,
            make_frame(cmd=0x01, addr=address, data=instruction)
        )

    await spi_frame(dut, make_frame(cmd=0x04, data=1))

    core = dut.user_project.u_core
    writes = []
    stop_monitor = False

    async def monitor():
        while not stop_monitor:
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            if int(core.rf_we_o.value):
                writes.append((
                    int(core.rf_waddr_o.value),
                    int(core.rf_wdata_o.value)
                ))

    monitor_task = cocotb.start_soon(monitor())

    await spi_frame(dut, make_frame(cmd=0x05))
    await ClockCycles(dut.clk, 50)

    stop_monitor = True
    await ClockCycles(dut.clk, 2)

    registers = dut.user_project.u_regs.regs

    assert int(registers[1].value) == 0x0003
    assert int(registers[2].value) == 0x0003

    expected_writes = [
    (1, 0x0012),  # MOVI R1, 0x12
    (2, 0x0003),  # MOVI R2, 0x03
    (1, 0x0015),  # ADD R1, R2
    (1, 0x0012),  # SUB R1, R2
    (1, 0x0002),  # AND R1, R2
    (1, 0x0003),  # OR R1, R2
    (1, 0x0000),  # XOR R1, R2
    (1, 0x0006),  # SHL1 R2 -> R1
    (1, 0x0001),  # SHR1 R2 -> R1
    (1, 0x0003),  # MOV R1, R2
]

    assert writes == expected_writes, (
        f"Incorrect ALU write sequence.\n"
        f"Expected: {expected_writes}\n"
        f"Actual: {writes}"
    )

    assert int(core.done_o.value) == 1
    assert int(core.error_o.value) == 0

    dut._log.info(f"ALU writes verified: {writes}")
    dut._log.info("ALU instruction group PASSED")

@cocotb.test()
async def test_addi_signed_immediate(dut):
    """Verify ADDI with positive, negative and boundary immediates."""

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())

    await reset_dut(dut)

    program = [
        0x120A,  # MOVI R1, 10
        0x3205,  # ADDI R1, +5  -> 15
        0x32FD,  # ADDI R1, -3  -> 12
        0x32EC,  # ADDI R1, -20 -> -8 (0xFFF8)
        0x327F,  # ADDI R1, +127 -> 119
        0x3280,  # ADDI R1, -128 -> -9 (0xFFF7)
        0x0100,  # HALT
    ]

    for address, instruction in enumerate(program):
        await spi_frame(
            dut,
            make_frame(cmd=0x01, addr=address, data=instruction)
        )

    await spi_frame(dut, make_frame(cmd=0x04, data=1))

    core = dut.user_project.u_core
    writes = []
    stop_monitor = False

    async def monitor():
        while not stop_monitor:
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            if int(core.rf_we_o.value):
                writes.append((
                    int(core.rf_waddr_o.value),
                    int(core.rf_wdata_o.value)
                ))

    cocotb.start_soon(monitor())

    await spi_frame(dut, make_frame(cmd=0x05))
    await ClockCycles(dut.clk, 50)

    stop_monitor = True
    await ClockCycles(dut.clk, 2)

    expected_writes = [
        (1, 0x000A),
        (1, 0x000F),
        (1, 0x000C),
        (1, 0xFFF8),
        (1, 0x0077),
        (1, 0xFFF7),
    ]

    registers = dut.user_project.u_regs.regs

    assert writes == expected_writes, (
        f"Incorrect ADDI write sequence.\n"
        f"Expected: {expected_writes}\n"
        f"Actual: {writes}"
    )

    assert int(registers[1].value) == 0xFFF7
    assert int(core.done_o.value) == 1
    assert int(core.error_o.value) == 0

    dut._log.info(f"ADDI writes verified: {writes}")
    dut._log.info("ADDI signed immediate test PASSED")

@cocotb.test()
async def test_jmp_call_ret(dut):
    """Verify JMP, CALL and RET control flow."""

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())

    await reset_dut(dut)

    program = [
        0x1201,  # 0: MOVI R1, 1
        0x4004,  # 1: JMP 4
        0x1202,  # 2: SKIPPED, R1 must not become 2
        0x4106,  # 3: Unreachable
        0x1203,  # 4: MOVI R1, 3
        0x4808,  # 5: CALL 8
        0x3201,  # 6: ADDI R1, +1 (return here)
        0x400A,  # 7: JMP 10
        0x3205,  # 8: ADDI R1, +5 (subroutine)
        0x0200,  # 9: RET
        0x0100,  # 10: HALT
    ]

    for address, instruction in enumerate(program):
        await spi_frame(
            dut,
            make_frame(cmd=0x01, addr=address, data=instruction)
        )

    await spi_frame(dut, make_frame(cmd=0x04, data=1))

    core = dut.user_project.u_core

    await spi_frame(dut, make_frame(cmd=0x05))
    await ClockCycles(dut.clk, 100)

    registers = dut.user_project.u_regs.regs

    assert int(registers[1].value) == 9, (
        f"Expected R1=9, got {int(registers[1].value)}"
    )

    assert int(core.lr.value) == 6, (
        f"Expected LR=6, got {int(core.lr.value)}"
    )

    assert int(core.done_o.value) == 1
    assert int(core.error_o.value) == 0

    dut._log.info("JMP, CALL and RET test PASSED")

@cocotb.test()
async def test_conditional_branches(dut):
    """Verify BZ, BNZ and DJNZ, including taken and not-taken cases."""

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())

    await reset_dut(dut)

    program = [
        0x1200,  # 0: MOVI R1, 0

        0x5202,  # 1: BZ R1, +2 -> address 4
        0x1A11,  # 2: SKIPPED
        0x1A22,  # 3: SKIPPED

        0x1401,  # 4: MOVI R2, 1
        0x5442,  # 5: BNZ R2, +2 -> address 8
        0x1A33,  # 6: SKIPPED
        0x1A44,  # 7: SKIPPED

        0x1400,  # 8: MOVI R2, 0
        0x5442,  # 9: BNZ R2, +2 -> NOT taken
        0x1604,  # 10: MOVI R3, 4

        0x5602,  # 11: BZ R3, +2 -> NOT taken
        0x3601,  # 12: ADDI R3, +1 -> R3 = 5

        0x1803,  # 13: MOVI R4, 3
        0x58BF,  # 14: DJNZ R4, -1 -> loop until zero

        0x0100,  # 15: HALT
    ]

    for address, instruction in enumerate(program):
        await spi_frame(
            dut,
            make_frame(cmd=0x01, addr=address, data=instruction)
        )

    await spi_frame(dut, make_frame(cmd=0x04, data=1))

    core = dut.user_project.u_core

    await spi_frame(dut, make_frame(cmd=0x05))
    await ClockCycles(dut.clk, 120)

    registers = dut.user_project.u_regs.regs

    assert int(registers[1].value) == 0
    assert int(registers[2].value) == 0
    assert int(registers[3].value) == 5
    assert int(registers[4].value) == 0

    # R5 must remain zero because all its writes were skipped.
    assert int(registers[5].value) == 0

    assert int(core.done_o.value) == 1
    assert int(core.error_o.value) == 0

    dut._log.info("BZ, BNZ and DJNZ verified")
    dut._log.info("Conditional branch test PASSED")


# ------------------------------------------------------------
# Malformed SPI frame tests
# ------------------------------------------------------------

async def spi_frame_with_length(dut, frame, bit_count):
    """Send a deliberately short or overlong SPI transaction."""

    response = 0

    dut.ui_in.value = 0b00000010
    await ClockCycles(dut.clk, 8)

    dut.ui_in.value = 0
    await ClockCycles(dut.clk, 8)

    for bit_index in range(bit_count):
        mosi = (frame >> (47 - bit_index)) & 1 if bit_index < 48 else 0

        dut.ui_in.value = (mosi << 2)
        await ClockCycles(dut.clk, 4)

        dut.ui_in.value = (mosi << 2) | 1
        await ClockCycles(dut.clk, 4)

        if bit_index < 24:
            response = (response << 1) | int(dut.uo_out.value[7])

        dut.ui_in.value = (mosi << 2)
        await ClockCycles(dut.clk, 4)

    dut.ui_in.value = 0b00000010
    await ClockCycles(dut.clk, 10)

    return response


async def check_malformed_write_is_rejected(dut, malformed_bit_count):
    """Verify malformed WRITE_IO frames cannot modify instruction memory."""

    address = 0x35
    original_data = 0x5AA5
    attempted_data = 0xC33C

    # Establish a known value using a valid write.
    await spi_frame(dut, make_frame(0x01, address, original_data))

    # Attempt to overwrite it using a malformed frame.
    malformed_write = make_frame(0x01, address, attempted_data)
    await spi_frame_with_length(dut, malformed_write, malformed_bit_count)

    # The next frame clocks out the previous frame's status.
    status_response = await spi_frame(dut, make_frame(0x00))
    frame_error = response_status(status_response) & 0x01

    assert frame_error == 1, (
        f"Expected frame error for {malformed_bit_count}-bit frame, "
        f"got status 0x{response_status(status_response):02X}"
    )

    # Read the address back; READ_IO data is returned in the following frame.
    await spi_frame(dut, make_frame(0x03, address, 0))
    read_response = await spi_frame(dut, make_frame(0x00))
    received_data = read_response & 0xFFFF

    assert received_data == original_data, (
        f"Malformed {malformed_bit_count}-bit frame changed memory: "
        f"expected 0x{original_data:04X}, got 0x{received_data:04X}"
    )


@cocotb.test()
async def test_spi_short_frame_rejected_without_write(dut):
    """A 40-bit frame must be rejected without modifying instruction memory."""

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())
    await reset_dut(dut)

    await check_malformed_write_is_rejected(dut, 40)


@cocotb.test()
async def test_spi_overlong_frame_rejected_without_write(dut):
    """A 49-bit frame must be rejected without modifying instruction memory."""

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())
    await reset_dut(dut)

    await check_malformed_write_is_rejected(dut, 49)


@cocotb.test()
async def test_spi_partial_frame_cs_abort_rejected_without_write(dut):
    """Deasserting CS after 20 bits must reject the partial WRITE."""

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())
    await reset_dut(dut)

    await check_malformed_write_is_rejected(dut, 20)


@cocotb.test()
async def test_spi_external_reset_during_partial_frame(dut):
    """External reset during capture must discard the partial SPI frame."""

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())
    await reset_dut(dut)

    address = 0x35
    original_data = 0x5AA5
    attempted_data = 0xC33C
    fresh_address = 0x36
    fresh_data = 0xA69C

    # Establish a known memory value before starting the partial frame.
    await spi_frame(dut, make_frame(0x01, address, original_data))

    # Assert CS and clock only the first 20 bits of a different WRITE.
    partial_frame = make_frame(0x01, address, attempted_data)
    dut.ui_in.value = 0b00000010
    await ClockCycles(dut.clk, 8)
    dut.ui_in.value = 0
    await ClockCycles(dut.clk, 8)

    for bit_index in range(47, 27, -1):
        mosi = (partial_frame >> bit_index) & 1

        dut.ui_in.value = mosi << 2
        await ClockCycles(dut.clk, 4)

        dut.ui_in.value = (mosi << 2) | 1
        await ClockCycles(dut.clk, 4)

        dut.ui_in.value = mosi << 2
        await ClockCycles(dut.clk, 4)

    # Keep CS asserted and SCK low while external reset is active.
    dut.ui_in.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)

    # Release reset but keep CS asserted while the reset synchronizer
    # and SPI input synchronizers settle.
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 10)

    # Now deassert CS. The abandoned transaction must not execute.
    dut.ui_in.value = 0b00000010
    await ClockCycles(dut.clk, 10)

    # The reset-cleared capture state should reject the empty post-reset
    # transaction rather than interpreting stale bits as a valid command.
    status_response = await spi_frame(dut, make_frame(0x00))
    status = response_status(status_response)
    assert status & 0x01, (
        f"Expected frame error after reset-aborted capture, got 0x{status:02X}"
    )

    # Confirm the partial WRITE did not overwrite the original memory word.
    await spi_frame(dut, make_frame(0x03, address, 0))
    read_response = await spi_frame(dut, make_frame(0x00))
    received_data = read_response & 0xFFFF
    assert received_data == original_data, (
        f"Partial WRITE survived reset: expected 0x{original_data:04X}, "
        f"got 0x{received_data:04X}"
    )

    # A fresh valid WRITE after reset must still work normally.
    await spi_frame(dut, make_frame(0x01, fresh_address, fresh_data))
    await spi_frame(dut, make_frame(0x03, fresh_address, 0))
    fresh_response = await spi_frame(dut, make_frame(0x00))
    fresh_received = fresh_response & 0xFFFF

    assert fresh_received == fresh_data, (
        f"Fresh post-reset WRITE/READ failed: expected 0x{fresh_data:04X}, "
        f"got 0x{fresh_received:04X}"
    )

    dut._log.info(
        "SPI RESET-DURING-CAPTURE PASS: partial frame discarded, "
        "memory preserved, and fresh transaction accepted"
    )


@cocotb.test()
async def test_reset_command_clears_program_validity(dut):
    """RESET must stop execution and invalidate the committed program."""

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())
    await reset_dut(dut)

    # Commit an I/O program.
    await spi_frame(dut, make_frame(cmd=0x04, data=0x0001))
    response = await spi_frame(dut, make_frame(cmd=0x00))
    status = response_status(response)

    assert (status >> 7) & 1 == 1, (
        f"Program should be valid after COMMIT: status=0x{status:02X}"
    )

    # Start execution.
    await spi_frame(dut, make_frame(cmd=0x05))
    response = await spi_frame(dut, make_frame(cmd=0x00))
    status = response_status(response)

    assert (status >> 5) & 1 == 1, (
        f"Execution should be active after START: status=0x{status:02X}"
    )

    # RESET while running.
    await spi_frame(dut, make_frame(cmd=0x07))
    response = await spi_frame(dut, make_frame(cmd=0x00))
    status = response_status(response)

    assert (status >> 5) & 1 == 0, (
        f"RESET should stop execution: status=0x{status:02X}"
    )

    assert (status >> 7) & 1 == 0, (
        f"RESET should invalidate the I/O program: status=0x{status:02X}"
    )

    # START must now be rejected because the program is no longer valid.
    await spi_frame(dut, make_frame(cmd=0x05))
    response = await spi_frame(dut, make_frame(cmd=0x00))
    status = response_status(response)

    assert (status >> 1) & 1 == 1, (
        f"START after RESET should be rejected: status=0x{status:02X}"
    )
    assert (status >> 5) & 1 == 0, (
        f"Execution must remain inactive: status=0x{status:02X}"
    )



@cocotb.test()
async def test_spi_complete_response_alignment(dut):
    """Verify all 24 response bits: status, rejection and read data."""

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())
    await reset_dut(dut)

    address = 0x21
    expected_data = 0xA65C

    # Write first, then commit so valid_io remains asserted.
    await spi_frame(dut, make_frame(0x01, address, expected_data))
    await spi_frame(dut, make_frame(0x04, data=0x0001))

    # Read the known value and check all 24 response bits.
    await spi_frame(dut, make_frame(0x03, address, 0))
    response = await spi_frame(dut, make_frame(0x00))

    expected_response = 0x800000 | expected_data
    assert response == expected_response, (
        f"Expected 0x{expected_response:06X}, received 0x{response:06X}"
    )

    # Unknown command sets the rejection bit; valid_io stays asserted.
    await spi_frame(dut, make_frame(0x08))
    response = await spi_frame(dut, make_frame(0x00))

    expected_response = 0x820000 | expected_data
    assert response == expected_response, (
        f"Expected 0x{expected_response:06X}, received 0x{response:06X}"
    )


@cocotb.test()
async def test_spi_last_valid_memory_address(dut):
    """Verify address 0xFF is accepted and returns the correct data."""

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())
    await reset_dut(dut)

    address = 0xFF
    expected_data = 0xB72D

    # Write to the final valid memory address.
    await spi_frame(dut, make_frame(0x01, address, expected_data))
    response = await spi_frame(dut, make_frame(0x00))
    status = response_status(response)

    assert ((status >> 1) & 1) == 0, (
        f"Valid write to 0xFF was rejected: status 0x{status:02X}"
    )
    assert (status & 1) == 0, (
        f"Frame error during valid write to 0xFF: status 0x{status:02X}"
    )

    # Read back the final valid memory address.
    await spi_frame(dut, make_frame(0x03, address, 0))
    response = await spi_frame(dut, make_frame(0x00))

    received_data = response & 0xFFFF
    status = response_status(response)

    assert ((status >> 1) & 1) == 0, (
        f"Valid read from 0xFF was rejected: status 0x{status:02X}"
    )
    assert (status & 1) == 0, (
        f"Frame error during valid read from 0xFF: status 0x{status:02X}"
    )
    assert received_data == expected_data, (
        f"Address 0xFF: expected 0x{expected_data:04X}, "
        f"received 0x{received_data:04X}"
    )

    dut._log.info("Last valid memory address test PASSED")


@cocotb.test()
async def test_spi_read_command_rejected_during_run(dut):
    """Verify READ_IO is rejected during RUN, while NOP and STOP work."""

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())
    await reset_dut(dut)

    # Make the I/O program valid and start execution.
    await spi_frame(dut, make_frame(0x04, data=0x0001))
    await spi_frame(dut, make_frame(0x05))

    # READ_IO must be rejected while execution is active.
    await spi_frame(dut, make_frame(0x03, 0x00, 0))
    response = await spi_frame(dut, make_frame(0x00))

    status = response_status(response)
    assert (status >> 5) & 1 == 1, (
        f"Expected exec_mode=1 during RUN, status=0x{status:02X}"
    )
    assert (status >> 1) & 1 == 1, (
        f"Expected command rejection during RUN, status=0x{status:02X}"
    )

    # STOP must be accepted and return the controller to LOAD.
    await spi_frame(dut, make_frame(0x06))
    response = await spi_frame(dut, make_frame(0x00))

    status = response_status(response)
    assert (status >> 5) & 1 == 0, (
        f"Expected exec_mode=0 after STOP, status=0x{status:02X}"
    )


@cocotb.test()
async def test_spi_reset_invalidates_program_while_in_load(dut):
    """RESET in LOAD must invalidate a previously committed program."""

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())
    await reset_dut(dut)

    # Commit a program and verify validity.
    await spi_frame(dut, make_frame(0x04, data=0x0001))
    response = await spi_frame(dut, make_frame(0x00))
    assert (response_status(response) >> 7) & 1 == 1

    # RESET while already in LOAD.
    await spi_frame(dut, make_frame(0x07))
    response = await spi_frame(dut, make_frame(0x00))

    status = response_status(response)
    assert (status >> 7) & 1 == 0, (
        f"RESET failed to clear program validity: status=0x{status:02X}"
    )
    assert (status >> 5) & 1 == 0, (
        f"Unexpected execution after RESET: status=0x{status:02X}"
    )

    # START must now be rejected because the program is invalid.
    await spi_frame(dut, make_frame(0x05))
    response = await spi_frame(dut, make_frame(0x00))

    status = response_status(response)
    assert (status >> 5) & 1 == 0
    assert (status >> 1) & 1 == 1, (
        f"START should be rejected after RESET: status=0x{status:02X}"
    )


@cocotb.test()
async def test_repeated_commit_start_stop_cycles(dut):
    """Stress repeated LOAD/RUN transitions through the SPI loader."""

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())
    await reset_dut(dut)

    for cycle in range(10):

        # COMMIT while in LOAD.
        await spi_frame(dut, make_frame(0x04, data=0x0001))
        response = await spi_frame(dut, make_frame(0x00))
        status = response_status(response)

        assert (status >> 7) & 1 == 1, (
            f"Cycle {cycle}: program validity lost after COMMIT, "
            f"status=0x{status:02X}"
        )
        assert (status >> 5) & 1 == 0, (
            f"Cycle {cycle}: unexpectedly in RUN after COMMIT, "
            f"status=0x{status:02X}"
        )

        # START and verify RUN.
        await spi_frame(dut, make_frame(0x05))
        response = await spi_frame(dut, make_frame(0x00))
        status = response_status(response)

        assert (status >> 5) & 1 == 1, (
            f"Cycle {cycle}: START did not enter RUN, "
            f"status=0x{status:02X}"
        )

        # STOP and verify return to LOAD.
        await spi_frame(dut, make_frame(0x06))
        response = await spi_frame(dut, make_frame(0x00))
        status = response_status(response)

        assert (status >> 5) & 1 == 0, (
            f"Cycle {cycle}: STOP did not return to LOAD, "
            f"status=0x{status:02X}"
        )

        assert (status >> 7) & 1 == 1, (
            f"Cycle {cycle}: program validity unexpectedly lost after STOP, "
            f"status=0x{status:02X}"
        )

    dut._log.info("Successfully completed 10 COMMIT/START/STOP cycles.")


@cocotb.test()
async def test_repeated_reset_during_run(dut):
    """Stress RESET during RUN and verify program invalidation."""

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())
    await reset_dut(dut)

    for cycle in range(10):

        # Commit a valid program.
        await spi_frame(dut, make_frame(0x04, data=0x0001))
        response = await spi_frame(dut, make_frame(0x00))
        status = response_status(response)

        assert (status >> 7) & 1 == 1, (
            f"Cycle {cycle}: COMMIT did not set program validity"
        )

        # Enter RUN.
        await spi_frame(dut, make_frame(0x05))
        response = await spi_frame(dut, make_frame(0x00))
        status = response_status(response)

        assert (status >> 5) & 1 == 1, (
            f"Cycle {cycle}: START did not enter RUN"
        )

        # RESET while running.
        await spi_frame(dut, make_frame(0x07))
        response = await spi_frame(dut, make_frame(0x00))
        status = response_status(response)

        assert (status >> 5) & 1 == 0, (
            f"Cycle {cycle}: RESET failed to stop execution, "
            f"status=0x{status:02X}"
        )
        assert (status >> 7) & 1 == 0, (
            f"Cycle {cycle}: RESET failed to clear program validity, "
            f"status=0x{status:02X}"
        )

        # START must be rejected until another COMMIT.
        await spi_frame(dut, make_frame(0x05))
        response = await spi_frame(dut, make_frame(0x00))
        status = response_status(response)

        assert (status >> 5) & 1 == 0, (
            f"Cycle {cycle}: execution restarted without COMMIT"
        )
        assert (status >> 1) & 1 == 1, (
            f"Cycle {cycle}: START was not rejected after RESET, "
            f"status=0x{status:02X}"
        )

    dut._log.info("Successfully completed 10 RESET-during-RUN cycles.")


@cocotb.test()
async def test_spi_loaded_program_executes_to_halt(dut):
    """Load HALT through SPI and verify actual I/O-engine execution."""

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())
    await reset_dut(dut)

    # Program: address 0 = HALT.
    await spi_frame(dut, make_frame(0x01, 0x0000, 0x0100))

    # Commit the loaded I/O program.
    await spi_frame(dut, make_frame(0x04, data=0x0001))

    response = await spi_frame(dut, make_frame(0x00))
    status = response_status(response)

    assert (status >> 7) & 1 == 1, (
        f"Program was not marked valid: status=0x{status:02X}"
    )

    # Start execution.
    await spi_frame(dut, make_frame(0x05))

    # Poll status through subsequent SPI NOP transactions.
    final_status = 0
    completed = False

    for _ in range(5):
        response = await spi_frame(dut, make_frame(0x00))
        final_status = response_status(response)

        if (final_status >> 3) & 1:
            completed = True
            break

    assert completed, (
        f"I/O engine did not complete HALT. "
        f"Last status=0x{final_status:02X}"
    )

    assert (final_status >> 4) & 1 == 0, (
        f"I/O engine remained busy after HALT: "
        f"status=0x{final_status:02X}"
    )

    assert (final_status >> 2) & 1 == 0, (
        f"I/O engine reported an execution error: "
        f"status=0x{final_status:02X}"
    )

    assert (final_status >> 5) & 1 == 1, (
        f"Controller unexpectedly left RUN: "
        f"status=0x{final_status:02X}"
    )

    dut._log.info("SPI-loaded HALT program executed successfully.")


@cocotb.test()
async def test_spi_loaded_program_drives_uo_output(dut):
    """Load a program through SPI and verify a physical output pin."""

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())
    await reset_dut(dut)

    # Program:
    # Address 0: SET uo_out[3].
    # Address 1: HALT.
    await spi_frame(dut, make_frame(0x01, 0x0000, 0x6008))
    await spi_frame(dut, make_frame(0x01, 0x0001, 0x0100))

    # Commit and verify program validity.
    await spi_frame(dut, make_frame(0x04, data=0x0001))
    response = await spi_frame(dut, make_frame(0x00))
    status = response_status(response)

    assert (status >> 7) & 1 == 1, (
        f"Program was not marked valid: status=0x{status:02X}"
    )

    # Start execution and poll for completion.
    await spi_frame(dut, make_frame(0x05))

    final_status = 0
    completed = False

    for _ in range(8):
        response = await spi_frame(dut, make_frame(0x00))
        final_status = response_status(response)
        if (final_status >> 3) & 1:
            completed = True
            break

    assert completed, (
        f"I/O engine did not complete output program: "
        f"status=0x{final_status:02X}"
    )
    assert (final_status >> 2) & 1 == 0, (
        f"I/O engine reported an error: status=0x{final_status:02X}"
    )
    assert int(dut.uo_out.value) & 0x08, (
        f"uo_out[3] was not driven HIGH: uo_out=0x{int(dut.uo_out.value):02X}"
    )

    dut._log.info("SPI-loaded program successfully drove uo_out[3] HIGH.")


@cocotb.test()
async def test_spi_loaded_p15_output_write(dut):
    """Verify integrated software control of dedicated output P15."""

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())
    await reset_dut(dut)

    # Drive P15 HIGH, read the conflict/status CSR into R2, then HALT.
    await spi_frame(dut, make_frame(0x01, 0x0000, 0x6080))
    await spi_frame(dut, make_frame(0x01, 0x0001, 0xE470))
    await spi_frame(dut, make_frame(0x01, 0x0002, 0x0100))
    await spi_frame(dut, make_frame(0x04, data=0x0001))

    response = await spi_frame(dut, make_frame(0x00))
    status = response_status(response)
    assert (status >> 7) & 1 == 1, (
        f"Program was not marked valid: status=0x{status:02X}"
    )

    await spi_frame(dut, make_frame(0x05))

    final_status = 0
    completed = False
    for _ in range(8):
        response = await spi_frame(dut, make_frame(0x00))
        final_status = response_status(response)
        if (final_status >> 3) & 1:
            completed = True
            break

    assert completed, (
        f"I/O engine did not complete: status=0x{final_status:02X}"
    )
    assert (final_status >> 2) & 1 == 0, (
        f"Unexpected I/O execution error: status=0x{final_status:02X}"
    )

    # P15's output latch must retain the programmed HIGH value.
    uo_latch = int(dut.user_project.uo_lat.value)
    assert (uo_latch & 0x80) != 0, (
        f"P15 output latch was not set HIGH: uo_lat=0x{uo_latch:02X}"
    )

    # No ownership conflict should be recorded for the now-available P15.
    sticky = int(dut.user_project.u_csr.sticky.value)
    assert (sticky & 0x02) == 0, (
        f"Unexpected pin ownership conflict: sticky=0x{sticky:02X}"
    )

    # Verify the conflict flag remains clear in CSR[7] readback.
    r2 = int(dut.user_project.u_regs.regs[2].value)
    assert (r2 & 0x02) == 0, (
        f"Unexpected CSR conflict readback: R2=0x{r2:04X}"
    )

    # After the SPI frame ends, P15 must return to its programmed output.
    assert (int(dut.uo_out.value) & 0x80) != 0, (
        f"P15 did not resume its programmed HIGH output: "
        f"uo_out=0x{int(dut.uo_out.value):02X}"
    )

    dut._log.info(
        "P15 OUTPUT PASS: latch retained HIGH, output restored, no conflict."
    )


@cocotb.test()
async def test_divider_restart_does_not_interrupt_active_delay(dut):
    """Verify divider restart does not alter an active DELAY."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    await reset_dut(dut)

    timing = dut.user_project.u_timing

    inputs = {
        "div_i": timing.div_i,
        "tick_restart_i": timing.tick_restart_i,
        "delay_start_i": timing.delay_start_i,
        "delay_cycles_i": timing.delay_cycles_i,
    }

    def drive(**values):
        for name, value in values.items():
            inputs[name].value = Force(value)

    async def tick():
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

    drive(
        div_i=100,
        tick_restart_i=0,
        delay_start_i=1,
        delay_cycles_i=4,
    )
    await tick()
    assert int(timing.delay_busy_o.value) == 1

    # Allow one DELAY cycle to elapse.
    drive(delay_start_i=0)
    await tick()
    assert int(timing.delay_busy_o.value) == 1

    # Restart the divider while DELAY is still active.
    drive(tick_restart_i=1)
    await tick()
    assert int(timing.tick_o.value) == 0
    assert int(timing.delay_busy_o.value) == 1, (
        "Divider restart incorrectly interrupted active DELAY"
    )

    # The DELAY must continue counting down normally.
    drive(tick_restart_i=0)

    await tick()
    assert int(timing.delay_busy_o.value) == 1, (
        "DELAY completed one cycle too early after divider restart"
    )

    await tick()
    assert int(timing.delay_busy_o.value) == 0, (
        "DELAY did not complete after its remaining cycles"
    )

    for signal in inputs.values():
        signal.value = Release()

    dut._log.info(
        "Divider restart during active DELAY verification PASSED"
    )


@cocotb.test()
async def test_write_after_commit_invalidates_program(dut):
    """A WRITE_IO after COMMIT must invalidate the committed program."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    await reset_dut(dut)

    # Write an instruction, then commit the I/O program.
    await spi_frame(dut, make_frame(cmd=0x01, addr=0x00, data=0x0100))
    await spi_frame(dut, make_frame(cmd=0x04, data=0x0001))

    response = await spi_frame(dut, make_frame(cmd=0x00))
    status = response_status(response)

    assert (status >> 7) & 1 == 1, (
        f"Program should be valid after COMMIT: status=0x{status:02X}"
    )

    # Modify instruction memory after COMMIT.
    await spi_frame(dut, make_frame(cmd=0x01, addr=0x00, data=0x0000))

    response = await spi_frame(dut, make_frame(cmd=0x00))
    status = response_status(response)

    assert (status >> 7) & 1 == 0, (
        f"WRITE_IO should invalidate the committed program: "
        f"status=0x{status:02X}"
    )

    # START must now be rejected.
    await spi_frame(dut, make_frame(cmd=0x05))

    response = await spi_frame(dut, make_frame(cmd=0x00))
    status = response_status(response)

    assert (status >> 1) & 1 == 1, (
        f"START should be rejected after program modification: "
        f"status=0x{status:02X}"
    )
    assert (status >> 5) & 1 == 0, (
        f"Execution must remain inactive after rejected START: "
        f"status=0x{status:02X}"
    )

    # A fresh COMMIT should restore program validity.
    await spi_frame(dut, make_frame(cmd=0x04, data=0x0001))

    response = await spi_frame(dut, make_frame(cmd=0x00))
    status = response_status(response)

    assert (status >> 7) & 1 == 1, (
        f"Fresh COMMIT should restore program validity: "
        f"status=0x{status:02X}"
    )

    dut._log.info("WRITE AFTER COMMIT INVALIDATION TEST PASSED")


@cocotb.test()
async def test_stop_during_pending_instruction_fetch(dut):
    """STOP must cancel a fetch whose instruction-memory response is stalled."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    await reset_dut(dut)

    # Two MOVI instructions create observable register-file side effects.
    program = [
        (0x00, 0x125A),  # MOVI R1, 0x5A
        (0x01, 0x14A5),  # MOVI R2, 0xA5
        (0x02, 0x0100),  # HALT
    ]
    for address, instruction in program:
        await spi_frame(dut, make_frame(cmd=0x01, addr=address, data=instruction))

    await spi_frame(dut, make_frame(cmd=0x04, data=0x0001))

    core = dut.user_project.u_core
    imem_rvalid = dut.user_project.imem_rvalid
    registers = dut.user_project.u_regs.regs

    # Withhold the instruction-memory response.
    imem_rvalid.value = Force(0)

    writes = []
    monitor_active = True

    async def monitor_register_writes():
        while monitor_active:
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")
            if int(core.rf_we_o.value):
                writes.append((
                    int(core.rf_waddr_o.value),
                    int(core.rf_wdata_o.value),
                ))

    cocotb.start_soon(monitor_register_writes())

    # START, then confirm that the first fetch remains pending.
    await spi_frame(dut, make_frame(cmd=0x05))
    await ClockCycles(dut.clk, 3)

    assert int(core.busy_o.value) == 1, "Core did not enter execution after START"
    assert int(core.state.value) == 0, "Core should remain in ST_FETCH"
    assert int(core.fetch_pending.value) == 1, "Instruction fetch was not left pending"
    assert int(core.imem_en_o.value) == 0, "Fetch request should be a one-cycle pulse"
    assert writes == [], f"Register side effect occurred before fetch response: {writes}"

    # STOP while the first instruction response is still withheld.
    await spi_frame(dut, make_frame(cmd=0x06))
    await ClockCycles(dut.clk, 12)

    assert int(core.busy_o.value) == 0, "STOP did not clear core busy"
    assert int(core.fetch_pending.value) == 0, "STOP did not cancel pending fetch state"
    assert int(core.imem_en_o.value) == 0, "STOP left instruction-memory enable asserted"
    assert writes == [], f"Instruction executed while STOP was aborting fetch: {writes}"

    # Releasing the response must not resurrect the cancelled fetch.
    imem_rvalid.value = Release()
    await ClockCycles(dut.clk, 12)

    monitor_active = False
    await ClockCycles(dut.clk, 2)

    assert writes == [], f"Cancelled instruction executed after response release: {writes}"
    assert int(registers[1].value) == 0, "R1 changed after STOP cancelled the pending fetch"
    assert int(registers[2].value) == 0, "R2 changed after STOP cancelled the pending fetch"
    assert int(core.busy_o.value) == 0, "Core restarted after pending-fetch STOP"

    response = await spi_frame(dut, make_frame(cmd=0x00))
    status = response_status(response)
    assert ((status >> 5) & 1) == 0, (
        f"Execution mode remained active after pending-fetch STOP: status=0x{status:02X}"
    )

    dut._log.info("STOP DURING PENDING INSTRUCTION FETCH TEST PASSED")


@cocotb.test()
async def test_loader_memory_integrity_across_run_stop_reset(dut):
    """Verify instruction memory protection, reload and RESET retention."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    await reset_dut(dut)

    address = 0x20
    original_data = 0xA5C3
    blocked_data = 0xC33C
    replacement_data = 0x5AA5

    async def write_memory(addr, data):
        await spi_frame(dut, make_frame(0x01, addr, data))

    async def read_memory(addr):
        await spi_frame(dut, make_frame(0x03, addr, 0))
        response = await spi_frame(dut, make_frame(0x00))
        status = response_status(response)

        assert (status & 0x03) == 0, (
            f"READ_IO failed at address 0x{addr:02X}: "
            f"status=0x{status:02X}"
        )
        return response & 0xFFFF

    # Establish known instruction-memory contents.
    await write_memory(0x00, 0x0100)  # HALT
    await write_memory(address, original_data)

    assert await read_memory(address) == original_data

    # Commit and start execution. HALT at address zero keeps the
    # program safe while the controller remains in RUN mode.
    await spi_frame(dut, make_frame(0x04, data=0x0001))
    await spi_frame(dut, make_frame(0x05))

    response = await spi_frame(dut, make_frame(0x00))
    status = response_status(response)

    assert (status >> 5) & 1 == 1, (
        f"Execution did not enter RUN: status=0x{status:02X}"
    )

    # Attempt to overwrite memory during RUN.
    await write_memory(address, blocked_data)
    response = await spi_frame(dut, make_frame(0x00))
    status = response_status(response)

    assert (status >> 1) & 1 == 1, (
        f"WRITE_IO during RUN was not rejected: status=0x{status:02X}"
    )
    assert (status >> 5) & 1 == 1, (
        f"Rejected write unexpectedly left RUN: status=0x{status:02X}"
    )

    # STOP and verify the blocked write did not alter memory.
    await spi_frame(dut, make_frame(0x06))
    response = await spi_frame(dut, make_frame(0x00))
    status = response_status(response)

    assert (status >> 5) & 1 == 0, (
        f"STOP failed to return to LOAD: status=0x{status:02X}"
    )

    received = await read_memory(address)
    assert received == original_data, (
        f"RUN write protection failed: expected 0x{original_data:04X}, "
        f"received 0x{received:04X}"
    )

    # A legitimate LOAD-mode write must replace the old contents.
    await write_memory(address, replacement_data)
    received = await read_memory(address)

    assert received == replacement_data, (
        f"LOAD-mode reload failed: expected 0x{replacement_data:04X}, "
        f"received 0x{received:04X}"
    )

    # RESET in LOAD must invalidate the program without erasing memory.
    await spi_frame(dut, make_frame(0x04, data=0x0001))
    await spi_frame(dut, make_frame(0x07))

    response = await spi_frame(dut, make_frame(0x00))
    status = response_status(response)

    assert (status >> 7) & 1 == 0, (
        f"RESET did not invalidate program: status=0x{status:02X}"
    )
    assert (status >> 5) & 1 == 0, (
        f"Execution unexpectedly active after RESET: status=0x{status:02X}"
    )

    received = await read_memory(address)
    assert received == replacement_data, (
        f"RESET unexpectedly erased or changed memory: "
        f"expected 0x{replacement_data:04X}, received 0x{received:04X}"
    )

    # Recommit and verify that execution can start again.
    await spi_frame(dut, make_frame(0x04, data=0x0001))
    await spi_frame(dut, make_frame(0x05))

    response = await spi_frame(dut, make_frame(0x00))
    status = response_status(response)

    assert (status >> 7) & 1 == 1, (
        f"Recommit failed after RESET: status=0x{status:02X}"
    )
    assert (status >> 5) & 1 == 1, (
        f"Execution failed to restart after recommit: status=0x{status:02X}"
    )

    await spi_frame(dut, make_frame(0x06))

    dut._log.info(
        "LOADER MEMORY INTEGRITY ACROSS RUN/STOP/RESET TEST PASSED"
    )
