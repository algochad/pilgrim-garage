# Pilgrim Garage

A free, open-source desktop app for editing your own **Dying Light 2: Stay Human** save on a
**retail, non-jailbroken PS5** — no jailbreak, no homebrew, nothing installed on the console —
plus an offline PC `.sav` mode that shares the same editor core.

> This is a modified version of [Save Garage](https://github.com/NotHGM/save-garage) by NotHGM,
> adapted for Dying Light 2 and renamed Pilgrim Garage. It is not the official Save Garage and is
> neither made, checked nor supported by NotHGM.
>
> Based on Save Garage by NotHGM (https://github.com/NotHGM/save-garage)

Work in progress — see `docs/` for the architecture, the DL2 save format notes, and
`docs/open-questions.md` for what has not been verified on hardware yet.

## Command line (offline save core)

```bash
python -m engine.dl2 inspect save.sav [--json] [--no-items]
python -m engine.dl2 verify save.sav [--json]
python -m engine.dl2 fix-crc save.sav [-o out.sav | --in-place]
python -m engine.dl2 set-skill save.sav height_jump_skill 300 [-o out.sav | --in-place]
python -m engine.dl2 set-item save.sav 0 level=1234 seed=4321 amount=42 durability=99.5 \
    --swap-id Token_Short [-o out.sav | --in-place]
python -m engine.dl2 garlic ...   # GarlicSaves client: login|jobs|job|decrypt|encrypt|derive|resign
```

`ITEM` in `set-item` is a flat item index (0-based), `row:slot`, or an ID substring. Without
`-o`/`--in-place` edits are written to `<name>.edited.sav`; `fix-crc` to `<name>.fixed.sav`.
Exit codes: 0 OK, 1 CRC/verification problem, 3 invalid input or refused edit (typed message on
stderr). The core never uses the network.

## Development and tests

```bash
uv venv .venv --python 3.12
uv pip install --python .venv/bin/python pytest psutil cryptography
.venv/bin/python -m pytest tests/test_dl2save.py -q
```

## Licenses and credits

Pilgrim Garage is distributed under **GNU GPL v3** with the additional terms in `NOTICE`, because
it is derived from Save Garage (GPL-3.0 + NOTICE). `LICENSE`, `NOTICE` and `CREDITS.md` from the
fork are kept intact; `NOTICE` carries an appended section for the DL2 additions.

- **Save Garage** — Copyright (C) 2026 NotHGM, GPL-3.0 with additional terms in `NOTICE`.
  Reused and adapted: `engine/garlic.py` (GarlicSaves client), `engine/garlicbackups.py`,
  `engine/curlshim.py`, `engine/winpath.py`, `engine/winfirewall.py`, `vendor/poc/` (PS5 Data
  Transfer code from GarlicTransfer by earthonion, GPL-3.0), and the wizard/safety flow.
  Modified files are marked at the top of each file with "Pilgrim Garage — modified from Save
  Garage".
- **GarlicTransfer** by earthonion (GPL-3.0) — the PS5 Data Transfer protocol implementation in
  `vendor/poc/`.
- **DL2_Save_Editor** by Marcel-TO and zCaazual (MIT) — the Rust save parser, ID lists and three
  sample saves, vendored in `vendor/dl2-save-editor/`; the Python port in `engine/dl2save.py`
  carries the MIT notice. Samples are used as test fixtures under their MIT license.
- **Dying_Light_2_Checksum** by B-a-t-a-n-g — used as a read-only reference for understanding the
  SGDS/SGDD CRC-64 scheme only; no code copied (the upstream has no license). The CRC-64 is
  re-implemented in `engine/dl2save.py` from the published parameters.

Dying Light 2 is a trademark of Techland. This project is not affiliated with or endorsed by
Techland. No game files, keys, or other people's saves are included in this repository.
