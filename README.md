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
python -m engine.dl2 inspect vendor/dl2-save-editor/samples/ghost.sav --json --no-items  # Patch20 too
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
- **SteffenL/file-format-docs** (`games/dying-light-2/GameSave.bt`, AGPL-3.0) — read-only
  reference for the typed RTTI save layout (skills, inventory, progression buckets) used to
  support older and newer Dying Light 2 patches; cloned under `reference/` (gitignored), **not**
  vendored, and no template code copied. The Python parser in `engine/dl2rtti.py` was written
  independently from the format facts and verified against the sample saves.

Dying Light 2 is a trademark of Techland. This project is not affiliated with or endorsed by
Techland. No game files, keys, or other people's saves are included in this repository.


## GarlicSaves client (Phase 2)

`engine/garlic.py` (kept from Save Garage, title-agnostic) + `engine/dl2garlic.py` (high-level
Pilgrim Garage client) + `engine/credstore.py` + `engine/garlic_cli.py`.

```bash
# device-code sign-in (once per computer); shows a code and https://garlicsaves.com link, never PSN
python -m engine.garlic_cli login
python -m engine.garlic_cli whoami
python -m engine.garlic_cli jobs
python -m engine.garlic_cli job <job_id> --wait
python -m engine.garlic_cli decrypt IMAGE.bin [--companion IMAGE.bin.bin] -o outdir
python -m engine.garlic_cli encrypt param.sfo save.dat --account 0123456789abcdef -o save.bin
python -m engine.garlic_cli resign save.bin --account 0123456789abcdef -o save.bin
python -m engine.garlic_cli derive --client <32 hex> --server <32 hex> -o keys.bin
python -m engine.garlic_cli logout
```

The same commands are reachable as `python -m engine.dl2 garlic ...`.

### What leaves this machine

Pilgrim Garage has **no telemetry**. Network calls go only to `garlicsaves.com` and your PS5 on
the local network:

- **GarlicSaves (`https://garlicsaves.com`)**
  - Device sign-in: installation name "Pilgrim Garage" (`POST /api/v1/device/code`), polling
    `POST /api/v1/device/token`; receives your worker key, installation ID and username.
  - Public stats `GET /api/v1/stats` (optional, no key, no personal data).
  - `decrypt` job: the encrypted PS5 save image and its sealed-key `.bin` companion (plus the
    job request itself: `include_sce_sys`, `platform=ps5`). Decryption runs on GarlicSaves
    worker consoles (paid Priority) or community volunteer consoles (free queue).
  - `ppr_derive` job: the console's 16-byte client and server values (hex) used to derive
    transfer keys for pairing / send-back.
  - `encrypt` / `resign` / `createsave` jobs: the decrypted save files / ZIP (including
    `sce_sys/param.sfo`) and the save's **PSN account ID** (16 hex) so the image is re-encrypted
    for the same account.
  - Job status polling, result download, recent jobs list, account check, and job cancellation
    (`X-Worker-Key` + `X-Installation-Id` headers).
- **Your PS5 on the local network**: UDP 1006 discovery, TCP 1004 control, TCP 1005 data.
- **Nothing else**: no PSN login is ever performed (no PSN password, 2FA code or cookie is asked
  for, handled or stored); the PSN account ID is read from the save image; no analytics, ads,
  update pings or other destinations.

Secrets — `worker_key`, `job_token`, signed result URLs — are never printed to logs, the CLI or
the UI (`describe_error` and `GarlicClient._sanitize` scrub them). The credential is stored in
the OS keychain (keyring / macOS Keychain / Linux Secret Service / Windows DPAPI) with a private
mode-600 file fallback; for development `GARLICSAVES_WORKER_KEY` and
`GARLICSAVES_INSTALLATION_ID` override storage. Set `GARLICSAVES_SERVER` to point the client at
another compatible server.

### Mock tests and live smoke

```bash
.venv/bin/python -m pytest tests/test_garlic.py -q          # local mock server, no network
GARLICSAVES_LIVE_TEST=1 .venv/bin/python -m pytest tests/test_garlic.py::test_live_smoke_public_stats -q
```

The live test is skipped unless `GARLICSAVES_LIVE_TEST=1`; it only reads public stats (no key,
no job, no save upload).
