import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge, Timer
from cocotb.handle import Force, Release

from test import reset_dut, make_frame, spi_frame, response_status

async def load_and_start(dut, words, initial_uio=0):
    """Load an I/O program, set initial inputs, commit it, and start."""
    await reset_dut(dut)
    dut.uio_in.value = initial_uio

    for address, instruction in enumerate(words):
        await spi_frame(
            dut,
            make_frame(cmd=0x01, addr=address, data=instruction)
        )

    await spi_frame(dut, make_frame(cmd=0x04, data=0x0001))
    await spi_frame(dut, make_frame(cmd=0x05))


def reg_value(dut, index):
    return int(dut.user_project.u_regs.regs[index].value)


def core_done(dut):
    return int(dut.user_project.u_core.done_o.value)


def core_error(dut):
    return int(dut.user_project.u_core.error_o.value)


@cocotb.test()
async def test_spi_full_duplex_zero_rx(dut):
    """Run an integrated 8-bit SPI transfer with a low RX input."""

    cocotb.start_soon(
        Clock(dut.clk, 20, unit="ns").start()
    )

    # SH_PINS:
    # SCLK = P8, DOUT = P9, DIN = P16
    # P16 is uio_in[0], held low for this test.
    #
    # 0x4128 = 8 | (9 << 5) | (16 << 10)

    words = [
        0x1228,  # MOVI R1, low byte 0x28
        0x1341,  # MOVI R1, high byte 0x41 -> R1 = 0x4128
        0xD230,  # CSRW R1, SH_PINS
        0x1400,  # MOVI R2, low byte 0x00
        0x15A5,  # MOVI R2, high byte 0xA5 -> R2 = 0xA500
        0xC4B8,  # SHIFT R2, MSB first, width 8
        0x0100,  # HALT
    ]

    await load_and_start(dut, words)

    # Observe actual external SCLK and DOUT pins.
    previous = int(dut.uo_out.value)
    previous_sclk = previous & 1
    previous_dout = (previous >> 1) & 1

    sclk_transitions = 0
    dout_transitions = 0

    for _ in range(120):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        current = int(dut.uo_out.value)
        current_sclk = current & 1
        current_dout = (current >> 1) & 1

        if current_sclk != previous_sclk:
            sclk_transitions += 1

        if current_dout != previous_dout:
            dout_transitions += 1

        previous_sclk = current_sclk
        previous_dout = current_dout

    assert core_done(dut) == 1, "SPI program did not finish"
    assert core_error(dut) == 0, "SPI program reported an error"

    # The external input is held low, so all eight received bits are zero.
    assert reg_value(dut, 2) == 0x0000, (
        f"Unexpected SPI RX value: {reg_value(dut, 2):04X}"
    )

    assert sclk_transitions >= 15, (
        f"Expected 16 SPI clock transitions, observed {sclk_transitions}"
    )

    assert dout_transitions >= 4, (
        f"SPI DOUT did not show sufficient data activity: {dout_transitions}"
    )

    dut._log.info(
        "SPI PASS: SCLK transitions=%d, DOUT transitions=%d",
        sclk_transitions,
        dout_transitions,
    )


@cocotb.test()
async def test_spi_full_duplex_nonzero_rx(dut):
    """Verify reception of 0xA5 through an 8-bit SPI Mode 0 transfer."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    # SH_DIV = 7 gives an eight-clock half-period.
    # SCLK=P8, DOUT=P9, DIN=P16.
    # R2 transmits 0xA5 in the upper byte.
    words = [
        0x1207,  # MOVI R1, 0x07
        0xD210,  # CSRW R1, SH_DIV
        0x1228,  # MOVI R1, low byte 0x28
        0x1341,  # MOVI R1, high byte 0x41 -> SH_PINS=0x4128
        0xD230,  # CSRW R1, SH_PINS
        0x1400,  # MOVI R2, low byte 0x00
        0x15A5,  # MOVI R2, high byte 0xA5
        0xC4B8,  # SHIFT R2, MSB first, width 8
        0x0100,  # HALT
    ]

    # 0xA5 = 1 0 1 0 0 1 0 1 (MSB first).
    # Set the first bit before starting the I/O program.
    await load_and_start(dut, words, initial_uio=0x01)

    previous_sclk = int(dut.uo_out.value) & 1
    next_bit = 1
    falling_edges = 0

    for _ in range(400):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        current_sclk = int(dut.uo_out.value) & 1

        # In SPI Mode 0, update DIN on falling SCLK edges.
        if previous_sclk == 1 and current_sclk == 0:
            falling_edges += 1
            if next_bit < 8:
                bit_value = (0xA5 >> (7 - next_bit)) & 1
                dut.uio_in.value = bit_value
                next_bit += 1

        previous_sclk = current_sclk

        if core_done(dut):
            break

    assert core_done(dut) == 1, "SPI program did not finish"
    assert core_error(dut) == 0, "SPI program reported an error"

    received = reg_value(dut, 2)
    assert received == 0x00A5, (
        f"SPI RX mismatch: expected 0x00A5, received 0x{received:04X}"
    )

    assert falling_edges >= 7, (
        f"Expected at least 7 falling SCLK edges, observed {falling_edges}"
    )

    dut._log.info(
        "SPI NONZERO RX PASS: received=0x%04X, falling_edges=%d",
        received,
        falling_edges,
    )


@cocotb.test()
async def test_spi_full_duplex_lsb_first_rx(dut):
    """Verify non-zero 8-bit SPI reception, LSB first."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x1207,  # MOVI R1, 7
        0xD210,  # CSRW R1, SH_DIV
        0x1228,  # SH_PINS low byte
        0x1341,  # SH_PINS high byte -> 0x4128
        0xD230,  # CSRW R1, SH_PINS
        0x14A5,  # MOVI R2, 0x00A5
        0xC438,  # SHIFT R2, LSB first, width 8
        0x0100,  # HALT
    ]

    # First transmitted input bit is bit 0 of 0xA5.
    await load_and_start(dut, words, initial_uio=0x01)

    previous_sclk = int(dut.uo_out.value) & 1
    next_bit = 1
    falling_edges = 0

    for _ in range(400):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        current_sclk = int(dut.uo_out.value) & 1

        if previous_sclk == 1 and current_sclk == 0:
            falling_edges += 1

            if next_bit < 8:
                bit_value = (0xA5 >> next_bit) & 1
                dut.uio_in.value = bit_value
                next_bit += 1

        previous_sclk = current_sclk

        if core_done(dut):
            break

    assert core_done(dut) == 1, "SPI LSB-first program did not finish"
    assert core_error(dut) == 0, "SPI LSB-first reported an error"

    received = reg_value(dut, 2)

    assert received == 0x00A5, (
        f"SPI LSB-first RX mismatch: expected 0x00A5, "
        f"received 0x{received:04X}"
    )

    assert falling_edges >= 7, (
        f"Expected at least 7 falling edges, observed {falling_edges}"
    )

    dut._log.info(
        "SPI LSB-FIRST RX PASS: received=0x%04X",
        received,
    )


@cocotb.test()
async def test_spi_all_cpol_cpha_modes(dut):
    """Verify SPI receive operation in all four CPOL/CPHA modes."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    for mode, cpol, cpha in [
        (0, 0, 0),
        (1, 0, 1),
        (2, 1, 0),
        (3, 1, 1),
    ]:
        cfg = (cpol << 1) | (cpha << 2)

        words = [
            0x1207,          # MOVI R1, SH_DIV=7
            0xD210,          # CSRW R1, SH_DIV
            0x1200 | cfg,    # MOVI R1, SPI configuration
            0xD220,          # CSRW R1, SH_CFG
            0x1228,          # MOVI R1, SH_PINS low byte
            0x1341,          # MOVI R1, SH_PINS high byte
            0xD230,          # CSRW R1, SH_PINS
            0x15A5,          # MOVI R2, 0xA500
            0xC4B8,          # SHIFT R2, MSB first, width 8
            0x0100,          # HALT
        ]

        # Mode 0/2: preload the first bit before the first sample edge.
        # Mode 1/3: the first bit is driven on the first leading edge.
        initial_bit = ((0xA5 >> 7) & 1) if cpha == 0 else 0

        await load_and_start(
            dut,
            words,
            initial_uio=initial_bit,
        )

        # Wait for the shift engine to claim and activate SCLK.
        for _ in range(100):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")
            if int(dut.user_project.sh_sclk_active.value):
                break
        else:
            raise AssertionError(f"SPI mode {mode}: SCLK never became active")

        previous_sclk = int(dut.uo_out.value) & 1
        next_bit = 6 if cpha == 0 else 7
        transitions = 0

        for _ in range(500):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            current_sclk = int(dut.uo_out.value) & 1

            if current_sclk != previous_sclk:
                transitions += 1

                leading_edge = (current_sclk != cpol)

                # Change DIN on the edge opposite to the sampling edge.
                drive_edge = (
                    (cpha == 0 and not leading_edge) or
                    (cpha == 1 and leading_edge)
                )

                if drive_edge and next_bit >= 0:
                    bit_value = (0xA5 >> next_bit) & 1
                    dut.uio_in.value = bit_value
                    next_bit -= 1

            previous_sclk = current_sclk

            if core_done(dut):
                break

        assert core_done(dut) == 1, (
            f"SPI mode {mode}: program did not finish"
        )
        assert core_error(dut) == 0, (
            f"SPI mode {mode}: core reported an error"
        )

        received = reg_value(dut, 2)

        assert received == 0x00A5, (
            f"SPI mode {mode} RX mismatch: "
            f"expected 0x00A5, received 0x{received:04X}"
        )

        assert transitions >= 15, (
            f"SPI mode {mode}: insufficient SCLK transitions: {transitions}"
        )

        dut._log.info(
            "SPI MODE %d PASS: CPOL=%d CPHA=%d RX=0x%04X",
            mode, cpol, cpha, received,
        )


@cocotb.test()
async def test_spi_transfer_widths(dut):
    """Verify SPI transfers at every width from 1 through 16 bits."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    test_value = 0xA5C3

    for width in range(1, 17):
        shift_instruction = (
            0xC000 | 0x0400 | 0x0080 | ((width - 1) << 3)
        )

        words = [
            0x1207,
            0xD210,
            0x1228,
            0x1341,
            0xD230,
            0x10C3,
            0x18A5,
            shift_instruction,
            0x0100,
        ]

        expected = (test_value >> (16 - width)) & ((1 << width) - 1)

        initial_bit = (expected >> (width - 1)) & 1

        await load_and_start(dut, words, initial_uio=initial_bit)

        previous_sclk = int(dut.uo_out.value) & 1
        next_bit = width - 2
        transitions = 0

        for _ in range(1500):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            current_sclk = int(dut.uo_out.value) & 1

            if previous_sclk == 1 and current_sclk == 0:
                transitions += 1

                if next_bit >= 0:
                    bit_value = (expected >> next_bit) & 1
                    dut.uio_in.value = bit_value
                    next_bit -= 1

            elif previous_sclk == 0 and current_sclk == 1:
                transitions += 1

            previous_sclk = current_sclk

            if core_done(dut):
                break

        assert core_done(dut) == 1, (
            f"SPI width {width}: program did not finish"
        )

        assert core_error(dut) == 0, (
            f"SPI width {width}: core reported an error"
        )

        received = reg_value(dut, 2)

        assert received == expected, (
            f"SPI width {width}: expected 0x{expected:04X}, "
            f"received 0x{received:04X}"
        )

        assert transitions == 2 * width, (
            f"SPI width {width}: expected {2 * width} transitions, "
            f"observed {transitions}"
        )

        dut._log.info(
            "SPI WIDTH %d PASS: RX=0x%04X, transitions=%d",
            width, received, transitions,
        )

@cocotb.test()
async def test_uart_tx_frame(dut):
    """Verify an integrated 8-bit UART TX frame, LSB first."""

    cocotb.start_soon(
        Clock(dut.clk, 20, unit="ns").start()
    )

    # SH_CFG bit 0 = 1 selects asynchronous UART mode.
    # SH_PINS: DOUT = P9.
    # TX data = 0x00A5, transmitted LSB first.

    words = [
        0x1228,  # MOVI R1, low byte 0x28
        0x1341,  # MOVI R1, high byte 0x41 -> R1 = 0x4128
        0xD230,  # CSRW R1, SH_PINS

        0x1201,  # MOVI R1, 0x01
        0xD220,  # CSRW R1, SH_CFG: asynchronous mode

        0x14A5,  # MOVI R2, 0x00A5
        0xC438,  # SHIFT R2, LSB first, width 8
        0x0100,  # HALT
    ]

    await load_and_start(dut, words)

    # Wait until the actual shift engine begins the UART frame.
    shift = dut.user_project.u_shift

    started = False
    for _ in range(100):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if int(shift.busy_o.value):
            started = True
            break

    assert started, "UART TX did not start"

    # P9 is uo_out[1].
    # With SH_DIV=1, each UART bit lasts four system-clock cycles.
    await ClockCycles(dut.clk, 2)
    await Timer(1, unit="ns")

    samples = [(int(dut.uo_out.value) >> 1) & 1]

    # Sample the eight data bits at their centres.
    for _ in range(8):
        await ClockCycles(dut.clk, 4)
        await Timer(1, unit="ns")
        samples.append((int(dut.uo_out.value) >> 1) & 1)

    # Sample the stop bit.
    await ClockCycles(dut.clk, 4)
    await Timer(1, unit="ns")
    samples.append((int(dut.uo_out.value) >> 1) & 1)

    # Allow the core to observe shift completion and execute HALT.
    await ClockCycles(dut.clk, 20)

    expected = [
        0,  # Start bit
        1, 0, 1, 0, 0, 1, 0, 1,  # 0xA5, LSB first
        1,  # Stop bit
    ]

    assert samples == expected, (
        f"UART frame mismatch: expected {expected}, got {samples}"
    )

    assert core_done(dut) == 1, "UART program did not finish"
    assert core_error(dut) == 0, "UART program reported an error"
    assert reg_value(dut, 2) == 0x00A5, (
    f"UART TX modified its source register: "
    f"expected 0x00A5, got 0x{reg_value(dut, 2):04X}"
    )

    dut._log.info("UART TX PASS: transmitted 0xA5, LSB first")




@cocotb.test()
async def test_uart_rx_frame(dut):
    """Receive an 8-bit UART frame, LSB first, on P16."""

    cocotb.start_soon(
        Clock(dut.clk, 20, unit="ns").start()
    )

    await reset_dut(dut)

    # Keep UART RX idle HIGH before starting the receiver.
    dut.uio_in.value = 0x01

    words = [
        0x1228,  # MOVI R1, low byte 0x28
        0x1341,  # MOVI R1, high byte 0x41 -> R1 = 0x4128
        0xD230,  # CSRW R1, SH_PINS: DIN=P16
        0x1201,  # MOVI R1, 0x01
        0xD220,  # CSRW R1, SH_CFG: asynchronous mode
        0x1207,  # MOVI R1, 0x07
        0xD210,  # CSRW R1, SH_DIV: 16 clocks per UART bit
        0x1600,  # MOVI R3, 0x00
        0xC738,  # SHIFT R3, RX, LSB first, width 8
        0x0100,  # HALT
    ]

    for address, instruction in enumerate(words):
        await spi_frame(
            dut,
            make_frame(cmd=0x01, addr=address, data=instruction)
        )

    await spi_frame(dut, make_frame(cmd=0x04, data=0x0001))
    await spi_frame(dut, make_frame(cmd=0x05))

    shift = dut.user_project.u_shift

    # Wait until the receiver is armed and waiting for the start edge.
    started = False
    for _ in range(100):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if int(shift.busy_o.value):
            started = True
            break

    assert started, "UART RX did not start"

    async def drive_bit(value):
        dut.uio_in.value = value
        await ClockCycles(dut.clk, 16)

    # Start bit.
    await drive_bit(0)

    # 0xA5, transmitted LSB first.
    for bit in range(8):
        await drive_bit((0xA5 >> bit) & 1)

    # Stop bit and idle.
    await drive_bit(1)
    await ClockCycles(dut.clk, 20)

    shift = dut.user_project.u_shift
    pinmap = dut.user_project.u_pin_map

    dut._log.info("UART RX DEBUG: shift_error=%s cfg_error=%s",
                  shift.error_o.value, pinmap.cfg_err_o.value)
    dut._log.info("UART RX DEBUG: din=%s din_prev=%s state=%s phase=%s",
                  shift.din_i.value, shift.din_prev.value,
                  shift.state.value, shift.phase.value)
    dut._log.info("UART RX DEBUG: busy=%s done=%s",
                  shift.busy_o.value, shift.done_o.value)
    dut._log.info("UART RX DEBUG: sh_pins=%s sh_cfg=%s",
                  dut.user_project.sh_pins.value,
                  dut.user_project.sh_cfg.value)

    assert core_done(dut) == 1, "UART RX program did not finish"
    assert core_error(dut) == 0, "UART RX reported an error"

    received = reg_value(dut, 3)

    dut._log.info("UART RX received register R3 = 0x%04X", received)

    assert received == 0x00A5, (
        f"UART RX mismatch: expected 0x00A5, got 0x{received:04X}"
    )


@cocotb.test()
async def test_uart_rx_divider_variations(dut):
    """Verify UART RX with multiple programmable divider settings."""

    cocotb.start_soon(
        Clock(dut.clk, 20, unit="ns").start()
    )

    shift = dut.user_project.u_shift

    for divider in [3, 7]:
        bit_period = 2 * (divider + 1)

        words = [
            0x1228,  # MOVI R1, low byte 0x28
            0x1341,  # MOVI R1, high byte 0x41 -> SH_PINS = 0x4128
            0xD230,  # CSRW R1, SH_PINS

            0x1201,  # MOVI R1, asynchronous mode
            0xD220,  # CSRW R1, SH_CFG

            (0x1000 | (divider << 0) | 0x0200),
            0xD210,  # CSRW R1, SH_DIV

            0x1600,  # MOVI R3, 0
            0xC738,  # SHIFT R3, RX, LSB first, width 8
            0x0100,  # HALT
        ]

        # Set R1 to the divider value.
        words[5] = 0x1200 | divider

        await load_and_start(dut, words, initial_uio=1)

        # Wait for receiver to arm.
        started = False

        for _ in range(100):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            if int(shift.busy_o.value):
                started = True
                break

        assert started, f"UART RX did not start at divider {divider}"

        async def drive_bit(value):
            dut.uio_in.value = value
            await ClockCycles(dut.clk, bit_period)

        # Start bit.
        await drive_bit(0)

        # 0xA5, LSB first.
        for bit in range(8):
            await drive_bit((0xA5 >> bit) & 1)

        # Stop bit.
        await drive_bit(1)

        await ClockCycles(dut.clk, 20)

        assert core_done(dut) == 1, (
            f"UART RX did not finish at divider {divider}"
        )

        assert core_error(dut) == 0, (
            f"UART RX error at divider {divider}"
        )

        received = reg_value(dut, 3)

        assert received == 0x00A5, (
            f"Divider {divider}: expected 0x00A5, "
            f"received 0x{received:04X}"
        )

        dut._log.info(
            "UART RX DIVIDER %d PASS: received 0x%04X",
            divider, received
        )

@cocotb.test()
async def test_uart_tx_divider_variations(dut):
    """Verify UART TX timing with multiple divider settings."""

    cocotb.start_soon(
        Clock(dut.clk, 20, unit="ns").start()
    )

    shift = dut.user_project.u_shift

    expected = [
        0,                          # Start
        1, 0, 1, 0, 0, 1, 0, 1,    # 0xA5, LSB first
        1                           # Stop
    ]

    for divider in [1, 3, 7]:
        bit_period = 2 * (divider + 1)

        words = [
            0x1228,  # MOVI R1, low byte 0x28
            0x1341,  # MOVI R1, high byte 0x41 -> SH_PINS = 0x4128
            0xD230,  # CSRW R1, SH_PINS

            0x1201,  # MOVI R1, asynchronous mode
            0xD220,  # CSRW R1, SH_CFG

            0x1200 | divider,  # MOVI R1, divider
            0xD210,             # CSRW R1, SH_DIV

            0x14A5,  # MOVI R2, 0x00A5
            0xC438,  # SHIFT R2, TX, LSB first, width 8
            0x0100,  # HALT
        ]

        await load_and_start(dut, words)

        started = False

        for _ in range(100):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            if int(shift.busy_o.value):
                started = True
                break

        assert started, f"UART TX did not start at divider {divider}"

        # P9 maps to uo_out[1].
        # Sample the centre of the start bit.
        await ClockCycles(dut.clk, divider + 1)
        await Timer(1, unit="ns")

        samples = [(int(dut.uo_out.value) >> 1) & 1]

        # Sample each data bit at its centre.
        for _ in range(8):
            await ClockCycles(dut.clk, bit_period)
            await Timer(1, unit="ns")
            samples.append((int(dut.uo_out.value) >> 1) & 1)

        # Sample stop bit.
        await ClockCycles(dut.clk, bit_period)
        await Timer(1, unit="ns")
        samples.append((int(dut.uo_out.value) >> 1) & 1)

        await ClockCycles(dut.clk, 20)

        assert samples == expected, (
            f"Divider {divider}: expected {expected}, got {samples}"
        )

        assert core_done(dut) == 1, (
            f"UART TX did not finish at divider {divider}"
        )

        assert core_error(dut) == 0, (
            f"UART TX error at divider {divider}"
        )

        dut._log.info(
            "UART TX DIVIDER %d PASS: transmitted 0xA5",
            divider
        )

@cocotb.test()
async def test_uart_rx_invalid_start_bit(dut):
    """Reject a short false UART start pulse."""

    cocotb.start_soon(
        Clock(dut.clk, 20, unit="ns").start()
    )

    words = [
        0x1228,  # MOVI R1, low byte 0x28
        0x1341,  # MOVI R1, high byte 0x41 -> SH_PINS = 0x4128
        0xD230,  # CSRW R1, SH_PINS

        0x1201,  # MOVI R1, asynchronous mode
        0xD220,  # CSRW R1, SH_CFG

        0x1207,  # MOVI R1, divider 7
        0xD210,  # CSRW R1, SH_DIV

        0x165A,  # MOVI R3, 0x005A (sentinel value)
        0xC738,  # SHIFT R3, RX, LSB first, width 8
        0x0100,  # HALT (should not execute after shift error)
    ]

    await load_and_start(dut, words, initial_uio=1)

    shift = dut.user_project.u_shift

    started = False

    for _ in range(100):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if int(shift.busy_o.value):
            started = True
            break

    assert started, "UART RX did not start"

    # Generate a short false start pulse.
    # It returns HIGH before the midpoint validation.
    dut.uio_in.value = 0
    await ClockCycles(dut.clk, 4)

    dut.uio_in.value = 1

    # Allow the receiver to validate the false start.
    await ClockCycles(dut.clk, 30)

    assert int(shift.error_o.value) == 1, (
        "UART RX failed to detect invalid start bit"
    )

    assert core_error(dut) == 1, (
        "Core did not report invalid UART start"
    )

    assert core_done(dut) == 1, (
        "Core did not stop after invalid UART start"
    )

    received = reg_value(dut, 3)

    assert received == 0x005A, (
        f"Invalid start modified R3: expected 0x005A, "
        f"received 0x{received:04X}"
    )

    dut._log.info(
        "UART RX INVALID START PASS: error detected, R3 unchanged"
    )
@cocotb.test()
async def test_uart_rx_invalid_stop_bit(dut):
    """Reject a UART frame with a LOW stop bit."""

    cocotb.start_soon(
        Clock(dut.clk, 20, unit="ns").start()
    )

    words = [
        0x1228,  # SH_PINS low byte
        0x1341,  # SH_PINS = 0x4128 (DIN=P16)
        0xD230,  # CSRW R1, SH_PINS

        0x1201,  # Asynchronous mode
        0xD220,  # CSRW R1, SH_CFG

        0x1207,  # SH_DIV = 7
        0xD210,  # CSRW R1, SH_DIV

        0x165A,  # R3 = 0x005A (sentinel)
        0xC738,  # SHIFT R3, RX, LSB first, width 8
        0x0100,  # HALT
    ]

    await load_and_start(dut, words, initial_uio=1)

    shift = dut.user_project.u_shift

    started = False

    for _ in range(100):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if int(shift.busy_o.value):
            started = True
            break

    assert started, "UART RX did not start"

    async def drive_bit(value):
        dut.uio_in.value = value
        await ClockCycles(dut.clk, 16)

    # Valid start bit.
    await drive_bit(0)

    # Valid data: 0xA5, LSB first.
    for bit in range(8):
        await drive_bit((0xA5 >> bit) & 1)

    # INVALID stop bit: hold LOW.
    await drive_bit(0)

    await ClockCycles(dut.clk, 20)

    assert int(shift.error_o.value) == 1, (
        "UART RX did not detect invalid stop bit"
    )

    assert core_error(dut) == 1, (
        "Core did not report invalid UART stop bit"
    )

    assert core_done(dut) == 1, (
        "Core did not stop after invalid UART stop bit"
    )

    received = reg_value(dut, 3)

    assert received == 0x005A, (
        f"Invalid frame modified R3: expected 0x005A, "
        f"received 0x{received:04X}"
    )

    dut._log.info(
        "UART RX INVALID STOP PASS: error detected, R3 unchanged"
    )
@cocotb.test()
async def test_uart_tx_back_to_back(dut):
    """Verify two consecutive UART TX frames without resetting."""

    cocotb.start_soon(
        Clock(dut.clk, 20, unit="ns").start()
    )

    words = [
        0x1228,  # MOVI R1, low byte 0x28
        0x1341,  # MOVI R1, high byte 0x41 -> SH_PINS = 0x4128
        0xD230,  # CSRW R1, SH_PINS

        0x1201,  # MOVI R1, 0x01
        0xD220,  # CSRW R1, SH_CFG: asynchronous mode

        0x14A5,  # MOVI R2, 0xA5
        0xC438,  # SHIFT R2, TX, LSB first, width 8

        0x163C,  # MOVI R3, 0x3C
        0xC638,  # SHIFT R3, TX, LSB first, width 8

        0x0100,  # HALT
    ]

    await load_and_start(dut, words)

    shift = dut.user_project.u_shift

    async def wait_for_busy(expected, message):
        for _ in range(200):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            if int(shift.busy_o.value) == expected:
                return

        assert False, message

    async def sample_uart_frame():
        # Wait until the start bit reaches its centre.
        await ClockCycles(dut.clk, 2)
        await Timer(1, unit="ns")

        samples = [(int(dut.uo_out.value) >> 1) & 1]

        # Sample eight data bits.
        for _ in range(8):
            await ClockCycles(dut.clk, 4)
            await Timer(1, unit="ns")
            samples.append((int(dut.uo_out.value) >> 1) & 1)

        # Sample stop bit.
        await ClockCycles(dut.clk, 4)
        await Timer(1, unit="ns")
        samples.append((int(dut.uo_out.value) >> 1) & 1)

        return samples

    expected_a5 = [
        0, 1, 0, 1, 0, 0, 1, 0, 1, 1
    ]

    expected_3c = [
        0, 0, 0, 1, 1, 1, 1, 0, 0, 1
    ]

    # First UART transfer.
    await wait_for_busy(1, "First UART transfer did not start")
    samples_a5 = await sample_uart_frame()

    assert samples_a5 == expected_a5, (
        f"First frame mismatch: expected {expected_a5}, "
        f"got {samples_a5}"
    )

    # Wait for the first transfer to finish.
    await wait_for_busy(0, "First UART transfer did not finish")

    # Second transfer must start without resetting the design.
    await wait_for_busy(1, "Second UART transfer did not start")

    samples_3c = await sample_uart_frame()

    assert samples_3c == expected_3c, (
        f"Second frame mismatch: expected {expected_3c}, "
        f"got {samples_3c}"
    )

    await ClockCycles(dut.clk, 20)

    assert core_done(dut) == 1, "UART program did not finish"
    assert core_error(dut) == 0, "UART program reported an error"

    dut._log.info(
        "UART BACK-TO-BACK PASS: 0xA5 followed by 0x3C"
    )

@cocotb.test()
async def test_uart_tx_two_stop_bits(dut):
    """Verify UART TX with two stop-bit periods."""

    cocotb.start_soon(
        Clock(dut.clk, 20, unit="ns").start()
    )

    words = [
        0x1228,  # SH_PINS low byte
        0x1341,  # SH_PINS high byte -> 0x4128
        0xD230,  # CSRW R1, SH_PINS

        0x1211,  # Asynchronous mode + STOP2 enabled
        0xD220,  # CSRW R1, SH_CFG

        0x14A5,  # R2 = 0xA5
        0xC438,  # SHIFT R2, TX, LSB first, width 8
        0x0100,  # HALT
    ]

    await load_and_start(dut, words)

    shift = dut.user_project.u_shift

    # Wait for the UART transfer to start.
    started = False

    for _ in range(100):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if int(shift.busy_o.value):
            started = True
            break

    assert started, "UART TX did not start"

    # Verify that the two-stop-bit configuration reached the shift engine.
    assert int(shift.stop_left.value) == 2, (
        "STOP2 was not configured: "
        f"stop_left={int(shift.stop_left.value)}"
    )

    # Sample start bit.
    await ClockCycles(dut.clk, 2)
    await Timer(1, unit="ns")

    samples = [(int(dut.uo_out.value) >> 1) & 1]

    # Sample eight data bits.
    for _ in range(8):
        await ClockCycles(dut.clk, 4)
        await Timer(1, unit="ns")
        samples.append((int(dut.uo_out.value) >> 1) & 1)

    # First stop bit.
    await ClockCycles(dut.clk, 4)
    await Timer(1, unit="ns")
    samples.append((int(dut.uo_out.value) >> 1) & 1)

    # Second stop bit, sampled one bit period later.
    await ClockCycles(dut.clk, 4)
    await Timer(1, unit="ns")
    samples.append((int(dut.uo_out.value) >> 1) & 1)

    await ClockCycles(dut.clk, 20)

    expected = [
        0,                          # Start
        1, 0, 1, 0, 0, 1, 0, 1,   # 0xA5
        1,                          # Stop bit 1
        1,                          # Stop bit 2
    ]

    assert samples == expected, (
        f"Two-stop-bit frame mismatch: "
        f"expected {expected}, got {samples}"
    )

    assert core_done(dut) == 1, "UART program did not finish"
    assert core_error(dut) == 0, "UART program reported an error"

    dut._log.info(
        "UART STOP2 PASS: 0xA5 transmitted with two stop bits"
    )



@cocotb.test()
async def test_uart_tx_abort_on_stop(dut):
    """Verify STOP aborts an active UART TX transfer."""

    cocotb.start_soon(
        Clock(dut.clk, 20, unit="ns").start()
    )

    words = [
        0x1228,  # SH_PINS low byte
        0x1341,  # SH_PINS high byte -> 0x4128
        0xD230,  # CSRW R1, SH_PINS

        0x12FF,  # R1 = 0x00FF
        0xD210,  # CSRW R1, SH_DIV

        0x1201,  # R1 = asynchronous mode
        0xD220,  # CSRW R1, SH_CFG

        0x14A5,  # R2 = 0xA5
        0xC438,  # SHIFT R2, TX, LSB first, width 8
        0x0100,  # HALT
    ]

    await load_and_start(dut, words)

    shift = dut.user_project.u_shift
    core = dut.user_project.u_core

    # Wait until the UART transfer becomes active.
    started = False

    for _ in range(200):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if int(shift.busy_o.value):
            started = True
            break

    assert started, "UART TX did not start"

    assert int(core.busy_o.value) == 1, (
        "I/O core should be busy during UART TX"
    )

    dut._log.info(
        "UART TX active; sending STOP command"
    )

    # Send STOP while the UART transfer is still active.
    await spi_frame(dut, make_frame(cmd=0x06))

    # Allow the STOP transition and abort pulse to settle.
    await ClockCycles(dut.clk, 12)

    assert int(shift.busy_o.value) == 0, (
        "UART shift engine remained busy after STOP"
    )

    assert int(core.busy_o.value) == 0, (
        "I/O core remained busy after STOP"
    )

    assert int(shift.state.value) == 0, (
        "Shift engine did not return to IDLE after STOP"
    )

    assert int(shift.dout_active_o.value) == 0, (
        "UART TX data output remained active after STOP"
    )

    assert (int(dut.user_project.sh_drive_mask.value) & 0x0002) == 0, (
        "UART TX did not release its DOUT pin P9 after STOP"
    )

    released_output = (int(dut.uo_out.value) >> 1) & 1

    await ClockCycles(dut.clk, 32)

    assert int(shift.busy_o.value) == 0, (
        "UART TX unexpectedly restarted after STOP"
    )

    assert int(dut.user_project.sh_drive_mask.value) == 0, (
        "SHIFT reclaimed a pin after UART TX STOP"
    )

    assert ((int(dut.uo_out.value) >> 1) & 1) == released_output, (
        "UART TX output changed after STOP instead of remaining released"
    )

    # Read loader status in a subsequent frame.
    response = await spi_frame(dut, make_frame(cmd=0x00))
    status = response_status(response)

    assert ((status >> 5) & 1) == 0, (
        f"Execution mode remained active after STOP. "
        f"Status=0x{status:02X}"
    )

    dut._log.info(
        "UART TX ABORT PASS: STOP aborted active transfer "
        "and returned the design to LOAD mode"
    )



@cocotb.test()
async def test_uart_rx_back_to_back(dut):
    """Receive two consecutive UART frames without restarting the program."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x1228,  # MOVI R1, low byte 0x28
        0x1341,  # MOVI R1, high byte 0x41 -> SH_PINS = 0x4128
        0xD230,  # CSRW R1, SH_PINS
        0x1201,  # MOVI R1, asynchronous mode
        0xD220,  # CSRW R1, SH_CFG
        0x1207,  # MOVI R1, divider 7
        0xD210,  # CSRW R1, SH_DIV
        0x1600,  # MOVI R3, 0
        0x1800,  # MOVI R4, 0
        0xC738,  # SHIFT R3, RX, LSB first, width 8
        0xC938,  # SHIFT R4, RX, LSB first, width 8
        0x0100,  # HALT
    ]

    await load_and_start(dut, words, initial_uio=0x01)

    shift = dut.user_project.u_shift

    async def wait_for_receiver(timeout=200):
        for _ in range(timeout):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")
            if int(shift.busy_o.value):
                return True
        return False

    async def drive_bit(value):
        dut.uio_in.value = value
        await ClockCycles(dut.clk, 16)

    async def send_uart_frame(value):
        # Start bit
        await drive_bit(0)

        # Eight data bits, LSB first
        for bit in range(8):
            await drive_bit((value >> bit) & 1)

        # Stop bit
        await drive_bit(1)

    assert await wait_for_receiver(), "First UART receiver did not start"

    await send_uart_frame(0xA5)

    # Allow the first transfer to finish and the second SHIFT to start.
    assert await wait_for_receiver(), "Second UART receiver did not start"

    await send_uart_frame(0x3C)

    await ClockCycles(dut.clk, 20)

    assert core_done(dut) == 1, "UART RX program did not finish"
    assert core_error(dut) == 0, "UART RX reported an error"

    received_first = reg_value(dut, 3)
    received_second = reg_value(dut, 4)

    dut._log.info(
        "UART RX back-to-back: R3=0x%04X, R4=0x%04X",
        received_first, received_second
    )

    assert received_first == 0x00A5, (
        f"First frame mismatch: expected 0x00A5, got 0x{received_first:04X}"
    )
    assert received_second == 0x003C, (
        f"Second frame mismatch: expected 0x003C, got 0x{received_second:04X}"
    )


@cocotb.test()
async def test_uart_rx_abort_on_stop(dut):
    """Verify STOP aborts an active UART RX transfer safely."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x1228,  # SH_PINS low byte
        0x1341,  # SH_PINS high byte -> 0x4128
        0xD230,  # CSRW R1, SH_PINS
        0x1201,  # Asynchronous mode
        0xD220,  # CSRW R1, SH_CFG
        0x1207,  # Divider 7: 16 clocks per bit
        0xD210,  # CSRW R1, SH_DIV
        0x165A,  # Sentinel R3 = 0x005A
        0xC738,  # SHIFT R3, RX, LSB first, width 8
        0x0100,  # HALT
    ]

    await load_and_start(dut, words, initial_uio=0x01)

    shift = dut.user_project.u_shift
    core = dut.user_project.u_core

    # Wait for the receiver to become active.
    started = False
    for _ in range(200):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        if int(shift.busy_o.value):
            started = True
            break

    assert started, "UART RX did not start"
    initial_r3 = reg_value(dut, 3)
    dut._log.info("R3 before UART RX abort = 0x%04X", initial_r3)

    assert initial_r3 == 0x005A, (
        f"Sentinel was not initialized correctly: R3=0x{initial_r3:04X}"
    )

    # Drive a valid start bit, then only part of the data frame.
    dut.uio_in.value = 0x00
    await ClockCycles(dut.clk, 16)

    dut.uio_in.value = 0x01
    await ClockCycles(dut.clk, 16)

    dut.uio_in.value = 0x00
    await ClockCycles(dut.clk, 16)

    assert int(shift.busy_o.value) == 1, (
        "UART RX finished before STOP was issued"
    )
    assert int(core.busy_o.value) == 1, (
        "I/O core should be busy during UART RX"
    )

    # Check data preservation BEFORE STOP triggers soft reset.
    received_before_stop = reg_value(dut, 3)

    assert received_before_stop == 0x005A, (
        f"Partial UART RX data was committed before STOP: "
        f"R3=0x{received_before_stop:04X}"
    )

    dut._log.info(
        "R3 preserved during partial reception: 0x%04X",
        received_before_stop
    )

    dut._log.info("UART RX active mid-frame; sending STOP command")

    await spi_frame(dut, make_frame(cmd=0x06))
    await ClockCycles(dut.clk, 12)

    assert int(shift.busy_o.value) == 0, (
        "UART RX shift engine remained busy after STOP"
    )
    assert int(core.busy_o.value) == 0, (
        "I/O core remained busy after STOP"
    )
    assert int(shift.state.value) == 0, (
        "Shift engine did not return to IDLE after STOP"
    )

    assert int(shift.dout_active_o.value) == 0, (
        "UART RX unexpectedly retained data-output ownership after STOP"
    )

    await ClockCycles(dut.clk, 32)

    assert int(shift.busy_o.value) == 0, (
        "UART RX unexpectedly restarted after STOP"
    )

    assert int(shift.state.value) == 0, (
        "UART RX left IDLE after STOP"
    )

    assert reg_value(dut, 3) == 0x0000, (
        "UART RX destination register did not return to its reset value after STOP"
    )

    response = await spi_frame(dut, make_frame(cmd=0x00))
    status = response_status(response)

    assert ((status >> 5) & 1) == 0, (
        f"Execution mode remained active after STOP. Status=0x{status:02X}"
    )

    dut._log.info(
        "UART RX ABORT PASS: STOP aborted partial reception "
        "without committing data"
    )


@cocotb.test()
async def test_spi_abort_on_stop(dut):
    """Verify STOP aborts an active synchronous SPI transfer."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x12FF,  # SH_DIV = 255: slow SPI clock
        0xD210,  # CSRW R1, SH_DIV
        0x1228,  # SH_PINS low byte
        0x1341,  # SH_PINS high byte -> 0x4128
        0xD230,  # CSRW R1, SH_PINS
        0x1400,  # R2 low byte = 0
        0x1500,  # R2 high byte = 0
        0xC4F8,  # SHIFT R2, MSB first, width 16
        0x0100,  # HALT
    ]

    await load_and_start(dut, words, initial_uio=0x01)

    shift = dut.user_project.u_shift
    core = dut.user_project.u_core

    # Wait until SPI shifting is active.
    started = False
    for _ in range(200):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        if int(shift.busy_o.value):
            started = True
            break

    assert started, "SPI transfer did not start"

    # Let the transfer progress briefly, but not complete.
    await ClockCycles(dut.clk, 40)

    assert int(shift.busy_o.value) == 1, (
        "SPI transfer completed before STOP"
    )
    assert int(core.busy_o.value) == 1, (
        "I/O core should be busy during SPI transfer"
    )

    dut._log.info("SPI transfer active; sending STOP command")

    await spi_frame(dut, make_frame(cmd=0x06))
    await ClockCycles(dut.clk, 12)

    assert int(shift.busy_o.value) == 0, (
        "SPI shift engine remained busy after STOP"
    )
    assert int(core.busy_o.value) == 0, (
        "I/O core remained busy after STOP"
    )
    assert int(shift.state.value) == 0, (
        "SPI shift engine did not return to IDLE after STOP"
    )
    assert int(shift.sclk_active_o.value) == 0, (
        "SPI clock remained active after STOP"
    )
    assert int(shift.dout_active_o.value) == 0, (
        "SPI data output remained active after STOP"
    )

    assert int(dut.user_project.sh_drive_mask.value) == 0, (
        "SPI did not release all SHIFT-owned pins after STOP"
    )

    await ClockCycles(dut.clk, 32)

    assert int(shift.busy_o.value) == 0, (
        "SPI unexpectedly restarted after STOP"
    )
    assert int(shift.state.value) == 0, (
        "SPI shift engine left IDLE after STOP"
    )
    assert int(shift.sclk_active_o.value) == 0, (
        "SPI clock unexpectedly became active after STOP"
    )
    assert int(shift.dout_active_o.value) == 0, (
        "SPI data output unexpectedly became active after STOP"
    )

    response = await spi_frame(dut, make_frame(cmd=0x00))
    status = response_status(response)

    assert ((status >> 5) & 1) == 0, (
        f"Execution mode remained active after STOP. Status=0x{status:02X}"
    )

    dut._log.info(
        "SPI ABORT PASS: STOP aborted active transfer and returned to LOAD mode"
    )


@cocotb.test()
async def test_spi_reset_during_transfer(dut):
    """Verify reset terminates an active SPI transfer and CPU execution."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x12FF,
        0xD210,
        0x1228,
        0x1341,
        0xD230,
        0x1400,
        0x1500,
        0xC4F8,
        0x0100,
    ]

    await load_and_start(dut, words, initial_uio=0x01)

    shift = dut.user_project.u_shift
    core = dut.user_project.u_core

    started = False
    for _ in range(200):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        if int(shift.busy_o.value):
            started = True
            break

    assert started, "SPI transfer did not start"

    await ClockCycles(dut.clk, 40)

    assert int(shift.busy_o.value) == 1
    assert int(core.state.value) == 3, (
        "CPU was not in ST_SHIFT during the active SPI transfer."
    )
    assert int(core.busy_o.value) == 1
    assert int(core.done_o.value) == 0
    assert int(core.error_o.value) == 0

    dut._log.info("CPU ST_SHIFT active; asserting hardware reset.")

    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)

    assert int(shift.busy_o.value) == 0
    assert int(shift.state.value) == 0
    assert int(shift.sclk_active_o.value) == 0
    assert int(shift.dout_active_o.value) == 0

    assert int(core.state.value) == 0
    assert int(core.pc.value) == 0
    assert int(core.busy_o.value) == 0
    assert int(core.done_o.value) == 0
    assert int(core.error_o.value) == 0

    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 12)

    assert int(shift.busy_o.value) == 0
    assert int(core.state.value) == 0
    assert int(core.pc.value) == 0
    assert int(core.busy_o.value) == 0
    assert int(core.done_o.value) == 0
    assert int(core.error_o.value) == 0

    dut._log.info(
        "SPI RESET PASS: CPU ST_SHIFT and SPI engine reset correctly."
    )


@cocotb.test()
async def test_uart_tx_reset_during_transfer(dut):
    """Verify external reset terminates an active UART TX transfer."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x1228,  # SH_PINS low byte
        0x1341,  # SH_PINS high byte -> 0x4128
        0xD230,  # CSRW R1, SH_PINS
        0x12FF,  # SH_DIV = 255: slow UART
        0xD210,  # CSRW R1, SH_DIV
        0x1201,  # Asynchronous mode
        0xD220,  # CSRW R1, SH_CFG
        0x14A5,  # R2 = 0xA5
        0xC438,  # SHIFT R2, TX, LSB first, width 8
        0x0100,  # HALT
    ]

    await load_and_start(dut, words)

    shift = dut.user_project.u_shift
    core = dut.user_project.u_core

    started = False
    for _ in range(200):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        if int(shift.busy_o.value):
            started = True
            break

    assert started, "UART TX did not start"
    assert int(core.busy_o.value) == 1, (
        "I/O core should be busy during UART TX"
    )

    await ClockCycles(dut.clk, 20)

    assert int(shift.busy_o.value) == 1, (
        "UART TX completed before reset"
    )

    dut._log.info("UART TX active; asserting external reset")

    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)

    assert int(shift.busy_o.value) == 0, (
        "UART TX shift engine remained busy during reset"
    )
    assert int(shift.state.value) == 0, (
        "UART TX shift engine did not return to IDLE during reset"
    )
    assert int(shift.dout_active_o.value) == 0, (
        "UART TX output remained active during reset"
    )

    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 12)

    assert int(shift.busy_o.value) == 0, (
        "UART TX restarted unexpectedly after reset release"
    )
    assert int(core.busy_o.value) == 0, (
        "I/O core restarted unexpectedly after reset release"
    )

    dut._log.info(
        "UART TX RESET PASS: reset terminated transmission "
        "and design remained idle"
    )


@cocotb.test()
async def test_uart_rx_reset_during_reception(dut):
    """Verify external reset terminates a partial UART RX transfer."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x1228,  # SH_PINS low byte
        0x1341,  # SH_PINS high byte -> 0x4128
        0xD230,  # CSRW R1, SH_PINS
        0x1201,  # Asynchronous mode
        0xD220,  # CSRW R1, SH_CFG
        0x1207,  # Divider 7: 16 clocks per bit
        0xD210,  # CSRW R1, SH_DIV
        0x165A,  # Sentinel R3 = 0x005A
        0xC738,  # SHIFT R3, RX, LSB first, width 8
        0x0100,  # HALT
    ]

    await load_and_start(dut, words, initial_uio=0x01)

    shift = dut.user_project.u_shift
    core = dut.user_project.u_core

    started = False
    for _ in range(200):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        if int(shift.busy_o.value):
            started = True
            break

    assert started, "UART RX did not start"

    initial_r3 = reg_value(dut, 3)
    assert initial_r3 == 0x005A, (
        f"Sentinel initialization failed: R3=0x{initial_r3:04X}"
    )

    # Send a start bit and two partial data bits.
    dut.uio_in.value = 0x00
    await ClockCycles(dut.clk, 16)

    dut.uio_in.value = 0x01
    await ClockCycles(dut.clk, 16)

    dut.uio_in.value = 0x00
    await ClockCycles(dut.clk, 16)

    assert int(shift.busy_o.value) == 1, (
        "UART RX completed before reset"
    )
    assert int(core.busy_o.value) == 1, (
        "I/O core should be busy during UART RX"
    )

    received_before_reset = reg_value(dut, 3)
    assert received_before_reset == 0x005A, (
        f"Partial UART RX data was committed before reset: "
        f"R3=0x{received_before_reset:04X}"
    )

    dut._log.info(
        "UART RX active mid-frame; asserting external reset"
    )

    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)

    assert int(shift.busy_o.value) == 0, (
        "UART RX shift engine remained busy during reset"
    )
    assert int(shift.state.value) == 0, (
        "UART RX shift engine did not return to IDLE during reset"
    )

    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 12)

    assert int(shift.busy_o.value) == 0, (
        "UART RX restarted unexpectedly after reset release"
    )
    assert int(core.busy_o.value) == 0, (
        "I/O core restarted unexpectedly after reset release"
    )

    dut._log.info(
        "UART RX RESET PASS: reset terminated partial reception "
        "and design remained idle"
    )


async def run_pin_configuration_error(dut, sh_pins, shift_instruction):
    """Execute a real SHIFT with an invalid pin configuration."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x1200 | (sh_pins & 0xFF),          # MOVI R1, SH_PINS low byte
        0x1300 | ((sh_pins >> 8) & 0xFF),   # MOVI R1, SH_PINS high byte
        0xD230,                              # CSRW R1, SH_PINS
        0x145A,                              # MOVI R2, sentinel 0x005A
        shift_instruction,                  # SHIFT R2
        0x0100,                              # HALT (must not execute)
    ]

    await load_and_start(dut, words)

    # Wait for the configuration error to terminate the I/O program.
    for _ in range(1000):
        if core_done(dut):
            break
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

    assert core_done(dut) == 1, "Core did not terminate after pin configuration error"
    dut._log.info(
        "PIN ERROR DEBUG: done=%d error=%d state=%d busy=%d "
        "cfg_err=%d sh_error=%d sh_busy=%d shift_active=%d "
        "SH_PINS=0x%04X sticky=0x%02X R2=0x%04X",
        core_done(dut),
        core_error(dut),
        int(dut.user_project.u_core.state.value),
        int(dut.user_project.u_core.busy_o.value),
        int(dut.user_project.cfg_err.value),
        int(dut.user_project.sh_error.value),
        int(dut.user_project.sh_busy.value),
        int(dut.user_project.sh_busy.value) and (
            (not (int(dut.user_project.u_csr.sh_cfg.value) & 1))
            or int(dut.user_project.sh_dir.value)
        ),
        int(dut.user_project.u_csr.sh_pins.value),
        int(dut.user_project.u_csr.sticky.value),
        reg_value(dut, 2),
    )

    assert core_error(dut) == 1, "Core did not report the pin configuration error"
    assert int(dut.user_project.u_core.busy_o.value) == 0, (
        "Core remained busy after pin configuration error"
    )

    # The CPU must not terminate while the SHIFT engine still owns resources.
    shift = dut.user_project.u_shift

    assert int(shift.busy_o.value) == 0, (
        "SHIFT engine remained busy after configuration-error termination"
    )
    assert int(dut.user_project.sh_drive_mask.value) == 0, (
        "SHIFT engine did not release all pin ownership after configuration error"
    )
    assert int(shift.sclk_active_o.value) == 0, (
        "SCLK remained active after configuration-error termination"
    )
    assert int(shift.dout_active_o.value) == 0, (
        "DOUT remained active after configuration-error termination"
    )

    # The error must be recorded as SHIFT_ERR, not ILLEGAL.
    sticky = int(dut.user_project.u_csr.sticky.value)
    assert sticky & 0x08, f"SHIFT_ERR was not recorded; sticky=0x{sticky:02X}"
    assert not (int(dut.user_project.u_core.ev_illegal_o.value)), (
        "Pin configuration error was incorrectly classified as an illegal instruction"
    )

    # Failed RX must not overwrite the destination register.
    if shift_instruction == 0xC738:
        assert reg_value(dut, 2) == 0x005A, (
            f"Failed RX modified R2: expected 0x005A, got 0x{reg_value(dut, 2):04X}"
        )


@cocotb.test()
async def test_shift_rejects_output_configured_din_all_uio_pins(dut):
    """Reject every UIO pin configured as output when selected as DIN."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    for index in range(8):
        din_pin = 16 + index
        sh_pins = 8 | (9 << 5) | (din_pin << 10)

        words = [
            0x6E00 | (1 << index),          # Configure this UIO pin as output.
            0x1200 | (sh_pins & 0xFF),      # SH_PINS low byte.
            0x1300 | ((sh_pins >> 8) & 0xFF),  # SH_PINS high byte.
            0xD230,                          # CSRW R1, SH_PINS.
            0x145A,                           # R2 sentinel.
            0xC738,                           # RX SHIFT R2.
            0x0100,                           # HALT must not execute.
        ]

        await load_and_start(dut, words)

        for _ in range(1000):
            if core_done(dut):
                break
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

        assert core_done(dut) == 1, (
            f"DIN P{din_pin}: core did not terminate"
        )
        assert core_error(dut) == 1, (
            f"DIN P{din_pin}: output-configured DIN was not rejected"
        )
        assert int(dut.user_project.u_csr.sticky.value) & 0x08, (
            f"DIN P{din_pin}: SHIFT_ERR was not recorded"
        )
        assert int(dut.user_project.u_shift.busy_o.value) == 0, (
            f"DIN P{din_pin}: SHIFT engine remained busy"
        )
        assert int(dut.user_project.sh_drive_mask.value) == 0, (
            f"DIN P{din_pin}: SHIFT retained pin ownership"
        )
        assert reg_value(dut, 2) == 0x005A, (
            f"DIN P{din_pin}: failed RX modified destination register"
        )

        dut._log.info(
            "DIN DIRECTION PASS: P%d rejected when configured as output",
            din_pin,
        )


@cocotb.test()
async def test_shift_invalid_din_pin(dut):
    """Invalid DIN pin P24 must fail-stop an RX SHIFT."""
    # SCLK=P8, DOUT=P9, DIN=P24
    await run_pin_configuration_error(dut, 0x6128, 0xC738)


@cocotb.test()
async def test_shift_accepts_p15_sclk(dut):
    """P15 is a valid dedicated output for SHIFT SCLK."""

    cocotb.start_soon(
        Clock(dut.clk, 20, unit="ns").start()
    )

    # SCLK=P15, DOUT=P9, DIN=P16.
    words = [
        0x120F,
        0x1341,
        0xD230,
        0x1400,
        0x15A5,
        0xC4B8,
        0x0100,
    ]

    await load_and_start(dut, words, initial_uio=0)

    for _ in range(500):
        if core_done(dut):
            break
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

    assert core_done(dut) == 1, "I/O core did not complete P15 SCLK SHIFT."
    assert core_error(dut) == 0, "P15 SCLK SHIFT raised an I/O error."
    assert reg_value(dut, 2) == 0x0000

    shift = dut.user_project.u_shift
    assert int(shift.busy_o.value) == 0
    assert int(dut.user_project.sh_drive_mask.value) == 0
    assert int(shift.sclk_active_o.value) == 0
    assert int(shift.dout_active_o.value) == 0

    dut._log.info("SHIFT P15 PASS: P15 accepted as SCLK output.")


@cocotb.test()
async def test_shift_sclk_all_dedicated_output_pins(dut):
    """Verify SHIFT SCLK on every dedicated output P8-P15."""

    cocotb.start_soon(
        Clock(dut.clk, 20, unit="ns").start()
    )

    project = dut.user_project
    shift = project.u_shift

    for sclk_pin in range(8, 16):
        # SCLK=P8-P15, DOUT=P16 (UIO0), DIN=P3.
        sh_pins = sclk_pin | (16 << 5) | (3 << 10)

        words = [
            0x1200 | (sh_pins & 0xFF),
            0x1300 | ((sh_pins >> 8) & 0xFF),
            0xD230,
            0x1400,
            0x15A5,
            0xC4B8,
            0x0100,
        ]

        await load_and_start(dut, words, initial_uio=0)

        output_bit = sclk_pin - 8
        observed_levels = set()
        observed_active = False

        for _ in range(500):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            if (
                int(shift.busy_o.value) == 1
                and int(shift.sclk_active_o.value) == 1
            ):
                observed_active = True

                output = (int(dut.uo_out.value) >> output_bit) & 1
                expected = int(shift.sclk_o.value)

                assert output == expected, (
                    f"P{sclk_pin} SCLK mismatch: "
                    f"output={output}, expected={expected}"
                )

                observed_levels.add(output)

            if core_done(dut):
                break

        assert observed_active, f"P{sclk_pin}: SCLK never activated"
        assert observed_levels == {0, 1}, (
            f"P{sclk_pin}: expected HIGH and LOW, got {observed_levels}"
        )
        assert core_done(dut) == 1, f"P{sclk_pin}: core did not complete"
        assert core_error(dut) == 0, f"P{sclk_pin}: SHIFT error"
        assert int(project.sh_drive_mask.value) == 0
        assert int(shift.sclk_active_o.value) == 0
        assert int(shift.dout_active_o.value) == 0
        assert (int(dut.uio_oe.value) & 0x01) == 0, (
            f"P{sclk_pin}: DOUT P16 output-enable not released"
        )

        dut._log.info(
            "DEDICATED SCLK PASS: P%d toggled HIGH/LOW and released.",
            sclk_pin,
        )

    dut._log.info("ALL DEDICATED SHIFT SCLK PINS PASS: P8-P15.")


@cocotb.test()
async def test_shift_sclk_all_bidirectional_open_drain_pins(dut):
    """Verify open-drain SHIFT SCLK on every bidirectional pin P16-P23."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    project = dut.user_project
    shift = project.u_shift

    for sclk_pin in range(16, 24):
        # SCLK=P16-P23, DOUT=P9, DIN=P3.
        sh_pins = sclk_pin | (9 << 5) | (3 << 10)
        uio_bit = sclk_pin - 16
        mask = 1 << uio_bit

        words = [
            0x1200 | mask,                         # MOVI R1, OD mask
            0xD200,                                # CSRW R1, PIN_OD
            0x1200 | (sh_pins & 0xFF),
            0x1300 | ((sh_pins >> 8) & 0xFF),
            0xD230,                                # CSRW R1, SH_PINS
            0x1400,                                # MOVI R2, 0
            0x15A5,                                # MOVI R5, 0xA5
            0xC4B8,                                # SHIFT
            0x0100,                                # HALT
        ]

        # External pull-up keeps the selected UIO input HIGH when released.
        await load_and_start(dut, words, initial_uio=mask)

        observed_levels = set()
        observed_low_drive = False
        observed_high_release = False

        for _ in range(500):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            if (
                int(shift.busy_o.value) == 1
                and int(shift.sclk_active_o.value) == 1
            ):
                output = (int(dut.uio_out.value) >> uio_bit) & 1
                expected = int(shift.sclk_o.value)
                oe = (int(dut.uio_oe.value) >> uio_bit) & 1

                assert output == 0, (
                    f"P{sclk_pin}: open-drain output data must stay LOW"
                )

                if expected == 0:
                    assert oe == 1, (
                        f"P{sclk_pin}: OE must be asserted for SCLK LOW"
                    )
                    observed_low_drive = True
                else:
                    assert oe == 0, (
                        f"P{sclk_pin}: OE must release for SCLK HIGH"
                    )
                    observed_high_release = True

                observed_levels.add(expected)

            if core_done(dut):
                break

        assert observed_levels == {0, 1}, (
            f"P{sclk_pin}: expected SCLK LOW and HIGH, got {observed_levels}"
        )
        assert observed_low_drive, f"P{sclk_pin}: LOW was not actively driven"
        assert observed_high_release, f"P{sclk_pin}: HIGH was not released"
        assert core_done(dut) == 1, f"P{sclk_pin}: core did not complete"
        assert core_error(dut) == 0, f"P{sclk_pin}: SHIFT error"
        assert int(project.sh_drive_mask.value) == 0, (
            f"P{sclk_pin}: SHIFT ownership not released"
        )
        assert int(shift.sclk_active_o.value) == 0
        assert int(shift.dout_active_o.value) == 0
        assert (int(dut.uio_oe.value) & mask) == 0, (
            f"P{sclk_pin}: OE not released after SHIFT"
        )

        dut._log.info(
            "BIDIRECTIONAL OPEN-DRAIN SCLK PASS: P%d pulled LOW and released HIGH.",
            sclk_pin,
        )

    dut._log.info(
        "ALL BIDIRECTIONAL OPEN-DRAIN SCLK PINS PASS: P16-P23."
    )


@cocotb.test()
async def test_shift_sclk_all_bidirectional_push_pull_pins(dut):
    """Verify push-pull SHIFT SCLK on every bidirectional pin P16-P23."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    project = dut.user_project
    shift = project.u_shift

    for sclk_pin in range(16, 24):
        # SCLK=P16-P23, DOUT=P9, DIN=P3.
        sh_pins = sclk_pin | (9 << 5) | (3 << 10)
        uio_bit = sclk_pin - 16
        mask = 1 << uio_bit

        words = [
            0x1200 | (sh_pins & 0xFF),
            0x1300 | ((sh_pins >> 8) & 0xFF),
            0xD230,
            0x1400,
            0x15A5,
            0xC4B8,
            0x0100,
        ]

        await load_and_start(dut, words, initial_uio=0)

        observed_levels = set()
        observed_active = False

        for _ in range(500):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            if (
                int(shift.busy_o.value) == 1
                and int(shift.sclk_active_o.value) == 1
            ):
                observed_active = True

                output = (int(dut.uio_out.value) >> uio_bit) & 1
                expected = int(shift.sclk_o.value)
                oe = (int(dut.uio_oe.value) >> uio_bit) & 1

                assert output == expected, (
                    f"P{sclk_pin} SCLK mismatch: "
                    f"output={output}, expected={expected}"
                )
                assert oe == 1, (
                    f"P{sclk_pin}: push-pull output-enable not asserted"
                )

                observed_levels.add(output)

            if core_done(dut):
                break

        assert observed_active, f"P{sclk_pin}: SCLK never activated"
        assert observed_levels == {0, 1}, (
            f"P{sclk_pin}: expected HIGH and LOW, got {observed_levels}"
        )
        assert core_done(dut) == 1, f"P{sclk_pin}: core did not complete"
        assert core_error(dut) == 0, f"P{sclk_pin}: SHIFT error"
        assert int(project.sh_drive_mask.value) == 0, (
            f"P{sclk_pin}: SHIFT ownership not released"
        )
        assert int(shift.sclk_active_o.value) == 0
        assert int(shift.dout_active_o.value) == 0
        assert (int(dut.uio_oe.value) & mask) == 0, (
            f"P{sclk_pin}: output-enable not released after SHIFT"
        )

        dut._log.info(
            "BIDIRECTIONAL PUSH-PULL SCLK PASS: P%d toggled HIGH/LOW and released.",
            sclk_pin,
        )

    dut._log.info(
        "ALL BIDIRECTIONAL PUSH-PULL SCLK PINS PASS: P16-P23."
    )


@cocotb.test()
async def test_shift_dout_all_dedicated_output_pins(dut):
    """Verify push-pull SHIFT DOUT on every dedicated output P8-P15."""

    cocotb.start_soon(
        Clock(dut.clk, 20, unit="ns").start()
    )

    project = dut.user_project
    shift = project.u_shift

    for dout_pin in range(8, 16):
        # SCLK=P16 (UIO0), DOUT=P8-P15, DIN=P3.
        # Keep the three signal assignments distinct.
        sh_pins = 16 | (dout_pin << 5) | (3 << 10)

        words = [
            0x1200 | (sh_pins & 0xFF),
            0x1300 | ((sh_pins >> 8) & 0xFF),
            0xD230,  # CSRW R1, SH_PINS
            0x1400,  # R2 low byte
            0x15A5,  # R2 = 0xA500
            0xC4B8,  # SHIFT R2, MSB-first, 8 bits
            0x0100,  # HALT
        ]

        await load_and_start(dut, words, initial_uio=0)

        output_bit = dout_pin - 8
        observed_levels = set()
        observed_active = False

        for _ in range(500):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            if (
                int(shift.busy_o.value) == 1
                and int(shift.dout_active_o.value) == 1
            ):
                observed_active = True

                output = (int(dut.uo_out.value) >> output_bit) & 1
                expected = int(shift.dout_o.value)

                assert output == expected, (
                    f"P{dout_pin} DOUT mismatch: "
                    f"output={output}, expected={expected}"
                )

                observed_levels.add(output)

            if core_done(dut):
                break

        assert observed_active, (
            f"P{dout_pin}: SHIFT never activated DOUT"
        )
        assert observed_levels == {0, 1}, (
            f"P{dout_pin}: expected both DOUT levels, "
            f"observed {observed_levels}"
        )
        assert core_done(dut) == 1, (
            f"P{dout_pin}: SHIFT did not complete"
        )
        assert core_error(dut) == 0, (
            f"P{dout_pin}: SHIFT raised an I/O error"
        )
        assert int(project.sh_drive_mask.value) == 0, (
            f"P{dout_pin}: SHIFT ownership was not released"
        )
        assert int(shift.sclk_active_o.value) == 0
        assert int(shift.dout_active_o.value) == 0
        assert (int(dut.uio_oe.value) & 0x01) == 0, (
            f"P{dout_pin}: SCLK P16 output-enable was not released"
        )

        dut._log.info(
            "DEDICATED DOUT PASS: P%d drove HIGH and LOW and released.",
            dout_pin,
        )

    dut._log.info(
        "ALL DEDICATED SHIFT DOUT PINS PASS: P8-P15."
    )


@cocotb.test()
async def test_shift_dout_all_bidirectional_push_pull_pins(dut):
    """Verify push-pull SHIFT DOUT on every bidirectional pin P16-P23."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    project = dut.user_project
    shift = project.u_shift

    for dout_pin in range(16, 24):
        # SCLK=P8, DOUT=P16-P23, DIN=P3.
        sh_pins = 8 | (dout_pin << 5) | (3 << 10)
        uio_bit = dout_pin - 16
        mask = 1 << uio_bit

        words = [
            0x1200 | (sh_pins & 0xFF),
            0x1300 | ((sh_pins >> 8) & 0xFF),
            0xD230,
            0x1400,
            0x15A5,
            0xC4B8,
            0x0100,
        ]

        await load_and_start(dut, words, initial_uio=0)

        observed_levels = set()
        observed_active = False

        for _ in range(500):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            if (
                int(shift.busy_o.value) == 1
                and int(shift.dout_active_o.value) == 1
            ):
                observed_active = True

                output = (int(dut.uio_out.value) >> uio_bit) & 1
                expected = int(shift.dout_o.value)
                oe = (int(dut.uio_oe.value) >> uio_bit) & 1

                assert output == expected, (
                    f"P{dout_pin} DOUT mismatch: "
                    f"output={output}, expected={expected}"
                )
                assert oe == 1, (
                    f"P{dout_pin}: push-pull DOUT OE not asserted"
                )

                observed_levels.add(output)

            if core_done(dut):
                break

        assert observed_active, f"P{dout_pin}: DOUT never activated"
        assert observed_levels == {0, 1}, (
            f"P{dout_pin}: expected HIGH and LOW, got {observed_levels}"
        )
        assert core_done(dut) == 1, f"P{dout_pin}: core did not complete"
        assert core_error(dut) == 0, f"P{dout_pin}: SHIFT error"
        assert int(project.sh_drive_mask.value) == 0, (
            f"P{dout_pin}: SHIFT ownership not released"
        )
        assert int(shift.sclk_active_o.value) == 0
        assert int(shift.dout_active_o.value) == 0
        assert (int(dut.uio_oe.value) & mask) == 0, (
            f"P{dout_pin}: output-enable not released after SHIFT"
        )

        dut._log.info(
            "BIDIRECTIONAL PUSH-PULL DOUT PASS: P%d drove HIGH/LOW and released.",
            dout_pin,
        )

    dut._log.info(
        "ALL BIDIRECTIONAL PUSH-PULL DOUT PINS PASS: P16-P23."
    )


@cocotb.test()
async def test_shift_dout_all_bidirectional_open_drain_pins(dut):
    """Verify open-drain SHIFT DOUT on every bidirectional pin P16-P23."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    project = dut.user_project
    shift = project.u_shift

    for dout_pin in range(16, 24):
        # SCLK=P8, DOUT=P16-P23, DIN=P3.
        sh_pins = 8 | (dout_pin << 5) | (3 << 10)
        uio_bit = dout_pin - 16
        mask = 1 << uio_bit

        words = [
            0x1200 | mask,                         # MOVI R1, OD mask
            0xD200,                                # CSRW R1, PIN_OD
            0x1200 | (sh_pins & 0xFF),
            0x1300 | ((sh_pins >> 8) & 0xFF),
            0xD230,                                # CSRW R1, SH_PINS
            0x1400,
            0x15A5,
            0xC4B8,
            0x0100,
        ]

        await load_and_start(dut, words, initial_uio=mask)

        observed_low = False
        observed_released_high = False

        for _ in range(500):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            if (
                int(shift.busy_o.value) == 1
                and int(shift.dout_active_o.value) == 1
            ):
                dout = int(shift.dout_o.value)
                output = (int(dut.uio_out.value) >> uio_bit) & 1
                oe = (int(dut.uio_oe.value) >> uio_bit) & 1

                assert output == 0, (
                    f"P{dout_pin}: open-drain output data must stay LOW"
                )

                if dout == 0:
                    assert oe == 1, (
                        f"P{dout_pin}: DOUT LOW did not assert OE"
                    )
                    observed_low = True
                else:
                    assert oe == 0, (
                        f"P{dout_pin}: DOUT HIGH did not release OE"
                    )
                    observed_released_high = True

            if core_done(dut):
                break

        assert observed_low, f"P{dout_pin}: never actively pulled LOW"
        assert observed_released_high, f"P{dout_pin}: never released HIGH"
        assert core_done(dut) == 1, f"P{dout_pin}: core did not complete"
        assert core_error(dut) == 0, f"P{dout_pin}: SHIFT error"
        assert int(project.sh_drive_mask.value) == 0, (
            f"P{dout_pin}: SHIFT ownership not released"
        )
        assert int(shift.sclk_active_o.value) == 0
        assert int(shift.dout_active_o.value) == 0
        assert (int(dut.uio_oe.value) & mask) == 0, (
            f"P{dout_pin}: OE not released after SHIFT"
        )

        dut._log.info(
            "BIDIRECTIONAL OPEN-DRAIN DOUT PASS: P%d pulled LOW and released HIGH.",
            dout_pin,
        )

    dut._log.info(
        "ALL BIDIRECTIONAL OPEN-DRAIN DOUT PINS PASS: P16-P23."
    )


@cocotb.test()
async def test_shift_dout_on_bidirectional_pin(dut):
    """Verify SHIFT drives DOUT on UIO0 and releases it afterward."""

    cocotb.start_soon(
        Clock(dut.clk, 20, unit="ns").start()
    )

    # SH_PINS = 0x0E08:
    # SCLK=P8, DOUT=P16 (UIO0), DIN=P3.
    words = [
        0x1208,  # SH_PINS low byte
        0x130E,  # SH_PINS high byte
        0xD230,  # CSRW R1, SH_PINS
        0x1400,  # R2 low byte
        0x15A5,  # R2 = 0xA500
        0xC4B8,  # SHIFT R2, MSB-first, 8 bits
        0x0100,  # HALT
    ]

    await load_and_start(dut, words, initial_uio=0)

    project = dut.user_project
    shift = project.u_shift
    observed_levels = set()
    observed_active = False

    for _ in range(500):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if (
            int(shift.busy_o.value) == 1
            and int(shift.dout_active_o.value) == 1
        ):
            observed_active = True

            oe = int(dut.uio_oe.value)
            output = int(dut.uio_out.value) & 0x01
            expected = int(shift.dout_o.value)

            assert oe & 0x01, (
                "SHIFT DOUT on P16 did not assert UIO0 output-enable"
            )
            assert output == expected, (
                "UIO0 output does not follow the SHIFT DOUT signal"
            )

            observed_levels.add(output)

        if core_done(dut):
            break

    assert observed_active, "SHIFT never activated bidirectional DOUT."
    assert observed_levels == {0, 1}, (
        f"Expected both DOUT levels on UIO0, observed {observed_levels}"
    )
    assert core_done(dut) == 1, "I/O core did not complete the DOUT transfer."
    assert core_error(dut) == 0, "Bidirectional DOUT raised an I/O error."

    assert (int(dut.uio_oe.value) & 0x01) == 0, (
        "UIO0 output-enable remained asserted after SHIFT completed"
    )
    assert int(project.sh_drive_mask.value) == 0, (
        "SHIFT drive ownership was not released after completion"
    )
    assert int(shift.dout_active_o.value) == 0

    dut._log.info(
        "SHIFT UIO DOUT PASS: UIO0 drove HIGH and LOW, then released."
    )


@cocotb.test()
async def test_shift_dout_open_drain_on_bidirectional_pin(dut):
    """Verify open-drain SHIFT DOUT pulls LOW and releases HIGH on UIO0."""

    cocotb.start_soon(
        Clock(dut.clk, 20, unit="ns").start()
    )

    # External pull-up holds UIO0 HIGH when the design releases it.
    dut.uio_in.value = 0x01

    # SH_PINS = 0x0E08:
    # SCLK=P8, DOUT=P16 (UIO0), DIN=P3.
    words = [
        0x1201,  # PIN_OD: enable open-drain on UIO0
        0xD200,  # CSRW R1, PIN_OD

        0x1208,  # SH_PINS low byte
        0x130E,  # SH_PINS high byte
        0xD230,  # CSRW R1, SH_PINS

        0x1400,  # R2 low byte
        0x15A5,  # R2 = 0xA500
        0xC4B8,  # SHIFT R2, MSB-first, 8 bits
        0x0100,  # HALT
    ]

    await load_and_start(dut, words, initial_uio=0x01)

    project = dut.user_project
    shift = project.u_shift

    observed_low = False
    observed_released_high = False

    for _ in range(500):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if (
            int(shift.busy_o.value) == 1
            and int(shift.dout_active_o.value) == 1
        ):
            dout = int(shift.dout_o.value)
            oe = int(dut.uio_oe.value) & 0x01
            output = int(dut.uio_out.value) & 0x01

            # Open-drain output data must never drive HIGH.
            assert output == 0, (
                "Open-drain UIO0 output data unexpectedly drove HIGH"
            )

            if dout == 0:
                assert oe == 1, (
                    "DOUT LOW did not actively pull UIO0 LOW"
                )
                observed_low = True

            else:
                assert oe == 0, (
                    "DOUT HIGH did not release UIO0"
                )
                observed_released_high = True

        if core_done(dut):
            break

    assert observed_low, "SHIFT never actively pulled open-drain DOUT LOW."
    assert observed_released_high, "SHIFT never released open-drain DOUT HIGH."
    assert core_done(dut) == 1, "Open-drain DOUT SHIFT did not complete."
    assert core_error(dut) == 0, "Open-drain DOUT SHIFT raised an I/O error."

    assert (int(dut.uio_oe.value) & 0x01) == 0, (
        "UIO0 remained actively driven after SHIFT completed"
    )
    assert int(project.sh_drive_mask.value) == 0, (
        "SHIFT drive ownership was not released after completion"
    )
    assert int(shift.dout_active_o.value) == 0

    dut._log.info(
        "SHIFT OPEN-DRAIN DOUT PASS: UIO0 pulled LOW and released HIGH."
    )


@cocotb.test()
async def test_shift_duplicate_output_pins(dut):
    """Assigning SCLK and DOUT to P8 must fail-stop a TX SHIFT."""
    # SCLK=P8, DOUT=P8, DIN=P16
    await run_pin_configuration_error(dut, 0x4108, 0xC438)

@cocotb.test()
async def test_shift_recovers_after_invalid_pin_configuration(dut):
    """Reset after invalid pin configuration and complete a valid SPI SHIFT."""

    # First, deliberately trigger an invalid DIN configuration.
    await run_pin_configuration_error(dut, 0x6128, 0xC738)

    assert core_done(dut) == 1
    assert core_error(dut) == 1

    # load_and_start resets the design before loading the valid program.
    # SCLK=P8, DOUT=P9, DIN=P16; receive input held low.
    words = [
        0x1228,
        0x1341,
        0xD230,
        0x1400,
        0x15A5,
        0xC4B8,
        0x0100,
    ]

    await load_and_start(dut, words, initial_uio=0)

    # Allow the valid transfer and HALT to complete.
    for _ in range(500):
        if core_done(dut):
            break
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

    assert core_done(dut) == 1, "Valid SHIFT did not complete after reset"
    assert core_error(dut) == 0, "Stale SHIFT error remained after reset"

    assert reg_value(dut, 2) == 0x0000, (
        f"Valid SPI RX returned 0x{reg_value(dut, 2):04X}, expected 0x0000"
    )

    shift = dut.user_project.u_shift

    assert int(shift.busy_o.value) == 0, (
        "SHIFT engine remained busy after recovery transfer"
    )
    assert int(dut.user_project.sh_drive_mask.value) == 0, (
        "SHIFT pins were not released after recovery transfer"
    )
    assert int(shift.sclk_active_o.value) == 0, (
        "SCLK remained active after recovery transfer"
    )
    assert int(shift.dout_active_o.value) == 0, (
        "DOUT remained active after recovery transfer"
    )

    dut._log.info(
        "SHIFT RECOVERY PASS: invalid configuration reset successfully; "
        "subsequent valid SPI transfer completed without error"
    )


@cocotb.test()
async def test_shift_recovers_after_stop_without_external_reset(dut):
    """Recover from invalid SHIFT configuration using SPI STOP only."""

    # First, trigger a real pin-configuration error.
    await run_pin_configuration_error(dut, 0x6128, 0xC738)

    assert core_done(dut) == 1
    assert core_error(dut) == 1
    assert int(dut.user_project.u_csr.sticky.value) & 0x08

    # Stop execution through the external SPI loader interface.
    await spi_frame(dut, make_frame(cmd=0x06))

    # Wait for STOPPING to finish and the loader to return to LOAD.
    load_mode = dut.user_project.load_mode
    for _ in range(30):
        if int(load_mode.value) == 1:
            break
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

    assert int(load_mode.value) == 1, (
        "SPI STOP did not return the controller to LOAD mode"
    )

    # Allow the soft-reset pulse to propagate through eng_reset_reg.
    await ClockCycles(dut.clk, 5)
    assert int(dut.user_project.eng_rst_n.value) == 1, (
        "Engine reset did not release after SPI STOP"
    )

    # No external reset is applied. Set P16 high for the next RX transfer.
    dut.uio_in.value = 0x01

    # Load a valid program: SCLK=P8, DOUT=P9, DIN=P16.
    # Receive eight HIGH bits into R2, then halt.
    words = [
        0x1228,  # SH_PINS low byte
        0x1341,  # SH_PINS high byte -> 0x4128
        0xD230,  # CSRW R1, SH_PINS
        0x1400,  # R2 low byte = 0
        0x1500,  # R2 high byte = 0
        0xC4B8,  # 8-bit SPI RX into R2
        0x0100,  # HALT
    ]

    for address, instruction in enumerate(words):
        await spi_frame(
            dut,
            make_frame(cmd=0x01, addr=address, data=instruction)
        )

    await spi_frame(dut, make_frame(cmd=0x04, data=0x0001))
    await spi_frame(dut, make_frame(cmd=0x05))

    # Wait for the valid SHIFT and HALT to finish.
    for _ in range(600):
        if core_done(dut):
            break
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

    assert core_done(dut) == 1, (
        "Valid program did not complete after STOP-based recovery"
    )
    assert core_error(dut) == 0, (
        "Stale SHIFT error remained after STOP-based recovery"
    )
    assert reg_value(dut, 2) == 0x00FF, (
        f"Valid RX did not commit after recovery: "
        f"expected 0x00FF, got 0x{reg_value(dut, 2):04X}"
    )
    assert (int(dut.user_project.u_csr.sticky.value) & 0x08) == 0, (
        "SHIFT_ERR sticky flag remained set after soft reset"
    )

    shift = dut.user_project.u_shift
    assert int(shift.busy_o.value) == 0
    assert int(dut.user_project.sh_drive_mask.value) == 0
    assert int(shift.sclk_active_o.value) == 0
    assert int(shift.dout_active_o.value) == 0

    dut._log.info(
        "SHIFT STOP RECOVERY PASS: invalid configuration recovered "
        "through SPI STOP without external reset; valid RX committed 0x00FF"
    )


@cocotb.test()
async def test_pin_ownership_blocks_cpu_write_during_shift(dut):
    """Verify shift ownership blocks conflicting UO writes."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    # Initialise UO to 0x03.
    # Configure SCLK=P8 and DOUT=P9.
    # Transmit 8 bits with a slow divider to keep SHIFT active.
    words = [
        0x6C03,  # WRITE UO = 0x03
        0x1207,  # SH_DIV = 7
        0xD210,  # CSRW R1, SH_DIV
        0x1228,  # SH_PINS low byte
        0x1341,  # SH_PINS high byte -> 0x4128
        0xD230,  # CSRW R1, SH_PINS
        0x14A5,  # R2 = 0x00A5
        0xC4B8,  # SHIFT R2, MSB first, width 8
        0x0100,  # HALT
    ]

    await load_and_start(dut, words)

    top = dut.user_project
    shift = top.u_shift
    latches = top.u_latches
    ownership = top.u_ownership
    csr = top.u_csr

    # Wait until the shift engine becomes active.
    # This also gives the CPU time to execute the preceding
    # WRITE UO and shift-configuration instructions.
    started = False
    for _ in range(200):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if int(shift.busy_o.value):
            started = True
            break

    assert started, "SHIFT did not start"
    # The CPU has now executed WRITE UO = 0x03.
    assert int(latches.uo_lat_o.value) == 0x03, (
        f"Initial UO write failed: "
        f"uo_lat=0x{int(latches.uo_lat_o.value):02X}"
    )

    # Wait until both configured output pins are claimed.
    claimed = False
    for _ in range(30):
        mask = int(top.sh_drive_mask.value)
        if (mask & 0x0003) == 0x0003:
            claimed = True
            break

        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

    assert claimed, (
        f"Shift did not claim both P8/P9; "
        f"sh_drive_mask=0x{int(top.sh_drive_mask.value):04X}"
    )

    # Inject a competing UO WRITE of zero directly at the latch interface.
    # P8 and P9 must remain unchanged because SHIFT owns them.
    latches.wr_valid_i.value = Force(1)
    latches.wr_port_i.value = Force(0)
    latches.wr_op_i.value = Force(3)
    latches.wr_data_i.value = Force(0x00)

    await Timer(1, unit="ns")

    # The attempted write overlaps the two shift-owned pins.
    assert int(ownership.conflict_o.value) == 1, (
        "Ownership conflict was not detected"
    )

    # Bits 0 and 1 are blocked; unclaimed bits are granted.
    assert (int(ownership.grant_mask_o.value) & 0x0003) == 0

    await RisingEdge(dut.clk)
    await Timer(1, unit="ns")

    # The shift-owned latch bits must retain their original values.
    assert int(latches.uo_lat_o.value) == 0x03, (
        f"Shift-owned pins were modified: "
        f"uo_lat=0x{int(latches.uo_lat_o.value):02X}"
    )

    # Confirm the conflict was recorded in the CSR sticky flags.
    assert int(csr.sticky.value) & 0x02, (
        "PIN ownership conflict was not recorded in CSR sticky flags"
    )

    # Release the injected request.
    latches.wr_valid_i.value = Release()
    latches.wr_port_i.value = Release()
    latches.wr_op_i.value = Release()
    latches.wr_data_i.value = Release()

    # Wait for the shift operation to finish.
    finished = False
    for _ in range(300):
        if not int(shift.busy_o.value):
            finished = True
            break

        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

    assert finished, "SHIFT did not finish"

    # SCLK ownership is intentionally retained for one extra clock
    # so its final idle polarity reaches the physical output pin.
    for _ in range(3):
        if (int(top.sh_drive_mask.value) & 0x0003) == 0:
            break
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

    assert (int(top.sh_drive_mask.value) & 0x0003) == 0, (
        "Shift ownership was not released after the SCLK release cycle"
    )

    # Repeat the same UO write after ownership is released.
    latches.wr_valid_i.value = Force(1)
    latches.wr_port_i.value = Force(0)
    latches.wr_op_i.value = Force(3)
    latches.wr_data_i.value = Force(0x00)

    await RisingEdge(dut.clk)
    await Timer(1, unit="ns")

    assert int(latches.uo_lat_o.value) == 0x00, (
        "UO write remained blocked after shift ownership was released"
    )

    # Release all forced inputs.
    latches.wr_valid_i.value = Release()
    latches.wr_port_i.value = Release()
    latches.wr_op_i.value = Release()
    latches.wr_data_i.value = Release()

    dut._log.info(
        "PIN ownership arbitration during active SHIFT PASSED"
    )

@cocotb.test()
async def test_cpu_reset_during_pending_fetch(dut):
    """Reset the CPU after it issues a fetch but before IMEM samples it."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    # NOPs keep the CPU active long enough to catch a fetch request.
    await load_and_start(dut, [0x0000] * 16 + [0x0100])

    core = dut.user_project.u_core
    imem = dut.user_project.u_imem
    fetch_caught = False

    for _ in range(100):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        if (int(core.state.value) == 0
                and int(core.fetch_pending.value) == 1
                and int(core.imem_en_o.value) == 1):
            fetch_caught = True
            break

    assert fetch_caught, "CPU did not enter a pending instruction fetch"
    assert int(core.busy_o.value) == 1, "CPU was not busy before fetch reset"
    assert int(imem.rvalid_o.value) == 0, (
        "Instruction memory response was already valid; fetch was not pending"
    )

    # Assert reset before another rising edge can sample imem_en.
    dut.rst_n.value = 0
    await Timer(1, unit="ns")

    assert int(core.state.value) == 0, "CPU state did not reset to ST_FETCH"
    assert int(core.pc.value) == 0, "Program counter did not reset to zero"
    assert int(core.fetch_pending.value) == 0, "Fetch-pending flag survived reset"
    assert int(core.imem_en_o.value) == 0, "Instruction-memory enable survived reset"
    assert int(core.busy_o.value) == 0, "CPU busy flag survived reset"
    assert int(core.done_o.value) == 0, "CPU done flag was not cleared by reset"
    assert int(core.error_o.value) == 0, "CPU error flag was not cleared by reset"

    await ClockCycles(dut.clk, 5)
    assert int(imem.rvalid_o.value) == 0, (
        "Instruction-memory response-valid was not held clear during reset"
    )

    # Allow the reset synchronizer and engine reset to recover.
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 15)
    await Timer(1, unit="ns")

    assert int(core.state.value) == 0, "CPU left reset state without a new start"
    assert int(core.pc.value) == 0, "CPU PC changed after interrupted fetch reset"
    assert int(core.fetch_pending.value) == 0, (
        "Interrupted fetch unexpectedly resumed after reset"
    )
    assert int(core.imem_en_o.value) == 0, (
        "CPU issued an unexpected instruction fetch after reset"
    )
    assert int(core.busy_o.value) == 0, "CPU unexpectedly resumed after reset"

    dut._log.info("CPU RESET DURING PENDING FETCH PASSED")



@cocotb.test()
async def test_spi_uart_spi_switch(dut):
    """Switch SPI -> UART -> SPI in one loaded program, without reset."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    # SH_PINS: SCLK=P8, DOUT=P9, DIN=P16.
    # SH_CFG[0]: 0=SPI, 1=UART.
    # P16 is held low for both SPI receive phases.
    words = [
        0x6C03,  # Set CPU-latched P8/P9 levels high.
        0x1228,  # MOVI R1, low byte 0x28
        0x1341,  # MOVI R1, high byte 0x41 -> SH_PINS=0x4128
        0xD230,  # CSRW R1, SH_PINS

        0x1200,  # MOVI R1, SPI mode
        0xD220,  # CSRW R1, SH_CFG

        0x1400,  # MOVI R2, low byte 0x00
        0x15A5,  # MOVI R2, high byte 0xA5 -> R2=0xA500
        0xC4B8,  # SPI transfer 1: R2, MSB first, width 8

        0x1201,  # MOVI R1, UART mode
        0xD220,  # CSRW R1, SH_CFG

        0x14A5,  # MOVI R2, 0x00A5
        0xC438,  # UART TX: R2, LSB first, width 8

        0x1200,  # MOVI R1, SPI mode again
        0xD220,  # CSRW R1, SH_CFG

        0x1400,  # Reload R2 low byte
        0x15A5,  # Reload R2 high byte -> R2=0xA500
        0xC4B8,  # SPI transfer 2: R2, MSB first, width 8

        0x0100,  # HALT
    ]

    await load_and_start(dut, words)

    shift = dut.user_project.u_shift
    csr = dut.user_project.u_csr

    async def wait_busy_high(description):
        for _ in range(300):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")
            if int(shift.busy_o.value):
                return
        assert False, f"{description}: shift engine did not start"

    async def wait_busy_low(description):
        for _ in range(300):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")
            if not int(shift.busy_o.value):
                return
        assert False, f"{description}: shift engine did not finish"

    async def measure_spi_transfer(description):
        # P8 is uo_out[0]; P9 is uo_out[1].
        previous = int(dut.uo_out.value)
        previous_sclk = previous & 1
        previous_dout = (previous >> 1) & 1
        sclk_transitions = 0
        dout_transitions = 0

        while int(shift.busy_o.value):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")
            current = int(dut.uo_out.value)
            current_sclk = current & 1
            current_dout = (current >> 1) & 1

            if current_sclk != previous_sclk:
                sclk_transitions += 1
            if current_dout != previous_dout:
                dout_transitions += 1

            previous_sclk = current_sclk
            previous_dout = current_dout

        assert sclk_transitions >= 15, (
            f"{description}: expected at least 15 SCLK transitions, "
            f"observed {sclk_transitions}"
        )
        assert dout_transitions >= 4, (
            f"{description}: insufficient DOUT activity: {dout_transitions}"
        )

        dut._log.info(
            "%s: SCLK transitions=%d, DOUT transitions=%d",
            description, sclk_transitions, dout_transitions
        )

    # --------------------------------------------------------
    # Transfer 1: SPI
    # --------------------------------------------------------
    await wait_busy_high("SPI transfer 1")

    assert (int(csr.sh_cfg.value) & 1) == 0, (
        "First transfer did not use SPI configuration"
    )

    assert (int(dut.user_project.sh_drive_mask.value) & 0x0003) == 0x0003, (
        "SPI transfer 1 did not claim both P8 and P9"
    )

    await measure_spi_transfer("SPI transfer 1")

    # Allow the intentional one-cycle SCLK idle-level handoff to finish.
    for _ in range(3):
        if (int(dut.user_project.sh_drive_mask.value) & 0x0003) == 0:
            break
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

    assert (int(dut.user_project.sh_drive_mask.value) & 0x0003) == 0, (
        "SPI transfer 1 did not release P8/P9 after the SCLK handoff"
    )
    assert (int(dut.uo_out.value) & 0x03) == 0x03, (
        "CPU-latched P8/P9 levels were not restored after SPI transfer 1"
    )

    # --------------------------------------------------------
    # Transfer 2: UART TX, with no SPI clock activity.
    # --------------------------------------------------------
    await wait_busy_high("UART transfer")

    assert (int(dut.user_project.sh_drive_mask.value) & 0x0003) == 0x0002, (
        "UART TX must claim P9 but release P8 to CPU control"
    )
    assert (int(dut.uo_out.value) & 0x01) == 1, (
        "P8 did not retain its CPU-latched high level during UART TX"
    )

    assert (int(csr.sh_cfg.value) & 1) == 1, (
        "Second transfer did not switch to UART configuration"
    )

    # Each UART bit is four system-clock cycles.
    # Check P9 at the centre of each bit and ensure P8 remains static.
    sclk_reference = int(dut.uo_out.value) & 1

    async def uart_advance_and_check_sclk(cycles):
        for _ in range(cycles):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")
            current_sclk = int(dut.uo_out.value) & 1
            assert current_sclk == sclk_reference, (
                "SCLK changed during UART transfer; SPI clock was not "
                "inactive in UART mode"
            )

    await uart_advance_and_check_sclk(2)
    samples = [(int(dut.uo_out.value) >> 1) & 1]

    # Eight data bits, LSB first.
    for _ in range(8):
        await uart_advance_and_check_sclk(4)
        samples.append((int(dut.uo_out.value) >> 1) & 1)

    # Stop bit.
    await uart_advance_and_check_sclk(4)
    samples.append((int(dut.uo_out.value) >> 1) & 1)

    expected = [
        0,                  # Start
        1, 0, 1, 0, 0, 1, 0, 1,  # 0xA5, LSB first
        1,                  # Stop
    ]

    assert samples == expected, (
        f"UART frame mismatch: expected {expected}, got {samples}"
    )

    dut._log.info("UART transfer: exact 0xA5 frame verified; SCLK remained static")

    await wait_busy_low("UART transfer")

    assert (int(dut.user_project.sh_drive_mask.value) & 0x0003) == 0, (
        "UART transfer did not release P8/P9"
    )
    assert (int(dut.uo_out.value) & 0x03) == 0x03, (
        "CPU-latched P8/P9 levels were not restored after UART transfer"
    )

    # --------------------------------------------------------
    # Transfer 3: return to SPI without reset or reload.
    # --------------------------------------------------------
    await wait_busy_high("SPI transfer 2")

    assert (int(csr.sh_cfg.value) & 1) == 0, (
        "Third transfer did not switch back to SPI configuration"
    )

    assert (int(dut.user_project.sh_drive_mask.value) & 0x0003) == 0x0003, (
        "SPI transfer 2 did not reclaim P8/P9"
    )

    await measure_spi_transfer("SPI transfer 2")

    # Allow the intentional one-cycle SCLK idle-level handoff to finish.
    for _ in range(3):
        if (int(dut.user_project.sh_drive_mask.value) & 0x0003) == 0:
            break
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

    assert (int(dut.user_project.sh_drive_mask.value) & 0x0003) == 0, (
        "SPI transfer 2 did not release P8/P9 after the SCLK handoff"
    )
    assert (int(dut.uo_out.value) & 0x03) == 0x03, (
        "CPU-latched P8/P9 levels were not restored after SPI transfer 2"
    )
    await wait_busy_low("SPI transfer 2")

    # Allow the CPU to execute HALT.
    await ClockCycles(dut.clk, 10)

    assert core_done(dut) == 1, "SPI-UART-SPI program did not finish"
    assert core_error(dut) == 0, "SPI-UART-SPI program reported an error"

    dut._log.info(
        "SPI -> UART -> SPI SWITCH TEST PASSED without reset or program reload"
    )


@cocotb.test()
async def test_spi_dynamic_pin_reassignment(dut):
    """Reassign SPI pins between transfers without resetting the device."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x6C03,  # CPU output latch: P8/P9 high.
        0x1228,  # SH_PINS A low byte.
        0x1341,  # SH_PINS A = 0x4128: SCLK=P8, DOUT=P9, DIN=P16.
        0xD230,  # Write SH_PINS A.
        0x1200,  # SPI mode.
        0xD220,  # Write SH_CFG.
        0x1400,  # R2 low byte.
        0x15A5,  # R2 = 0xA500.
        0xC4B8,  # SPI transfer A.

        0x126A,  # SH_PINS B low byte.
        0x1345,  # SH_PINS B = 0x456A: SCLK=P10, DOUT=P11, DIN=P17.
        0xD230,  # Write SH_PINS B.
        0x1400,  # Reload R2 low byte.
        0x15A5,  # Reload R2 high byte.
        0xC4B8,  # SPI transfer B.

        0x0100,  # HALT.
    ]

    await load_and_start(dut, words)

    top = dut.user_project
    shift = top.u_shift
    csr = top.u_csr

    async def wait_for_transfer(description):
        for _ in range(300):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")
            if int(shift.busy_o.value):
                return
        assert False, f"{description}: SHIFT did not start"

    async def monitor_transfer(description, expected_mask, old_mask):
        previous = int(dut.uo_out.value)
        sclk_transitions = 0
        dout_transitions = 0

        assert (int(top.sh_drive_mask.value) & 0xFFFF) == expected_mask, (
            f"{description}: incorrect initial drive mask "
            f"0x{int(top.sh_drive_mask.value):04X}; "
            f"expected 0x{expected_mask:04X}"
        )

        # In both test configurations SCLK is the lower-numbered pin.
        sclk_bit = (expected_mask & -expected_mask).bit_length() - 1
        dout_bit = sclk_bit + 1

        while int(shift.busy_o.value):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            current = int(dut.uo_out.value)
            changed = previous ^ current

            if (changed >> sclk_bit) & 1:
                sclk_transitions += 1
            if (changed >> dout_bit) & 1:
                dout_transitions += 1

            previous = current

            mask = int(top.sh_drive_mask.value)
            assert (mask & old_mask) == 0, (
                f"{description}: old pin assignment unexpectedly claimed"
            )

        assert sclk_transitions >= 15, (
            f"{description}: expected >=15 SCLK transitions, "
            f"observed {sclk_transitions}"
        )
        assert dout_transitions >= 4, (
            f"{description}: expected >=4 DOUT transitions, "
            f"observed {dout_transitions}"
        )

        # SCLK ownership remains asserted for one extra clock to
        # propagate the final idle polarity to the output pin.
        for _ in range(3):
            if int(top.sh_drive_mask.value) == 0:
                break
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

        assert int(top.sh_drive_mask.value) == 0, (
            f"{description}: drive mask did not clear after the SCLK handoff"
        )

        dut._log.info(
            "%s passed: SCLK transitions=%d, DOUT transitions=%d",
            description, sclk_transitions, dout_transitions
        )

    # Configuration A: P8/P9.
    await wait_for_transfer("Configuration A")

    assert int(csr.sh_pins.value) == 0x4128, (
        f"Configuration A readback mismatch: 0x{int(csr.sh_pins.value):04X}"
    )

    await monitor_transfer(
        "Configuration A (P8/P9)",
        expected_mask=0x0003,
        old_mask=0x0000
    )

    # Allow the CPU to execute the SH_PINS reassignment instructions.
    reassigned = False
    for _ in range(300):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        if int(csr.sh_pins.value) == 0x456A:
            reassigned = True
            break

    assert reassigned, (
        f"CPU did not write new SH_PINS value; "
        f"observed 0x{int(csr.sh_pins.value):04X}"
    )

    assert (int(top.sh_drive_mask.value) & 0x0003) == 0, (
        "Old P8/P9 assignment was not released before transfer B"
    )

    # Configuration B: P10/P11.
    await wait_for_transfer("Configuration B")

    assert int(csr.sh_pins.value) == 0x456A, (
        "Configuration B was not active during its transfer"
    )

    await monitor_transfer(
        "Configuration B (P10/P11)",
        expected_mask=0x000C,
        old_mask=0x0003
    )

    await ClockCycles(dut.clk, 10)

    assert core_done(dut) == 1, "Dynamic pin reassignment program did not finish"
    assert core_error(dut) == 0, "Dynamic pin reassignment reported a CPU error"

    dut._log.info("DYNAMIC SPI PIN REASSIGNMENT TEST PASSED")


@cocotb.test()
async def test_spi_exact_programmable_divider_timing(dut):
    """Measure exact SPI half-periods across SH_DIV boundary values."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    # None means use the reset-default SH_DIV value.
    # The expected effective divider is 1 when SH_DIV is written as zero.
    cases = [
        (None, 1, "reset default"),
        (0,    1, "zero clamped to one"),
        (1,    1, "minimum"),
        (3,    3, "intermediate 3"),
        (7,    7, "intermediate 7"),
        (255,  255, "large"),
        (65535, 65535, "maximum"),
    ]

    shift = dut.user_project.u_shift

    for programmed_divider, effective_divider, label in cases:
        words = []

        # Program SH_DIV through the CPU and CSR.
        if programmed_divider is not None:
            words.append(0x1200 | (programmed_divider & 0xFF))

            if programmed_divider > 0xFF:
                words.append(0x1300 | ((programmed_divider >> 8) & 0xFF))

            words.append(0xD210)  # CSRW R1, SH_DIV

        words += [
            0x1228,  # MOVI R1, low byte of SH_PINS
            0x1341,  # MOVI R1, high byte of SH_PINS -> 0x4128
            0xD230,  # CSRW R1, SH_PINS
            0x1400,  # MOVI R2, zero transmit data
            0xC480,  # SHIFT R2, SPI, MSB first, width 1
            0x0100,  # HALT
        ]

        await load_and_start(dut, words)

        # Wait until the one-bit SPI transfer becomes active.
        started = False

        for _ in range(200):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            if int(shift.busy_o.value):
                started = True
                break

        assert started, (
            f"{label}: SPI transfer did not start"
        )

        # SCLK is P8, mapped to uo_out[0].
        previous_sclk = int(dut.uo_out.value) & 1
        transition_cycles = []
        cycle = 0

        # Two transitions are enough to measure one exact half-period.
        # The maximum divider needs 131072 clock cycles for both transitions.
        max_cycles = 2 * (effective_divider + 1) + 20

        for _ in range(max_cycles):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")
            cycle += 1

            current_sclk = int(dut.uo_out.value) & 1

            if current_sclk != previous_sclk:
                transition_cycles.append(cycle)

                if len(transition_cycles) == 2:
                    break

            previous_sclk = current_sclk

        assert len(transition_cycles) == 2, (
            f"{label}: expected two SCLK transitions, "
            f"observed {len(transition_cycles)}"
        )

        measured_half_period = (
            transition_cycles[1] - transition_cycles[0]
        )
        expected_half_period = effective_divider + 1

        assert measured_half_period == expected_half_period, (
            f"{label}: expected SPI half-period "
            f"{expected_half_period} clocks, "
            f"measured {measured_half_period}"
        )

        assert core_error(dut) == 0, (
            f"{label}: core reported an error"
        )

        # For shorter settings, also verify normal transfer completion.
        # The maximum-divider case intentionally stops after two edges.
        if effective_divider != 65535:
            finished = False

            for _ in range(2000):
                if core_done(dut):
                    finished = True
                    break

                await RisingEdge(dut.clk)
                await Timer(1, unit="ns")

            assert finished, (
                f"{label}: one-bit SPI transfer did not finish"
            )

        dut._log.info(
            "SPI DIVIDER PASS: %s, programmed=%s, "
            "effective=%d, measured half-period=%d clocks",
            label,
            str(programmed_divider),
            effective_divider,
            measured_half_period,
        )


@cocotb.test()
async def test_uart_tx_exact_programmable_divider_boundaries(dut):
    """Verify exact UART TX bit periods across SH_DIV boundaries."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    cases = [
        (0,     1,     "zero clamped"),
        (1,     1,     "minimum"),
        (3,     3,     "divider 3"),
        (7,     7,     "divider 7"),
        (255,   255,   "divider 255"),
        (65535, 65535, "maximum"),
    ]

    shift = dut.user_project.u_shift

    for programmed, effective, label in cases:
        words = [
            0x1228,             # SH_PINS low byte
            0x1341,             # SH_PINS high byte -> 0x4128
            0xD230,             # CSRW R1, SH_PINS

            0x1201,             # Asynchronous UART mode
            0xD220,             # CSRW R1, SH_CFG

            0x1200 | (programmed & 0xFF),
        ]

        if programmed > 0xFF:
            words.append(0x1300 | ((programmed >> 8) & 0xFF))

        words += [
            0xD210,             # CSRW R1, SH_DIV
            0x1401,             # R2 = 1
            0xC400,             # SHIFT R2, TX, LSB first, width 1
            0x0100,             # HALT
        ]

        await load_and_start(dut, words)

        started = False
        for _ in range(200):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")
            if int(shift.busy_o.value):
                started = True
                break

        assert started, f"{label}: UART TX did not start"

        bit_period = 2 * (effective + 1)

        # P9 is UART TX and maps to uo_out[1].
        def tx_pin():
            return (int(dut.uo_out.value) >> 1) & 1

        # Start bit centre.
        await ClockCycles(dut.clk, effective + 1)
        await Timer(1, unit="ns")
        samples = [tx_pin()]

        # One data bit, followed by the stop bit.
        await ClockCycles(dut.clk, bit_period)
        await Timer(1, unit="ns")
        samples.append(tx_pin())

        await ClockCycles(dut.clk, bit_period)
        await Timer(1, unit="ns")
        samples.append(tx_pin())

        assert samples == [0, 1, 1], (
            f"{label}: expected start/data/stop [0, 1, 1], "
            f"observed {samples}"
        )

        # Allow the stop bit and subsequent CPU HALT to complete.
        await ClockCycles(dut.clk, effective + 20)

        assert core_done(dut) == 1, (
            f"{label}: UART TX did not complete"
        )
        assert core_error(dut) == 0, (
            f"{label}: UART TX reported an error"
        )

        dut._log.info(
            "UART TX DIVIDER PASS: %s, bit period %d clocks",
            label, bit_period
        )


@cocotb.test()
async def test_uart_rx_exact_programmable_divider_boundaries(dut):
    """Verify UART RX across SH_DIV boundaries using one-bit frames."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    cases = [
        (0,     1,     "zero clamped"),
        (1,     1,     "minimum"),
        (3,     3,     "divider 3"),
        (7,     7,     "divider 7"),
        (255,   255,   "divider 255"),
        (65535, 65535, "maximum"),
    ]

    shift = dut.user_project.u_shift

    for programmed, effective, label in cases:
        words = [
            0x1228,             # SH_PINS low byte
            0x1341,             # SH_PINS high byte -> 0x4128
            0xD230,             # CSRW R1, SH_PINS

            0x1201,             # Asynchronous UART mode
            0xD220,             # CSRW R1, SH_CFG

            0x1200 | (programmed & 0xFF),
        ]

        if programmed > 0xFF:
            words.append(0x1300 | ((programmed >> 8) & 0xFF))

        words += [
            0xD210,             # CSRW R1, SH_DIV
            0x1600,             # R3 = 0
            0xC700,             # SHIFT R3, RX, LSB first, width 1
            0x0100,             # HALT
        ]

        # P8 / uio_in[0] is initially idle-high.
        await load_and_start(dut, words, initial_uio=1)

        started = False
        for _ in range(200):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")
            if int(shift.busy_o.value):
                started = True
                break

        assert started, f"{label}: UART RX did not arm"

        bit_period = 2 * (effective + 1)

        # Drive a complete one-bit UART frame:
        # start=0, data=1, stop=1.
        dut.uio_in.value = 0
        # Account for the two-stage input synchronizer and edge detection.
        await ClockCycles(dut.clk, bit_period + 3)

        dut.uio_in.value = 1
        await ClockCycles(dut.clk, bit_period)

        # Keep the stop bit high and allow the receiver to finish.
        await ClockCycles(dut.clk, bit_period + 10)

        assert core_done(dut) == 1, (
            f"{label}: UART RX did not complete"
        )
        assert core_error(dut) == 0, (
            f"{label}: UART RX reported an error"
        )

        received = reg_value(dut, 3)
        assert received == 1, (
            f"{label}: expected received value 1, "
            f"got 0x{received:04X}"
        )

        dut._log.info(
            "UART RX DIVIDER PASS: %s, bit period %d clocks",
            label, bit_period
        )


@cocotb.test()
async def test_spi_tx_exact_bit_sequence(dut):
    """Verify exact SPI TX data in all four modes and both bit orders."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    # 0x96 is deliberately asymmetric: MSB and LSB sequences differ.
    bit_orders = [
        ("MSB-first", 0x00, 0x96, 0xC4B8,
         [1, 0, 0, 1, 0, 1, 1, 0]),
        ("LSB-first", 0x96, 0x00, 0xC438,
         [0, 1, 1, 0, 1, 0, 0, 1]),
    ]

    for mode, cpol, cpha in [
        (0, 0, 0),
        (1, 0, 1),
        (2, 1, 0),
        (3, 1, 1),
    ]:
        cfg = (cpol << 1) | (cpha << 2)

        for name, low_byte, high_byte, shift_instruction, expected in bit_orders:
            words = [
                0x1207,                 # SH_DIV = 7
                0xD210,                 # CSRW R1, SH_DIV
                0x1200 | cfg,           # SPI CPOL/CPHA configuration
                0xD220,                 # CSRW R1, SH_CFG
                0x1228,                 # SH_PINS low byte
                0x1341,                 # SH_PINS = 0x4128
                0xD230,                 # CSRW R1, SH_PINS
                0x1400 | low_byte,      # R2 low byte
                0x1500 | high_byte,     # R2 high byte
                shift_instruction,     # SHIFT R2, 8 bits
                0x0100,                 # HALT
            ]

            await load_and_start(dut, words, initial_uio=0)

            # Wait until the shift engine has activated SCLK.
            for _ in range(100):
                await RisingEdge(dut.clk)
                await Timer(1, unit="ns")
                if int(dut.user_project.sh_sclk_active.value):
                    break
            else:
                raise AssertionError(
                    f"Mode {mode} {name}: SCLK never became active"
                )

            observed = []
            initial_pins = int(dut.uo_out.value)
            previous_sclk = initial_pins & 1
            previous_dout = (initial_pins >> 1) & 1

            for _ in range(800):
                await RisingEdge(dut.clk)
                await Timer(1, unit="ns")

                pins = int(dut.uo_out.value)
                current_sclk = pins & 1
                dout = (pins >> 1) & 1

                if current_sclk != previous_sclk:
                    leading_edge = current_sclk != cpol

                    # CPHA=0 samples on the leading edge.
                    # CPHA=1 samples the value stable BEFORE the trailing edge.
                    sample_edge = (
                        leading_edge if cpha == 0 else not leading_edge
                    )

                    # Ignore GPIO transitions after the shift engine
                    # releases SCLK ownership at the end of a transfer.
                    sclk_owned = int(
                        dut.user_project.sh_sclk_active.value
                    )

                    if sample_edge and sclk_owned:
                        observed.append(
                            dout if cpha == 0 else previous_dout
                        )

                previous_sclk = current_sclk
                previous_dout = dout

                if core_done(dut):
                    break

            label = f"Mode {mode} {name}"

            assert core_done(dut) == 1, (
                f"{label}: CPU program did not finish"
            )
            assert core_error(dut) == 0, (
                f"{label}: CPU reported an error"
            )
            assert observed == expected, (
                f"{label}: TX mismatch; expected {expected}, "
                f"observed {observed}"
            )

            dut._log.info(
                "%s PASS: CPOL=%d CPHA=%d bits=%s",
                label, cpol, cpha, observed,
            )


@cocotb.test()
async def test_spi_clock_stretch_external_hold_and_release(dut):
    """Verify SPI pauses while external hardware holds SCLK low."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x1201,  # PIN_OD: enable open-drain on UIO0
        0xD200,  # CSRW R1, PIN_OD

        0x1207,  # SH_DIV = 7
        0xD210,  # CSRW R1, SH_DIV

        0x1208,  # SH_CFG: SPI mode, stretch enabled
        0xD220,  # CSRW R1, SH_CFG

        0x1230,  # SH_PINS low byte
        0x1301,  # SH_PINS = 0x0130: SCLK=UIO0, DOUT=UO1, DIN=UI0
        0xD230,  # CSRW R1, SH_PINS

        0x15A5,  # R2 = 0xA500
        0xC4B8,  # SHIFT R2, MSB-first, 8 bits
        0x0100,  # HALT
    ]

    # UIO0 initially HIGH: external device releases the clock.
    await load_and_start(dut, words, initial_uio=0x01)

    project = dut.user_project
    shift = project.u_shift

    # Verify that SHIFT actively drives SCLK LOW through open-drain.
    reached_driven_low = False

    for _ in range(300):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if (
            int(shift.busy_o.value) == 1
            and int(shift.sclk_o.value) == 0
        ):
            reached_driven_low = True
            assert (int(dut.uio_oe.value) & 0x01) == 1, (
                "Open-drain SCLK LOW was not actively driven "
                "by asserting UIO0 output-enable"
            )
            break

    assert reached_driven_low, (
        "SPI never reached an active SCLK-LOW state on UIO0"
    )

    # Wait until the SPI engine releases SCLK HIGH.
    reached_high = False

    for _ in range(300):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if (
            int(shift.busy_o.value) == 1
            and int(shift.sclk_o.value) == 1
            and (int(dut.uio_oe.value) & 0x01) == 0
        ):
            reached_high = True
            break

    assert reached_high, (
        "SPI never reached released SCLK-HIGH state on UIO0"
    )

    # External slave pulls SCLK LOW.
    dut.uio_in.value = 0x00

    # Wait for the two-stage input synchronizer to observe LOW.
    synchronized_low = False

    for _ in range(10):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if ((int(project.in_sync.value) >> 8) & 1) == 0:
            synchronized_low = True
            break

    assert synchronized_low, (
        "External SCLK LOW was not observed by the input synchronizer"
    )

    # Allow several divider periods for the stretch gate to take effect.
    await ClockCycles(dut.clk, 4 * 8 + 8)

    held_sclk = int(shift.sclk_o.value)
    held_phase = int(shift.phase.value)
    held_bits = int(shift.bits_left.value)

    assert held_sclk == 1, (
        "SCLK changed while external hardware was holding it LOW"
    )
    assert int(shift.busy_o.value) == 1, (
        "SPI transfer incorrectly completed during clock stretching"
    )

    # Verify that the complete SPI phase and bit count remain frozen.
    await ClockCycles(dut.clk, 4 * 8 + 8)

    assert int(shift.sclk_o.value) == held_sclk, (
        "Internal SCLK changed during the external hold"
    )
    assert int(shift.phase.value) == held_phase, (
        "SPI phase advanced during clock stretching"
    )
    assert int(shift.bits_left.value) == held_bits, (
        "SPI bit counter advanced during clock stretching"
    )
    assert int(shift.busy_o.value) == 1, (
        "SPI transfer did not remain busy during clock stretching"
    )

    # External device releases SCLK.
    dut.uio_in.value = 0x01

    # The synchronized input should return HIGH and the transfer resume.
    completed = False

    for _ in range(1200):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if core_done(dut):
            completed = True
            break

    assert completed, (
        "SPI transfer did not resume and complete after SCLK release"
    )
    assert core_error(dut) == 0, (
        "CPU reported an error after clock stretching"
    )
    assert int(shift.busy_o.value) == 0, (
        "Shift engine remained busy after transfer completion"
    )

    dut._log.info(
        "SPI CLOCK STRETCH PASS: external LOW held SCLK, "
        "transfer completed despite external SCLK being held LOW."
    )


@cocotb.test()
async def test_spi_clock_stretch_cpol1_external_hold_and_release(dut):
    """Verify CPOL=1 SPI pauses while external hardware holds SCLK low."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x1201,  # PIN_OD: enable open-drain on UIO0
        0xD200,  # CSRW R1, PIN_OD

        0x1207,  # SH_DIV = 7
        0xD210,  # CSRW R1, SH_DIV

        0x120A,  # SH_CFG: SPI mode, CPOL=1, stretch enabled
        0xD220,  # CSRW R1, SH_CFG

        0x1230,  # SH_PINS low byte
        0x1301,  # SH_PINS = 0x0130: SCLK=UIO0, DOUT=UO1, DIN=UI0
        0xD230,  # CSRW R1, SH_PINS

        0x15A5,  # R2 = 0xA500
        0xC4B8,  # SHIFT R2, MSB-first, 8 bits
        0x0100,  # HALT
    ]

    # UIO0 initially HIGH: external device releases the clock.
    await load_and_start(dut, words, initial_uio=0x01)

    project = dut.user_project
    shift = project.u_shift

    # Wait until the SPI engine releases SCLK HIGH.
    reached_high = False

    for _ in range(300):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if (
            int(shift.busy_o.value) == 1
            and int(shift.sclk_o.value) == 1
            and (int(dut.uio_oe.value) & 0x01) == 0
        ):
            reached_high = True
            break

    assert reached_high, (
        "SPI never reached released SCLK-HIGH state on UIO0"
    )

    # External slave pulls SCLK LOW.
    dut.uio_in.value = 0x00

    # Wait for the two-stage input synchronizer to observe LOW.
    synchronized_low = False

    for _ in range(10):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if ((int(project.in_sync.value) >> 8) & 1) == 0:
            synchronized_low = True
            break

    assert synchronized_low, (
        "External SCLK LOW was not observed by the input synchronizer"
    )

    # Allow several divider periods for the stretch gate to take effect.
    await ClockCycles(dut.clk, 4 * 8 + 8)

    held_sclk = int(shift.sclk_o.value)
    held_phase = int(shift.phase.value)
    held_bits = int(shift.bits_left.value)

    assert held_sclk == 1, (
        "SCLK changed while external hardware was holding it LOW"
    )
    assert int(shift.busy_o.value) == 1, (
        "SPI transfer incorrectly completed during clock stretching"
    )

    # Verify that the complete SPI phase and bit count remain frozen.
    await ClockCycles(dut.clk, 4 * 8 + 8)

    assert int(shift.sclk_o.value) == held_sclk, (
        "Internal SCLK changed during the external hold"
    )
    assert int(shift.phase.value) == held_phase, (
        "SPI phase advanced during clock stretching"
    )
    assert int(shift.bits_left.value) == held_bits, (
        "SPI bit counter advanced during clock stretching"
    )
    assert int(shift.busy_o.value) == 1, (
        "SPI transfer did not remain busy during clock stretching"
    )

    # External device releases SCLK.
    dut.uio_in.value = 0x01

    # The synchronized input should return HIGH and the transfer resume.
    completed = False

    for _ in range(1200):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if core_done(dut):
            completed = True
            break

    assert completed, (
        "SPI transfer did not resume and complete after SCLK release"
    )
    assert core_error(dut) == 0, (
        "CPU reported an error after clock stretching"
    )
    assert int(shift.busy_o.value) == 0, (
        "Shift engine remained busy after transfer completion"
    )

    dut._log.info(
        "SPI CPOL=1 CLOCK STRETCH PASS: external LOW held SCLK, "
        "phase and bit count remained frozen, transfer resumed on release."
    )


@cocotb.test()
async def test_spi_clock_stretch_late_phase_long_hold(dut):
    """Verify late-phase SPI stretching during a long external hold."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x1201,  # PIN_OD: enable open-drain on UIO0
        0xD200,  # CSRW R1, PIN_OD

        0x1207,  # SH_DIV = 7
        0xD210,  # CSRW R1, SH_DIV

        0x1208,  # SH_CFG: SPI mode, stretch enabled
        0xD220,  # CSRW R1, SH_CFG

        0x1230,  # SH_PINS low byte
        0x1301,  # SH_PINS = 0x0130: SCLK=UIO0, DOUT=UO1, DIN=UI0
        0xD230,  # CSRW R1, SH_PINS

        0x15A5,  # R2 = 0xA500
        0xC4B8,  # SHIFT R2, MSB-first, 8 bits
        0x0100,  # HALT
    ]

    # UIO0 initially HIGH: external device releases the clock.
    await load_and_start(dut, words, initial_uio=0x01)

    project = dut.user_project
    shift = project.u_shift

    # Wait until the SPI engine releases SCLK HIGH.
    reached_high = False

    for _ in range(300):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if (
            int(shift.busy_o.value) == 1
            and int(shift.sclk_o.value) == 1
            and (int(dut.uio_oe.value) & 0x01) == 0
            and int(shift.bits_left.value) <= 3
        ):
            reached_high = True
            break

    assert reached_high, (
        "SPI never reached released SCLK-HIGH state on UIO0"
    )

    # External slave pulls SCLK LOW.
    dut.uio_in.value = 0x00

    # Wait for the two-stage input synchronizer to observe LOW.
    synchronized_low = False

    for _ in range(10):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if ((int(project.in_sync.value) >> 8) & 1) == 0:
            synchronized_low = True
            break

    assert synchronized_low, (
        "External SCLK LOW was not observed by the input synchronizer"
    )

    # Allow several divider periods for the stretch gate to take effect.
    await ClockCycles(dut.clk, 1000)

    held_sclk = int(shift.sclk_o.value)
    held_phase = int(shift.phase.value)
    held_bits = int(shift.bits_left.value)

    assert held_sclk == 1, (
        "SCLK changed while external hardware was holding it LOW"
    )
    assert int(shift.busy_o.value) == 1, (
        "SPI transfer incorrectly completed during clock stretching"
    )

    # Verify that the complete SPI phase and bit count remain frozen.
    await ClockCycles(dut.clk, 1000)

    assert int(shift.sclk_o.value) == held_sclk, (
        "Internal SCLK changed during the external hold"
    )
    assert int(shift.phase.value) == held_phase, (
        "SPI phase advanced during clock stretching"
    )
    assert int(shift.bits_left.value) == held_bits, (
        "SPI bit counter advanced during clock stretching"
    )
    assert int(shift.busy_o.value) == 1, (
        "SPI transfer did not remain busy during clock stretching"
    )

    # External device releases SCLK.
    dut.uio_in.value = 0x01

    # The synchronized input should return HIGH and the transfer resume.
    completed = False

    for _ in range(1200):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if core_done(dut):
            completed = True
            break

    assert completed, (
        "SPI transfer did not resume and complete after SCLK release"
    )
    assert core_error(dut) == 0, (
        "CPU reported an error after clock stretching"
    )
    assert int(shift.busy_o.value) == 0, (
        "Shift engine remained busy after transfer completion"
    )

    dut._log.info(
        "SPI LATE-PHASE LONG-HOLD PASS: external LOW held SCLK, "
        "phase and bit count remained frozen, transfer resumed on release."
    )


@cocotb.test()
async def test_spi_clock_stretch_disabled_ignores_external_hold(dut):
    """Verify SPI continues when external SCLK is held LOW but stretching is disabled."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x1201,  # PIN_OD: enable open-drain on UIO0
        0xD200,  # CSRW R1, PIN_OD

        0x1207,  # SH_DIV = 7
        0xD210,  # CSRW R1, SH_DIV

        0x1200,  # SH_CFG: SPI mode, stretching disabled
        0xD220,  # CSRW R1, SH_CFG

        0x1230,  # SH_PINS low byte
        0x1301,  # SH_PINS = 0x0130: SCLK=UIO0, DOUT=UO1, DIN=UI0
        0xD230,  # CSRW R1, SH_PINS

        0x15A5,  # R2 = 0xA500
        0xC4B8,  # SHIFT R2, MSB-first, 8 bits
        0x0100,  # HALT
    ]

    # UIO0 initially HIGH: external device releases the clock.
    await load_and_start(dut, words, initial_uio=0x01)

    project = dut.user_project
    shift = project.u_shift

    # Wait until the SPI engine releases SCLK HIGH.
    reached_high = False

    for _ in range(300):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if (
            int(shift.busy_o.value) == 1
            and int(shift.sclk_o.value) == 1
            and (int(dut.uio_oe.value) & 0x01) == 0
            and int(shift.bits_left.value) <= 3
        ):
            reached_high = True
            break

    assert reached_high, (
        "SPI never reached released SCLK-HIGH state on UIO0"
    )

    # External slave pulls SCLK LOW.
    dut.uio_in.value = 0x00

    # Wait for the two-stage input synchronizer to observe LOW.
    synchronized_low = False

    for _ in range(10):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if ((int(project.in_sync.value) >> 8) & 1) == 0:
            synchronized_low = True
            break

    assert synchronized_low, (
        "External SCLK LOW was not observed by the input synchronizer"
    )

    # With stretching disabled, the internal engine must keep advancing.
    bits_before = int(shift.bits_left.value)
    phase_before = int(shift.phase.value)

    await ClockCycles(dut.clk, 100)

    bits_after = int(shift.bits_left.value)
    phase_after = int(shift.phase.value)

    assert (
        bits_after < bits_before or phase_after != phase_before
    ), (
        "SPI phase and bit counter did not advance with stretching disabled"
    )

    assert int(dut.uio_in.value) & 0x01 == 0, (
        "External SCLK was unexpectedly released during the test"
    )

    # Keep the external clock LOW and wait for the transfer to finish.
    completed = False

    for _ in range(800):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if core_done(dut):
            completed = True
            break

    assert completed, (
        "SPI did not complete while external SCLK was held LOW "
        "with stretching disabled"
    )
    assert core_error(dut) == 0, (
        "CPU reported an error with stretching disabled"
    )
    assert int(shift.busy_o.value) == 0, (
        "Shift engine remained busy after completion"
    )
    assert int(dut.uio_in.value) & 0x01 == 0, (
        "External SCLK was not held LOW through transfer completion"
    )

    dut._log.info(
        "SPI STRETCH-DISABLED PASS: external LOW held SCLK, "
        "phase and bit count remained frozen, transfer resumed on release."
    )


@cocotb.test()
async def test_spi_clock_stretch_multiple_transfer_positions(dut):
    """Verify SPI stretching at early, middle, and late bit positions."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x1201,
        0xD200,
        0x1207,
        0xD210,
        0x1208,
        0xD220,
        0x1230,
        0x1301,
        0xD230,
        0x15A5,
        0xC4B8,
        0x0100,
    ]

    await load_and_start(dut, words, initial_uio=0x01)

    project = dut.user_project
    shift = project.u_shift

    # Exercise three distinct positions in the same eight-bit transfer.
    hold_positions = [7, 4, 2]

    for target_bits in hold_positions:
        reached_position = False

        for _ in range(300):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            if (
                int(shift.busy_o.value) == 1
                and int(shift.sclk_o.value) == 1
                and (int(dut.uio_oe.value) & 0x01) == 0
                and int(shift.bits_left.value) == target_bits
            ):
                reached_position = True
                break

        assert reached_position, (
            f"SPI did not reach released HIGH at "
            f"{target_bits} bits remaining"
        )

        # External device pulls SCLK LOW.
        dut.uio_in.value = 0x00

        synchronized_low = False

        for _ in range(10):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            if ((int(project.in_sync.value) >> 8) & 1) == 0:
                synchronized_low = True
                break

        assert synchronized_low, (
            f"External LOW was not synchronized at "
            f"{target_bits} bits remaining"
        )

        # Allow the stretch gate to take effect.
        await ClockCycles(dut.clk, 16)

        held_sclk = int(shift.sclk_o.value)
        held_phase = int(shift.phase.value)
        held_bits = int(shift.bits_left.value)

        assert held_sclk == 1, (
            f"SCLK changed during hold at {target_bits} bits remaining"
        )
        assert held_bits == target_bits, (
            f"Bit count changed before hold at {target_bits} bits remaining"
        )
        assert int(shift.busy_o.value) == 1, (
            "SPI completed unexpectedly during external hold"
        )

        # Keep the external clock LOW for 64 more system-clock cycles.
        await ClockCycles(dut.clk, 64)

        assert int(shift.sclk_o.value) == held_sclk, (
            f"SCLK changed during hold at {target_bits} bits remaining"
        )
        assert int(shift.phase.value) == held_phase, (
            f"Phase advanced during hold at {target_bits} bits remaining"
        )
        assert int(shift.bits_left.value) == held_bits, (
            f"Bit counter advanced during hold at {target_bits} bits remaining"
        )
        assert int(shift.busy_o.value) == 1, (
            "SPI stopped being busy during external hold"
        )

        # Release SCLK and wait for the synchronizer to observe HIGH.
        dut.uio_in.value = 0x01

        synchronized_high = False

        for _ in range(10):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            if ((int(project.in_sync.value) >> 8) & 1) == 1:
                synchronized_high = True
                break

        assert synchronized_high, (
            f"External HIGH was not synchronized after "
            f"hold at {target_bits} bits remaining"
        )

    # The transfer must finish after all three hold-and-release cycles.
    completed = False

    for _ in range(1200):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if core_done(dut):
            completed = True
            break

    assert completed, (
        "SPI did not complete after multiple external clock holds"
    )
    assert core_error(dut) == 0, (
        "CPU reported an error after multiple clock-stretch events"
    )
    assert int(shift.busy_o.value) == 0, (
        "Shift engine remained busy after completion"
    )

    dut._log.info(
        "SPI MULTI-POSITION STRETCH PASS: early, middle, and late "
        "holds all froze the transfer and allowed successful recovery."
    )


@cocotb.test()
async def test_spi_clock_stretch_variable_hold_durations(dut):
    """Verify SPI stretching across short, medium, and long external holds."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    words = [
        0x1201,
        0xD200,
        0x1207,
        0xD210,
        0x1208,
        0xD220,
        0x1230,
        0x1301,
        0xD230,
        0x15A5,
        0xC4B8,
        0x0100,
    ]

    await load_and_start(dut, words, initial_uio=0x01)

    project = dut.user_project
    shift = project.u_shift

    hold_cases = [
        (7, 1),
        (4, 19),
        (2, 257),
    ]

    for target_bits, hold_cycles in hold_cases:
        reached_position = False

        for _ in range(300):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            if (
                int(shift.busy_o.value) == 1
                and int(shift.sclk_o.value) == 1
                and (int(dut.uio_oe.value) & 0x01) == 0
                and int(shift.bits_left.value) == target_bits
            ):
                reached_position = True
                break

        assert reached_position, (
            f"SPI did not reach released HIGH at "
            f"{target_bits} bits remaining"
        )

        dut.uio_in.value = 0x00

        synchronized_low = False

        for _ in range(10):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            if ((int(project.in_sync.value) >> 8) & 1) == 0:
                synchronized_low = True
                break

        assert synchronized_low, (
            f"External LOW was not synchronized at "
            f"{target_bits} bits remaining"
        )

        # Allow the stretch gate to take effect before measuring the hold.
        await ClockCycles(dut.clk, 4)

        held_sclk = int(shift.sclk_o.value)
        held_phase = int(shift.phase.value)
        held_bits = int(shift.bits_left.value)

        assert held_sclk == 1, (
            f"SCLK changed before hold at {target_bits} bits remaining"
        )
        assert held_bits == target_bits, (
            f"Bit count changed before hold at {target_bits} bits remaining"
        )
        assert int(shift.busy_o.value) == 1, (
            "SPI completed unexpectedly during external hold"
        )

        await ClockCycles(dut.clk, hold_cycles)

        assert int(shift.sclk_o.value) == held_sclk, (
            f"SCLK changed during {hold_cycles}-cycle hold"
        )
        assert int(shift.phase.value) == held_phase, (
            f"Phase advanced during {hold_cycles}-cycle hold"
        )
        assert int(shift.bits_left.value) == held_bits, (
            f"Bit counter advanced during {hold_cycles}-cycle hold"
        )
        assert int(shift.busy_o.value) == 1, (
            f"SPI stopped being busy during {hold_cycles}-cycle hold"
        )

        dut.uio_in.value = 0x01

        synchronized_high = False

        for _ in range(10):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            if ((int(project.in_sync.value) >> 8) & 1) == 1:
                synchronized_high = True
                break

        assert synchronized_high, (
            f"External HIGH was not synchronized after "
            f"{hold_cycles}-cycle hold"
        )

    completed = False

    for _ in range(1200):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        if core_done(dut):
            completed = True
            break

    assert completed, (
        "SPI did not complete after variable-duration external holds"
    )
    assert core_error(dut) == 0, (
        "CPU reported an error after variable-duration clock stretching"
    )
    assert int(shift.busy_o.value) == 0, (
        "Shift engine remained busy after completion"
    )

    dut._log.info(
        "SPI VARIABLE-DURATION STRETCH PASS: "
        "1, 19, and 257-cycle holds recovered successfully."
    )


@cocotb.test()
async def test_spi_clock_stretch_cpha1_both_polarities(dut):
    """Verify CPHA=1 stretching for SPI modes 1 and 3."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    project = dut.user_project
    shift = project.u_shift

    for cfg, mode_name in [
        (0x120C, "mode 1 (CPOL=0, CPHA=1)"),
        (0x120E, "mode 3 (CPOL=1, CPHA=1)"),
    ]:
        words = [
            0x1201,
            0xD200,
            0x1207,
            0xD210,
            cfg,
            0xD220,
            0x1230,
            0x1301,
            0xD230,
            0x15A5,
            0xC4B8,
            0x0100,
        ]

        await load_and_start(dut, words, initial_uio=0x01)

        reached_high = False

        for _ in range(400):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            if (
                int(shift.busy_o.value) == 1
                and int(shift.sclk_o.value) == 1
                and (int(dut.uio_oe.value) & 0x01) == 0
            ):
                reached_high = True
                break

        assert reached_high, (
            f"SPI {mode_name}: did not reach released SCLK HIGH"
        )

        # External device pulls SCLK LOW.
        dut.uio_in.value = 0x00

        synchronized_low = False

        for _ in range(10):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            if ((int(project.in_sync.value) >> 8) & 1) == 0:
                synchronized_low = True
                break

        assert synchronized_low, (
            f"SPI {mode_name}: external LOW was not synchronized"
        )

        # Allow the stretch gate to take effect.
        await ClockCycles(dut.clk, 40)

        held_sclk = int(shift.sclk_o.value)
        held_phase = int(shift.phase.value)
        held_bits = int(shift.bits_left.value)

        assert held_sclk == 1, (
            f"SPI {mode_name}: SCLK changed during external hold"
        )
        assert int(shift.busy_o.value) == 1, (
            f"SPI {mode_name}: transfer stopped during external hold"
        )

        await ClockCycles(dut.clk, 128)

        assert int(shift.sclk_o.value) == held_sclk, (
            f"SPI {mode_name}: SCLK changed during hold"
        )
        assert int(shift.phase.value) == held_phase, (
            f"SPI {mode_name}: phase advanced during hold"
        )
        assert int(shift.bits_left.value) == held_bits, (
            f"SPI {mode_name}: bit count advanced during hold"
        )
        assert int(shift.busy_o.value) == 1, (
            f"SPI {mode_name}: transfer did not remain busy"
        )

        # External device releases SCLK.
        dut.uio_in.value = 0x01

        completed = False

        for _ in range(1200):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            if core_done(dut):
                completed = True
                break

        assert completed, (
            f"SPI {mode_name}: transfer did not resume after release"
        )
        assert core_error(dut) == 0, (
            f"SPI {mode_name}: CPU reported an error"
        )
        assert int(shift.busy_o.value) == 0, (
            f"SPI {mode_name}: shift engine remained busy"
        )

        dut._log.info(
            f"SPI CPHA=1 STRETCH PASS: {mode_name}"
        )

    dut._log.info(
        "SPI CPHA=1 STRETCH PASS: both CPOL polarities verified."
    )
