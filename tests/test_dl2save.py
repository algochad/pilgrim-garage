"""Phase 1 tests for engine/dl2save.py — offline, no network."""
from __future__ import annotations

import gzip
import json
import random
import struct
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import dl2save as D  # noqa: E402

SAMPLES = ROOT / 'vendor' / 'dl2-save-editor' / 'samples'
ENDGAME = SAMPLES / 'endgame.sav'
GHOST = SAMPLES / 'ghost.sav'
CHRISTMAS = SAMPLES / 'christmas.sav'
ALL = [ENDGAME, GHOST, CHRISTMAS]


def load(path=ENDGAME):
    return D.loadSave(path.read_bytes(), name=path.name)


# --------------------------------------------------------------------------- CRC

def test_crc64_check_value_and_parameters():
    assert D.crc64(b'123456789') == 0x3558E8E979F60D7E
    # all 44 type-2 segments of endgame.sav match their stored CRC
    s = load(ENDGAME)
    assert len([seg for seg in s.segments if seg.type == 2]) == 44
    assert s.crc_problems() == []
    assert s.crc_ok()


# --------------------------------------------------------------------------- parse/serialize

@pytest.mark.parametrize('path', ALL, ids=lambda p: p.name)
def test_byte_identical_roundtrip_raw(path):
    raw = path.read_bytes()
    s = D.loadSave(raw, name=path.name)
    assert s.gzipped is False
    assert s.serialize() == raw
    assert s.verify() == []


@pytest.mark.parametrize('path', ALL, ids=lambda p: p.name)
def test_byte_identical_roundtrip_gzip(path):
    raw = path.read_bytes()
    gz = gzip.compress(raw, compresslevel=6, mtime=0)
    s = D.loadSave(gz)
    assert s.gzipped is True
    assert s.serialize() == gz  # unchanged: original input bytes returned verbatim


def test_parse_endgame_details():
    s = load(ENDGAME)
    assert s.version == 'EVersion::Patch18_v112'
    assert s.parser == 'rtti'
    assert len(s.base_skills) == 68
    assert len(s.legend_skills) == 10
    assert len(s.unlockables) == 1173
    assert len(s.items) == 457
    assert [(r.name, len(r.items)) for r in s.rows] == [
        ('Tokens/Tickets', 8), ('Equipment', 35), ('Outfits/Craftresources', 188),
        ('Consumables', 39), ('Accessories', 18), ('Quest Items', 4),
        ('Ammunition', 12), ('Weapons', 125), ('Items', 28)]
    item = s.items[0]
    assert item.name == 'Chapter1_Elite_Mission_Ticket'
    assert (item.chunk.level, item.chunk.seed, item.chunk.amount) == (4096, 11664, 10000)
    assert item.chunk.durability == pytest.approx(-1.0)
    assert item.name_capacity == 29
    assert all(isinstance(sk.value, int) and -32768 <= sk.value <= 32767
               for sk in s.base_skills + s.legend_skills)
    assert s.find_skill('height_jump').value == 1
    assert s.find_skill('height_jump_skill').value == 1          # legacy suffix alias
    assert [b['name'] for b in s.buckets] == [
        'Traversal', 'Combat', 'Exploration', 'World', 'Inhibitors', 'LegendPoints']
    assert s.buckets[-1]['level'] == 250


def test_parse_patch20_samples_inventory_skills_segments():
    # Patch20_v116 (the newer layout): RTTI gives the real inventory that the heuristic
    # reference parser (DL2_Save_Editor) cannot read on these saves.
    expect = {
        GHOST: dict(base=72, legend=15, unlock=1429, items=1146,
                    first=('Token_Exploration', 6144, 0, 9999, -1.0), legend_level=250),
        CHRISTMAS: dict(base=66, legend=14, unlock=1436, items=958,
                        first=('Event_WinterEvent_Valuable_SantaLetter', 0, 32976, 10000, -1.0),
                        legend_level=300),
    }
    for path, e in expect.items():
        s = D.loadSave(path.read_bytes())
        assert s.version == 'EVersion::Patch20_v116'
        assert s.parser == 'rtti'
        assert len(s.base_skills) == e['base'] and len(s.legend_skills) == e['legend']
        assert len(s.unlockables) == e['unlock']
        assert len(s.items) == e['items'] and sum(len(r.items) for r in s.rows) == e['items']
        assert len(s.segments) == 50 and all(seg.type == 1 for seg in s.segments)
        it = s.items[0]
        assert (it.name, it.chunk.level, it.chunk.seed, it.chunk.amount, it.chunk.durability) == (
            e['first'][0], e['first'][1], e['first'][2], e['first'][3], e['first'][4])
        legg = [b for b in s.buckets if b['name'] == 'LegendPoints'][0]
        assert legg['level'] == e['legend_level']
        assert s.verify() == [] and s.crc_ok()
        assert s.serialize() == path.read_bytes()


def test_edit_skill_and_item_roundtrip():
    raw = ENDGAME.read_bytes()
    s = D.loadSave(raw)
    before_len = len(s.data)
    s.setSkill('height_jump_skill', 300)
    s.setItemField(0, 'level', 1234)
    s.setItemField(0, 'seed', 4321)
    s.setItemField(0, 'amount', 42)
    s.setItemField(0, 'durability', 99.5)
    assert len(s.data) == before_len                      # length invariant
    assert s.crc_ok() and s.verify() == []
    out = s.serialize()
    assert len(out) == len(raw)                            # raw stays raw, same length
    assert out != raw
    s2 = D.loadSave(out)
    assert s2.find_skill('height_jump_skill').value == 300
    it = s2.items[0]
    assert (it.chunk.level, it.chunk.seed, it.chunk.amount) == (1234, 4321, 42)
    assert it.chunk.durability == pytest.approx(99.5, rel=1e-6)
    assert s2.verify() == []
    assert s2.crc_ok()
    assert s2.version == s.version


def test_edit_gzip_roundtrip_deterministic():
    raw = ENDGAME.read_bytes()
    gz = gzip.compress(raw, compresslevel=6, mtime=0)
    s = D.loadSave(gz)
    s.setSkill('height_jump_skill', 301)
    out = s.serialize()
    assert out[:2] == b'\x1f\x8b'                          # still gzipped
    assert gzip.decompress(out)[:8] == raw[:8]
    assert len(gzip.decompress(out)) == len(raw)
    assert out == s.serialize()                            # deterministic re-gzip (mtime=0)
    s2 = D.loadSave(out)
    assert s2.gzipped is True
    assert s2.find_skill('height_jump_skill').value == 301
    assert s2.verify() == []


def test_skill_edit_updates_crc_of_type2_segment():
    raw = ENDGAME.read_bytes()
    s = D.loadSave(raw)
    segs_before = [(seg.offset, seg.stored_crc) for seg in s.segments if seg.type == 2]
    s.setSkill('height_jump_skill', 999)
    # the edit lies inside one type-2 segment; serialize recomputes its CRC
    out = s.serialize()
    s2 = D.loadSave(out)
    assert s2.verify() == []
    segs_after = [(seg.offset, seg.stored_crc) for seg in s2.segments if seg.type == 2]
    changed = [i for i, (a, b) in enumerate(zip(segs_before, segs_after)) if a != b]
    assert len(changed) == 1
    # recomputed CRC is written little-endian at header+8
    seg = s2.segments[[x.offset for x in s2.segments].index(segs_after[changed[0]][0])]
    assert struct.unpack_from('<Q', out, seg.offset + 8)[0] == D.crc64(out[seg.payload_offset:seg.payload_end])


def test_swap_item_id_fitting_and_too_long():
    raw = ENDGAME.read_bytes()
    s = D.loadSave(raw)
    target = s.items[0]
    capacity = target.name_capacity
    # too long -> typed error, nothing changes
    with pytest.raises(D.ItemIdTooLongError):
        s.swapItemId(target, 'Token_' + 'X' * capacity)  # valid ID, too long
    assert s.changes == [] and s.serialize() == raw
    # fitting shorter ID -> in place, stats preserved, re-parse works
    s.setItemField(target, 'level', 55)
    s.setItemField(target, 'amount', 7)
    s.swapItemId(target, 'Token_OperaToken')            # 16 bytes <= capacity
    out = s.serialize()
    assert len(out) == len(raw)
    s2 = D.loadSave(out)
    found = [i for i in s2.items if i.index == target.index]
    assert len(found) == 1
    changed = found[0]
    assert changed.name == 'Token_OperaToken'
    assert changed.chunk.level == 55 and changed.chunk.amount == 7
    assert len(s2.items) == len(s.items)
    assert s2.verify() == []
    # full-capacity ID (same size) also fits
    s3 = D.loadSave(raw)
    full = 'Token_' + 'Y' * (capacity - 6)
    assert len(full) == capacity
    s3.swapItemId(target, full)
    s4 = D.loadSave(s3.serialize())
    found4 = [i for i in s4.items if i.index == target.index]
    assert len(found4) == 1 and found4[0].name == full and found4[0].name_capacity == capacity
    assert s4.verify() == []


def test_patch20_edits_on_latest_saves():
    for path in (GHOST, CHRISTMAS):
        raw = path.read_bytes()
        s = D.loadSave(raw)
        assert s.parser == 'rtti'
        s.setSkill('height_jump_skill', 9)
        # choose an item whose ID record fits 'Token_Edit'
        target = next(i for i in s.items if i.name_capacity >= len('Token_Edit'))
        idx = target.index
        s.setItemField(target, 'level', 2048)
        s.setItemField(target, 'seed', 1234)
        s.setItemField(target, 'amount', 77)
        s.setItemField(target, 'durability', 88.5)
        s.swapItemId(target, 'Token_Edit')
        out = s.serialize()
        assert len(out) == len(raw) and out != raw
        s2 = D.loadSave(out)
        assert s2.parser == 'rtti'
        assert s2.find_skill('height_jump_skill').value == 9
        found = [i for i in s2.items if i.index == idx]
        assert len(found) == 1
        it = found[0]
        assert it.name == 'Token_Edit'
        assert (it.chunk.level, it.chunk.seed, it.chunk.amount) == (2048, 1234, 77)
        assert it.chunk.durability == pytest.approx(88.5, rel=1e-6)
        assert s2.verify() == [] and s2.crc_ok()


def test_invalid_edits_raise_typed_errors():
    s = load(ENDGAME)
    with pytest.raises(D.EditError):
        s.setSkill('height_jump_skill', 70000)
    with pytest.raises(D.EditError):
        s.setSkill('height_jump_skill', -1)
    with pytest.raises(D.EditError):
        s.setSkill('no_such_skill_skill', 1)
    with pytest.raises(D.EditError):
        s.setItemField(0, 'level', 1 << 16)
    with pytest.raises(D.EditError):
        s.setItemField(0, 'durability', float('nan'))
    with pytest.raises(D.EditError):
        s.setItemField(0, 'counter_stats', 1)
    with pytest.raises(D.EditError):
        s.swapItemId(0, '')
    with pytest.raises(D.EditError):
        s.swapItemId(0, 'bad id with space')
    with pytest.raises(D.EditError):
        s.swapItemId(0, 'TokenSGDs')
    with pytest.raises(D.EditError):
        s.find_item(99999)
    assert s.changes == []


def test_undo_last():
    raw = ENDGAME.read_bytes()
    s = D.loadSave(raw)
    s.setSkill('height_jump_skill', 300)
    s.setItemField(0, 'level', 10)
    assert s.changes[-1]['field'] == 'level'
    undone = s.undo_last()
    assert undone['field'] == 'level'
    assert s.items[0].chunk.level == 4096
    assert len(s.changes) == 1
    s.undo_last()
    assert s.find_skill('height_jump_skill').value == 1
    assert s.changes == []
    assert s.serialize() == raw


# --------------------------------------------------------------------------- CRC fix

def test_corrupted_crc_detected_and_repaired():
    raw = ENDGAME.read_bytes()
    s = D.loadSave(raw)
    seg = next(seg for seg in s.segments if seg.type == 2)
    bad = bytearray(raw)
    bad[seg.offset + 8] ^= 0xFF                       # corrupt stored CRC only
    sb = D.loadSave(bytes(bad))
    assert not sb.crc_ok()
    probs = sb.crc_problems()
    assert len(probs) == 1 and probs[0]['offset'] == seg.offset
    assert len(sb.verify()) == 1
    # unchanged + fix_crc=False returns original bytes
    assert sb.serialize(fix_crc=False) == bytes(bad)
    fixed = sb.fixCrc()
    assert fixed == 1
    assert sb.crc_ok() and sb.verify() == []
    out = sb.serialize()
    assert len(out) == len(bad)
    s2 = D.loadSave(out)
    assert s2.verify() == []
    assert out == raw


def test_corrupted_payload_crc_detected_and_repaired():
    raw = ENDGAME.read_bytes()
    s = D.loadSave(raw)
    seg = next(seg for seg in s.segments if seg.type == 2 and seg.size > 100)
    bad = bytearray(raw)
    # flip a byte deep in the segment payload (past the inventory fields to keep parsing valid)
    bad[seg.payload_end - 1] ^= 0x01
    sb = D.loadSave(bytes(bad))
    assert not sb.crc_ok()
    assert len(sb.crc_problems()) == 1
    assert sb.fixCrc() == 1
    s2 = D.loadSave(sb.serialize())
    assert s2.crc_ok() and s2.verify() == []


# --------------------------------------------------------------------------- errors / fuzz

def test_truncated_and_random_inputs_raise_typed_errors():
    raw = ENDGAME.read_bytes()
    cases = [
        b'', b'\x00', b'abc', b'\x1f\x8b', b'\x1f\x8b\x08\x00garbage',
        bytes(random.Random(1).randrange(256) for _ in range(256)),
        raw[:len(raw) // 2],
        raw[:200],
        raw[:1000],
        gzip.compress(raw[: len(raw) // 2], mtime=0),
    ]
    for data in cases:
        with pytest.raises(D.DL2Error):
            D.loadSave(data)


def test_structured_mutations_never_hang_or_crash():
    raw = bytearray(ENDGAME.read_bytes())
    rng = random.Random(42)
    for i in range(40):
        mut = bytearray(raw)
        # mutate a few bytes near markers and random places, keep length
        for _ in range(rng.randrange(1, 6)):
            pos = rng.choice([rng.randrange(len(mut)),
                              rng.randrange(0xb8000, 0xba000)])
            mut[pos] ^= rng.randrange(1, 256)
        try:
            s = D.loadSave(bytes(mut))
            # if it parses, serialization must never raise anything but typed errors
            try:
                s.serialize()
            except D.DL2Error:
                pass
        except D.DL2Error:
            pass


def test_length_invariant_enforced():
    s = load(ENDGAME)
    s.data.extend(b'\x00')
    with pytest.raises(D.LengthInvariantError):
        s.serialize()
    problems = s.verify()
    assert any('length' in p for p in problems)


# --------------------------------------------------------------------------- CLI

def run_cli(*args):
    return subprocess.run([sys.executable, '-m', 'engine.dl2', *map(str, args)],
                          cwd=str(ROOT), capture_output=True, text=True, timeout=60)


def test_cli_inspect_verify_fix_crc(tmp_path):
    r = run_cli('inspect', ENDGAME, '--json', '--no-items')
    assert r.returncode == 0, r.stderr
    doc = json.loads(r.stdout)
    assert doc['version'] == 'EVersion::Patch18_v112'
    assert doc['crcOk'] is True
    assert len(doc['rows']) == 9

    r = run_cli('verify', GHOST)
    assert r.returncode == 0 and 'OK' in r.stdout

    # corrupt a CRC on a copy, verify returns 1, fix-crc repairs
    raw = ENDGAME.read_bytes()
    s = D.loadSave(raw)
    seg = next(x for x in s.segments if x.type == 2)
    bad = bytearray(raw)
    bad[seg.offset + 8] ^= 0x55
    bad_path = tmp_path / 'bad.sav'
    bad_path.write_bytes(bytes(bad))
    r = run_cli('verify', bad_path)
    assert r.returncode == 1 and 'INVALID' in r.stdout
    out = tmp_path / 'fixed.sav'
    r = run_cli('fix-crc', bad_path, '-o', out)
    assert r.returncode == 0, r.stdout + r.stderr
    assert out.read_bytes() == raw
    assert run_cli('verify', out).returncode == 0


def test_cli_set_skill_and_set_item(tmp_path):
    out = tmp_path / 'edit.sav'
    r = run_cli('set-skill', ENDGAME, 'height_jump_skill', 777, '-o', out)
    assert r.returncode == 0, r.stderr
    assert out.exists()
    s = D.loadSave(out.read_bytes())
    assert s.find_skill('height_jump_skill').value == 777
    assert s.verify() == []

    out2 = tmp_path / 'edit2.sav'
    r = run_cli('set-item', out, '0', 'level=12', 'seed=34', 'amount=56', 'durability=88.5',
                '--swap-id', 'Token_New', '-o', out2)
    assert r.returncode == 0, r.stderr
    s2 = D.loadSave(out2.read_bytes())
    found = [i for i in s2.items if i.name == 'Token_New']
    assert len(found) == 1
    it = found[0]
    assert (it.chunk.level, it.chunk.seed, it.chunk.amount) == (12, 34, 56)
    assert it.chunk.durability == pytest.approx(88.5, rel=1e-6)
    assert s2.verify() == []
    assert len(out2.read_bytes()) == len(ENDGAME.read_bytes())

    # too-long ID is refused with exit code 3 and no output written
    out3 = tmp_path / 'edit3.sav'
    r = run_cli('set-item', out, '0', 'id=' + 'Token_' + 'Z' * 100, '-o', out3)
    assert r.returncode == 3 and not out3.exists()


def test_cli_invalid_input_returns_typed_error(tmp_path):
    bad = tmp_path / 'junk.sav'
    bad.write_bytes(b'not a dying light save at all')
    r = run_cli('inspect', bad)
    assert r.returncode == 3
    assert 'error (' in r.stderr


def test_no_network_imports_in_core():
    src = (ROOT / 'engine' / 'dl2save.py').read_text()
    for word in ('socket', 'requests', 'urllib', 'http.client'):
        assert word not in src


def test_progression_edit_roundtrip_and_bounds():
    raw = GHOST.read_bytes()
    s = load(GHOST)
    b = D.loadSave(raw, name='ghost.sav')
    before_len = len(s.data)
    s.setProgression('parkour', level=10, points=12345)
    s.setProgression('Combat', level=20, points=200000)
    tr = next(x for x in s.buckets if x['name'] == 'Traversal')
    co = next(x for x in s.buckets if x['name'] == 'Combat')
    assert (tr['level'], tr['points']) == (10, 12345)
    assert (co['level'], co['points']) == (20, 200000)
    assert len(s.data) == before_len and s.crc_ok()
    out = s.serialize()
    s2 = D.loadSave(out, name='ghost.sav')
    tr2 = next(x for x in s2.buckets if x['name'] == 'Traversal')
    assert (tr2['level'], tr2['points']) == (10, 12345)
    # undo restores bytes and bucket view
    assert s.undo_last() is not None
    co = next(x for x in s.buckets if x['name'] == 'Combat')
    assert (co['level'], co['points']) == (25, 330500)
    # invalid bounds and read-only buckets are refused
    with pytest.raises(D.EditError):
        s.setProgression('Traversal', level=26)
    with pytest.raises(D.EditError):
        s.setProgression('Traversal', points=330501)
    with pytest.raises(D.EditError):
        s.setProgression('Exploration', level=10)


def test_weapon_preset_swap_stats_rollback_and_row_guard():
    raw = GHOST.read_bytes()
    s = D.loadSave(raw, name='ghost.sav')
    wrow = next(i for i, r in enumerate(s.rows) if r.name == 'Weapons')
    item = next(it for it in s.rows[wrow].items if it.name_capacity >= 16)
    before_name = item.name
    out = s.applyWeaponPreset((wrow, s.rows[wrow].items.index(item)), 'wpn_2hs_i_fpp_r6')
    assert out.name == 'wpn_2hs_i_fpp_r6'
    assert (out.chunk.level, out.chunk.seed, out.chunk.durability) == (5519, 22352, 250.0)
    assert s.crc_ok() and len(s.data) == len(s.original_body)
    # roundtrip through serialization
    s2 = D.loadSave(s.serialize(), name='ghost.sav')
    it2 = s2.rows[wrow].items[s.rows[wrow].items.index(item)]
    assert it2.name == 'wpn_2hs_i_fpp_r6' and it2.chunk.level == 5519
    # failed swap rolls back completely
    snapshot = bytes(s.data)
    with pytest.raises(D.ItemIdTooLongError):
        s.applyWeaponPreset((wrow, s.rows[wrow].items.index(item)), 'wpn_1hs_mach_s_fpp_r6_dukes_extra_long')
    assert bytes(s.data) == snapshot
    # only the Weapons row is accepted
    other = next(i for i, r in enumerate(s.rows) if r.name != 'Weapons' and r.items)
    with pytest.raises(D.EditError):
        s.applyWeaponPreset((other, 0), 'wpn_2hs_i_fpp_r6')


def test_katana_preset_swap_level_seed_durability_cap():
    raw = GHOST.read_bytes()
    s = D.loadSave(raw, name='ghost.sav')
    wrow = next(i for i, r in enumerate(s.rows) if r.name == 'Weapons')
    cands = [(i, it) for i, it in enumerate(s.rows[wrow].items) if it.name_capacity >= 26]
    assert cands, 'sample must have a capacity >= 26 weapon'
    si, item = cands[0]
    for wid in ('wpn_15hs_m_fpp_wisekatana', 'wpn_15hs_b_fpp_redkatana'):
        if len(wid) > item.name_capacity:
            continue
        out = s.applyWeaponPreset((wrow, si), wid)
        assert out.name == wid and out.chunk.level == 5519
        assert out.chunk.seed == 22352 and out.chunk.durability == 250.0
        assert s.crc_ok() and len(s.data) == len(s.original_body)
        break


def test_inhibitors_bucket_edits_health_stamina_points():
    s = D.loadSave(GHOST.read_bytes(), name='ghost.sav')
    b = next(x for x in s.buckets if x['name'] == 'Inhibitors')
    assert (b['level'], b['points']) == (157, 156)
    s.setProgression('inhibitors', points=40)
    b = next(x for x in s.buckets if x['name'] == 'Inhibitors')
    assert (b['level'], b['points']) == (41, 40)
    s.setProgression('inhibitors', level=60)
    b = next(x for x in s.buckets if x['name'] == 'Inhibitors')
    assert (b['level'], b['points']) == (60, 59)
    s.setProgression('inhibitors', points=156)
    b = next(x for x in s.buckets if x['name'] == 'Inhibitors')
    assert (b['level'], b['points']) == (157, 156)
    assert s.crc_ok() and len(s.data) == len(s.original_body)
    s2 = D.loadSave(s.serialize(), name='ghost.sav')
    assert next(x for x in s2.buckets if x['name'] == 'Inhibitors')['points'] == 156
    with pytest.raises(D.EditError):
        s.setProgression('inhibitors', points=157)
    with pytest.raises(D.EditError):
        s.setProgression('inhibitors', level=100, points=50)


def test_legendpoints_bucket_edit_bounds_and_roundtrip():
    s = D.loadSave(GHOST.read_bytes(), name='ghost.sav')
    b = next(x for x in s.buckets if x['name'] == 'LegendPoints')
    assert b['level'] == 250
    s.setProgression('legend', level=300, points=11118000)
    b = next(x for x in s.buckets if x['name'] == 'LegendPoints')
    assert (b['level'], b['points']) == (300, 11118000)
    assert s.crc_ok() and len(s.data) == len(s.original_body)
    s2 = D.loadSave(s.serialize(), name='ghost.sav')
    assert next(x for x in s2.buckets if x['name'] == 'LegendPoints')['level'] == 300
    with pytest.raises(D.EditError):
        s.setProgression('LegendPoints', level=301, points=0)
    with pytest.raises(D.EditError):
        s.setProgression('LegendPoints', level=1, points=11118001)
