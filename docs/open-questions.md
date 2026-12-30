# Open questions

Hardware-only unknowns come first; everything not proven has a flag in code and is not exposed
as an edit.

## Hardware-only (need a retail PS5 + DL2 save + GarlicSaves account)

1. **What files are inside a decrypted DL2 PS5 save?** Specifically: file names and sizes, whether
   the inner progress file is gzip-compressed (`1F 8B`), contains `EVersion::Patch…`,
   `Skills::SkillInstance`, `SGDS`/`SGDD`, `Main\x01\x00\x00\x00\x05\x00Other`; `sce_sys/param.sfo`
   metadata (title ID, slot names, account ID). Answered from the first decrypted download
   (`docs/dl2-ps5-layout.md`, Phase 3). Until then, the PS5 inner layout is UNKNOWN and nothing in
   the app assumes it equals the PC save.
2. Does the Phase-1 parser read the PS5 inner progress file unchanged? (gzip or raw, same version
   strings, same skill/inventory sections.) If it differs meaningfully, stop at
   `docs/dl2-ps5-layout.md` with evidence; do not guess offsets.
3. Which PS5 save container does DL2 use (directory save with `sce_sys/param.sfo` + data files, or
   a single image)? How is the PSN account ID represented (16 hex) in the image/param.sfo?
4. Does a re-encrypted edited save load in DL2 on retail PS5, and is the edit visible in-game?
   Isolate in order if rejected: CRC correctness → gzip framing → encrypt input set (`param.sfo`,
   directory names) → account ID. Log each attempt in `docs/ps5-roundtrip-log.md`.
5. Multi-account consoles: how does DL2's save folder appear per account in the transfer
   catalogue, and which entry does the app show? (`dt_backend.py:473` `list_users` provides
   account IDs/names; mapping to DL2 entries needs a real catalogue.)
6. Send-back on system software 14.40: Save Garage reports Echo `0x92` stall and no save-file
   request (`docs/transfer-network.md:60-65`). Confirm whether the same failure affects DL2
   send-back on our test PS5; refuse/warn on 14.40. Needs a 14.40 console or reports.
7. Pairing/download success across system software versions: record firmware in
   `docs/ps5-roundtrip-log.md`; if pairing or send-back fails across two system-software versions,
   record logs and document as experimental (do not loop).
8. IPv6 link-local data address vs global IPv6 (`vendor/poc` changelog, GitHub issue #56): does
   the user's network carry link-local IPv6 to the PS5? The app should fall back/diagnose.

## Software-only (can be answered from samples/upstream)

9. Does the Rust parser's `get_all_items` chunk-to-item reverse mapping behave identically on all
   three samples after a Python port? Verify by round-trip and comparing parsed fields with
   `save.json` files in the upstream repo (not vendored).
10. Unlockables edit: the Rust parser only reads unlockables; prove whether writing is safe (fixed
    string records) before exposing an edit. Until proven, unlockables are read-only.
11. Item removal (`remove_inventory_item`, zeroing an ID record + 37-byte chunk): does the game
    accept zeroed records? Treat as unproven; do not expose unless verified.
12. Durability is an f32; which values are safe (0..100, NaN/negative rejection)? Use finite values
    in [0, 100]? **[inferred]** clamp/validate; prove with a real save.
13. Save version compatibility: sample saves are Patch18_v112 and Patch20_v116. Newer patches may
    change markers/section layout; parser errors must be typed and readable, never guesses.
14. Checksum reference's type-1 size misread: confirm no type-1 segment ever needs a CRC by
    checking any other type values in real saves. Samples contain only types 1 and 2.
15. PS5 firmware detection field: confirm the exact version format from the console discovery
    answer for 14.23/14.40 and how to map to the "known-bad" list (`dt_download.py:53`
    `discovery_versions`).
16. Linux firewall setup on the test machine: confirm inbound TCP 1004-1005 and UDP 1006 are
    allowed for the local subnet (manual rules documented in README/TESTING; the app adds none).
17. Linux packaging: verify `scripts/install_linux.sh` launcher/icon on the user's desktop and
    that the PyInstaller build's bundled paths work for PS5 tool subprocesses (bundle smoke test
    passes for UI/API; PS5 tools need hardware).

18. ~~Patch20 inventory layout~~ **Resolved on the PC samples**: SteffenL/file-format-docs
    `games/dying-light-2/GameSave.bt` documents the typed RTTI object graph; re-implemented in
    `engine/dl2rtti.py`, it reads skills, inventory items (names, level/seed/amount/durability,
    mods) and progression buckets from all three samples including the Patch20_v116
    `ghost.sav`/`christmas.sav` (`docs/dl2-save-format.md` §13). Remaining sub-questions:
    (a) confirm in game that writing `m_SkillLevel`, the packed `m_Seed`, `m_Count`,
    `m_Condition` and a shorter NUL-padded `m_NameId` is accepted (PC and PS5);
    (b) confirm the level scale in `m_Seed` low u16 (observed multiples of 1024: 3072, 4096,
    6144, 9216); (c) whether even newer patches change RTTI class field sets — the parser reads
    field offsets dynamically, so extra fields are tolerated as long as the required fields keep
    their names and types. **User-reported hint (unverified, from a non-retail workflow that this
    app does not support and does not mention in its UI):** decrypted PS5 saves may contain a
    `.sav` file (e.g. `save_main_0.sav`) plus `sce_sys/param.sfo` in a slot folder; the container
    size is fixed; newer game patches also change legend levels, reputation and NG+ data. Treat
    every part of this hint as unconfirmed until the first real Data Transfer download and
    in-game test; capture the exact file listing, versions and section markers in
    `docs/dl2-ps5-layout.md`.
19. RTTI on PS5: whether the decrypted PS5 inner save is the same RTTI file as PC .sav (expected
    if it is a .sav, to be confirmed from the first real download).

