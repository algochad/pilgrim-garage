# Pilgrim Garage — Architecture

Status: Phase 0 recon. Every statement below is cited to a file:line or URL in this repository or
an upstream source; anything inferred rather than proven is marked **[inferred]**.

## 1. What the app is

Pilgrim Garage is a desktop app (local Python engine + browser/window UI) that:

1. Edits a player's own **Dying Light 2** save on a **retail, non-jailbroken PS5** through the PS5's
   built-in **Data Transfer** feature and the GarlicSaves service (PS4/PS5 save processing on real
   worker consoles). Nothing is installed on the console.
2. Edits a **PC `.sav`** file offline (gzip-decompressed save body), using the same core.
3. Provides Save Garage's safety furniture: untouched encrypted originals kept before any
   decryption, a library of every download with "Open folder", "Put the originals back", change
   log with undo, and a "What leaves this computer" page.

Non-negotiables: no PSN login, no jailbreak paths, no secrets in logs/UI/repo, no game files or
third-party saves in the repo, no telemetry, save invariants (no record resizing, fixed save
length, recompute CRC-64 for every modified type-2 SGDS/SGDD segment, re-gzip iff input was gzipped).

## 2. End-to-end retail PS5 flow

```
Connect (UDP 1006 SRCH/response)
   -> Sign in (GarlicSaves device-code flow, once per PC)
   -> Pair (DT listener on UDP 1006 / TCP 1004; user picks "Pilgrim Garage Pairing" on PS5)
   -> Download (PS5 power prompt, PPR keys via GarlicSaves ppr_derive, TLV data on TCP 1005)
        -> store encrypted image untouched -> decrypt job -> decrypted file listing
   -> Edit (dl2save.py on the inner save)
   -> Send back (encrypt job -> user DELETES the PS5 save -> dt_source sends it back)
```

### 2.1 Connect

- The PS5 answers a UDP broadcast on port **1006** (discovery). Ports used by the transfer:
  TCP **1004** control, TCP **1005** data, UDP **1006** discovery (`engine/app.py:74-77`).
- `vendor/poc/dt_discovery.py:30` `discover_routes(routes, timeout, port=1006)` sends the SRCH
  request and parses HTTP-like answers (`dt_discovery.py:12` `parse_response`).
- Some routers/VPNs drop the global broadcast; Save Garage also unicasts SRCH across each local
  `/24` (`engine/app.py:3483-3514` `sweep`, `engine/app.py:3516` `discover`). We adapt the same.

### 2.2 Sign in (GarlicSaves device authorization)

- `POST /api/v1/device/code {name}` → `device_code`, `user_code`, `verification_uri`, `expires_in`,
  `interval`; poll `POST /api/v1/device/token {device_code}`: 202 pending, 200 authorized with
  `worker_key` + `installation_id` + `username`, 403 denied, 404 unknown, 410 expired, 429 rate
  limited (`engine/garlic.py:2798-2871` `Garlic.sign_in`; `engine/garlic.py:913-922`
  `_credentials`).
- Only GarlicSaves is signed into; never PSN. The PSN account ID is read from the save image
  (16 hex) when encrypting/resigning.
- Credentials: worker key + installation ID + username. Upstream stores them in the data folder's
  `config.json` with mode 600 (`engine/app.py:229-240`, `engine/app.py:990` `write_private`). Our
  requirement is the OS keychain (or env `GARLICSAVES_WORKER_KEY` / `GARLICSAVES_INSTALLATION_ID`
  for dev); keys are never logged (`engine/garlic.py:2687` `diagnose` scrubs secrets; see also
  `engine/garlic.py:143` `scrub_net`).
- Headers: `X-Worker-Key`, `X-Installation-Id` (`engine/garlic.py:15-21` `INSTALL_HEADER`).

### 2.3 Pair (once per console)

- `vendor/poc/dt_pair.py:410` `pair(options, discovery_port=1006, command_port=1004)`:
  binds UDP 1006 and TCP 1004, answers the PS5's search/LAUNCH4, accepts its TCP connection on
  1004, reads the console's 32-byte PPR values, derives transfer keys through the local oracle
  (`dt_ppr_client.py:73` `derive_with_oracle` → local HTTP-less TCP oracle on `127.0.0.1:<port>`
  served by `garlic.OracleRelay`, `engine/garlic.py:3178`, which runs a `ppr_derive` job on
  GarlicSaves via `engine/garlic.py:2943` `Garlic.derive`), and saves the pairing prefix
  (`dt_pair.py:283` `save_prefix`).
- Options accepted on stdin as JSON: `ps5Ip`, `hostId`, `systemVersion`, `oracleHost`,
  `oraclePort`, `prefixPath`, `duration`, optional `announce`, `announceAfter`, `keyRetry`,
  `commandPort`, `discoveryPort` (`engine/app.py:3636-3675` `job_pair`,
  `vendor/poc/dt_pair.py:311-332` `validate_options`).
- The app advertises itself as the source name in dt_pair (upstream default "Save Garage
  Pairing"; we change it to "Pilgrim Garage Pairing" — see §5).
- Pairing must be started before opening Data Transfer on the PS5; PS5 shows
  CE-112025-1 if the UDP 1006 search or TCP 1004 connection cannot reach the PC
  (`docs/transfer-network.md:32-45`).

### 2.4 Download

- The PS5 must be on the home screen with the save written; clicking Download sends a power
  request (`dt_backend.py:110` `power_request_prefix`, `dt_backend.py:145`
  `build_power_request_body`); the console asks the user to hold the power button about a second,
  then restarts into transfer mode and again when finished (the power prompt text is PC-side copy,
  behaviour established by Save Garage's flow at `engine/app.py:6305-6470` and
  `vendor/poc/dt_backend.py:255-472` `download`).
- `python -m poc.dt_backend download '<options>'` performs discovery/launch4, power approval,
  downloads the transfer catalogue (`Transfer-Metadata/metadata.db`) and each selected save entry
  into an output folder (`dt_backend.py:255`, `dt_download.py:125` `download_metadata`,
  `dt_download.py:177` `download_entry`, `dt_backend.py:473` `list_users`).
- When several accounts have a DL2 save, the app lists them and asks which one (`dt_backend.py:473`
  `list_users`; upstream equivalent `engine/app.py:6477-6496` `choose_account`).
- The encrypted save image is stored untouched in the session folder before decryption
  (upstream `keep_originals`, called at `engine/app.py:6408`). Our library indexes these files.
- Decryption uses a GarlicSaves `decrypt` job with the encrypted image plus its sealed-key `.bin`
  companion (`engine/garlic.py:2597` `Garlic.decrypt`, fields at `engine/garlic.py:1579-1582`:
  `operation=decrypt`, `include_sce_sys=true`, `platform=ps5`). Result is a ZIP unpacked to the
  session folder (`engine/garlic.py:2604-2625`).
- The DL2 PS5 inner file layout is unknown until the first real decrypted download; discovery
  procedure and current status: `docs/dl2-ps5-layout.md` and `docs/open-questions.md`.

### 2.5 Edit

- Core editor: `engine/dl2save.py` (Phase 1), a Python port of
  `vendor/dl2-save-editor/src/file_analyser.rs`. Parses version string, base + legend skills
  (u16), unlockables, inventory rows/items with chunk fields (level u16, seed u16, amount u32,
  durability f32, counter_stats u32, 25-byte space), and all SGDS/SGDD segments with CRC status.
- Only format-proven edits are exposed: skill value, item stats, same-size-or-smaller item ID
  swap (`edit_inventory_item_chunk` in `file_analyser.rs:274-333`). Anything unproven is refused.
- Save format details and invariants: `docs/dl2-save-format.md`.

### 2.6 Send back

- Pre-encrypt: recompute CRCs for modified type-2 SGDS/SGDD segments, gzip iff input was gzipped,
  then a GarlicSaves `encrypt` job with the decrypted workspace (including `sce_sys/param.sfo`)
  and the save's 16-hex PSN account ID (`engine/garlic.py:2654` `Garlic.encrypt`; fields at
  `engine/garlic.py:1583`).
- Upload to console: `python -m poc.dt_source` with environment variables `DT_METADATA`,
  `DT_ASSETS`, `DT_MANIFEST`, `DT_UPLOAD_KIND=save`, `DT_PAIRING_PREFIX`, `DT_EXPECTED_HOST_ID`,
  `DT_AUTO_POWER=1`, ports, `DT_ORACLE_*`, `DT_SYSTEM_VERSION` (`engine/app.py:9105-9136`
  `job_upload`); upload metadata is built by `python -m poc.dt_metadata --source ... --entry-id
  ... --user-id ... --assets ...` (`engine/app.py:9098-9100`; `vendor/poc/dt_metadata.py:453`
  `create_filtered_metadata`).
- **The transfer never overwrites**: the user must first DELETE the DL2 save on the PS5
  (Settings → Saved Data and Game/App Settings → Saved Data (PS5) → Delete); then on the PS5 open
  Data Transfer, pick the app, Start Transfer, and must not press the console's power button
  during the transfer (copy and step ordering in `engine/app.py:9060-9074` `job_send_prep` and
  Save Garage's step machine).
- "Put the originals back" re-sends an untouched original image from the library using the same
  send-back path (upstream `job_restore`, `engine/app.py:8386`).

## 3. PC `.sav` flow (offline)

- Input: gzip file (magic `1F 8B`) or raw decompressed body (`0xFF 0xFF 0xFF 0xFF 00 00 00 00`).
  Reference entry points: `load_save_file_pc` (`file_analyser.rs:169`) inflates gzip via
  `GzDecoder` and calls `load_save_file` (`file_analyser.rs:53`); `export_save_for_pc`
  (`file_analyser.rs:204`) compresses with `GzEncoder` (default compression).
- Paths: Steam `<Steam>/userdata/<id>/534380/remote/out/save`; Epic
  `%USERPROFILE%/Documents/Dying Light 2/out/storage/` (from the project brief; reference
  `README`/save locations not re-derived here).
- Desktop drag-drop `.sav` → edit → export writes a new file; it never overwrites the input
  (untouched copy kept as a backup). Everything offline: zero network calls.

## 4. Module map — save-garage generic vs GTA VI-specific

Upstream save-garage is a Python engine (`engine/*.py`, 229 modules, `engine/app.py` 12,704 lines)
with a local web UI (`ui/`) and packaging scripts (`scripts/`, `desktop/`).

### Generic (kept, adapted, marked as modified)

| Upstream file | Role | Notes |
|---|---|---|
| `engine/garlic.py` (4851 lines) | GarlicSaves client: device auth, jobs, upload/poll/results, `ppr_derive`, OracleRelay, rate limits, secret scrubbing | Mostly title-agnostic; we adapt branding/env key names and add `createsave`/generic submission. |
| `engine/garlicbackups.py` | GarlicSaves backup bundle upload/download (save-garage's hosted backup feature) | Generic API client; kept, optional. |
| `engine/curlshim.py` | In-process curl replacement (for environments without curl) | Dependency of `garlic.py:8`. |
| `engine/winpath.py` | Long-path helper on Windows | Dependency of `garlic.py:9`. |
| `engine/winfirewall.py` | Windows Firewall status/add rules for ports 1004-1005/1006 | Port names need renaming to Pilgrim Garage. |
| `vendor/poc/` | PS5 Data Transfer protocol: discovery, pairing, download, upload source, PPR/PSK crypto, metadata | From GarlicTransfer by earthonion (GPL-3.0). Core of the PS5 route. |
| `docs/transfer-network.md` | Transport failure modes (IPv6, firewall, 14.40 send-back) | Kept as reference; adapted notes in our docs. |

### GTA VI-specific (removed or replaced)

- `engine/encsave.py` (encrypted save helpers with GTA slot naming), `engine/platforms.py`
  (Xbox/PS5 slot parsing for GTA), `engine/gtatitles.py` (GTA VI title IDs/content IDs) — removed.
- `sdimg_sce_sdmemory` / `sdimg_SAVEDATASARC*` slot naming in `engine/app.py` — removed with the
  GTA app rewrite.
- All other `engine/*.py` GTA catalogues/string tables (vehicles, garages, garments, looks,
  missions, etc.) — removed.
- `ui/` GTA UI, `ui/art/` GTA artwork, `assets/` GTA banners/screenshots, `tests/` GTA tests and
  fixtures, `docs/API.md` GTA API — removed.
- `engine/app.py` (12,704-line GTA orchestrator) — replaced by a lean DL2 wizard/orchestrator
  (`engine/app.py`, new) reusing the patterns cited above (`job_pair`, `job_download`,
  `job_upload`, pairing prefix, session backups).

## 5. Transport details (PS5 Data Transfer)

- Ports: UDP 1006 discovery/search, TCP 1004 control, TCP 1005 data (`engine/app.py:74-77`).
- Discovery: PS5 broadcasts an HTTP-like search on UDP 1006; the PC answers with its control/data
  address and system version (`vendor/poc/dt_pair.py:211` `discovery_reply`; `dt_pair.py:371`
  `announce`). `dt_discovery.py:30,78` implements the PC-side scan.
- Pairing: PS5 connects to TCP 1004, sends a 0xB1-style request containing a 32-byte PPR
  client/server value and its host ID; the PC derives transfer keys via a `ppr_derive` job
  (`dt_ppr_client.py:73`, `garlic.py:2943`) and sends back a 40-byte answer, receiving a 32-byte
  prefix saved as `pairing-<firmware>.bin` (`dt_pair.py:240` `receive_prefix`, `dt_pair.py:283`
  `save_prefix`; upstream path `engine/app.py:1805` `prefix_path`: data folder
  `consoles/<hostId>/pairing-<firmware>.bin`).
- Channel crypto: AES-GCM/CMAC key derivation from the derived keys (`dt_psk_client.py:91`
  `derive_keys`, `:115` `send_record`, `:133` `recv_record`, commands at `:144`).
- Download: PS5 restarts into transfer mode after the power request; the backend downloads the
  catalogue SQLite DB and selected save container via TCP 1005 (`dt_backend.py:255`,
  `dt_download.py:177`).
- Send back: `dt_source` advertises itself, serves the console's catalogue request and uploads
  files from `DT_ASSETS` per `DT_MANIFEST`; it advertises an IPv6 link-local data address to
  consoles that ask for the newer answer, and falls back to IPv4 (`vendor/README.md` changelog;
  `dt_source.py:1415` main; env vars listed in `dt_source.py` lines around 730-760 and used by
  `engine/app.py:9105-9136`).
- Firmware quirks (from `docs/transfer-network.md`):
  - Hardware-3 consoles (PS5 Pro/Slim) on 14.23 ask for IPv6 data; IPv6 must be enabled on the
    PC adapter (`docs/transfer-network.md:3,51-58`).
  - 14.40 send-back failure: console requests Echo `0x92` with `body=4000000` and never asks for
    the save file; Save Garage does not claim send-back support for 14.40 (`docs/transfer-network.md:60-70`).
  - Firewall: allow TCP 1004-1005 and UDP 1006 on the local subnet; Windows Private profile needs
    Network discovery + File and printer sharing for the PS5 to see the PC
    (`docs/transfer-network.md:3-45`).
  - Branding to change in `vendor/poc`: source names "Save Garage Pairing" (`dt_pair.py:495,520`)
    and "Save Garage" (`dt_source.py` host-name default, `dt_backend.py` messages). Changes are
    listed in `vendor/README.md` as required by GPL-3.0 modification notices.
- PS5 firmware detection: the discovery response and console-info include the system version
  (`dt_discovery.py:12` parses the answer; `dt_download.py:53` `discovery_versions`). The app
  displays it and refuses/warns on known-bad versions (14.40 send-back caveat) per Phase 5.

## 6. Failure paths

| Failure | Detection | Handling |
|---|---|---|
| No PS5 found | discovery timeout (`dt_discovery.py:30`, sweep `engine/app.py:3483`) | Step stays on Connect; show checks (same LAN/private network, UDP 1006, firewall, IPv6). |
| Pairing timeout / CE-112025-1 | `dt_pair.py:543` timeout text says whether search reached PC and whether TCP 1004 connected | Show targeted hint from `docs/transfer-network.md:32-45`. |
| GarlicSaves not signed in / key disabled | `NotSignedIn`, `KeyDisabled` (`garlic.py:1170-1210`) | Re-run device auth; `403 key_in_use` → re-auth. |
| Rate limited (429) | `RateLimited.retry_after` (`garlic.py:1744-1765` `_refusal`, `garlic.py:1130` `retry_after`) | Honour `Retry-After`; sign-in slows down 5 s per 429 (`garlic.py:2853-2856`). |
| Queue wait | `on_status`/`on_progress` job status with queue position (`garlic.py:1915` `_queue_info`) | Show queue position/ETA; keep polling until timeout. |
| Slow transfer keys | `OracleRelay` derivation timing (`garlic.py:1108-1180`), PS5 gives up ~30 s (`garlic.py:3189-3192`) | Retry pairing/download; `keyRetry` in `dt_pair`. |
| PS5 never reaches data port 1005 | `dt_source` log lines; `docs/transfer-network.md:1-3` | Hint: client isolation off, same network, IPv6 on, firewall 1005. |
| Send back on 14.40 | Echo stall (`docs/transfer-network.md:60-65`) | Refuse/warn before deleting the console save; log outcome. |
| Save fails to load in-game | Phase 4 isolation order: CRC → gzip framing → encrypt input set → account ID | Log each attempt in `docs/ps5-roundtrip-log.md`. |
| Download interrupted / crash | Untouched originals are stored before decryption; library index is written atomically | Library still lists the original; "Put the originals back" re-sends it. |
| Disk full | Free-space check before download/encrypt/send (`engine/app.py:1986` `disk_free`, `:2107` `need_room`) | Refuse early with clear message. |
| Damaged/unknown inner save | `dl2save.py` typed errors (bad gzip, missing markers, truncated) | Refuse with message; never write guessed offsets. |

## 7. Data stored on this computer

- App data folder (per-OS standard, e.g. Linux `~/.local/share/PilgrimGarage`, Windows
  `%APPDATA%\PilgrimGarage`, macOS `~/Library/Application Support/PilgrimGarage`) **[inferred
  locations; upstream uses its own `DATA` folder]**:
  - `library/<session-id>/original/` — untouched encrypted image(s) + sealed-key `.bin` +
    metadata, never overwritten;
  - `library/<session-id>/decrypted/` — decrypted files;
  - `library/<session-id>/upload/` — re-encrypted image prepared for send back;
  - `library.json` — index of every download (title, account, time, files, restore state);
  - `config.json` — UI settings, remembered console info and pairing path reference (credentials
    in OS keychain, fallback env vars for dev);
  - `consoles/<hostId>/pairing-<firmware>.bin` — pairing prefix (like upstream
    `engine/app.py:1805-1817`).
- Logs: in-app log, secrets scrubbed (`engine/garlic.py:143` `scrub_net`,
  `engine/garlic.py:2687` `diagnose`); never include worker_key, job_token, signed URLs.

## 8. Licensing

- Save Garage: GPL-3.0 + additional terms (`LICENSE`, `NOTICE`), including attribution line
  "Based on Save Garage by NotHGM (https://github.com/NotHGM/save-garage)" and "must use a
  different name and logo" for modified versions (NOTICE terms 1 and 4). Pilgrim Garage complies:
  new name/logo, README and app footer carry the line, NOTICE kept intact with an appended
  Pilgrim Garage section, modified files marked.
- GarlicTransfer (vendor/poc): GPL-3.0 by earthonion; modification notes in `vendor/README.md`.
- DL2_Save_Editor: MIT (Marcel-TO, zCaazual); vendored in `vendor/dl2-save-editor/` with
  `LICENSE`, port in `engine/dl2save.py` carries MIT notice; NOTICE/README updated.
- Dying_Light_2_Checksum: no license; read for understanding only, CRC-64 re-implemented from
  parameters (poly `0xAD93D23594C935A9`, init/xorout all ones, reflected) — verified equivalent
  to the reflected polynomial `0x95AC9329AC4BC9B5` on the sample saves, see
  `docs/dl2-save-format.md`.
- Whole app: GPL-3.0 + NOTICE.


## 9. Implementation update (Phases 1-5 code shipped; hardware phases unverified)

- `engine/dl2save.py` — DL2 save core (gzip/raw framing, RTTI parser dispatch, heuristic fallback,
  skills/items/buckets edits, in-place ID swap, CRC-64, length invariant, undo). Tests:
  `tests/test_dl2save.py`, `tests/test_fuzz.py`.
- `engine/dl2rtti.py` — typed RTTI object-graph parser (Patch18_v112 and newer Patch20_v116);
  reads SGDD class definitions, SGDS member entries, resolves item names/mods via `ItemId`
  pointers, computes field offsets for edits. Format facts from SteffenL/file-format-docs
  (read-only AGPL reference, no code copied).
- `engine/dl2.py` — CLI: `inspect|verify|fix-crc|set-skill|set-item|garlic|app`.
- `engine/garlic.py` (modified from Save Garage) + `engine/dl2garlic.py` + `engine/credstore.py` +
  `engine/garlic_cli.py` — GarlicSaves client, chunked upload, device auth, keychain/env
  credential storage, error mapping, secret scrubbing. Tests: `tests/test_garlic.py` (mock server).
- `engine/dl2app.py` + `ui/` — local app server (HTTP on 127.0.0.1) and DL2-themed single-window
  UI (Connect, Sign in, Pair, Download, Edit, Send back, Saved Saves, Safety/About; English
  strings in `ui/i18n.js`). Orchestrates `vendor/poc` subprocesses for discovery/pair/download/
  send-back and uses `GarlicClient` for decrypt/encrypt; stores originals before decrypt; writes
  `layout.json` from decrypted files. Tests: `tests/test_app.py` (offline PC/app mode).
- `vendor/poc/` — PS5 Data Transfer implementation, branding changed to "Pilgrim Garage" /
  "Pilgrim Garage Pairing" (notes in `vendor/README.md`).
- Docs: `docs/dl2-save-format.md` §13 (RTTI), `docs/dl2-ps5-layout.md` (discovery procedure;
  UNVERIFIED hardware), `docs/ps5-roundtrip-log.md` (no hardware run), `TESTING.md`,
  `docs/open-questions.md`.
- Packaging: `scripts/build_linux.sh` (verified locally: PyInstaller one-folder + tar.gz),
  `scripts/build_macos.sh`, `scripts/build_windows.bat` + `scripts/installer_windows.iss`,
  `assets/icon*`; CI in `.github/workflows/ci.yml`.

Hardware-only items (retail PS5 pairing/download/decrypt/send-back, PS5 inner layout, in-game
verification) remain unverified and are listed in `docs/open-questions.md`; no hardware result is
claimed.
