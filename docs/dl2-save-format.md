# Dying Light 2 save format — verified and referenced facts

Sources: the MIT reference parser `vendor/dl2-save-editor/src/file_analyser.rs` and
`struct_data.rs` (Marcel-TO, zCaazual; cited by line), direct inspection of the three raw sample
saves (`vendor/dl2-save-editor/samples/`), and the project brief. The checksum tool
`B-a-t-a-n-g/Dying_Light_2_Checksum` was read only as a cross-check (no code copied).

**[inferred]** = not proven from the reference or samples.

## 1. Container

- A PC save is either gzip-compressed (magic bytes `1F 8B`) or a raw decompressed body.
  `load_save_file_pc` detects gzip and inflates it before parsing
  (`file_analyser.rs:169-200`); `export_save_for_pc` compresses with `GzEncoder`
  (`file_analyser.rs:204-211`). Save Garage's brief specifies gzip detection via bytes 31,139.
- The three vendor samples are **raw** (not gzip), sizes: `endgame.sav` 920,721 bytes,
  `ghost.sav` 1,647,349 bytes, `christmas.sav` 1,160,253 bytes (measured).
- A decompressed body starts `FF FF FF FF 00 00 00 00 …` (measured on all three samples; brief).
- Containers parsed:
  - **PC**: the decompressed file body directly.
  - **PS5**: unknown inner layout inside the decrypted save image; see
    `docs/open-questions.md` §1 and `docs/dl2-ps5-layout.md` (Phase 3). The Phase-1 parser must
    not assume the PS5 inner file equals the PC file until verified on a real download.

## 2. Version string

- Regex `EVersion::Patch[A-Za-z0-9_]+` over the file bytes, first match
  (`file_analyser.rs:1164-1181` `get_game_version`); returns `"Unknown"` if absent.
- Samples (measured): `endgame.sav` → `EVersion::Patch18_v112`; `ghost.sav` and
  `christmas.sav` → `EVersion::Patch20_v116`. The string changes per game patch.

## 3. Skills section

- Start marker: ASCII `Skills::SkillInstance` (`file_analyser.rs:29`).
- End marker: ASCII `ProgressionState::EElementVersion` (33 bytes, `file_analyser.rs:32-36`).
  Both are searched from offset 0 and from the start marker respectively; failure to find either
  is an error (`file_analyser.rs:67-74`).
- `skill_data_range = content[skill_start_index - 1 .. skill_end_index]` (one byte before the
  start marker, `file_analyser.rs:76`).
- Base skills: regex `([A-Za-z0-9_]+_skill)` over the range, excluding names containing `LP_`
  (`file_analyser.rs:454-476`). Legend skills: regex `(LP_[A-Za-z0-9_]+_skill)`
  (`file_analyser.rs:479-503`).
- Each skill's value is the **2-byte little-endian u16 immediately after the skill name string**
  (`file_analyser.rs:519-534`, `struct_data.rs:164-176` `SkillItem::new`:
  `u16::from_le_bytes(points_data)`). Offsets are resolved by searching for each name from the
  previous match (`file_analyser.rs:517-519`); editing writes the u16 at
  `skill.index + skill.size` (`file_analyser.rs:237-259` `edit_skill`).
- If no base skill is found the file is rejected (`file_analyser.rs:82-84`).
- Measured matches in the sample files (raw regex count; base count includes names Rust later
  filters): `endgame.sav` base 78 / legend 10; `ghost.sav` base 87 / legend 16;
  `christmas.sav` base 81 / legend 15.

## 4. Unlockables

- Start marker: the **last** occurrence of the 15-byte
  `Main\x01\x00\x00\x00\x05\x00Other` (`file_analyser.rs:38-41,587-598`).
- Within the rest of the file, strings prefixed `Collectable_`, `Craftplan_`, `ToolSkin_`
  (Rust `format!("{:?}_", ItemTypeEnum::…)`, `file_analyser.rs:608-635`) are found, each read to
  its NUL terminator as the full ID (`file_analyser.rs:644-665`, `get_full_string` at
  `:1608-1624`), sorted by file offset. No such string is an error
  (`file_analyser.rs:635-637`).

## 5. Inventory rows and items

- Inventory start: after the first unlockable (`index + size`), the first `\x00SGDs` is found and
  the inventory start is `start + position - 36` (`file_analyser.rs:680-714`); fallback:
  end of last unlockable + 76 (`file_analyser.rs:715-731`). **[inferred]** the exact off-by-one
  of the `-36` is an artifact of the reference parser; Phase 1 mirrors it and proves behaviour
  with byte-identical round trips.
- Rows: `get_all_items` (`file_analyser.rs:732-877`) loops from the inventory start; each row is
  a run of `SGDs` chunks followed by their item ID matches; a row with no chunks ends the loop.
- Chunk layout (`file_analyser.rs:1029-1116` `find_all_inventory_chunks`): each `SGDs` sequence is
  preceded by 41 bytes (`data_offset = 2 + 2 + 4 + 4 + 4 + 25`, `:1044-1056`):
  | Offset from `data_index` | Size | Field |
  |---|---|---|
  | +0 | u16 LE | level (`level_value`) |
  | +2 | u16 LE | seed (`seed_value`) |
  | +4 | u32 LE | amount (`amount_value`) |
  | +8 | f32 LE | durability (`durability_value`, e.g. 100.0) |
  | +12 | u32 LE | counter_stats (`counter_stats_value`) |
  | +16 | 25 bytes | space (opaque) |
  | +41 | 4 bytes ASCII | `SGDs` |
  Values are decoded in `struct_data.rs:40-83` (`InventoryChunk::new`). `data_index = match_index
  - 41` where `match_index` is the position of the `SGDs` ASCII run.
- Item/mod matching (`file_analyser.rs:1264-1404` `find_amount_of_matches`): regex
  `(?:[a-zA-Z0-9_]{4,}(?:\x00*))*SGDs`; only matches longer than 4 bytes, containing `_` or one of
  the eight hard-coded NightRunner items, and with a positive u16 length stored two bytes before
  the match (`content[index-2..index]`), are kept. Names containing `mod`/`charm` are mods
  (`validate_item_or_mod`, `:879-881`); bullets/craftplans after bows/firearms/guns/harpoons and
  outfit-like names near another outfit are treated as mods/transmogs (`:883-915`).
- Item record: `InventoryItem` stores `name` (matched string without `SGDs`, NUL/`\x01` stripped),
  `index` (start offset of the matched string), `size` (matched string length), the chunk values,
  and its mods (`struct_data.rs:105-133`, `file_analyser.rs:795-855`). The chunk list is mapped
  to items in reverse chunk order (`chunk_counter` from `chunks.len()-1` down,
  `file_analyser.rs:774-812`) — **[inferred]** "mirrored" per the reference comment at `:796`;
  Phase 1 tests confirm mapping stability.
- Rows are named from the item-ID files `vendor/dl2-save-editor/IDs/*.txt` by majority vote
  among Tokens/Tickets, Equipment, Outfits/Craftresources, Consumables, Accessories, Quest Items,
  Ammunition, Weapons, Items (`file_analyser.rs:917-1027` `create_item_row`). Item display name
  comes from a substring match of an ID from those lists.

## 6. Editing rules and why records cannot grow

- **Skill edit**: write the u16 at `name_index + name_length` (`edit_skill`,
  `file_analyser.rs:237-259`).
- **Item stats edit** (`edit_inventory_item_chunk`, `file_analyser.rs:274-327`): write u16 level at
  chunk index+0, u16 seed at +2, u32 amount at +4, f32 durability at +8 (little-endian). The
  reference does not resize anything; all writes are in place.
- **Item ID swap**: the reference zeroes `current_item_size - 4` bytes at `current_item_index`
  (leaving the trailing 4 bytes, the old `SGDs` suffix), then writes the new ID bytes at
  `current_item_index` (`file_analyser.rs:288-323`, comment at `:279`). A new ID that does not fit
  the record's capacity (`size - 4`) can only be written by overwriting the suffix or resizing —
  forbidden. `swapItemId` therefore accepts only IDs whose UTF-8 byte length ≤ `size - 4` and
  raises a typed error otherwise.
- **No resizing**: the game and the parser's offset arithmetic assume fixed record sizes and
  string length prefixes; the save body's length must never change. Phase 1 asserts
  `len(body_after) == len(body_before)` and byte-identical `parse → serialize` when unchanged.
- Removing items (`remove_inventory_item`, `file_analyser.rs:406-430`) only zeroes the ID record
  and its 37-byte chunk in place. Phase 1 exposes it only if proven safe; otherwise not exposed.

## 7. SGDS / SGDD segments and CRC-64

### 7.1 Verified layout (discrepancy with the brief, resolved against samples and the checksum script)

The brief described a 20-byte header `magic | size@+4 | crc@+8 | type@+16`. Scanning the actual
sample files and the checksum reference show the real field order is:

- **Type 2** (checksummed) — 20-byte header:
  | Offset | Size | Field |
  |---|---|---|
  | +0 | 4 | magic ASCII `SGDS` or `SGDD` |
  | +4 | u32 LE | type (`2`) |
  | +8 | u64 LE | stored CRC-64 of the payload |
  | +16 | u32 LE | payload size |
  then `size` bytes of payload starting at +20.
- **Type 1** (CRC skipped) — 12-byte header:
  | Offset | Size | Field |
  |---|---|---|
  | +0 | 4 | magic ASCII `SGDS` or `SGDD` |
  | +4 | u32 LE | type (`1`) |
  | +8 | u32 LE | payload size |
  then `size` bytes of payload starting at +12. There is no CRC field.
- Evidence: `endgame.sav` at 0x10C has `SGDD 02 00 00 00 | 03 AE 85 2A 2A 1B FE AD | 4B 06 00 00`
  → type 2, CRC matching payload, size 1611, payload starts at 0x120 with `SGDd…`; the checksum
  reference unpacks the same order `<IIQI` (magic, type, crc, size). `ghost.sav` at 0x118 has
  `SGDD 01 00 00 00 | 4B 06 00 00` → type 1, size 1611, payload starts at +12 with `SGDd…`.
  The checksum reference's type-1 branch reads size from +16 and therefore reports size 1 for
  type 1; it skips the CRC, so this does not affect CRCs, but it is why a type-1 segment's size
  must be read from +8.
- Measured segment counts (byte scan with plausibility check):
  - `endgame.sav`: **22 SGDS + 22 SGDD, all type 2** (44 checksummed segments; all 44 CRCs OK).
    (The brief said 11 of each; the measured count is 22 of each.)
  - `ghost.sav`: 25 SGDS + 25 SGDD, all type 1 (no CRCs).
  - `christmas.sav`: 25 SGDS + 25 SGDD, all type 1 (no CRCs).
- **[inferred]** segment types other than 1 and 2 are treated as unsupported (no CRC update; the
  checksum reference also skips them). Phase 1 reports them in the segment list without editing.

### 7.2 CRC-64

- Parameters (brief; confirmed by matching stored CRCs): width 64, polynomial
  `0xAD93D23594C935A9`, init `0xFFFFFFFFFFFFFFFF`, refin=true, refout=true, xorout
  `0xFFFFFFFFFFFFFFFF`.
- Reflected right-shift implementation uses the bit-reversed polynomial
  `0x95AC9329AC4BC9B5` (the table check value `table[1] = 0x7AD870C830358979` and the pseudorandom
  entry `table[128] = 0x95AC9329AC4BC9B5` in the reference match this). Check value for ASCII
  `"123456789"` is `0x3558E8E979F60D7E`. Computing over the type-2 payload of the first
  `SGDD` in `endgame.sav` gives `0xADFE1B2A2A85AE03`, exactly the stored CRC.
- CRC covers **only the payload** (after the header); type-1 segments are skipped.
- Before export, every type-2 SGDS/SGDD segment whose payload changed (or any mismatched type-2
  segment when `fix-crc` is requested) gets its CRC recomputed and written LE at header+8.
- Segment detection is by scanning for `SGDS`/`SGDD` magic with plausible type/size and bounding
  checks; false positives inside payloads are rejected by type/size bounds (Phase 1 tests include
  truncated and random inputs).

## 8. Gzip

- If input starts `1F 8B`, inflate with gzip; otherwise treat as raw.
- Export: if input was gzipped, re-gzip deterministically (mtime=0); if raw, write raw. Never
  switch framing. Round-trip test: gzip(raw(samples)) → load → serialize → gunzip equals raw
  output.

## 9. Open format questions

Listed in `docs/open-questions.md`. Hardware-only unknowns come first, starting with what files
are inside a decrypted DL2 PS5 save.


## 10. Patch20 samples (ghost.sav, christmas.sav) — heuristic parser limitation, solved by RTTI

The heuristic string scanner ported from DL2_Save_Editor (`§2-§6`) parses version, skills,
unlockables and all 50 SGDS/SGDD type-1 segments on the two `EVersion::Patch20_v116` samples and
round-trips them byte-identically, but finds **no inventory rows**: its `find_first_sgd_index`
skips candidate `SGDs` markers whose two preceding indicator bytes are zero
(`file_analyser.rs:1137-1149`) and returns `Ok(0)` on these saves, and their inventory bytes do not
decode to sane `level/seed/amount/durability` under its fixed 41-byte offsets. That heuristic is
only the fallback now. The real typed layout (RTTI, §13) reads both Patch18_v112 and
Patch20_v116 completely: `ghost.sav` has 1,146 inventory items and `christmas.sav` 958, verified
below. No offsets were guessed.

## 11. Shorter item ID swap (in-place, verified)

`swapItemId` mirrors `edit_inventory_item_chunk` (`file_analyser.rs:288-323`): the fixed ID slot
(record size − 4, the trailing 4 bytes being the item's lowercase `SGDs` sub-segment marker) is
zero-filled and the new ASCII ID (`[A-Za-z0-9_]+`, containing `_`) is written at its start.
The 2-byte length/capacity prefix before the ID is left unchanged (as the reference does).
Padding with NULs makes the item's `SGDs` marker look like a chunk marker to the reference's
`get_sgd_matches` regex; `engine/dl2save.py` therefore stops chunk detection at markers that
end a valid `[u16 capacity][ID][NUL padding]` record (`_looks_like_item_record_end`), so an
edited save re-parses with the same rows, item order and chunk values. Verified by tests.

## 12. Implemented status

- `engine/dl2save.py` implements: `loadSave(bytes)` (gzip/raw, remembers framing), version,
  base/legend skills + `setSkill`, unlockables (read-only), inventory rows/items/chunks,
  `setItemField` (level, seed, amount, durability), `swapItemId`, SGDS/SGDD segment list with
  CRC status, `fixCrc`, `serialize` (byte-identical when unchanged; type-2 CRCs recomputed after
  edits; deterministic re-gzip iff input was gzipped; length invariant enforced), `verify`,
  `undo_last`/`undo_all`.
- Tests: `tests/test_dl2save.py` (25 tests) covering all Phase 1 acceptance items and the RTTI
  parser/editor on all three samples.


## 13. RTTI object graph — the real typed layout (Patch18 and Patch20+)

Sources: `SteffenL/file-format-docs`, `games/dying-light-2/GameSave.bt` and `index.md` (AGPL-3.0,
cloned read-only under `reference/` and **not** vendored; no template code copied — only the format
facts below, re-implemented independently in Python), plus direct verification against all three
vendor samples (`endgame.sav` Patch18_v112, `ghost.sav`/`christmas.sav` Patch20_v116).

### 13.1 Container inside the decompressed body

```
file_t:
  i32 magic = -1                 ; 0xFFFFFFFF
  u32 b = 0
  u32 c = 35                     ; observed constant
  u32 game_version_num           ; 112 (Patch18_v112), 116 (Patch20_v116)
  string_t version_name          ; u16 len + "EVersion::Patch20_v116"
  string_t d                     ; "PH"
  u32 e = 0
  u32 f_size
  S001 { u32 count; u32 types[count]; S002 chunks[count]; }
S002 chunk: u32 a; u32 b_size; S003(within b_size)
S003: u32 a; u32 version; string_t version_name; u32 b; u32 c_size;
      S004 c_data[c_size]; u32 d; u32 e_size; byte e_data[e_size]
S004: u8 present; if present: u32 size; S005 payload[size]
```
(`string_t` is a u16 byte-length followed by that many Latin-1/ASCII bytes.)

`S005` is a type-definition segment plus a member-data segment:

- **SGDD** (uppercase): `magic "SGDD"`, `u32 type` (1 or 2; if 2 a `u64` CRC follows), `u32 size`;
  payload of `SGDd` entries: `magic "SGDd"`, `u32 a`, `u32 b_size`; payload is an RTTI class
  definition: `u64 index`, `i32 likely_version`, `string_t class_name`, `i32 field_count`,
  `fields[field_count]` each `string_t field_name`, `i16 field_type`.
- **SGDm**: `magic "SGDm"`, `u32 f`, `u32 g`, `u64 h` (root object reference; 20 bytes).
- **SGDS** (uppercase): `magic "SGDS"`, `u32 type` (1 or 2; if 2 a `u64` CRC follows), `u32 size`;
  payload of `SGDs` entries: `magic "SGDs"` (lowercase s), `i32 a`, `i32 payload_size`, then
  payload: `u64 object_id`, `u64 rtti_class_index`, then the class fields encoded per the SGDD
  field definitions of the chunk.

Field type codes observed (from the template enum and verified by exact payload consumption):
`2` int8, `3` int16, `5` int32, `6` uint32, `7` uint64, `8` 8-byte value (U008),
`9` float32, `11` bool (1 byte), `12` string_t, `14` vector3 (3×f32), `20` pair(i32, string_t),
`25` vector<uint64>, `30` vector<string_t>, `39`/`40` vector<byte> (u32 count + bytes),
`41` vector<int16>, `43`/`44` vector<int32>, `56` vector<u64 ptr>, `57` vector<uint64>,
`85` pointer (u64), `86` vector<u64 ptr>. `rtt_pointer_t` values are object IDs matching the
`object_id` of another SGDS entry in the same segment.

### 13.2 Verification measurements (all three samples)

A generic parser over every member entry consumed exactly the entry payload size for
17,202/17,249 entries in `ghost.sav`, 12,355/12,361 in `christmas.sav` and 7,289/7,312 in
`endgame.sav`. Every mismatch is in two classes that the template handles with custom,
hard-coded layouts (`Savegame::Difficulty::Trigger`: 3 each; `Savegame::Challenges::Challenge`:
44/3/20). Every class used by the editor (`Skills::SkillInstance`,
`Savegame::Inventory::Item`, `Savegame::Inventory::ItemId`, `Savegame::Inventory::BaseItem::Mod`,
`Savegame::ProgressionState::Bucket`) parses with exact consumption on all entries.

### 13.3 Skills

Class `Skills::SkillInstance`: `m_NameId` (string, e.g. `height_jump`, legend names start
`LP_`), `m_SkillLevel` (int16), `m_SkillSlot` (int8), `m_LearnMethod` (pair<int32,string>,
e.g. `(1,"Cheat")`, `(0,"Learned")`).

| sample | base skills | legend skills | example |
|---|---|---|---|
| `ghost.sav` | 72 | 15 | `height_jump` = 1; `LP_1h_slash_dmg` = 25 |
| `christmas.sav` | 66 | 14 | `LP_1h_slash_dmg` = 30000 |
| `endgame.sav` | 68 | 10 | `height_jump` = 1; `LP_1h_slash_dmg` = 25 |

The heuristic scanner's u16 values after `name_skill` were not the real skill level (e.g.
`height_jump_skill` 255 vs the RTTI `m_SkillLevel` 1). The RTTI value is authoritative.
`engine/dl2save.py` exposes `find_skill('height_jump')` and the legacy alias
`find_skill('height_jump_skill')`, and writes the int16 at `m_SkillLevel`'s exact offset
(accepted range 0..32767 for this signed field).

### 13.4 Inventory

Class `Savegame::Inventory::Item` fields (names fixed; offsets per entry depend on vector sizes
before them, so they are computed per entry):
`m_SlotId` int16, `m_IsVisited` bool, `m_Id` ptr, `m_CraftPlanId` ptr, `m_BulletId` ptr,
`m_BaseCraftItemId` ptr, `m_BlueprintId` uint64, `m_Mods` vector<ptr>, `m_CraftParts`
vector<ptr>, `m_Seed` int32, `m_Count` int32, `m_Condition` float32, `m_RepairsDone` int32,
`m_TakenOnArena` bool, `m_Antizin` float, `m_EvolvingItemXP` float,
`m_EvolvingItemCooldownTimeLeft` float, `m_CounterStatisticsValue` uint32,
`m_ItemAppearanceId` ptr (Patch18), plus `m_ShootMode` pair (Patch20).

- **Name**: `m_Id` points to a `Savegame::Inventory::ItemId` entry `{m_Id: int32, m_NameId:
  string_t}` in the same chunk; `m_NameId` is the item ID (e.g. `Token_Exploration`,
  `Chapter1_Elite_Mission_Ticket`). All items resolved in all samples.
- **Level and seed**: `m_Seed` is a packed u32: low u16 = level (stored ×1024, e.g. 3072, 4096,
  6144, 9216), high u16 = seed. This matches the heuristic parser's separate `level`/`seed`
  fields on `endgame.sav` (e.g. item `Chapter2_Regular_Mission_Ticket`: level 3072, seed 7312 =
  `0x1C900C00`). Writes go to the two u16 halves in place.
- **Amount**: `m_Count` int32 (values like 999, 9999, 99999999; editable 0..2^31-1 in the RTTI
  path).
- **Durability**: `m_Condition` float32 (e.g. 149.0, 209.0; `-1.0` means not applicable).
- **Counter stats**: `m_CounterStatisticsValue` uint32 (read-only in the editor).
- **Mods**: `m_Mods` pointers → `Savegame::Inventory::BaseItem::Mod {m_Id ptr, m_Condition,
  m_Cooldown, m_ActiveTime}` → `ItemId.m_NameId`, exposed as names (read-only).
- Item counts: `ghost.sav` 1,146; `christmas.sav` 958; `endgame.sav` 457 (all names resolved;
  no two items share an ItemId entry in the samples).

Editing implemented and round-trip verified on all three samples (`tests/test_dl2save.py`):
`setItemField` writes level/seed/amount/durability at the computed field offsets; nothing else in
the entry changes.

**Item ID swap (RTTI)**: the ItemId entry's `m_NameId` string_t has capacity =
`entry_payload_end - (string_length_offset + 2)`. `swapItemId` accepts a printable
`[A-Za-z0-9_]+` ID containing `_`, length ≤ capacity, and writes in place:
`u16 new_length + new_id + NUL padding` (same total bytes; no entry/segment resizing).
Re-parsing shows the new name with the same item record and fields. **[inferred]** the game
accepts shorter IDs padded with NULs inside the fixed entry payload; this must be confirmed in
game (PC or PS5) in Phase 4. Items sharing one ItemId entry (none in samples) are refused.

### 13.5 Progression buckets (legend levels, player levels)

Class `Savegame::ProgressionState::Bucket`: `m_Type` pair<int32,string>, `m_Level` uint32,
`m_Points` 8-byte value. Exposed read-only as `save.buckets` (name/level/points). Measured:
Traversal 25, Combat 25, Exploration 1, World 1, Inhibitors 157, LegendPoints 250
(ghost/christmas: LegendPoints 250/300). Edits are not exposed until proven in game.

### 13.6 How the editor chooses a parser

`engine/dl2save.py::loadSave` first parses the outer SGDS/SGDD headers and their CRC status,
then tries `engine/dl2rtti.py::parseRtti` (the typed layout above). If it succeeds (it does on all
three samples), `save.parser == 'rtti'`, skills/items/buckets come from the typed graph, and
unlockables are still listed with the byte scanner. If the body doesn't fit the RTTI structure,
the ported DL2_Save_Editor heuristic parser runs as a fallback (`save.parser == 'legacy'`), with
typed errors instead of crashes. Serialization invariants (length fixed, type-2 CRC-64
recomputed after edits, deterministic re-gzip iff input was gzipped, byte-identical when
unchanged) are shared by both paths.
