"""Multi-game save detection and dispatch (Dying Light 2, The Beast, Dying Light 1).

Game support matrix (2026-12-31):
  DL2    Dying Light 2: Stay Human    PS5 titles PPSA02261/02262/04124/04197 + PC .sav
  Beast  Dying Light: The Beast       PS5 titles PPSA24002/24003/24202 + PC .sav
  DL1    Dying Light (2015)           PC .sav only (PS5 runs the PS4 build; its PS4 save
                                      format is not part of the PS5 Data Transfer flow)

Format references:
  * DL2/The Beast outer encoding: SteffenL/file-format-docs (gzip + CRC-64/WE SGDS/SGDD)
  * The Beast inner object stream: Universal Save Editor src/fmt/sgd.rs (GPL-3.0)
  * Dying Light 1: Universal Save Editor src/fmt/dl1.rs (GPL-3.0)
"""
from __future__ import annotations

from typing import Any

from . import dl1save, dl2save, sgdsave

GAMES: dict[str, dict[str, Any]] = {
    'dl2': {
        'key': 'dl2', 'name': 'Dying Light 2: Stay Human', 'short': 'Dying Light 2',
        'ps5': True, 'pc': True, 'parser': 'dl2',
        'note': 'Full editor: skills, progression, inventory, weapons.',
    },
    'beast': {
        'key': 'beast', 'name': 'Dying Light: The Beast', 'short': 'The Beast',
        'ps5': True, 'pc': True, 'parser': 'sgd-beast',
        'note': 'Generic + inventory/progression editor (SGD object stream; fields listed by class).',
    },
    'dl1': {
        'key': 'dl1', 'name': 'Dying Light (2015)', 'short': 'Dying Light 1',
        'ps5': False, 'pc': True, 'parser': 'dl1',
        'note': 'PC .sav editor: money, skill trees + experience, weapon condition/rounds, item counts.',
    },
}

# PS5 Data Transfer title IDs we recognise (DL2 + The Beast).
GAME_TITLES: dict[str, tuple[str, str]] = {
    'PPSA02261': ('dl2', 'NA'), 'PPSA02262': ('dl2', 'EU'),
    'PPSA04124': ('dl2', 'EU'), 'PPSA04197': ('dl2', 'JP'),
    'PPSA24002': ('beast', 'NA'), 'PPSA24003': ('beast', 'EU'), 'PPSA24202': ('beast', 'EU'),
}

REGIONS: dict[str, str] = {t: r for t, (_g, r) in GAME_TITLES.items()}


def game_for_title(title: str | None) -> str | None:
    info = GAME_TITLES.get(str(title or '').upper())
    return info[0] if info else None


def game_name(game: str | None) -> str:
    return (GAMES.get(str(game or ''), {}) or {}).get('name') or 'Dying Light save'


def game_short(game: str | None) -> str:
    return (GAMES.get(str(game or ''), {}) or {}).get('short') or 'Dying Light'


def detect_game(data: bytes | bytearray, *, title: str | None = None, name: str | None = None) -> str:
    """Best-effort game detection for a save file (PC or decrypted PS5 file)."""
    hint = game_for_title(title)
    if hint == 'beast':
        if sgdsave.looks(data):
            return 'beast'
    if dl1save.looks(data):
        return 'dl1'
    if sgdsave.looks(data):
        # DL2 and The Beast share the SGD container. Prefer the richer DL2 RTTI parser when it
        # recognises the save (EVersion Patch + skills/rows/buckets); otherwise treat as Beast.
        try:
            s = dl2save.loadSave(bytes(data), name=name)
            if (str(getattr(s, 'version', '')).startswith('EVersion::Patch')
                    and (getattr(s, 'rows', None) or getattr(s, 'buckets', None))):
                return 'dl2'
        except Exception:
            pass
        return 'beast'
    return hint or 'dl2'


def loadSave(data: bytes | bytearray, *, name: str | None = None, game: str | None = None,
             title: str | None = None) -> Any:
    """Load a save of any supported game. Raises a parser-specific error on failure."""
    g = game if game in GAMES else detect_game(data, title=title, name=name)
    if g == 'dl1':
        return dl1save.loadSave(data, name=name)
    if g == 'beast':
        return sgdsave.loadSave(data, name=name, game='beast')
    save = dl2save.loadSave(data, name=name)
    save.game = 'dl2'
    return save


def loadSaveFile(path: Any, *, name: str | None = None, game: str | None = None,
                 title: str | None = None) -> Any:
    from pathlib import Path
    p = Path(path)
    try:
        data = p.read_bytes()
    except OSError as e:
        raise dl2save.InvalidSaveError('cannot read %s: %s' % (p, e)) from None
    save = loadSave(data, name=name or str(p), game=game, title=title)
    save.path = str(p)
    return save


def describe_error(e: BaseException) -> tuple[str, str]:
    """Return (code, message) for an invalid-save error."""
    msg = str(e) or type(e).__name__
    return 'invalid_save', '%s: %s' % (type(e).__name__, msg)
