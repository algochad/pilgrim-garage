"""Dying Light 1 (2015) save parser / in-place editor.

Port of the Dying Light format handling described in Universal Save Editor
(src/fmt/dl1.rs, GPL-3.0; see NOTICE) and SteffenL's file-format-docs 010 template.
The save is gzip-compressed; after decompression the file has no checksum (CRC is N/A).
All edits overwrite existing fixed-width fields in place and keep the decompressed length.

Editable values exposed:
  * Player/Money (u32)
  * Skill trees/<Agility|Power|Survivor|Reputation|Legend|Driver> level (u16, every copy)
  * Experience/<tree> (u32)
  * Weapons, Backpack, Stash weapons, Stash: stack count / rounds loaded / condition
  * Ammo, Stash ammo: counts
"""
from __future__ import annotations

import gzip
import math
import struct
from typing import Any

SAVE_VERSION = 'Dying Light (2015)'
PARSER = 'dl1'

TREES: tuple[tuple[str, str, int], ...] = (
    ('Runner', 'Agility', 25),
    ('Fighter', 'Power', 25),
    ('Status', 'Survivor', 25),
    ('Reputation', 'Reputation', 99),
    ('Legend', 'Legend', 250),
    ('Driver', 'Driver', 25),
)

_ITEM_PREFIXES = (
    'Craft_Upgrade_', 'CarPart_Test_', 'CarPart_', 'Component_', 'Craft_', 'Melee_',
    'Firearm_', 'Throwable_', 'Potion_', 'Special_', 'Medkit_', 'misc_',
)


class DL1Error(Exception):
    pass


class InvalidDL1Save(DL1Error):
    pass


class EditError(DL1Error):
    pass


def _find_all(d: bytes | bytearray, pat: bytes) -> list[int]:
    out = []
    start = 0
    while True:
        i = d.find(pat, start)
        if i < 0:
            return out
        out.append(i + len(pat))
        start = i + 1


def _is_gzip(data: bytes | bytearray) -> bool:
    return len(data) >= 2 and data[0] == 0x1f and data[1] == 0x8b


def decompress(data: bytes | bytearray) -> tuple[bytes, bool]:
    raw = bytes(data)
    if _is_gzip(raw):
        try:
            return gzip.decompress(raw), True
        except OSError as e:
            raise InvalidDL1Save('bad gzip stream: %s' % e) from None
    return raw, False


def looks(data: bytes | bytearray) -> bool:
    """True when the bytes (gzip or raw) look like a Dying Light 1 save."""
    try:
        body, _ = decompress(data)
    except InvalidDL1Save:
        return False
    if len(body) <= 1024:
        return False
    if bytes(body[:8]) != b'\xff\xff\xff\xff\x00\x00\x00\x00':
        return False
    head = bytes(body[:4096])
    if b'\x06\x00Runner' in head:
        return True
    return all((bytes(body[:1024]).find((len(k).to_bytes(2, 'little') + k.encode())) >= 0)
               for k, _l, _m in TREES[:3])


def _item_name(item_id: str) -> str:
    s = item_id.lstrip('Zz')
    if '_' in s:
        patch, rest = s.split('_', 1)
        if not patch or patch[0].isdigit():
            s = rest
    for kind in _ITEM_PREFIXES:
        if s.startswith(kind):
            rest = s[len(kind):]
            words = _spaced(rest)
            if kind == 'Craft_Upgrade_':
                return 'Upgrade ' + words
            return words
    return _spaced(s)


def _spaced(s: str) -> str:
    out: list[str] = []
    for i, c in enumerate(s):
        if c in '_-':
            out.append(' ')
            continue
        if i and c.isupper() and (s[i - 1].islower() or (i + 1 < len(s) and s[i + 1].islower())):
            out.append(' ')
        out.append(c)
    return ''.join(out).strip()


class _Reader:
    def __init__(self, d: bytes | bytearray, p: int = 0):
        self.d = d
        self.p = p

    def u32(self) -> int | None:
        if self.p + 4 > len(self.d):
            return None
        v = struct.unpack_from('<I', self.d, self.p)[0]
        self.p += 4
        return v

    def text(self) -> str | None:
        if self.p + 2 > len(self.d):
            return None
        n = struct.unpack_from('<H', self.d, self.p)[0]
        if not (1 <= n <= 120) or self.p + 2 + n > len(self.d):
            return None
        t = bytes(self.d[self.p + 2:self.p + 2 + n])
        if not all(0x21 <= b <= 0x7e for b in t):
            return None
        self.p += 2 + n
        return t.decode('latin1')

    def item(self) -> dict[str, Any] | None:
        if self.u32() is None:
            return None
        name = self.text()
        if name is None or self.text() is None:
            return None
        self.p += 12
        at = self.p
        count = self.u32()
        if count is None or self.p + 4 > len(self.d):
            return None
        cond_bits = struct.unpack_from('<I', self.d, self.p)[0]
        self.p += 4
        condition = struct.unpack('<f', struct.pack('<I', cond_bits))[0]
        if self.p + 8 > len(self.d):
            return None
        self.p += 8
        ammo = self.u32()
        if ammo is None:
            return None
        ammo_signed = struct.unpack('<i', struct.pack('<I', ammo))[0]
        upgrades = self.u32()
        if upgrades is None or upgrades > 16:
            return None
        for _ in range(upgrades):
            if self.text() is None:
                return None
        self.p += 6
        if not math.isfinite(condition) or self.p > len(self.d):
            return None
        return {'name': name, 'at': at, 'count': struct.unpack('<i', struct.pack('<I', count))[0],
                'condition': condition, 'ammo': ammo_signed}

    def list(self) -> list[dict[str, Any]] | None:
        room = self.u32()
        n = self.u32()
        if room is None or n is None or not (1 <= room <= 2000) or n > 2000:
            return None
        out = []
        for _ in range(n):
            it = self.item()
            if it is None:
                return None
            out.append(it)
        return out

    def bag(self) -> dict[str, Any] | None:
        weapons = self.list()
        if weapons is None:
            return None
        more = self.list()
        if more is None:
            return None
        weapons += more
        things = self.list()
        if things is None or self.u32() != 2:
            return None
        n = self.u32()
        if n is None or n > 500:
            return None
        ammo = []
        for _ in range(n):
            kind = self.u32()
            at = self.p
            val = self.u32()
            if kind is None or val is None:
                return None
            ammo.append((kind, at, val))
        if self.u32() != 9:
            return None
        n = self.u32()
        if n is None or n > 5000:
            return None
        for _ in range(n):
            if self.u32() is None:
                return None
        if self.u32() != 33:
            return None
        money = self.p
        if self.u32() is None or self.u32() != 0 or self.u32() != 40:
            return None
        return {'weapons': weapons, 'things': things, 'ammo': ammo, 'money': money}


def _bags(d: bytes | bytearray) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    p = 0
    while p + 40 < len(d) and len(found) < 2:
        if d[p + 2] == 0 and d[p + 3] == 0:
            r = _Reader(d, p)
            bag = r.bag()
            if bag is not None:
                p = r.p
                found.append(bag)
                continue
        p += 1
    return found


class Dl1Field:
    def __init__(self, path: str, group: str, label: str, kind: str, min_v: float, max_v: float):
        self.path = path
        self.group = group
        self.label = label
        self.kind = kind          # u16/u32/i32/f32
        self.min = min_v
        self.max = max_v
        self.locations: list[tuple[int, int]] = []  # (offset, type code)
        self.value: float | int = 0

    def to_dict(self) -> dict[str, Any]:
        return {'path': self.path, 'group': self.group, 'label': self.label, 'kind': self.kind,
                'min': self.min, 'max': self.max, 'value': self.value}


class Dl1Save:
    """Dying Light 1 save with in-place field editing."""

    def __init__(self, data: bytes | bytearray, name: str | None = None):
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise InvalidDL1Save('save input must be bytes')
        raw = bytes(data)
        if not raw:
            raise InvalidDL1Save('empty save input')
        self.path = name
        body, gz = decompress(raw)
        if not looks(body if gz else raw):
            raise InvalidDL1Save('not a Dying Light 1 save')
        self.gzipped = gz
        self.original_input = raw
        self.original_body = body
        self.data = bytearray(body)
        self.version = SAVE_VERSION
        self.parser = PARSER
        self.game = 'dl1'
        self.changes: list[dict[str, Any]] = []
        self._undo_groups: list[tuple[list[tuple[int, bytes]], int]] = []
        self.fields: dict[str, Dl1Field] = {}
        self.field_order: list[str] = []
        self.skill_offsets: dict[str, list[int]] = {}
        self._parse()

    def _add_field(self, group: str, label: str, path: str, kind: str, min_v: float, max_v: float,
                   locations: list[tuple[int, int]]) -> Dl1Field:
        key = path
        n = 2
        while key in self.fields:
            key = '%s (%d)' % (path, n)
            n += 1
        f = Dl1Field(key, group, label, kind, min_v, max_v)
        f.locations = list(locations)
        self.fields[key] = f
        self.field_order.append(key)
        return f

    def _parse(self) -> None:
        d = self.data
        bags = _bags(d)
        if len(bags) < 1:
            raise InvalidDL1Save('no player inventory found in save')
        money = bags[0]['money']
        f = self._add_field('Player', 'Money', 'Player/Money', 'u32', 0, 99_999_999, [(money, 0)])
        f.value = struct.unpack_from('<I', d, money)[0]

        # ---- skill trees (summaries + player copies) ----
        for key, label, most in TREES:
            pat = len(key).to_bytes(2, 'little') + key.encode()
            hits = _find_all(d, pat)
            player: list[int] = []
            summary: list[int] = []
            for e in hits:
                if e + 2 > len(d):
                    continue
                if e + 16 <= len(d) and d[e:e + 2] == b'\x01\x00':
                    t = struct.unpack_from('<d', d, e + 4)[0]
                    if t == 0.0 or (1.0 <= t < 1e12):
                        player.append(e)
                        continue
                if e + 6 <= len(d) and d[e + 2:e + 4] == b'\x00\x00':
                    summary.append(e)
            exp_at = player[0] + 12 if player else None
            # summaries hold a 32-bit level at e (low 16 bits written); player data has a
            # 16-bit marker at e and the level at e+2.
            lvl_offsets = summary + [p + 2 for p in player]
            if not lvl_offsets:
                continue
            self.skill_offsets[label] = lvl_offsets
            sf = self._add_field('Skill trees', label, 'Skill trees/' + label, 'u16', 0, most,
                                 [(o, 0) for o in lvl_offsets])
            sf.value = struct.unpack_from('<H', d, lvl_offsets[0])[0]
            if exp_at is not None and exp_at + 4 <= len(d):
                ef = self._add_field('Experience', label, 'Experience/' + label, 'u32', 0, 999_999_999,
                                     [(exp_at, 0)])
                ef.value = struct.unpack_from('<I', d, exp_at)[0]

        # ---- belongings (player, then stash) ----
        bag_defs = [
            ('Weapons', 'Backpack', 'Ammo'),
            ('Stash weapons', 'Stash', 'Stash ammo'),
        ]
        for bag, (t_weapons, t_things, t_ammo) in zip(bags, bag_defs):
            seen: dict[str, int] = {}
            for title, items in ((t_weapons, bag['weapons']), (t_things, bag['things'])):
                for it in items:
                    base = _item_name(it['name'])
                    seen[base] = seen.get(base, 0) + 1
                    nm = base if seen[base] == 1 else '%s (%d)' % (base, seen[base])
                    at = it['at']
                    group = title
                    if it['condition'] >= 0.0 and (it['count'] == 1 or 'Melee_' in it['name']):
                        cf = self._add_field(group, nm, '%s/%s/Condition' % (title, nm), 'f32', 0, 9999,
                                             [(at + 4, 1)])
                        cf.value = round(float(it['condition']), 3)
                    elif it['ammo'] >= 0:
                        rf = self._add_field(group, nm, '%s/%s/Rounds loaded' % (title, nm), 'i32', 0, 999,
                                             [(at, 2)])
                        rf.value = int(it['count'])
                    elif it['count'] >= 0:
                        least = 2 if it['condition'] >= 0.0 else 0
                        cnt = self._add_field(group, nm, '%s/%s/Count' % (title, nm), 'i32', least, 999_999,
                                              [(at, 2)])
                        cnt.value = int(it['count'])
            for kind, at, val in bag['ammo']:
                gun = next((w for w in bag['weapons'] if w['ammo'] >= 0 and w['ammo'] == kind), None)
                gname = _item_name(gun['name']).split(' ')[0] if gun else None
                nm = ('%s ammo (%d)' % (gname, kind)) if gname else ('Ammo %d' % kind)
                af = self._add_field(t_ammo, nm, '%s/%s' % (t_ammo, nm), 'u32', 0, 9999, [(at, 0)])
                af.value = int(val)

        self._refresh()

    def _refresh(self) -> None:
        d = self.data
        for f in self.fields.values():
            off, code = f.locations[0]
            fmt = {0: '<I', 1: '<f', 2: '<i', 3: '<H'}[code]
            if f.kind == 'u16':
                fmt = '<H'
            elif f.kind == 'u32':
                fmt = '<I'
            elif f.kind == 'i32':
                fmt = '<i'
            elif f.kind == 'f32':
                fmt = '<f'
            v = struct.unpack_from(fmt, d, off)[0]
            f.value = round(float(v), 3) if isinstance(v, float) else v

    def _fmt(self, kind: str) -> tuple[str, int]:
        return {'u16': ('<H', 2), 'u32': ('<I', 4), 'i32': ('<i', 4), 'f32': ('<f', 4)}[kind]

    def _check_value(self, f: Dl1Field, value: Any) -> int | float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise EditError('%s must be a number' % f.label)
        if f.kind == 'f32':
            value = float(value)
            if not math.isfinite(value):
                raise EditError('%s must be a finite number' % f.label)
        else:
            if isinstance(value, float) and not value.is_integer():
                raise EditError('%s must be an integer' % f.label)
            value = int(value)
        if value < f.min or value > f.max:
            raise EditError('%s must be between %g and %g' % (f.label, f.min, f.max))
        return value

    def setField(self, path: str, value: Any) -> Dl1Field:
        f = self.fields.get(str(path))
        if f is None:
            raise EditError('unknown field %r' % (path,))
        value = self._check_value(f, value)
        fmt, size = self._fmt(f.kind)
        raw = struct.pack(fmt, value)
        old = struct.unpack_from(fmt, self.data, f.locations[0][0])[0]
        if old == value:
            raise EditError('value is already %s' % value)
        patches = []
        for off, _code in f.locations:
            patches.append((off, bytes(self.data[off:off + size])))
            self.data[off:off + size] = raw
        self._undo_groups.append((patches, 1))
        self.changes.append({'kind': 'field', 'target': f.path, 'field': f.label,
                             'old': round(float(old), 3) if isinstance(old, float) else old,
                             'new': round(float(value), 3) if isinstance(value, float) else value})
        self._refresh()
        return f

    def undo_last(self) -> dict[str, Any] | None:
        if not self._undo_groups:
            return None
        patches, n = self._undo_groups.pop()
        for off, old in reversed(patches):
            self.data[off:off + len(old)] = old
        change = self.changes[-1] if n and self.changes else None
        if n:
            del self.changes[-n:]
        self._refresh()
        return change

    def modified(self) -> bool:
        return bytes(self.data) != self.original_body

    def verify(self) -> list[str]:
        problems: list[str] = []
        if len(self.data) != len(self.original_body):
            problems.append('decompressed length changed (%d -> %d)' % (len(self.original_body), len(self.data)))
        return problems

    def crc_ok(self) -> bool:
        return True

    def fixCrc(self) -> int:
        return 0

    def serialize(self) -> bytes:
        if len(self.data) != len(self.original_body):
            raise EditError('save length changed; refusing to serialize')
        if not self.modified():
            return self.original_input
        body = bytes(self.data)
        if self.gzipped:
            return gzip.compress(body, compresslevel=6, mtime=0)
        return body

    def to_dict(self, include_items: bool = True) -> dict[str, Any]:
        fields = [self.fields[k].to_dict() for k in self.field_order]
        groups = list(dict.fromkeys(f['group'] for f in fields))
        return {
            'game': 'dl1', 'gameName': 'Dying Light (2015)',
            'version': self.version, 'parser': self.parser, 'gzipped': self.gzipped,
            'length': len(self.data), 'originalLength': len(self.original_body),
            'modified': self.modified(), 'sizePreserved': len(self.data) == len(self.original_body),
            'crcOk': True, 'problems': self.verify(), 'fields': fields, 'groups': groups,
            'changes': list(self.changes), 'note': 'Editable fields from your Dying Light save; changes are written in place.',
        }


def loadSave(data: bytes | bytearray, *, name: str | None = None) -> Dl1Save:
    return Dl1Save(data, name=name)


def loadSaveFile(path: Any, **kw: Any) -> Dl1Save:
    from pathlib import Path
    p = Path(path)
    try:
        data = p.read_bytes()
    except OSError as e:
        raise InvalidDL1Save('cannot read %s: %s' % (p, e)) from None
    save = Dl1Save(data, name=str(p), **kw)
    save.path = str(p)
    return save
