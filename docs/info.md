# Programmable Protocol Emulator

## How it works

The Programmable Protocol Emulator is a programmable, CPU-driven digital I/O engine. Instead of implementing one fixed peripheral in hardware, it loads a small program and uses that program to control the Tiny Tapeout I/O pins. The same hardware can therefore generate or receive several serial protocols and timing patterns.

The design is organized into four main parts:

1. **SPI program loader and instruction memory.** The host loads 16-bit instruction words through the dedicated loader SPI interface. The loader checks frame format and CRC, validates commands and addresses, and controls program commit and execution. The 256-word by 16-bit instruction memory is implemented with the IHP SRAM macro in the physical design. Simulation uses the supplied behavioral SRAM model.
2. **Execution engine and control/status registers.** The I/O core fetches and executes the loaded program. Control/status registers configure the serial engine, pin selection, clock division, and output behavior. Program execution can be started and stopped through the loader control interface.
3. **Programmable shift engine and timing.** The shift engine serializes and samples data using programmable clock polarity, phase, transfer width, and divider settings. It supports SPI-style transfers, UART-style serial transfers, and I²C-style open-drain transfers, including clock-stretch handling where configured. A timer and delay logic provide additional timing control.
4. **Pin control and ownership.** Pin mapping selects the physical I/O pins used by a transfer. Direction and open-drain logic control bidirectional pins, while ownership logic prevents conflicting drivers. Output latches provide software-controlled pin levels. The loader interface uses the dedicated input pins; the protocol engine uses the protocol input, output, and bidirectional pins listed in `info.yaml`.

The top-level module is `tt_um_protoemu_top`. The design runs from the 50 MHz Tiny Tapeout clock. The loader status/MISO output is multiplexed with the I/O-engine busy indication as documented by the top-level interface.

## How to test

### RTL simulation

The repository includes a Cocotb testbench in the `test/` directory. It drives the external loader and protocol pins, loads programs, and checks the resulting pin behavior and status. The test suite covers loader framing and CRC checks, memory bounds and protection, program commit/start/stop/reset, instruction execution, UART, SPI, I²C, open-drain operation, pin ownership, timer/delay behavior, and memory integrity.

With Icarus Verilog, Cocotb, and the IHP SRAM simulation model available, run the complete RTL regression from the repository root:

```sh
cd test
make
```

The testbench writes simulator output and an FST waveform under the test build/output directories. The waveform can be inspected with GTKWave:

```sh
gtkwave tb.fst
```

The recorded verification report in [verification.md](verification.md) summarizes the functional regression, formal checks, and lint results for the corresponding RTL revision. The documented 153-test result is a recorded run, not a guarantee that every possible program or pin sequence has been tested.

### Gate-level simulation and physical-design checks

Gate-level simulation is run by the repository's GitHub Actions GDS workflow after the physical-design flow produces the gate-level netlist. It uses the IHP standard-cell models and the behavioral SRAM model. Since the synthesized netlist is flattened and optimized, the gate-level test run is limited to external-interface smoke tests; tests that probe internal RTL hierarchy are run in RTL simulation instead.

The GDS workflow also performs the configured physical-design checks. Check the individual workflow job results and artifacts for the exact status of synthesis, timing, routing, DRC, LVS, and gate-level simulation. A successful RTL regression alone does not establish physical-design signoff.

## External hardware

No external peripheral module is required. A host controller is needed to load and control programs through the loader SPI pins. External devices can be connected to the protocol input, output, and bidirectional pins when exercising the programmed interface.
