# Pirate King Emulator

- Everything is written in **English**: docs, comments, identifiers, commit messages.
- Progress lives in `docs/progress.md` only. Update it in the same change as the code; never create another
  TODO/roadmap/checklist file. Details (packets, sources, formulas) go in the topic doc in `docs/` or in code.
- The reference for game behaviour is the original PHP source in `work/rootfs/home/pirate/rpcfw` (module code in
  `module/<name>`, config in `conf/`), and the decompiled client in `work/decomp/Main/scripts` (network names in
  `game/net/NetConst.as`). Port rules and formulas from there; mark anything invented as such in progress.md.
- `work/` holds material extracted from the original VM image. It is not committed. **Never execute anything from
  it** (the VM image is malware-infected); read only.
- Checks before finishing a change: `uv run pytest`, `uv run ruff check src tests`, `uv run mypy`.
