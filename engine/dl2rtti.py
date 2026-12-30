# Pilgrim Garage - Dying Light 2 RTTI save structure reader/editor.
#
# The game's save is an RTTI object graph (see docs/dl2-save-format.md §13, understood from
# SteffenL/file-format-docs GameSave.bt (AGPL-3.0, read-only reference) and verified on the three
# vendor samples).  Unlike the heuristic string scanner ported from DL2_Save_Editor, this reads
# the actual typed layout, so it works for Patch18_v112 and Patch20_v116 alike.
#
# Public API:
#   r = parseRtti(body)          # decompressed bytes -> RttiSave
#   r.skills                     # RttiSkill(name, value, value_offset, kind, ...)
#   r.items                      # RttiItem(name, ..., offsets, name_field, mods)
#   r.buckets                    # RttiBucket(code, name, level, points)
#
# This module only reads structures and reports absolute offsets; editing/serialization/CRC is
# done by engine/dl2save.py.
from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import Any

# ---- RTTI field type codes (GameSave.bt enum) --------------------------------
T_INT8 = 2
T_INT16 = 3
T_INT32 = 5
T_UINT32 = 6
T_UINT64 = 7
T_U008 = 8       # 8 bytes in the template switch (validated by exact payload consumption)
T_FLOAT = 9
T_BOOL = 11
T_STRING = 12
T_VECTOR3 = 14
T_PAIR = 20
T_VEC_U64_25 = 25
T_VEC_STRING = 30
T_VEC_BYTE_39 = 39
T_VEC_BYTE_40 = 40
T_VEC_I16 = 41
T_VEC_I32 = 43
T_U0044 = 44     # vector<int32> per the template
T_VEC_PTR_56 = 56
T_VEC_U64_57 = 57
T_PTR = 85
T_VEC_PTR_86 = 86

SKILL_CLASS = 'Skills::SkillInstance'
ITEM_CLASS = 'Savegame::Inventory::Item'
ITEMID_CLASS = 'Savegame::Inventory::ItemId'
MOD_CLASS = 'Savegame::Inventory::BaseItem::Mod'
_INT_FMT = {T_INT8: 'b', T_INT16: 'h', T_INT32: 'i', T_UINT32: 'I',
            T_UINT64: 'Q', T_U008: 'Q'}
BUCKET_CLASS = 'Savegame::ProgressionState::Bucket'
NEEDED = {SKILL_CLASS, ITEM_CLASS, ITEMID_CLASS, MOD_CLASS, BUCKET_CLASS}

_MAX_CLASSES = 4096
_MAX_FIELDS = 1024
_MAX_ENTRIES = 2000000


class RttiUnavailable(Exception):
    """The body is not (or not safely) an RTTI save; callers fall back to the heuristic parser."""


@dataclass
class ClassDef:
    index: int
    version: int
    name: str
    fields: list[tuple[str, int]]


@dataclass
class FieldSpan:
    name: str
    type: int
    offset: int       # absolute offset in body
    size: int
    value: Any


@dataclass
class EntryMeta:
    chunk: int
    offset: int             # absolute offset of the lowercase SGDs header
    payload_offset: int     # after the 12-byte header
    size: int               # payload size (after 12-byte header)
    a: int
    id: int
    didx: int
    class_name: str | None = None
    fields: dict[str, FieldSpan] = field(default_factory=dict)
    exact: bool = False


@dataclass
class RttiSkill:
    name: str
    value: int
    kind: str                 # 'base' | 'legend'
    value_offset: int
    slot: int | None
    learn: str | None
    entry_offset: int


@dataclass
class RttiItem:
    name: str
    payload_offset: int
    size: int
    entry_offset: int
    level: int
    seed: int
    amount: int
    durability: float
    counter_stats: int
    offsets: dict[str, int]        # field -> absolute byte offset to write
    name_field: dict[str, int]     # len_offset, data_offset, capacity, entry_id
    mods: list[str]
    shared_id_record: int = 1


@dataclass
class RttiBucket:
    code: int
    name: str
    level: int
    points: int
    level_offset: int = 0
    points_offset: int = 0
    level_fmt: str = ''
    points_fmt: str = ''


@dataclass
class RttiSave:
    version: str
    game_version: int
    header_b: int
    header_c: int
    chunks: int
    skills: list[RttiSkill]
    items: list[RttiItem]
    buckets: list[RttiBucket]
    class_names: list[str]


class _Reader:
    __slots__ = ('b', 'o', 'end')

    def __init__(self, b: bytes | bytearray, o: int, end: int):
        self.b = b
        self.o = o
        self.end = end

    def need(self, n: int) -> None:
        if n < 0 or self.o + n > self.end:
            raise RttiUnavailable('truncated at 0x%X' % self.o)

    def u8(self) -> int:
        self.need(1); v = self.b[self.o]; self.o += 1; return v

    def u16(self) -> int:
        self.need(2); v = struct.unpack_from('<H', self.b, self.o)[0]; self.o += 2; return v

    def i16(self) -> int:
        self.need(2); v = struct.unpack_from('<h', self.b, self.o)[0]; self.o += 2; return v

    def u32(self) -> int:
        self.need(4); v = struct.unpack_from('<I', self.b, self.o)[0]; self.o += 4; return v

    def i32(self) -> int:
        self.need(4); v = struct.unpack_from('<i', self.b, self.o)[0]; self.o += 4; return v

    def u64(self) -> int:
        self.need(8); v = struct.unpack_from('<Q', self.b, self.o)[0]; self.o += 8; return v

    def f32(self) -> float:
        self.need(4); v = struct.unpack_from('<f', self.b, self.o)[0]; self.o += 4; return v

    def bytes(self, n: int) -> bytes:
        self.need(n); v = bytes(self.b[self.o:self.o + n]); self.o += n; return v

    def string_t(self, limit: int = 1 << 20) -> tuple[str, int, int]:
        """Return (text, length_offset, data_offset)."""
        at = self.o
        n = self.u16()
        if n > limit:
            raise RttiUnavailable('string too long (%d) at 0x%X' % (n, at))
        data_off = self.o
        raw = self.bytes(n)
        return raw.decode('latin1'), at, data_off


def _read_field(r: _Reader, typ: int) -> tuple[Any, int]:
    """Read one RTTI field; return (value, size)."""
    start = r.o
    if typ == T_INT8:
        v = r.u8()
    elif typ == T_INT16:
        v = r.i16()
    elif typ == T_INT32:
        v = r.i32()
    elif typ == T_UINT32:
        v = r.u32()
    elif typ in (T_UINT64, T_U008):
        v = r.u64()
    elif typ == T_FLOAT:
        v = r.f32()
    elif typ == T_BOOL:
        v = r.u8()
    elif typ == T_STRING:
        v, _, _ = r.string_t()
    elif typ == T_VECTOR3:
        v = (r.f32(), r.f32(), r.f32())
    elif typ == T_PAIR:
        a = r.i32(); s, _, _ = r.string_t(); v = (a, s)
    elif typ == T_VEC_U64_25 or typ == T_VEC_U64_57:
        n = r.u32()
        if n > 1_000_000:
            raise RttiUnavailable('vector too long')
        r.need(n * 8)
        v = [r.u64() for _ in range(n)]
    elif typ == T_VEC_STRING:
        n = r.u32()
        if n > 1_000_000:
            raise RttiUnavailable('vector too long')
        v = [r.string_t()[0] for _ in range(n)]
    elif typ in (T_VEC_BYTE_39, T_VEC_BYTE_40):
        n = r.u32()
        if n > (1 << 28):
            raise RttiUnavailable('vector too long')
        v = r.bytes(n)
    elif typ == T_VEC_I16:
        n = r.u32()
        if n > 1_000_000:
            raise RttiUnavailable('vector too long')
        r.need(n * 2)
        v = [r.i16() for _ in range(n)]
    elif typ in (T_VEC_I32, T_U0044):
        n = r.u32()
        if n > 1_000_000:
            raise RttiUnavailable('vector too long')
        r.need(n * 4)
        v = [r.i32() for _ in range(n)]
    elif typ in (T_VEC_PTR_56, T_VEC_PTR_86):
        n = r.u32()
        if n > 1_000_000:
            raise RttiUnavailable('vector too long')
        r.need(n * 8)
        v = [r.u64() for _ in range(n)]
    elif typ == T_PTR:
        v = r.u64()
    else:
        raise RttiUnavailable('unsupported RTTI field type %d' % typ)
    return v, r.o - start


def _parse_entry_fields(body: bytes | bytearray, e: EntryMeta, cls: ClassDef) -> None:
    """Parse this entry's class fields into e.fields and set e.exact."""
    p_start = e.payload_offset + 16
    p_end = e.payload_offset + e.size
    if p_start > p_end:
        raise RttiUnavailable('entry payload smaller than header')
    r = _Reader(body, p_start, p_end)
    spans: dict[str, FieldSpan] = {}
    for fname, ftype in cls.fields:
        off = r.o
        val, sz = _read_field(r, ftype)
        spans[fname] = FieldSpan(fname, ftype, off, sz, val)
    e.fields = spans
    e.exact = (r.o == p_end)


def _parse_chunk_segments(body: bytes | bytearray, start: int, end: int, chunk_idx: int,
                          classes: dict[int, ClassDef], entries: list[EntryMeta],
                          seen_entries: set[int]) -> None:
    r = _Reader(body, start, end)
    # ---- SGDD (type definitions) ----
    magic = r.bytes(4)
    if magic != b'SGDD':
        raise RttiUnavailable('expected SGDD at 0x%X' % (r.o - 4))
    tver = r.u32()
    if tver == 2:
        r.u64()
    tsize = r.u32()
    tend = r.o + tsize
    if tend > end:
        raise RttiUnavailable('SGDD payload past chunk')
    rr = _Reader(body, r.o, tend)
    while rr.o < tend:
        m = rr.bytes(4)
        if m != b'SGDd':
            raise RttiUnavailable('expected SGDd at 0x%X' % (rr.o - 4))
        rr.u32()                 # a
        bsize = rr.u32()
        pend = rr.o + bsize
        if pend > tend:
            raise RttiUnavailable('SGDd payload past SGDD')
        er = _Reader(body, rr.o, pend)
        index = er.u64()
        ver = er.i32()
        cname, _, _ = er.string_t()
        nf = er.i32()
        if nf < 0 or nf > _MAX_FIELDS:
            raise RttiUnavailable('bad field count %d' % nf)
        fields = []
        for _ in range(nf):
            fn, _, _ = er.string_t()
            ft = er.i16()
            fields.append((fn, ft))
        if index not in classes and len(classes) < _MAX_CLASSES:
            classes[index] = ClassDef(index=index, version=ver, name=cname, fields=fields)
        rr.o = pend
    r.o = tend
    # ---- SGDm (root object reference) ----
    m = r.bytes(4)
    if m != b'SGDm':
        raise RttiUnavailable('expected SGDm at 0x%X' % (r.o - 4))
    r.u32(); r.u32(); r.u64()
    # ---- SGDS (member data) ----
    m = r.bytes(4)
    if m != b'SGDS':
        raise RttiUnavailable('expected SGDS at 0x%X' % (r.o - 4))
    jver = r.u32()
    if jver == 2:
        r.u64()
    lsize = r.u32()
    lend = r.o + lsize
    if lend > end:
        raise RttiUnavailable('SGDS payload past chunk')
    while r.o < lend:
        hdr = r.o
        m = r.bytes(4)
        if m != b'SGDs':
            raise RttiUnavailable('expected SGDs at 0x%X' % (r.o - 4))
        a = r.i32()
        sz = r.i32()
        if sz < 16 or r.o + sz > lend:
            raise RttiUnavailable('bad SGDs entry size %d at 0x%X' % (sz, hdr))
        payload_off = r.o
        eid = r.u64()
        didx = r.u64()
        cls = classes.get(didx)
        e = EntryMeta(chunk=chunk_idx, offset=hdr, payload_offset=payload_off, size=sz, a=a,
                      id=eid, didx=didx, class_name=cls.name if cls else None)
        entries.append(e)
        if eid in seen_entries:
            # ids are object references; duplicates mean our chunk boundaries are wrong
            raise RttiUnavailable('duplicate object id 0x%X' % eid)
        seen_entries.add(eid)
        if len(entries) > _MAX_ENTRIES:
            raise RttiUnavailable('too many entries')
        r.o = payload_off + sz
    if r.o != lend:
        raise RttiUnavailable('SGDS payload size mismatch')
    r.o = end


def parseRtti(body: bytes | bytearray) -> RttiSave:
    """Parse the RTTI save structure; raises RttiUnavailable when the body doesn't fit."""
    if len(body) < 64:
        raise RttiUnavailable('too short')
    r = _Reader(body, 0, len(body))
    magic = r.i32()
    if magic != -1:
        raise RttiUnavailable('bad header magic %d' % magic)
    hb = r.u32(); hc = r.u32(); game_version = r.u32()
    version, _, _ = r.string_t(limit=256)
    _d, _, _ = r.string_t(limit=256)
    r.u32()
    f_size = r.u32()
    if f_size > len(body) + 64:
        raise RttiUnavailable('bad f_size')
    count = r.u32()
    if count > 4096:
        raise RttiUnavailable('bad chunk count %d' % count)
    for _ in range(count):
        r.u32()
    chunk_classes: dict[int, dict[int, ClassDef]] = {}
    entries: list[EntryMeta] = []
    seen_entries: set[int] = set()
    parsed_chunks = 0
    for ci in range(count):
        cstart = r.o
        r.u32()
        bsize = r.u32()
        cend = r.o + bsize
        if bsize < 8 or cend > len(body):
            raise RttiUnavailable('bad chunk size at 0x%X' % cstart)
        cr = _Reader(body, r.o, cend)
        cr.u32()                 # S003 a
        cr.u32()                 # version
        cr.string_t(limit=4096)  # version name
        cr.u32()                 # b
        csz = cr.u32()
        c_end = cr.o + csz
        if c_end > cend:
            raise RttiUnavailable('bad c_size')
        present = cr.u8()
        if present:
            s4size = cr.u32()
            s4_end = cr.o + s4size
            if s4_end > c_end:
                raise RttiUnavailable('bad S004 size')
            local_classes: dict[int, ClassDef] = {}
            _parse_chunk_segments(body, cr.o, s4_end, ci, local_classes, entries, seen_entries)
            chunk_classes[ci] = local_classes
            cr.o = s4_end
            parsed_chunks += 1
        cr.o = c_end
        cr.u32()                 # d
        esz = cr.u32()
        if cr.o + esz > cend:
            raise RttiUnavailable('bad e_size')
        r.o = cend
    if parsed_chunks == 0 or not chunk_classes:
        raise RttiUnavailable('no RTTI chunks')

    # ---- resolve needed classes ----
    by_chunk_id: dict[tuple[int, int], EntryMeta] = {}
    for e in entries:
        by_chunk_id[(e.chunk, e.id)] = e
    for e in entries:
        if e.class_name in NEEDED:
            cls = chunk_classes[e.chunk].get(e.didx)
            if cls is None or cls.name != e.class_name:
                raise RttiUnavailable('ambiguous class index %d in chunk %d' % (e.didx, e.chunk))
            _parse_entry_fields(body, e, cls)

    skills: list[RttiSkill] = []
    buckets: list[RttiBucket] = []
    items_raw: list[EntryMeta] = []
    itemid_by_chunk: dict[tuple[int, int], EntryMeta] = {}
    for e in entries:
        cn = e.class_name
        if cn == SKILL_CLASS and e.fields:
            nm = e.fields.get('m_NameId')
            lv = e.fields.get('m_SkillLevel')
            if not nm or not lv:
                continue
            slot = e.fields.get('m_SkillSlot')
            learn = e.fields.get('m_LearnMethod')
            skills.append(RttiSkill(
                name=str(nm.value), value=int(lv.value),
                kind='legend' if str(nm.value).startswith('LP_') else 'base',
                value_offset=lv.offset,
                slot=int(slot.value) if slot else None,
                learn=learn.value[1] if learn and isinstance(learn.value, tuple) else None,
                entry_offset=e.offset))
        elif cn == BUCKET_CLASS and e.fields:
            ty = e.fields.get('m_Type'); lv = e.fields.get('m_Level'); pts = e.fields.get('m_Points')
            if ty and lv and pts:
                code, label = ty.value if isinstance(ty.value, tuple) else (0, '')
                buckets.append(RttiBucket(code=int(code), name=str(label), level=int(lv.value),
                                          points=int(pts.value),
                                          level_offset=lv.offset, points_offset=pts.offset,
                                          level_fmt=_INT_FMT.get(lv.type, ''), points_fmt=_INT_FMT.get(pts.type, '')))
        elif cn == ITEMID_CLASS and e.fields:
            itemid_by_chunk[(e.chunk, e.id)] = e
        elif cn == ITEM_CLASS:
            items_raw.append(e)
    if not skills and not items_raw:
        raise RttiUnavailable('no skills or inventory items found')

    # resolve Inventory::Item names and mods
    items: list[RttiItem] = []
    unresolved = 0
    name_ref_count: dict[tuple[int, int], int] = {}
    item_keys: list[tuple[int, int] | None] = []
    for e in items_raw:
        if not e.fields:
            unresolved += 1
            continue
        f = e.fields
        req = ('m_Id', 'm_Seed', 'm_Count', 'm_Condition')
        if any(k not in f for k in req) or not e.exact:
            unresolved += 1
            continue
        idptr = int(f['m_Id'].value)
        id_entry = itemid_by_chunk.get((e.chunk, idptr))
        if id_entry is None or not id_entry.fields:
            unresolved += 1
            continue
        name_span = id_entry.fields.get('m_NameId')
        if not name_span:
            unresolved += 1
            continue
        name = str(name_span.value)
        id_payload_end = id_entry.payload_offset + id_entry.size
        capacity = id_payload_end - (name_span.offset + 2)
        if capacity < len(name.encode('latin1')):
            unresolved += 1
            continue
        raw_seed = int(f['m_Seed'].value) & 0xffffffff
        level = raw_seed & 0xffff
        seed = (raw_seed >> 16) & 0xffff
        amount = int(f['m_Count'].value)
        durability = float(f['m_Condition'].value)
        counter = int(f['m_CounterStatisticsValue'].value) if 'm_CounterStatisticsValue' in f else 0
        offsets = {
            'level': f['m_Seed'].offset,
            'seed': f['m_Seed'].offset + 2,
            'amount': f['m_Count'].offset,
            'durability': f['m_Condition'].offset,
        }
        # mods: vector of pointers to BaseItem::Mod entries -> m_Id -> ItemId name
        mods: list[str] = []
        mod_span = f.get('m_Mods')
        if mod_span and isinstance(mod_span.value, list):
            for ptr in mod_span.value:
                ment = by_chunk_id.get((e.chunk, int(ptr)))
                if ment is None or ment.class_name != MOD_CLASS or not ment.fields:
                    continue
                mid = ment.fields.get('m_Id')
                if not mid:
                    continue
                iid = itemid_by_chunk.get((e.chunk, int(mid.value)))
                if iid is not None and iid.fields and 'm_NameId' in iid.fields:
                    mods.append(str(iid.fields['m_NameId'].value))
        name_field = {'len_offset': name_span.offset, 'data_offset': name_span.offset + 2,
                      'capacity': capacity, 'entry_id': idptr}
        items.append(RttiItem(
            name=name, payload_offset=e.payload_offset, size=e.size, entry_offset=e.offset,
            level=level, seed=seed, amount=amount, durability=durability, counter_stats=counter,
            offsets=offsets, name_field=name_field, mods=mods))
        key = (e.chunk, idptr)
        name_ref_count[key] = name_ref_count.get(key, 0) + 1
        item_keys.append(key)
    if items_raw and unresolved >= max(1, len(items_raw) // 2):
        raise RttiUnavailable('too many unresolved inventory items (%d/%d)' % (unresolved, len(items_raw)))
    for it, key in zip(items, item_keys):
        if key is not None:
            it.shared_id_record = name_ref_count.get(key, 1)
    return RttiSave(version=version, game_version=game_version, header_b=hb, header_c=hc,
                    chunks=parsed_chunks, skills=skills, items=items, buckets=buckets,
                    class_names=sorted({c.name for cls_tbl in chunk_classes.values() for c in cls_tbl.values()}))
