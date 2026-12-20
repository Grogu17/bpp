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
    """Verify out-of-range writes are rejected without corrupting memory."""

    dut._log.info("Starting out-of-range address test")

    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())

    await reset_dut(dut)

    valid_address = 0x2A
    original_data = 0xBEEF

    # First, write known data to a valid address.
    await spi_frame(
        dut,
        make_frame(cmd=0x01, addr=valid_address, data=original_data)
    )

    # Attempt a write outside the 256-word memory range.
    await spi_frame(
        dut,
        make_frame(cmd=0x01, addr=0x0100, data=0x1234)
    )

    # Read the rejection status.
    response = await spi_frame(dut, make_frame(cmd=0x00))
    status = response_status(response)

    assert ((status >> 1) & 1) == 1, (
        f"Expected REJECT=1 for address 0x0100, "
        f"received status 0x{status:02X}"
    )

    # Read back the original valid address.
    await spi_frame(
        dut,
        make_frame(cmd=0x03, addr=valid_address)
    )

    response = await spi_frame(dut, make_frame(cmd=0x00))
    received_data = response & 0xFFFF

    assert received_data == original_data, (
        f"Memory corruption: expected 0x{original_data:04X}, "
        f"received 0x{received_data:04X}"
    )

    dut._log.info("Out-of-range address test PASSED")   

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
    # 2. COMMIT the I/O program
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