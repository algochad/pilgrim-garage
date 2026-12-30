# Multi-game support (Dying Light 2, The Beast, Dying Light 1)

Added 2026-12-31. The app detects the game from the save contents and, for PS5 downloads, from
the title ID in the Data Transfer catalogue.

| Game | Platforms supported | Parser | Status |
|---|---|---|---|
| Dying Light 2: Stay Human | PS5 (`PPSA02261/02262/04124/04197`), PS4 (`CUSA12555/12584/25227/28617/28743` via USB pair), PC `.sav` | `dl2` (dl2save + dl2rtti) | Full editor; PS5 round trip verified in game (item counts); PS4 pair flow implemented, not yet run on hardware |
| Dying Light: The Beast | PS5 (`PPSA24002` NA, `PPSA24003`/`PPSA24202` EU), PC `.sav` | `sgd-beast` (sgdsave.py) | Generic SGD object parser + readable inventory/skills/money; synthetic round-trip tests pass; **not yet verified with a real Beast save or in game**. **No PS4 version exists** — Techland cancelled the PS4/Xbox One release |
| Dying Light (2015) | PS4 USB pair (`CUSA00050/00078/01090/01466/03991` etc.), PS5 via PS4 backwards-compatible save, PC `.sav` | `dl1` (dl1save.py) | Money, skill trees (every stored copy) + experience, weapon condition/rounds, item counts, ammo; synthetic round-trip tests pass; **not verified in game** |

## Platform coverage note

- **The Beast** is PS5 + PC only (no PS4 build was released).
- **Dying Light 1** has no native PS5 save; the PS5 plays the PS4 build, so its save is handled by
  the **PS4 USB pair** flow (and PC `.sav`).
- **Dying Light 2** has native PS5, PS4 and PC versions; all three are handled.

## PS4 flow (USB pair + GarlicSaves PS4)

PS4 saves are a pair: the encrypted save image plus a matching `.bin` sealed-key companion.
There is no network Data Transfer for PS4. The workflow is:

1. **On the PS4**: Settings → Application Saved Data Management → Saved Data in System Storage →
   Copy to USB Storage Device → choose the game → copy.
2. **On the PC**: the USB drive contains
   `PS4/SAVEDATA/<16-hex account>/<CUSA title>/` with the save file and its `.bin` companion.
   In the app **Connect → PS4 save from USB**, pick both files (and optionally the 16-hex account
   ID — read from `sce_sys/param.sfo` when present).
3. The app uploads the pair to GarlicSaves `decrypt` with `platform=ps4`, stores the untouched
   original pair under `library/<session>/original/ps4/`, decrypts, detects the game and opens
   the editor.
4. Edit, **Save edits**, then **Send back → Prepare encrypted PS4 files** (`encrypt` job with
   `platform=ps4`, `account_id`). GarlicSaves returns the encrypted save **and** the new `.bin`.
5. Copy both output files back into the same `PS4/SAVEDATA/<account>/<CUSA>/` folder on the USB
   drive (keep the original pair as backup), eject safely, plug into the PS4, then
   **Settings → Application Saved Data Management → Saved Data on USB Storage Device → Copy to
   System Storage** → the game → confirm overwrite.
6. Launch the game and load the save.

The prepared PS4 output is reused while the edited save is unchanged (`ps4PreparedHash`); a new
edit requires one new GarlicSaves encrypt job.

## PC flow

PC saves are opened directly with **Connect → Or open a PC .sav file** (no network). Dying Light 1
PC saves are gzip files `save_*.sav` / `save_coop_*.sav`; DL2/The Beast use `save_main_0.sav`.

## Repositories researched

- **Universal Save Editor** (Lucasifium, GPL-3.0) — `src/fmt/sgd.rs` (Dying Light 2 / The Beast
  SGD object stream), `src/fmt/dl1.rs` (Dying Light 1), `src/game_ui/screens2/dying_light.rs` and
  `dying_light2.rs` (which fields players edit). Ported as format logic into `engine/sgdsave.py`
  and `engine/dl1save.py`; attribution in `NOTICE`.
- **SteffenL/file-format-docs** — Dying Light 2 / The Beast encoding (`gzip` + CRC-64/WE over
  SGDS/SGDD segments), Dying Light 1 chunk templates (`GameSave.bt`, `SgChunk101.bt`,
  `SgChunk102.bt`).
- **SaveTailor / SteffenL** — feature reference for Dying Light 2 / The Beast (inventory, skills,
  map fog, outfits; progression levels/points including legend/inhibitors).
- **zCaazual/Dying_Light_1_Save_Editor** — closed-source capability reference (PC/PS4/PS5 DL1
  editor; inventory, storage, skills, quests, outfits, weapons, blueprints, collectibles, fog,
  buggy). No code copied.
- **andshrew/PlayStation-Titles** — PS5 title IDs for DL2 and The Beast (`PPSA24002/24003/24202`).

## What The Beast support exposes

- Generic numeric fields from the SGD object stream (class / object / field), excluding `*Id`
  and `Seed` links.
- Curated groups:
  - **Player**: `Cash`, `Health`
  - **Skills**: `SkillInstance/<skill>/SkillLevel` (mirrored to the matching `BuffInstance`
    stack count when present)
  - **Weapons** / **Stash weapons**: `Condition` (0–9999), `Repairs done` (0–99)
  - **Crafting parts** / **Items** / **Stash**: stack `Count` (max 999; `UV Shroom` max 99)
- `Condition` for bows (`-1`) is left alone (non-wearing) and not offered as editable.
- Every edit writes in place, preserves decompressed length, and recomputes CRC-64 on all
  type-2 SGDS/SGDD segments. `gzip` framing is preserved.

## What Dying Light 1 support exposes

- `Player/Money` (0–99,999,999)
- `Skill trees/<Agility|Power|Survivor|Reputation|Legend|Driver>` — every stored copy (summary
  + player copy) is written together; caps 25/25/25/99/250/25
- `Experience/<tree>` (0–999,999,999)
- Weapons / Backpack / Stash weapons / Stash: `Condition` (0–9999), `Rounds loaded` (0–999),
  `Count` (0–999,999; minimum 2 for items that have condition)
- Ammo / Stash ammo counts (0–9999)

Edits keep the decompressed length and preserve gzip framing. Dying Light 1 saves have no
checksum.

## Game detection

`engine/gameformats.py`:
1. Dying Light 1: decompressed body starts `FF FF FF FF 00 00 00 00` and has the `Runner` skill
   tree marker.
2. The Beast: body contains `SGDd` + `Savegame::` (Techland SGD class descriptions); if title ID
   is a Beast title, load with `sgdsave` directly.
3. Dying Light 2: otherwise parsed by `dl2save` (RTTI Patch18+); if that fails, the generic SGD
   parser handles it.

## UI

- Edit header shows the detected game badge.
- Dying Light 2 keeps the Skills / Inventory / Unlockables / Segments tabs.
- The Beast and Dying Light 1 show **Fields** + **Change log** tabs: a searchable, group-filtered
  value table (group, field, value range, Apply). **Save edits**, Undo, Discard, export, version
  chain, modification tree and PS5 send-back work the same way.
- PS5 account chooser shows the game name when several saves are present.

## Known limits / open questions

- The Beast and Dying Light 1 edits are synthetic-fixture tested only; verify in-game and
  record results in `docs/ps5-roundtrip-log.md` before treating them as safe.
- Beast stack caps (999), condition max (9999) and skill max (32767) follow Universal Save
  Editor's bounds; the real game may clamp differently.
- Dying Light 1 skill levels can be recalculated by the game from experience; raise both level
  and experience as noted by the reference editor.
- No support for adding absent RTTI/SGD records or resizing saves in any game.
