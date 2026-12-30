"""Dying Light: The Beast (Techland SGD) save parser / editor.

The Beast uses the same outer save encoding as Dying Light 2 (gzip + SGDS/SGDD segments
with CRC-64/WE, see SteffenL's file-format-docs), but a newer object graph.  This module
parses the generic Techland SGD object stream (SGDd class descriptions + SGDs objects),
following the format handling in Universal Save Editor (src/fmt/sgd.rs, GPL-3.0; see NOTICE).

Every numeric field of every parsed object is exposed for in-place editing (except object
links / ids).  In addition the inventory graph is resolved into readable item fields
(Weapons / Crafting parts / Items / Stash) and skills / money / health get friendly labels.
Editing overwrites fixed-width values only; length is preserved and type-2 SGDS/SGDD CRCs
are recomputed on serialize.
"""
from __future__ import annotations

import gzip
import math
import re
import struct
import zlib
from typing import Any

from . import dl2save

SAVE_VERSION = 'Dying Light: The Beast'
PARSER = 'sgd-beast'
STACK = 999

# type code -> (kind, struct format, byte size, min, max)
_KINDS: dict[int, tuple[str, str, int]] = {
    2: ('u16', '<H', 2), 3: ('u16', '<H', 2), 9: ('f32', '<f', 4),
    5: ('i32', '<i', 4), 8: ('i32', '<i', 4), 6: ('u32', '<I', 4),
    0x0b: ('bool', '<B', 1),
}
_SKIP: dict[int, int] = {7: 8, 0x0e: 12}


class SgdError(Exception):
    pass


class InvalidSgdSave(SgdError):
    pass


class EditError(SgdError):
    pass


def _find_all(d: bytes | bytearray, pat: bytes) -> list[int]:
    out = []
    start = 0
    while True:
        i = d.find(pat, start)
        if i < 0:
            return out
        out.append(i)
        start = i + 1


def _decompress(data: bytes | bytearray) -> tuple[bytes, bool]:
    raw = bytes(data)
    if len(raw) >= 2 and raw[0] == 0x1f and raw[1] == 0x8b:
        try:
            return gzip.decompress(raw), True
        except OSError as e:
            raise InvalidSgdSave('bad gzip stream: %s' % e) from None
    return raw, False


def looks(data: bytes | bytearray) -> bool:
    try:
        body, _ = _decompress(data)
    except InvalidSgdSave:
        return False
    head = bytes(body[:4096])
    return b'SGDd' in head and b'Savegame::' in head


def _u16(d: bytes | bytearray, o: int) -> int | None:
    if o < 0 or o + 2 > len(d):
        return None
    return struct.unpack_from('<H', d, o)[0]


def _u32(d: bytes | bytearray, o: int) -> int | None:
    if o < 0 or o + 4 > len(d):
        return None
    return struct.unpack_from('<I', d, o)[0]


def _u64(d: bytes | bytearray, o: int) -> int | None:
    if o < 0 or o + 8 > len(d):
        return None
    return struct.unpack_from('<Q', d, o)[0]


def _string(d: bytes | bytearray, o: int) -> tuple[str, int] | None:
    n = _u16(d, o)
    if n is None or n > 4096 or o + 2 + n > len(d):
        return None
    return bytes(d[o + 2:o + 2 + n]).decode('utf-8', 'replace'), o + 2 + n


def _text_field(d: bytes | bytearray, o: int) -> tuple[str, int] | None:
    """A 0x0c / 0x14 field value."""
    return _string(d, o)


def _read_field(d: bytes | bytearray, ty: int, o: int) -> tuple[tuple[str, Any], int] | None:
    """Parse one field value; returns ((kind, value), next_offset)."""
    if ty in _KINDS:
        kind, fmt, size = _KINDS[ty]
        if o + size > len(d):
            return None
        v = struct.unpack_from(fmt, d, o)[0]
        if kind == 'f32' and not math.isfinite(v):
            return None
        return (kind, v), o + size
    if ty in _SKIP:
        n = _SKIP[ty]
        return ('skip', None), o + n if o + n <= len(d) else None
    if ty == 0x0c:
        s = _string(d, o)
        return None if s is None else (('text', s[0]), s[1])
    if ty == 0x14:
        if o + 4 > len(d):
            return None
        s = _string(d, o + 4)
        return None if s is None else (('text', s[0]), s[1])
    if ty == 0x55:
        if o + 8 > len(d):
            return None
        return ('ref', struct.unpack_from('<Q', d, o)[0]), o + 8
    if ty == 0x56:
        n = _u32(d, o)
        if n is None or o + 4 + 8 * n > len(d):
            return None
        return ('refs', [struct.unpack_from('<Q', d, o + 4 + 8 * i)[0] for i in range(n)]), o + 4 + 8 * n
    if ty == 0x1e:
        n = _u32(d, o)
        if n is None or n > 4096:
            return None
        e = o + 4
        for _ in range(n):
            s = _string(d, e)
            if s is None:
                return None
            e = s[1]
        return ('skip', None), e
    return None


def _spaced(s: str) -> str:
    out: list[str] = []
    last = ' '
    for c in s.replace('UVS', 'UV_S', 1):
        c = ' ' if c == '_' else c
        if last.islower() and c.isupper():
            out.append(' ')
        out.append(c.upper() if last == ' ' or (out and out[-1] == ' ') else c)
        last = c
    return ''.join(out).strip()


def item_name(item_id: str) -> str:
    if item_id.startswith('wpn_'):
        rest = item_id[4:]
        hands = ''
        kind: list[str] = []
        rank = ''
        for part in rest.split('_'):
            if part in ('1hb', '1hs'):
                hands = 'One-handed'
            elif part in ('15hb', '15hs', '2hb', '2hs'):
                hands = 'Two-handed'
            elif part in ('2hp', '2hr', 'fpp'):
                continue
            elif part == 'mach':
                kind.append('machete')
            elif part == 'ham':
                kind.append('hammer')
            elif part == 'stk':
                kind.append('stick')
            elif part == 'axdb':
                kind.append('double axe')
            elif len(part) == 1:
                kind.append(part.upper())
            elif part[0] in 'rt' and part[1:].isdigit():
                rank = ', rank ' + part[1:]
            else:
                kind.append(part)
        if kind and len(kind[0]) == 1:
            kind.insert(0, 'weapon')
        return _spaced('%s %s' % (hands, ' '.join(kind))).replace(' Handed', '-handed', 1) + rank
    name = item_id
    for p in ('KeyCraft_', 'Craft_', 'Plant_'):
        if item_id.startswith(p):
            name = item_id[len(p):]
            break
    m = re.match(r'^(.*)_Upgrade(\d+)$', name)
    if m:
        return '%s, upgrade %s' % (_spaced(m.group(1)), m.group(2))
    return _spaced(name)


def _list_of(item_id: str) -> str:
    if item_id.startswith('wpn_'):
        return 'Weapons'
    if item_id.startswith(('Craft_', 'KeyCraft_', 'Plant_')):
        return 'Crafting parts'
    return 'Items'


class SgdField:
    def __init__(self, path: str, group: str, label: str, field: str, kind: str,
                 min_v: float, max_v: float):
        self.path = path
        self.group = group
        self.label = label
        self.field = field
        self.kind = kind
        self.min = min_v
        self.max = max_v
        self.locations: list[int] = []     # byte offsets of the fixed-width value
        self.value: Any = 0
        self.type_code = 0

    def to_dict(self) -> dict[str, Any]:
        return {'path': self.path, 'group': self.group, 'label': self.label, 'field': self.field,
                'kind': self.kind, 'min': self.min, 'max': self.max, 'value': self.value}


class SgdSave:
    """Dying Light: The Beast save parsed from the Techland SGD object stream."""

    def __init__(self, data: bytes | bytearray, name: str | None = None, *,
                 game: str = 'beast'):
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise InvalidSgdSave('save input must be bytes')
        raw = bytes(data)
        if not raw:
            raise InvalidSgdSave('empty save input')
        self.path = name
        body, gz = _decompress(raw)
        if not looks(body):
            raise InvalidSgdSave('not a Techland SGD save')
        self.gzipped = gz
        self.original_input = raw
        self.original_body = body
        self.data = bytearray(body)
        self.game = game
        self.version = SAVE_VERSION
        m = re.search(rb'EVersion::Patch[A-Za-z0-9_]+', body)
        if m:
            self.version = m.group(0).decode('ascii', 'replace')
        self.parser = PARSER
        self.changes: list[dict[str, Any]] = []
        self._undo_groups: list[tuple[list[tuple[int, bytes]], int]] = []
        self.fields: dict[str, SgdField] = {}
        self.field_order: list[str] = []
        self._segments = dl2save._scan_segments(body)
        self._parse()

    # ---------------- parsing ----------------
    def _add_field(self, path: str, group: str, label: str, field: str, kind: str,
                   min_v: float, max_v: float, offsets: list[int], type_code: int) -> SgdField:
        f = SgdField(path, group, label, field, kind, min_v, max_v)
        f.locations = list(offsets)
        f.type_code = type_code
        self.fields[path] = f
        self.field_order.append(path)
        return f

    def _parse(self) -> None:
        d = self.data
        classes: dict[int, tuple[str, list[tuple[str, int]]]] = {}
        counts: dict[str, int] = {}
        used: set[tuple[str, str]] = set()
        owned: dict[int, list[tuple[str, tuple[str, Any], int, int]]] = {}
        containers: dict[int, list[int]] = {}
        groups: list[tuple[str, list[int]]] = []
        obj_id_by_container: dict[int, int] = {}
        buffs: list[tuple[str, int, str, int]] = []   # key, offset, kind, typecode
        skills: dict[str, tuple[int, str, int]] = {}  # key -> offset, kind, typecode
        n_objects = 0
        p = 0
        while True:
            i = d.find(b'SGD', p)
            if i < 0 or i + 12 > len(d):
                break
            p = i + 1
            tag = d[i + 3] if i + 3 < len(d) else None
            size = _u32(d, i + 8)
            if size is None:
                continue
            body = i + 12
            end = body + size
            if end > len(d):
                continue
            if tag == ord('d'):
                idx = _u32(d, i + 12)
                if idx is None:
                    continue
                s = _string(d, i + 24)
                if s is None:
                    continue
                cname, q = s
                n = _u32(d, q)
                if n is None or n > 4096:
                    continue
                q += 4
                fields: list[tuple[str, int]] = []
                for _ in range(n):
                    fs = _string(d, q)
                    if fs is None:
                        break
                    fname, q = fs
                    ty = _u16(d, q)
                    if ty is None:
                        break
                    fields.append((fname, ty))
                    q += 2
                if idx == 0:
                    classes.clear()
                classes[idx] = (cname, fields)
                p = end
            elif tag == ord('s'):
                c = _u32(d, body + 8)
                if c is None or c not in classes:
                    continue
                cname, cls_fields = classes[c]
                oid = _u64(d, body)
                q = body + 16
                vals: list[tuple[str, tuple[str, Any], int, int]] = []
                ok = True
                for fname, ty in cls_fields:
                    if q >= end:
                        break
                    r = _read_field(d, ty, q)
                    if r is None:
                        ok = False
                        break
                    val, e = r
                    if e > end:
                        ok = False
                        break
                    vals.append((fname[2:] if fname.startswith('m_') else fname, val, q, ty))
                    q = e
                label = None
                for fname, val, _at, _ty in vals:
                    if fname in ('NameId', 'Type', 'Name') and val[0] == 'text' and val[1]:
                        label = val[1]
                        break
                short = cname.split('::')[-1]
                p = end
                if cname.startswith('Savegame::Inventory::') and oid is not None:
                    if short in ('Item', 'ItemId', 'ItemSpot', 'SlotItem', 'Mod'):
                        owned[oid] = vals
                        continue
                    if short in ('Group', 'ItemContainer'):
                        refs = lambda name: next((val[1] for f, val, _a, _t in vals
                                                  if f == name and val[0] == 'refs'), None)
                        if short == 'Group':
                            lst = refs('ItemContainers')
                            if lst is not None:
                                groups.append((label or '', lst))
                        else:
                            lst = refs('Items')
                            if lst is not None:
                                containers[oid] = lst
                n = counts.get(short, 0) + 1
                counts[short] = n
                key = label if label else '#%d' % n
                k = 2
                while (short, key) in used:
                    key = '%s (%d)' % (key.split(' (')[0], k)
                    k += 1
                used.add((short, key))
                # generic fields (numeric values; ids/seeds skipped)
                for fname, val, at, ty in vals:
                    if ty not in _KINDS:
                        continue
                    kind = _KINDS[ty][0]
                    if fname.endswith('Id') or fname == 'Seed':
                        continue
                    if short == 'Group' and fname == 'Cash':
                        continue
                    if short == 'SkillInstance' and fname == 'SkillSlot':
                        continue
                    if short == 'SkillInstance' and fname == 'SkillLevel':
                        path = 'Skills/%s/SkillLevel' % key
                        f = self._add_field(path, 'Skills', key, 'SkillLevel', kind, 0, 32767, [at], ty)
                        f.value = val[1]
                        skills[key] = (at, kind, ty)
                        n_objects += 1
                        continue
                    if short == 'BuffInstance' and fname == 'StackCount' and key.endswith('_skill'):
                        buffs.append((key, at, kind, ty))
                        continue
                    lo, hi = (0, 1) if kind == 'bool' else (0, 2**31 - 1 if kind == 'i32' else 2**32 - 1)
                    if kind == 'u16':
                        hi = 65535
                    if kind == 'f32':
                        lo, hi = 0, 1e9
                    path = '%s/%s/%s' % (short, key, fname)
                    f = self._add_field(path, short, key, fname, kind, lo, hi, [at], ty)
                    f.value = val[1]
                    n_objects += 1
                if short == 'Group' and label == 'Main':
                    for fname, val, at, ty in vals:
                        if fname == 'Cash' and ty in _KINDS and 'Player/Cash' not in self.fields:
                            kind = _KINDS[ty][0]
                            f = self._add_field('Player/Cash', 'Player', 'Money / Cash', 'Cash', kind,
                                                0, 99_999_999, [at], ty)
                            f.value = val[1]
                if short == 'HealthState':
                    for fname, val, at, ty in vals:
                        if fname == 'Health' and ty in _KINDS and 'Player/Health' not in self.fields:
                            kind = _KINDS[ty][0]
                            f = self._add_field('Player/Health', 'Player', 'Health', 'Health', kind, 0, 100000, [at], ty)
                            f.value = val[1]
        # skill buffs mirror the skill level
        for key, at, kind, ty in buffs:
            skill = key[:-len('_skill')]
            if skill in skills:
                path = 'Skills/%s/SkillLevel' % skill
                if path in self.fields:
                    self.fields[path].locations.append(at)
                    continue
            path = 'BuffInstance/%s/StackCount' % key
            f = self._add_field(path, 'Buffs', key, 'StackCount', kind, 0, 32767, [at], ty)
            f.value = struct.unpack_from(_KINDS[ty][1], self.data, at)[0]

        # inventory items resolved from Group -> ItemContainer -> Item -> ItemId
        used_names: set[str] = set()
        for group, clist in groups:
            stash = group == 'Storage'
            items = []
            for cid in clist:
                for iid in containers.get(cid, []):
                    it = owned.get(iid)
                    if it is not None:
                        items.append(it)
            for it in items:
                id_val = None
                for fname, val, _at, _ty in it:
                    if fname == 'Id' and val[0] == 'ref' and val[1] in owned:
                        idobj = owned[val[1]]
                        for f2, v2, _a2, _t2 in idobj:
                            if f2 == 'NameId' and v2[0] == 'text':
                                id_val = v2[1]
                                break
                if not id_val or id_val == 'None':
                    continue
                count_at = next((at for f, v, at, _t in it if f == 'Count' and v[0] == 'i32'), None)
                cond_at = next((at for f, v, at, _t in it if f == 'Condition' and v[0] == 'f32'), None)
                if count_at is None:
                    continue
                base = item_name(id_val)
                list_name = _list_of(id_val)
                if stash:
                    list_name = 'Stash weapons' if list_name == 'Weapons' else 'Stash'
                nm = base
                n = 2
                while (list_name, nm) in used_names:
                    nm = '%s (%d)' % (base, n)
                    n += 1
                used_names.add((list_name, nm))
                cond = struct.unpack_from('<f', self.data, cond_at)[0] if cond_at is not None else -1.0
                if list_name in ('Weapons', 'Stash weapons'):
                    if cond_at is not None and math.isfinite(cond) and cond >= 0.0:
                        path = '%s/%s/Condition' % (list_name, nm)
                        f = self._add_field(path, list_name, nm, 'Condition', 'f32', 0, 9999, [cond_at], 9)
                        f.value = round(float(cond), 3)
                        rep_at = next((at for f2, v, at, _t in it if f2 == 'RepairsDone' and v[0] == 'i32'), None)
                        if rep_at is not None:
                            path = '%s/%s/Repairs done' % (list_name, nm)
                            f = self._add_field(path, list_name, nm, 'Repairs done', 'i32', 0, 99, [rep_at], 5)
                            f.value = struct.unpack_from('<i', self.data, rep_at)[0]
                else:
                    count = struct.unpack_from('<i', self.data, count_at)[0]
                    if count > 0 and not id_val.startswith('Outfit'):
                        hi = STACK
                        if nm.split(' (')[0] == 'UV Shroom':
                            hi = 99
                        path = '%s/%s/Count' % (list_name, nm)
                        f = self._add_field(path, list_name, nm, 'Count', 'i32', 1, hi, [count_at], 5)
                        f.value = count

        if not self.fields:
            raise InvalidSgdSave('no editable values could be read from the save')

    # ---------------- editing ----------------
    def _check_value(self, f: SgdField, value: Any) -> Any:
        if isinstance(value, bool) and f.kind != 'bool':
            raise EditError('%s must be a number' % f.label)
        if not isinstance(value, (int, float)) or isinstance(value, bool) and f.kind != 'bool':
            raise EditError('%s must be a number' % f.field)
        if f.kind == 'f32':
            value = float(value)
            if not math.isfinite(value):
                raise EditError('%s must be finite' % f.field)
        elif f.kind == 'bool':
            value = 1 if value else 0
        else:
            if isinstance(value, float) and not value.is_integer():
                raise EditError('%s must be an integer' % f.field)
            value = int(value)
        if value < f.min or value > f.max:
            raise EditError('%s must be between %g and %g' % (f.field, f.min, f.max))
        return value

    def setField(self, path: str, value: Any) -> SgdField:
        f = self.fields.get(str(path))
        if f is None:
            raise EditError('unknown field %r' % (path,))
        value = self._check_value(f, value)
        fmt, size = _KINDS[f.type_code][1], _KINDS[f.type_code][2]
        old = struct.unpack_from(fmt, self.data, f.locations[0])[0]
        if old == value:
            raise EditError('value is already %s' % value)
        raw = struct.pack(fmt, value) if f.kind != 'bool' else bytes([value])
        patches = []
        for off in f.locations:
            patches.append((off, bytes(self.data[off:off + size])))
            self.data[off:off + size] = raw
        self._undo_groups.append((patches, 1))
        self.changes.append({'kind': 'field', 'target': f.path, 'field': f.field,
                             'old': round(float(old), 3) if isinstance(old, float) else old,
                             'new': round(float(value), 3) if isinstance(value, float) else value})
        if self._segments:
            self.fixCrc()
        self._refresh_one(f)
        return f

    def _refresh_one(self, f: SgdField) -> None:
        fmt = _KINDS[f.type_code][1]
        v = struct.unpack_from(fmt, self.data, f.locations[0])[0]
        f.value = round(float(v), 3) if isinstance(v, float) else (1 if f.kind == 'bool' and v else v)

    def _refresh(self) -> None:
        for f in self.fields.values():
            self._refresh_one(f)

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
        for seg in self._segments:
            if seg.type == 2:
                if dl2save.crc64(self.data[seg.payload_offset:seg.payload_end]) != seg.stored_crc:
                    return False
        return True

    def fixCrc(self) -> int:
        fixed = 0
        for seg in self._segments:
            if seg.type != 2:
                continue
            calc = dl2save.crc64(self.data[seg.payload_offset:seg.payload_end])
            if calc != seg.stored_crc:
                struct.pack_into('<Q', self.data, seg.offset + 8, calc)
                seg.stored_crc = calc
                fixed += 1
        return fixed

    def serialize(self) -> bytes:
        if len(self.data) != len(self.original_body):
            raise EditError('save length changed; refusing to serialize')
        if not self.modified():
            return self.original_input
        if self._segments:
            self.fixCrc()
        body = bytes(self.data)
        if self.gzipped:
            return gzip.compress(body, compresslevel=6, mtime=0)
        return body

    def to_dict(self, include_items: bool = True) -> dict[str, Any]:
        fields = [self.fields[k].to_dict() for k in self.field_order]
        groups = list(dict.fromkeys(f['group'] for f in fields))
        cur = self.crc_ok()
        return {
            'game': self.game, 'gameName': 'Dying Light: The Beast',
            'version': self.version, 'parser': self.parser, 'gzipped': self.gzipped,
            'length': len(self.data), 'originalLength': len(self.original_body),
            'modified': self.modified(), 'sizePreserved': len(self.data) == len(self.original_body),
            'crcOk': cur, 'problems': self.verify(), 'fields': fields, 'groups': groups,
            'changes': list(self.changes),
            'note': 'Editable numeric values from The Beast save; changes are written in place and CRC-64 is recomputed.',
        }


def loadSave(data: bytes | bytearray, *, name: str | None = None, game: str = 'beast') -> SgdSave:
    return SgdSave(data, name=name, game=game)


def loadSaveFile(path: Any, **kw: Any) -> SgdSave:
    from pathlib import Path
    p = Path(path)
    try:
        data = p.read_bytes()
    except OSError as e:
        raise InvalidSgdSave('cannot read %s: %s' % (p, e)) from None
    save = SgdSave(data, name=str(p), **kw)
    save.path = str(p)
    return save
