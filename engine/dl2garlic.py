# Pilgrim Garage - high-level GarlicSaves client for Dying Light 2.
#
# Wraps engine/garlic.py (Save Garage's title-agnostic GarlicSaves client) with the operations
# Pilgrim Garage needs: device authorization with credential storage, job submission for
# decrypt | encrypt | resign | createsave | ppr_derive, queue-aware polling, result download,
# error mapping and secret sanitization. Nothing here ever prints or returns a worker key,
# job_token or signed URL to logs/UI (see describe_error/_sanitize).
from __future__ import annotations

import io
import json
import os
import re
import shutil
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Callable, Iterable

from . import credstore, garlic

OPERATIONS = ('decrypt', 'encrypt', 'resign', 'createsave', 'ppr_derive')
_ACCOUNT_RE = re.compile(r'[0-9a-fA-F]{16}')
_HEX32_RE = re.compile(r'[0-9a-fA-F]{64}')      # 16-byte value as 32 hex chars? see below
_HEX16BYTE_RE = re.compile(r'[0-9a-fA-F]{32}')  # 16 bytes = 32 hex chars
_JOB_ID_RE = re.compile(r'[A-Za-z0-9_-]{1,128}')
_MAX_RATE_WAIT = 300
RESULT_MAX_ENTRIES = 4096
RESULT_MAX_UNPACKED = 1 << 30


class GarlicClientError(garlic.GarlicError):
    """Bad arguments or local state in the high-level client (no secrets in the text)."""


def _check_account(account_id: Any) -> str:
    if not isinstance(account_id, str) or not _ACCOUNT_RE.fullmatch(account_id):
        raise GarlicClientError('account_id must be 16 hex characters')
    return account_id


def _check_hex16(value: Any, name: str) -> str:
    # The brief says "16-byte hex each": 16 bytes = 32 hex characters. Upstream's ppr_derive sends
    # client_value/server_value as hex strings (the PS5's 32-byte request carries two 16-byte
    # values); we accept 32 hex chars and reject anything else.
    if not isinstance(value, str) or not _HEX16BYTE_RE.fullmatch(value):
        raise GarlicClientError('%s must be 16 bytes of hex (32 hex characters)' % name)
    return value


def _check_job_id(job_id: Any) -> str:
    if not isinstance(job_id, str) or not _JOB_ID_RE.fullmatch(job_id):
        raise GarlicClientError('invalid job id')
    return job_id


def _form_key(k: Any) -> str:
    if not isinstance(k, str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,40}', k):
        raise GarlicClientError('invalid extra job parameter name %r' % (k,))
    return k


class GarlicClient:
    """Pilgrim Garage's GarlicSaves client."""

    APP_VERSION = '0.1.0'

    def __init__(self, server: str | None = None, key: str | None = None,
                 install_id: str | None = None, data_dir: str | Path | None = None):
        env_server = os.environ.get('GARLICSAVES_SERVER')
        self.server = (server or env_server or garlic.DEFAULT_SERVER).rstrip('/')
        self.data_dir = Path(data_dir) if data_dir is not None else None
        self.g = garlic.Garlic(server=self.server, key=key, install_id=install_id)
        self.g.user_agent = garlic.user_agent(self.APP_VERSION)
        self.g.queue_wait = 0          # plain polling; 429s are handled in this wrapper
        self.credentials: dict[str, Any] | None = None
        self._sleep = time.sleep

    # ---- construction ------------------------------------------------------
    @classmethod
    def from_store(cls, data_dir: str | Path | None = None, server: str | None = None) -> 'GarlicClient':
        """Build a client from GARLICSAVES_WORKER_KEY / keychain / stored credentials (may be signed out)."""
        creds = credstore.load_credentials(data_dir)
        c = cls(server=server,
                key=(creds or {}).get('worker_key'),
                install_id=(creds or {}).get('installation_id'),
                data_dir=data_dir)
        c.credentials = creds
        return c

    @property
    def signed_in(self) -> bool:
        return bool(self.g.key)

    @property
    def username(self) -> str | None:
        return (self.credentials or {}).get('username')

    @property
    def key_source(self) -> str | None:
        return (self.credentials or {}).get('source')

    def __repr__(self) -> str:  # never include key/install id
        return 'GarlicClient(server=%r, signed_in=%s)' % (self.server, self.signed_in)

    # ---- device authorization ----------------------------------------------
    def deviceAuthorize(self, name: str = garlic.DEVICE_NAME, on_code: Callable[..., None] | None = None,
                        stop: threading.Event | None = None, limit: float | None = None,
                        on_wait: Callable[[float], None] | None = None, store: bool = True) -> dict[str, Any]:
        """Run the GarlicSaves device-code flow once.

        on_code(user_code, verification_uri, seconds_left) is called with the code to show the user.
        Pending (202) polls continue; 429 slows down; 403 denied, 404 unknown, 410 expired and
        rate-limited code requests raise garlic.SignInError with .code and .status. On success the
        credential is stored via credstore (OS keychain, or GARLICSAVES_* env takes precedence on
        load) and returned as a dict. The worker key is in the return value only, never in errors.
        """
        stop = stop or threading.Event()
        creds = self.g.sign_in(on_code or (lambda *a: None), stop, name=name, limit=limit, on_wait=on_wait)
        self.g.set_signin(creds['worker_key'], creds.get('installation_id'))
        public = {k: creds.get(k) for k in ('worker_key', 'installation_id', 'username', 'priority') if k in creds}
        self.credentials = dict(public)
        if store:
            try:
                backend = credstore.save_credentials(public, self.data_dir)
                self.credentials['source'] = backend
            except credstore.CredStoreError:
                self.credentials['source'] = 'memory'
        return dict(public)

    # ---- compatibility aliases (brief names: deviceAuthorize) ---------------
    authorize = deviceAuthorize

    def signOut(self) -> list[str]:
        """Remove stored credentials and clear the in-memory key. Returns backends cleared."""
        removed = credstore.remove_credentials(self.data_dir)
        self.g.set_signin(None, None)
        self.credentials = None
        return removed

    def account(self) -> dict[str, Any] | None:
        """GET /api/v1/account (username / priority), or None when not signed in."""
        if not self.signed_in:
            raise garlic.NotSignedIn()
        return self.g.account()

    # ---- submit / poll / result --------------------------------------------
    def _fields(self, operation: str, params: dict[str, Any] | None) -> dict[str, str]:
        if operation not in OPERATIONS:
            raise GarlicClientError('unknown operation %r (use %s)' % (operation, ', '.join(OPERATIONS)))
        p = dict(params or {})
        fields: dict[str, str] = {'operation': operation}
        if operation == 'decrypt':
            inc = p.pop('include_sce_sys', True)
            fields['include_sce_sys'] = 'true' if inc in (True, 'true', '1', 1) else 'false'
            fields['platform'] = str(p.pop('platform', 'ps5'))
        elif operation in ('encrypt', 'resign'):
            fields['account_id'] = _check_account(p.pop('account_id', None))
            fields['platform'] = str(p.pop('platform', 'ps5'))
        elif operation == 'createsave':
            fields['account_id'] = _check_account(p.pop('account_id', None))
            name = p.pop('savename', None)
            if not isinstance(name, str) or not name or len(name) > 200 or any(c in name for c in '\r\n\0'):
                raise GarlicClientError('createsave needs savename')
            blocks = p.pop('saveblocks', None)
            if blocks is None or isinstance(blocks, (dict, list, bool)) or str(blocks) == '':
                raise GarlicClientError('createsave needs saveblocks')
            fields['savename'] = name
            fields['saveblocks'] = str(blocks)
            fields['platform'] = str(p.pop('platform', 'ps5'))
        elif operation == 'ppr_derive':
            fields['client_value'] = _check_hex16(p.pop('client_value', None), 'client_value')
            fields['server_value'] = _check_hex16(p.pop('server_value', None), 'server_value')
        for k, v in p.items():
            if isinstance(v, (dict, list, bool)) or v is None:
                raise GarlicClientError('invalid extra job parameter %r' % (k,))
            fields[_form_key(k)] = str(v)
        return fields

    def _prepare_files(self, operation: str, files: Any) -> tuple[Path | None, str | None, Path | None]:
        """Return (upload_path, upload_filename, temp_dir_to_clean)."""
        if operation == 'ppr_derive':
            if files:
                raise GarlicClientError('ppr_derive takes no files')
            return None, None, None
        if files is None:
            if operation == 'createsave':
                return None, None, None
            raise GarlicClientError('%s needs at least one file' % operation)
        if isinstance(files, (str, os.PathLike)):
            paths = [Path(files)]
        else:
            paths = [Path(f) for f in files]
        if not paths:
            if operation == 'createsave':
                return None, None, None
            raise GarlicClientError('%s needs at least one file' % operation)
        if len(paths) == 1 and paths[0].is_dir():
            # zip a directory tree preserving relative paths (e.g. decrypted workspace with sce_sys/param.sfo)
            src_dir = paths[0]
            tmp = Path(tempfile.mkdtemp(prefix='pilgrim-job-'))
            zpath = tmp / 'files.zip'
            with zipfile.ZipFile(zpath, 'w', zipfile.ZIP_DEFLATED) as zf:
                for f in sorted(src_dir.rglob('*')):
                    if f.is_file() and not f.is_symlink():
                        zf.write(f, arcname=f.relative_to(src_dir).as_posix())
            return zpath, 'files.zip', tmp
        for p in paths:
            if not p.is_file():
                raise GarlicClientError('file not found: %s' % p.name)
        if len(paths) == 1:
            return paths[0], paths[0].name, None
        tmp = Path(tempfile.mkdtemp(prefix='pilgrim-job-'))
        zpath = tmp / 'files.zip'
        with zipfile.ZipFile(zpath, 'w', zipfile.ZIP_DEFLATED) as zf:
            used: set[str] = set()
            for i, p in enumerate(paths):
                name = p.name
                if name in used:
                    name = '%d_%s' % (i, name)
                used.add(name)
                zf.write(p, arcname=name)
        return zpath, 'files.zip', tmp

    def _wait_retry(self, seconds: float, stop: threading.Event | None) -> None:
        if stop is not None:
            if stop.wait(seconds):
                raise garlic.Cancelled()
        else:
            self._sleep(seconds)
        # the wait has passed: drop the client-side rate-limit marker set by the 429
        self.g.limited_until = 0.0

    def _retry_rate_limit(self, fn: Callable[[], Any], stop: threading.Event | None, attempts: int = 4) -> Any:
        for i in range(attempts):
            try:
                return fn()
            except garlic.RateLimited as e:
                wait = e.retry_after if e.retry_after is not None else garlic.RATE_WINDOW
                if i == attempts - 1 or wait > _MAX_RATE_WAIT:
                    raise
                self._wait_retry(max(0, wait), stop)
        raise AssertionError('unreachable')

    def _submit_no_file(self, fields: dict[str, str], stop: threading.Event | None = None,
                        on_status: Callable[[str], None] | None = None) -> str:
        args = ['-X', 'POST', self.server + '/api/v1/jobs']
        for k, v in fields.items():
            args += ['--form-string', '%s=%s' % (k, v)]

        def go():
            return self.g._json(args, timeout=self.g.SEND_TIMEOUT)
        j = self._retry_rate_limit(go, stop)
        jid = j.get('job_id') if isinstance(j, dict) else None
        if not isinstance(jid, str) or not jid:
            raise garlic.GarlicError('GarlicSaves returned no job id')
        return jid

    def submitJob(self, operation: str, files: Any = None, params: dict[str, Any] | None = None, *,
                  on_status: Callable[[str], None] | None = None,
                  on_progress: Callable[[dict[str, Any]], None] | None = None,
                  on_trouble: Callable[[Exception], None] | None = None,
                  stop: threading.Event | None = None,
                  filename: str | None = None) -> str:
        """Submit a job (decrypt|encrypt|resign|createsave|ppr_derive) and return its job_id.

        files: one path, or a list of paths (more than one is zipped into `files.zip` because the
        API takes save files or a ZIP); for ppr_derive no files. Parameters:
          encrypt/resign/createsave: account_id (16 hex); createsave: savename, saveblocks;
          ppr_derive: client_value, server_value (16 bytes = 32 hex each);
          decrypt: include_sce_sys (default true), platform (default ps5).
        Files larger than Garlic.CHUNK_SIZE go through the chunked upload API automatically.
        Rate limits (429) are waited out per Retry-After. Never returns or logs a job_token.
        """
        if not self.g.key:
            raise garlic.NotSignedIn()
        fields = self._fields(operation, params)
        src, up_name, tmp = self._prepare_files(operation, files)
        if filename and src is not None:
            up_name = filename
        try:
            if src is None:
                return self._submit_no_file(fields, stop=stop, on_status=on_status)
            def go():
                return self.g._submit(fields, str(src), up_name, stop=stop, on_trouble=on_trouble,
                                      on_progress=on_progress, on_status=on_status)
            return self._retry_rate_limit(go, stop)
        finally:
            if tmp is not None:
                shutil.rmtree(tmp, ignore_errors=True)

    def jobStatus(self, job_id: str) -> dict[str, Any]:
        """One status read (GET /api/v1/jobs/<id>), sanitized (job_token/worker_key/signed URLs removed)."""
        jid = _check_job_id(job_id)
        def go():
            return self.g._json([self.server + '/api/v1/jobs/' + jid])
        j = self._retry_rate_limit(go, None)
        if not isinstance(j, dict):
            raise garlic.GarlicError('bad job status answer')
        return self._sanitize(j)

    def pollJob(self, job_id: str, *, on_progress: Callable[[dict[str, Any]], None] | None = None,
                on_status: Callable[[str], None] | None = None,
                on_trouble: Callable[[Exception], None] | None = None,
                stop: threading.Event | None = None,
                timeout: float | None = None) -> dict[str, Any]:
        """Wait for a job to finish; on_progress hears {'status','position','eta','waited','running'}.

        Returns the completed job's status object (sanitized). Raises garlic.JobFailed on a failed
        job, garlic.JobTimedOut on timeout, garlic.Cancelled when `stop` was set. 429 Retry-After
        is honoured between status checks.
        """
        jid = _check_job_id(job_id)
        while True:
            try:
                j = self.g._wait(jid, timeout=timeout, on_status=on_status, stop=stop,
                                 on_progress=on_progress, on_trouble=on_trouble)
                return self._sanitize(j) if isinstance(j, dict) else {'job_id': jid, 'status': 'done'}
            except garlic.RateLimited as e:
                wait = e.retry_after if e.retry_after is not None else garlic.RATE_WINDOW
                if wait > _MAX_RATE_WAIT:
                    raise
                self._wait_retry(max(0, wait), stop)

    def downloadResult(self, job_id: str, out_path: str | Path, *,
                       stop: threading.Event | None = None,
                       on_status: Callable[[str], None] | None = None) -> Path:
        """Download a finished job's result to out_path. Retries transient failures; returns the path."""
        jid = _check_job_id(job_id)
        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        self._retry_rate_limit(lambda: self.g._result(jid, str(out), stop=stop, on_status=on_status), stop)
        return out

    def downloadResultJson(self, job_id: str, *, timeout: float | None = None) -> Any:
        """Download a JSON result (e.g. ppr_derive keys) to a temp file, parse it and sanitize it."""
        tmpd = Path(tempfile.mkdtemp(prefix='pilgrim-result-'))
        try:
            p = self.downloadResult(job_id, tmpd / 'result.json')
            try:
                return self._sanitize(json.loads(p.read_text('utf-8')))
            except ValueError:
                raise garlic.BadResult('result is not JSON') from None
        finally:
            shutil.rmtree(tmpd, ignore_errors=True)

    def listJobs(self) -> Any:
        """GET /api/v1/jobs (50 recent jobs), sanitized."""
        def go():
            return self.g._json([self.server + '/api/v1/jobs'])
        return self._sanitize(self._retry_rate_limit(go, None))

    def stats(self) -> dict[str, Any]:
        """Public stats (GET /api/v1/stats); no worker key sent."""
        j = self.g._json([self.server + '/api/v1/stats'], key=False)
        return self._sanitize(j) if isinstance(j, dict) else {}

    # ---- high-level flows ---------------------------------------------------
    def decryptImage(self, image_path: str | Path, out_dir: str | Path,
                     companion: str | Path | None = None, *,
                     platform: str = 'ps5', on_status=None, on_progress=None, stop=None,
                     timeout: float | None = None,
                     on_job: Callable[[str], None] | None = None) -> Path:
        """Decrypt an image (+ optional sealed-key .bin companion) and extract the ZIP into out_dir.

        platform 'ps5' (sdimg file) or 'ps4' (save image + its .bin companion).
        Returns the top-level extracted folder. Safe against zip bombs and path traversal.
        """
        files = [Path(image_path)]
        if companion is not None:
            files.append(Path(companion))
        params: dict[str, Any] = {}
        if platform != 'ps5':
            params['platform'] = platform
        jid = self.submitJob('decrypt', files, params, on_status=on_status, on_progress=on_progress, stop=stop)
        if on_job:
            on_job(jid)
        self.pollJob(jid, on_status=on_status, on_progress=on_progress, stop=stop, timeout=timeout)
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        tmpd = Path(tempfile.mkdtemp(prefix='pilgrim-dec-'))
        try:
            z = self.downloadResult(jid, tmpd / 'result.zip', stop=stop, on_status=on_status)
            return _extract_zip_safe(z, out)
        finally:
            shutil.rmtree(tmpd, ignore_errors=True)

    def encryptFiles(self, files: Any, account_id: str, out_image: str | Path, *,
                     platform: str = 'ps5',
                     on_status=None, on_progress=None, stop=None, timeout: float | None = None,
                     on_job: Callable[[str], None] | None = None) -> Path:
        """Encrypt decrypted save files (or a ZIP, including sce_sys/param.sfo) for account_id into out_image.

        PS5 returns one encrypted image. For PS4 use encryptFilesToDir (save + .bin pair).
        """
        params: dict[str, Any] = {'account_id': _check_account(account_id)}
        if platform != 'ps5':
            params['platform'] = platform
        jid = self.submitJob('encrypt', files, params,
                             on_status=on_status, on_progress=on_progress, stop=stop)
        if on_job:
            on_job(jid)
        self.pollJob(jid, on_status=on_status, on_progress=on_progress, stop=stop, timeout=timeout)
        if platform != 'ps5':
            raise GarlicClientError('PS4 encrypt returns multiple files; use encryptFilesToDir')
        return self._single_image_result('encrypt', jid, Path(out_image), stop=stop, on_status=on_status)

    def encryptFilesToDir(self, files: Any, account_id: str, out_dir: str | Path, *,
                          platform: str = 'ps4',
                          on_status=None, on_progress=None, stop=None, timeout: float | None = None,
                          on_job: Callable[[str], None] | None = None) -> list[Path]:
        """Encrypt and extract every result file (PS4 save + .bin sealed key) into out_dir."""
        params: dict[str, Any] = {'account_id': _check_account(account_id), 'platform': platform}
        jid = self.submitJob('encrypt', files, params,
                             on_status=on_status, on_progress=on_progress, stop=stop)
        if on_job:
            on_job(jid)
        self.pollJob(jid, on_status=on_status, on_progress=on_progress, stop=stop, timeout=timeout)
        out = Path(out_dir)
        if out.exists():
            shutil.rmtree(out, ignore_errors=True)
        out.mkdir(parents=True, exist_ok=True)
        tmpd = Path(tempfile.mkdtemp(prefix='pilgrim-enc-'))
        try:
            z = self.downloadResult(jid, tmpd / 'result.zip', stop=stop, on_status=on_status)
            top = _extract_zip_safe(z, tmpd / 'x')
            src = top if top.is_dir() else (tmpd / 'x')
            got: list[Path] = []
            for p in sorted(src.rglob('*')):
                if p.is_file():
                    rel = p.relative_to(src)
                    dest = out / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(p, dest)
                    got.append(dest)
            if not got:
                raise garlic.BadResult('encrypt result is empty')
            return got
        finally:
            shutil.rmtree(tmpd, ignore_errors=True)

    def resignImage(self, image_path: str | Path, account_id: str, out_image: str | Path, *,
                    on_status=None, on_progress=None, stop=None, timeout: float | None = None,
                    on_job: Callable[[str], None] | None = None) -> Path:
        jid = self.submitJob('resign', [Path(image_path)], {'account_id': _check_account(account_id)},
                             on_status=on_status, on_progress=on_progress, stop=stop)
        if on_job:
            on_job(jid)
        self.pollJob(jid, on_status=on_status, on_progress=on_progress, stop=stop, timeout=timeout)
        return self._single_image_result('resign', jid, Path(out_image), stop=stop, on_status=on_status)

    def _single_image_result(self, op: str, jid: str, out_image: Path, *, stop=None, on_status=None) -> Path:
        tmpd = Path(tempfile.mkdtemp(prefix='pilgrim-img-'))
        try:
            z = self.downloadResult(jid, tmpd / 'result.zip', stop=stop, on_status=on_status)
            return Path(self.g._image_result(op, str(z), str(out_image)))
        finally:
            shutil.rmtree(tmpd, ignore_errors=True)

    def pprDerive(self, client_value: str, server_value: str, *, timeout: float | None = None,
                  on_status=None, wanted=None) -> bytes:
        """Transfer keys from a ppr_derive job (40 raw bytes), via Garlic.derive's hedged request."""
        _check_hex16(client_value, 'client_value')
        _check_hex16(server_value, 'server_value')
        if not self.signed_in:
            raise garlic.NotSignedIn()
        return self.g.derive(client_value, server_value, timeout=timeout, on_status=on_status, wanted=wanted)

    # ---- secret handling ----------------------------------------------------
    def _sanitize(self, obj: Any) -> Any:
        secrets_ = [s for s in (self.g.key,) if s]

        def rec(v: Any) -> Any:
            if isinstance(v, dict):
                out = {}
                for k, val in v.items():
                    if isinstance(k, str) and k.lower() in ('job_token', 'worker_key', 'signed_url',
                                                             'authorization', 'token', 'key'):
                        out[k] = '***'
                    else:
                        out[k] = rec(val)
                return out
            if isinstance(v, list):
                return [rec(x) for x in v]
            if isinstance(v, str):
                s = v
                for sec in secrets_:
                    s = s.replace(sec, '<worker key>')
                s = re.sub(r'(https?://[^\s"\'<>]*[?&](?:token|sig|signature|X-Amz-Signature|X-Amz-Credential)=)[^\s"\'&]+',
                           r'\1<redacted>', s)
                return s
            return v
        return rec(obj)


def _extract_zip_safe(zip_path: Path, out_dir: Path) -> Path:
    """Extract a decrypt result ZIP safely (same guards as garlic.Garlic.decrypt) and return the top folder."""
    try:
        with zipfile.ZipFile(zip_path) as zf:
            infos = zf.infolist()
            if not infos:
                raise garlic.BadResult('decrypt result is empty')
            if len(infos) > RESULT_MAX_ENTRIES or sum(i.file_size for i in infos) > RESULT_MAX_UNPACKED:
                raise garlic.BadResult('decrypt result is too big')
            for i in infos:
                n = i.filename.replace('\\', '/')
                if n.startswith('/') or '..' in n.split('/') or ':' in n:
                    raise garlic.GarlicError('unsafe archive')
            zf.extractall(out_dir)
            top = infos[0].filename.split('/')[0]
    except zipfile.BadZipFile:
        raise garlic.BadResult('decrypt result is not a ZIP') from None
    return out_dir / top


def describe_error(e: BaseException, key: str | None = None) -> dict[str, Any]:
    """Map a garlic/dl2garlic exception to a UI-friendly dict; never contains secrets."""
    def clean(msg: str) -> str:
        s = garlic.scrub_net(str(msg), (key,) if key else ())
        s = re.sub(r'([?&](?:token|sig|signature|job_token|X-Amz-Signature|X-Amz-Credential|key)=)[^\s&"\'<>]+',
                   r'\1<redacted>', s)
        return s[:300]

    if isinstance(e, garlic.SignInError):
        actions = {'rate_limited': 'wait', 'cancelled': 'cancel', 'expired': 'restart-sign-in',
                   'refused': 'deny', 'bad_answer': 'restart-sign-in', 'unavailable': 'retry',
                   'unreachable': 'retry', 'bad_link': 'restart-sign-in'}
        return {'code': e.code, 'message': clean(e), 'status': e.status,
                'retry_after': getattr(e, 'wait', None),
                'action': actions.get(e.code, 'retry')}
    if isinstance(e, garlic.KeyDisabled):
        return {'code': 'key_disabled', 'message': clean(e), 'status': e.status,
                'action': 're-auth', 'detail': '403 key_in_use or key refused: sign in again'}
    if isinstance(e, garlic.RateLimited):
        return {'code': 'rate_limited', 'message': clean(e), 'status': 429,
                'retry_after': e.retry_after, 'action': 'wait'}
    if isinstance(e, garlic.BadRequest):
        return {'code': 'bad_request', 'message': clean(e), 'status': e.status, 'action': 'fix-arguments'}
    if isinstance(e, garlic.NotSignedIn):
        return {'code': 'not_signed_in', 'message': clean(e), 'action': 'sign-in'}
    if isinstance(e, garlic.JobFailed):
        return {'code': 'job_failed', 'message': clean(e), 'action': 'report-or-retry'}
    if isinstance(e, (garlic.JobTimedOut, garlic.QueueWaitOver)):
        return {'code': 'timeout', 'message': clean(e), 'action': 'retry-or-cancel'}
    if isinstance(e, garlic.QueueBusy):
        return {'code': 'queue_busy', 'message': clean(e), 'action': 'wait'}
    if isinstance(e, garlic.UploadConflict):
        return {'code': 'upload_conflict', 'message': clean(e), 'action': 'retry'}
    if isinstance(e, garlic.UploadFailed):
        return {'code': 'upload_failed', 'message': clean(e), 'action': 'retry'}
    if isinstance(e, garlic.Challenged):
        return {'code': 'challenged', 'message': clean(e), 'action': 'retry'}
    if isinstance(e, (garlic.Unavailable, garlic.NetworkError)):
        return {'code': 'unavailable', 'message': clean(e), 'action': 'retry'}
    if isinstance(e, garlic.BadResult):
        return {'code': 'bad_result', 'message': clean(e), 'action': 'retry'}
    if isinstance(e, garlic.LocalFileError):
        return {'code': 'local_file', 'message': clean(e), 'action': 'fix-file'}
    if isinstance(e, garlic.Cancelled):
        return {'code': 'cancelled', 'message': 'cancelled', 'action': 'cancel'}
    if isinstance(e, GarlicClientError):
        return {'code': 'bad_request', 'message': clean(e), 'action': 'fix-arguments'}
    if isinstance(e, garlic.GarlicError):
        return {'code': 'garlic_error', 'message': clean(e), 'action': 'retry'}
    return {'code': 'error', 'message': clean(e), 'action': 'retry'}
