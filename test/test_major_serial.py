import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge, Timer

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
    """Verify SPI transfers at 1, 4, 8, 12 and 16 bits."""

    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())

    test_value = 0xA5C3

    for width in [1, 4, 8, 12, 16]:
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
    """Verify external reset terminates an active SPI transfer."""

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

    started = False
    for _ in range(200):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        if int(shift.busy_o.value):
            started = True
            break

    assert started, "SPI transfer did not start"

    await ClockCycles(dut.clk, 40)

    assert int(shift.busy_o.value) == 1, (
        "SPI transfer completed before reset"
    )

    dut._log.info("SPI active; asserting external reset")

    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)

    assert int(shift.busy_o.value) == 0, (
        "SPI shift engine remained busy during reset"
    )
    assert int(shift.state.value) == 0, (
        "SPI shift engine did not return to IDLE during reset"
    )
    assert int(shift.sclk_active_o.value) == 0, (
        "SPI clock remained active during reset"
    )
    assert int(shift.dout_active_o.value) == 0, (
        "SPI data output remained active during reset"
    )

    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 12)

    assert int(shift.busy_o.value) == 0, (
        "SPI shift engine restarted unexpectedly after reset release"
    )
    assert int(core.busy_o.value) == 0, (
        "I/O core restarted unexpectedly after reset release"
    )

    dut._log.info(
        "SPI RESET PASS: external reset terminated the active transfer "
        "and the design remained idle after reset release"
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
async def test_shift_invalid_din_pin(dut):
    """Invalid DIN pin P24 must fail-stop an RX SHIFT."""
    # SCLK=P8, DOUT=P9, DIN=P24
    await run_pin_configuration_error(dut, 0x6128, 0xC738)


@cocotb.test()
async def test_shift_reserved_sclk_pin(dut):
    """Reserved SCLK pin P15 must fail-stop a TX SHIFT."""
    # SCLK=P15, DOUT=P9, DIN=P16
    await run_pin_configuration_error(dut, 0x412F, 0xC438)


@cocotb.test()
async def test_shift_duplicate_output_pins(dut):
    """Assigning SCLK and DOUT to P8 must fail-stop a TX SHIFT."""
    # SCLK=P8, DOUT=P8, DIN=P16
    await run_pin_configuration_error(dut, 0x4108, 0xC438)
