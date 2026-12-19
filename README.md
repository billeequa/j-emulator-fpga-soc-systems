# J-Emulator

A standalone simulator for FPGA logic, processor software and external systems. Draw a design in a local browser or build it with Python and the command line. Save the project with its device profiles, then run the same experiment headlessly.

**Status — specification stage.** This repository contains the proposed design and acceptance criteria. The commands in the specification describe planned behavior.

## [System specification](SPEC.md)

- [Project structure and device profiles](SPEC.md#3-projects-devices-and-workspaces)
- [Typed interfaces](SPEC.md#4-components-and-typed-interconnection) and [independent clocks](SPEC.md#5-virtual-time-and-execution)
- [Digital hardware and Verilog](SPEC.md#6-digital-hardware), [processor and registers](SPEC.md#7-processor-and-shared-registers), and [physical models](SPEC.md#8-physical-systems)
- [Browser, CLI and Python workflows](SPEC.md#9-user-interfaces-and-automation)
- [Acceptance tests](SPEC.md#11-acceptance-tests) and [implementation sequence](SPEC.md#12-implementation-sequence)

The planned baseline uses C11 and the Python standard library. Browser assets ship locally. The first release runs native C with modeled timing. ARM instruction emulation and synthesizable Verilog export are longer-term goals.
