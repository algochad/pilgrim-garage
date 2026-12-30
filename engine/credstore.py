# Pilgrim Garage - GarlicSaves credential storage.
#
# Keeps the worker key, installation ID and username OUT of logs and UI. Storage order:
#   1. environment (development only): GARLICSAVES_WORKER_KEY / GARLICSAVES_INSTALLATION_ID
#   2. OS keychain: `keyring` module when installed; macOS `security`; Linux `secret-tool`;
#      Windows DPAPI-encrypted file (current-user scope)
#   3. private file <data_dir>/credential.json (mode 0600) as a documented fallback
# Every function is silent about secret values; errors name only the backend.
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import garlic

SERVICE = 'PilgrimGarage'
ACCOUNT = 'garlicsaves'
FIELDS = ('worker_key', 'installation_id', 'username', 'priority', 'until')


class CredStoreError(Exception):
    """Storage backend failure (never includes the credential)."""


def _clean(creds: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    key = creds.get('worker_key')
    if not garlic.valid_key(key):
        raise CredStoreError('refusing to store an invalid worker key')
    out['worker_key'] = key
    inst = creds.get('installation_id')
    if inst is not None:
        inst = str(inst)
        if not garlic.INSTALL_RE.fullmatch(inst):
            raise CredStoreError('refusing to store an invalid installation ID')
        out['installation_id'] = inst
    user = creds.get('username')
    if isinstance(user, str) and user:
        out['username'] = user
    if 'priority' in creds and creds.get('priority') in (True, False, None):
        out['priority'] = creds.get('priority')
    if isinstance(creds.get('until'), (int, float)) and not isinstance(creds.get('until'), bool):
        out['until'] = float(creds['until'])
    return out


def env_credentials() -> dict[str, Any] | None:
    """Credentials from the development environment variables, or None."""
    key = os.environ.get('GARLICSAVES_WORKER_KEY')
    if not garlic.valid_key(key):
        return None
    inst = os.environ.get('GARLICSAVES_INSTALLATION_ID')
    if inst and not garlic.INSTALL_RE.fullmatch(inst):
        inst = None
    return {'worker_key': key, 'installation_id': inst or None,
            'username': os.environ.get('GARLICSAVES_USERNAME') or 'dev', 'source': 'env'}


# --------------------------------------------------------------------------- private file

def _cred_file(data_dir: Path) -> Path:
    return data_dir / 'credential.json'


def _read_private(data_dir: Path) -> dict[str, Any] | None:
    p = _cred_file(data_dir)
    try:
        data = json.loads(p.read_text('utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not garlic.valid_key(data.get('worker_key')):
        return None
    data['source'] = 'file'
    return data


def _write_private(data_dir: Path, creds: dict[str, Any]) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(data_dir, 0o700)
    except OSError:
        pass
    p = _cred_file(data_dir)
    tmp = p.with_name(p.name + '.tmp')
    payload = json.dumps(creds, separators=(',', ':'))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, payload.encode('utf-8'))
        os.fsync(fd)
    finally:
        os.close(fd)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, p)


def _remove_private(data_dir: Path) -> bool:
    removed = False
    for p in (_cred_file(data_dir), data_dir / 'credential.dpapi'):
        try:
            p.unlink()
            removed = True
        except OSError:
            pass
    return removed


# --------------------------------------------------------------------------- Windows DPAPI

def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(data, len(data))
    in_blob = DATA_BLOB(len(data), buf)
    out_blob = DATA_BLOB()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    if protect:
        ok = fn(ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob))
    else:
        ok = fn(ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob))
    if not ok:
        raise OSError('DPAPI call failed')
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _read_dpapi(data_dir: Path) -> dict[str, Any] | None:
    p = data_dir / 'credential.dpapi'
    try:
        raw = _dpapi(p.read_bytes(), False)
        data = json.loads(raw.decode('utf-8'))
    except Exception:
        return None
    if not isinstance(data, dict) or not garlic.valid_key(data.get('worker_key')):
        return None
    data['source'] = 'dpapi'
    return data


def _write_dpapi(data_dir: Path, creds: dict[str, Any]) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    blob = _dpapi(json.dumps(creds, separators=(',', ':')).encode('utf-8'), True)
    p = data_dir / 'credential.dpapi'
    tmp = p.with_name(p.name + '.tmp')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, blob)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, p)


# --------------------------------------------------------------------------- OS keychain backends

def _keyring_get() -> Any | None:
    try:
        import keyring  # type: ignore
    except Exception:
        return None
    return keyring


def _mac_security(args: list[str], stdin: str | None = None) -> subprocess.CompletedProcess | None:
    exe = shutil.which('security')
    if not exe:
        return None
    try:
        return subprocess.run([exe, *args], input=stdin, capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _secret_tool(args: list[str], stdin: str | None = None) -> subprocess.CompletedProcess | None:
    exe = shutil.which('secret-tool')
    if not exe:
        return None
    try:
        return subprocess.run([exe, *args], input=stdin, capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _backend_read(data_dir: Path) -> tuple[dict[str, Any] | None, str | None]:
    # 1. keyring module
    keyring = _keyring_get()
    if keyring is not None:
        try:
            raw = keyring.get_password(SERVICE, ACCOUNT)
            if raw:
                data = json.loads(raw)
                if isinstance(data, dict) and garlic.valid_key(data.get('worker_key')):
                    data['source'] = 'keyring'
                    return data, 'keyring'
        except Exception:
            pass
    # 2. macOS Keychain
    if sys.platform == 'darwin':
        r = _mac_security(['find-generic-password', '-s', SERVICE, '-a', ACCOUNT, '-w'])
        if r is not None and r.returncode == 0 and r.stdout.strip():
            try:
                data = json.loads(r.stdout.strip())
                if isinstance(data, dict) and garlic.valid_key(data.get('worker_key')):
                    data['source'] = 'macos-keychain'
                    return data, 'macos-keychain'
            except ValueError:
                pass
    # 3. Linux Secret Service
    if sys.platform.startswith('linux'):
        r = _secret_tool(['lookup', 'service', SERVICE, 'account', ACCOUNT])
        if r is not None and r.returncode == 0 and r.stdout.strip():
            try:
                data = json.loads(r.stdout.strip())
                if isinstance(data, dict) and garlic.valid_key(data.get('worker_key')):
                    data['source'] = 'secret-service'
                    return data, 'secret-service'
            except ValueError:
                pass
    # 4. Windows DPAPI file
    if os.name == 'nt':
        data = _read_dpapi(data_dir)
        if data:
            return data, 'dpapi'
    # 5. private file fallback
    data = _read_private(data_dir)
    if data:
        return data, 'file'
    return None, None


def load_credentials(data_dir: str | Path | None = None) -> dict[str, Any] | None:
    """Return stored credentials (or dev env credentials), with a 'source' key, or None.

    Never raises for missing/corrupt storage. Environment variables take precedence.
    """
    env = env_credentials()
    if env is not None:
        return env
    base = Path(data_dir) if data_dir is not None else _default_data_dir()
    try:
        data, _ = _backend_read(base)
        return data
    except Exception:
        return None


def save_credentials(creds: dict[str, Any], data_dir: str | Path | None = None) -> str:
    """Persist credentials; returns the backend name used ('keyring'|'macos-keychain'|'secret-service'|
    'dpapi'|'file'). Never returns or logs secret values."""
    base = Path(data_dir) if data_dir is not None else _default_data_dir()
    clean = _clean(creds)
    keyring = _keyring_get()
    if keyring is not None:
        try:
            keyring.set_password(SERVICE, ACCOUNT, json.dumps(clean, separators=(',', ':')))
            return 'keyring'
        except Exception:
            pass
    if sys.platform == 'darwin':
        r = _mac_security(['add-generic-password', '-U', '-s', SERVICE, '-a', ACCOUNT, '-w',
                           json.dumps(clean, separators=(',', ':'))])
        if r is not None and r.returncode == 0:
            return 'macos-keychain'
    if sys.platform.startswith('linux'):
        r = _secret_tool(['store', '--label=Pilgrim Garage GarlicSaves', 'service', SERVICE,
                          'account', ACCOUNT], stdin=json.dumps(clean, separators=(',', ':')))
        if r is not None and r.returncode == 0:
            return 'secret-service'
    if os.name == 'nt':
        try:
            _write_dpapi(base, clean)
            return 'dpapi'
        except Exception:
            pass
    _write_private(base, clean)
    return 'file'


def remove_credentials(data_dir: str | Path | None = None) -> list[str]:
    """Remove stored credentials from every backend; returns the backends that had/removed something."""
    base = Path(data_dir) if data_dir is not None else _default_data_dir()
    removed: list[str] = []
    keyring = _keyring_get()
    if keyring is not None:
        try:
            keyring.delete_password(SERVICE, ACCOUNT)
            removed.append('keyring')
        except Exception:
            pass
    if sys.platform == 'darwin':
        r = _mac_security(['delete-generic-password', '-s', SERVICE, '-a', ACCOUNT])
        if r is not None and r.returncode == 0:
            removed.append('macos-keychain')
    if sys.platform.startswith('linux'):
        r = _secret_tool(['clear', 'service', SERVICE, 'account', ACCOUNT])
        if r is not None and r.returncode == 0:
            removed.append('secret-service')
    if _remove_private(base):
        removed.append('file')
    return removed


def _default_data_dir() -> Path:
    if os.environ.get('PILGRIM_DATA'):
        return Path(os.environ['PILGRIM_DATA'])
    if os.name == 'nt':
        return Path(os.environ.get('APPDATA') or Path.home() / 'AppData' / 'Roaming') / 'PilgrimGarage'
    if sys.platform == 'darwin':
        return Path.home() / 'Library' / 'Application Support' / 'PilgrimGarage'
    return Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share') / 'pilgrim-garage'


def storage_description(data_dir: str | Path | None = None) -> str:
    """Where credentials would be stored on this computer (no secret)."""
    if env_credentials() is not None:
        return 'environment variables (GARLICSAVES_WORKER_KEY)'
    if _keyring_get() is not None:
        return 'OS keychain (keyring: %s/%s)' % (SERVICE, ACCOUNT)
    if sys.platform == 'darwin' and shutil.which('security'):
        return 'macOS Keychain (%s/%s)' % (SERVICE, ACCOUNT)
    if sys.platform.startswith('linux') and shutil.which('secret-tool'):
        return 'Secret Service (%s/%s)' % (SERVICE, ACCOUNT)
    if os.name == 'nt':
        return 'Windows DPAPI file (%s/credential.dpapi)' % (Path(data_dir) if data_dir else _default_data_dir())
    base = Path(data_dir) if data_dir is not None else _default_data_dir()
    return 'private file %s (mode 600; keychain tooling not found)' % (base / 'credential.json')
