# Pilgrim Garage — Human test checklist

Run these in order. Sections 1–3 need no PS5; section 4 needs a retail PS5, a Dying Light 2 save
and a GarlicSaves account. Never paste worker keys, job tokens or signed URLs into logs or issues.

## 0. Automated tests (no hardware, no external network)

```bash
uv venv .venv --python 3.12
uv pip install --python .venv/bin/python pytest psutil cryptography
.venv/bin/python -m pytest tests/test_dl2save.py tests/test_garlic.py tests/test_app.py tests/test_fuzz.py -q
```

Expected: all pass (the one live GarlicSaves test is skipped unless `GARLICSAVES_LIVE_TEST=1`).
Optional live smoke (reads public stats only, no key, no upload):

```bash
GARLICSAVES_LIVE_TEST=1 .venv/bin/python -m pytest tests/test_garlic.py::test_live_smoke_public_stats -q
```

## 1. CLI core (sample saves)

Using `vendor/dl2-save-editor/samples/endgame.sav`, `ghost.sav` (Patch20), `christmas.sav` (Patch20):

- [ ] `python -m engine.dl2 inspect vendor/dl2-save-editor/samples/endgame.sav` — reports
      `EVersion::Patch18_v112`, parser `rtti`, 68 base + 10 legend skills, 457 items, 44 type-2
      segments, CRC OK.
- [ ] Same on `ghost.sav` / `christmas.sav` — `EVersion::Patch20_v116`, 72+15 / 66+14 skills,
      1146 / 958 items, 50 type-1 segments, CRC OK (latest-patch support).
- [ ] `python -m engine.dl2 verify <sample>` exits 0.
- [ ] Edit + gzip: copy a sample, run `set-skill height_jump_skill 9` and
      `set-item 0 level=2048 seed=777 amount=55 durability=90` with `-o out.sav`, then `verify out.sav`
      -> OK, file length unchanged.
- [ ] `set-item ... --swap-id Token_Edit` fits; `--swap-id` longer than the record capacity exits 3
      with an `ItemIdTooLongError` message and writes nothing.
- [ ] Corrupt one stored CRC byte in a copy -> `verify` exits 1 -> `fix-crc -o fixed.sav` -> `verify`
      exits 0, output byte-identical to the original.
- [ ] `printf 'junk' > bad.sav; python -m engine.dl2 inspect bad.sav` exits 3 with a typed error.

## 2. App shell + PC mode (offline, no network)

Start: `.venv/bin/python -m engine.dl2app --no-browser` (or `python -m engine.dl2 app`), open
`http://127.0.0.1:7283/`.

- [ ] Header shows **PILGRIM GARAGE**, DL2 dark theme, risk notice and
      "Based on Save Garage by NotHGM (https://github.com/NotHGM/save-garage)" + "modified version" line in the footer.
- [ ] Nav has Connect, Sign in, Pair, Download, Edit, Send back, Saved Saves, Safety/About.
- [ ] Drag-drop `endgame.sav` onto the drop zone (or Choose .sav file) -> Edit screen opens, shows
      version `EVersion::Patch18_v112`, parser `rtti`, CRC OK, length unchanged.
- [ ] Skills tab: change `height_jump` to 9 -> Apply -> change log count increments; Undo restores 1.
- [ ] Inventory tab: filter items, edit a row's level/seed/amount/durability -> Apply; change the ID
      to a fitting ID -> Swap ID; overly long ID shows an error toast and does not change the save.
- [ ] Change log tab lists every change; Undo last change reverts one edit.
- [ ] Save edits -> Edit screen remains; Export edited .sav downloads `<name>.edited.sav`; re-open
      it with the CLI `inspect --json` and confirm the edited values, same length, CRC OK.
- [ ] Open `ghost.sav` (Patch20 latest) via drop -> inventory loads (1146 items); edit skill and
      item, Save edits, Export, verify with CLI (`height_jump` = new value, CRC OK).
- [ ] Saved Saves shows the PC download with status Original kept/Edited; **Open folder** opens
      `<data>/library/<id>/`; original file under `original/` is byte-identical to the input.
- [ ] Drop a non-save file -> clear error, nothing added to Library.
- [ ] Safety / About lists exactly the destinations from the README; credential removal button works.

## 3. GarlicSaves sign-in (mock tests cover the flows; live optional)

- [ ] Sign in screen: click **Test connection to GarlicSaves** -> public stats show reachability
      (no key sent). Then click Sign in -> a code and https://garlicsaves.com link appear; approve
      on GarlicSaves -> screen shows "Signed in as <username>"; no PSN credential is requested.
- [ ] Cancel / deny / expire / rate-limit leave a clear message and no secret in logs
      (`<data>/logs/app.log`, page log box, browser console).
- [ ] Sign out removes the credential; `GARLICSAVES_WORKER_KEY` / `GARLICSAVES_INSTALLATION_ID`
      override storage for development.
- [ ] (Network) block garlicsaves.com -> sign-in reports unreachable/unavailable cleanly.

## 4. PS5 retail flow (needs hardware; currently UNVERIFIED)

Prerequisites:

- Linux: run `sudo bash scripts/allow_ports_linux.sh` once so non-root processes can bind TCP
  1004/1005 and UDP 1006 (otherwise the PS5 cannot see the pairing entry; the app shows
  `ports_privileged`). Verify: `cat /proc/sys/net/ipv4/ip_unprivileged_port_start` is 1004.
- Linux firewall: if ufw is active, run `sudo bash scripts/allow_firewall_linux.sh` once (allows
  inbound TCP 1004-1005 and UDP 1006 on the default interface). Without it the laptop finds the
  PS5, but the PS5's Data Transfer search never reaches the laptop (CE-112025-1).
- Retail, non-jailbroken PS5 on the same home network as the PC; DL2 installed and saved once.
- Same subnet, no guest Wi-Fi/client isolation; IPv6 enabled on the PC's adapter (hardware-3
  PS5s on 14.23 ask for an IPv6 link-local data address; see `docs/transfer-network.md`).
- Firewall allowed inbound on the local subnet: TCP 1004 (control), TCP 1005 (data), UDP 1006
  (discovery). Windows: Private network profile, Network discovery + File and printer sharing
  ON (Settings → Network & internet → Advanced network settings → Advanced sharing settings).
  The app needs no admin rights; add the rules manually if prompted.

Steps and observations to record in `docs/ps5-roundtrip-log.md` and `docs/dl2-ps5-layout.md`:

- [ ] **Connect**: click Search for PS5 -> console appears with IP and firmware (e.g. 14.23).
      Record exact firmware. If nothing appears, verify firewall/UDP 1006/IPv6/network isolation.
- [ ] **Sign in** (if not already): GarlicSaves device-code flow only.
- [ ] **Pair**: make sure Sign in shows "Signed in as …" first (the Pair screen shows a callout if
      not). Click Start pairing (listener starts on UDP 1006 / TCP 1004), open PS5 Settings →
      System → System Software → Data Transfer, pick **Pilgrim Garage Pairing** within 5 minutes.
      Success shows Paired and creates
      `<data>/consoles/<hostId>/pairing-<firmware>.bin` (32 bytes). Timeout message says whether the
      PS5 search reached the PC or TCP 1004 was blocked.
- [ ] **Download**: save DL2, go to the PS5 home screen, click Download. When the PS5 asks, hold
      power ~1 s and release; console restarts into transfer mode (and again when finished).
      - If several accounts have a DL2 save, the app lists them; choose one.
      - Confirm `<session>/original/` contains the untouched files with SHA-256 manifest BEFORE any decrypt.
      - Confirm the decrypted file listing appears and `layout.json` is written.
      - Copy the layout evidence into `docs/dl2-ps5-layout.md`. If the decrypted progress file is
        not a DL2 save the app stops with `unsupported_save_layout`; do not guess offsets.
- [ ] **Edit**: change a skill (e.g. `height_jump`) and an item stat; Save edits.
- [ ] **Send back**: click Prepare encrypted save; wait for "Encrypted replacement is ready".
      DELETE the DL2 save on the PS5 first (Settings → Saved Data and Game/App Settings → Saved
      Data (PS5) → Delete). Tick the confirmation box. On the PS5 open Data Transfer → pick
      **Pilgrim Garage** → Start Transfer; do not press the console power button during transfer.
      - On 14.40 the app refuses send-back with an explanation (known issue).
- [ ] **In-game**: launch DL2, load the save, confirm the edit is visible. Record result.
- [ ] **Put the originals back**: Library → Put the originals back → delete the console save →
      send → confirm the original save loads in-game.
- [ ] If the game rejects the edited save, follow the isolation order in
      `docs/ps5-roundtrip-log.md` §7 and log every attempt there.

## 5. Packaging smoke (Linux)

- [ ] `bash scripts/build_linux.sh` produces `dist/PilgrimGarage/PilgrimGarage` and
      `dist/PilgrimGarage-linux-x64.tar.gz`; run `dist/PilgrimGarage/PilgrimGarage --no-browser`
      -> app serves UI (`GET /api/state` 200), PC editing works.
- [ ] `bash scripts/install_linux.sh` installs the app to `~/.local/share/pilgrim-garage`, links
      `~/.local/bin/pilgrim-garage`, and adds the "Pilgrim Garage" launcher with its icon.
- [ ] `scripts/run_linux.sh` runs from source.
- [ ] No admin rights required; firewall rules are documented, not auto-added.

## 6. Privacy check

- [ ] `curl http://127.0.0.1:7283/api/state` and page never contain a worker key, job_token or signed URL.
- [ ] `<data>/logs/app.log` contains no secrets.
- [ ] No network traffic except to garlicsaves.com and the PS5 LAN during PS5 flows; PC mode is offline.
