# Dying Light 2 PS5 save layout — discovery status

Status: **UNVERIFIED ON HARDWARE**. No retail PS5 + Dying Light 2 save + GarlicSaves account was reachable
while building this version, so no PS5 save image has been decrypted here. Nothing below about the
PS5 inner layout is claimed as observed; the app discovers it from the first real download and
writes the evidence to `<data>/library/<session>/layout.json`. No offsets are guessed.

## What the app does on the first real download (Phase 3 code path)

Implemented in `engine/dl2app.py` (`_finish_download`, `_decrypt_download`, `inspect_decrypted`,
`_parse_sfo`):

1. **Store the untouched encrypted original first.** Every file the PS5 sent for the chosen save
   entry is copied from `lib/Saves/<owner>/<title>/` to `<session>/original/Saves/<owner>/<title>/`
   with a SHA-256 manifest before any decrypt job is submitted (`_copy_originals`).
2. **Decrypt via GarlicSaves.** Candidate files are the files under the downloaded save folder.
   Files ending `.bin` are paired as the sealed-key companion of the matching image where the
   names suggest a pair; each non-`.bin` candidate is tried with its companion first, then alone,
   then remaining files alone (`_decrypt_candidates`). A `decrypt` job is submitted with
   `operation=decrypt`, `include_sce_sys=true`, `platform=ps5` and the file(s) uploaded (a pair is
   sent as a ZIP `files.zip`). Every attempt is logged to `<session>/decrypt-attempts.json`.
   `JobFailed` moves to the next candidate; auth/rate-limit errors stop with the mapped message.
3. **Layout discovery** (`inspect_decrypted`, output in `<session>/layout.json` and shown in the
   Download screen):
   - Lists every decrypted file with its relative path and size.
   - Parses any `param.sfo` (`\x00PSF` header, entries `key/fmt/len/max/offset`; interesting keys
     such as `TITLE_ID`, `ACCOUNT_ID`, `SUB_TITLE`, slot names recorded in `param.fields`).
   - For every file, records whether it is gzip (`1F 8B`), its decompressed body's first bytes
     (`FF FF FF FF 00 00 00 00`), and the presence of `EVersion::`, `SGDS`+`SGDD` and
     `Skills::SkillInstance`.
   - Runs the Phase-1 parser (`engine/dl2save.py`: RTTI first, heuristic fallback) on each
     candidate; records `version`, `parser` (`rtti`/`legacy`), base/legend skill counts,
     inventory item count, row names, unlockable count, CRC status. A file parses as a Dying Light 2
     progress save only if the parser accepts its structure; otherwise the error is recorded.
   - The editor opens the best parsed candidate: a file with a parsed RTTI save (more items
     preferred), else the first parsed candidate. If none parses, the download ends with
     `unsupported_save_layout`, the original stays untouched and nothing is guessed.
4. **PSN account ID for encrypt.** Read from the downloaded transfer catalogue
   (`Transfer-Metadata/metadata.db`, `user_info_tbl.account_id` reversed to `param.sfo` byte order,
   same conversion as Save Garage's `sfo_account_of`), else from `param.sfo` `ACCOUNT_ID`. If
   neither exists, sending back is disabled with a clear message (no guessed account ID).

## What will be recorded here after the first real download

Fill this table from `<session>/layout.json` and the decrypted file listing (do not infer):

| Item | Observed value (to record) |
|---|---|
| PS5 system software / console model | |
| Date / app version / GarlicSaves job id (never job_token) | |
| Downloaded entry path (title ID, account) | |
| Downloaded encrypted file names + sizes + SHA-256 | |
| Files inside the decrypted ZIP (exact names, sizes) | |
| `sce_sys/param.sfo` fields (TITLE_ID, ACCOUNT_ID, SUB_TITLE, slot names) | |
| Progress file name(s) | |
| Progress file framing: gzip or raw; magic bytes | |
| `EVersion::…` version string | |
| Presence of `Skills::SkillInstance`, `SGDS`, `SGDD` | |
| Does `dl2save.loadSave` parse it unchanged? parser (`rtti`/`legacy`), counts, CRC status | |
| If it differs from PC `.sav`: exact delta; stop and document here instead of guessing | |

## Known facts (not PS5-specific)

- PC `.sav` format is fully documented in `docs/dl2-save-format.md` (typed RTTI object graph for
  Patch18_v112 and newer Patch20_v116, verified on the three MIT sample saves).
- **User-reported hint (unverified)**, from a non-retail workflow that this app does not support
  and does not reference in its UI: a decrypted PS5 save may contain a `.sav` file (for example
  `save_main_0.sav`) plus `sce_sys/param.sfo` in a slot folder; the save container size is fixed;
  newer patches may also change legend levels, reputation and NG+ data. This is consistent with
  the app's expectations (decrypted workspace with `sce_sys/param.sfo` + progress file) but must
  be confirmed from the first real Data Transfer download before relying on it.

## Open questions

See `docs/open-questions.md` items 1-8 and 19. Until hardware verification, all Phase 3/4 PS5
items remain **unverified**, and `TESTING.md` is the checklist for the person with the console.


## OBSERVED on retail hardware (first real download, 2026-12-30)

- Console: PS5-994, system software `14.42` (raw `14420001`), PC Wi-Fi `wlp0s20f3`, PS5 `192.168.1.85`.
- Flow: Connect → GarlicSaves sign-in → Pair (after Linux port helper + ufw allow TCP 1004-1005 /
  UDP 1006) → Download (power-button approval).
- Downloaded entry 50, title `PPSA02261` (NA), account/user `1584fb52`, entry type save.
  Downloaded files (both 20,971,520 bytes, stored untouched in `library/<session>/original/`):
  - `Saves/1584fb52/PPSA02261/sdimg_DATA` (save image; decrypt input)
  - `Saves/1584fb52/PPSA02261/sdimg_sce_bu_DATA` (sealed-key `.bin` companion sent with it in the
    decrypt ZIP)
- Decrypt job (`operation=decrypt`, `include_sce_sys=true`, `platform=ps5`) succeeded.
  Decrypted files (relative paths under the decrypt result's top folder `sdimg_DATA/`):

  | File | Size | Notes |
  |---|---|---|
  | `sdimg_DATA/sce_sys/param.sfo` | 2,860 | `FORMAT=ppr`, `CATEGORY=sd`, `ACCOUNT_ID=11a037253c4dba1f`, `MAINTITLE=Saved Data`; TITLE ID `PPSA02261` |
  | `sdimg_DATA/sce_sys/keystone` | 96 | |
  | `sdimg_DATA/SETTINGS.dat` | 7,189 | |
  | `sdimg_DATA/save_main_0.sav` | 113,411 | **gzip (`1F 8B`), decompressed 355,905 bytes**, `EVersion::Patch31_v142`, contains `Skills::SkillInstance`, `SGDS`/`SGDD`; parsed unchanged by `engine/dl2save.py` with parser `rtti`: 15 base + 0 legend skills, 161 items, 8 rows, 16 unlockables, all type-2 CRCs OK |
  | `sdimg_DATA/save_main_0_chp000.sbk` | 112,166 | gzip, decompressed body `EVersion::Patch30_v141`, also RTTI-parsed (checkpoint/backup save) |
  | `sdimg_DATA/chives.json` | 782 | |

- So the PS5 inner progress file is the **same PC `.sav` RTTI format** (gzip), just named
  `save_main_0.sav` inside the decrypted slot folder; the RTTI parser read it unchanged.
- Prepare encrypted save: workspace = decrypted folder tree with the edited
  `sdimg_DATA/save_main_0.sav` replacing the decrypted one; GarlicSaves `encrypt` returned a
  20,971,520-byte `encrypted.img` for account `11a037253c4dba1f` (send-back verification pending).
