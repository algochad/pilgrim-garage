# Multi-game support (Dying Light 2, The Beast, Dying Light 1)

Added 2026-12-31. The app detects the game from the save contents and, for PS5 downloads, from
the title ID in the Data Transfer catalogue.

| Game | Platform | Parser | Status |
|---|---|---|---|
| Dying Light 2: Stay Human | PS5 (PPSA02261/02262/04124/04197), PC `.sav` | `dl2` (dl2save + dl2rtti) | Full editor; PS5 round trip verified in game (item counts) |
| Dying Light: The Beast | PS5 (PPSA24002 NA, PPSA24003/PPSA24202 EU), PC `.sav` | `sgd-beast` (sgdsave.py) | Generic SGD object parser + readable inventory/skills/money; synthetic round-trip tests pass; **not yet verified with a real Beast save or in game** |
| Dying Light (2015) | PC `.sav` only | `dl1` (dl1save.py) | Money, skill trees (every stored copy) + experience, weapon condition/rounds, item counts, ammo; synthetic round-trip tests pass; **not verified in game** |

## Why Dying Light 1 is PC-only

Dying Light 1 on PS5 runs the PS4 build and stores a PS4-format save. The PS5 Data Transfer
workflow here (PS5 `sdimg_DATA` workspace, GarlicSaves PS5 decrypt/encrypt) targets native PS5
saves. Dying Light 1 PC saves are gzip-compressed files in the user's Dying Light profile
(`save_*.sav` / `save_coop_*.sav`); open them with **Connect → Or open a PC .sav file**.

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
