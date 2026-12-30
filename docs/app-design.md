# Pilgrim Garage — App Design (screens, state machine, copy, storage)

Status: Phase 0 recon. Sources: Save Garage's step machine and safety patterns (`engine/app.py`,
`docs/transfer-network.md`, `NOTICE`), DL2 save-parser capabilities
(`vendor/dl2-save-editor/src/file_analyser.rs`), and the project brief. **[inferred]** marks
design decisions not taken from upstream.

## 1. Visual identity

- **Pilgrim Garage**, DL2-themed: dark weathered palette (charcoal/asphalt, dirty amber/rust
  accent, toxic-lime highlights, bone-white text), readable dark UI, one i18n table for English
  strings. Different name and logo from Save Garage (required by NOTICE term 4).
- **Tauri v2 desktop shell** (`src-tauri/`): a native Rust/WebKitGTK window spawns the bundled
  Python save engine (one-file PyInstaller sidecar) on a free loopback port and loads its UI;
  closing the window terminates the sidecar (`PR_SET_PDEATHSIG` guards against orphans). The same
  engine/UI remains usable in a browser tab for source/headless runs.
- Layout: persistent **left sidebar** (Workspace: Home, Connect, Sign in, Pair; Save flow:
  Download, Edit save, Send back; Library: Saved Saves; Info: Safety/About) + top bar with page
  kicker/title and quick Connect/Saved Saves buttons + footer risk/credit notice. The **Home**
  dashboard has a status hero with the next best action, quick-action cards, a 5-step workflow
  tracker (Sign in → Pair → Open/Download → Edit → Send back), current console/GarlicSaves cards
  and recent saves. No external fonts/assets required; no network calls except to
  `garlicsaves.com` and the console on the LAN.

## 2. Screens and step copy

English strings live in one i18n table (`engine/i18n.py`, `ui/i18n.js`) **[inferred file names]**.

### 2.1 Landing / Saved Saves (Library)

- Heading: "Saved Saves".
- Grouped by PS5 console + PSN account + title: newest download first with **Download N of M**
  and **LATEST DOWNLOAD** / **OLDER DOWNLOAD** badges; each download shows its version history
  timeline (Downloaded → Edited → Prepared → Sent / Restored) and an expandable modification
  tree grouped into Progression, Weapons, Inventory and Skills (field old → new).
- Older downloads show "newer download exists: Download N" and the Send back screen blocks
  Prepare/Send for them unless the user ticks **Use this older download anyway**.
- Per save: **Open folder**, **Edit latest download** / **Open older download**, **Put the
  originals back**.
- Buttons: "Connect to PS5", "Open a PC .sav".
- Empty state: "No saves yet. Connect your PS5 or drop a PC save file here."

### 2.2 Connect

- Heading: "Connect to your PS5".
- Copy: "Make sure your PS5 and this computer are on the same home network (not guest Wi-Fi) and
  that the PS5 is on the home screen. We search for it on your local network only."
- Button: "Search for PS5" (UDP 1006 broadcast + per-interface unicast sweep).
- Found list: console name/type, IP, firmware version, paired/unpaired badge.
- Failure copy (from `docs/transfer-network.md:3-45`): "No PS5 answered. Check: same network (not
  guest/hotel Wi-Fi), Windows network profile Private, firewall allows TCP 1004-1005 and UDP
  1006, IPv6 enabled on the adapter."
- Selection advances to Sign in (if not signed in) or Pair.

### 2.3 Sign in (GarlicSaves, once per computer)

- Heading: "Sign in to GarlicSaves".
- Copy: "Pilgrim Garage uses GarlicSaves to decrypt and re-encrypt PS5 saves on real worker
  consoles. It never asks for your PSN password, 2FA code or PSN cookies."
- Device-code flow: show `user_code` and link `verification_uri` (garlicsaves.com); poll every
  `interval` s; show states: waiting, approved (username shown), denied, expired, rate-limited
  ("Slow down: retry in Ns"), network error.
- Signed-in state: "Signed in as <username>" + "Sign out" (removes stored credential).
- Optional Priority badge if the account has it (`engine/garlic.py:2873` `account`); Priority is
  not required.

### 2.4 Pair (once per console)

- Heading: "Pair with your PS5".
- Copy: "On your PS5 open **Settings → System → System Software → Data Transfer**, then choose
  **Pilgrim Garage Pairing**. Keep this window open."
- Button: "Start pairing" (starts `dt_pair` listener, 5-minute window; PS5 side info shown:
  "If the PS5 asks you to hold the power button, hold it about a second and release").
- Status lines from `dt_pair` events: "Waiting for your PS5…", "PS5 search received; Pilgrim
  Garage Pairing answered.", "PS5 connected; reading its Data Transfer request.", "Paired".
- Timeout copy: distinguishes "the PS5's search reached this computer" (TCP 1004 blocked) vs "no
  search from the PS5 reached this computer" (UDP 1006 blocked/AP isolation)
  (`dt_pair.py:543-548`, `docs/transfer-network.md:43`).
- Paired state: shows firmware and "Forget pairing".
- Firewall: Linux app ships manual instructions for TCP 1004-1005 / UDP 1006 on the local
  subnet (no admin-rights helper; see README/TESTING); Windows notes from
  `docs/transfer-network.md:5-27` remain as cross-platform background only.

### 2.5 Download

- Heading: "Download your save from the PS5".
- Copy, numbered:
  1. "Save your game on the PS5, then go to the PS5 home screen."
  2. "Click Download."
  3. "When the PS5 asks, hold its power button for about a second and release. The console
     restarts into transfer mode, then restarts again when finished."
- Button: "Download". Progress stages: power approval → wait for console restart → download
  catalogue → download save image → store untouched original → decrypt on GarlicSaves → list
  files.
- Multi-account: if several accounts have a DL2 save, show "This PS5 has Dying Light 2 saves for
  several accounts. Which one?" with owner IDs/usernames and save times (`dt_backend.py:473`).
- After download: "Saved untouched original to <folder>. Decrypted files: …" with file listing;
  "Continue to Edit".
- Safety note: "The untouched encrypted original is stored on this computer before anything is
  decrypted. You can always send it back with Put the originals back."
- Firmware warning: if detected firmware is a known-bad version (e.g. 14.40 send-back issue,
  `docs/transfer-network.md:60-65`), show warning and refuse send-back stage with explanation.

### 2.6 Edit

- Heading: "Edit your save" — "Account <hex> · <filename> · <version> · CRC OK".
- Sections/tabs:
  - **Skills**: base skills and legend skills, each a u16 value (0–65535), inline edit + "Apply".
  - **Inventory**: rows (tabs by item type: Weapons, Equipment, Accessories, Craftresources,
    Consumables, Ammunition, Quest Items, Tokens/Tickets, Items — same classification as
    `file_analyser.rs:868-1004` `create_item_row`). Each item shows ID, level (u16), seed (u16),
    amount (u32), durability (f32) and its mods. Editable: level, seed, amount, durability, and
    **Swap ID** only when the new ID fits the existing record (same size or smaller; typed error
    otherwise).
  - **Unlockables**: read-only list (or editable if proven; Phase 1 marks feasibility).
  - **Segments**: SGDS/SGDD table with offset, type (1/2), size, stored/calculated CRC, status
    OK/MISMATCH; button "Fix CRCs" (recompute type-2).
- Every edit appends to a visible **change log** (`#12  inventory[2].item[1].level 5 → 10`).
  **Undo** reverts the last change (recompute state from original bytes + edit stack).
- Save status bar: "Decompressed length unchanged · CRCs OK · gzip: yes/no".
- Unproven edits disabled with plain text: "This edit is not proven for Dying Light 2 saves and
  is disabled." No guessed offsets.
- Buttons: "Export edited .sav" (PC mode, opens save dialog), "Save edits" (PS5 session),
  "Discard changes".

### 2.7 Send back

- Heading: "Send your edited save back to the PS5".
- Step 1 copy: "First, DELETE the Dying Light 2 save on your PS5: **Settings → Saved Data and
  Game/App Settings → Saved Data (PS5) → Delete**. The transfer never overwrites an existing save,
  so the old one must be gone before you send."
- Checkbox required: "I deleted the Dying Light 2 save on my PS5".
- Button: "Prepare save" → encrypt job on GarlicSaves with the save's PSN account ID; shows
  status "Prepared (encrypted for account …)".
- Step 2 copy: "On the PS5 open **Data Transfer**, pick **Pilgrim Garage**, then **Start
  Transfer**. Do not press the console's power button during the transfer."
- Button: "Send save to PS5". Status lines from `dt_source`; final "Sent. The console will ask to
  restart." Copy on failure: 14.40 send-back caveat; 1005 data port unreachable (IPv6/client
  isolation); "replacement never overwrites — delete the save again before retrying."
- Warning before delete: "Only delete the PS5 save after the encrypted replacement is ready."
  (upstream `job_send_prep` at `engine/app.py:9060-9074`).

### 2.8 Safety / About ("What leaves this computer")

- Exact list: only these network destinations and payloads:
  1. `garlicsaves.com` — device sign-in; decrypt job: encrypted save image + sealed-key `.bin`;
     ppr_derive: 16-byte client/server values; encrypt/resign job: decrypted files including
     `sce_sys/param.sfo` + 16-hex PSN account ID; job status polling; result download.
  2. The PS5 on the local network — UDP 1006 discovery, TCP 1004 control, TCP 1005 data.
- "Nothing else leaves this computer. No telemetry, no analytics, no update pings, no ads."
- Risk notice: "Edited saves may be flagged in online or co-op play. Keep edited saves offline /
  single-player. There is no ban guarantee. Back up your saves."
- Credits + license line: "Based on Save Garage by NotHGM (https://github.com/NotHGM/save-garage).
  This is a modified version of Save Garage, not the official one. GPL-3.0 + NOTICE. DL2 parser
  from DL2_Save_Editor (MIT, Marcel-TO and zCaazual)."
- Settings: sign out / remove GarlicSaves credential, remember pairing toggle, data folder path.

## 3. State machine

States (server persists `STATE`; UI polls `/api/state` or subscribes):

```
idle
  -> connecting -> console_found -> signed_in? -> pairing -> paired -> downloading -> downloaded -> editing -> send_ready -> sending -> sent
                 (no console found: back to idle with error)
  signin (device_code_shown -> wait_approval -> success | denied | expired | rate_limited)
PC mode: open_pc -> editing -> exported
Library: library -> restore_original (uses send_ready/sending with original image)
```

Transitions/guards:

- Connect → Pair requires console selected; Sign in only if no stored credential.
- Pair requires console and signed-in (PPR keys come from GarlicSaves `ppr_derive`).
- Download requires paired console; if no DL2 save found: error `no_dl2_save`.
- Edit requires a downloaded decrypted save that parsed (typed DL2 errors surface as
  `unsupported_save`).
- Send back requires edits saved and encrypted replacement prepared before the delete checkbox is
  enabled.
- Firmware guard: known-bad version (14.40) blocks send-back with explanation.
- Cancellation: every long step has Cancel; network tools are subprocesses that are terminated
  (`engine/app.py:2872` `kill_proc` pattern) and GarlicSaves jobs polled with a stop event.

Errors are typed codes mapped to copy in the i18n table; UI never shows raw secrets
(`engine/garlic.py:143` `scrub_net`).

## 4. What is stored where

| Item | Location | Overwritten? |
|---|---|---|
| Untouched encrypted original(s) + `.bin` | `<data>/library/<session>/original/` | Never |
| Download metadata (`Transfer-Metadata/metadata.db`, manifest) | `<data>/library/<session>/meta/` | Never (copied per session) |
| Decrypted files | `<data>/library/<session>/decrypted/` | Re-extracted on decrypt only |
| Edited decrypted save(s) | `<data>/library/<session>/edited/` | Per save action |
| Prepared encrypted image | `<data>/library/<session>/upload/` | Per prepare |
| Library index | `<data>/library.json` (atomic write) | Updated per action |
| Change log (per session) | `<data>/library/<session>/changes.json` | Updated per edit; undo stack |
| Pairing prefix | `<data>/consoles/<hostId>/pairing-<firmware>.bin` | Replaced only by new pairing |
| Config | `<data>/config.json` (mode 600) | Settings only |
| GarlicSaves credential | OS keychain (service `PilgrimGarage`); dev env `GARLICSAVES_WORKER_KEY`, `GARLICSAVES_INSTALLATION_ID` | Sign out removes |
| Logs | `<data>/logs/` scrubbed | Rotated |

Data folder defaults **[inferred, finalised in Phase 5]**: Linux `$XDG_DATA_HOME/pilgrim-garage`
or `~/.local/share/pilgrim-garage`; Windows `%APPDATA%\PilgrimGarage`; macOS
`~/Library/Application Support/PilgrimGarage`. Override with `PILGRIM_DATA` for tests/dev.

Crash safety: library index and change log written via temp file + atomic replace; untouched
originals written before any decrypt call and fsynced; restore uses the original directory
read-only.

## 5. PC .sav mode

- Drag-drop `.sav` onto the window or "Open a PC .sav": engine reads the file, remembers whether it
  was gzip (`1F 8B`), parses via `dl2save.loadSave`, stores an untouched copy in
  `<data>/pc/<id>/original/` and opens the Edit screen.
- "Export edited .sav": writes `serialize()` output; if the input was gzipped, deterministically
  re-gzips (mtime=0) (`docs/dl2-save-format.md` §6). Export never writes over the input path
  without explicit confirmation.
- No network calls in this mode.


## 6. Implementation update

- The i18n table is `ui/i18n.js` (single English table used by `ui/app.js`); server status text is
  built in `engine/dl2app.py`.
- Data folder layout now implemented: `<data>/library/<session>/{original,lib,decrypted,edited,
  upload}/`, `<session>/layout.json`, `<session>/session.json`, `<session>/changes.json`,
  `<data>/library.json`, `<data>/consoles/<hostId>/pairing-<firmware>.bin`, `<data>/config.json`,
  `<data>/logs/app.log`, credential in keychain or `<data>/credential.json` (mode 600 fallback).
- PC mode drop-zone sends the file bytes to `POST /api/pc/open?name=…`; the original is kept in
  `<session>/original/<name>` and exporting uses `GET /api/save/download` (attachment).
- PS5 Download stores originals before decrypting, logs decrypt attempts, writes `layout.json`
  from `inspect_decrypted` (param.sfo + progress candidates), and opens the best parsed candidate
  in Edit. Send back requires Prepare (GarlicSaves encrypt) and the delete-confirmation checkbox;
  "Put the originals back" sends the untouched original image without encrypting. Firmware 14.40
  is refused for prepare/send.
- Hardware verification pending; see `docs/dl2-ps5-layout.md`, `docs/ps5-roundtrip-log.md`,
  `TESTING.md`.
