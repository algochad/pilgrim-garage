# PS5 round-trip log

Every real hardware attempt is recorded here with firmware, date, app version, what was tried and
what was observed. First real round trip completed on 2026-12-30 (PS5-994, firmware 14.42): edited
save sent back and loaded in Dying Light 2; item amount edit confirmed in game.

## Hardware attempts

| # | Date | Console / firmware | Step (Connect / Sign in / Pair / Download / Edit / Send) | Expected | Observed | Log / evidence (no secrets) |
|---|---|---|---|---|---|---|
| 1 | 2026-12-30 | PS5-994 / 14.42 (`14420001`) | Connect → Sign in → Pair → Download → Edit/Prepare | real download + decrypt | Connect found PS5 via unicast sweep; Pair needed Linux unprivileged ports (`ip_unprivileged_port_start=1004`) and ufw allow TCP 1004-1005/UDP 1006; Pair and Download succeeded; decrypt produced `sdimg_DATA/.../save_main_0.sav` (gzip, Patch31_v142, RTTI) | docs/dl2-ps5-layout.md; session 20261230-220547 |
| 2 | 2026-12-30 | PS5-994 / 14.42 (`14420001`) | Edit (5 item amounts) → Prepare → delete PS5 save → Send back | edited save loads on PS5 | Send sent both 20 MiB files (`sdimg_DATA`, `sdimg_sce_bu_DATA`) after PS5 Data Transfer picked "User Data" only; console restarted; **in-game verified: miscellaneous item count 1 → 999 as set**; app did not mark sentAt because `dt_source` waits for a next command connection after the final `0xb3`/`0x94` exchange (fixed: `send_transfer_complete`) | app.log 22:37–22:41 UTC+8; upload/encrypted.img hash `0d5d9f65…`; session 20261230-220547 |
| 3 | 2026-12-31 | PS5-994 / 14.42 (`14420001`) | Re-download (legend unlocked in-game) → Edit 41 changes → Prepare → delete PS5 save → Send back | edited save loads; progress/inventory edits visible | Send completed at 13:08:25 UTC+8 (session 20261231-125559, 41 changes: 37 item-field + 4 progression); **in-game verified by user: legend level 300 (Expected LegendPoints Level 300 · Points 11118000), so LegendPoints bucket edit was accepted**; same save also carried crafting parts/plants 9999, valuables 999, MilitaryTech/tokens 9999, winter presents 3999, inhibitors 120, Traversal/Combat already max | app.log 13:08:25 UTC+8; changes.json 41; session 20261231-125559 |

## In-game verification checklist (to fill after a real send-back)

1. Before editing, save DL2 on the PS5, go to the home screen, download with Pilgrim Garage.
2. Record layout evidence in `docs/dl2-ps5-layout.md`.
3. Make one change (skill value and item stat). Save edits, prepare encrypted save.
4. DELETE the DL2 save on the PS5 (Settings → Saved Data and Game/App Settings → Saved Data (PS5) → Delete).
5. Send back; on PS5 open Data Transfer → pick Pilgrim Garage → Start Transfer; do not press the console power button.
6. Launch DL2, load the save, confirm the edit is visible; also test **Put the originals back** restores the original.
7. If the game rejects the save, isolate in this order and log each attempt:
   a. CRC correctness (`python -m engine.dl2 verify` on the inner file; all type-2 CRCs OK),
   b. gzip framing (same framing as the decrypted input; deterministic gzip when gzipped),
   c. encrypt input set (`sce_sys/param.sfo`, directory names/relative paths, manifest headers),
   d. account ID (16 hex, byte order from the transfer catalogue),
   e. inner file layout delta vs PC `.sav` (RTTI fields/markers).
8. Firmware: 14.40 has a reported send-back problem (Echo `0x92` body 4000000; Save Garage issue #126,
   `docs/transfer-network.md`); the app refuses send-back on 14.40. Record firmware for every attempt.


## Result (2026-12-30)

- Edit read by game: item amount/count `Valuable_Smartphone` 1 → 999 (miscellaneous/valuables row);
  the PS5 loaded the sent save and showed the edited count. CRC64 recomputation, gzip framing and
  the encrypt input set (`sdimg_DATA/` workspace with `sce_sys/param.sfo`) were accepted by the game.
- PS5 send-back UI: on the "Select data to transfer" screen tick **User Data** only; leave **Console
  Settings** unticked; **Games and Apps** is greyed out (the PC source only offers save data).
- Reuse for later rounds: the library keeps `original/` (untouched encrypted download), `decrypted/`
  (layout), `edited/` (last edited save + changes.json) and `upload/encrypted.img` with `preparedHash`.
  Selecting the save in Saved Saves → Edit loads `edited/` so it can be edited again and re-sent; if
  the edited file is unchanged the prepared image is reused without another GarlicSaves encrypt job,
  and any new edit changes the hash so Prepare runs exactly one new encrypt job.
- **2026-12-31 round (session 20261231-125559)**: `LegendPoints` bucket edit accepted in-game —
  user confirmed legend level 300 after send (set from Level 12/26,499 to Level 300/11,118,000;
  Inhibitors set to 120 in the same save). Same send included crafting materials/plants at 9999,
  valuables at 999, MilitaryTech and SpecialInfected tokens at 9999, winter presents at 3999.
  The user has not separately reported whether Inhibitors (health/stamina) changed in-game.
- Still to test: **Put the originals back**, Inhibitors health/stamina effect, skill edits,
  item ID swap (katana/weapon presets), and PS4/DL1/Beast on real hardware.
