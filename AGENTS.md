# J-Emulator development instructions

Start with `python -m jem agent-guide --text` (or `docs/AGENT_GUIDE.md`). Use `python -m jem agent-guide --commands` for live CLI usage and result contracts.

- Build project graphs through `jem apply`, `describe`, `diagnose`, and the common project API; keep C, Python and HDL as ordinary independent source files.
- Keep the standalone C11/Python standard-library/browser architecture. Place functionality in its appropriate layer; avoid unnecessary dependencies or rewrites.
- Prefer compact, structured readbacks and bounded scalar measurements over entire project manifests or large waveform responses.
- Validate typed ports, clock ownership and resource estimates. Use independent numeric references, exact digital tests and explicit tolerances. Resource estimates are not physical synthesis.
- Execute imported source and external model peers only with explicit trust. Keep GUI and CLI operations on shared project/simulation APIs.
- Keep native/host event barriers exact; verify hybrid and reference traces/state before optimizing. Use `benchmark-mixed` for mixed workloads, and the checkpoint/replay and numerical verification tools.
- Use `stream`, `trace-measure`, `trace-page` and `trace-preview` for long acquisitions; never feed display envelopes to a spectral estimator.
- Run `python -m unittest discover -s tests -q` and update the concise implementation status for changes.
