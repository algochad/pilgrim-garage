# Vendored Dying Light 2 save parser reference (MIT)

Files copied verbatim from [Marcel-TO/DL2_Save_Editor](https://github.com/Marcel-TO/DL2_Save_Editor)
at commit `4d752f24c884412ebce54e331c086ebcb9960808` (recorded in `UPSTREAM_COMMIT`):

- `src/file_analyser.rs`, `src/struct_data.rs` — Rust save parser (`savegame-editor/src-tauri/src/save_logic/`).
- `IDs/*.txt` — item ID lists (`savegame-editor/src-tauri/IDs/`).
- `samples/endgame.sav`, `samples/ghost.sav`, `samples/christmas.sav` — the three MIT-licensed sample
  saves from `savegame-editor/src-tauri/Hawks_Outpost/{Endgame,Ghost,Spooky}/`.
- `LICENSE` — the upstream MIT license.

These files are the reference for `engine/dl2save.py`, a Python port. Attribution: Marcel-TO and
zCaazual, Dying Light 2 Save Editor, MIT License. Full text in `LICENSE` here and in the repo
`NOTICE`.
