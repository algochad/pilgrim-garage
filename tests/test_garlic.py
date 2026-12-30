"""Phase 2 tests: GarlicSaves client against a local mock server. No external network."""
from __future__ import annotations

import email.parser
import email.policy
import io
import json
import os
import stat
import subprocess
import sys
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import credstore, dl2garlic, garlic  # noqa: E402
from engine.dl2garlic import GarlicClient, describe_error  # noqa: E402

WORKER_KEY = 'mock-worker-key-0123456789abcdef'
INSTALL_ID = 'inst-001'
ACCOUNT = '0123456789abcdef'


def make_zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def parse_multipart(content_type: str, body: bytes) -> tuple[dict[str, str], list[tuple[str, str, bytes]]]:
    msg = email.parser.BytesParser(policy=email.policy.default).parsebytes(
        b'Content-Type: ' + content_type.encode() + b'\r\nMIME-Version: 1.0\r\n\r\n' + body)
    fields: dict[str, str] = {}
    files: list[tuple[str, str, bytes]] = []
    for part in msg.iter_parts():
        name = part.get_param('name', header='content-disposition')
        filename = part.get_filename()
        payload = part.get_payload(decode=True) or b''
        if filename is not None:
            files.append((name or '', filename, payload))
        else:
            fields[name or ''] = payload.decode('utf-8', 'replace')
    return fields, files


class MockState:
    def __init__(self):
        self.lock = threading.Lock()
        self.requests: list[dict] = []
        self.code_responses: list[tuple[int, dict, dict]] = []
        self.token_responses: list[tuple[int, dict, dict]] = []
        self.default_worker_key = WORKER_KEY
        self.jobs: dict[str, dict] = {}
        self.job_counter = 0
        self.uploads: dict[str, dict] = {}
        self.upload_counter = 0
        self.fail_next_jobs: list[tuple[int, dict, bytes]] = []
        self.result_override: dict[str, bytes] = {}
        self.account_response = {'username': 'pilgrim', 'supporter': False}
        self.require_auth = True

    def add_code_response(self, status, body, headers=None):
        self.code_responses.append((status, headers or {}, body))

    def add_token_response(self, status, body, headers=None):
        self.token_responses.append((status, headers or {}, body))


def make_handler(state: MockState):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, fmt, *args):
            pass

        def _send(self, status: int, body: bytes, headers: dict | None = None, ctype='application/json'):
            self.send_response(status)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _json(self, status, obj, headers=None):
            self._send(status, json.dumps(obj).encode(), headers)

        def _read(self) -> bytes:
            n = int(self.headers.get('Content-Length') or 0)
            return self.rfile.read(n) if n else b''

        def _record(self, method, path, body=b''):
            entry = {'method': method, 'path': path,
                     'headers': {k.lower(): v for k, v in self.headers.items()},
                     'body_len': len(body)}
            with state.lock:
                state.requests.append(entry)
            return entry

        def _auth_ok(self) -> bool:
            if not state.require_auth:
                return True
            key = self.headers.get('X-Worker-Key')
            if key != WORKER_KEY:
                self._json(401, {'error': 'invalid_key'})
                return False
            return True

        # ---- GET -------------------------------------------------------------
        def do_GET(self):
            path = urlparse(self.path).path
            self._record('GET', path)
            if path == '/api/v1/stats':
                self._json(200, {'ok': True, 'workers_online': 3})
                return
            if path == '/api/v1/account':
                if not self._auth_ok():
                    return
                self._json(200, state.account_response)
                return
            if path == '/api/v1/jobs':
                if not self._auth_ok():
                    return
                with state.lock:
                    jobs = [dict(jid=j['job_id'], status=j['sequence'][-1].get('status'),
                                 operation=j['fields'].get('operation'),
                                 job_token='SECRET-JOB-TOKEN-XYZ') for j in state.jobs.values()]
                self._json(200, {'jobs': jobs})
                return
            if path.startswith('/api/v1/jobs/'):
                if not self._auth_ok():
                    return
                rest = path[len('/api/v1/jobs/'):]
                if rest.endswith('/result'):
                    jid = rest[:-len('/result')]
                    with state.lock:
                        job = state.jobs.get(jid)
                        data = state.result_override.get(jid)
                        if job is not None and data is None:
                            data = job.get('result', b'')
                    if job is None:
                        self._json(404, {'error': 'not_found'})
                        return
                    self._send(200, data or b'', ctype='application/octet-stream')
                    return
                jid = rest
                with state.lock:
                    job = state.jobs.get(jid)
                    if job is None:
                        self._json(404, {'error': 'not_found'})
                        return
                    seq = job['sequence']
                    idx = job['poll']
                    snap = dict(seq[min(idx, len(seq) - 1)])
                    job['poll'] += 1
                    job['polls'].append(snap)
                snap['job_id'] = jid
                snap.setdefault('job_token', 'SECRET-JOB-TOKEN-XYZ')
                snap.setdefault('logs', ['mock log line'])
                self._json(200, snap)
                return
            self._json(404, {'error': 'unknown_path'})

        # ---- POST ------------------------------------------------------------
        def do_POST(self):
            path = urlparse(self.path).path
            body = self._read()
            self._record('POST', path, body)
            if path == '/api/v1/device/code':
                with state.lock:
                    if state.code_responses:
                        status, headers, obj = state.code_responses.pop(0)
                    else:
                        status, headers, obj = 200, {}, {
                            'device_code': 'device-code-1', 'user_code': 'ABCD-EFGH',
                            'verification_uri': 'https://garlicsaves.com/device',
                            'expires_in': 600, 'interval': 0}
                self._json(status, obj, headers)
                return
            if path == '/api/v1/device/token':
                with state.lock:
                    if state.token_responses:
                        status, headers, obj = state.token_responses.pop(0)
                    else:
                        status, headers, obj = 200, {}, {
                            'status': 'authorized', 'worker_key': WORKER_KEY,
                            'installation_id': INSTALL_ID, 'username': 'pilgrim'}
                self._json(status, obj, headers)
                return
            if path == '/api/v1/jobs':
                if not self._auth_ok():
                    return
                headers = {}
                with state.lock:
                    if state.fail_next_jobs:
                        status, headers, raw = state.fail_next_jobs.pop(0)
                        self._send(status, raw, headers)
                        return
                ctype = self.headers.get('Content-Type', '')
                fields, files = parse_multipart(ctype, body)
                # chunked upload ids are assembled into files
                if 'upload_ids' in fields:
                    ids = json.loads(fields['upload_ids'])
                    for uid in ids:
                        with state.lock:
                            up = state.uploads[uid]
                        data = b''.join(up['chunks'][i] for i in sorted(up['chunks']))
                        files.append(('files', up['filename'], data))
                        with state.lock:
                            up['assembled'] = data
                with state.lock:
                    state.job_counter += 1
                    jid = 'job-%d' % state.job_counter
                    op = fields.get('operation')
                    if op == 'ppr_derive':
                        result = json.dumps({'key1': '11' * 16, 'key2': '22' * 16,
                                             'nonce1': '33' * 4, 'nonce2': '44' * 4}).encode()
                        sequence = [{'status': 'done'}]
                    elif op == 'encrypt':
                        result = make_zip({'save.img': b'ENCRYPTED:' + (files[0][2][:32] if files else b'') + b'Z' * 5000})
                        sequence = [{'status': 'queued', 'queue_position': 2, 'queue_total': 5},
                                    {'status': 'running'}, {'status': 'done'}]
                    elif op == 'resign':
                        result = make_zip({'save.img': b'RESIGNED:' + (files[0][2][:32] if files else b'') + b'Z' * 5000})
                        sequence = [{'status': 'running'}, {'status': 'done'}]
                    elif op == 'decrypt':
                        result = make_zip({'decrypted/sce_sys/param.sfo': b'SFO',
                                           'decrypted/save.dat': b'DECRYPTED:' + (files[0][2][:16] if files else b'')})
                        sequence = [{'status': 'queued', 'queue_position': 2, 'queue_total': 5},
                                    {'status': 'running'}, {'status': 'done'}]
                    elif op == 'createsave':
                        result = make_zip({'new.img': b'NEWSAVE'})
                        sequence = [{'status': 'done'}]
                    else:
                        result = b'ok'
                        sequence = [{'status': 'done'}]
                    job = {'job_id': jid, 'fields': fields, 'files': files,
                           'sequence': sequence, 'poll': 0, 'polls': [],
                           'result': result, 'upload_ids': json.loads(fields.get('upload_ids', '[]'))}
                    state.jobs[jid] = job
                if state.result_override.get('__fail_job__'):
                    pass
                self._json(201, {'job_id': jid, 'status': 'queued', 'job_token': 'SECRET-JOB-TOKEN-XYZ'})
                return
            if path == '/api/upload/init':
                obj = json.loads(body.decode() or '{}')
                with state.lock:
                    state.upload_counter += 1
                    uid = 'up-%d' % state.upload_counter
                    state.uploads[uid] = {'filename': obj.get('filename'), 'total_size': obj.get('total_size'),
                                          'chunk_size': obj.get('chunk_size'), 'chunks': {}}
                self._json(200, {'upload_id': uid})
                return
            if path.startswith('/api/upload/'):
                if not self._auth_ok():
                    return
                parts = path.split('/')
                # /api/upload/<id>/chunk/<n> or /api/upload/<id>/complete
                uid = parts[3]
                with state.lock:
                    up = state.uploads.get(uid)
                if up is None:
                    self._json(404, {'error': 'no_upload'})
                    return
                if len(parts) == 6 and parts[4] == 'chunk':
                    with state.lock:
                        up['chunks'][int(parts[5])] = body
                    self._json(200, {'ok': True})
                    return
                if len(parts) == 5 and parts[4] == 'complete':
                    with state.lock:
                        n = len(up['chunks'])
                        total = sum(len(v) for v in up['chunks'].values())
                    if n == 0 or total != up['total_size']:
                        self._json(409, {'error': 'incomplete'})
                    else:
                        self._json(200, {'ok': True})
                    return
            self._json(404, {'error': 'unknown_path'})

    return Handler


@pytest.fixture()
def mock_server():
    state = MockState()
    httpd = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(state))
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    base = 'http://127.0.0.1:%d' % httpd.server_address[1]
    try:
        yield base, state
    finally:
        httpd.shutdown()
        httpd.server_close()


def fast_garl(client: GarlicClient):
    client.g.CHECK_EVERY = ((None, 0.02),)
    client.g.RUNNING_EVERY = 0.02
    client.g.POLL = 0.02


@pytest.fixture(autouse=True)
def fast_signin(monkeypatch):
    monkeypatch.setattr(garlic, 'SIGNIN_EVERY', 0.01)
    monkeypatch.setattr(garlic, 'SIGNIN_SLOWER', 0.01)


def make_client(base, data_dir=None, signed_in=True):
    c = GarlicClient(server=base, key=WORKER_KEY if signed_in else None,
                     install_id=INSTALL_ID if signed_in else None, data_dir=data_dir)
    c.g.user_agent = garlic.user_agent('test')
    if signed_in:
        c.credentials = {'worker_key': WORKER_KEY, 'installation_id': INSTALL_ID,
                         'username': 'pilgrim', 'source': 'test'}
    fast_garl(c)
    return c


# --------------------------------------------------------------------------- device auth

def test_device_authorize_pending_then_authorized_and_store(mock_server, tmp_path, monkeypatch):
    base, state = mock_server
    # force the private-file fallback backend (no OS keychain touched in tests)
    monkeypatch.setattr(credstore, '_keyring_get', lambda: None)
    monkeypatch.setattr(credstore, '_secret_tool', lambda *a, **k: None)
    monkeypatch.setattr(credstore, '_mac_security', lambda *a, **k: None)
    monkeypatch.delenv('GARLICSAVES_WORKER_KEY', raising=False)
    state.add_token_response(202, {'error': 'authorization_pending'})
    state.add_token_response(202, {'error': 'authorization_pending'})
    state.add_token_response(200, {'status': 'authorized', 'worker_key': WORKER_KEY,
                                   'installation_id': INSTALL_ID, 'username': 'pilgrim'})
    c = make_client(base, tmp_path, signed_in=False)
    seen = []
    creds = c.deviceAuthorize('Pilgrim Garage', on_code=lambda uc, link, secs: seen.append((uc, link, secs)))
    assert seen and seen[0][0] == 'ABCD-EFGH' and seen[0][1] == 'https://garlicsaves.com/device'
    assert creds['worker_key'] == WORKER_KEY and creds['installation_id'] == INSTALL_ID
    assert creds['username'] == 'pilgrim'
    assert c.signed_in and c.g.key == WORKER_KEY
    # stored in the private file with mode 600 and no other backend touched
    p = tmp_path / 'credential.json'
    assert p.is_file() and stat.S_IMODE(p.stat().st_mode) == 0o600
    stored = json.loads(p.read_text())
    assert stored['worker_key'] == WORKER_KEY and stored['installation_id'] == INSTALL_ID
    # load through credstore (env cleared)
    loaded = credstore.load_credentials(tmp_path)
    assert loaded['worker_key'] == WORKER_KEY and loaded['source'] == 'file'
    # code + token requests happened; pending polls repeated
    token_calls = [r for r in state.requests if r['path'] == '/api/v1/device/token']
    assert len(token_calls) == 3
    code_calls = [r for r in state.requests if r['path'] == '/api/v1/device/code']
    assert len(code_calls) == 1 and code_calls[0]['headers'].get('x-worker-key') is None


def test_device_authorize_denied_expired_and_rate_limit(mock_server, monkeypatch):
    base, state = mock_server
    # denied
    state.add_token_response(403, {'error': 'access_denied'})
    c = make_client(base, signed_in=False)
    with pytest.raises(garlic.SignInError) as ei:
        c.deviceAuthorize(on_code=lambda *a: None, store=False)
    assert ei.value.code == 'refused'
    d = describe_error(ei.value)
    assert d['code'] == 'refused' and d['action'] == 'deny'
    # expired (410)
    state.add_token_response(410, {'error': 'expired_token'})
    with pytest.raises(garlic.SignInError) as ei:
        c.deviceAuthorize(on_code=lambda *a: None, store=False)
    assert ei.value.code == 'expired'
    # slow down 429 then authorized
    state.add_token_response(429, {'error': 'slow_down'}, {'Retry-After': '0'})
    state.add_token_response(200, {'status': 'authorized', 'worker_key': WORKER_KEY,
                                   'installation_id': INSTALL_ID, 'username': 'pilgrim'})
    creds = c.deviceAuthorize(on_code=lambda *a: None, store=False)
    assert creds['worker_key'] == WORKER_KEY
    # 429 to code request with a retry-after <= 60 waited out and asked once more
    state.add_code_response(429, {'error': 'rate_limited'}, {'Retry-After': '0'})
    state.add_code_response(200, {'device_code': 'dc2', 'user_code': 'WXYZ-1234',
                                  'verification_uri': 'https://garlicsaves.com/device',
                                  'expires_in': 600, 'interval': 0})
    state.add_token_response(200, {'status': 'authorized', 'worker_key': WORKER_KEY,
                                   'installation_id': INSTALL_ID, 'username': 'pilgrim'})
    waited = []
    c.deviceAuthorize(on_code=lambda *a: None, on_wait=lambda s: waited.append(s), store=False)
    assert waited == [0]
    # 429 with a long Retry-After ends the sign-in with rate_limited
    state.add_code_response(429, {'error': 'rate_limited'}, {'Retry-After': '3600'})
    with pytest.raises(garlic.SignInError) as ei:
        c.deviceAuthorize(on_code=lambda *a: None, store=False)
    assert ei.value.code == 'rate_limited' and ei.value.wait == 3600


def test_credentials_env_override_and_remove(mock_server, tmp_path, monkeypatch):
    monkeypatch.setattr(credstore, '_keyring_get', lambda: None)
    monkeypatch.setattr(credstore, '_secret_tool', lambda *a, **k: None)
    monkeypatch.setattr(credstore, '_mac_security', lambda *a, **k: None)
    monkeypatch.delenv('GARLICSAVES_WORKER_KEY', raising=False)
    backend = credstore.save_credentials({'worker_key': WORKER_KEY, 'installation_id': INSTALL_ID,
                                          'username': 'pilgrim'}, tmp_path)
    assert backend == 'file'
    assert credstore.load_credentials(tmp_path)['worker_key'] == WORKER_KEY
    monkeypatch.setenv('GARLICSAVES_WORKER_KEY', 'env-key-0123456789abcdef')
    monkeypatch.setenv('GARLICSAVES_INSTALLATION_ID', 'envinst-1')
    loaded = credstore.load_credentials(tmp_path)
    assert loaded['source'] == 'env' and loaded['worker_key'] == 'env-key-0123456789abcdef'
    assert loaded['installation_id'] == 'envinst-1'
    monkeypatch.delenv('GARLICSAVES_WORKER_KEY')
    monkeypatch.delenv('GARLICSAVES_INSTALLATION_ID')
    removed = credstore.remove_credentials(tmp_path)
    assert 'file' in removed
    assert credstore.load_credentials(tmp_path) is None
    # invalid key refused
    with pytest.raises(credstore.CredStoreError):
        credstore.save_credentials({'worker_key': 'short'}, tmp_path)


# --------------------------------------------------------------------------- jobs

def test_submit_poll_result_headers_and_all_operations(mock_server, tmp_path):
    base, state = mock_server
    c = make_client(base)
    src = tmp_path / 'image.bin'
    src.write_bytes(b'ENCRYPTED-IMAGE-DATA')
    progress = []
    # decrypt (single file)
    jid = c.submitJob('decrypt', [src], on_progress=progress.append)
    assert jid == 'job-1'
    j = c.pollJob(jid, on_progress=progress.append, timeout=5)
    assert j['status'] == 'done'
    assert any(p.get('position') == 2 for p in progress)
    assert any(p.get('status') == 'queued' for p in progress)
    job = state.jobs[jid]
    assert job['fields'] == {'operation': 'decrypt', 'include_sce_sys': 'true', 'platform': 'ps5'}
    assert job['files'][0][1] == 'image.bin' and job['files'][0][2] == b'ENCRYPTED-IMAGE-DATA'
    post = next(r for r in state.requests if r['path'] == '/api/v1/jobs' and r['method'] == 'POST')
    assert post['headers']['x-worker-key'] == WORKER_KEY
    assert post['headers']['x-installation-id'] == INSTALL_ID
    out = c.downloadResult(jid, tmp_path / 'res.zip')
    assert out.is_file() and zipfile.is_zipfile(out)

    # encrypt (multiple files -> zipped as files.zip)
    a = tmp_path / 'param.sfo'; a.write_bytes(b'SFO')
    b = tmp_path / 'save.dat'; b.write_bytes(b'SAVEDATA')
    jid = c.submitJob('encrypt', [a, b], {'account_id': ACCOUNT})
    c.pollJob(jid, timeout=5)
    job = state.jobs[jid]
    assert job['fields'] == {'operation': 'encrypt', 'account_id': ACCOUNT, 'platform': 'ps5'}
    assert job['files'][0][1] == 'files.zip'
    z = zipfile.ZipFile(io.BytesIO(job['files'][0][2]))
    assert sorted(z.namelist()) == ['param.sfo', 'save.dat']
    img = c.encryptFiles([a, b], ACCOUNT, tmp_path / 'out.img')
    assert img.read_bytes().startswith(b'ENCRYPTED:')

    # resign
    jid = c.submitJob('resign', [src], {'account_id': ACCOUNT})
    c.pollJob(jid, timeout=5)
    assert state.jobs[jid]['fields'] == {'operation': 'resign', 'account_id': ACCOUNT, 'platform': 'ps5'}
    out = c.resignImage(src, ACCOUNT, tmp_path / 'resigned.img')
    assert out.read_bytes().startswith(b'RESIGNED:')

    # createsave (no file)
    jid = c.submitJob('createsave', None, {'account_id': ACCOUNT, 'savename': 'slot1', 'saveblocks': 2048})
    c.pollJob(jid, timeout=5)
    assert state.jobs[jid]['fields'] == {'operation': 'createsave', 'account_id': ACCOUNT,
                                         'savename': 'slot1', 'saveblocks': '2048', 'platform': 'ps5'}

    # ppr_derive (no file, generic submit + JSON result)
    cv, sv = '11' * 16, '22' * 16
    jid = c.submitJob('ppr_derive', None, {'client_value': cv, 'server_value': sv})
    c.pollJob(jid, timeout=5)
    assert state.jobs[jid]['fields'] == {'operation': 'ppr_derive', 'client_value': cv, 'server_value': sv}
    res = c.downloadResultJson(jid)
    assert res['key1'] == '11' * 16 and res['key2'] == '22' * 16

    # pprDerive high-level (Garlic.derive) returns 40 raw bytes
    keys = c.pprDerive(cv, sv, timeout=5)
    assert len(keys) == 40 and keys[:16] == bytes.fromhex('11' * 16)


def test_validation_errors():
    c = GarlicClient(server='http://127.0.0.1:1', key=WORKER_KEY, install_id=INSTALL_ID)
    with pytest.raises(dl2garlic.GarlicClientError):
        c.submitJob('bogus', None, {})
    with pytest.raises(dl2garlic.GarlicClientError):
        c.submitJob('encrypt', ['/nonexistent'], {'account_id': ACCOUNT})
    with pytest.raises(dl2garlic.GarlicClientError):
        c.submitJob('encrypt', ['/nonexistent'], {'account_id': 'xyz'})
    with pytest.raises(dl2garlic.GarlicClientError):
        c.submitJob('decrypt', None, {})
    with pytest.raises(dl2garlic.GarlicClientError):
        c.submitJob('ppr_derive', None, {'client_value': '00', 'server_value': '00'})
    with pytest.raises(dl2garlic.GarlicClientError):
        c.submitJob('createsave', None, {'account_id': ACCOUNT, 'savename': 'x'})
    with pytest.raises(garlic.NotSignedIn):
        GarlicClient(server='http://127.0.0.1:1', key=None).submitJob('decrypt', ['x'], {})


def test_chunked_upload(mock_server, tmp_path):
    base, state = mock_server
    c = make_client(base)
    assert garlic.Garlic.CHUNK_SIZE <= 50 * 1024 * 1024   # API limit; default 10 MiB
    c.g.CHUNK_SIZE = 1024
    big = tmp_path / 'big.sav'
    payload = bytes(range(256)) * 12 + b'TAIL'      # 3076 bytes > 3 chunks of 1024
    big.write_bytes(payload)
    jid = c.submitJob('decrypt', [big])
    c.pollJob(jid, timeout=5)
    job = state.jobs[jid]
    upload_ids = job['upload_ids']
    assert len(upload_ids) == 1
    up = state.uploads[upload_ids[0]]
    assert len(up['chunks']) == 4                    # 1024*3 + 4
    assert up['assembled'] == payload
    assert job['files'][0][1] == 'big.sav' and job['files'][0][2] == payload
    paths = [r['path'] for r in state.requests if r['path'].startswith('/api/upload/')]
    assert paths.count('/api/upload/init') == 1 and any(p.endswith('/complete') for p in paths)
    assert sum(1 for p in paths if '/chunk/' in p) == 4


def test_queue_position_and_failed_job(mock_server, tmp_path):
    base, state = mock_server
    c = make_client(base)
    src = tmp_path / 'x.bin'; src.write_bytes(b'X')
    jid = c.submitJob('decrypt', [src])
    www = []
    j = c.pollJob(jid, on_progress=www.append, timeout=5)
    assert j['status'] == 'done'
    assert [p['status'] for p in www if p.get('status')] == ['queued', 'running', 'done']
    # failed job
    jid = c.submitJob('decrypt', [src])
    with state.lock:
        state.jobs[jid]['sequence'] = [{'status': 'queued'}, {'status': 'failed', 'error': 'No saves could be decrypted'}]
    with pytest.raises(garlic.JobFailed) as ei:
        c.pollJob(jid, timeout=5)
    d = describe_error(ei.value, key=WORKER_KEY)
    assert d['code'] == 'job_failed' and WORKER_KEY not in json.dumps(d)


def test_rate_limit_retry_after_and_key_disabled(mock_server, tmp_path):
    base, state = mock_server
    c = make_client(base)
    src = tmp_path / 'x.bin'; src.write_bytes(b'X')
    sleeps = []
    c._sleep = lambda s: sleeps.append(s)
    state.fail_next_jobs.append((429, {'Retry-After': '2'}, b'{"error":"rate_limited"}'))
    jid = c.submitJob('decrypt', [src])
    assert sleeps == [2.0]
    c.pollJob(jid, timeout=5)
    # 403 key_in_use -> KeyDisabled -> describe_error says re-auth
    state.fail_next_jobs.append((403, {}, b'{"error":"key_in_use"}'))
    with pytest.raises(garlic.KeyDisabled) as ei:
        c.submitJob('decrypt', [src])
    d = describe_error(ei.value, key=WORKER_KEY)
    assert d['code'] == 'key_disabled' and d['action'] == 're-auth'
    assert 'key_in_use' in d['detail']
    # unpollable rate limit: Retry-After 999 -> RateLimited propagates with retry_after
    state.fail_next_jobs.append((429, {'Retry-After': '999'}, b'{"error":"rate_limited"}'))
    with pytest.raises(garlic.RateLimited) as ei2:
        c.submitJob('decrypt', [src])
    d2 = describe_error(ei2.value)
    assert d2['code'] == 'rate_limited' and d2['retry_after'] == 999 and d2['action'] == 'wait'


def test_secrets_never_returned_or_printed(mock_server):
    base, state = mock_server
    c = make_client(base)
    j = c.jobStatus('job-999')  # 404 -> raises? use created job
    # create a job to inspect sanitized status
    src = __file__
    jid = c.submitJob('decrypt', [src])
    st = c.jobStatus(jid)
    text = json.dumps(st)
    assert 'SECRET-JOB-TOKEN-XYZ' not in text
    assert WORKER_KEY not in text
    assert st.get('job_token') == '***'
    jobs = json.dumps(c.listJobs())
    assert 'SECRET-JOB-TOKEN-XYZ' not in jobs and WORKER_KEY not in jobs
    assert WORKER_KEY not in repr(c)
    # errors containing the key are scrubbed by describe_error
    e = garlic.GarlicError('server said ' + WORKER_KEY + ' failed https://x/y?token=SECRETSIG')
    d = describe_error(e, key=WORKER_KEY)
    assert WORKER_KEY not in json.dumps(d) and 'SECRETSIG' not in json.dumps(d)
    # sanitizer strips key from arbitrary logs
    san = c._sanitize({'logs': ['using ' + WORKER_KEY], 'url': 'https://cdn.example/a?X-Amz-Signature=abcd1234'})
    assert WORKER_KEY not in json.dumps(san) and 'abcd1234' not in json.dumps(san)


def test_stats_and_account(mock_server):
    base, state = mock_server
    c = make_client(base)
    assert c.stats()['ok'] is True
    st_req = [r for r in state.requests if r['path'] == '/api/v1/stats'][-1]
    assert st_req['headers'].get('x-worker-key') is None   # public endpoint, no key
    acct = c.account()
    assert acct['username'] == 'pilgrim' and acct['priority'] is False


# --------------------------------------------------------------------------- CLI

def test_cli_jobs_whoami_no_secret(mock_server, tmp_path):
    base, state = mock_server
    env = dict(os.environ, GARLICSAVES_WORKER_KEY=WORKER_KEY,
               GARLICSAVES_INSTALLATION_ID=INSTALL_ID, PILGRIM_DATA=str(tmp_path))
    env.pop('GARLICSAVES_SERVER', None)
    r = subprocess.run([sys.executable, '-m', 'engine.garlic_cli', '--server', base, '--json', 'jobs'],
                       cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert 'SECRET-JOB-TOKEN-XYZ' not in r.stdout and WORKER_KEY not in r.stdout
    assert 'jobs' in r.stdout
    r = subprocess.run([sys.executable, '-m', 'engine.garlic_cli', '--server', base, 'whoami'],
                       cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert 'pilgrim' in r.stdout and WORKER_KEY not in r.stdout
    # logout with env key set does not print the key
    r = subprocess.run([sys.executable, '-m', 'engine.garlic_cli', '--server', base, '--data-dir', str(tmp_path), 'logout'],
                       cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and WORKER_KEY not in r.stdout


# --------------------------------------------------------------------------- live smoke (opt-in)

@pytest.mark.skipif(not os.environ.get('GARLICSAVES_LIVE_TEST'),
                    reason='set GARLICSAVES_LIVE_TEST=1 to run one live smoke test against garlicsaves.com')
def test_live_smoke_public_stats():
    """Env-gated: GET /api/v1/stats on the real GarlicSaves (no key, no job, no save uploaded)."""
    c = GarlicClient(server=os.environ.get('GARLICSAVES_SERVER') or garlic.DEFAULT_SERVER)
    s = c.stats()
    assert isinstance(s, dict)
