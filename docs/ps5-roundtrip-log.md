# PS5 round-trip log

Every real hardware attempt is recorded here with firmware, date, app version, what was tried and
what was observed. **No hardware test has run yet in this build** (no PS5/save/GarlicSaves account
was reachable); nothing below is claimed as verified.

## Hardware attempts

| # | Date | Console / firmware | Step (Connect / Sign in / Pair / Download / Edit / Send) | Expected | Observed | Log / evidence (no secrets) |
|---|---|---|---|---|---|---|
| 1 | 2026-12-30 | PS5-994 / 14.42 (`14420001`) | Connect → Sign in → Pair → Download → Edit/Prepare | real download + decrypt | Connect found PS5 via unicast sweep; Pair needed Linux unprivileged ports (`ip_unprivileged_port_start=1004`) and ufw allow TCP 1004-1005/UDP 1006; Pair and Download succeeded; decrypt produced `sdimg_DATA/.../save_main_0.sav` (gzip, Patch31_v142, RTTI) | docs/dl2-ps5-layout.md; session 20261230-220547. Send-back/in-game result pending |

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
