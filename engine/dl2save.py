# Pilgrim Garage - Dying Light 2 save core.
#
# Ported from DL2_Save_Editor (https://github.com/Marcel-TO/DL2_Save_Editor) by Marcel-TO and
# zCaazual, MIT License, Copyright (c) 2023 Marcel T.O.  The reference files are vendored in
# vendor/dl2-save-editor/src/file_analyser.rs and struct_data.rs; line numbers in comments refer
# to that snapshot (commit 4d752f24c884412ebce54e331c086ebcb9960808).
#
# MIT License
#
# Permission is hereby granted, free of charge, to any person obtaining a copy of this software
# and associated documentation files (the "Software"), to deal in the Software without
# restriction, including without limitation the rights to use, copy, modify, merge, publish,
# distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the
# Software is furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all copies or
# substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING
# BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND
# NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM,
# DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
"""Dying Light 2 save parser/editor/serializer (PC .sav and, once proven, the PS5 inner file).

Public API:
    save = loadSave(data)                # bytes, gzip or raw; remembers framing
    save.version, save.base_skills, save.legend_skills, save.unlockables, save.rows, save.items
    save.segments                        # SGDS/SGDD headers with CRC status
    save.setSkill(name, value)
    save.setItemField(item, field, value)   # level|seed|amount|durability
    save.swapItemId(item, new_id)        # same size or smaller only
    save.fixCrc()                        # recompute every mismatched type-2 CRC
    save.serialize()                     # byte-identical when unchanged; CRC + gzip invariant
    save.verify()                        # list of problems (empty = OK)

Typed exceptions derive from DL2Error: GzipError, InvalidSaveError, TruncatedError,
EditError, ItemIdTooLongError, LengthInvariantError.
"""
from __future__ import annotations

import gzip
import math
import re
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import sys as _sys
_BASE = Path(getattr(_sys, '_MEIPASS', None) or Path(__file__).resolve().parent.parent)
IDS_DIR = _BASE / 'vendor' / 'dl2-save-editor' / 'IDs'

# --------------------------------------------------------------------------------------------
# Typed errors
# --------------------------------------------------------------------------------------------


class DL2Error(Exception):
    """Base class for every typed DL2 save error."""


class GzipError(DL2Error):
    """Gzip magic present but the stream is truncated, corrupt or has trailing garbage."""


class InvalidSaveError(DL2Error):
    """The bytes are not a Dying Light 2 save this parser understands."""


class TruncatedError(InvalidSaveError):
    """A structure runs past the end of the buffer."""


class EditError(DL2Error):
    """An edit was refused (bad value, unknown item, unproven operation)."""


class ItemIdTooLongError(EditError):
    """The replacement item ID does not fit the existing fixed-size record."""


class LengthInvariantError(DL2Error):
    """The decompressed save length changed (never allowed)."""


# --------------------------------------------------------------------------------------------
# CRC-64 (Dying Light 2 SGDS/SGDD)
# --------------------------------------------------------------------------------------------
# Parameters: width=64 poly=0xAD93D23594C935A9 init=0xFFFFFFFFFFFFFFFF refin=true refout=true
# xorout=0xFFFFFFFFFFFFFFFF.  A reflected right-shifting implementation uses the bit-reversed
# polynomial 0x95AC9329AC4BC9B5 (the same scheme as Dying Light: The Beast).
_CRC_POLY = 0xAD93D23594C935A9
_CRC_POLY_REFLECTED = 0x95AC9329AC4BC9B5
_CRC_INIT = 0xFFFFFFFFFFFFFFFF
_CRC_XOROUT = 0xFFFFFFFFFFFFFFFF
_CRC_TABLE: list[int] | None = None


def _crc_table() -> list[int]:
    global _CRC_TABLE
    if _CRC_TABLE is None:
        table = []
        for i in range(256):
            crc = i
            for _ in range(8):
                crc = (crc >> 1) ^ _CRC_POLY_REFLECTED if crc & 1 else crc >> 1
            table.append(crc & 0xFFFFFFFFFFFFFFFF)
        _CRC_TABLE = table
    return _CRC_TABLE


def crc64(data: bytes | bytearray | memoryview) -> int:
    """CRC-64 of `data` with the Dying Light 2 parameters (check value for b'123456789':
    0x3558E8E979F60D7E)."""
    table = _crc_table()
    crc = _CRC_INIT
    for b in data:
        crc = table[(crc ^ b) & 0xFF] ^ (crc >> 8)
    return (crc ^ _CRC_XOROUT) & 0xFFFFFFFFFFFFFFFF


# --------------------------------------------------------------------------------------------
# Small helpers mirroring file_analyser.rs
# --------------------------------------------------------------------------------------------

SKILLS_START = b'Skills::SkillInstance'
SKILLS_END = b'ProgressionState::EElementVersion'
INVENTORY_MARKER = b'Main\x01\x00\x00\x00\x05\x00Other'
SGD_START = b'\x00SGDs'
SGD_MAGIC = b'SGDs'
_SKILL_BASE_RE = re.compile(r'([A-Za-z0-9_]+_skill)')
_SKILL_LEGEND_RE = re.compile(r'(LP_[A-Za-z0-9_]+_skill)')
_VERSION_RE = re.compile(rb'EVersion::Patch[A-Za-z0-9_]+')
_SGD_MATCH_RE = re.compile(r'[A-Za-z0-9_]*SGDs')
_ITEM_MATCH_RE = re.compile(r'(?:[a-zA-Z0-9_]{4,}(?:\x00*))*SGDs')
_NIGHTRUNNER_ITEMS = (
    'NightRunnerItemSGDs', 'ParachuteSGDs', 'ClimbPickaxeSGDs', 'RopeHookSGDs',
    'BinocularsSGDs', 'LockpickItemSGDs', 'AntizinContainerSGDs', 'BicycleSGDs',
)
_LEVEL_OFFSET = 2
_SEED_OFFSET = 2
_AMOUNT_OFFSET = 4
_DURABILITY_OFFSET = 4
_COUNTER_STATS_OFFSET = 4
_SPACE_OFFSET = 25
_DATA_OFFSET = (_LEVEL_OFFSET + _SEED_OFFSET + _AMOUNT_OFFSET + _DURABILITY_OFFSET
                + _COUNTER_STATS_OFFSET + _SPACE_OFFSET)  # 41
_MAX_ROWS = 1024
_MAX_ITEMS = 100000


def _latin1(data: bytes | bytearray | memoryview, start: int = 0, end: int | None = None) -> str:
    """Lossless 1 byte = 1 char decode so regex offsets equal byte offsets."""
    return bytes(data[start:end]).decode('latin1')


def _find(data: bytes | bytearray, seq: bytes | str, start: int = 0) -> int:
    """Rust get_index_from_sequence: returns offset, or 0 when not found."""
    if isinstance(seq, str):
        seq = seq.encode('latin1')
    if start < 0:
        start = 0
    if start > len(data):
        return 0
    idx = data.find(seq, start)
    return idx if idx >= 0 else 0


def _find_all(data: bytes | bytearray, seq: bytes | str, start: int = 0, end: int | None = None) -> list[int]:
    """Rust get_all_indices_from_sequence (overlapping positions, byte by byte)."""
    if isinstance(seq, str):
        seq = seq.encode('latin1')
    out: list[int] = []
    if not seq:
        return out
    limit = len(data) if end is None else min(end, len(data))
    pos = start
    while True:
        idx = data.find(seq, pos, limit)
        if idx < 0:
            break
        out.append(idx)
        pos = idx + 1
    return out


def _u16(data: bytes | bytearray, at: int) -> int:
    if at < 0 or at + 2 > len(data):
        raise TruncatedError('u16 read out of bounds at offset %d' % at)
    return struct.unpack_from('<H', data, at)[0]


def _u32(data: bytes | bytearray, at: int) -> int:
    if at < 0 or at + 4 > len(data):
        raise TruncatedError('u32 read out of bounds at offset %d' % at)
    return struct.unpack_from('<I', data, at)[0]


def _u64(data: bytes | bytearray, at: int) -> int:
    if at < 0 or at + 8 > len(data):
        raise TruncatedError('u64 read out of bounds at offset %d' % at)
    return struct.unpack_from('<Q', data, at)[0]


def _f32(data: bytes | bytearray, at: int) -> float:
    if at < 0 or at + 4 > len(data):
        raise TruncatedError('f32 read out of bounds at offset %d' % at)
    return struct.unpack_from('<f', data, at)[0]


def _is_savegame_between(content: bytes | bytearray, start: int, end: int) -> bool:
    if start > end:
        return True
    return _find(content[start:end], b'Savegame', 0) > 0


# --------------------------------------------------------------------------------------------
# Data model
# --------------------------------------------------------------------------------------------


@dataclass
class Skill:
    name: str
    index: int
    size: int
    sgd_data: bytes
    points_data: bytes
    value: int
    kind: str = 'base'          # 'base' or 'legend'
    signed: bool = False        # RTTI m_SkillLevel is an int16


@dataclass
class Unlockable:
    name: str
    index: int
    size: int
    sgd_data: bytes


@dataclass
class Mod:
    name: str
    index: int
    data_content: bytes


@dataclass
class InventoryChunk:
    index: int                  # data_index (41 bytes before the SGDs marker)
    level: int
    seed: int
    amount: int
    durability: float
    counter_stats: int
    space: bytes
    lvl_raw: bytes
    seed_raw: bytes
    amount_raw: bytes
    durability_raw: bytes
    counter_stats_raw: bytes
    offsets: dict[str, int] | None = None

    @classmethod
    def read(cls, data: bytes | bytearray, data_index: int) -> 'InventoryChunk':
        if data_index < 0 or data_index + _DATA_OFFSET + 4 > len(data):
            raise TruncatedError('inventory chunk at offset %d runs past the end' % data_index)
        i = data_index
        lvl_raw = bytes(data[i:i + 2]); i += 2
        seed_raw = bytes(data[i:i + 2]); i += 2
        amount_raw = bytes(data[i:i + 4]); i += 4
        dur_raw = bytes(data[i:i + 4]); i += 4
        cs_raw = bytes(data[i:i + 4]); i += 4
        space = bytes(data[i:i + 25])
        return cls(
            index=data_index,
            level=struct.unpack('<H', lvl_raw)[0],
            seed=struct.unpack('<H', seed_raw)[0],
            amount=struct.unpack('<I', amount_raw)[0],
            durability=struct.unpack('<f', dur_raw)[0],
            counter_stats=struct.unpack('<I', cs_raw)[0],
            space=space,
            lvl_raw=lvl_raw, seed_raw=seed_raw, amount_raw=amount_raw,
            durability_raw=dur_raw, counter_stats_raw=cs_raw,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            'index': self.index,
            'level': self.level,
            'seed': self.seed,
            'amount': self.amount,
            'durability': None if not math.isfinite(self.durability) else round(self.durability, 1),
            'durability_raw': self.durability,
            'counter_stats': self.counter_stats,
            'space_hex': self.space.hex(),
            'rtti': self.offsets is not None,
        }


@dataclass
class InventoryItem:
    name: str
    index: int                  # record start (matched SGDs string)
    size: int                   # matched record length including trailing SGDs
    sgd_data: bytes
    chunk: InventoryChunk
    mods: list[Mod] = field(default_factory=list)
    row: int = 0
    slot: int = 0
    name_field: dict[str, int] | None = None
    shared_id_record: int = 1

    @property
    def name_capacity(self) -> int:
        if self.name_field is not None:
            return int(self.name_field['capacity'])
        return self.size - 4

    def to_dict(self) -> dict[str, Any]:
        return {
            'name': self.name,
            'index': self.index,
            'size': self.size,
            'row': self.row,
            'slot': self.slot,
            'record_id': self.index,
            'nameCapacity': self.name_capacity,
            'chunk': self.chunk.to_dict(),
            'mods': [m.name for m in self.mods],
        }


@dataclass
class InventoryRow:
    name: str
    items: list[InventoryItem] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {'name': self.name, 'items': [i.to_dict() for i in self.items]}


@dataclass
class Segment:
    magic: str                  # 'SGDS' or 'SGDD'
    offset: int                 # header start
    type: int                   # 1 or 2
    size: int
    payload_offset: int
    stored_crc: int | None      # type 2 only
    header_size: int

    @property
    def payload_end(self) -> int:
        return self.payload_offset + self.size

    def to_dict(self, data: bytes | bytearray | None = None) -> dict[str, Any]:
        d: dict[str, Any] = {
            'magic': self.magic,
            'offset': self.offset,
            'type': self.type,
            'size': self.size,
            'header_size': self.header_size,
            'payload_offset': self.payload_offset,
            'stored_crc': None if self.stored_crc is None else '%016x' % self.stored_crc,
            'crc': None,
            'ok': None,
        }
        if data is not None and self.type == 2:
            calc = crc64(data[self.payload_offset:self.payload_end])
            d['crc'] = '%016x' % calc
            d['ok'] = calc == self.stored_crc
        return d


# --------------------------------------------------------------------------------------------
# ID lists (vendor/dl2-save-editor/IDs/*.txt)
# --------------------------------------------------------------------------------------------

_ID_CACHE: list[tuple[str, list[str]]] | None = None


def _load_ids() -> list[tuple[str, list[str]]]:
    global _ID_CACHE
    if _ID_CACHE is not None:
        return _ID_CACHE
    out: list[tuple[str, list[str]]] = []
    if IDS_DIR.is_dir():
        for path in sorted(IDS_DIR.glob('*.txt')):
            try:
                text = path.read_text('utf-8', errors='replace')
            except OSError:
                continue
            names = [line.strip() for line in text.splitlines() if line.strip()]
            out.append((path.name, names))
    _ID_CACHE = out
    return out


_TAB_BUCKETS = {
    'ammo': 'ammunition', 'cash': 'item', 'collectable': 'item',
    'craftcomponent': 'craftresources', 'craftpart': 'craftresources',
    'equipment': 'equipment', 'evolvingitem': 'item', 'firearm': 'weapons',
    'flashlight': 'accessories', 'inventoryitem': 'accessories',
    'itembundle': 'item', 'lockpick': 'equipment', 'lootpack': 'craftresources',
    'medkit': 'consumables', 'melee': 'weapons', 'other': 'quest',
    'outfitpart': 'craftresources', 'powerup': 'consumables',
    'survivorpack': 'item', 'syringeantizin': 'consumables',
    'throwable': 'accessories', 'throwableliquid': 'accessories',
    'token': 'tokens', 'uncategorized': 'item', 'valuable': 'craftresources',
    'vehicleupgrade': 'item', 'voucher': 'item',
}
_ROW_NAMES = (
    ('tokens', 'Tokens/Tickets'),
    ('equipment', 'Equipment'),
    ('craftresources', 'Outfits/Craftresources'),
    ('consumables', 'Consumables'),
    ('accessories', 'Accessories'),
    ('quest', 'Quest Items'),
    ('ammunition', 'Ammunition'),
    ('weapons', 'Weapons'),
    ('item', 'Items'),
)


_ID_LOOKUP: dict[str, tuple[int, str]] | None = None
_ID_MAX_LEN = 0


def _id_lookup() -> dict[str, tuple[int, str]]:
    """Exact ID string -> (file order, bucket) for the first ID file listing it (Rust order)."""
    global _ID_LOOKUP, _ID_MAX_LEN
    if _ID_LOOKUP is None:
        lookup: dict[str, tuple[int, str]] = {}
        maxlen = 0
        for order, (filename, names) in enumerate(_load_ids()):
            stem = filename[:-4].lower() if filename.lower().endswith('.txt') else filename.lower()
            bucket = _TAB_BUCKETS.get(stem, 'item')
            for name in names:
                if name and name not in lookup:
                    lookup[name] = (order, bucket)
                    if len(name) > maxlen:
                        maxlen = len(name)
        _ID_LOOKUP = lookup
        _ID_MAX_LEN = maxlen
    return _ID_LOOKUP


def _classify_item_name(name: str) -> str:
    """Bucket of the first ID file (in sorted file order) with an ID contained in `name`."""
    lookup = _id_lookup()
    if not lookup:
        return 'item'
    best_order = None
    best_bucket = 'item'
    n = len(name)
    maxlen = min(_ID_MAX_LEN, n)
    for i in range(n):
        for ln in range(1, maxlen + 1):
            if i + ln > n:
                break
            hit = lookup.get(name[i:i + ln])
            if hit is not None and (best_order is None or hit[0] < best_order):
                best_order = hit[0]
                best_bucket = hit[1]
                if best_order == 0:
                    return best_bucket
    return best_bucket


def _create_item_row(items: list[InventoryItem]) -> InventoryRow:
    """Port of create_item_row (file_analyser.rs:917-1027)."""
    counts = {key: 0 for key, _ in _ROW_NAMES}
    for item in items:
        counts[_classify_item_name(item.name)] += 1
    # Tie-break order follows the reference's if/else chain (first with the maximum wins).
    best_key = None
    best = -1
    for key, _label in _ROW_NAMES:
        if counts[key] > best:
            best = counts[key]
            best_key = key
    label = dict(_ROW_NAMES).get(best_key, 'Items') if best_key else 'Items'
    return InventoryRow(name=label, items=items)


# --------------------------------------------------------------------------------------------
# Parsing (port of file_analyser.rs)
# --------------------------------------------------------------------------------------------


def _find_base_skills(content: bytes | bytearray) -> list[str]:
    s = _latin1(content)
    return [m.group(1) for m in _SKILL_BASE_RE.finditer(s) if 'LP_' not in m.group(1)]


def _find_legend_skills(content: bytes | bytearray) -> list[str]:
    s = _latin1(content)
    return [m.group(1) for m in _SKILL_LEGEND_RE.finditer(s)]


def _analyze_skills(data: bytes | bytearray, base_matches: list[str], legend_matches: list[str]) -> tuple[list[Skill], list[Skill]]:
    def collect(matches: list[str], kind: str) -> list[Skill]:
        out: list[Skill] = []
        last_index = 0
        for name in matches:
            name = name.strip()
            name_b = name.encode('latin1')
            idx = _find(data, name_b, last_index)
            if idx == 0 or idx + len(name_b) + 2 > len(data):
                raise InvalidSaveError('skill %r not found in save body' % name)
            points = bytes(data[idx + len(name_b): idx + len(name_b) + 2])
            out.append(Skill(name=name, index=idx, size=len(name_b), sgd_data=name_b,
                             points_data=points, value=struct.unpack('<H', points)[0], kind=kind))
            last_index = idx
        return out

    return collect(base_matches, 'base'), collect(legend_matches, 'legend')


def _get_full_string(data: bytes | bytearray, index: int) -> str:
    end = data.find(b'\x00', index)
    if end < 0:
        end = len(data)
    return _latin1(data, index, end).replace('\x00', '').replace('\x01', '')


def _analyze_unlockables(content: bytes | bytearray) -> list[Unlockable]:
    indices = _find_all(content, INVENTORY_MARKER, 0)
    if not indices:
        raise InvalidSaveError('start pattern(s) for unlockables not found in save')
    start_index = indices[-1]
    inventory_data = content[start_index:]
    matching: list[int] = []
    for prefix in ('Collectable_', 'Craftplan_', 'ToolSkin_'):
        matching.extend(_find_all(inventory_data, prefix, 0))
    if not matching:
        raise InvalidSaveError('no matching unlockable item strings found in save')
    items: list[Unlockable] = []
    for i in matching:
        clean = _get_full_string(inventory_data, i)
        size = len(clean.encode('latin1'))
        sgd = bytes(inventory_data[i:i + size])
        items.append(Unlockable(name=clean, index=i + start_index, size=size, sgd_data=sgd))
    items.sort(key=lambda u: u.index)
    return items


def _inventory_start(unlockables: list[Unlockable], content: bytes | bytearray) -> int:
    start_index = unlockables[0].index + unlockables[0].size
    sgd_position = _find(content[start_index:], SGD_START, 0)
    if sgd_position > 0:
        return start_index + sgd_position - 36
    return unlockables[-1].index + unlockables[-1].size + 76


def _find_first_sgd_index(content: bytes | bytearray, start_index: int) -> int:
    """Port of find_first_sgd_index (file_analyser.rs:1121-1162)."""
    if start_index < 0 or start_index >= len(content):
        raise TruncatedError('inventory start %d is past the end of the save' % start_index)
    curr = start_index
    zero2 = b'\x00\x00'
    while True:
        match_index = _find(content, SGD_START, curr)
        if match_index == 0:
            break
        if match_index + 5 > len(content):
            break
        is_sg = _is_savegame_between(content, start_index, match_index)
        indicator = bytes(content[match_index - 5:match_index - 3]) if match_index >= 5 else b''
        if indicator != zero2:
            if is_sg:
                return 0
            return match_index
        curr = match_index + 4
    raise InvalidSaveError('no SGDs found from inventory start %d' % start_index)


def _get_indices_from_values(content: bytes | bytearray, start_index: int, values: list[str]) -> list[int]:
    indices: list[int] = []
    if not values:
        return indices
    indices.append(_find(content, values[0], start_index))
    for i in range(1, len(values)):
        prev = indices[i - 1]
        cur = prev + len(values[i - 1])
        indices.append(_find(content, values[i], cur))
    return indices


_ALNUM_WORD = set('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_')


def _looks_like_item_record_end(content: bytes | bytearray, marker: int) -> bool:
    """True when the bytes just before `marker` are an item ID record ending at it.

    A record is [u16 capacity][ID bytes][NUL padding] ending right before the item's SGDs
    sub-segment.  Unmodified saves glue the ID directly to SGDs (handled by the reference's
    alphanumeric-run check); a shorter ID swap NUL-pads the fixed record, so the preceding
    byte is NUL and the regex alone can no longer tell it from a chunk marker.
    """
    n = len(content)
    top = min(256, marker - 2)
    for cap in range(4, top + 1):
        p = marker - cap
        if p < 2:
            break
        if struct.unpack_from('<H', content, p - 2)[0] != cap:
            continue
        region = bytes(content[p:marker])
        if not region:
            continue
        end_id = region.find(b'\x00')
        head = region if end_id < 0 else region[:end_id]
        rest = b'' if end_id < 0 else region[end_id:]
        if len(head) < 4:
            continue
        if any(chr(b) not in _ALNUM_WORD for b in head):
            continue
        if any(b != 0 for b in rest):
            continue
        return True
    return False


def _get_sgd_matches(content: bytes | bytearray, start_index: int) -> tuple[list[str], list[int]]:
    """Chunk markers ("SGDs" sub-segments) of one inventory row.

    Mirrors get_sgd_matches (file_analyser.rs:1185-1239): scan for the marker token "SGDs"
    from the row's first marker; stop at the first match that is longer than 4 characters
    (an item ID glued to its SGDs).  Added: stop too when the marker ends a NUL-padded item
    ID record, so a save edited with a shorter ID re-parses identically.
    """
    pos = bytes(content).find(b'SGDs', start_index)
    if pos < 0:
        return [], []
    if _is_savegame_between(content, start_index, pos):
        return [], []
    markers: list[int] = []
    cur = pos
    n = len(content)
    while cur >= 0 and cur + 4 <= n:
        if bytes(content[cur:cur + 4]) != b'SGDs':
            break
        # reference regex [A-Za-z0-9_]*SGDs: longer than "SGDs" -> stop
        j = cur
        while j > 0 and chr(content[j - 1]) in _ALNUM_WORD:
            j -= 1
        if j < cur:
            break
        if _looks_like_item_record_end(content, cur):
            break
        markers.append(cur)
        cur = bytes(content).find(b'SGDs', cur + 4)
    values = ['SGDs'] * len(markers)
    return values, markers

def _find_all_inventory_chunks(content: bytes | bytearray, start_index: int) -> tuple[list[InventoryChunk], int]:
    """Port of find_all_inventory_chunks (file_analyser.rs:1029-1116)."""
    if start_index > len(content):
        raise TruncatedError('inventory chunk start past end')
    first = _find_first_sgd_index(content, start_index)
    match_values, match_indices = _get_sgd_matches(content, first)
    if not match_values:
        raise InvalidSaveError('no SGDs matches from offset %d' % start_index)
    chunks: list[InventoryChunk] = []
    for match_index in match_indices[:len(match_values)]:
        if match_index == 0:
            raise InvalidSaveError('SGDs match missing from save')
        data_index = match_index - _DATA_OFFSET
        if data_index < 0:
            raise TruncatedError('SGDs chunk before start of file')
        chunks.append(InventoryChunk.read(content, data_index))
    last_index = chunks[-1].index + _DATA_OFFSET + 4 if chunks else start_index
    return chunks, last_index


def _validate_item_or_mod(current: str) -> bool:
    low = current.lower()
    return 'mod' not in low and 'charm' not in low


def _validate_item_or_transmog(current: str, last: str) -> bool:
    c, l = current.lower(), last.lower()
    return (('bullet' in c or 'craftplan' in c)
            and ('bow' in l or ('firearm' in l and 'bullet' not in l) or 'gun' in l or 'harpoon' in l))


def _validate_outfit(current: str) -> bool:
    c = current.lower()
    return any(word in c for word in (
        'outfit', 'shoes', 'torso', 'jacket', 'legs', 'pants', 'bracelets', 'head', 'pumpkin',
        'skin', 'gloves', 'mask', 'helmet'))


def _find_amount_of_matches(content: bytes | bytearray, start_index: int, amount: int) -> tuple[list[str], list[int]]:
    """Port of find_amount_of_matches (file_analyser.rs:1264-1404).

    Equivalent to the reference regex (?:[a-zA-Z0-9_]{4,}(?:\x00*))*SGDs, implemented as a
    backward scan from each "SGDs" marker so large saves parse in milliseconds instead of
    minutes of regex backtracking.
    """
    item_counter = 0
    match_values: list[str] = []
    match_indices: list[int] = []
    iteration_index = start_index
    last_match = ''
    last_index = start_index
    n = len(content)
    marker = bytes(content).find(b'SGDs', start_index)
    while marker >= 0:
        # maximal match ending at marker+4: runs of [A-Za-z0-9_]{4,} separated by NULs
        best = marker
        j = marker
        while True:
            k = j
            while k > start_index and content[k - 1] == 0:
                k -= 1
            r = k
            while r > start_index and chr(content[r - 1]) in _ALNUM_WORD:
                r -= 1
            if k - r >= 4:
                best = r
                j = r
                continue
            break
        raw = _latin1(content, best, marker + 4)
        marker_end = marker + 4
        marker = bytes(content).find(b'SGDs', marker_end)
        if item_counter < amount and len(raw) > 4:
            if '_' in raw or raw in _NIGHTRUNNER_ITEMS:
                current = raw
                idx = _find(content, current.encode('latin1'), iteration_index)
                if idx == 0:
                    continue
                if idx < 2 or idx > len(content):
                    continue
                size = _u16(content, idx - 2)
                if size > 0:
                    if not current.endswith('SGDs') and size > len(current):
                        end = idx + size + 4
                        if end > len(content):
                            raise TruncatedError('item record at %d runs past end' % idx)
                        current = _latin1(content, idx, end)
                else:
                    continue
                if _validate_item_or_mod(raw):
                    if _validate_item_or_transmog(raw, last_match):
                        match_values.append(current); match_indices.append(idx)
                        last_match = current; last_index = idx; iteration_index = idx + len(last_match)
                        continue
                    elif (_validate_outfit(raw) and _validate_outfit(last_match)
                          and idx - (last_index + len(last_match)) <= 30):
                        match_values.append(current); match_indices.append(idx)
                        last_match = current; last_index = idx; iteration_index = idx + len(last_match)
                        continue
                    item_counter += 1
                    match_values.append(current); match_indices.append(idx)
                    last_match = current; last_index = idx; iteration_index = idx + len(last_match)
                    continue
                else:
                    match_values.append(current); match_indices.append(idx)
                    last_match = current; last_index = idx; iteration_index = idx + len(last_match)
    return match_values, match_indices

def _get_all_items(content: bytes | bytearray, start_index: int) -> list[InventoryRow]:
    """Port of get_all_items (file_analyser.rs:732-877)."""
    rows: list[InventoryRow] = []
    index = start_index
    for _row_iter in range(_MAX_ROWS):
        try:
            chunks, _new_index = _find_all_inventory_chunks(content, index)
        except DL2Error:
            break
        count = len(chunks)
        ids, id_indices = _find_amount_of_matches(content, _new_index, count)
        inner: list[InventoryItem] = []
        current_item_id = ''
        current_item_index = 0
        chunk_counter = count - 1
        current_chunk = chunks[chunk_counter]
        mods: list[Mod] = []
        total_items = sum(len(r.items) for r in rows) + len(inner)
        for i in range(len(ids)):
            if total_items > _MAX_ITEMS:
                raise InvalidSaveError('too many inventory items (corrupt save?)')
            if _validate_item_or_mod(ids[i]):
                if _validate_item_or_transmog(ids[i], current_item_id):
                    mods.append(Mod(name=ids[i], index=id_indices[i],
                                    data_content=bytes(content[id_indices[i]:id_indices[i] + 30])))
                    continue
                if (_validate_outfit(ids[i]) and _validate_outfit(current_item_id)
                        and id_indices[i] - (current_item_index + len(current_item_id)) <= 35):
                    mods.append(Mod(name=ids[i], index=id_indices[i],
                                    data_content=bytes(content[id_indices[i]:id_indices[i] + 30])))
                    continue
                current_item_id = ids[i][:-4] if ids[i].endswith('SGDs') else ids[i]
                match_bytes = ids[i].encode('latin1')
                current_item_index = id_indices[i]
                current_chunk = chunks[chunk_counter]
                chunk_counter = max(0, chunk_counter - 1)
                if current_item_id != '':
                    inner.append(InventoryItem(
                        name=current_item_id.replace('\x00', '').replace('\x01', ''),
                        index=current_item_index,
                        size=len(match_bytes),
                        sgd_data=match_bytes,
                        chunk=current_chunk,
                        mods=list(mods),
                    ))
                    mods.clear()
            else:
                mods.append(Mod(name=ids[i], index=id_indices[i],
                                data_content=bytes(content[id_indices[i]:id_indices[i] + 30])))
        if not inner:
            break
        row = _create_item_row(inner)
        for slot, item in enumerate(row.items):
            item.row = len(rows)
            item.slot = slot
        rows.append(row)
        last_item = inner[-1]
        index = last_item.index
        if last_item.mods:
            index = last_item.mods[-1].index + len(last_item.mods[-1].name)
        index += 75
        if index <= 0 or index >= len(content):
            break
    return rows


def _scan_segments(data: bytes | bytearray) -> list[Segment]:
    """Scan SGDS/SGDD headers.

    Layout verified on the vendor samples: magic(4) magic | type u32@+4; type 2:
    stored CRC u64@+8, size u32@+16 (20-byte header); type 1: size u32@+8 (12-byte header,
    no CRC field).  Candidates whose type/size do not fit the buffer are skipped.
    """
    segs: list[Segment] = []
    n = len(data)
    pos = 0
    while pos < n:
        i_s = data.find(b'SGDS', pos)
        i_d = data.find(b'SGDD', pos)
        if i_s < 0 and i_d < 0:
            break
        if i_s < 0:
            i = i_d
        elif i_d < 0:
            i = i_s
        else:
            i = min(i_s, i_d)
        magic = 'SGDS' if data[i:i + 4] == b'SGDS' else 'SGDD'
        if i + 12 <= n:
            typ = struct.unpack_from('<I', data, i + 4)[0]
            if typ == 1:
                size = struct.unpack_from('<I', data, i + 8)[0]
                if i + 12 + size <= n:
                    segs.append(Segment(magic=magic, offset=i, type=1, size=size,
                                        payload_offset=i + 12, stored_crc=None, header_size=12))
            elif typ == 2 and i + 20 <= n:
                crc = struct.unpack_from('<Q', data, i + 8)[0]
                size = struct.unpack_from('<I', data, i + 16)[0]
                if i + 20 + size <= n:
                    segs.append(Segment(magic=magic, offset=i, type=2, size=size,
                                        payload_offset=i + 20, stored_crc=crc, header_size=20))
        pos = i + 1
    return segs


# --------------------------------------------------------------------------------------------
# SaveFile
# --------------------------------------------------------------------------------------------


WEAPON_PRESET_LEVEL = 5519      # raw m_Seed level field: item level 21 (>>8) + 0x8F rarity/stats bits
WEAPON_PRESET_SEED = 22352      # community "legendary stats" weapon seed (Marcel-TO DL2_Save_Editor FAQ)
WEAPON_PRESET_DURABILITY = 250.0   # observed max weapon durability in DL2 (user-confirmed)


class SaveFile:
    """Parsed Dying Light 2 save with in-place edits and CRC-64 maintenance."""

    def __init__(self):
        self.path: str | None = None
        self.gzipped: bool = False
        self.original_input: bytes = b''
        self.original_body: bytes = b''
        self.data: bytearray = bytearray()
        self.version: str = 'Unknown'
        self.base_skills: list[Skill] = []
        self.legend_skills: list[Skill] = []
        self.unlockables: list[Unlockable] = []
        self.rows: list[InventoryRow] = []
        self.segments: list[Segment] = []
        self.changes: list[dict[str, Any]] = []
        self.buckets: list[dict[str, Any]] = []
        self._bucket_spans: dict[int, dict[str, tuple[int, str]]] = {}
        self.parser: str = 'legacy'
        self._undo_groups: list[tuple[list[tuple[int, bytes]], int]] = []
        self._op_patches: list[tuple[int, bytes]] | None = None
        self._op_logged: int = 0

    # ---- views -------------------------------------------------------------
    @property
    def items(self) -> list[InventoryItem]:
        return [item for row in self.rows for item in row.items]

    @property
    def length(self) -> int:
        return len(self.data)

    # ---- item/skill lookup -------------------------------------------------
    def _all_skills(self) -> list[Skill]:
        return self.base_skills + self.legend_skills

    def find_skill(self, ref: Any) -> Skill:
        if isinstance(ref, Skill):
            return ref
        skills = self.base_skills + self.legend_skills
        if isinstance(ref, int):
            if 0 <= ref < len(skills):
                return skills[ref]
            raise EditError('skill index %r out of range' % (ref,))
        if isinstance(ref, str):
            kind = None
            name = ref
            for prefix in ('base:', 'legend:'):
                if ref.startswith(prefix):
                    kind, name = prefix[:-1], ref[len(prefix):]
            if kind == 'base':
                pool = self.base_skills
            elif kind == 'legend':
                pool = self.legend_skills
            else:
                pool = skills
            if name.isdigit() and kind is not None:
                idx = int(name)
                if 0 <= idx < len(pool):
                    return pool[idx]
                raise EditError('skill index %r out of range' % (ref,))
            for skill in pool:
                if skill.name == name:
                    return skill
            if name.endswith('_skill'):
                short = name[:-len('_skill')]
                for skill in pool:
                    if skill.name == short:
                        return skill
            raise EditError('unknown skill %r' % (ref,))
        raise EditError('bad skill reference %r' % (ref,))

    def find_item(self, ref: Any) -> InventoryItem:
        if isinstance(ref, InventoryItem):
            return ref
        items = self.items
        if isinstance(ref, int):
            if 0 <= ref < len(items):
                return items[ref]
            raise EditError('item index %r out of range (0..%d)' % (ref, len(items) - 1))
        if isinstance(ref, (tuple, list)) and len(ref) == 2:
            r, s = ref
            if 0 <= r < len(self.rows) and 0 <= s < len(self.rows[r].items):
                return self.rows[r].items[s]
            raise EditError('item row:slot %r out of range' % (ref,))
        if isinstance(ref, str):
            if ref.isdigit():
                return self.find_item(int(ref))
            if ':' in ref:
                a, _, b = ref.partition(':')
                if a.isdigit() and b.isdigit():
                    return self.find_item((int(a), int(b)))
            for item in items:
                if item.name == ref:
                    return item
            low = ref.lower()
            for item in items:
                if low in item.name.lower():
                    return item
            raise EditError('unknown item %r' % (ref,))
        raise EditError('bad item reference %r' % (ref,))

    # ---- editing primitives ------------------------------------------------
    def _begin_op(self) -> None:
        self._op_patches = []
        self._op_logged = 0

    def _end_op(self) -> None:
        if self._op_patches:
            self._undo_groups.append((self._op_patches, self._op_logged))
        self._op_patches = None
        self._op_logged = 0

    def _write(self, offset: int, new: bytes, change: dict[str, Any] | None, log: bool = True) -> bool:
        if offset < 0 or offset + len(new) > len(self.data):
            raise EditError('write out of bounds at offset %d' % offset)
        old = bytes(self.data[offset:offset + len(new)])
        if old == new:
            return False
        self.data[offset:offset + len(new)] = new
        if self._op_patches is not None:
            self._op_patches.append((offset, old))
        if log and change is not None:
            entry = dict(change)
            entry.update({'offset': offset, 'old_hex': old.hex(), 'new_hex': new.hex()})
            self.changes.append(entry)
            if self._op_patches is not None:
                self._op_logged += 1
        return True

    def _update_crcs_after_edit(self, offset: int, length: int) -> None:
        """Keep every type-2 segment overlapping an edit consistent immediately (silent, undoable)."""
        end = offset + length
        for seg in self.segments:
            if seg.type != 2:
                continue
            if seg.payload_offset < end and seg.payload_end > offset:
                calc = crc64(self.data[seg.payload_offset:seg.payload_end])
                if calc != seg.stored_crc:
                    self._write(seg.offset + 8, struct.pack('<Q', calc), None, log=False)
                    seg.stored_crc = calc

    def _read_chunk_live(self, item: 'InventoryItem') -> InventoryChunk:
        off = item.chunk.offsets
        if off is not None:
            d = self.data
            lvl_raw = bytes(d[off['level']:off['level'] + 2])
            seed_raw = bytes(d[off['seed']:off['seed'] + 2])
            amt_raw = bytes(d[off['amount']:off['amount'] + 4])
            dur_raw = bytes(d[off['durability']:off['durability'] + 4])
            cs_off = off.get('counter_stats')
            cs_raw = bytes(d[cs_off:cs_off + 4]) if cs_off is not None else b'\x00\x00\x00\x00'
            return InventoryChunk(
                index=off['level'],
                level=struct.unpack('<H', lvl_raw)[0],
                seed=struct.unpack('<H', seed_raw)[0],
                amount=struct.unpack('<i', amt_raw)[0],
                durability=struct.unpack('<f', dur_raw)[0],
                counter_stats=struct.unpack('<I', cs_raw)[0],
                space=b'',
                lvl_raw=lvl_raw, seed_raw=seed_raw, amount_raw=amt_raw,
                durability_raw=dur_raw, counter_stats_raw=cs_raw,
                offsets=off,
            )
        return InventoryChunk.read(self.data, item.chunk.index)

    def _refresh(self) -> None:
        """Re-read decoded values from self.data after edits."""
        for skill in self.base_skills + self.legend_skills:
            skill.points_data = bytes(self.data[skill.index + skill.size: skill.index + skill.size + 2])
            skill.value = struct.unpack('<h' if skill.signed else '<H', skill.points_data)[0]
        for item in self.items:
            item.chunk = self._read_chunk_live(item)
            if item.name_field is not None:
                lo = item.name_field['len_offset']
                do = item.name_field['data_offset']
                n = struct.unpack_from('<H', self.data, lo)[0]
                item.name = bytes(self.data[do:do + n]).decode('latin1')
            else:
                record = bytes(self.data[item.index:item.index + item.size])
                # name keeps trailing SGDs stripped and NUL/0x01 removed
                base = record[:-4] if record.endswith(b'SGDs') else record
                item.name = base.decode('latin1').replace('\x00', '').replace('\x01', '')
        for b in self.buckets:
            sp = self._bucket_spans.get(b.get('code'))
            if not sp:
                continue
            off, fmt = sp['level']
            if fmt:
                b['level'] = struct.unpack_from('<' + fmt, self.data, off)[0]
            off, fmt = sp['points']
            if fmt:
                b['points'] = struct.unpack_from('<' + fmt, self.data, off)[0]
        for seg in self.segments:
            if seg.type == 2:
                seg.stored_crc = struct.unpack_from('<Q', self.data, seg.offset + 8)[0]

    # ---- public edits ------------------------------------------------------
    def setSkill(self, ref: Any, value: int) -> Skill:
        if isinstance(value, bool) or not isinstance(value, int):
            raise EditError('skill value must be an integer')
        skill = self.find_skill(ref)
        hi = 0x7FFF if skill.signed else 0xFFFF
        if not 0 <= value <= hi:
            raise EditError('skill value must be 0..%d' % hi)
        at = skill.index + skill.size
        new = struct.pack('<h' if skill.signed else '<H', value)
        self._begin_op()
        try:
            self._write(at, new, {
                'kind': 'skill', 'target': '%s:%s' % (skill.kind, skill.name),
                'field': 'value', 'old': skill.value, 'new': value,
            })
            self._update_crcs_after_edit(at, len(new))
        finally:
            self._end_op()
            self._refresh()
        return skill

    def setProgression(self, ref: Any, level: Any = None, points: Any = None) -> dict[str, Any]:
        """Edit Traversal (parkour), Combat, Inhibitors, or LegendPoints progression in place.

        Traversal/Combat maxima observed in every reference save: level 25 / 330500 points.
        Inhibitors (health + stamina upgrades): all reference saves are level 157 /
        156 points (156 inhibitors = max health 26 + max stamina 26 at 3 per rank), and
        level is always points + 1; passing points alone derives the level.
        LegendPoints (legend level/XP): reference saves reach level 300 / 11,118,000
        points (level 250 / 7,968,000 at older patch).  Writing uses the RTTI field
        offsets and keeps the file length and CRCs intact.
        """
        name = str(ref or '').strip().lower()
        if name == 'parkour':
            name = 'traversal'
        if name in ('legend', 'legend_points', 'legendpoints'):
            name = 'legendpoints'
        bucket = None
        for b in self.buckets:
            if str(b.get('name', '')).lower() == name or str(b.get('code')) == name:
                bucket = b
                break
        if bucket is None:
            raise EditError('unknown progression bucket %r (use Traversal/parkour, Combat, Inhibitors or LegendPoints)' % (ref,))
        bucket_name = str(bucket.get('name', '')).lower()
        if bucket_name not in ('traversal', 'combat', 'inhibitors', 'legendpoints'):
            raise EditError('editing %s progression is not enabled (only Traversal/parkour, Combat, Inhibitors and LegendPoints)' % bucket.get('name'))
        spans = self._bucket_spans.get(bucket.get('code'))
        if not spans:
            raise EditError('progression offsets are unavailable for this save (legacy parser)')
        if level is None and points is None:
            raise EditError('give a level, points, or both')
        if bucket_name == 'inhibitors':
            if level is None and points is not None:
                level = points + 1 if isinstance(points, int) and not isinstance(points, bool) else level
            elif points is None and level is not None:
                points = level - 1 if isinstance(level, int) and not isinstance(level, bool) else points
            if isinstance(level, int) and isinstance(points, int) and not isinstance(level, bool) and not isinstance(points, bool):
                if level != points + 1:
                    raise EditError('Inhibitors level must equal points + 1 (max points 156, level 157)')
        updates: list[tuple[str, int, Any]] = []
        if bucket_name == 'inhibitors':
            max_level, max_points = 157, 156
        elif bucket_name == 'legendpoints':
            max_level, max_points = 300, 11118000
        else:
            max_level, max_points = 25, 330500
        if level is not None:
            if isinstance(level, bool) or not isinstance(level, int):
                raise EditError('level must be an integer')
            if not 1 <= level <= max_level:
                raise EditError('level must be 1..%d' % max_level)
            updates.append(('level', level, bucket.get('level')))
        if points is not None:
            if isinstance(points, bool) or not isinstance(points, int):
                raise EditError('points must be an integer')
            if not 0 <= points <= max_points:
                raise EditError('points must be 0..%d' % max_points)
            updates.append(('points', points, bucket.get('points')))
        self._begin_op()
        try:
            for field_name, value, old in updates:
                off, fmt = spans[field_name]
                if not fmt:
                    raise EditError('no integer format for progression %s' % field_name)
                raw = struct.pack('<' + fmt, value)
                self._write(off, raw, {
                    'kind': 'progression', 'target': 'progression:%s' % bucket.get('name'),
                    'field': field_name, 'old': old, 'new': value,
                })
                self._update_crcs_after_edit(off, len(raw))
        finally:
            self._end_op()
            self._refresh()
        return bucket

    def setItemField(self, ref: Any, field_name: str, value: Any) -> InventoryItem:
        item = self.find_item(ref)
        chunk = item.chunk
        if chunk.offsets is not None:
            off = chunk.offsets
            if field_name == 'level':
                if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 0xFFFF:
                    raise EditError('level must be 0..65535')
                at, raw, old = off['level'], struct.pack('<H', value), chunk.level
            elif field_name == 'seed':
                if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 0xFFFF:
                    raise EditError('seed must be 0..65535')
                at, raw, old = off['seed'], struct.pack('<H', value), chunk.seed
            elif field_name == 'amount':
                if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 0x7FFFFFFF:
                    raise EditError('amount must be 0..2147483647')
                at, raw, old = off['amount'], struct.pack('<i', value), chunk.amount
            elif field_name == 'durability':
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise EditError('durability must be a number')
                f = float(value)
                if not math.isfinite(f) or f < 0 or f > 1_000_000:
                    raise EditError('durability must be a finite number in 0..1000000')
                at, raw, old = off['durability'], struct.pack('<f', f), chunk.durability
            else:
                raise EditError('unknown or unproven item field %r (use level, seed, amount, durability, or swap the ID)'
                                % field_name)
        else:
            i = chunk.index
            if field_name == 'level':
                if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 0xFFFF:
                    raise EditError('level must be 0..65535')
                at, raw, old = i + 0, struct.pack('<H', value), chunk.level
            elif field_name == 'seed':
                if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 0xFFFF:
                    raise EditError('seed must be 0..65535')
                at, raw, old = i + 2, struct.pack('<H', value), chunk.seed
            elif field_name == 'amount':
                if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 0xFFFFFFFF:
                    raise EditError('amount must be 0..4294967295')
                at, raw, old = i + 4, struct.pack('<I', value), chunk.amount
            elif field_name == 'durability':
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise EditError('durability must be a number')
                f = float(value)
                if not math.isfinite(f) or f < 0 or f > 1_000_000:
                    raise EditError('durability must be a finite number in 0..1000000')
                at, raw, old = i + 8, struct.pack('<f', f), chunk.durability
            else:
                raise EditError('unknown or unproven item field %r (use level, seed, amount, durability, or swap the ID)'
                                % field_name)
        self._begin_op()
        try:
            self._write(at, raw, {
                'kind': 'item-field', 'target': 'item[%d:%d] %s' % (item.row, item.slot, item.name),
                'field': field_name, 'old': old, 'new': value,
            })
            self._update_crcs_after_edit(at, len(raw))
        finally:
            self._end_op()
            self._refresh()
        return self.find_item((item.row, item.slot))

    def swapItemId(self, ref: Any, new_id: str) -> InventoryItem:
        if not isinstance(new_id, str) or not new_id:
            raise EditError('new item ID must be a non-empty string')
        if not re.fullmatch(r'[A-Za-z0-9_]+', new_id):
            raise EditError('new item ID must contain only letters, digits and underscore')
        if new_id.endswith('SGDs'):
            raise EditError('give the item ID without the trailing SGDs suffix')
        enc = new_id.encode('ascii')
        if '_' not in new_id and (new_id + 'SGDs') not in _NIGHTRUNNER_ITEMS:
            raise EditError("item IDs contain '_' (e.g. Token_Short); %r would not be recognised as an item" % new_id)
        item = self.find_item(ref)
        capacity = item.name_capacity
        if capacity < 0:
            raise EditError('item record is too small to hold an ID')
        if len(enc) > capacity:
            raise ItemIdTooLongError(
                'item ID %r is %d bytes; record %r holds at most %d (no record resizing)'
                % (new_id, len(enc), item.name, capacity))
        old_name = item.name
        if item.name_field is not None:
            if item.shared_id_record > 1:
                raise EditError('item %r shares its ID record with %d items; swapping it is not proven safe'
                                % (old_name, item.shared_id_record))
            lo = item.name_field['len_offset']
            record = struct.pack('<H', len(enc)) + enc + b'\x00' * (capacity - len(enc))
            at = lo
        else:
            record = enc + b'\x00' * (capacity - len(enc))
            at = item.index
        self._begin_op()
        try:
            self._write(at, record, {
                'kind': 'item-id', 'target': 'item[%d:%d] %s' % (item.row, item.slot, old_name),
                'field': 'id', 'old': old_name, 'new': new_id,
            })
            self._update_crcs_after_edit(at, len(record))
        finally:
            self._end_op()
            self._refresh()
        return self.find_item((item.row, item.slot))

    def applyWeaponPreset(self, ref: Any, new_id: str, level: int = WEAPON_PRESET_LEVEL,
                          seed: int = WEAPON_PRESET_SEED,
                          durability: float = WEAPON_PRESET_DURABILITY) -> InventoryItem:
        """Swap a Weapons-row item to a new weapon ID and apply the legendary preset stats.

        The whole operation rolls back if any step fails (e.g. the new ID does not fit the
        item's record capacity), so a failed quick replace leaves the save untouched.
        """
        item = self.find_item(ref)
        if self.rows[item.row].name != 'Weapons':
            raise EditError('weapon presets only apply to items in the Weapons tab')
        data0 = bytes(self.data)
        changes0 = list(self.changes)
        undo0 = list(self._undo_groups)
        try:
            self.swapItemId(ref, new_id)
            self.setItemField(ref, 'level', level)
            self.setItemField(ref, 'seed', seed)
            self.setItemField(ref, 'durability', durability)
        except BaseException:
            self.data[:] = data0
            self.changes = changes0
            self._undo_groups = undo0
            self._refresh()
            raise
        return self.find_item(ref)

    # ---- CRC & serialization ----------------------------------------------
    def crc_problems(self) -> list[dict[str, Any]]:
        out = []
        for seg in self.segments:
            if seg.type != 2:
                continue
            calc = crc64(self.data[seg.payload_offset:seg.payload_end])
            if calc != seg.stored_crc:
                out.append({'magic': seg.magic, 'offset': seg.offset,
                            'stored': '%016x' % seg.stored_crc, 'calc': '%016x' % calc})
        return out

    def verify(self) -> list[str]:
        problems: list[str] = []
        if len(self.data) != len(self.original_body):
            problems.append('decompressed length changed (%d -> %d)' % (len(self.original_body), len(self.data)))
        if self._scan_for_current() is None:
            problems.append('SGDS/SGDD segment layout no longer matches the parsed table')
        for p in self.crc_problems():
            problems.append('%s at 0x%X: stored %s, calculated %s' % (
                p['magic'], p['offset'], p['stored'], p['calc']))
        return problems

    def _scan_for_current(self) -> list[Segment] | None:
        segs = _scan_segments(self.data)
        if len(segs) != len(self.segments):
            return None
        for a, b in zip(segs, self.segments):
            if (a.offset, a.type, a.size, a.payload_offset) != (b.offset, b.type, b.size, b.payload_offset):
                return None
        return segs

    def crc_ok(self) -> bool:
        return not self.crc_problems()

    def fixCrc(self) -> int:
        """Recompute stored CRC-64 for every type-2 segment whose stored CRC differs. Returns count fixed."""
        fixed = 0
        self._begin_op()
        try:
            for seg in self.segments:
                if seg.type != 2:
                    continue
                calc = crc64(self.data[seg.payload_offset:seg.payload_end])
                if calc != seg.stored_crc:
                    old = seg.stored_crc
                    self._write(seg.offset + 8, struct.pack('<Q', calc), {
                        'kind': 'fix-crc', 'target': '%s@0x%X' % (seg.magic, seg.offset),
                        'field': 'crc', 'old': '%016x' % old, 'new': '%016x' % calc,
                    })
                    seg.stored_crc = calc
                    fixed += 1
        finally:
            self._end_op()
        return fixed

    def overwriteCrcs(self) -> int:
        """Recompute every type-2 CRC regardless of stored value. Returns count changed."""
        return self.fixCrc()

    def modified(self) -> bool:
        return bytes(self.data) != self.original_body

    def serialize(self, fix_crc: bool = True) -> bytes:
        """Return the save bytes.

        - Unchanged save: returns the original input bytes byte-for-byte.
        - Edited save: length invariant enforced; every type-2 segment with a changed payload (any
          CRC mismatch, which includes every modified segment) gets its CRC-64 recomputed; gzip
          framing is preserved, re-gzipped deterministically (mtime=0) when the input was gzipped.
        """
        if len(self.data) != len(self.original_body):
            raise LengthInvariantError('decompressed save length changed (%d -> %d)'
                                       % (len(self.original_body), len(self.data)))
        if not self.modified():
            if self.crc_ok():
                return self.original_input
            # unchanged body but a stored CRC was already wrong: fix only when asked
            if not fix_crc:
                return self.original_input
            self.fixCrc()
        elif fix_crc:
            for seg in self.segments:
                if seg.type != 2:
                    continue
                calc = crc64(self.data[seg.payload_offset:seg.payload_end])
                if calc != seg.stored_crc:
                    self._write(seg.offset + 8, struct.pack('<Q', calc), {
                        'kind': 'fix-crc', 'target': '%s@0x%X' % (seg.magic, seg.offset),
                        'field': 'crc', 'old': '%016x' % seg.stored_crc, 'new': '%016x' % calc,
                    })
                    seg.stored_crc = calc
        if len(self.data) != len(self.original_body):
            raise LengthInvariantError('decompressed save length changed during serialization')
        body = bytes(self.data)
        if self.gzipped:
            return gzip.compress(body, compresslevel=6, mtime=0)
        return body

    def undo_last(self) -> dict[str, Any] | None:
        """Revert the last edit operation (including its automatic CRC update). Returns the change or None."""
        if not self._undo_groups:
            return None
        patches, n_logged = self._undo_groups.pop()
        last_change = self.changes[-1] if n_logged and self.changes else None
        for offset, old in reversed(patches):
            self.data[offset:offset + len(old)] = old
        if n_logged:
            del self.changes[-n_logged:]
        self._refresh()
        return last_change

    def undo_all(self) -> int:
        n = 0
        while self.undo_last() is not None:
            n += 1
        return n

    # ---- JSON view ---------------------------------------------------------
    def to_dict(self, include_items: bool = True) -> dict[str, Any]:
        segs = [s.to_dict(self.data) for s in self.segments]
        problems = self.verify()
        return {
            'version': self.version,
            'gzipped': self.gzipped,
            'length': len(self.data),
            'originalLength': len(self.original_body),
            'modified': self.modified(),
            'sizePreserved': len(self.data) == len(self.original_body),
            'crcOk': not self.crc_problems(),
            'problems': problems,
            'baseSkills': [{'index': s.index, 'name': s.name, 'value': s.value} for s in self.base_skills],
            'legendSkills': [{'index': s.index, 'name': s.name, 'value': s.value} for s in self.legend_skills],
            'unlockables': [{'index': u.index, 'name': u.name} for u in self.unlockables],
            'buckets': list(self.buckets),
            'parser': self.parser,
            'rows': [r.to_dict() for r in self.rows] if include_items else
                    [{'name': r.name, 'items': len(r.items)} for r in self.rows],
            'items': [i.to_dict() for i in self.items] if include_items else [],
            'segments': segs,
            'changes': list(self.changes),
        }


# --------------------------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------------------------


def _load_rtti_into(save: 'SaveFile', body: bytes) -> bool:
    """Populate `save` from the RTTI object graph (Patch18/Patch20 and later). False if unavailable."""
    try:
        from . import dl2rtti
    except ImportError:  # pragma: no cover - upstream style import
        import dl2rtti  # type: ignore
    try:
        r = dl2rtti.parseRtti(body)
    except Exception:
        return False
    if not (r.skills or r.items):
        return False
    save.version = r.version or save.version
    save.parser = 'rtti'
    save.base_skills = []
    save.legend_skills = []
    for sk in r.skills:
        skill = Skill(name=sk.name, index=sk.value_offset, size=0, sgd_data=b'',
                      points_data=struct.pack('<h', max(-32768, min(32767, sk.value))),
                      value=sk.value, kind=sk.kind, signed=True)
        (save.legend_skills if sk.kind == 'legend' else save.base_skills).append(skill)
    save.buckets = [{'code': b.code, 'name': b.name, 'level': b.level, 'points': b.points}
                    for b in r.buckets]
    save._bucket_spans = {b.code: {'level': (b.level_offset, b.level_fmt),
                                   'points': (b.points_offset, b.points_fmt)}
                          for b in r.buckets if b.level_fmt and b.points_fmt}
    try:
        save.unlockables = _analyze_unlockables(body)
    except DL2Error:
        save.unlockables = []
    by_bucket: dict[str, list[InventoryItem]] = {}
    for ri in r.items:
        off = dict(ri.offsets)
        chunk = InventoryChunk(
            index=off['level'], level=ri.level, seed=ri.seed, amount=ri.amount,
            durability=ri.durability, counter_stats=ri.counter_stats, space=b'',
            lvl_raw=struct.pack('<H', ri.level), seed_raw=struct.pack('<H', ri.seed),
            amount_raw=struct.pack('<i', ri.amount), durability_raw=struct.pack('<f', ri.durability),
            counter_stats_raw=struct.pack('<I', ri.counter_stats), offsets=off)
        item = InventoryItem(
            name=ri.name, index=ri.payload_offset, size=ri.size, sgd_data=b'', chunk=chunk,
            mods=[Mod(name=m, index=0, data_content=b'') for m in ri.mods],
            name_field=dict(ri.name_field), shared_id_record=ri.shared_id_record)
        by_bucket.setdefault(_classify_item_name(ri.name), []).append(item)
    rows: list[InventoryRow] = []
    for key, label in _ROW_NAMES:
        items = by_bucket.get(key)
        if not items:
            continue
        row = InventoryRow(name=label, items=items)
        for slot, item in enumerate(items):
            item.row = len(rows)
            item.slot = slot
        rows.append(row)
    save.rows = rows
    save._refresh()
    return True


def loadSave(data: bytes | bytearray | memoryview, *, name: str | None = None,
             max_uncompressed: int = 512 * 1024 * 1024) -> SaveFile:
    """Load a Dying Light 2 save from bytes (gzip or raw). Raises typed DL2Error subclasses."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise InvalidSaveError('save input must be bytes')
    raw = bytes(data)
    if len(raw) == 0:
        raise TruncatedError('empty save input')
    if len(raw) < 8:
        raise TruncatedError('save input is too short (%d bytes)' % len(raw))
    gzipped = raw[:2] == b'\x1f\x8b'
    if gzipped:
        try:
            # decompress with a hard size cap so corrupt streams cannot exhaust memory
            d = zlib.decompressobj(16 + zlib.MAX_WBITS)
            body = d.decompress(raw, max_uncompressed + 1)
            if d.unconsumed_tail or len(body) > max_uncompressed:
                raise GzipError('gzip stream expands past the %d byte limit' % max_uncompressed)
            if not d.eof:
                raise GzipError('gzip stream is truncated')
            tail = d.unused_data
            # trailing data: allow only zero padding; anything else is suspicious
            if tail.strip(b'\x00'):
                raise GzipError('gzip stream has %d trailing byte(s)' % len(tail))
            body += d.flush()
        except zlib.error as e:
            raise GzipError('bad gzip stream: %s' % e) from None
        except DL2Error:
            raise
    else:
        body = raw
    if len(body) < 8:
        raise TruncatedError('decompressed save is too short (%d bytes)' % len(body))
    save = SaveFile()
    save.path = name
    save.gzipped = gzipped
    save.original_input = raw
    save.original_body = body
    save.data = bytearray(body)

    m = _VERSION_RE.search(body)
    save.version = m.group(0).decode('ascii', 'replace') if m else 'Unknown'
    save.segments = _scan_segments(body)

    if _load_rtti_into(save, body):
        return save

    skill_start = _find(body, SKILLS_START, 0)
    if skill_start == 0:
        raise InvalidSaveError('start of skill section (Skills::SkillInstance) not found')
    skill_end = _find(body, SKILLS_END, skill_start)
    if skill_end == 0:
        raise InvalidSaveError('end of skill section (ProgressionState::EElementVersion) not found')
    if skill_start - 1 < 0 or skill_end < skill_start:
        raise InvalidSaveError('invalid skill section bounds')
    skill_range = body[skill_start - 1: skill_end]
    base_names = _find_base_skills(skill_range)
    legend_names = _find_legend_skills(skill_range)
    if not base_names:
        raise InvalidSaveError('no base skill found in skill section')
    save.base_skills, save.legend_skills = _analyze_skills(body, base_names, legend_names)

    save.unlockables = _analyze_unlockables(body)
    inv_start = _inventory_start(save.unlockables, body)
    if inv_start < 0 or inv_start >= len(body):
        raise TruncatedError('inventory start %d is outside the save' % inv_start)
    save.rows = _get_all_items(body, inv_start)
    save.segments = _scan_segments(body)
    save._refresh()
    return save


def loadSaveFile(path: str | Path, **kw: Any) -> SaveFile:
    p = Path(path)
    try:
        data = p.read_bytes()
    except OSError as e:
        raise InvalidSaveError('cannot read %s: %s' % (p, e)) from None
    save = loadSave(data, name=str(p), **kw)
    save.path = str(p)
    return save
