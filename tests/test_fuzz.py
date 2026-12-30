"""Fuzz smoke for the DL2 parser: random/truncated/mutated inputs never crash or hang."""
from __future__ import annotations

import gzip
import random
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import dl2save as D  # noqa: E402

SAMPLES = [ROOT / 'vendor' / 'dl2-save-editor' / 'samples' / n
           for n in ('endgame.sav', 'ghost.sav', 'christmas.sav')]


def _check_parse_or_typed(data: bytes):
    try:
        s = D.loadSave(data)
    except D.DL2Error:
        return
    # If it parsed, the public view and serialization must stay typed and length-safe
    assert isinstance(s.version, str)
    d = s.to_dict(include_items=False)
    assert 'segments' in d and 'rows' in d
    try:
        out = s.serialize()
    except D.DL2Error:
        return
    if s.modified():
        assert len(out) > 0


def test_fuzz_random_bytes():
    rng = random.Random(20261230)
    for _ in range(30):
        n = rng.randrange(0, 400)
        _check_parse_or_typed(bytes(rng.randrange(256) for _ in range(n)))
    for _ in range(5):
        blob = bytes(rng.randrange(256) for _ in range(128))
        _check_parse_or_typed(b'\x1f\x8b\x08\x00' + blob)  # gzip magic + garbage
        _check_parse_or_typed(b'\xff\xff\xff\xff\x00\x00\x00\x00' + blob)


def test_fuzz_truncations():
    for path in SAMPLES:
        raw = path.read_bytes()
        for cut in (0, 1, 7, 8, 15, 64, 256, len(raw) // 4, len(raw) // 2, len(raw) - 1):
            _check_parse_or_typed(raw[:cut])
        # gzip stream cut short
        gz = gzip.compress(raw[: max(1, len(raw) // 4)], mtime=0)
        _check_parse_or_typed(gz[: len(gz) // 2])


def test_fuzz_mutations():
    rng = random.Random(1337)
    for path in SAMPLES:
        raw = bytearray(path.read_bytes())
        n = len(raw)
        for _ in range(7):
            mut = bytearray(raw)
            for _ in range(rng.randint(1, 10)):
                region = rng.choice((0, 1, 2, 3))
                if region == 0:
                    pos = rng.randrange(0, min(1024, n))
                elif region == 1:
                    pos = rng.randrange(0, n)
                elif region == 2:
                    pos = rng.randrange(max(0, n - 4096), n)
                else:
                    # hit an SGDD/SGDS header area
                    pos = rng.choice([m for m in (raw.find(b'SGDD', 0), raw.find(b'SGDS', 0), raw.find(b'Skills::SkillInstance', 0))
                                      if m >= 0] or [0])
                    pos = min(n - 1, pos + rng.randrange(0, 32))
                mut[pos] = rng.randrange(256)
            _check_parse_or_typed(bytes(mut))


def test_fuzz_gzip_framing_preserved():
    raw = SAMPLES[0].read_bytes()
    gz = gzip.compress(raw, mtime=0)
    s = D.loadSave(gz)
    s.setSkill('height_jump_skill', 4)
    out = s.serialize()
    assert out[:2] == b'\x1f\x8b'
    body = gzip.decompress(out)
    assert len(body) == len(raw)
    s2 = D.loadSave(out)
    assert s2.verify() == []
