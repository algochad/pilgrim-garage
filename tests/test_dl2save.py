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
    assert len(s.base_skills) == 68
    assert len(s.legend_skills) == 10
    assert len(s.unlockables) == 1173
    assert [(r.name, len(r.items)) for r in s.rows] == [
        ('Tokens/Tickets', 7), ('Equipment', 37), ('Outfits/Craftresources', 103),
        ('Weapons', 4), ('Consumables', 16), ('Weapons', 13), ('Ammunition', 9)]
    assert len(s.items) == 189
    item = s.items[0]
    assert item.name == 'Chapter2_Regular_Mission_Ticket'
    assert item.size == 35
    assert (item.chunk.level, item.chunk.seed, item.chunk.amount) == (3072, 7312, 999999)
    assert item.chunk.durability == pytest.approx(149.0)
    assert all(isinstance(sk.value, int) and 0 <= sk.value <= 0xFFFF
               for sk in s.base_skills + s.legend_skills)
    assert s.find_skill('height_jump_skill').value == 255


def test_parse_patch20_samples_skill_unlock_segments():
    for path, ver in ((GHOST, 'EVersion::Patch20_v116'), (CHRISTMAS, 'EVersion::Patch20_v116')):
        s = D.loadSave(path.read_bytes())
        assert s.version == ver
        assert len(s.base_skills) > 0 and len(s.legend_skills) > 0
        assert len(s.unlockables) > 1000
        assert len(s.segments) == 50
        assert all(seg.type == 1 for seg in s.segments)
        # The reference parser's fixed 41-byte chunk header does not match these Patch20
        # samples (its indicator check rejects them); we report no rows rather than guessing.
        assert s.rows == []
        assert s.verify() == []


# --------------------------------------------------------------------------- edits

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
    capacity = target.size - 4
    # too long -> typed error, nothing changes
    with pytest.raises(D.ItemIdTooLongError):
        s.swapItemId(0, 'Token_' + 'X' * capacity)  # valid ID, too long
    assert s.changes == [] and s.serialize() == raw
    # fitting shorter ID -> in place, zero padded, stats preserved, re-parse works
    s.setItemField(0, 'level', 55)
    s.setItemField(0, 'amount', 7)
    s.swapItemId(0, 'Token_Short')
    out = s.serialize()
    assert len(out) == len(raw)
    s2 = D.loadSave(out)
    assert s2.items[0].name == 'Token_Short'
    assert s2.items[0].index == target.index and s2.items[0].size == target.size
    assert s2.items[0].chunk.level == 55 and s2.items[0].chunk.amount == 7
    assert [(r.name, len(r.items)) for r in s2.rows] == [(r.name, len(r.items)) for r in s.rows]
    assert [(i.name, i.index) for i in s2.items] == [('Token_Short', target.index)] + \
        [(i.name, i.index) for i in s.items[1:]]
    assert s2.verify() == []
    # full-capacity ID (same size) also fits
    s3 = D.loadSave(raw)
    full = 'Y' * (capacity - 1) + '_'
    s3.swapItemId(0, full)
    s4 = D.loadSave(s3.serialize())
    assert s4.items[0].name == full
    assert s4.verify() == []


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
    assert s.items[0].chunk.level == 3072
    assert len(s.changes) == 1
    s.undo_last()
    assert s.find_skill('height_jump_skill').value == 255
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
    assert len(doc['rows']) == 7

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
    it = s2.items[0]
    assert it.name == 'Token_New'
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
