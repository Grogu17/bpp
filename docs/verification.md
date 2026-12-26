# Verification Report

## Project

**Programmable Protocol Emulator** — Tiny Tapeout / Jane Street Protocol Emulator competition

This document summarizes the functional simulation and formal-verification work recorded for this RTL revision. The formal harnesses and SymbiYosys configuration files are maintained under `formal/`.

## Verification summary

| Verification activity | Recorded result |
|---|---:|
| Cocotb functional regression | **153 tests passed** |
| Canonical formal-configuration audit | **26 configurations passed; 0 missing or non-PASS** |
| Verilator full-hierarchy lint | **Exit status 0** |
| `git diff --check` at the final RTL cleanup commit | **Clean** |

These are results from the recorded verification runs; they are not a claim that every possible input sequence or complete chip-level behavior has been exhaustively proven.

## Formal verification

The repository contains formal harnesses, proof configurations, and supporting source files under `formal/`. The tracked material covers the following blocks and properties:

- Clock-divider delay behavior.
- Pin direction and open-drain control.
- Input synchronizer edge detection.
- IO core control-flow and state behavior.
- IO CSR and register behavior.
- Instruction-memory behavior and memory write protection.
- Load/execute control, including CPU-related control.
- Output latch behavior.
- Pin mapping and pin ownership, including the P15 mapping update.
- Reset synchronization.
- Shift-engine behavior.
- SPI-loader command decoding and related loader behavior.
- Timer-counter behavior.
- Top-level memory write protection.

The SPI loader directory also contains a physical-interface cover configuration. Cover/reachability results demonstrate that selected scenarios can be reached; they should not be described as exhaustive proofs of every physical SPI transaction.

### Formal toolchain recorded for the verification environment

- Yosys: `0.72+113`
- SymbiYosys (SBY): `0.72`
- Boolector: `3.2.4`
- Z3: `4.15.5`

The main proof runs used SymbiYosys with SMT-based formal engines, including Boolector. Individual `.sby` files define their own engines, depths, source lists, and task modes; consult those files for the exact setup of each proof.

### Reproducing formal runs

From the repository root, inspect the tracked configurations under `formal/` and invoke the relevant SymbiYosys configuration with the installed SBY version. For example, a top-level configuration can be run with:

```sh
sby -f formal/clk_div_delay.sby
```

Some proof areas have multiple configurations or dedicated subdirectories (for example, IO-core variants and SPI-loader cover tasks). Run the specific configuration corresponding to the property you want to reproduce. Formal runs generate temporary result directories and logs; these generated outputs are not required to be committed because the harnesses and configurations are version-controlled.

## Functional simulation

The Cocotb regression recorded **153 passing tests**. The tested areas include:

- Loader framing, CRC, commands, address bounds, read alignment, commit/start/stop, reset, and write protection.
- CPU instruction behavior, including branches and illegal instruction handling.
- UART transmit/receive, back-to-back transfers, stop/abort behavior, and divider settings.
- SPI modes, transfer widths, clock stretching, dynamic pin selection, and pin ownership interactions.
- I2C open-drain behavior, START/STOP, ACK, multi-byte transfers, repeated START, and clock stretching.
- Timer operation during SHIFT, delay behavior, reset/fetch handling, and memory integrity.
- Pin-controller behavior, including P15 SCLK mapping and open-drain output release.

The recorded final regression used Cocotb `2.1.0` with Icarus Verilog `12.0`.

## Lint

The final full-hierarchy Verilator lint run completed with exit status 0 and elaborated 18 modules. Remaining warnings were reviewed as intentional:

- Blocking assignments to procedural temporary variables inside sequential logic.
- The reset synchronizer's asynchronous-assert / synchronous-release reset structure.

The reviewed run reported no `UNUSEDSIGNAL`, `WIDTHTRUNC`, `WIDTHEXPAND`, or `PINCONNECTEMPTY` warnings.

## Scope and limitations

- Formal results apply to the properties, assumptions, abstractions, and parameterizations encoded in each harness. They do not establish correctness outside those models.
- A passing cover task establishes reachability of its cover targets, not universal correctness.
- Module-level proofs are not a substitute for full-chip equivalence, gate-level verification, timing closure, physical-design checks, or Tiny Tapeout precheck.
- Cocotb tests provide simulation coverage of the scenarios implemented in the testbench; 153 passing tests do not imply exhaustive state-space coverage.
- Synthesis, area feasibility, timing analysis, and physical implementation must be reported separately once those stages have been run.

## Repository evidence

The reproducible proof inputs are the tracked files in `formal/`, including the `.sby` configurations and corresponding formal harnesses. Generated solver work directories, temporary models, databases, and simulation build directories are intentionally excluded from the source-of-truth verification inputs.
