# Pilgrim Garage

A free, open-source desktop app for editing your own **Dying Light 2: Stay Human**,
**Dying Light: The Beast** (PS5 + PC; no PS4 version exists) and **Dying Light 1** saves.
Retail, non-jailbroken consoles are supported:
- **PS5**: Data Transfer + GarlicSaves (no jailbreak, no homebrew, nothing installed on the console).
- **PS4**: copy the save to USB, decrypt/encrypt the save + `.bin` pair with GarlicSaves, copy back to USB.
- **PC**: offline `.sav` editing with zero network calls.
Dying Light 1 on PS5 runs the PS4 build, so its save uses the PS4 USB-pair flow.

> This is a modified version of [Save Garage](https://github.com/NotHGM/save-garage) by NotHGM,
> adapted for Dying Light 2 and renamed Pilgrim Garage. It is not the official Save Garage and is
> neither made, checked nor supported by NotHGM.
>
> **Based on Save Garage by NotHGM (https://github.com/NotHGM/save-garage)**

**Hardware status:** the PS5 Connect → Sign in → Pair → Download → Edit → Send back code path is
implemented and unit/mock-tested, but **no retail PS5 round trip has been verified in this build**
(no PS5/save/GarlicSaves account was reachable). PC `.sav` editing is fully tested offline. See
`docs/dl2-ps5-layout.md`, `docs/ps5-roundtrip-log.md`, `docs/open-questions.md` and `TESTING.md`.

## What it does

- **PS5 retail flow** in one guided window: Connect (UDP 1006 discovery) → Sign in (GarlicSaves
  device code only, never PSN) → Pair (once per console, "Pilgrim Garage Pairing") → Download
  (PS5 power-button prompt, transfer catalogue, untouched original stored before decryption,
  GarlicSaves decrypt, layout discovery) → Edit → Send back (encrypt for the same PSN account,
  user deletes the console save first, then Data Transfer sends it).
- **PC flow (offline)**: drag-drop `.sav` → edit → export; zero network calls.
- **Editor**: skills (base + legend, typed RTTI values), inventory items (level, seed, amount,
  durability, same-size-or-smaller item ID swaps, mod names), read-only unlockables, progression
  buckets (player/legend levels), SGDS/SGDD segment table with CRC status, change log with undo.
  Supports **Patch18_v112 and newer Patch20_v116** layouts through the typed RTTI parser
  (`engine/dl2rtti.py`), with a byte-scanner fallback ported from DL2_Save_Editor.
- **Safety furniture**: untouched encrypted originals kept before decryption with SHA-256
  manifests, Saved Saves library with **Open folder**, **Put the originals back**, version chains
  for repeated PS5 downloads (**Download N of M**, LATEST/OLDER badges, version timeline and a
  grouped modification tree per download; older downloads cannot be sent without an explicit
  "Use this older download anyway" override), risk notice
  (edited saves online/co-op may be flagged — keep them offline/single-player; no ban guarantee),
  "What leaves this computer" page, disk-space check, firmware detection (refuses send-back on
  14.40, where Save Garage reports a send-back bug), multi-account prompt, credential removal.

### Supported identifiers

- PS5 title IDs: `PPSA02261` (NA), `PPSA02262` (EU), `PPSA04124` (EU), `PPSA04197` (JP).
- PS5 The Beast title IDs: `PPSA24002` (NA), `PPSA24003` / `PPSA24202` (EU). The Beast has no PS4 release.
- PS4 title IDs (detected from decrypted `param.sfo`/contents): DL2 `CUSA12555/12584/25227/28617/28743`;
  DL1 `CUSA00050/00078/01090/01466/03991` etc.
- PC saves: Dying Light 2 / The Beast `save_main_0.sav` (gzip); Dying Light 1 `save_*.sav`.
- Multi-game formats, PS4 USB flow and limits: `docs/multi-game.md`.
- PS5 system software: transfer transport tested by Save Garage on 14.23; hardware-3 consoles
  (Pro/Slim) ask for IPv6 data (enable IPv6 on the PC adapter); 14.40 send-back is refused with
  an explanation.

## Install and run (Linux)

The Linux desktop app is a **Tauri v2** native window (`src-tauri/`, Rust + WebKitGTK) that bundles
the Python save engine as a one-file sidecar. The sidecar serves the overhauled dark workshop UI
(Home dashboard, sidebar workflow, Saved Saves version trees) and owns all save/console logic.
No admin rights are needed; the app window never opens a browser tab.

Build dependencies (Arch): `rust`, `webkit2gtk-4.1`, `gtk3`, `libsoup3`; Python 3.12+ and `curl`
for the sidecar. `bun`/`npm` is only needed if you want to invoke the Tauri CLI (`bunx tauri`);
the build script below drives Cargo directly.

```bash
# from source (web UI in a browser tab, same engine)
uv venv .venv --python 3.12
uv pip install --python .venv/bin/python -r requirements.txt
scripts/run_linux.sh                 # opens http://127.0.0.1:7283/

# build the Tauri desktop app (PyInstaller one-file sidecar + Rust shell)
bash scripts/build_tauri.sh          # -> dist/PilgrimGarageDesktop/PilgrimGarage

# install for the current user (launcher + icon + ~/.local/bin/pilgrim-garage)
bash scripts/install_linux.sh
pilgrim-garage                       # or pick "Pilgrim Garage" in the app launcher
```

Legacy plain-browser packaging (`scripts/build_linux.sh`, PyInstaller one-folder) is kept for
headless/server use; `scripts/install_linux.sh` now installs the Tauri desktop app.

**Linux privileged ports (needed once for PS5 pairing/download/send):** PS5 Data Transfer uses
**TCP 1004** (control), **TCP 1005** (data) and **UDP 1006** (discovery). On Linux these are below
1024, so by default only root can bind them and the PS5 will never see "Pilgrim Garage Pairing".
Allow normal users to bind them once:

```bash
sudo bash scripts/allow_ports_linux.sh
# equivalent: sudo sysctl -w net.ipv4.ip_unprivileged_port_start=1004
#             (the script also persists it in /etc/sysctl.d/99-pilgrim-garage.conf)
```

The installed app carries the same helper at
`~/.local/lib/pilgrim-garage/scripts/allow_ports_linux.sh`. Without this step the Pair/Download
screens show an explicit `ports_privileged` error explaining the fix. The app itself runs without
admin rights.

**Firewall + IPv6:** allow inbound on the local network zone: TCP 1004-1005 and UDP 1006. With
ufw active (common cause of PS5 CE-112025-1: the laptop finds the PS5, but the PS5's search never
reaches the laptop):

```bash
sudo bash scripts/allow_firewall_linux.sh
# equivalent: sudo ufw allow in on <iface> to any port 1004:1005 proto tcp
#             sudo ufw allow in on <iface> to any port 1006 proto udp
```

The installed app carries the helper at `~/.local/lib/pilgrim-garage/scripts/allow_firewall_linux.sh`.
Enable IPv6 on the adapter connected to the PS5.

## Connect to GarlicSaves

GarlicSaves (https://garlicsaves.com) is the free service that decrypts/encrypts PS5 save images on
real worker consoles and derives the PS5 Data Transfer keys (`ppr_derive`) used for pairing and
send-back. Pilgrim Garage signs in to **GarlicSaves only** — never to PSN.

1. Create a free GarlicSaves account at https://garlicsaves.com (in your browser) if you do not
   have one.
2. In Pilgrim Garage open **2 · Sign in** (or run `python -m engine.garlic_cli login`).
3. Click **Sign in** / run login. The app asks GarlicSaves for a device code and shows a short
   code (e.g. `ABCD-EFGH`) and the `https://garlicsaves.com` link.
4. Open the link in your browser, sign in to GarlicSaves, enter the code, and approve the
   installation. Keep the app window open; it polls automatically and then shows
   **"Signed in as &lt;username&gt;"**.
5. Optional: click **Test connection to GarlicSaves** on the Sign in screen (or run
   `python -m engine.garlic_cli whoami`). The test calls public `/api/v1/stats` with no key and no
   save upload; it confirms `https://garlicsaves.com` is reachable from this machine.

What is stored: the worker key + installation ID + username, in the OS keychain when available
(`keyring`, or Linux Secret Service via `secret-tool`); if neither is available, a private file
`<data>/credential.json` (mode 600) is used. Remove it any time with **Sign out** on the Sign in
screen / **Remove GarlicSaves credential** on Safety, or `python -m engine.garlic_cli logout`.
For development, `GARLICSAVES_WORKER_KEY` and `GARLICSAVES_INSTALLATION_ID` override stored
credentials; `GARLICSAVES_SERVER` points the client at another compatible server.

Notes:
- No PSN password, 2FA code or PSN cookie is ever requested, handled or stored. The PSN account ID
  used for encrypt/resign comes from the save image / transfer metadata (16 hex).
- Sign-in is required before **Pair** and **Download** because both need `ppr_derive` keys from
  GarlicSaves.
- Free GarlicSaves jobs run on community volunteer consoles and can wait in a queue; a Priority
  account is optional and not required.
- If sign-in says unreachable/unavailable: check internet access, proxy/VPN/firewall, and that
  the computer clock is correct; `curl -sS https://garlicsaves.com/api/v1/stats` should answer.
  `403 key_in_use`/disabled means sign out and sign in again. Rate limits (429) are waited out
  automatically using `Retry-After`.

## Command line (offline core + GarlicSaves)

```bash
python -m engine.dl2 inspect save.sav [--json] [--no-items]
python -m engine.dl2 verify save.sav [--json]
python -m engine.dl2 fix-crc save.sav [-o out.sav | --in-place]
python -m engine.dl2 set-skill save.sav height_jump_skill 9 [-o out.sav | --in-place]
python -m engine.dl2 set-item save.sav 0 level=2048 seed=777 amount=55 durability=90 \
    --swap-id Token_Edit [-o out.sav | --in-place]
python -m engine.dl2 app [--port 7283] [--no-browser]

python -m engine.garlic_cli login | whoami | logout | jobs | job <id> --wait
python -m engine.garlic_cli decrypt IMAGE.bin [--companion IMAGE.bin.bin] -o outdir
python -m engine.garlic_cli encrypt param.sfo save.dat --account <16 hex> -o save.bin
python -m engine.garlic_cli resign save.bin --account <16 hex> -o save.bin
python -m engine.garlic_cli derive --client <32 hex> --server <32 hex> -o keys.bin
# (the same commands work as: python -m engine.dl2 garlic ...)
```

`ITEM` is a flat item index, `row:slot`, or an ID substring. Without `-o`/`--in-place` edits are
written to `<name>.edited.sav` and `fix-crc` to `<name>.fixed.sav`. Exit codes: 0 OK, 1
CRC/verification problem, 3 invalid input or refused edit (typed message on stderr). The save core
never uses the network.

## What leaves this computer

Pilgrim Garage has **no telemetry**. Network calls go only to `garlicsaves.com` and your PS5 on
the local network:

- **`https://garlicsaves.com`**
  - Device sign-in (`POST /api/v1/device/code`, `POST /api/v1/device/token`): installation name
    "Pilgrim Garage"; returns your worker key, installation ID and username. **Never a PSN
    password, 2FA code or cookie.**
  - Public stats `GET /api/v1/stats` (optional; no key, no personal data).
  - `decrypt` job: encrypted PS5 save image + sealed-key `.bin` companion (`include_sce_sys`,
    `platform=ps5`). Decryption runs on GarlicSaves worker consoles (paid Priority) or community
    volunteer consoles (free queue).
  - `ppr_derive` job: the console's 16-byte client/server values used to derive transfer keys.
  - `encrypt`/`resign`/`createsave` jobs: decrypted save files / ZIP (including
    `sce_sys/param.sfo`) and the save's **PSN account ID** (16 hex) for the same account.
  - Job status polling, result download, recent jobs list, account check, job cancellation.
- **Your PS5 on the local network**: UDP 1006 discovery, TCP 1004 control, TCP 1005 data.
- **Nothing else**: no PSN login, no analytics, no ads, no update pings, no other destination.

Secrets — `worker_key`, `job_token`, signed result URLs — are never printed to logs, CLI output or
the UI (`describe_error` / `GarlicClient._sanitize` / `garlic.scrub_net` scrub them). The
credential is stored in the OS keychain when available (Linux Secret Service via `secret-tool`,
or the `keyring` module) with a mode-600 private-file fallback `<data>/credential.json`. For development,
`GARLICSAVES_WORKER_KEY` and `GARLICSAVES_INSTALLATION_ID` override storage;
`GARLICSAVES_SERVER` and `PILGRIM_DATA` override the server and data folder.

### What is stored where

Data folder (Linux `~/.local/share/pilgrim-garage`, Windows `%APPDATA%\PilgrimGarage`, macOS
`~/Library/Application Support/PilgrimGarage`; override `PILGRIM_DATA`):

- `library/<session>/original/` — untouched encrypted originals + SHA-256 manifest (never
  overwritten);
- `library/<session>/lib/` — downloaded transfer library (metadata + savedata files);
- `library/<session>/decrypted/` — decrypted files; `layout.json`, `session.json`;
- `library/<session>/edited/` — edited save(s); `changes.json`;
- `library/<session>/upload/` — prepared encrypted image, upload copy of the library, transfer log;
- `library.json` — index of every save ever downloaded/opened, `consoles/` — pairing prefixes;
- `config.json` (mode 600), `logs/app.log`, credential fallback file (mode 600) if no keychain.

## Safety and save invariants

- Never resize a record or the decompressed save; length invariant enforced in `serialize()`.
- Recompute CRC-64 (poly `0xAD93D23594C935A9`, init/xorout all ones, reflected) for every
  modified type-2 SGDS/SGDD segment before export. Type 1 segments have no CRC field.
- Re-gzip deterministically (`mtime=0`) iff the input was gzipped; byte-identical output when
  unchanged.
- No invented offsets: unknown/unproven edits are refused with typed errors; open questions are in
  `docs/open-questions.md`. The PS5 inner layout is discovered from the first real download
  (`docs/dl2-ps5-layout.md`), not assumed.
- The console transfer never overwrites: the user deletes the DL2 save on the PS5 before sending.

## Troubleshooting (PS5 transport)

- **Connect finds the PS5, but the PS5 Data Transfer list does not show "Pilgrim Garage Pairing"**:
  1. You must be **signed in to GarlicSaves** and have clicked **Start pairing** on the Pair screen
     (the listener on UDP 1006 / TCP 1004 only runs while pairing is active; it needs `ppr_derive`
     keys from GarlicSaves). The Pair screen now says so if you are not signed in.
  2. On Linux, run `sudo bash scripts/allow_ports_linux.sh` once (privileged ports below 1024; see
     Install). Without it the listener cannot bind 1004/1006.
  3. Allow inbound TCP 1004-1005 and UDP 1006 on the local firewall; on guest/hotel Wi-Fi with AP
     isolation devices cannot reach each other — use the home network, Ethernet or a phone hotspot
     for pairing.
  4. Re-open Data Transfer on the PS5 after clicking Start pairing (within 5 minutes); the pairing
     status/log says whether the PS5's search reached this computer and whether TCP 1004 connected.
  5. Enable IPv6 on the adapter connected to the PS5 (hardware-3 consoles ask for IPv6 data).
- **Connect finds no PS5 (CE-112025-1)**: same network checks as above; see
  `docs/transfer-network.md` (from Save Garage).
- **Pairing times out**: the message says whether the PS5 search reached this computer (UDP 1006 OK,
  check TCP 1004) or not (UDP 1006 blocked / AP isolation / privileged ports). Re-open Data
  Transfer or re-pair.
- **"This transfer needs IPv6 on the local network"**: hardware-3 PS5s (Pro/Slim) ask for IPv6
  data; enable IPv6 (link-local or automatic) on the PC adapter facing the console. Some Wi-Fi
  networks block link-local IPv6; try Ethernet or a phone hotspot for pairing.
- **PS5 shows a network error when picked**: the PS5 could not reach the data port 1005; check
  client isolation, IPv6, firewall 1005.
- **Send back never completes on 14.40**: known issue (Echo `0x92` stall, Save Garage #126); the
  app detects firmware 14.40 and refuses send-back with a clear message. Download/edit still work.
- **Game rejects the edited save**: follow the isolation order in `docs/ps5-roundtrip-log.md`
  (CRC → gzip framing → encrypt input set → account ID → layout delta) and record results.
- **`python -m engine.dl2app` opens no window**: open the printed `http://127.0.0.1:7283/` in your
  browser.

## Tests and CI

```bash
.venv/bin/python -m pytest tests/test_dl2save.py tests/test_garlic.py tests/test_app.py tests/test_fuzz.py -q
GARLICSAVES_LIVE_TEST=1 .venv/bin/python -m pytest tests/test_garlic.py::test_live_smoke_public_stats -q
```

- `tests/test_dl2save.py` — parser/editor/CRC/gzip/CLI on all three MIT sample saves (endgame
  Patch18, ghost/christmas Patch20) including shorter-ID swaps and RTTI edits.
- `tests/test_garlic.py` — mock GarlicSaves server: device auth (pending/denied/expired/429),
  credential storage, all five operations, chunked upload, queue position, rate-limit Retry-After,
  403 key_in_use → re-auth, secret scrubbing, live smoke skipped unless env-gated.
- `tests/test_app.py` — app shell API: PC open/edit/undo/apply/export on Patch18 and Patch20,
  untouched originals, library reload, guard errors.
- `tests/test_fuzz.py` — random/truncated/mutated inputs never crash or hang.
- CI (`.github/workflows/ci.yml`): lint/compile, all tests, and a PyInstaller Linux static build.
- Linux Tauri desktop build verified locally: `bash scripts/build_tauri.sh` →
  `dist/PilgrimGarageDesktop/PilgrimGarage` launches the native window, spawns the bundled save
  engine on a free loopback port and stops it when the window exits. The legacy PyInstaller
  browser build (`bash scripts/build_linux.sh`) still serves the UI/API.

Human checklist: `TESTING.md`.

## Repository layout

```
engine/            Python engine: dl2app.py (local app server), dl2save.py (core), dl2rtti.py
                   (typed RTTI parser), dl2garlic.py + garlic.py + credstore.py + garlic_cli.py,
                   dl2.py (CLI), curlshim.py, winpath.py, garlicbackups.py
src-tauri/         Tauri v2 desktop shell (Rust): spawns the bundled Python sidecar, opens the
                   native window, stops the sidecar on exit; resources/PilgrimGarage is the built
                   one-file engine (gitignored)
ui/                overhauled dark workshop UI served by the engine: sidebar + Home dashboard,
                   party/connect/download/edit/send flow, Saved Saves version trees
                   (index.html, app.js, styles.css, i18n.js)
vendor/poc/        PS5 Data Transfer implementation (from GarlicTransfer by earthonion, GPL-3.0)
vendor/dl2-save-editor/  MIT parser reference + IDs + 3 sample saves (test fixtures)
assets/            Pilgrim Garage icons (not GTA/Save Garage artwork)
docs/              architecture, app-design, dl2-save-format, dl2-ps5-layout, open-questions,
                   garlicsaves-api, ps5-roundtrip-log, transfer-network (Save Garage)
scripts/           build_tauri.sh (desktop), install_linux.sh, build_linux.sh, run_linux.sh
tests/             pytest suites (no hardware required)
reference/         gitignored read-only upstream clones (not shipped)
```

## Licenses and credits

Pilgrim Garage is distributed under **GNU GPL v3** with the additional terms in `NOTICE`, because
it is derived from Save Garage (GPL-3.0 + NOTICE). `LICENSE`, `NOTICE` and `CREDITS.md` from the
fork are kept intact; `NOTICE` carries appended sections for the DL2 additions. Modified Save
Garage files are marked at the top ("Pilgrim Garage - modified from Save Garage").

- **Save Garage** — Copyright (C) 2026 NotHGM, GPL-3.0 with additional terms in `NOTICE`.
  Reused and adapted: `engine/garlic.py` (GarlicSaves client), `engine/garlicbackups.py`,
  `engine/curlshim.py`, `engine/winpath.py`, `vendor/poc/` (PS5 Data Transfer code from
  GarlicTransfer by earthonion, GPL-3.0), and the wizard/safety flow. The required attribution
  line and "modified version" notice appear in this README and in the app footer/about page;
  Pilgrim Garage uses its own name and logo.
- **GarlicTransfer** by earthonion (GPL-3.0) — the PS5 Data Transfer protocol implementation in
  `vendor/poc/`; modifications (branding names) are listed in `vendor/README.md`.
- **DL2_Save_Editor** by Marcel-TO and zCaazual (MIT) — the Rust save parser, ID lists and three
  sample saves, vendored in `vendor/dl2-save-editor/` with its MIT `LICENSE`; the Python port in
  `engine/dl2save.py` carries the MIT notice. Samples are used as test fixtures under MIT.
- **Dying_Light_2_Checksum** by B-a-t-a-n-g — read-only reference for the SGDS/SGDD CRC-64 scheme
  only; no code copied (the upstream has no license). CRC-64 re-implemented from the parameters.
- **SteffenL/file-format-docs** (`games/dying-light-2/GameSave.bt`, AGPL-3.0) — read-only
  reference for the typed RTTI save layout used to support older and newer Dying Light 2 patches;
  cloned under `reference/` (gitignored), **not** vendored, no template code copied. The Python
  parser in `engine/dl2rtti.py` was written independently from the format facts and verified
  against the sample saves.

Dying Light 2 is a trademark of Techland. This project is not affiliated with or endorsed by
Techland. No game files, keys, or other people's saves are included in this repository.
