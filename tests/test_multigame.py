"""Multi-game support: Dying Light 1 and Dying Light: The Beast (SGD) parsers + app dispatch."""
from __future__ import annotations

import gzip
import json
import struct
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import dl1save, dl2app, dl2save, gameformats, sgdsave  # noqa: E402


# ---------------------------------------------------------------- DL1 synthetic save
def _text(d: bytearray, s: str) -> None:
    d.extend(struct.pack('<H', len(s)))
    d.extend(s.encode())


def _dl1_item(d: bytearray, name: str, count: int, cond: float, ammo: int, ups=()) -> None:
    d.extend(struct.pack('<I', 453))
    _text(d, name)
    _text(d, 'None')
    d.extend(b'\x00' * 8 + struct.pack('<I', 1234))
    d.extend(struct.pack('<i', count) + struct.pack('<f', cond) + b'\x00' * 8)
    d.extend(struct.pack('<i', ammo) + struct.pack('<I', len(ups)))
    for u in ups:
        _text(d, u)
    d.extend(b'\x00\x00\xff\xff\xff\xff')


def make_dl1(level: int = 2) -> bytes:
    d = bytearray(b'\xff\xff\xff\xff\x00\x00\x00\x00')
    names = ['None', 'Runner', 'Fighter', 'Status', 'Reputation', 'Legend', 'Driver']
    for n in names:
        d.extend(struct.pack('<H', len(n)) + n.encode() + struct.pack('<I', level))
    d.extend(struct.pack('<I', 5))
    for n in names[1:]:
        d.extend(struct.pack('<H', len(n)) + n.encode())
        d.extend(struct.pack('<H', 1) + struct.pack('<H', level))
        d.extend(struct.pack('<d', 11138.4) + struct.pack('<I', 3202))
    d.extend(b'\xff' * (1200 - len(d)))
    for money in (176_911, 0):
        d.extend(struct.pack('<II', 71, 2))
        _dl1_item(d, 'Melee_MacheteALegendary1', 1, 49.0, -1, ('Craft_Upgrade_DamL2',))
        _dl1_item(d, 'Firearm_PistolBGenSpecial', 15, -1.0, 43)
        d.extend(struct.pack('<IIII', 71, 0, 1, 2))
        _dl1_item(d, 'Craft_MetalScrap', 10, -1.0, -1)
        _dl1_item(d, 'ZZZZ3_Component_NutsBolts', 3, -1.0, -1)
        d.extend(struct.pack('<IIIIIIIII', 2, 1, 43, 73, 9, 2, 377, 402, 33))
        d.extend(struct.pack('<I', money) + struct.pack('<II', 0, 40) + struct.pack('<I', 0))
    return bytes(d)


# ---------------------------------------------------------------- Beast/SGD synthetic save
def make_sgd(*, wrap_segment: bool = False) -> bytes:
    d = bytearray()
    classes = [
        ('Savegame::Inventory::Group', [('m_Type', 0x14), ('m_ItemContainers', 0x56), ('m_Cash', 5)]),
        ('Savegame::Inventory::ItemContainer', [('m_Type', 0x14), ('m_Items', 0x56)]),
        ('Savegame::Inventory::Item', [('m_SlotId', 3), ('m_Id', 0x55), ('m_Count', 5), ('m_Condition', 9), ('m_RepairsDone', 5)]),
        ('Savegame::Inventory::ItemId', [('m_Id', 5), ('m_NameId', 0x0c)]),
        ('Skills::SkillInstance', [('m_NameId', 0x0c), ('m_SkillLevel', 3), ('m_SkillSlot', 2)]),
        ('Buffs::BuffInstance', [('m_NameId', 0x0c), ('m_StackCount', 5)]),
    ]
    for i, (name, fields) in enumerate(classes):
        b = bytearray(struct.pack('<I', i) + b'\x00' * 8)
        _text(b, name)
        b.extend(struct.pack('<I', len(fields)))
        for f, ty in fields:
            _text(b, f)
            b.extend(struct.pack('<H', ty))
        d.extend(b'SGDd\x01\x00\x00\x00' + struct.pack('<I', len(b)) + b)

    def obj(oid: int, cls: int, fields: bytes) -> None:
        d.extend(b'SGDs\x01\x00\x00\x00' + struct.pack('<I', 16 + len(fields)))
        d.extend(struct.pack('<Q', oid) + struct.pack('<I', cls) + b'\x00' * 4 + fields)

    def kind(s: str) -> bytes:
        b = bytearray(struct.pack('<I', 1))
        _text(b, s)
        return bytes(b)

    def refs(ids) -> bytes:
        return struct.pack('<I', len(ids)) + b''.join(struct.pack('<Q', x) for x in ids)

    for n, name, cash, items in [(1, 'Main', 500, [100, 101, 102]), (2, 'Storage', 0, [103])]:
        obj(n, 0, kind(name) + refs([10 + n]) + struct.pack('<i', cash))
        obj(10 + n, 1, kind('Items') + refs(items))
    for n, name, count, cond in [(100, 'Craft_Scrap', 12, -1.0), (101, 'wpn_1hs_mach_g_fpp_r18', 1, 34.0),
                                 (102, 'Potion_Antizine_Upgrade8', 3, -1.0), (103, 'Plant_Honey', 5, -1.0)]:
        item = struct.pack('<H', 3) + struct.pack('<Q', n + 100) + struct.pack('<i', count)
        item += struct.pack('<f', cond) + struct.pack('<i', 0)
        obj(n, 2, item)
        idb = bytearray(struct.pack('<i', 7))
        _text(idb, name)
        obj(n + 100, 3, bytes(idb))
    sk = bytearray()
    _text(sk, 'dash')
    sk += struct.pack('<H', 1) + struct.pack('<H', 0)
    obj(300, 4, bytes(sk))
    bf = bytearray()
    _text(bf, 'dash_skill')
    bf += struct.pack('<i', 1)
    obj(301, 5, bytes(bf))
    body = bytes(d)
    if wrap_segment:
        hdr = b'SGDD' + struct.pack('<IQI', 2, dl2save.crc64(body), len(body))
        return hdr + body
    return body


# ---------------------------------------------------------------- tests
def test_dl1_parse_edit_undo_roundtrip_gzip_and_raw():
    raw = make_dl1()
    for payload, gz in ((raw, False), (gzip.compress(raw, mtime=0), True)):
        save = dl1save.loadSave(payload)
        assert save.game == 'dl1' and save.gzipped is gz
        paths = {f['path']: f['value'] for f in save.to_dict()['fields']}
        assert paths['Player/Money'] == 176_911
        assert paths['Skill trees/Agility'] == 2
        assert paths['Weapons/Machete A Legendary1/Condition'] == 49.0
        assert paths['Weapons/Pistol B Gen Special/Rounds loaded'] == 15
        assert paths['Backpack/Metal Scrap/Count'] == 10
        assert save.serialize() == payload  # unchanged is byte-identical

        save.setField('Player/Money', 500_000)
        save.setField('Weapons/Machete A Legendary1/Condition', 120.0)
        save.setField('Backpack/Metal Scrap/Count', 400)
        save.setField('Ammo/Pistol ammo (43)', 200)
        save.setField('Skill trees/Agility', 25)
        save.setField('Experience/Agility', 9000)
        assert len(save.changes) == 6 and save.crc_ok()
        out = save.serialize()
        body = gzip.decompress(out) if gz else out
        assert len(body) == len(raw)
        again = dl1save.loadSave(out)
        vals = {f['path']: f['value'] for f in again.to_dict()['fields']}
        assert vals['Player/Money'] == 500_000 and vals['Skill trees/Agility'] == 25
        assert vals['Backpack/Metal Scrap/Count'] == 400 and vals['Ammo/Pistol ammo (43)'] == 200
        # every copy of the skill level was updated (summary + player)
        assert body.count(struct.pack('<H', 25)) >= 2

        undone = save.undo_last()
        assert undone['target'] == 'Experience/Agility' and len(save.changes) == 5
        # bounds guard
        with pytest.raises(dl1save.EditError):
            save.setField('Skill trees/Agility', 26)
        with pytest.raises(dl1save.EditError):
            save.setField('Player/Money', -1)


def test_sgd_beast_parse_edit_crc_roundtrip():
    for wrap in (False, True):
        body = make_sgd(wrap_segment=wrap)
        payload = gzip.compress(body, mtime=0) if wrap else body
        save = sgdsave.loadSave(payload)
        assert save.game == 'beast' and save.gzipped is wrap
        fields = {f['path']: f['value'] for f in save.to_dict()['fields']}
        assert fields['Player/Cash'] == 500
        assert fields['Crafting parts/Scrap/Count'] == 12
        assert fields['Weapons/One-handed Machete G, rank 18/Condition'] == 34.0
        assert fields['Items/Potion Antizine, upgrade 8/Count'] == 3
        assert fields['Stash/Honey/Count'] == 5
        assert fields['Skills/dash/SkillLevel'] == 1
        assert save.crc_ok()
        assert save.serialize() == payload

        save.setField('Player/Cash', 99_999)
        save.setField('Crafting parts/Scrap/Count', 999)
        save.setField('Weapons/One-handed Machete G, rank 18/Condition', 120.0)
        save.setField('Skills/dash/SkillLevel', 3)
        out = save.serialize()
        assert len(gzip.decompress(out) if wrap else out) == len(body)
        again = sgdsave.loadSave(out)
        assert again.crc_ok()
        vals = {f['path']: f['value'] for f in again.to_dict()['fields']}
        assert vals['Player/Cash'] == 99_999
        assert vals['Crafting parts/Scrap/Count'] == 999
        assert vals['Skills/dash/SkillLevel'] == 3
        # skill buff copy mirrored the skill level
        assert struct.pack('<i', 3) in (gzip.decompress(out) if wrap else out)[-8:]
        with pytest.raises(sgdsave.EditError):
            save.setField('Crafting parts/Scrap/Count', 1000)
        save.undo_last()
        assert len(save.changes) == 3


def test_gameformats_detects_all_three_games():
    assert gameformats.detect_game(make_dl1()) == 'dl1'
    assert gameformats.detect_game(gzip.compress(make_dl1(), mtime=0)) == 'dl1'
    assert gameformats.detect_game(make_sgd()) == 'beast'
    ghost = ROOT / 'vendor/dl2-save-editor/samples/ghost.sav'
    assert gameformats.detect_game(ghost.read_bytes()) == 'dl2'
    assert gameformats.loadSave(make_dl1()).game == 'dl1'
    assert gameformats.loadSave(make_sgd()).game == 'beast'
    assert gameformats.loadSave(ghost.read_bytes()).game == 'dl2'
    assert gameformats.game_for_title('PPSA24003') == 'beast'
    assert gameformats.game_for_title('PPSA02261') == 'dl2'


def test_inspect_decrypted_recognises_dl1_and_beast(tmp_path):
    (tmp_path / 'sdimg_DATA').mkdir()
    (tmp_path / 'sdimg_DATA/save_main_0.sav').write_bytes(gzip.compress(make_sgd(), mtime=0))
    layout = dl2app.inspect_decrypted(tmp_path)
    prog = [p for p in layout['progress'] if p.get('parsed')]
    assert len(prog) == 1 and prog[0]['game'] == 'beast' and prog[0]['parser'] == 'sgd-beast'
    assert prog[0]['fields'] > 0

    d1 = tmp_path / 'dl1dir'
    d1.mkdir()
    (d1 / 'save_coop_0.sav').write_bytes(gzip.compress(make_dl1(), mtime=0))
    layout = dl2app.inspect_decrypted(d1)
    prog = [p for p in layout['progress'] if p.get('parsed')]
    assert len(prog) == 1 and prog[0]['game'] == 'dl1' and prog[0]['parser'] == 'dl1'


@pytest.fixture()
def app(tmp_path, monkeypatch):
    from engine import credstore
    monkeypatch.setattr(credstore, '_keyring_get', lambda: None)
    monkeypatch.setattr(credstore, '_secret_tool', lambda *a, **k: None)
    monkeypatch.setattr(credstore, '_mac_security', lambda *a, **k: None)
    monkeypatch.delenv('GARLICSAVES_WORKER_KEY', raising=False)
    monkeypatch.delenv('GARLICSAVES_INSTALLATION_ID', raising=False)
    httpd = dl2app.make_server('127.0.0.1', 0, tmp_path / 'data')
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = 'http://127.0.0.1:%d' % port
    try:
        yield base, tmp_path / 'data'
    finally:
        httpd.shutdown()
        httpd.server_close()
        dl2app.OPEN['session'] = None
        dl2app.OPEN['save'] = None


def _post(base, path, obj=None, raw=None):
    data = raw if raw is not None else json.dumps(obj or {}).encode()
    headers = {'Content-Type': 'application/octet-stream' if raw is not None else 'application/json'}
    req = urllib.request.Request(base + path, data=data, headers=headers, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_app_pc_open_dl1_and_beast_field_editing(app):
    base, data = app
    # DL1 PC save
    st, res = _post(base, '/api/pc/open?name=dl1_save.sav', raw=gzip.compress(make_dl1(), mtime=0))
    assert st == 200, res
    assert res['open']['game'] == 'dl1' and res['open']['fields'] > 10
    st, ss = _post(base, '/api/save/field', {'path': 'Player/Money', 'value': 999})
    assert st == 200, ss
    assert ss['open']['changes'] == 1
    st, ss = _post(base, '/api/save/apply', {})
    assert st == 200, ss
    with urllib.request.urlopen(base + '/api/save/download', timeout=30) as r:
        assert r.status == 200 and len(r.read()) > 100
    # DL2-only endpoint clears guard for other games
    st, err = _post(base, '/api/save/skill', {'kind': 'base', 'name': 'x', 'value': 1})
    assert st == 400 and err['error'] == 'wrong_game'

    # Beast PC save
    st, res = _post(base, '/api/pc/open?name=beast.sav', raw=gzip.compress(make_sgd(wrap_segment=True), mtime=0))
    assert st == 200, res
    assert res['open']['game'] == 'beast' and res['open']['fields'] > 5
    st, ss = _post(base, '/api/save/field', {'path': 'Player/Cash', 'value': 123456})
    assert st == 200, ss
    assert next(f for f in ss['save']['fields'] if f['path'] == 'Player/Cash')['value'] == 123456
    assert ss['open']['crcOk'] is True
    st, ss = _post(base, '/api/save/apply', {})
    assert st == 200 and ss['open']['modified'] is True


class _FakePs4Client:
    signed_in = True
    username = 'tester'
    key_source = 'test'
    g = None

    def __init__(self, decrypted: bytes):
        self.decrypted = decrypted
        self.calls = []

    def decryptImage(self, image_path, out_dir, companion=None, platform='ps5', **kw):
        self.calls.append(('decrypt', str(image_path), str(companion), platform))
        assert platform == 'ps4' and companion is not None
        top = Path(out_dir) / 'decrypted-root'
        top.mkdir(parents=True, exist_ok=True)
        (top / 'save_0.sav').write_bytes(self.decrypted)
        return top

    def encryptFilesToDir(self, files, account_id, out_dir, platform='ps4', **kw):
        self.calls.append(('encrypt', account_id, platform))
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / 'save_0.sav').write_bytes(b'encrypted-image')
        (out_dir / 'save_0.sav.bin').write_bytes(b'sealed-key')
        return sorted(out_dir.iterdir())


def test_ps4_pair_decrypt_edit_encrypt_flow(app):
    base, data = app
    fake = _FakePs4Client(gzip.compress(make_dl1(), mtime=0))
    dl2app.CLIENT['c'] = fake
    token = 'tokentest1'
    st, r1 = _post(base, f'/api/ps4/upload?token={token}&role=image&name=save_0.sav', raw=b'IMAGE')
    assert st == 200 and r1['role'] == 'image'
    st, r2 = _post(base, f'/api/ps4/upload?token={token}&role=bin&name=save_0.sav.bin', raw=b'BIN')
    assert st == 200 and r2['role'] == 'bin'
    st, res = _post(base, '/api/ps4/start', {'token': token, 'accountId': '0011223344556677'})
    assert st == 200, res
    import time
    for _ in range(100):
        with urllib.request.urlopen(base + '/api/state', timeout=10) as r:
            stt = json.loads(r.read())
        if not stt['ps4']['running']:
            break
        time.sleep(0.05)
    assert stt['ps4']['stage'] == 'done', stt['ps4']
    assert stt['open']['source'] == 'ps4' and stt['open']['game'] == 'dl1'
    assert stt['open']['accountId'] == '0011223344556677'
    sid = stt['open']['sessionId']
    sess = data / 'library' / sid
    assert (sess / 'original' / 'ps4' / 'save_0.sav').read_bytes() == b'IMAGE'
    assert (sess / 'original' / 'ps4' / 'save_0.sav.bin').read_bytes() == b'BIN'
    assert fake.calls[0][3] == 'ps4'

    st, ss = _post(base, '/api/save/field', {'path': 'Player/Money', 'value': 4242})
    assert st == 200, ss
    st, ss = _post(base, '/api/save/apply', {})
    assert st == 200 and ss['open']['modified'] is True
    st, res = _post(base, '/api/ps4/prepare', {'sessionId': sid, 'accountId': '0011223344556677'})
    assert st == 200, res
    for _ in range(100):
        with urllib.request.urlopen(base + '/api/state', timeout=10) as r:
            stt = json.loads(r.read())
        if stt['send']['stage'] != 'preparing':
            break
        time.sleep(0.05)
    assert stt['send']['stage'] == 'prepared', stt['send']
    assert stt['send']['platform'] == 'ps4' and stt['send']['encrypted'] is True
    assert set(stt['send']['outputFiles']) == {'save_0.sav', 'save_0.sav.bin'}
    assert fake.calls[-1] == ('encrypt', '0011223344556677', 'ps4')
    # reopening the library session reuses the prepared output
    st, res = _post(base, '/api/library/load', {'id': sid})
    assert st == 200 and res['send']['stage'] == 'prepared' and res['send']['platform'] == 'ps4'


def test_ps4_prepare_requires_account_and_edits(app):
    base, data = app
    fake = _FakePs4Client(gzip.compress(make_sgd(), mtime=0))
    dl2app.CLIENT['c'] = fake
    token = 'tokentest2'
    _post(base, f'/api/ps4/upload?token={token}&role=image&name=save_main_0.sav', raw=b'IMG')
    _post(base, f'/api/ps4/upload?token={token}&role=bin&name=save_main_0.sav.bin', raw=b'BIN')
    st, _ = _post(base, '/api/ps4/start', {'token': token})
    import time
    for _ in range(100):
        with urllib.request.urlopen(base + '/api/state', timeout=10) as r:
            stt = json.loads(r.read())
        if not stt['ps4']['running']:
            break
        time.sleep(0.05)
    assert stt['ps4']['stage'] == 'done' and stt['open']['game'] == 'beast'
    sid = stt['open']['sessionId']
    st, err = _post(base, '/api/ps4/prepare', {'sessionId': sid})
    assert st == 400 and err['error'] == 'account_unknown'
    st, ss = _post(base, '/api/save/field', {'path': 'Player/Cash', 'value': 777})
    assert st == 200, ss
    st, ss = _post(base, '/api/save/apply', {})
    st, res = _post(base, '/api/ps4/prepare', {'sessionId': sid, 'accountId': '0011223344556677'})
    assert st == 200, res
    for _ in range(100):
        with urllib.request.urlopen(base + '/api/state', timeout=10) as r:
            stt = json.loads(r.read())
        if stt['send']['stage'] != 'preparing':
            break
        time.sleep(0.05)
    assert stt['send']['stage'] == 'prepared' and stt['send']['encrypted'] is True
