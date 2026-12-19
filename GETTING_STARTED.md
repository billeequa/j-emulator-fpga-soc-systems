# Getting Started with JEFSS (J-Emulator)

Welcome to **JEFSS ("Jeeves")** — a standalone simulator and visual editor for **FPGA hardware**, **embedded C software**, and **physical/RF environments** running together on one shared virtual clock.

You don't need Vivado, Quartus, MATLAB, pip packages, or any build step. Every JEFSS project is just an ordinary folder containing a `project.json` wiring file and regular `.v` (Verilog), `.c` (C), and `.py` (Python) files.

---

## 1. The 30-Second Mental Model

A JEFSS project connects up to **four workspaces** on one canvas (each color-coded):

| Color | Workspace | What lives here |
|---|---|---|
| Purple | **System** | Clocks (`clock`) and boot resets (`power_reset`) |
| Green | **FPGA** | Digital logic blocks (counters, registers, RAM, FIFO, fixed-point DSP, streaming FFT/FIR, UART/SPI, and your own Verilog `.v` modules) |
| Blue | **Processor** | Timed embedded C tasks (`processor_mmio`) or external TCP software reading/writing FPGA registers over a modeled bus |
| Amber | **Environment** | Real-valued physics, continuous-time integrators/ODEs, RF signal generators, ADCs/DACs, noise, and Python/C models |

All blocks share **one exact virtual clock** (measured in picoseconds: `ps`, `ns`, `us`, `ms`, `s`). When two clocks or registers share a rising edge, every block samples the **old** values before the edge and commits its **new** outputs together — just like real synchronous hardware.

---

## 2. How to Start JEFSS (No Terminal Needed)

### On Windows (easiest)
1. Open the `jefss` folder in File Explorer.
2. Double-click **`start_web.bat`**.
3. Your browser automatically opens **`http://127.0.0.1:8765`**.
4. Leave the black console window open while you work; press **`Ctrl+C`** in it (or close it) when you're done.

**Handy Windows tips:**
- **Desktop shortcut:** Right-click `start_web.bat` → **Show more options → Send to → Desktop (create shortcut)**.
- **Open a specific project:** Drag-and-drop any project folder (like `examples\rf_lab`) onto `start_web.bat`.

### On macOS / Linux
Run:
```sh
./start_web.sh
```

### From any terminal
```sh
python -m jem serve --open
```

> **Where does the default project live?**  
> Running with no folder automatically creates and opens **`workspace/demo`**. The `workspace/` folder is git-ignored, so anything you build or clone there won't mess up Git or the built-in examples.

---

## 3. Tour of the Web Editor

Here is what every area on the screen does:

```text
+-------------------------------------------------------------------------+
| Header: J-Emulator [vX.Y.Z] | Undo Redo Reload Save Validate Group Auto |
|         [x] Trust code | [>] Run | Reset | Preferences                  |
+-------------------------------------------------------------------------+
| [Read-only banner when viewing examples/ -> "Clone to workspace"]       |
+---------------+-------------------------------------+-------------------+
| LEFT SIDEBAR  | CENTER: View Tabs (System/FPGA/...) | RIGHT SIDEBAR     |
| [Explorer |   | +-----------------------+---------+ | - Inspector       |
|  Blocks]      | |   Schematic Canvas    | DRAWER  | |   (node params,   |
| - Projects    | |   (2D scrollbars,     | EDITOR  | |    wires, open    |
|   - Workspace | |    Ctrl+Scroll zoom,  | (.v/.c/ | |    source)        |
|   - Examples  | |    pinned -/+/Fit)    |  .py/   | | - Devices         |
| - Files       | +-----------------------+---------+ |   (FPGA budgets)  |
|   (+ File)    | BOTTOM: Signal Explorer             | - Memory Maps     |
|               | - Compact scrollable signal list +  |                   |
|               |   live waveform plot & Step/Run     |                   |
|               | - Debug & reproduce (breakpoints)   |                   |
|               | - Mathematical instruments (FFT/etc)|                   |
+---------------+-------------------------------------+-------------------+
| Footer: Status message                                  Saved / Unsaved |
+-------------------------------------------------------------------------+
```

### A. Left Sidebar (`Explorer` & `Blocks` tabs)
- **`Explorer` tab:**
  - **Projects:** Click any project under **Workspace** (editable) or **Examples (read-only)** to switch to it immediately.
    - Click **`+ New`** to create a fresh project in `workspace/` (either a starter `Counter demo` or a `Blank project`).
    - Click **`Clone`** (or the amber banner's **`Clone to workspace to edit`** button on any example) to make your own editable copy in `workspace/`.
  - **Files:** Shows every authored file in the current project (`project.json`, `src/fpga/*.v`, `src/processor/*.c`, `src/environment/*.py`, `components/*.json`, `layouts/*.json`, `experiments/*`, `targets/*`).
    - Click any file to open it in the **Drawer Editor**.
    - Click **`+ File`** to create a new Verilog, C, Python, or JSON file (comes with starter boilerplate!).
- **`Blocks` tab:**
  - Browse over 80 built-in blocks organized into collapsible functional categories (alphabetized inside each category), or type in **Find a block…** to filter instantly. Click a block to add it to the canvas.

### B. Center Schematic Canvas
- **Filter tabs (`System`, `FPGA`, `Processor`, `Environment`):** Filter the view to one domain, or stay on `System` to see everything connected together.
- **Move blocks:** Drag any block by its title bar.
  - Moving blocks or clicking **`Auto layout`** only changes visual positions — saving a layout-only edit **will not reset** your running simulation time or register values!
- **Connect wires:**
  1. Click an **output pin** (green circle on the right side of a block) — it highlights blue.
  2. Click an **input pin** (circle on the left side of another block).
  3. *(Optional)* To wire a specific slice of bits (e.g., bits 7 down to 4, or bit 0), type `7..4` or `0` into **`Bit range`** before clicking the pin.
- **Scroll & Zoom:** Pan in both directions with the horizontal and vertical scrollbars. Hold **`Ctrl+Scroll`** over the canvas to zoom smoothly around the cursor (without zooming the rest of the browser), or use the pinned **`−` / `100%` / `+` / `Fit`** controls in the bottom-right corner of the canvas.
- **Preferences & Themes:** Click **`Preferences`** in the top ribbon to switch between 6 color themes (*Midnight Slate*, *Obsidian Dark*, *Nordic Frost*, *Solarized Dark*, *CAD Blueprint*, and *Paper Light*), choose curved or orthogonal (`90°`) wires, toggle the canvas dot grid, or change the default **Trust code** setting.

### C. Side-by-Side Drawer Editor
- Opens on the right side of the canvas whenever you click a file in the **Files** tree or click **`Open source in drawer`** on a block in the Inspector.
- You can view or edit Verilog, C, Python, and JSON right next to your schematic.
- Press **`Tab`** to insert 2 spaces, **`Ctrl+S`** to save the file, and **`Esc`** to close.
- When you save a code file that affects simulation behavior (like `.v`, `.c`, or `.py`), JEFSS automatically invalidates the old compiled simulation so you never accidentally run stale code.

### D. Right Sidebar (`Inspector`, `Devices`, `Memory Maps`) & Top-Bar `Trust code`
- **Inspector:** Click any block on the canvas to:
  - Edit its **Parameters (JSON)** and click **`Apply parameters`**.
  - Click **`IP parameter reference`** to see all valid parameter names, types, ports, and notes for that block type without reading any docs!
  - Disconnect individual wires (`×`) or **`Remove component`**.
  - For a `subsystem` block, click **`Open subsystem diagram`** to step inside and edit its internal circuit (click **`Back to project`** in the top bar when done).
- **Devices:** Pick an FPGA target profile (`unconstrained`, `small`, `medium`, `large`, or real device profiles like `cyclone-v-sx-c6` / `artix7-xc7a35t`) and click **`Validate`** in the top bar to see estimated logic, registers, DSPs, RAM blocks, and clock domains.
- **Memory Maps:** Shows bus addresses mapped to FPGA registers (e.g., `0x1000 -> control`). Click **`Inspect registers`** to see live register values and bus transaction history.
- **`Trust code` toggle (top toolbar):**  
  Enabled by default in the browser UI (configurable in **Preferences**) so reviewed `.c`, `.py`, and TCP models (such as `mmio`, `mixed`, `dynamics`, `control_loop`) run immediately when you click **Run**. Uncheck it whenever you want to inspect an untrusted project without executing imported code.

### E. Bottom Panel (`Signal Explorer`, `Debug`, `Mathematical Instruments`)
- **Signal Explorer:**
  - Set **`Duration`** (e.g., `100ns`, `10us`, `1ms`), optional **`Sample interval`** (leave blank to record every event), and pick a **`Clock`** for single-stepping.
  - Click **`Run`** (play triangle) to advance by `Duration`, or **`Step edge`** to advance one rising edge of the chosen clock.
  - Use the compact, scrollable, alphabetized signal list on the left (with instant search filter and **`All`** / **`None`** buttons) to choose which signals to plot on the waveform canvas.
- **Debug and reproduce** *(click to expand)*:
  - **`Run until`**: Run until a condition triggers (e.g., `count` `eq` `5`, or `clk` `rising`) without manually stepping.
  - **`Inspect state`**: Peek into a block's internal storage words (RAM contents, FIFO pointers, task state).
  - **`Checkpoint` / `Restore`**: Freeze the exact simulation state to a named file under `runs/` and jump back to it later.
  - **`Start recording` / `Save recording` / `Save manifest`**: Record external callback exchanges for deterministic offline replay.
- **Mathematical instruments** *(click to expand)*:
  - Click **`Load`** on any saved plot (like `spectrum`, `psd`, `rf_scope`, `response`) or build your own JSON instrument definition and click **`Add binding`**.
  - **`Acquire and plot`** runs the simulation for the instrument's grid and plots the result (scroll wheel to zoom, click canvas for a readout cursor).
  - **`Analyze last capture`** re-evaluates different math/expressions on the data you already captured without advancing virtual time.
  - **`Stream to disk`** writes huge captures (up to millions of samples) to compact seekable binary `.jemtrace` files in `runs/traces/`.

### F. Keyboard Shortcuts

| Shortcut | Action |
|---|---|
| `Ctrl+S` (or `Cmd+S`) | Save active file (when editing in drawer) or save project |
| `Ctrl+Z` (or `Cmd+Z`) | Undo last schematic edit (up to 50 steps) |
| `Ctrl+Y` or `Ctrl+Shift+Z` | Redo schematic edit |
| `Delete` / `Backspace` | Remove currently selected block (undoable with `Ctrl+Z`) |
| `Esc` | Cancel wire in progress, or close unmodified file drawer |
| `Tab` (inside drawer) | Insert 2-space indent |

---

## 4. Hands-On Walkthroughs (Try These First!)

### Walkthrough 1: Run, Edit, and Undo in `workspace/demo` (2 minutes)
1. Launch `start_web.bat` (opens `workspace/demo`, a simple 8-bit counter + XOR mask + capture register).
2. Click **`Step edge`** four times — watch `Virtual time` advance `10000 → 20000 → 30000 → 40000 ps` and `count` count `1, 2, 3, 4`.
3. Click **`▶ Run`** — check `clk`, `count`, and `capture` in the Signal Explorer to see their waveforms.
4. Drag the `count` block to a new spot on the canvas and press **`Ctrl+S`** to save — notice your simulation time and counter value **stay right where they were**!
5. Click the **`Blocks`** tab on the left, click **`constant`** to drop a new block on the canvas, then press **`Ctrl+Z`** to undo it and **`Ctrl+Y`** to redo it.

### Walkthrough 2: Explore & Clone a Verilog Example (3 minutes)
1. In the left **`Explorer`** tab, under **Examples (read-only)**, click **`extended`**.
2. Notice the amber read-only banner at the top. You can still inspect and simulate! Click **`Step edge`** a few times to watch it run.
3. Under **Files → src**, click **`fpga/decode.v`** — the **Drawer Editor** opens side-by-side showing the Verilog module (`RO` badge).
4. Click **`Clone to workspace to edit`** in the amber banner. JEFSS clones the whole project (including Verilog source & layouts) into `workspace/extended` and switches you into the editable copy.
5. Open **`fpga/decode.v`** again, make an edit, press **`Ctrl+S`**, and click **`▶ Run`** — JEFSS recompiles and runs your updated Verilog automatically.

### Walkthrough 3: C Software Writing to FPGA Registers (3 minutes)
1. Click **`mmio`** under **Examples (read-only)**.
2. Open **`processor/task.c`** in the **Files** tree to read the C firmware writing to register `0x1000` (`control`) and clearing flags.
3. Check **`Execute reviewed C/Python imports`** in the bottom-right sidebar.
4. Set `Duration` to `150ns` and click **`▶ Run`**.
5. Click **`Inspect registers`** in the right sidebar to see the final register values written by the C program (`control = 42`, `flags = 12`).

### Walkthrough 4: RF Waveforms & FFT Spectrum Plots (3 minutes)
1. Click **`rf_lab`** under **Examples (read-only)**.
2. Expand **Mathematical instruments** in the bottom panel.
3. Select **`spectrum`** (or **`psd`** or **`rf_scope`**) in **Saved plot** and click **`Load`**.
4. Click **`Acquire and plot`** — you'll see the FFT amplitude peak right at the RF tone frequency! Use your mouse wheel on the plot to zoom in, and click on the plot for an exact readout cursor.

---

## 5. Guide to All 12 Included Examples

| Example | Needs Trust? | What it teaches you |
|---|:---:|---|
| `examples/digital` | No | Simplest FPGA circuit: clock, 8-bit counter, XOR, capture register |
| `examples/storage` | No | Reusable **subsystem** (`components/buffer.json` FIFO) + synchronous RAM |
| `examples/physical` | No | Continuous real-valued integrator, gain, and ideal ADC |
| `examples/extended` | No | Custom Verilog `.v`, bit-range taps, FIR filter, boot reset, state-space oscillator |
| `examples/rf_lab` | No | High-frequency RF generator, clocked ADC/DAC, delays, FFT/PSD/network plots |
| `examples/streaming_dsp` | No | Native DDS → dual-clock FIFO → framed FFT, parameterized Verilog, real FPGA targets |
| `examples/mmio` | **Yes** | Embedded C task (`processor_mmio`) reading/writing timed FPGA registers |
| `examples/dynamics` | **Yes** | Python recurrence/dynamical system model (`python_state`) |
| `examples/mixed` | **Yes** | Independent clocks combining Verilog, C, and Python in one graph |
| `examples/control_loop` | **Yes** | Closed-loop fixed-point PI controller tuned by C/MMIO against a Python reference plant |
| `examples/tcp_lab` | **Yes** | Independent external Python environment & processor processes talking over TCP |
| `examples/pulsed_iq` | **Yes** | Full pulsed RF I/Q controller with ARM-style TCP ramps, shadow commits, and verification |

---

## 6. Key Concepts & Rules (Plain-English Cheat Sheet)

JEFSS is intentionally strict about types, widths, and clock domains so subtle hardware bugs don't slip by silently:

| If you want to… | You cannot directly wire… | Drop in this block instead |
|---|---|---|
| Convert analog/real ↔ digital bits | `real` → `uint` (or vice versa) | `adc` / `sampled_adc` or `dac` / `sampled_dac` |
| Change bit width | 8-bit → 16-bit (or 16 → 8) | `zero_extend`, `sign_extend`, `slice`, `concat`, or bit range `[7..0]` |
| Convert raw bits ↔ fixed-point Q format | `uint` → `fixed_*` | `fixed_from_bits` / `fixed_to_bits` / `fixed_cast` / `fixed_to_real` |
| Cross between two different clocks | `clkA` signal → `clkB` register | `synchronizer` (1-bit) or `dual_clock_fifo` (data streams) |

### What every folder inside a project is for
```text
my_project/
  project.json         # Schematic topology, parameters, devices, buses, block x/y positions
  src/fpga/            # Your Verilog (.v) modules
  src/processor/       # Your C firmware (.c, .h) and generated register headers
  src/environment/     # Your Python/C physical models (.py, .c) and waveform CSVs
  components/          # Reusable subsystem diagrams (.json)
  targets/             # Custom FPGA device resource limit manifests (.json)
  experiments/         # Automated test/sweep scripts & reference fixtures (.json, .py)
  layouts/             # Saved virtual instrument / plot definitions (.json)
  runs/                # Generated outputs (checkpoints, traces, logs — safe to delete)
```

### Advisory resource estimates vs. real hardware
When you click **`Validate`**, JEFSS checks your design against the selected FPGA profile (e.g., Cyclone V SX or Artix-7) and estimates logic, registers, DSP blocks, and RAM tiles. Treat these as **early architectural budgets**, not vendor synthesis or physical place-and-route timing closure.

---

## 7. Using the CLI & Working with AI Agents

Everything the web editor does is backed by the exact same CLI and Python API (returning structured JSON):

```sh
# Create, validate, and run from a terminal
python -m jem new workspace/my_proj --demo --profile small
python -m jem check workspace/my_proj --policy strict
python -m jem run workspace/my_proj --duration 100ns --probe count

# Run saved mathematical plots or scalar measurements without giant trace dumps
python -m jem plot examples/rf_lab examples/rf_lab/layouts/spectrum.json
python -m jem measure workspace/my_proj measurements.json

# Run a shared browser + CLI session on the same live simulation
python -m jem session workspace/my_proj --port 8765 --open --trust
python -m jem call peek --port 8765 --args '{"signals":["count"]}'

# Stream millions of samples to disk in constant memory
python -m jem stream examples/digital capture.jemtrace --duration 5ms --probe count --max-events 1000001
python -m jem trace-info capture.jemtrace --verify
```

If you're using an **AI coding agent** to build or modify a project, point it at:
```sh
python -m jem agent-guide --text
python -m jem agent-guide --commands
```
Agents can discover every block's exact schema (`python -m jem describe fixed_pi`), apply atomic batches of edits (`python -m jem apply`), run diagnostics (`python -m jem diagnose`), and verify designs with bounded scalar measurements (`python -m jem measure`).

---

## 8. Common Questions & Troubleshooting

- **"Imported models require explicit trust" / Trust error:**  
  Check **`Execute reviewed C/Python imports`** in the bottom-right sidebar (or pass `--trust` on the CLI) after reviewing the project's `.c` / `.py` files.
- **"Example projects are read-only; clone to workspace/ to edit":**  
  Click **`Clone to workspace to edit`** in the amber banner at the top of the editor.
- **"Crossing clock domains; explicit allow_async required":**  
  A signal clocked by one clock is feeding a block clocked by another. Insert a `synchronizer` (1-bit) or `dual_clock_fifo` (word streams).
- **"C compiler not found":**  
  JEFSS needs any C11 compiler (`cc`, `gcc`, or `clang`) on your `PATH`, or set the `CC` environment variable (e.g. `set CC=gcc`).
- **"Executable source file(s) changed on disk; simulation invalidated":**  
  You (or an external editor/agent) edited a `.v`, `.c`, or `.py` file while a simulation was active. JEFSS automatically cleared the stale simulation so your next **Run** or **Step** rebuilds from the latest code.

---

## 9. Deeper Reference Docs (When You Need Details)

- [docs/API.md](docs/API.md) — Complete block catalog, parameters, units, and solver math
- [docs/AGENT_GUIDE.md](docs/AGENT_GUIDE.md) — CLI contracts, batch editing, and agent workflows
- [docs/FIXED_DSP.md](docs/FIXED_DSP.md) — Fixed-point Q-formats, rounding, overflow, and control loops
- [docs/STREAMING.md](docs/STREAMING.md) — Ready/valid streaming blocks, DDS, CIC, shared FIR, framed FFT, UART/SPI
- [docs/HDL_TARGETS.md](docs/HDL_TARGETS.md) — Supported Verilog subset and FPGA device profiles
- [docs/RF_TCP.md](docs/RF_TCP.md) — RF signal library and external TCP co-simulation
- [docs/INSTRUMENTS.md](docs/INSTRUMENTS.md) — Virtual instruments (PSD, H1/coherence, IQ/EVM, protocol decoders) and `.jemtrace` format
- [docs/REPRODUCIBILITY.md](docs/REPRODUCIBILITY.md) — Checkpoints, recording/replay, manifests, and debugger
- [docs/PERFORMANCE.md](docs/PERFORMANCE.md) — Native/hybrid engines, profiling, and C build cache
- [IMPLEMENTATION.md](IMPLEMENTATION.md) — Current release status and roadmap
