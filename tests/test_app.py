"""Phase 3/5 app-shell API tests using the local HTTP server (PC mode + guards; no PS5 needed)."""
from __future__ import annotations

import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import dl2app, dl2save  # noqa: E402

ENDGAME = ROOT / 'vendor' / 'dl2-save-editor' / 'samples' / 'endgame.sav'
GHOST = ROOT / 'vendor' / 'dl2-save-editor' / 'samples' / 'ghost.sav'


@pytest.fixture(autouse=True)
def _isolated_credentials(monkeypatch):
    """Never read the developer's real OS keychain / env credentials during tests."""
    from engine import credstore
    monkeypatch.setattr(credstore, '_keyring_get', lambda: None)
    monkeypatch.setattr(credstore, '_secret_tool', lambda *a, **k: None)
    monkeypatch.setattr(credstore, '_mac_security', lambda *a, **k: None)
    monkeypatch.delenv('GARLICSAVES_WORKER_KEY', raising=False)
    monkeypatch.delenv('GARLICSAVES_INSTALLATION_ID', raising=False)


@pytest.fixture()
def app(tmp_path):
    httpd = dl2app.make_server('127.0.0.1', 0, tmp_path / 'data')
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    base = 'http://127.0.0.1:%d' % port
    try:
        yield base, tmp_path / 'data'
    finally:
        httpd.shutdown()
        httpd.server_close()
        # clear module state for the next test
        dl2app.OPEN['session'] = None
        dl2app.OPEN['save'] = None
        dl2app.CLIENT['c'] = None
        dl2app.RELAY['r'] = None


def get(base, path):
    with urllib.request.urlopen(base + path, timeout=30) as r:
        return r.status, r.headers, r.read()


def post_json(base, path, obj=None):
    data = json.dumps(obj if obj is not None else {}).encode()
    req = urllib.request.Request(base + path, data=data, headers={'Content-Type': 'application/json'}, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def post_bytes(base, path, data):
    req = urllib.request.Request(base + path, data=data, headers={'Content-Type': 'application/octet-stream'}, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_index_state_and_safety(app):
    base, data = app
    st, hdr, body = get(base, '/')
    assert st == 200 and b'PILGRIM' in body
    st, hdr, js = get(base, '/ui/i18n.js')
    assert st == 200 and b'riskNotice' in js
    st, hdr, js = get(base, '/ui/app.js')
    assert st == 200 and b'api/save/skill' in js
    st, hdr, raw = get(base, '/api/state')
    state = json.loads(raw)
    assert state['appName'] == 'Pilgrim Garage' and state['version']
    assert state['signedIn'] is False
    assert state['stage'] == 'idle'
    assert any('garlicsaves.com' in x['dest'] for x in state['whatLeaves'])
    assert 'Nothing else' in [x['dest'] for x in state['whatLeaves']]
    assert 'Based on Save Garage by NotHGM (https://github.com/NotHGM/save-garage)' in state['credits']
    assert 'not the official one' in state['credits']
    st, hdr, raw = get(base, '/api/safety')
    safety = json.loads(raw)
    assert safety['whatLeaves'] and 'License' not in json.dumps(safety)


def test_pc_open_edit_apply_export(app):
    base, data = app
    raw = ENDGAME.read_bytes()
    st, res = post_bytes(base, '/api/pc/open?name=endgame.sav', raw)
    assert st == 200, res
    meta = res['open']
    assert meta['source'] == 'pc' and meta['version'] == 'EVersion::Patch18_v112'
    assert meta['parser'] == 'rtti' and meta['crcOk'] is True
    assert meta['items'] == 457

    st, _hdr, js = get(base, '/api/state')
    state = json.loads(js)
    assert len(state['library']) == 1
    sid = state['library'][0]['id']
    assert sid.startswith('pc-')
    orig = data / 'library' / sid / 'original' / 'endgame.sav'
    assert orig.read_bytes() == raw          # untouched original kept

    st, _h, ss = get(base, '/api/save/state')
    assert st == 200
    save = json.loads(ss)['save']
    assert len(save['rows']) == 9
    item = save['rows'][0]['items'][0]
    ref = [0, 0]
    idx = item['index']
    name = item['name']

    # edit skill, item fields, swap ID
    st, ss = post_json(base, '/api/save/skill', {'kind': 'base', 'name': 'height_jump', 'value': 123})
    assert st == 200, ss
    st_sk = json.loads(get(base, '/api/save/state')[2])['save']['baseSkills']
    assert next(sk for sk in st_sk if sk['name'] == 'height_jump')['value'] == 123
    st, ss = post_json(base, '/api/save/item', {'ref': ref, 'field': 'level', 'value': 2048})
    assert st == 200, ss
    st, ss = post_json(base, '/api/save/item', {'ref': ref, 'field': 'seed', 'value': 777})
    assert st == 200, ss
    st, ss = post_json(base, '/api/save/item', {'ref': ref, 'field': 'amount', 'value': 55})
    assert st == 200, ss
    st, ss = post_json(base, '/api/save/item', {'ref': ref, 'field': 'durability', 'value': 90.0})
    assert st == 200, ss
    # undo one field, then redo it
    st, ss = post_json(base, '/api/save/undo', {})
    assert st == 200 and len(ss['save']['changes']) == 4
    st, ss = post_json(base, '/api/save/item', {'ref': ref, 'field': 'durability', 'value': 90.0})
    assert st == 200
    new_id = 'Token_Api' if item['nameCapacity'] >= len('Token_Api') else 'T_1'
    st, ss = post_json(base, '/api/save/item', {'ref': ref, 'field': 'id', 'value': new_id})
    assert st == 200, ss
    assert ss['open']['modified'] is True

    # apply (writes edited file) and export via download
    st, ss = post_json(base, '/api/save/apply', {})
    assert st == 200, ss
    assert ss['send']['stage'] == 'applied'
    edited_path = data / 'library' / sid / 'edited' / 'endgame.sav'
    assert edited_path.is_file() and len(edited_path.read_bytes()) == len(raw)
    st, hdr, out = get(base, '/api/save/download')
    assert st == 200 and 'attachment' in hdr.get('Content-Disposition', '')
    assert len(out) == len(raw)
    s2 = dl2save.loadSave(out)
    assert s2.parser == 'rtti' and s2.verify() == []
    assert s2.find_skill('height_jump').value == 123
    found = [i for i in s2.items if i.index == idx]
    assert len(found) == 1
    it = found[0]
    assert it.name == new_id
    assert (it.chunk.level, it.chunk.seed, it.chunk.amount) == (2048, 777, 55)
    assert it.chunk.durability == pytest.approx(90.0, rel=1e-6)
    assert orig.read_bytes() == raw          # still untouched
    # library entry updated
    state = json.loads(get(base, '/api/state')[2])
    entry = state['library'][0]
    assert entry['edited'] is True and entry['changes']


def test_pc_open_patch20_latest_save(app):
    base, data = app
    raw = GHOST.read_bytes()
    st, res = post_bytes(base, '/api/pc/open?name=ghost.sav', raw)
    assert st == 200, res
    meta = res['open']
    assert meta['version'] == 'EVersion::Patch20_v116' and meta['parser'] == 'rtti'
    assert meta['items'] == 1146
    assert {b['name'] for b in meta['buckets']} >= {'LegendPoints'}
    st, ss = post_json(base, '/api/save/skill', {'kind': 'base', 'name': 'height_jump', 'value': 5})
    assert st == 200, ss
    st, ss = post_json(base, '/api/save/apply', {})
    assert st == 200
    out = get(base, '/api/save/download')[2]
    s2 = dl2save.loadSave(out)
    assert s2.find_skill('height_jump').value == 5 and s2.verify() == []


def test_invalid_pc_input_and_guards(app):
    base, data = app
    st, res = post_bytes(base, '/api/pc/open?name=junk.sav', b'this is not a save')
    assert st == 400 and res['error'] == 'invalid_save'
    state = json.loads(get(base, '/api/state')[2])
    assert state['library'] == []
    assert not (data / 'library.json').exists() or json.loads((data / 'library.json').read_text()) == []

    # send guards
    st, res = post_json(base, '/api/send/start', {})
    assert st == 400 and res['error'] == 'delete_not_confirmed'
    st, res = post_json(base, '/api/send/start', {'deleteConfirmed': True})
    assert st == 400
    st, res = post_json(base, '/api/send/prepare', {})
    assert st == 400 and res['error'] == 'no_open_save'
    st, res = post_json(base, '/api/library/restore', {'id': 'nope'})
    assert st == 400 and res['error'] == 'not_found'
    st, res = post_json(base, '/api/save/skill', {'kind': 'base', 'name': 'height_jump', 'value': 1})
    assert st == 400 and res['error'] == 'no_open_save'


def test_pc_session_restore_from_library(app):
    base, data = app
    raw = ENDGAME.read_bytes()
    post_bytes(base, '/api/pc/open?name=endgame.sav', raw)
    # simulate closing the editor and loading the library entry again
    dl2app.OPEN['session'] = None
    dl2app.OPEN['save'] = None
    st, _hdr, state = get(base, '/api/state')
    state = json.loads(state)
    sid = state['library'][0]['id']
    st, js = post_json(base, '/api/library/load', {'id': sid})
    assert st == 200, js
    assert js['open']['items'] == 457 and js['open']['version'] == 'EVersion::Patch18_v112'
    # restore on a PC entry must be refused
    st, res = post_json(base, '/api/library/restore', {'id': sid})
    assert st == 400 and res['error'] == 'bad_request'


def test_firmware_detection_and_bad_send_version():
    assert dl2app.firmware_display('14230000') == '14.23'
    assert dl2app.firmware_display('14400000') == '14.40'
    assert dl2app.firmware_bad('14400000') is True
    assert dl2app.firmware_bad('14230000') is False
    assert dl2app.firmware_bad('') is False
    assert dl2app.DL2_TITLES['PPSA02261'] == 'NA' and set(dl2app.DL2_TITLES) == {
        'PPSA02261', 'PPSA02262', 'PPSA04124', 'PPSA04197'}


def test_garlicsaves_check_endpoint(app, monkeypatch):
    base, data = app

    class FakeClient:
        signed_in = False
        username = None
        key_source = None
        g = type('G', (), {'key': None})()

        def stats(self):
            return {'workers_online': 3, 'free_queue_open': True}

    monkeypatch.setattr(dl2app, 'client', lambda: FakeClient())
    st, state = post_json(base, '/api/garlicsaves/check', {})
    assert st == 200, state
    gs = state['garlicsaves']
    assert gs['ok'] is True and gs['stats']['workers_online'] == 3 and gs['checkedAt']

    class BadClient(FakeClient):
        def stats(self):
            from engine import garlic
            raise garlic.GarlicError('unreachable test error')

    monkeypatch.setattr(dl2app, 'client', lambda: BadClient())
    st, state = post_json(base, '/api/garlicsaves/check', {})
    assert st == 200 and state['garlicsaves']['ok'] is False
    assert 'unreachable test error' in state['garlicsaves']['message']


def test_tool_command_and_port_preflight(monkeypatch):
    # source mode: python -u -m mod args
    monkeypatch.delattr(sys, 'frozen', raising=False)
    assert dl2app.tool_command('poc.dt_pair', '-')[-3:] == ['-m', 'poc.dt_pair', '-']
    # frozen mode: bundled binary --mod mod args (PyInstaller)
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    assert dl2app.tool_command('poc.dt_metadata', '--help') == [sys.executable, '--mod', 'poc.dt_metadata', '--help']
    monkeypatch.delattr(sys, 'frozen', raising=False)

    class BadSock:
        def __init__(self, *a, **k): pass
        def setsockopt(self, *a): pass
        def bind(self, *a):
            raise PermissionError(13, 'Permission denied')
        def close(self): pass

    monkeypatch.setattr(dl2app.socket, 'socket', lambda *a, **k: BadSock())
    with pytest.raises(dl2app.AppError) as ei:
        dl2app.check_ports()
    assert ei.value.code == 'ports_privileged'
    assert 'ip_unprivileged_port_start' in (ei.value.detail or '')
    assert ei.value.status == 400


def test_prepare_refuses_unchanged_save_without_garlicsaves_job(app):
    base, data = app
    sid = '20260101-000000'
    sess = data / 'library' / sid
    (sess / 'decrypted' / 'slot').mkdir(parents=True)
    (sess / 'edited' / 'slot').mkdir(parents=True)
    (sess / 'decrypted' / 'slot' / 'save.sav').write_bytes(b'same-bytes')
    (sess / 'edited' / 'slot' / 'save.sav').write_bytes(b'same-bytes')
    entry = {
        'id': sid, 'source': 'ps5', 'title': 'PPSA02261', 'owner': '1584fb52', 'ownerName': 'tester',
        'entryId': 50, 'accountId': '11a037253c4dba1f', 'progressFile': 'slot/save.sav',
        'imageFile': 'sdimg_DATA', 'console': {'host': '192.168.1.85', 'hostId': 'c0151b18f270', 'firmware': '14420001'},
        'files': [], 'originalFiles': [],
    }
    dl2app.library_update(entry)
    dl2app._write_json(sess / 'session.json', entry)
    dl2app.OPEN['session'] = None
    dl2app.OPEN['save'] = None
    dl2app.send_prepare_job(sid)          # synchronous; guard must fire before any GarlicSaves call
    st = json.loads(get(base, '/api/state')[2])
    assert st['send']['stage'] == 'error' and not st['send']['encrypted'] and not st['send']['canStart']
    assert st['error']['code'] == 'no_edits'
    assert 'no GarlicSaves job was sent' in st['send']['error']


def test_apply_with_no_changes_is_refused_without_writing(app):
    base, data = app
    stub = type('S', (), {'modified': lambda self: False, 'verify': lambda self: []})()
    dl2app.OPEN['session'] = {'id': 'x', 'source': 'pc'}
    dl2app.OPEN['save'] = stub
    try:
        with pytest.raises(dl2app.AppError) as ei:
            dl2app.apply_open()
        assert ei.value.code == 'no_edits'
    finally:
        dl2app.OPEN['session'] = None
        dl2app.OPEN['save'] = None


def test_stale_error_is_cleared_when_edit_is_saved(app):
    base, data = app
    raw = ENDGAME.read_bytes()
    st, res = post_bytes(base, '/api/pc/open?name=endgame.sav', raw)
    assert st == 200, res
    st, res = post_json(base, '/api/save/skill', {'kind': 'base', 'name': 'height_jump', 'value': 2})
    assert st == 200, res
    dl2app.STATE['error'] = {'code': 'no_edits', 'message': 'stale error from an earlier prepare'}
    st, res = post_json(base, '/api/save/apply', {})
    assert st == 200, res
    st, _h, js = get(base, '/api/state')
    assert json.loads(js)['error'] is None


def test_send_confirm_persists_and_prepared_image_reuse(app):
    import hashlib, os
    base, data = app
    dl2app.STATE['send'] = {'stage': 'prepared', 'canStart': True, 'deleteConfirmed': False, 'sessionId': 'sid-x'}
    st, res = post_json(base, '/api/send/confirm', {'deleteConfirmed': True})
    assert st == 200, res
    st, _h, js = get(base, '/api/state')
    assert json.loads(js)['send']['deleteConfirmed'] is True
    st, res = post_json(base, '/api/send/confirm', {'deleteConfirmed': False})
    assert st == 200 and res['send']['deleteConfirmed'] is False

    sid = '20260102-000000'
    sess = data / 'library' / sid
    edited = sess / 'edited' / 'sdimg_DATA' / 'save_main_0.sav'
    img = sess / 'upload' / 'encrypted.img'
    edited.parent.mkdir(parents=True)
    img.parent.mkdir(parents=True)
    edited.write_bytes(b'edited-v1')
    img.write_bytes(b'encrypted-bytes')
    os.utime(edited, (1000, 1000))
    os.utime(img, (2000, 2000))          # legacy prepared image newer than edited file
    entry = {'id': sid, 'source': 'ps5', 'imageFile': 'sdimg_DATA', 'progressFile': 'sdimg_DATA/save_main_0.sav'}
    dl2app._write_json(sess / 'session.json', entry)
    dl2app.library_update(entry)
    assert dl2app._prepared_image(sess, entry, edited) == img
    lib = dl2app.library_entry(sid)
    assert lib['preparedHash'] == hashlib.sha256(b'edited-v1').hexdigest()
    # editing the save afterwards invalidates the old encrypted image (must re-prepare)
    edited.write_bytes(b'edited-v2')
    assert dl2app._prepared_image(sess, lib, edited) is None


def test_progression_endpoint_edits_traversal_and_combat(app):
    base, data = app
    raw = ENDGAME.read_bytes()
    st, res = post_bytes(base, '/api/pc/open?name=endgame.sav', raw)
    assert st == 200, res
    st, ss = post_json(base, '/api/save/progression', {'name': 'parkour', 'level': 10, 'points': 12345})
    assert st == 200, ss
    buckets = {b['name']: b for b in ss['save']['buckets']}
    assert buckets['Traversal']['level'] == 10 and buckets['Traversal']['points'] == 12345
    st, ss = post_json(base, '/api/save/progression', {'name': 'Combat', 'level': 20, 'points': 200000})
    assert st == 200, ss
    assert {b['name']: b for b in ss['save']['buckets']}['Combat']['level'] == 20
    st, ss = post_json(base, '/api/save/apply', {})
    assert st == 200, ss
    assert ss['open']['changes'] >= 2
    st, err = post_json(base, '/api/save/progression', {'name': 'Traversal', 'level': 99, 'points': 0})
    assert st == 400 and ('level must be 1..25' in err['message'])


def test_send_transfer_completion_detection():
    waiting = '[tcp] waiting for the next command connection on 1004'
    assert dl2app.send_transfer_complete(0, waiting) is False      # pre-transfer metadata phase
    assert dl2app.send_transfer_complete(2, waiting) is True        # after save files reached PS5
    assert dl2app.send_transfer_complete(2, '[data] GFP5 chunk id=50') is False
    assert dl2app.send_transfer_complete(1, '[cmd] session ended: closed') is True


def test_weapon_preset_endpoint_swaps_and_sets_stats(app):
    base, data = app
    raw = ENDGAME.read_bytes()
    st, res = post_bytes(base, '/api/pc/open?name=endgame.sav', raw)
    assert st == 200, res
    st, _h, js = get(base, '/api/save/state')
    sv = json.loads(js)['save']
    ri = next(i for i, r in enumerate(sv['rows']) if r['name'] == 'Weapons')
    si, it = next((i, x) for i, x in enumerate(sv['rows'][ri]['items']) if x.get('nameCapacity', 0) >= 16)
    st, ss = post_json(base, '/api/save/weapon-preset', {'ref': [ri, si], 'id': 'wpn_2hs_i_fpp_r6'})
    assert st == 200, ss
    got = ss['save']['rows'][ri]['items'][si]
    assert got['name'] == 'wpn_2hs_i_fpp_r6'
    assert got['chunk']['level'] == 5519 and got['chunk']['seed'] == 22352
    assert abs(got['chunk']['durability'] - 250.0) < 0.01
    assert ss['open']['changes'] >= 1 and ss['open']['crcOk'] is True


def test_progression_endpoint_edits_inhibitors(app):
    base, data = app
    st, res = post_bytes(base, '/api/pc/open?name=endgame.sav', ENDGAME.read_bytes())
    assert st == 200, res
    st, ss = post_json(base, '/api/save/progression', {'name': 'Inhibitors', 'points': 120})
    assert st == 200, ss
    b = next(x for x in ss['save']['buckets'] if x['name'] == 'Inhibitors')
    assert (b['level'], b['points']) == (121, 120)
    st, err = post_json(base, '/api/save/progression', {'name': 'Inhibitors', 'points': 999})
    assert st == 400 and 'level must be 1..157' in err['message']


def test_rate_limit_text_includes_retry_window():
    t = dl2app._rate_limit_text('[keys] Key service: rate limited by GarlicSaves (retry after 37309 s; free_ppr_network_limit)')
    assert '10 h 21 min' in t and 'prepared save is reused' in t
    assert 'Wait until then' in dl2app._rate_limit_text('rate limited by GarlicSaves')


def test_library_versions_tree_latest_and_stale_guard(app):
    base, data = app
    old = {'id': '20261230-220000', 'source': 'ps5', 'createdAt': '2026-12-30T14:00:00+00:00',
           'title': 'PPSA02261', 'owner': '1584fb52', 'ownerName': 'tester',
           'console': {'name': 'PS5-994', 'hostId': 'c0151b18f270', 'host': '192.168.1.85'},
           'imageFile': 'sdimg_DATA', 'progressFile': 'sdimg_DATA/save_main_0.sav',
           'changes': [{'kind': 'progression', 'target': 'progression:Traversal', 'field': 'level', 'old': 4, 'new': 25}],
           'edited': True, 'status': 'downloaded'}
    new = {'id': '20261231-100000', 'source': 'ps5', 'createdAt': '2026-12-31T10:00:00+00:00',
           'title': 'PPSA02261', 'owner': '1584fb52', 'ownerName': 'tester',
           'console': {'name': 'PS5-994', 'hostId': 'c0151b18f270', 'host': '192.168.1.85'},
           'imageFile': 'sdimg_DATA', 'progressFile': 'sdimg_DATA/save_main_0.sav',
           'changes': [], 'edited': False, 'status': 'downloaded'}
    dl2app.library_update(new)
    dl2app.library_update(old)
    st, _h, js = get(base, '/api/state')
    lib = json.loads(js)['library']
    by = {e['id']: e for e in lib}
    assert by[old['id']]['downloadNumber'] == 1 and by[old['id']]['isLatest'] is False
    assert by[old['id']]['newerId'] == new['id'] and by[old['id']]['newerNumber'] == 2
    assert by[new['id']]['downloadNumber'] == 2 and by[new['id']]['isLatest'] is True
    assert by[old['id']]['groupKey'] == by[new['id']]['groupKey']
    assert by[old['id']]['changes'][0]['field'] == 'level'
    with pytest.raises(dl2app.AppError) as ei:
        dl2app._check_stale(old['id'])
    assert ei.value.code == 'stale_download' and 'Download 2' in ei.value.detail
    dl2app._check_stale(old['id'], allow_stale=True)      # explicit override accepted
    dl2app._check_stale(new['id'])                        # latest is allowed
    dl2app.STATE['send'] = {'stage': 'prepared', 'canStart': True, 'deleteConfirmed': False,
                            'sessionId': new['id'], 'allowStale': False}
    st, res = post_json(base, '/api/send/confirm', {'allowStale': True})
    assert st == 200 and res['send']['allowStale'] is True
    assert res['send']['deleteConfirmed'] is False


def test_progression_endpoint_edits_legendpoints(app):
    base, data = app
    st, res = post_bytes(base, '/api/pc/open?name=endgame.sav', ENDGAME.read_bytes())
    assert st == 200, res
    st, ss = post_json(base, '/api/save/progression', {'name': 'LegendPoints', 'level': 300, 'points': 11118000})
    assert st == 200, ss
    b = next(x for x in ss['save']['buckets'] if x['name'] == 'LegendPoints')
    assert (b['level'], b['points']) == (300, 11118000)
