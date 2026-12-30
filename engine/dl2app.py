# Pilgrim Garage - local desktop app engine (web UI served to the browser/window).
#
# One guided window: Connect -> Sign in -> Pair -> Download -> Edit -> Send back, plus Library
# (Saved Saves) and Safety/About.  PS5 transport is the retail Data Transfer flow implemented by
# vendor/poc (from GarlicTransfer / Save Garage); no jailbreak path exists.  PC .sav mode is the
# offline second mode sharing engine/dl2save.py.
from __future__ import annotations

import gzip
import hashlib
import json
import os
import platform
import re
import secrets
import shutil
import socket
import sqlite3
import struct
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.request
import webbrowser
from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import credstore, dl2garlic, dl2save, gameformats, garlic
from .dl2garlic import GarlicClient, describe_error

APP_NAME = 'Pilgrim Garage'
APP_VERSION = '0.1.0'
ROOT = Path(getattr(sys, '_MEIPASS', None) or Path(__file__).resolve().parent.parent)
VENDOR = ROOT / 'vendor'
UI_DIR = ROOT / 'ui'
DL2_TITLES = {
    'PPSA02261': 'NA', 'PPSA02262': 'EU', 'PPSA04124': 'EU', 'PPSA04197': 'JP',
}
# DL2 + The Beast PS5 title IDs. DL1 and DL2 PS4 saves use the separate PS4 USB-pair flow.
GAME_TITLES = gameformats.GAME_TITLES
SUPPORTED_TITLES = set(GAME_TITLES)
KNOWN_BAD_SEND = {'14.40'}        # send-back reported broken (Save Garage issue #126)
MIN_FREE = 256 * 1024 * 1024
PAIR_DURATION = 300
DEFAULT_PORTS = {'command': 1004, 'data': 1005, 'discovery': 1006}

DATA: Path = credstore._default_data_dir()
LOCK = threading.RLock()
LOG_LINES: deque[str] = deque(maxlen=300)
STATE: dict[str, Any] = {}
CLIENT: dict[str, Any] = {'c': None}
RELAY: dict[str, Any] = {'r': None}
PROC: dict[str, Any] = {'p': None}
CANCEL = threading.Event()
SEND_RATE_LIMIT: dict[str, Any] = {'msg': None}
CHOICE = {'event': threading.Event(), 'owner': None, 'title': None}
OPEN: dict[str, Any] = {'session': None, 'save': None}
RESTORE: dict[str, Any] = {'sessionId': None}
CONFIG: dict[str, Any] = {}


class AppError(Exception):
    def __init__(self, code: str, detail: str | None = None, status: int = 400):
        self.code = code
        self.detail = detail
        self.status = status
        super().__init__('%s%s' % (code, ': ' + detail if detail else ''))


# --------------------------------------------------------------------------- basics

def data_dir() -> Path:
    return DATA


def ensure_data() -> None:
    for sub in ('library', 'consoles', 'logs', 'pc'):
        (data_dir() / sub).mkdir(parents=True, exist_ok=True)


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text('utf-8'))
    except (OSError, ValueError):
        return default


def _write_json(path: Path, obj: Any) -> None:
    _atomic_write(path, (json.dumps(obj, indent=2) + '\n').encode('utf-8'))


def add_log(msg: str) -> str:
    s = garlic.scrub_net(str(msg), _secret_list())
    s = ''.join(c if c.isprintable() or c == ' ' else ' ' for c in s)[:500]
    with LOCK:
        LOG_LINES.append(s)
        STATE.setdefault('logs', [])
        STATE['logs'] = list(LOG_LINES)[-120:]
    try:
        with (data_dir() / 'logs' / 'app.log').open('a', encoding='utf-8') as f:
            f.write('%s %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), s))
    except OSError:
        pass
    return s


def _secret_list() -> tuple[str, ...]:
    c = CLIENT.get('c')
    key = getattr(getattr(c, 'g', None), 'key', None) if c else None
    return (key,) if key else ()


def public_error(e: BaseException) -> dict[str, Any]:
    if isinstance(e, AppError):
        return {'code': e.code, 'message': e.detail or e.code}
    c = CLIENT.get('c')
    key = getattr(getattr(c, 'g', None), 'key', None) if c else None
    d = describe_error(e, key)
    return {'code': d.get('code', 'error'), 'message': d.get('message', str(e)),
            'action': d.get('action'), 'retry_after': d.get('retry_after')}


def client() -> GarlicClient:
    if CLIENT['c'] is None:
        c = GarlicClient.from_store(data_dir())
        c.g.user_agent = garlic.user_agent(APP_VERSION)
        CLIENT['c'] = c
    return CLIENT['c']


def _relay_log(m: Any) -> None:
    msg = str(m)
    add_log('[keys] ' + msg)
    if 'rate limited by GarlicSaves' not in msg:
        return
    with LOCK:
        sending = (STATE.get('send') or {}).get('stage') in ('sending', 'preparing')
        if sending:
            SEND_RATE_LIMIT['msg'] = msg
            STATE['send']['message'] = 'GarlicSaves rate-limited the key service; stopping this transfer…'
    p = PROC.get('p')
    if sending and p is not None and p.poll() is None:
        try:
            p.terminate()
        except OSError:
            pass


def _rate_limit_text(msg: str) -> str:
    m = re.search(r'retry after (\d+)\s*s', msg or '')
    extra = ''
    if m:
        secs = int(m.group(1))
        hours, rem = divmod(secs, 3600)
        mins = rem // 60
        extra = ' GarlicSaves says try again in about %d h %d min.' % (hours, mins) if hours else ' GarlicSaves says try again in about %d min.' % max(1, mins)
    return ('GarlicSaves rate-limited the key service during the transfer, so the PS5 did not receive the save.'
            + extra + ' Wait until then, then click Send save to PS5 again — the prepared save is reused, no new Prepare/encrypt needed.')


def get_relay() -> garlic.OracleRelay:
    c = client()
    if not c.signed_in:
        raise AppError('not_signed_in', 'Sign in to GarlicSaves first')
    with LOCK:
        if RELAY['r'] is None:
            RELAY['r'] = garlic.OracleRelay(c.g, log=_relay_log, wait=lambda: 90)
        return RELAY['r']


def firmware_display(raw: Any) -> str:
    s = re.sub(r'[^0-9a-fA-F]', '', str(raw or ''))
    if len(s) >= 4:
        return s[:2] + '.' + s[2:4]
    return str(raw or 'unknown')


def firmware_bad(raw: Any) -> bool:
    return firmware_display(raw) in KNOWN_BAD_SEND


def load_config() -> None:
    global CONFIG
    CONFIG = _read_json(data_dir() / 'config.json', {})
    if not isinstance(CONFIG, dict):
        CONFIG = {}


def save_config() -> None:
    try:
        _write_json(data_dir() / 'config.json', CONFIG)
        try:
            os.chmod(data_dir() / 'config.json', 0o600)
        except OSError:
            pass
    except OSError:
        pass


def console_dir(console: dict[str, Any]) -> Path:
    return data_dir() / 'consoles' / str(console.get('hostId', '')).lower()


def prefix_path(console: dict[str, Any]) -> Path:
    return (console_dir(console) / ('pairing-%s.bin' % str(console.get('firmware', '')).upper())).resolve()


def valid_prefix(console: dict[str, Any]) -> bool:
    p = prefix_path(console)
    try:
        return p.is_file() and not p.is_symlink() and p.stat().st_size == 32
    except OSError:
        return False


def console_public(c: dict[str, Any]) -> dict[str, Any]:
    out = dict(c)
    out['firmwareDisplay'] = firmware_display(c.get('firmware'))
    out['badSend'] = firmware_bad(c.get('firmware'))
    out['paired'] = valid_prefix(c)
    return out


# --------------------------------------------------------------------------- library

def load_library() -> list[dict[str, Any]]:
    lib = _read_json(data_dir() / 'library.json', [])
    return lib if isinstance(lib, list) else []


def save_library(entries: list[dict[str, Any]]) -> None:
    _write_json(data_dir() / 'library.json', entries)


def library_update(entry: dict[str, Any]) -> None:
    with LOCK:
        entries = load_library()
        for i, e in enumerate(entries):
            if e.get('id') == entry.get('id'):
                entries[i] = entry
                break
        else:
            entries.insert(0, entry)
        save_library(entries)


def library_entry(sid: str) -> dict[str, Any] | None:
    for e in load_library():
        if e.get('id') == sid:
            return e
    return None


def _ps5_group_key(e: dict[str, Any]) -> str:
    con = e.get('console') or {}
    return 'ps5|%s|%s|%s' % (
        con.get('hostId') or con.get('host') or con.get('name') or '',
        e.get('owner') or '', e.get('title') or '')


def _enrich_library(entries: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    raw = entries if entries is not None else load_library()
    out: list[dict[str, Any]] = []
    for e in raw:
        x = dict(e)
        if x.get('source') == 'ps5':
            x['groupKey'] = _ps5_group_key(x)
            con = x.get('console') or {}
            x['groupLabel'] = ' · '.join(str(v) for v in (
                con.get('name') or con.get('hostId') or 'PS5', x.get('title') or '',
                x.get('ownerName') or x.get('owner') or '') if v)
            if not isinstance(x.get('changes'), list):
                cj = session_dir(str(x.get('id') or '')) / 'changes.json'
                if cj.is_file():
                    try:
                        saved = json.loads(cj.read_text(encoding='utf-8')).get('changes')
                        if isinstance(saved, list):
                            x['changes'] = saved
                    except (OSError, ValueError):
                        pass
        elif x.get('source') == 'ps4':
            x['groupKey'] = 'ps4|' + str(x.get('id') or '')
            x['groupLabel'] = 'PS4 save · ' + ' · '.join(str(v) for v in (
                x.get('gameName') or '', x.get('title') or '', x.get('progressFile') or '') if v)
            x['isLatest'] = True
        else:
            x['groupKey'] = 'pc|' + str(x.get('id') or '')
            x['groupLabel'] = 'PC save · ' + ' · '.join(str(v) for v in (
                x.get('gameName') or '', x.get('progressFile') or x.get('id') or '') if v)
            x['isLatest'] = True
        out.append(x)
    groups: dict[str, list[dict[str, Any]]] = {}
    for x in out:
        if x.get('source') == 'ps5':
            groups.setdefault(x['groupKey'], []).append(x)
    for key, items in groups.items():
        items.sort(key=lambda z: (str(z.get('createdAt') or ''), str(z.get('id') or '')))
        n = len(items)
        for i, e in enumerate(items, 1):
            e['downloadNumber'] = i
            e['totalDownloads'] = n
            e['isLatest'] = (i == n)
            e['latestId'] = items[-1].get('id')
            e['newerId'] = items[i].get('id') if i < n else None
            e['newerNumber'] = (i + 1) if i < n else None
    out.sort(key=lambda z: (str(z.get('createdAt') or ''), str(z.get('id') or '')), reverse=True)
    return out


def _enriched_entry(sid: str) -> dict[str, Any] | None:
    for e in _enrich_library():
        if e.get('id') == sid:
            return e
    return None


def _stale_message(entry: dict[str, Any]) -> str:
    return ('This is an OLDER download (Download %s of %s). A newer download exists: Download %s. '
            'Open Download %s in Saved Saves to edit and send the current save from your PS5. '
            'To send this older download anyway, tick "Use this older download anyway".'
            % (entry.get('downloadNumber', '?'), entry.get('totalDownloads', '?'),
               entry.get('newerNumber', '?'), entry.get('newerNumber', '?')))


def _check_stale(sid: str, allow_stale: bool = False) -> None:
    if allow_stale:
        return
    entry = _enriched_entry(sid)
    if not entry or entry.get('source') != 'ps5':
        return
    if not entry.get('isLatest', True):
        raise AppError('stale_download', _stale_message(entry))


def _stale_fields(entry: dict[str, Any]) -> dict[str, Any]:
    if entry.get('source') != 'ps5':
        return {'downloadNumber': None, 'totalDownloads': None, 'isLatest': True,
                'stale': False, 'newerId': None, 'newerNumber': None}
    return {'downloadNumber': entry.get('downloadNumber'),
            'totalDownloads': entry.get('totalDownloads'),
            'isLatest': entry.get('isLatest', True),
            'stale': not entry.get('isLatest', True),
            'latestId': entry.get('latestId') or entry.get('id'),
            'newerId': entry.get('newerId'), 'newerNumber': entry.get('newerNumber')}


def session_dir(sid: str) -> Path:
    return data_dir() / 'library' / sid


# --------------------------------------------------------------------------- discovery

def _local_ipv4_routes() -> list[tuple[str, str]]:
    routes = [('', '255.255.255.255')]
    seen = set()
    try:
        ips = set(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        ips = set()
    # add primary interface addresses via a UDP connect trick (no packet sent)
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(('8.8.8.8', 80))
            ips.add(s.getsockname()[0])
        finally:
            s.close()
    except OSError:
        pass
    for ip in sorted(ips):
        if ip.startswith(('127.', '169.254.', '198.18.')) or ip in seen:
            continue
        seen.add(ip)
        routes.append((ip, ip.rsplit('.', 1)[0] + '.255'))
    return routes


def _sweep(timeout: float = 2.2) -> list[dict[str, Any]]:
    """Unicast SRCH to every address in the local /24(s), repeated while listening (many Wi-Fi
    networks drop UDP broadcasts and a single burst can miss a busy console)."""
    sys.path.insert(0, str(VENDOR))
    try:
        from poc.dt_discovery import SRCH, parse_response
    finally:
        try:
            sys.path.remove(str(VENDOR))
        except ValueError:
            pass
    found: dict[str, dict[str, Any]] = {}
    socks: list[tuple[socket.socket, str]] = []
    import select
    try:
        for ip, _bc in _local_ipv4_routes()[1:]:
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.bind((ip, 0))
                s.setblocking(False)
                socks.append((s, ip))
            except OSError:
                continue
        targets: list[tuple[socket.socket, str]] = []
        for s, ip in socks:
            prefix = ip.rsplit('.', 1)[0]
            for n in range(1, 255):
                host = '%s.%d' % (prefix, n)
                if host != ip:
                    targets.append((s, host))
        end = time.monotonic() + timeout
        next_send = 0.0
        while socks and time.monotonic() < end:
            now = time.monotonic()
            if now >= next_send:
                for s, host in targets:
                    if host in found or not s.fileno() >= 0:
                        continue
                    try:
                        s.sendto(SRCH, (host, DEFAULT_PORTS['discovery']))
                    except OSError:
                        pass
                next_send = now + 0.35
            readable, _, _ = select.select([s for s, _ in socks], [], [], 0.08)
            for s in readable:
                while True:
                    try:
                        data, addr = s.recvfrom(4096)
                    except (BlockingIOError, OSError):
                        break
                    if data.startswith(b'HTTP/1.1') and addr[0] not in found:
                        found[addr[0]] = parse_response(data, addr)
    finally:
        for s, _ in socks:
            s.close()
    return list(found.values())


def probe_host(host: str, timeout: float = 1.5) -> dict[str, Any] | None:
    """Send SRCH directly to one PS5 address and return its parsed answer, or None."""
    sys.path.insert(0, str(VENDOR))
    try:
        from poc.dt_discovery import SRCH, parse_response
    except Exception:
        return None
    finally:
        try:
            sys.path.remove(str(VENDOR))
        except ValueError:
            pass
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.settimeout(timeout)
        s.sendto(SRCH, (host, DEFAULT_PORTS['discovery']))
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                data, addr = s.recvfrom(4096)
            except socket.timeout:
                break
            except OSError:
                break
            if addr[0] == host and data.startswith(b'HTTP/1.1'):
                return parse_response(data, addr)
    finally:
        s.close()
    return None


def _remembered_hosts() -> list[str]:
    out: list[str] = []
    con = CONFIG.get('console')
    if isinstance(con, dict) and isinstance(con.get('host'), str):
        out.append(con['host'])
    cur = STATE.get('console')
    if isinstance(cur, dict) and isinstance(cur.get('host'), str):
        out.append(cur['host'])
    return list(dict.fromkeys(out))


def discover_consoles(timeout: float = 2.0) -> list[dict[str, Any]]:
    """Find PS5 consoles: probe the last known console first (fast unicast), then UDP 1006 broadcast,
    then a unicast /24 sweep twice if needed (many Wi-Fi networks drop broadcasts)."""
    consoles: list[dict[str, Any]] = []
    # 1. Fast path: the console we used before (if it is still on the same IP)
    for host in _remembered_hosts():
        hit = probe_host(host, 1.2)
        if hit:
            consoles = [hit]
            break
    if not consoles:
        sys.path.insert(0, str(VENDOR))
        try:
            from poc.dt_discovery import discover_routes
            consoles = discover_routes(_local_ipv4_routes(), timeout, port=DEFAULT_PORTS['discovery'])
        except Exception:
            consoles = []
        finally:
            try:
                sys.path.remove(str(VENDOR))
            except ValueError:
                pass
    if not consoles:
        consoles = _sweep(2.2)
    if not consoles:
        consoles = _sweep(2.2)
    out = []
    seen = set()
    for c in consoles:
        host = str(c.get('host', ''))
        if not host or host in seen:
            continue
        seen.add(host)
        fw = str(c.get('firmware', ''))
        out.append({
            'host': host, 'name': c.get('name') or 'PS5', 'type': c.get('type') or 'PS5',
            'hostId': str(c.get('hostId', '')).lower(), 'firmware': fw,
            'firmwareDisplay': firmware_display(fw), 'badSend': firmware_bad(fw),
        })
    return out


# --------------------------------------------------------------------------- state

def default_state() -> dict[str, Any]:
    return {
        'stage': 'idle', 'message': '', 'error': None,
        'version': APP_VERSION, 'appName': APP_NAME,
        'dataDir': str(data_dir()),
        'signedIn': False, 'username': None, 'keySource': None,
        'signin': {'status': 'idle', 'code': None, 'link': None, 'seconds': None, 'error': None},
        'consoles': [], 'console': None, 'paired': False,
        'pairing': {'running': False, 'status': 'unpaired', 'message': '', 'error': None},
        'download': {'running': False, 'stage': 'idle', 'message': '', 'needPower': False,
                     'entries': [], 'accounts': None, 'files': [], 'layout': None, 'error': None},
        'ps4': {'running': False, 'stage': 'idle', 'message': '', 'error': None,
                'files': [], 'sessionId': None},
        'open': None,
        'send': {'stage': 'idle', 'message': '', 'restoreMode': False, 'deleteConfirmed': False,
                 'encrypted': False, 'canStart': False, 'error': None, 'sessionId': None},
        'library': [], 'firmwareWarning': None,
        'garlicsaves': {'ok': None, 'message': '', 'stats': None, 'checkedAt': None},
        'logs': list(LOG_LINES)[-120:],
        'whatLeaves': what_leaves(),
        'credits': credits_line(),
    }


def what_leaves() -> list[dict[str, Any]]:
    return [
        {'dest': 'garlicsaves.com', 'what': 'Device sign-in (code/polling, installation name "Pilgrim Garage")'},
        {'dest': 'garlicsaves.com', 'what': 'decrypt job: the encrypted PS5 save image (sdimg) or the PS4 save + sealed-key .bin pair'},
        {'dest': 'garlicsaves.com', 'what': 'ppr_derive job: the console\'s 16-byte client/server values'},
        {'dest': 'garlicsaves.com', 'what': 'encrypt/resign/createsave jobs: decrypted save files (with sce_sys/param.sfo) and the 16-hex PSN account ID'},
        {'dest': 'garlicsaves.com', 'what': 'Job status/result polling, recent jobs list, account check'},
        {'dest': 'Your PS5 (local network)', 'what': 'UDP 1006 discovery, TCP 1004 control, TCP 1005 save data'},
        {'dest': 'Nothing else', 'what': 'No telemetry, analytics, ads, update pings or other destinations. No PSN login.'},
    ]


def credits_line() -> str:
    return ('Based on Save Garage by NotHGM (https://github.com/NotHGM/save-garage). '
            'This is a modified version of Save Garage, not the official one. GPL-3.0 + NOTICE. '
            'DL2 parser from DL2_Save_Editor (MIT, Marcel-TO and zCaazual).')


def refresh_public() -> None:
    """Update derived fields in STATE (call under LOCK or single thread)."""
    c = client()
    STATE['signedIn'] = bool(c.signed_in)
    STATE['username'] = c.username
    STATE['keySource'] = c.key_source
    STATE['library'] = _enrich_library()
    con = STATE.get('console')
    if con:
        STATE['console'] = console_public(con)
        STATE['paired'] = bool(STATE['console'].get('paired'))
    else:
        STATE['paired'] = False
    fw = (STATE.get('console') or {}).get('firmware')
    STATE['firmwareWarning'] = (
        'PS5 system software %s has a reported send-back problem (NW-102232-0). Download and edit work; '
        'sending back is refused on this firmware.' % firmware_display(fw)) if fw and firmware_bad(fw) else None


def snapshot() -> dict[str, Any]:
    with LOCK:
        refresh_public()
        out = json.loads(json.dumps(STATE, default=str))
        return out


def open_meta() -> dict[str, Any] | None:
    s = OPEN.get('save')
    if s is None:
        return None
    sess = OPEN.get('session') or {}
    game = getattr(s, 'game', None) or sess.get('game') or 'dl2'
    if game not in gameformats.GAMES:
        game = 'dl2'
    meta: dict[str, Any] = {
        'sessionId': sess.get('id'), 'source': sess.get('source'),
        'platform': sess.get('platform') or ('ps4' if sess.get('source') == 'ps4' else ('ps5' if sess.get('source') == 'ps5' else 'pc')),
        'accountId': sess.get('accountId'), 'title': sess.get('title'),
        'file': OPEN.get('progressRel'), 'name': Path(str(OPEN.get('progressRel') or '')).name,
        'game': game, 'gameName': gameformats.game_name(game), 'gameShort': gameformats.game_short(game),
        'version': s.version, 'parser': s.parser, 'gzipped': s.gzipped,
        'length': len(s.data), 'sizePreserved': len(s.data) == len(s.original_body),
        'crcOk': s.crc_ok(), 'modified': s.modified() or bool(s.changes), 'changes': len(s.changes),
        'skills': {'base': len(getattr(s, 'base_skills', []) or []),
                   'legend': len(getattr(s, 'legend_skills', []) or [])},
        'items': len(getattr(s, 'items', []) or []),
        'rows': [r.name for r in getattr(s, 'rows', []) or []],
        'buckets': list(getattr(s, 'buckets', []) or []),
    }
    if hasattr(s, 'field_order'):
        meta['fields'] = len(s.field_order)
        meta['groups'] = list(dict.fromkeys(f.group for f in s.fields.values()))
    return meta


# --------------------------------------------------------------------------- sign in

def signin_job(stop: threading.Event) -> None:
    c = client()
    try:
        def on_code(uc, link, seconds):
            with LOCK:
                STATE['signin'] = {'status': 'waiting', 'code': uc, 'link': link,
                                   'seconds': int(seconds), 'error': None}

        def on_wait(secs):
            add_log('GarlicSaves asked to slow down; retrying in %s s' % secs)

        creds = c.deviceAuthorize(name=garlic.DEVICE_NAME, on_code=on_code, stop=stop, on_wait=on_wait)
        with LOCK:
            RELAY['r'] = None
            STATE['signin'] = {'status': 'success', 'code': None, 'link': None, 'seconds': None, 'error': None}
            STATE['stage'] = 'signed_in'
            STATE['message'] = 'Signed in to GarlicSaves as %s' % (creds.get('username') or 'unknown')
        add_log('Signed in to GarlicSaves as %s' % (creds.get('username') or 'unknown'))
        save_config()
    except BaseException as e:
        d = public_error(e)
        with LOCK:
            STATE['signin'] = {'status': 'error', 'code': None, 'link': None, 'seconds': None,
                               'error': d.get('message') or d.get('code'), 'errorCode': d.get('code')}
        add_log('Sign-in stopped: %s' % (d.get('message') or d.get('code')))


def start_signin() -> None:
    with LOCK:
        if STATE.get('signin', {}).get('status') == 'waiting':
            raise AppError('busy', 'Sign-in is already running')
        if client().signed_in:
            raise AppError('already_signed_in', 'Already signed in')
        stop = threading.Event()
        STATE['_signin_stop'] = stop
        STATE['signin'] = {'status': 'starting', 'code': None, 'link': None, 'seconds': None, 'error': None}
    threading.Thread(target=signin_job, args=(stop,), daemon=True).start()


# --------------------------------------------------------------------------- pair

def pair_job(console: dict[str, Any]) -> None:
    c = console_public(console)
    p = None
    try:
        rly = get_relay()
        ppath = prefix_path(console)
        ppath.parent.mkdir(parents=True, exist_ok=True)
        if ppath.exists():
            ppath.unlink()
        opts = {
            'ps5Ip': str(console['host']), 'hostId': str(console['hostId']),
            'systemVersion': str(console['firmware']), 'oracleHost': '127.0.0.1',
            'oraclePort': rly.port, 'prefixPath': str(ppath), 'duration': PAIR_DURATION,
        }
        with LOCK:
            STATE['pairing'] = {'running': True, 'status': 'listening', 'message': 'Starting pairing listener…', 'error': None}
            STATE['stage'] = 'pairing'
            STATE['message'] = 'Waiting for your PS5 to find Pilgrim Garage Pairing…'
        env = vendor_env()
        p = subprocess.Popen(tool_command('poc.dt_pair', '-'), cwd=str(VENDOR), env=env,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, encoding='utf-8', errors='replace')
        PROC['p'] = p
        assert p.stdin is not None
        p.stdin.write(json.dumps(opts) + '\n')
        p.stdin.flush()
        try:
            p.stdin.close()
        except OSError:
            pass
        ok = False
        err = None
        for raw in p.stdout:  # type: ignore[union-attr]
            line = raw.rstrip()
            if line:
                add_log(line)
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            t = ev.get('type')
            if t == 'status':
                msg = ev.get('message') or ''
                with LOCK:
                    STATE['pairing']['message'] = msg
                    STATE['message'] = msg
            elif t == 'keywait':
                with LOCK:
                    STATE['pairing']['message'] = ev.get('message') or 'Waiting for transfer keys…'
            elif t == 'paired':
                ok = True
            elif t == 'error':
                err = ev.get('message') or 'Pairing stopped'
        rc = p.wait()
        if CANCEL.is_set():
            with LOCK:
                STATE['pairing'] = {'running': False, 'status': 'unpaired', 'message': 'Pairing cancelled', 'error': None}
            return
        if ok and valid_prefix(console):
            with LOCK:
                STATE['paired'] = True
                STATE['pairing'] = {'running': False, 'status': 'paired', 'message': 'Paired with your PS5.', 'error': None}
                STATE['stage'] = 'paired'
                STATE['message'] = 'Paired with your PS5.'
                CONFIG['console'] = {k: console.get(k) for k in ('host', 'name', 'type', 'hostId', 'firmware')}
            save_config()
            add_log('Paired with %s (%s)' % (console.get('name') or 'PS5', console.get('host')))
        else:
            msg = err or 'Pairing stopped before the PS5 finished. Check the pairing steps and try again.'
            with LOCK:
                STATE['pairing'] = {'running': False, 'status': 'unpaired', 'message': msg, 'error': msg}
                STATE['stage'] = 'pair_error'
                STATE['error'] = {'code': 'pair_failed', 'message': msg}
            add_log('Pairing failed: %s' % msg)
    except BaseException as e:
        d = public_error(e)
        with LOCK:
            STATE['pairing'] = {'running': False, 'status': 'unpaired', 'message': d.get('message') or 'Pairing failed',
                                'error': d.get('message') or 'Pairing failed'}
            STATE['stage'] = 'pair_error'
            STATE['error'] = d
        add_log('Pairing failed: %s' % (d.get('message') or d.get('code')))
    finally:
        PROC['p'] = None


def start_pair() -> None:
    with LOCK:
        console = STATE.get('console')
        if not console:
            raise AppError('no_console', 'Search for and select your PS5 first')
        if STATE.get('pairing', {}).get('running'):
            raise AppError('busy', 'Pairing is already running')
        if not client().signed_in:
            raise AppError('not_signed_in', 'Sign in to GarlicSaves first')
        if not re.fullmatch(r'[0-9a-fA-F]{12}', str(console.get('hostId', ''))):
            raise AppError('bad_console', 'The discovered console has no valid host ID; search again')
        if not re.fullmatch(r'[0-9a-fA-F]{8}', str(console.get('firmware', ''))):
            raise AppError('bad_console', 'The discovered console has no valid system-version; search again')
        check_ports()
        CANCEL.clear()
    threading.Thread(target=pair_job, args=(dict(console),), daemon=True).start()


# --------------------------------------------------------------------------- download

def vendor_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    e = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUNBUFFERED='1')
    e.pop('GARLICSAVES_WORKER_KEY', None)
    e.pop('GARLICSAVES_INSTALLATION_ID', None)
    e['PYTHONPATH'] = os.pathsep.join([str(VENDOR), str(ROOT), e.get('PYTHONPATH', '')])
    e.update(extra or {})
    return e


def tool_command(mod: str, *args: Any) -> list[str]:
    """Command line for a vendored transfer tool (source: python -m mod; frozen: binary --mod mod)."""
    if getattr(sys, 'frozen', False):
        return [sys.executable, '--mod', mod, *map(str, args)]
    return [sys.executable, '-u', '-m', mod, *map(str, args)]


def check_ports() -> None:
    """Verify this process can bind the PS5 Data Transfer ports (TCP 1004, TCP 1005, UDP 1006).

    On Linux ports below 1024 need root, CAP_NET_BIND_SERVICE or net.ipv4.ip_unprivileged_port_start <= 1004;
    otherwise pairing/download/send cannot listen and the PS5 never finds this computer. Gives a clear,
    actionable error instead of a bare PermissionError in the transfer log.
    """
    for proto, port in (('tcp', DEFAULT_PORTS['command']), ('tcp', DEFAULT_PORTS['data']), ('udp', DEFAULT_PORTS['discovery'])):
        kind = socket.SOCK_STREAM if proto == 'tcp' else socket.SOCK_DGRAM
        s = socket.socket(socket.AF_INET, kind)
        try:
            # SO_REUSEADDR ignores TIME_WAIT sockets left by a just-finished pairing/listener;
            # an actually running listener still makes bind fail with EADDRINUSE.
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(('0.0.0.0', port))
        except PermissionError:
            raise AppError('ports_privileged',
                           'This user cannot listen on %s port %d (ports below 1024 are privileged on Linux). '
                           'Run once: sudo bash scripts/allow_ports_linux.sh  '
                           '(or: sudo sysctl -w net.ipv4.ip_unprivileged_port_start=1004).' % (proto.upper(), port))
        except OSError as e:
            if getattr(e, 'errno', None) in (98, 48, 10048):  # EADDRINUSE
                raise AppError('ports_in_use',
                               '%s port %d is already in use by another program; close it and try again.' % (proto.upper(), port))
            raise AppError('ports_failed', 'Cannot listen on %s port %d: %s' % (proto.upper(), port, e))
        finally:
            s.close()


def _disk_ok(need: int = MIN_FREE) -> bool:
    try:
        return shutil.disk_usage(data_dir()).free >= need
    except OSError:
        return True


def _new_session_id(source: str = 'ps5') -> str:
    base = time.strftime('%Y%m%d-%H%M%S')
    with LOCK:
        n = 0
        while True:
            sid = base if n == 0 else '%s-%d' % (base, n)
            if source == 'pc':
                sid = 'pc-' + sid
            if not (data_dir() / 'library' / sid).exists():
                return sid
            n += 1


def _parse_sfo(data: bytes) -> dict[str, Any]:
    if len(data) < 20:
        raise ValueError('param.sfo too short')
    magic, ver, kt, dt, n = struct.unpack_from('<4sIIII', data, 0)
    if magic != b'\x00PSF':
        raise ValueError('bad param.sfo magic')
    if n > 1024 or kt + 16 * n > len(data) or dt > len(data):
        raise ValueError('bad param.sfo header')
    out: dict[str, Any] = {}
    for i in range(n):
        ko, fmt, ln, mx, do = struct.unpack_from('<HHIII', data, 20 + 16 * i)
        kstart = kt + ko
        kend = data.find(b'\x00', kstart)
        if kstart >= len(data) or kend < 0:
            continue
        key = data[kstart:kend].decode('utf-8', 'replace')
        d = data[dt + do: dt + do + ln]
        if fmt == 0x204:
            out[key] = d.rstrip(b'\x00').decode('utf-8', 'replace')
        elif fmt == 0x404:
            out[key] = d.rstrip(b'\x00').decode('utf-8', 'replace')
        else:
            out[key] = d.hex()
    return out


def account_id_from_download(lib: Path, owner: str, param: dict[str, Any] | None = None) -> str | None:
    try:
        dbp = lib / 'Transfer-Metadata' / 'metadata.db'
        if dbp.is_file():
            with sqlite3.connect(dbp.as_uri() + '?mode=ro', uri=True) as db:
                row = db.execute('SELECT account_id FROM user_info_tbl WHERE user_id = ?',
                                 (int(owner, 16),)).fetchone()
            if row and isinstance(row[0], int) and row[0]:
                return (row[0] & 0xffffffffffffffff).to_bytes(8, 'big')[::-1].hex()
    except (sqlite3.Error, OSError, ValueError):
        pass
    if param:
        for k in ('ACCOUNT_ID', 'account_id'):
            v = param.get(k)
            if isinstance(v, str) and re.fullmatch(r'[0-9a-fA-F]{16}', v):
                return v.lower()
    return None


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def inspect_decrypted(root: Path) -> dict[str, Any]:
    """Discover the DL2 save layout inside a decrypted folder (docs/dl2-ps5-layout.md)."""
    files = sorted(p for p in root.rglob('*') if p.is_file() and not p.is_symlink())
    listing = []
    param: dict[str, Any] | None = None
    progress = []
    for p in files:
        rel = p.relative_to(root).as_posix()
        st = p.stat()
        listing.append({'path': rel, 'size': st.st_size})
        if p.name == 'param.sfo' and param is None:
            try:
                param = {'path': rel, 'fields': _parse_sfo(p.read_bytes()[:65536])}
            except Exception as e:
                param = {'path': rel, 'error': str(e)[:200]}
        try:
            data = p.read_bytes()
        except OSError:
            continue
        if len(data) > 400 * 1024 * 1024:
            continue
        gz = data[:2] == b'\x1f\x8b'
        body = None
        if gz:
            try:
                with gzip.GzipFile(fileobj=__import__('io').BytesIO(data)) as gf:
                    body = gf.read(400 * 1024 * 1024 + 1)
                if len(body) > 400 * 1024 * 1024:
                    body = None
            except Exception:
                body = None
        else:
            body = data
        if body is None:
            continue
        markers = {
            'header': body[:4] == b'\xff\xff\xff\xff',
            'dl1': body[:8] == b'\xff\xff\xff\xff\x00\x00\x00\x00',
            'eversion': b'EVersion::' in body[:65536] or b'EVersion::' in body,
            'sgds': b'SGDS' in body and b'SGDD' in body,
            'sgdd': b'SGDd' in body[:65536],
            'skills': b'Skills::SkillInstance' in body,
        }
        if not any(markers.values()):
            continue
        info: dict[str, Any] = {'path': rel, 'size': len(data), 'gzip': gz, 'markers': markers}
        try:
            save = gameformats.loadSave(data, name=rel)
            g = getattr(save, 'game', 'dl2')
            info.update({'parsed': True, 'game': g, 'gameName': gameformats.game_name(g),
                         'version': save.version, 'parser': save.parser, 'crcOk': save.crc_ok(),
                         'legalLength': len(save.data)})
            if g == 'dl2':
                info.update({'baseSkills': len(save.base_skills), 'legendSkills': len(save.legend_skills),
                             'items': len(save.items), 'rows': [r.name for r in save.rows],
                             'unlockables': len(save.unlockables)})
            else:
                d = save.to_dict(include_items=False)
                info.update({'fields': len(d.get('fields') or []), 'groups': d.get('groups') or [],
                             'items': 0, 'rows': d.get('groups') or []})
        except Exception as e:
            info.update({'parsed': False, 'error': '%s: %s' % (type(e).__name__, e)})
        progress.append(info)
    return {'files': listing, 'param': param, 'progress': progress,
            'createdAt': datetime.now(timezone.utc).isoformat(timespec='seconds')}


def _copy_originals(save_src: Path, sess: Path, owner: str, title: str) -> list[dict[str, Any]]:
    orig_root = sess / 'original' / 'Saves' / owner / title
    manifest = []
    if not save_src.is_dir():
        raise AppError('download_failed', 'The console sent no save files')
    for f in sorted(p for p in save_src.rglob('*') if p.is_file()):
        rel = f.relative_to(save_src)
        dest = orig_root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(f, dest)
        manifest.append({'path': rel.as_posix(), 'size': f.stat().st_size, 'sha256': _sha256_file(f)})
    if not manifest:
        raise AppError('download_failed', 'The console sent no save files')
    _write_json(sess / 'original' / 'manifest.json', {'owner': owner, 'title': title,
                                                      'createdAt': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                                                      'files': manifest})
    return manifest


def _decrypt_candidates(save_src: Path) -> list[tuple[str, str | None]]:
    files = sorted(p for p in save_src.rglob('*') if p.is_file())
    rels = [p.relative_to(save_src).as_posix() for p in files]
    bins = [r for r in rels if r.lower().endswith('.bin')]
    out: list[tuple[str, str | None]] = []
    for r in rels:
        if not r.lower().endswith('.bin'):
            name = Path(r).name
            comp = None
            for b in bins:
                bn = Path(b).name
                if bn == name + '.bin' or bn.startswith(Path(name).stem) or Path(b).stem == name:
                    comp = b
                    break
            out.append((r, comp))
    for r in rels:
        if (r, None) not in out:
            out.append((r, None))
    return out


def _decrypt_download(sess: Path, save_src: Path, owner: str) -> dict[str, Any]:
    c = client()
    attempts = []
    dec_root = sess / 'decrypted'
    if dec_root.exists():
        shutil.rmtree(dec_root)
    candidates = _decrypt_candidates(save_src)
    last_err = None
    for image_rel, comp_rel in candidates:
        attempt = {'image': image_rel, 'companion': comp_rel, 'ok': False}
        attempts.append(attempt)
        tmp_root = sess / 'decrypted-try'
        if tmp_root.exists():
            shutil.rmtree(tmp_root)
        try:
            add_log('Decrypting %s%s…' % (image_rel, ' (+ %s)' % comp_rel if comp_rel else ''))
            top = c.decryptImage(save_src / image_rel, tmp_root,
                                 companion=(save_src / comp_rel) if comp_rel else None,
                                 timeout=20 * 60,
                                 on_status=lambda s: add_log('decrypt: %s' % s),
                                 on_progress=lambda info: _update_download_progress(info))
            attempt['ok'] = True
            layout = inspect_decrypted(tmp_root)
            attempt['files'] = len(layout['files'])
            attempt['progress'] = [p['path'] for p in layout['progress']]
            tmp_root.replace(dec_root)
            _write_json(sess / 'decrypt-attempts.json', attempts)
            return {'imageFileRel': image_rel, 'companionRel': comp_rel, 'layout': layout}
        except garlic.JobFailed as e:
            last_err = str(e)
            attempt['error'] = 'job failed'
            add_log('Decrypt job failed for %s: %s' % (image_rel, str(e)[:200]))
            continue
        except garlic.GarlicError as e:
            _write_json(sess / 'decrypt-attempts.json', attempts)
            raise
        finally:
            if tmp_root.exists():
                shutil.rmtree(tmp_root, ignore_errors=True)
    _write_json(sess / 'decrypt-attempts.json', attempts)
    raise AppError('decrypt_failed', 'GarlicSaves could not decrypt the downloaded save file(s): %s'
                   % (last_err or 'no candidate file'))


def _update_download_progress(info: dict[str, Any]) -> None:
    with LOCK:
        d = STATE['download']
        st = info.get('status')
        if st:
            d['message'] = 'GarlicSaves job: %s%s' % (
                st, ' (queue position %s)' % info['position'] if info.get('position') is not None else '')
        if info.get('sent') is not None and info.get('size'):
            d['message'] = 'Uploading to GarlicSaves: %d / %d bytes' % (info['sent'], info['size'])


def _finish_download(sess: Path, owner: str, title: str, entry: dict[str, Any], uname: str,
                     console: dict[str, Any]) -> None:
    lib = sess / 'lib'
    save_src = lib / 'Saves' / owner / title
    with LOCK:
        STATE['download']['message'] = 'Storing the untouched encrypted original…'
    manifest = _copy_originals(save_src, sess, owner, title)
    # Decrypt with GarlicSaves
    with LOCK:
        STATE['download']['message'] = 'Decrypting on GarlicSaves…'
    dec = _decrypt_download(sess, save_src, owner)
    layout = dec['layout']
    _write_json(sess / 'layout.json', layout)
    param_fields = (layout.get('param') or {}).get('fields') or {}
    account_id = account_id_from_download(lib, owner, param_fields)
    sid = sess.name
    progress_candidates = [p for p in layout['progress'] if p.get('parsed')]
    progress_candidates.sort(key=lambda p: (p.get('parser') != 'rtti', -int(p.get('items') or 0), p.get('path') or ''))
    progress = progress_candidates[0] if progress_candidates else None
    game_key = (progress or {}).get('game') or gameformats.game_for_title(title) or 'dl2'
    entry_meta = {
        'id': sid, 'source': 'ps5', 'createdAt': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'game': game_key, 'gameName': gameformats.game_name(game_key),
        'title': title, 'titleRegion': gameformats.REGIONS.get(title), 'owner': owner, 'ownerName': uname,
        'entryId': entry.get('id'), 'console': {k: console.get(k) for k in ('host', 'name', 'hostId', 'firmware')},
        'firmwareDisplay': firmware_display(console.get('firmware')),
        'accountId': account_id, 'imageFile': dec['imageFileRel'], 'companion': dec['companionRel'],
        'progressFile': progress['path'] if progress else None,
        'version': progress.get('version') if progress else None,
        'parser': progress.get('parser') if progress else None,
        'gzip': progress.get('gzip') if progress else None,
        'files': layout['files'], 'param': layout['param'],
        'originalFiles': manifest, 'edited': False, 'status': 'downloaded' if progress else 'unsupported_layout',
        'sentAt': None,
    }
    _write_json(sess / 'session.json', entry_meta)
    library_update(entry_meta)
    with LOCK:
        STATE['download']['files'] = layout['files']
        STATE['download']['layout'] = layout
        STATE['download']['stage'] = 'done'
        STATE['download']['message'] = 'Downloaded and decrypted.'
        d = STATE['download']
        d['running'] = False
        STATE['stage'] = 'downloaded' if progress else 'unsupported_layout'
        if not progress:
            msg = ('The decrypted files do not contain a Dying Light 2 / The Beast progress save that this '
                   'parser recognises. The untouched original is kept; see docs/dl2-ps5-layout.md.')
            STATE['error'] = {'code': 'unsupported_save_layout', 'message': msg}
            d['error'] = msg
            return
    # Open the save in the editor
    try:
        open_save_from_session(entry_meta, load_edited=False)
        with LOCK:
            STATE['message'] = 'Save ready. You can edit it now.'
    except BaseException as e:
        d = public_error(e)
        with LOCK:
            STATE['error'] = d
            STATE['stage'] = 'unsupported_layout'


def download_job(console: dict[str, Any]) -> None:
    sess = None
    p = None
    try:
        if not _disk_ok():
            raise AppError('disk_full', 'Not enough free disk space (need at least 256 MB free)')
        with LOCK:
            STATE['download'] = {'running': True, 'stage': 'starting', 'message': 'Starting download…',
                                 'needPower': False, 'entries': [], 'accounts': None, 'files': [],
                                 'layout': None, 'error': None}
            STATE['stage'] = 'downloading'
            STATE['error'] = None
            STATE['message'] = 'Starting download…'
        sid = _new_session_id('ps5')
        sess = session_dir(sid)
        lib = sess / 'lib'
        lib.mkdir(parents=True)
        rly = get_relay()
        prefix = prefix_path(console)
        if not valid_prefix(console):
            raise AppError('not_paired', 'Pair with this PS5 first')
        opts = {
            'oracleHost': '127.0.0.1', 'oraclePort': rly.port, 'clientHost': console['host'],
            'output': str(lib), 'interface': '', 'hostId': console['hostId'],
            'systemVersion': console['firmware'], 'hardware': 0,
            'approvalPrefixPath': str(prefix), 'waitForSelection': True, 'reuseDownloads': False,
        }
        env = vendor_env()
        p = subprocess.Popen(tool_command('poc.dt_backend', 'download', '-'),
                             cwd=str(VENDOR), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace')
        PROC['p'] = p
        assert p.stdin is not None
        p.stdin.write(json.dumps(opts) + '\n')
        p.stdin.flush()
        selected = False
        chosen: tuple[str, str] | None = None
        users: list[dict[str, Any]] = []
        dl_entries: list[dict[str, Any]] = []
        no_save = False
        err = None

        def send_stdin(obj: dict[str, Any]) -> None:
            try:
                p.stdin.write(json.dumps(obj) + '\n')  # type: ignore[union-attr]
                p.stdin.flush()
            except (OSError, ValueError):
                pass

        for raw in p.stdout:  # type: ignore[union-attr]
            line = raw.rstrip()
            if not line:
                continue
            ev = None
            try:
                ev = json.loads(line)
            except ValueError:
                if line.startswith(('[file]', '[ddp]', '[metadata]', '[data]', '[done]', '[browser]')):
                    add_log(line[:300])
                else:
                    add_log(line[:300])
            if not isinstance(ev, dict):
                continue
            t = ev.get('type')
            if t == 'status':
                step = ev.get('step')
                msg = ev.get('message') or ''
                with LOCK:
                    d = STATE['download']
                    if step == 2:
                        d['stage'] = 'need_power'
                        d['needPower'] = True
                        d['message'] = ('PS5 approval: when the console asks, hold its power button about a second '
                                        'and release. It restarts into transfer mode, then again when done.')
                    elif step == 3:
                        d['stage'] = 'reading_list'
                        d['needPower'] = False
                        d['message'] = 'Reading the list of saves on your PS5…'
                    elif step == 4:
                        d['stage'] = 'downloading'
                        d['needPower'] = False
                        d['message'] = 'Downloading your save from the PS5…'
                    else:
                        d['message'] = msg
                add_log(msg[:300])
            elif t == 'powerRequired':
                with LOCK:
                    STATE['download']['needPower'] = True
                    STATE['download']['stage'] = 'need_power'
                    STATE['download']['message'] = ('When the PS5 asks, hold its power button about a second and '
                                                    'release.')
            elif t == 'entries':
                users = ev.get('users') or []
                dl_entries = [e for e in (ev.get('entries') or [])
                              if e.get('kind') == 'save' and str(e.get('title', '')).upper() in SUPPORTED_TITLES]
                with LOCK:
                    STATE['download']['entries'] = [
                        {'id': e.get('id'), 'owner': e.get('owner'), 'title': e.get('title'),
                         'titleRegion': gameformats.REGIONS.get(str(e.get('title', '')).upper()),
                         'game': gameformats.game_for_title(e.get('title')),
                         'gameName': gameformats.game_name(gameformats.game_for_title(e.get('title'))),
                         'size': e.get('size'), 'name': next((u.get('name') for u in users
                                                              if str(u.get('id', '')).lower() == str(e.get('owner', '')).lower()), '')}
                        for e in dl_entries]
            elif t == 'ready':
                if selected:
                    continue
                groups = list(dict.fromkeys((str(e.get('owner', '')).lower(), str(e.get('title', '')).upper())
                                            for e in dl_entries))
                if not groups:
                    send_stdin({'action': 'finish'})
                    no_save = True
                    selected = True
                    continue
                if len(groups) == 1:
                    chosen = groups[0]
                    ids = [e['id'] for e in dl_entries
                           if str(e.get('owner', '')).lower() == chosen[0]
                           and str(e.get('title', '')).upper() == chosen[1]]
                    send_stdin({'entryIds': ids})
                    selected = True
                    continue
                # several accounts / title copies: ask the user
                names = {str(u.get('id', '')).lower(): u.get('name') for u in users}
                accounts = [{'owner': o, 'title': t, 'name': names.get(o) or o,
                             'titleRegion': gameformats.REGIONS.get(t),
                             'game': gameformats.game_for_title(t),
                             'gameName': gameformats.game_name(gameformats.game_for_title(t))} for o, t in groups]
                with LOCK:
                    STATE['download']['accounts'] = accounts
                    STATE['download']['stage'] = 'choose_account'
                    STATE['download']['message'] = 'This PS5 has Dying Light saves for more than one account or game. Which one?'
                    CHOICE['owner'] = None
                    CHOICE['title'] = None
                    CHOICE['event'].clear()
                selected = True
                while not CHOICE['event'].wait(0.3):
                    if CANCEL.is_set() or p.poll() is not None:
                        break
                if CANCEL.is_set() or p.poll() is not None or not CHOICE['owner']:
                    try:
                        p.terminate()
                    except OSError:
                        pass
                    raise AppError('cancelled', 'cancelled while choosing the account')
                chosen = (str(CHOICE['owner']).lower(), str(CHOICE['title']).upper())
                ids = [e['id'] for e in dl_entries
                       if str(e.get('owner', '')).lower() == chosen[0]
                       and str(e.get('title', '')).upper() == chosen[1]]
                with LOCK:
                    STATE['download']['accounts'] = None
                    STATE['download']['stage'] = 'downloading'
                    STATE['download']['message'] = 'Downloading your save from the PS5…'
                send_stdin({'entryIds': ids})
            elif t == 'downloaded':
                send_stdin({'action': 'finish'})
            elif t == 'done':
                pass
            elif t == 'error':
                err = ev.get('message') or 'download failed'
        try:
            rc = p.wait(timeout=30)
        except subprocess.TimeoutExpired:
            p.terminate()
            rc = p.wait(timeout=10)
        PROC['p'] = None
        if CANCEL.is_set():
            raise AppError('cancelled', 'Download cancelled')
        if no_save:
            raise AppError('no_supported_save', 'No Dying Light 2 or Dying Light: The Beast save was found on your PS5. Save your game on the PS5 first.')
        if err:
            raise AppError('download_failed', err)
        if rc != 0 or not chosen:
            raise AppError('download_failed', 'The transfer ended before the save was downloaded')
        owner, title = chosen
        uname = next((u.get('name') for u in users if str(u.get('id', '')).lower() == owner), 'user')
        entry = next((e for e in dl_entries if str(e.get('owner', '')).lower() == owner
                      and str(e.get('title', '')).upper() == title), {'id': None})
        _finish_download(sess, owner, title, entry, uname, console)
    except BaseException as e:
        if isinstance(e, AppError) and e.code == 'cancelled':
            msg = 'Download cancelled.'
            code = 'cancelled'
        else:
            d = public_error(e)
            msg = d.get('message') or 'Download failed'
            code = d.get('code') or 'download_failed'
        with LOCK:
            STATE['download']['running'] = False
            STATE['download']['error'] = msg
            if STATE['download']['stage'] not in ('done',):
                STATE['download']['stage'] = 'error'
            STATE['error'] = {'code': code, 'message': msg}
            STATE['stage'] = 'download_error'
            STATE['message'] = msg
        add_log('Download stopped: %s' % msg)
    finally:
        PROC['p'] = None
        if p is not None and p.poll() is None:
            try:
                p.terminate()
            except OSError:
                pass


def start_download() -> None:
    with LOCK:
        console = STATE.get('console')
        if not console:
            raise AppError('no_console', 'Select your PS5 first')
        if not valid_prefix(console):
            raise AppError('not_paired', 'Pair with this PS5 first')
        if not client().signed_in:
            raise AppError('not_signed_in', 'Sign in to GarlicSaves first')
        if STATE.get('download', {}).get('running'):
            raise AppError('busy', 'A download is already running')
        if not _disk_ok():
            raise AppError('disk_full', 'Not enough free disk space (need at least 256 MB free)')
        CANCEL.clear()
    threading.Thread(target=download_job, args=(dict(console),), daemon=True).start()


def choose_account(owner: Any, title: Any) -> None:
    if not isinstance(owner, str) or not isinstance(title, str):
        raise AppError('bad_request', 'owner and title are required')
    with LOCK:
        accounts = STATE.get('download', {}).get('accounts') or []
        hit = [a for a in accounts if a['owner'].lower() == owner.lower() and a['title'].upper() == title.upper()]
        if not hit:
            raise AppError('bad_request', 'That account is not in the list')
        CHOICE['owner'], CHOICE['title'] = hit[0]['owner'], hit[0]['title']
        CHOICE['event'].set()


# --------------------------------------------------------------------------- open / edit

def _library_session_entry(sid: str) -> dict[str, Any]:
    e = _enriched_entry(sid)
    if not e:
        raise AppError('not_found', 'That save is not in your library')
    return e


def _prepared_image(sess: Path, entry: dict[str, Any], edited: Path) -> Path | None:
    """Return upload/encrypted.img only if it was prepared from the current edited file.

    Lets the app reuse the GarlicSaves encrypt result across Prepare clicks and restarts
    instead of spending another GarlicSaves job.  A save edited after Prepare has a
    different sha256, so its stale image is rejected.
    """
    img = sess / 'upload' / 'encrypted.img'
    if not img.is_file() or not edited.is_file():
        return None
    cur = _sha256_file(edited)
    stored = entry.get('preparedHash')
    if stored:
        return img if stored == cur else None
    # Prepared image from before preparedHash existed: adopt it when it is not older
    # than the edited file, then record the hash for all future opening/prepare calls.
    try:
        if img.stat().st_mtime + 1.0 < edited.stat().st_mtime:
            return None
    except OSError:
        return None
    sid = str(entry.get('id') or '')
    if sid:
        info = _session_info(sid)
        info['preparedHash'] = cur
        _write_json(session_dir(sid) / 'session.json', info)
        lib = library_entry(sid) or dict(entry)
        lib['preparedHash'] = cur
        library_update(lib)
    return img


def open_save_from_session(entry: dict[str, Any], load_edited: bool = True) -> None:
    sid = entry['id']
    sess = session_dir(sid)
    if entry.get('source') == 'pc':
        name = entry.get('progressFile')
        if not name:
            raise AppError('not_found', 'PC session has no save file')
        edited = sess / 'edited' / name
        original = sess / 'original' / 'Saves' / 'pc' / 'pc' / name
        if not original.is_file():
            original = sess / 'original' / name
        path = edited if (load_edited and edited.is_file()) else original
        if not path.is_file():
            raise AppError('not_found', 'The save file is missing from the library folder')
        save = gameformats.loadSaveFile(path, game=entry.get('game'), title=entry.get('title'))
        with LOCK:
            OPEN['session'] = entry
            OPEN['save'] = save
            OPEN['progressRel'] = name
            STATE['open'] = open_meta()
            STATE['stage'] = 'editing'
            STATE['message'] = 'Editing %s' % name
            STATE['error'] = None
            STATE['send'] = {'stage': 'idle', 'message': 'Apply your edits, then continue to Send back.' if entry['source'] == 'pc'
                             else 'Save edits, then prepare the encrypted save for your PS5.',
                             'restoreMode': False, 'deleteConfirmed': False, 'encrypted': False,
                             'canStart': False, 'error': None, 'sessionId': sid}
        return
    if entry.get('source') == 'ps4':
        rel = entry.get('progressFile')
        if not rel:
            raise AppError('unsupported_save_layout', 'This PS4 save has no recognised progress file')
        edited = sess / 'edited' / rel
        decrypted = sess / 'decrypted' / rel
        path = edited if (load_edited and edited.is_file()) else decrypted
        if not path.is_file():
            raise AppError('not_found', 'The decrypted PS4 save file is missing; decrypt the pair again')
        save = gameformats.loadSaveFile(path, game=entry.get('game'), title=entry.get('title'))
        if load_edited and edited.is_file():
            cj = sess / 'changes.json'
            if cj.is_file():
                try:
                    saved = json.loads(cj.read_text(encoding='utf-8')).get('changes')
                    if isinstance(saved, list):
                        save.changes = saved
                except (OSError, ValueError):
                    pass
        with LOCK:
            OPEN['session'] = entry
            OPEN['save'] = save
            OPEN['progressRel'] = rel
            STATE['open'] = open_meta()
            STATE['stage'] = 'editing'
            STATE['message'] = 'Editing %s' % rel
            STATE['error'] = None
            prepared = False
            outp = sess / 'upload' / 'ps4'
            if entry.get('ps4PreparedHash') and edited.is_file() and outp.is_dir():
                try:
                    prepared = entry.get('ps4PreparedHash') == _sha256_file(edited)
                except OSError:
                    prepared = False
            files = sorted(p.name for p in outp.rglob('*') if p.is_file()) if outp.is_dir() else []
            STATE['send'] = {
                'stage': 'prepared' if prepared else 'idle', 'platform': 'ps4',
                'message': ('Encrypted PS4 files are ready. Copy them back to your USB folder, then restore on the PS4.'
                            if prepared else 'Save your edits, then prepare the encrypted PS4 files (1 GarlicSaves job).'),
                'restoreMode': False, 'deleteConfirmed': False, 'encrypted': prepared,
                'canStart': False, 'error': None, 'sessionId': sid, 'accountId': entry.get('accountId'),
                'outputFiles': files,
            }
        return
    # PS5 session
    rel = entry.get('progressFile')
    if not rel:
        raise AppError('unsupported_save_layout', 'This download has no recognised DL2 progress file')
    edited = sess / 'edited' / rel
    decrypted = sess / 'decrypted' / rel
    path = edited if (load_edited and edited.is_file()) else decrypted
    if not path.is_file():
        raise AppError('not_found', 'The decrypted progress file is missing; download again or check the library folder')
    save = gameformats.loadSaveFile(path, game=entry.get('game'), title=entry.get('title'))
    if load_edited and edited.is_file():
        cj = sess / 'changes.json'
        if cj.is_file():
            try:
                saved = json.loads(cj.read_text(encoding='utf-8')).get('changes')
                if isinstance(saved, list):
                    save.changes = saved
            except (OSError, ValueError):
                pass
    with LOCK:
        OPEN['session'] = entry
        OPEN['save'] = save
        OPEN['progressRel'] = rel
        STATE['open'] = open_meta()
        STATE['stage'] = 'editing'
        STATE['message'] = 'Editing %s' % rel
        STATE['error'] = None
        fw = (entry.get('console') or {}).get('firmware')
        can_prepare = bool(entry.get('accountId') and entry.get('imageFile'))
        prepared = _prepared_image(sess, entry, edited if edited.is_file() else decrypted)
        stale = _stale_fields(entry)
        if prepared is not None:
            STATE['send'] = {'stage': 'prepared',
                             'message': 'Encrypted replacement is ready (reusing the prepared GarlicSaves image). '
                                        'DELETE the Dying Light save on your PS5 first, then send.',
                             'restoreMode': False, 'deleteConfirmed': False, 'encrypted': True,
                             'canStart': True, 'error': None, 'sessionId': sid,
                             'firmwareBad': firmware_bad(fw),
                             'canPrepare': can_prepare, 'allowStale': False, **stale}
        else:
            STATE['send'] = {'stage': 'idle',
                             'message': 'Apply your edits, then prepare the encrypted save for your PS5.',
                             'restoreMode': False, 'deleteConfirmed': False, 'encrypted': False,
                             'canStart': False, 'error': None, 'sessionId': sid,
                             'firmwareBad': firmware_bad(fw),
                             'canPrepare': can_prepare, 'allowStale': False, **stale}
    if not entry.get('accountId'):
        add_log('Warning: no PSN account ID found in the transfer metadata for this download; encrypt cannot run.')


def require_open() -> tuple[dict[str, Any], Any]:
    if OPEN.get('save') is None or not OPEN.get('session'):
        raise AppError('no_open_save', 'Open a PC save or a downloaded PS5 save first')
    return OPEN['session'], OPEN['save']


def require_dl2(save: Any) -> None:
    if not isinstance(save, dl2save.SaveFile):
        raise AppError('wrong_game', 'This editor action is only available for Dying Light 2 saves. '
                       'For The Beast / Dying Light 1 use the field table on the Edit screen.')


def apply_open() -> Path:
    entry, save = require_open()
    if not save.modified():
        with LOCK:
            STATE['message'] = 'No changes to save yet — change a value on Edit first.'
            STATE['error'] = None
        add_log('Save edits skipped: no changes')
        raise AppError('no_edits',
                       'No changes to save yet — change a value, click that row\'s Apply (or just click Save edits: '
                       'pending fields are applied automatically), then save again.')
    problems = save.verify()
    if problems:
        raise AppError('verify_failed', '; '.join(problems)[:400])
    if not save.crc_ok():
        save.fixCrc()
    data = save.serialize()
    sid = entry['id']
    rel = str(OPEN['progressRel'])
    out = session_dir(sid) / 'edited' / rel
    _atomic_write(out, data)
    # persist library metadata / change log
    entry = dict(entry)
    entry.update({'edited': True, 'updatedAt': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                  'changes': list(save.changes), 'version': save.version, 'parser': save.parser,
                  'gzip': save.gzipped, 'progressFile': rel, 'game': getattr(save, 'game', entry.get('game') or 'dl2')})
    _write_json(session_dir(sid) / 'changes.json', {'changes': save.changes, 'updatedAt': entry['updatedAt']})
    library_update(entry)
    OPEN['session'] = entry
    with LOCK:
        STATE['open'] = open_meta()
        STATE['error'] = None
        if entry['source'] == 'ps5':
            STATE['send'].update({'stage': 'idle', 'message': 'Edits saved. Prepare the encrypted save for your PS5.',
                                  'canStart': False, 'encrypted': False, 'error': None,
                                  'deleteConfirmed': False, 'restoreMode': False, 'sessionId': sid})
        elif entry['source'] == 'ps4':
            STATE['send'].update({'stage': 'idle', 'platform': 'ps4',
                                  'message': 'Edits saved. Prepare the encrypted PS4 files for USB.',
                                  'canStart': False, 'encrypted': False, 'error': None,
                                  'deleteConfirmed': False, 'restoreMode': False, 'sessionId': sid})
        else:
            STATE['send'].update({'stage': 'applied', 'message': 'Edits saved. You can export the .sav.',
                                  'sessionId': sid, 'error': None})
    add_log('Saved edits to %s (%d change(s))' % (rel, len(save.changes)))
    return out


def open_pc_bytes(name: str, data: bytes) -> dict[str, Any]:
    name = Path(str(name or 'save.sav')).name
    if not name or name in ('.', '..'):
        raise AppError('bad_request', 'A file name is required')
    if len(data) == 0:
        raise AppError('invalid_save', 'The file is empty')
    if len(data) > 512 * 1024 * 1024:
        raise AppError('too_large', 'File is too large')
    # validate before creating session
    try:
        save = gameformats.loadSave(data, name=name)
    except Exception as e:
        raise AppError(*gameformats.describe_error(e))
    sid = _new_session_id('pc')
    sess = session_dir(sid)
    orig = sess / 'original' / name
    orig.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(orig, data)
    entry = {
        'id': sid, 'source': 'pc', 'createdAt': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'title': None, 'owner': None, 'ownerName': None, 'progressFile': name,
        'game': getattr(save, 'game', 'dl2'), 'gameName': gameformats.game_name(getattr(save, 'game', 'dl2')),
        'version': save.version, 'parser': save.parser, 'gzip': save.gzipped,
        'files': [{'path': name, 'size': len(data)}],
        'originalFiles': [{'path': name, 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()}],
        'edited': False, 'status': 'downloaded', 'sentAt': None,
    }
    _write_json(sess / 'session.json', entry)
    library_update(entry)
    with LOCK:
        OPEN['session'] = entry
        OPEN['save'] = save
        OPEN['progressRel'] = name
        STATE['open'] = open_meta()
        STATE['stage'] = 'editing'
        STATE['message'] = 'Opened %s (%s, %s)' % (name, save.version, save.parser)
        STATE['error'] = None
        STATE['send'] = {'stage': 'idle', 'message': 'Apply your edits to export the .sav.',
                         'restoreMode': False, 'deleteConfirmed': False, 'encrypted': False,
                         'canStart': False, 'error': None, 'sessionId': sid}
    add_log('Opened PC save %s (%s, %s, %s)' % (name, getattr(save, 'game', 'dl2'), save.version, save.parser))
    return open_meta() or {}


# --------------------------------------------------------------------------- PS4 saves

def _valid_account_id(v: Any) -> str | None:
    if isinstance(v, str) and re.fullmatch(r'[0-9a-fA-F]{16}', v.strip()):
        return v.strip().lower()
    return None


def _ps4_incoming(token: str) -> Path:
    return data_dir() / 'ps4-incoming' / token


def ps4_upload(token: str, role: str, name: str, data: bytes) -> dict[str, Any]:
    if role not in ('image', 'bin'):
        raise AppError('bad_request', 'role must be image or bin')
    if not data:
        raise AppError('bad_request', 'empty file')
    if len(data) > 512 * 1024 * 1024:
        raise AppError('too_large', 'PS4 save file is too large (max 512 MB)')
    if not re.fullmatch(r'[A-Za-z0-9_-]{6,64}', token or ''):
        raise AppError('bad_request', 'invalid upload token')
    d = _ps4_incoming(token)
    d.mkdir(parents=True, exist_ok=True)
    _atomic_write(d / role, data)
    meta = _read_json(d / 'meta.json', {})
    if not isinstance(meta, dict):
        meta = {}
    meta['imageName' if role == 'image' else 'binName'] = Path(str(name or '')).name or ('save' if role == 'image' else 'save.bin')
    _write_json(d / 'meta.json', meta)
    files = [p.name for p in d.iterdir() if p.name in ('image', 'bin')]
    return {'token': token, 'role': role, 'size': len(data), 'files': files,
            'imageName': meta.get('imageName'), 'binName': meta.get('binName')}


def start_ps4_decrypt(token: str, account_id: Any = None) -> None:
    with LOCK:
        if STATE.get('ps4', {}).get('running'):
            raise AppError('busy', 'A PS4 save is already being decrypted')
        c = client()
        if not c.signed_in:
            raise AppError('not_signed_in', 'Sign in to GarlicSaves first (PS4 decrypt/encrypt run on GarlicSaves)')
        d = _ps4_incoming(token)
        if not (d / 'image').is_file() or not (d / 'bin').is_file():
            raise AppError('ps4_files', 'Choose the PS4 save file and its matching .bin companion')
        acc = _valid_account_id(account_id)
        STATE['ps4'] = {'running': True, 'stage': 'decrypting', 'message': 'Uploading the PS4 save pair to GarlicSaves…',
                        'error': None, 'files': [], 'sessionId': None}
        STATE['error'] = None
    threading.Thread(target=ps4_decrypt_job, args=(token, acc), daemon=True).start()


def ps4_decrypt_job(token: str, account_id: str | None) -> None:
    sess = None
    try:
        d = _ps4_incoming(token)
        meta = _read_json(d / 'meta.json', {})
        if not isinstance(meta, dict):
            meta = {}
        image_name = meta.get('imageName') or 'save'
        bin_name = meta.get('binName') or (image_name + '.bin')
        sid = _new_session_id('ps4')
        sess = session_dir(sid)
        orig = sess / 'original' / 'ps4'
        orig.mkdir(parents=True, exist_ok=True)
        img = orig / image_name
        binp = orig / bin_name
        _atomic_write(img, (d / 'image').read_bytes())
        _atomic_write(binp, (d / 'bin').read_bytes())
        shutil.rmtree(d, ignore_errors=True)
        original_files = [
            {'path': image_name, 'size': img.stat().st_size, 'sha256': _sha256_file(img)},
            {'path': bin_name, 'size': binp.stat().st_size, 'sha256': _sha256_file(binp)},
        ]
        c = client()
        with LOCK:
            STATE['ps4'].update({'stage': 'decrypting', 'message': 'Decrypting on GarlicSaves…', 'sessionId': sid})
        add_log('PS4: decrypting pair %s + %s' % (image_name, bin_name))
        try_tmp = sess / 'decrypt-tmp'
        if try_tmp.exists():
            shutil.rmtree(try_tmp)
        top = c.decryptImage(img, try_tmp, companion=binp, platform='ps4', timeout=20 * 60,
                             on_status=lambda st: add_log('ps4 decrypt: %s' % st),
                             on_progress=lambda info: _update_ps4_progress(info))
        dec = sess / 'decrypted'
        if dec.exists():
            shutil.rmtree(dec)
        if top.is_dir():
            shutil.move(str(top), str(dec))
            shutil.rmtree(try_tmp, ignore_errors=True)
        else:
            shutil.move(str(try_tmp), str(dec))
        layout = inspect_decrypted(dec)
        _write_json(sess / 'layout.json', layout)
        param_fields = (layout.get('param') or {}).get('fields') or {}
        acc = account_id or _valid_account_id(param_fields.get('ACCOUNT_ID')) or _valid_account_id(param_fields.get('account_id'))
        title = (param_fields.get('TITLE_ID') or param_fields.get('TITLE') or '') if isinstance(param_fields, dict) else ''
        candidates = [p for p in layout['progress'] if p.get('parsed')]
        candidates.sort(key=lambda p: (p.get('parser') != 'rtti', -int(p.get('items') or 0), p.get('path') or ''))
        progress = candidates[0] if candidates else None
        game_key = (progress or {}).get('game')
        if not game_key and isinstance(title, str):
            game_key = {'CUSA': 'dl1'}.get(title[:4]) if title.startswith('CUSA') else None
        entry_meta = {
            'id': sid, 'source': 'ps4', 'platform': 'ps4',
            'createdAt': datetime.now(timezone.utc).isoformat(timespec='seconds'),
            'game': game_key or 'dl1', 'gameName': gameformats.game_name(game_key or 'dl1'),
            'title': title or None, 'titleRegion': None, 'owner': None, 'ownerName': None,
            'accountId': acc, 'progressFile': progress['path'] if progress else None,
            'version': progress.get('version') if progress else None,
            'parser': progress.get('parser') if progress else None,
            'gzip': progress.get('gzip') if progress else None,
            'files': layout['files'], 'param': layout['param'], 'originalFiles': original_files,
            'imageName': image_name, 'binName': bin_name,
            'edited': False, 'status': 'downloaded' if progress else 'unsupported_layout', 'sentAt': None,
        }
        _write_json(sess / 'session.json', entry_meta)
        library_update(entry_meta)
        if not progress:
            msg = 'Decrypted, but no Dying Light save file was found inside the PS4 pair.'
            with LOCK:
                STATE['ps4'] = {'running': False, 'stage': 'error', 'message': msg, 'error': msg,
                                'files': layout['files'], 'sessionId': sid}
                STATE['error'] = {'code': 'unsupported_save_layout', 'message': msg}
            add_log('PS4 decrypt: ' + msg)
            return
        open_save_from_session(entry_meta, load_edited=False)
        with LOCK:
            STATE['ps4'] = {'running': False, 'stage': 'done',
                            'message': 'PS4 save decrypted (%s). Edit it, then prepare for USB on Send back.'
                                        % (gameformats.game_name(game_key or 'dl1')),
                            'error': None, 'files': layout['files'], 'sessionId': sid}
            STATE['message'] = 'PS4 save ready. You can edit it now.'
        add_log('PS4 save decrypted: %s (%s)' % (entry_meta['progressFile'], entry_meta['gameName']))
    except BaseException as e:
        d = public_error(e)
        msg = d.get('message') or 'PS4 decrypt failed'
        with LOCK:
            STATE['ps4'] = {'running': False, 'stage': 'error', 'message': msg, 'error': msg,
                            'files': [], 'sessionId': None}
            STATE['error'] = {'code': d.get('code') or 'ps4_failed', 'message': msg}
        add_log('PS4 decrypt stopped: %s' % msg)


def _update_ps4_progress(info: dict[str, Any]) -> None:
    with LOCK:
        ps = STATE.get('ps4')
        if not ps:
            return
        st = info.get('status')
        if st:
            ps['message'] = 'GarlicSaves job: %s%s' % (
                st, ' (queue position %s)' % info['position'] if info.get('position') is not None else '')
        if info.get('sent') is not None and info.get('size'):
            ps['message'] = 'Uploading to GarlicSaves: %d / %d bytes' % (info['sent'], info['size'])


def start_ps4_prepare(sid: str, account_id: Any = None) -> None:
    with LOCK:
        if STATE.get('send', {}).get('stage') == 'preparing':
            raise AppError('busy', 'A PS4 encrypt job is already running')
        c = client()
        if not c.signed_in:
            raise AppError('not_signed_in', 'Sign in to GarlicSaves first')
        entry = _session_info(sid)
        if entry.get('source') != 'ps4':
            raise AppError('bad_request', 'Not a PS4 save session')
        acc = _valid_account_id(account_id) or _valid_account_id(entry.get('accountId'))
        if not acc:
            raise AppError('account_unknown',
                           'Enter the 16-hex PS4 account ID (the folder name under PS4/SAVEDATA on the USB drive) to encrypt for.')
        if acc != entry.get('accountId'):
            entry['accountId'] = acc
            _write_json(session_dir(sid) / 'session.json', entry)
            lib = library_entry(sid) or dict(entry)
            lib['accountId'] = acc
            library_update(lib)
        STATE['send'].update({'stage': 'preparing', 'platform': 'ps4', 'error': None, 'encrypted': False,
                              'canStart': False, 'sessionId': sid, 'accountId': acc,
                              'message': 'Encrypting the edited PS4 save on GarlicSaves…'})
    threading.Thread(target=ps4_prepare_job, args=(sid, acc), daemon=True).start()


def ps4_prepare_job(sid: str, account_id: str) -> None:
    try:
        entry = _session_info(sid)
        sess = session_dir(sid)
        rel = entry.get('progressFile')
        if not rel:
            raise AppError('not_found', 'No progress file in this PS4 session')
        edited = sess / 'edited' / rel
        if OPEN.get('save') is not None and OPEN['session'].get('id') == sid and OPEN['save'].modified():
            edited = apply_open()
        if not edited.is_file():
            raise AppError('no_edits', 'Save your edits first (Edit → Save edits), then prepare again.')
        dec = sess / 'decrypted' / rel
        if not dec.is_file():
            raise AppError('not_found', 'The decrypted PS4 file is missing')
        if edited.read_bytes() == dec.read_bytes():
            raise AppError('no_edits', 'No changes have been applied yet, so nothing was encrypted.')
        work = sess / 'work' / ('ps4-' + secrets.token_hex(4))
        if work.exists():
            shutil.rmtree(work)
        shutil.copytree(sess / 'decrypted', work)
        target = work / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(edited, target)
        out_dir = sess / 'upload' / 'ps4'
        c = client()

        def on_status(msg: str) -> None:
            add_log('ps4 encrypt: %s' % msg)
            with LOCK:
                STATE['send']['message'] = 'GarlicSaves: %s' % str(msg)[:180]

        files = c.encryptFilesToDir(work, account_id, out_dir, platform='ps4',
                                    on_status=on_status, on_progress=lambda info: _update_send_progress(info),
                                    timeout=20 * 60)
        shutil.rmtree(work, ignore_errors=True)
        names = [p.name for p in files]
        info = _session_info(sid)
        info.update({'edited': True, 'accountId': account_id,
                     'updatedAt': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                     'ps4PreparedHash': _sha256_file(edited),
                     'ps4PreparedAt': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                     'outputFiles': names, 'changes': list(OPEN['save'].changes) if OPEN.get('save') is not None and OPEN['session'].get('id') == sid else info.get('changes', [])})
        _write_json(sess / 'session.json', info)
        library_update(info)
        with LOCK:
            STATE['send'].update({
                'stage': 'prepared', 'platform': 'ps4', 'encrypted': True, 'canStart': False,
                'sessionId': sid, 'accountId': account_id, 'outputFiles': names, 'error': None,
                'message': 'Encrypted PS4 files are ready: %s. Copy them back to your USB folder, then restore on the PS4.' % ', '.join(names),
            })
        add_log('PS4 encrypted files ready: %s' % ', '.join(names))
    except BaseException as e:
        d = public_error(e)
        msg = d.get('message') or 'PS4 encrypt failed'
        with LOCK:
            STATE['send'].update({'stage': 'error', 'platform': 'ps4', 'error': msg, 'message': msg,
                                  'encrypted': False, 'canStart': False})
        add_log('PS4 encrypt stopped: %s' % msg)


def _update_send_progress(info: dict[str, Any]) -> None:
    with LOCK:
        st = info.get('status')
        if st:
            STATE['send']['message'] = 'GarlicSaves job: %s%s' % (
                st, ' (queue position %s)' % info['position'] if info.get('position') is not None else '')
        if info.get('sent') is not None and info.get('size'):
            STATE['send']['message'] = 'Uploading workspace: %d / %d bytes' % (info['sent'], info['size'])


def save_state() -> dict[str, Any]:
    if OPEN.get('save') is None:
        return {'open': None, 'save': None, 'send': STATE.get('send')}
    s: dl2save.SaveFile = OPEN['save']
    return {'open': open_meta(), 'save': s.to_dict(include_items=True), 'send': STATE.get('send')}


# --------------------------------------------------------------------------- send back

def _session_info(sid: str) -> dict[str, Any]:
    info = _read_json(session_dir(sid) / 'session.json', {})
    if not isinstance(info, dict):
        info = {}
    lib_entry = _enriched_entry(sid) or library_entry(sid) or {}
    merged = dict(lib_entry)
    merged.update(info)
    return merged


def send_prepare_job(sid: str, allow_stale: bool = False) -> None:
    try:
        with LOCK:
            STATE['send'].update({'stage': 'preparing', 'message': 'Encrypting your edited save on GarlicSaves…',
                                  'error': None, 'encrypted': False, 'deleteConfirmed': False,
                                  'restoreMode': False, 'canStart': False, 'sessionId': sid,
                                  'allowStale': bool(allow_stale)})
            STATE['stage'] = 'sending_prepare'
            STATE['error'] = None
        entry = _session_info(sid)
        if entry.get('source') != 'ps5':
            raise AppError('bad_request', 'Only PS5 downloads can be prepared for the console')
        _check_stale(sid, allow_stale)
        with LOCK:
            STATE['send'].update(_stale_fields(entry))
        fw = (entry.get('console') or {}).get('firmware')
        if fw and firmware_bad(fw):
            raise AppError('firmware_bad', 'PS5 system software %s has a reported send-back problem; refusing to prepare.'
                           % firmware_display(fw))
        if not entry.get('accountId'):
            raise AppError('account_unknown', 'No PSN account ID was found for this save; cannot encrypt')
        sess = session_dir(sid)
        rel = entry.get('progressFile')
        edited = sess / 'edited' / rel
        pending = (OPEN.get('save') is not None and OPEN['session'].get('id') == sid
                   and OPEN['save'].modified())
        if not pending and _prepared_image(sess, entry, edited) is not None:
            with LOCK:
                STATE['send'].update({
                    'stage': 'prepared', 'encrypted': True, 'canStart': True, 'deleteConfirmed': False,
                    'message': 'Encrypted replacement is ready (reusing the prepared GarlicSaves image). '
                               'DELETE the Dying Light save on your PS5 first, then send.',
                    'error': None, 'sessionId': sid, 'restoreMode': False,
                    'allowStale': bool(allow_stale), **_stale_fields(entry)})
                STATE['stage'] = 'send_ready'
                STATE['error'] = None
            add_log('Reusing prepared encrypted save for %s (no new GarlicSaves job)' % rel)
            return
        if not edited.is_file():
            # auto-apply if there are unsaved changes in the open editor
            if OPEN.get('save') is not None and OPEN['session'].get('id') == sid and OPEN['save'].modified():
                edited = apply_open()
            else:
                raise AppError('no_edits', 'No edits saved yet: change a value on Edit, click Apply (or Save edits), then Prepare again.')
        dec_check = sess / 'decrypted' / rel
        if not dec_check.is_file():
            raise AppError('not_found', 'The decrypted progress file is missing from this download')
        if edited.read_bytes() == dec_check.read_bytes():
            raise AppError('no_edits',
                           'No changes have been applied to the save yet, so nothing was encrypted (no GarlicSaves job was sent). '
                           'Go to 5 · Edit, change a value, click that row\'s Apply or Save edits, confirm the Change log shows a change, '
                           'then click Prepare encrypted save again.')
        if not _disk_ok():
            raise AppError('disk_full', 'Not enough free disk space (need at least 256 MB free)')
        c = client()
        if not c.signed_in:
            raise AppError('not_signed_in', 'Sign in to GarlicSaves first')
        dec = sess / 'decrypted'
        if not dec.is_dir():
            raise AppError('not_found', 'The decrypted save files are missing from this download')
        work = sess / 'work' / ('workspace-' + secrets.token_hex(4))
        if work.exists():
            shutil.rmtree(work)
        shutil.copytree(dec, work)
        # replace the progress file with the edited one (same relative path)
        target = work / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(edited, target)
        out_img = sess / 'upload' / 'encrypted.img'
        out_img.parent.mkdir(parents=True, exist_ok=True)

        def on_status(msg: str) -> None:
            add_log('encrypt: %s' % msg)
            with LOCK:
                STATE['send']['message'] = 'GarlicSaves: %s' % str(msg)[:180]

        def on_progress(info: dict[str, Any]) -> None:
            st = info.get('status')
            with LOCK:
                if st:
                    STATE['send']['message'] = 'GarlicSaves job: %s%s' % (
                        st, ' (queue position %s)' % info['position'] if info.get('position') is not None else '')
                if info.get('sent') is not None and info.get('size'):
                    STATE['send']['message'] = 'Uploading workspace: %d / %d bytes' % (info['sent'], info['size'])

        img = c.encryptFiles(work, entry['accountId'], out_img, on_status=on_status,
                             on_progress=on_progress, timeout=20 * 60)
        shutil.rmtree(work, ignore_errors=True)
        info = _session_info(sid)
        prepared_hash = _sha256_file(edited)
        info.update({'encryptedImage': str(img.relative_to(sess)), 'preparedAt': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                     'preparedHash': prepared_hash})
        _write_json(sess / 'session.json', info)
        lib_entry = library_entry(sid) or {}
        lib_entry.update({'encryptedImage': info['encryptedImage'], 'preparedAt': info['preparedAt'],
                          'preparedHash': prepared_hash})
        library_update(lib_entry)
        with LOCK:
            STATE['send'].update({
                'stage': 'prepared', 'encrypted': True, 'canStart': True, 'deleteConfirmed': False,
                'message': 'Encrypted replacement is ready. DELETE the Dying Light save on your PS5 first, then send.',
                'error': None, 'sessionId': sid, 'restoreMode': False})
            STATE['stage'] = 'send_ready'
            STATE['error'] = None
        add_log('Encrypted replacement prepared for %s' % rel)
    except BaseException as e:
        d = public_error(e)
        with LOCK:
            STATE['send'].update({'stage': 'error', 'encrypted': False, 'canStart': False,
                                  'error': d.get('message') or d.get('code'), 'message': d.get('message') or 'Prepare failed'})
            STATE['stage'] = 'send_error'
            STATE['error'] = d
        add_log('Prepare failed: %s' % (d.get('message') or d.get('code')))


def start_send_prepare(allow_stale: bool = False) -> None:
    with LOCK:
        entry, save = require_open()
        if entry.get('source') != 'ps5':
            raise AppError('bad_request', 'PC saves are exported, not sent to a PS5')
        sid = entry['id']
        if STATE.get('send', {}).get('stage') == 'preparing':
            raise AppError('busy', 'Already preparing the encrypted save')
        latest = _enriched_entry(sid) or entry
        _check_stale(sid, allow_stale)
        sess = session_dir(sid)
        rel = entry.get('progressFile')
        edited = sess / 'edited' / rel
        pending = OPEN.get('save') is not None and OPEN['save'].modified()
        if not pending and _prepared_image(sess, latest, edited) is not None:
            STATE['send'].update({
                'stage': 'prepared', 'encrypted': True, 'canStart': True, 'deleteConfirmed': False,
                'message': 'Encrypted replacement is ready (reusing the prepared GarlicSaves image). '
                           'DELETE the Dying Light save on your PS5 first, then send.',
                'error': None, 'sessionId': sid, 'restoreMode': False,
                'allowStale': bool(allow_stale), **_stale_fields(latest)})
            STATE['stage'] = 'send_ready'
            STATE['error'] = None
            STATE['message'] = 'Encrypted replacement is ready.'
            add_log('Reusing prepared encrypted save for %s (no new GarlicSaves job)' % rel)
            return
        check_ports()
        CANCEL.clear()
        STATE['error'] = None
        STATE['message'] = 'Preparing the encrypted save on GarlicSaves…'
    threading.Thread(target=send_prepare_job, args=(sid, allow_stale), daemon=True).start()


def _upload_metadata(up: Path, lib: Path, owner: str, uname: str, entry_id: int) -> tuple[Path, Path]:
    out_db = up / 'generated-metadata.db'
    out_manifest = up / 'generated-upload-manifest.json'
    cmd = tool_command('poc.dt_metadata', '--output', str(out_db), '--user-id', owner,
           '--user-name', uname or 'user', '--entry-id', str(entry_id), '--assets', str(up / 'lib'),
           '--manifest-output', str(out_manifest), '--source', str(lib / 'Transfer-Metadata' / 'metadata.db'))
    r = subprocess.run(cmd, cwd=str(VENDOR), env=vendor_env(), capture_output=True, text=True,
                       timeout=120, encoding='utf-8', errors='replace')
    if r.returncode != 0:
        raise AppError('upload_metadata_failed', (r.stdout + r.stderr)[-300:] or 'dt_metadata failed')
    return out_db, out_manifest


def send_transfer_complete(files_done: int, line: str) -> bool:
    """True once the PS5 has received at least one save file and the source is idle again.

    dt_source keeps listening for another command connection even after the PS5 finishes
    (its final 0xb3/0x94 exchange is followed by "[tcp] waiting for the next command
    connection on 1004"), so without this the send job would wait forever and never record
    sentAt / let the UI show Sent.
    """
    if files_done <= 0:
        return False
    return ('[tcp] waiting for the next command connection' in line
            or '[cmd] session ended' in line)


def send_job(sid: str, restore_mode: bool) -> None:
    p = None
    try:
        entry = _session_info(sid)
        sess = session_dir(sid)
        owner = entry.get('owner')
        title = entry.get('title')
        entry_id = entry.get('entryId')
        if not owner or not title or entry_id is None:
            raise AppError('bad_request', 'This session has no PS5 transfer catalogue entry')
        console = entry.get('console') or {}
        fw = console.get('firmware')
        if fw and firmware_bad(fw):
            raise AppError('firmware_bad', 'PS5 system software %s has a reported send-back problem; refusing to send.'
                           % firmware_display(fw))
        lib = sess / 'lib'
        if not (lib / 'Transfer-Metadata' / 'metadata.db').is_file():
            raise AppError('not_found', 'The original transfer library for this download is missing')
        rel = entry.get('imageFile')
        if not rel:
            raise AppError('not_found', 'This download has no recorded save image file')
        up = sess / 'upload'
        up_lib = up / 'lib'
        if up_lib.exists():
            shutil.rmtree(up_lib)
        shutil.copytree(lib, up_lib)
        target = up_lib / 'Saves' / owner / title / rel
        if restore_mode:
            orig = sess / 'original' / 'Saves' / owner / title / rel
            if not orig.is_file():
                raise AppError('not_found', 'The untouched original save file is missing from the library')
            replacement = orig
        else:
            img = entry.get('encryptedImage') or (str((up / 'encrypted.img').relative_to(sess)) if (up / 'encrypted.img').is_file() else None)
            if not img:
                raise AppError('not_prepared', 'Prepare the encrypted save first')
            replacement = sess / img
            if not replacement.is_file():
                raise AppError('not_prepared', 'The encrypted save file is missing; prepare it again')
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(replacement, target)
        add_log('Building PS5 upload catalogue (%s)…' % ('original restore' if restore_mode else 'edited save'))
        with LOCK:
            STATE['send'].update({'stage': 'preparing', 'message': 'Building the PS5 upload catalogue…', 'error': None})
        out_db, out_manifest = _upload_metadata(up, lib, owner, entry.get('ownerName') or 'user', int(entry_id))
        with LOCK:
            STATE['send'].update({'stage': 'sending',
                                  'message': 'On your PS5 open Data Transfer, pick Pilgrim Garage, then Start Transfer. Do not press the console power button.'})
            STATE['stage'] = 'sending'
        rly = get_relay()
        env = vendor_env({
            'DT_METADATA': str(out_db), 'DT_ASSETS': str(up_lib), 'DT_MANIFEST': str(out_manifest),
            'DT_UPLOAD_KIND': 'save', 'DT_LOG': str(up / 'dt-source.log'),
            'DT_PAIRING_PREFIX': str(prefix_path(console)), 'DT_EXPECTED_HOST_ID': str(console.get('hostId', '')),
            'DT_AUTO_POWER': '1', 'DT_PORT': str(DEFAULT_PORTS['command']),
            'DT_DATA_PORT': str(DEFAULT_PORTS['data']), 'DT_DISCOVERY_PORT': str(DEFAULT_PORTS['discovery']),
            'DT_HOST_NAME': APP_NAME, 'DT_ORACLE_HOST': '127.0.0.1', 'DT_ORACLE_PORT': str(rly.port),
            'DT_SYSTEM_VERSION': str(fw or ''), 'DT_CONSOLE_HOST': str(console.get('host', '')),
        })
        if sys.platform.startswith('linux'):
            env['DT_CONSOLE_HOST'] = str(console.get('host', ''))
        registry = lib / 'Transfer-Metadata' / 'user-registry.json'
        if registry.is_file():
            env['DT_USER_REGISTRY'] = str(registry)
        p = subprocess.Popen(tool_command('poc.dt_source'), cwd=str(VENDOR), env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             encoding='utf-8', errors='replace')
        PROC['p'] = p
        with LOCK:
            SEND_RATE_LIMIT['msg'] = None
        files_done = 0
        completed = False
        rate_limited = False
        for raw in p.stdout:  # type: ignore[union-attr]
            line = raw.rstrip()
            if not line:
                continue
            add_log(line[:300])
            if 'rate limited by GarlicSaves' in line:
                rate_limited = True
                with LOCK:
                    SEND_RATE_LIMIT['msg'] = line
                    STATE['send']['message'] = 'GarlicSaves rate-limited the key service; stopping this transfer…'
                try:
                    p.terminate()
                    p.wait(timeout=5)
                except Exception:
                    try:
                        p.kill()
                    except OSError:
                        pass
                break
            with LOCK:
                if SEND_RATE_LIMIT.get('msg') and not rate_limited:
                    rate_limited = True
            if 'GFP5 file complete' in line:
                files_done += 1
                with LOCK:
                    STATE['send']['message'] = 'Sending save to the PS5… (%d file(s) sent)' % files_done
            elif 'search received' in line or 'answered' in line:
                with LOCK:
                    STATE['send']['message'] = 'PS5 found Pilgrim Garage; waiting for it to start the transfer…'
            elif 'connection from' in line or '[data] connection' in line:
                with LOCK:
                    STATE['send']['message'] = 'PS5 connected; sending your save. Do not press the power button.'
            if send_transfer_complete(files_done, line):
                completed = True
                try:
                    p.terminate()
                    p.wait(timeout=5)
                except Exception:
                    try:
                        p.kill()
                    except OSError:
                        pass
                break
        rc = p.wait()
        PROC['p'] = None
        if CANCEL.is_set():
            raise AppError('cancelled', 'Send back cancelled')
        with LOCK:
            rl_msg = SEND_RATE_LIMIT.get('msg')
        if rl_msg or rate_limited:
            raise AppError('rate_limited', _rate_limit_text(str(rl_msg or '')))
        if not completed and rc != 0:
            raise AppError('send_failed', 'The transfer tool ended with code %d; see the log.' % rc)
        with LOCK:
            STATE['send'].update({'stage': 'sent', 'canStart': False, 'deleteConfirmed': True,
                                  'message': 'Sent. Your PS5 will ask to restart; then launch the game and load the save.',
                                  'error': None})
            STATE['stage'] = 'sent'
        lib_entry = library_entry(sid) or {}
        now = datetime.now(timezone.utc).isoformat(timespec='seconds')
        if restore_mode:
            lib_entry['restoredAt'] = now
        else:
            lib_entry['sentAt'] = now
        library_update(lib_entry)
        info = _session_info(sid)
        info['restoredAt' if restore_mode else 'sentAt'] = now
        _write_json(sess / 'session.json', info)
        add_log('Sent back to PS5 (%s).' % ('original restored' if restore_mode else 'edited save'))
    except BaseException as e:
        if isinstance(e, AppError) and e.code == 'cancelled':
            msg, code = 'Send back cancelled.', 'cancelled'
        else:
            d = public_error(e)
            msg, code = d.get('message') or 'Send failed', d.get('code') or 'send_failed'
        with LOCK:
            STATE['send'].update({'stage': 'error', 'error': msg, 'message': msg})
            STATE['stage'] = 'send_error'
            STATE['error'] = {'code': code, 'message': msg}
        add_log('Send stopped: %s' % msg)
    finally:
        PROC['p'] = None
        if p is not None and p.poll() is None:
            try:
                p.terminate()
            except OSError:
                pass


def start_send(delete_confirmed: bool, allow_stale: bool = False) -> None:
    if delete_confirmed is not True:
        raise AppError('delete_not_confirmed', 'Confirm that you deleted the Dying Light save on your PS5 first')
    with LOCK:
        s = STATE.get('send', {})
        sid = s.get('sessionId')
        restore = bool(s.get('restoreMode'))
        if not sid:
            raise AppError('bad_request', 'Nothing is ready to send')
        if not s.get('canStart'):
            raise AppError('not_prepared', 'Prepare the encrypted save first')
        if s.get('stage') in ('sending', 'preparing'):
            raise AppError('busy', 'A transfer is already running')
        if not restore:
            _check_stale(sid, allow_stale)
            latest = _enriched_entry(sid)
            if latest:
                s.update(_stale_fields(latest))
        check_ports()
        CANCEL.clear()
    threading.Thread(target=send_job, args=(sid, restore), daemon=True).start()


def restore_originals(sid: str) -> None:
    entry = _library_session_entry(sid)
    if entry.get('source') != 'ps5':
        raise AppError('bad_request', 'Only PS5 downloads can be sent back to a console')
    sess = session_dir(sid)
    rel = entry.get('imageFile')
    if not rel or not (sess / 'original' / 'Saves' / entry.get('owner') / entry.get('title') / rel).is_file():
        raise AppError('not_found', 'The untouched original save file is missing from the library')
    fw = (entry.get('console') or {}).get('firmware')
    if fw and firmware_bad(fw):
        raise AppError('firmware_bad', 'PS5 system software %s has a reported send-back problem; refusing to send.'
                       % firmware_display(fw))
    with LOCK:
        RESTORE['sessionId'] = sid
        STATE['send'] = {
            'stage': 'prepared', 'message': 'Original save ready. DELETE the Dying Light save on your PS5 first, then send.',
            'restoreMode': True, 'deleteConfirmed': False, 'encrypted': True, 'canStart': True,
            'error': None, 'sessionId': sid, 'firmwareBad': firmware_bad(fw),
            'allowStale': False, **_stale_fields(entry),
        }
        STATE['stage'] = 'send_ready'
        STATE['error'] = None
        OPEN['session'] = None
        OPEN['save'] = None
        STATE['open'] = None


# --------------------------------------------------------------------------- server

class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):
        pass

    def _send(self, status: int, body: bytes, ctype: str = 'application/json; charset=utf-8',
              headers: dict[str, str] | None = None):
        self.send_response(status)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, status: int, obj: Any):
        self._send(status, json.dumps(obj, default=str).encode('utf-8'))

    def _body(self) -> bytes:
        n = int(self.headers.get('Content-Length') or 0)
        return self.rfile.read(n) if n > 0 else b''

    def _json_body(self) -> dict[str, Any]:
        raw = self._body()
        if not raw:
            return {}
        try:
            obj = json.loads(raw.decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            raise AppError('bad_request', 'invalid JSON body')
        if not isinstance(obj, dict):
            raise AppError('bad_request', 'JSON object expected')
        return obj

    def do_OPTIONS(self):
        self._send(204, b'', ctype='text/plain')

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            if path == '/' or path == '/index.html':
                self._static('index.html')
                return
            if path.startswith('/ui/'):
                self._static(path[len('/ui/'):])
                return
            if path == '/api/state':
                self._json(200, snapshot())
                return
            if path == '/api/save/state':
                self._json(200, save_state())
                return
            if path == '/api/save/download':
                if OPEN.get('save') is None:
                    raise AppError('no_open_save', 'Open a save first')
                problems = OPEN['save'].verify()
                if problems:
                    raise AppError('verify_failed', '; '.join(problems)[:400])
                data = OPEN['save'].serialize()
                name = Path(str(OPEN.get('progressRel') or 'save.sav')).name
                stem = name[:-4] if name.lower().endswith('.sav') else name
                self._send(200, data, ctype='application/octet-stream',
                           headers={'Content-Disposition': 'attachment; filename="%s.edited.sav"' % stem})
                return
            if path == '/api/safety':
                self._json(200, {'whatLeaves': what_leaves(), 'credits': credits_line(),
                                 'version': APP_VERSION, 'dataDir': str(data_dir())})
                return
            self._json(404, {'error': 'not_found'})
        except AppError as e:
            self._json(e.status, {'error': e.code, 'message': e.detail or e.code})
        except BaseException as e:
            d = public_error(e)
            self._json(500, {'error': d.get('code'), 'message': d.get('message')})

    def _static(self, name: str):
        try:
            target = (UI_DIR / name).resolve()
            if UI_DIR.resolve() not in target.parents and target != UI_DIR.resolve():
                raise FileNotFoundError
            if not target.is_file():
                raise FileNotFoundError
            ctype = {'.html': 'text/html; charset=utf-8', '.js': 'application/javascript; charset=utf-8',
                     '.css': 'text/css; charset=utf-8', '.svg': 'image/svg+xml'}.get(target.suffix, 'application/octet-stream')
            self._send(200, target.read_bytes(), ctype=ctype)
        except OSError:
            self._json(404, {'error': 'not_found'})

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            if path == '/api/discover':
                found = discover_consoles()
                with LOCK:
                    STATE['consoles'] = found
                    STATE['stage'] = 'console_found' if found else 'idle'
                    STATE['message'] = ('Found %d console(s).' % len(found)) if found else 'No PS5 answered.'
                add_log('Discovery: %s' % (', '.join('%s at %s (%s)' % (c.get('name'), c.get('host'), c.get('firmwareDisplay')) for c in found) if found else 'no PS5 answered'))
                self._json(200, snapshot())
                return
            if path == '/api/select-console':
                body = self._json_body()
                host = str(body.get('host') or '')
                with LOCK:
                    match = next((c for c in STATE.get('consoles', []) if c.get('host') == host), None)
                    if not match:
                        raise AppError('bad_request', 'Unknown console')
                    STATE['console'] = dict(match)
                    STATE['stage'] = 'paired' if valid_prefix(match) else 'console_selected'
                    STATE['message'] = ('Paired with %s.' if valid_prefix(match) else 'Selected %s.') % (match.get('name') or host)
                    STATE['error'] = None
                    CONFIG['console'] = {k: match.get(k) for k in ('host', 'name', 'type', 'hostId', 'firmware')}
                save_config()
                self._json(200, snapshot())
                return
            if path == '/api/signin/start':
                self._body()
                start_signin()
                self._json(200, snapshot())
                return
            if path == '/api/signin/cancel':
                self._body()
                with LOCK:
                    ev = STATE.get('_signin_stop')
                    if ev is not None and hasattr(ev, 'set'):
                        ev.set()
                    STATE['signin'] = {'status': 'idle', 'code': None, 'link': None, 'seconds': None, 'error': None}
                self._json(200, snapshot())
                return
            if path == '/api/signout':
                self._body()
                c = client()
                removed = c.signOut()
                with LOCK:
                    RELAY['r'] = None
                    STATE['signin'] = {'status': 'idle', 'code': None, 'link': None, 'seconds': None, 'error': None}
                    STATE['message'] = 'Signed out (cleared: %s)' % (', '.join(removed) or 'nothing stored')
                add_log(STATE['message'])
                self._json(200, snapshot())
                return
            if path == '/api/pair/start':
                self._body()
                start_pair()
                self._json(200, snapshot())
                return
            if path == '/api/pair/cancel':
                self._body()
                CANCEL.set()
                p = PROC.get('p')
                if p is not None and p.poll() is None:
                    try:
                        p.terminate()
                    except OSError:
                        pass
                self._json(200, snapshot())
                return
            if path == '/api/pair/forget':
                self._body()
                with LOCK:
                    con = STATE.get('console')
                    if con:
                        try:
                            prefix_path(con).unlink()
                        except OSError:
                            pass
                        STATE['paired'] = False
                        STATE['pairing'] = {'running': False, 'status': 'unpaired', 'message': 'Pairing forgotten.', 'error': None}
                        STATE['message'] = 'Pairing forgotten.'
                        STATE['stage'] = 'console_selected'
                self._json(200, snapshot())
                return
            if path == '/api/download/start':
                self._body()
                start_download()
                self._json(200, snapshot())
                return
            if path == '/api/download/cancel':
                self._body()
                CANCEL.set()
                p = PROC.get('p')
                if p is not None and p.poll() is None:
                    try:
                        p.terminate()
                    except OSError:
                        pass
                with LOCK:
                    if STATE.get('download', {}).get('running'):
                        STATE['download']['running'] = False
                        STATE['download']['stage'] = 'cancelled'
                        STATE['download']['message'] = 'Download cancelled.'
                self._json(200, snapshot())
                return
            if path == '/api/download/choose':
                body = self._json_body()
                choose_account(body.get('owner'), body.get('title'))
                self._json(200, snapshot())
                return
            if path == '/api/garlicsaves/check':
                self._body()
                try:
                    st = client().stats()
                    with LOCK:
                        STATE['garlicsaves'] = {
                            'ok': True, 'stats': st, 'checkedAt': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                            'message': 'GarlicSaves answered.',
                        }
                except BaseException as e:
                    d = public_error(e)
                    with LOCK:
                        STATE['garlicsaves'] = {
                            'ok': False, 'stats': None, 'checkedAt': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                            'message': d.get('message') or d.get('code') or 'GarlicSaves did not answer',
                            'error': d,
                        }
                self._json(200, snapshot())
                return
            if path == '/api/library/load':
                body = self._json_body()
                sid = str(body.get('id') or '')
                entry = _library_session_entry(sid)
                open_save_from_session(entry, load_edited=True)
                self._json(200, snapshot())
                return
            if path == '/api/library/open':
                body = self._json_body()
                sid = str(body.get('id') or '')
                entry = _library_session_entry(sid)
                folder = session_dir(sid)
                opened = open_folder(folder)
                if not opened:
                    raise AppError('open_failed', 'Could not open the folder; it is at %s' % folder)
                self._json(200, {'opened': True, 'folder': str(folder)})
                return
            if path == '/api/library/restore':
                body = self._json_body()
                restore_originals(str(body.get('id') or ''))
                self._json(200, snapshot())
                return
            if path == '/api/ps4/upload':
                q = urllib.parse.parse_qs(parsed.query)
                token = (q.get('token') or [''])[0]
                role = (q.get('role') or [''])[0]
                name = (q.get('name') or [''])[0]
                data = self._body()
                self._json(200, ps4_upload(token, role, name, data))
                return
            if path == '/api/ps4/start':
                body = self._json_body()
                start_ps4_decrypt(str(body.get('token') or ''), body.get('accountId'))
                self._json(200, snapshot())
                return
            if path == '/api/ps4/prepare':
                body = self._json_body()
                sid = str(body.get('sessionId') or (OPEN.get('session') or {}).get('id') or '')
                if not sid:
                    raise AppError('bad_request', 'No PS4 save session is open')
                start_ps4_prepare(sid, body.get('accountId'))
                self._json(200, snapshot())
                return
            if path == '/api/ps4/open-result':
                body = self._json_body()
                sid = str(body.get('id') or (OPEN.get('session') or {}).get('id') or '')
                folder = session_dir(sid) / 'upload' / 'ps4'
                if not folder.is_dir():
                    raise AppError('not_found', 'No encrypted PS4 output yet; prepare the save first')
                if not open_folder(folder):
                    raise AppError('open_failed', 'Could not open the folder; it is at %s' % folder)
                self._json(200, {'opened': True, 'folder': str(folder)})
                return
            if path == '/api/pc/open':
                q = urllib.parse.parse_qs(parsed.query)
                ctype = (self.headers.get('Content-Type') or '').split(';')[0].strip().lower()
                if ctype == 'application/json':
                    body = self._json_body()
                    p = Path(str(body.get('path') or ''))
                    if not p.is_file():
                        raise AppError('not_found', 'File not found')
                    data = p.read_bytes()
                    name = p.name
                else:
                    data = self._body()
                    name = (q.get('name') or [None])[0] or urllib.parse.unquote(self.headers.get('X-Filename') or '') or 'save.sav'
                meta = open_pc_bytes(name, data)
                self._json(200, {'open': meta})
                return
            if path == '/api/save/skill':
                body = self._json_body()
                entry, save = require_open()
                require_dl2(save)
                ref = body.get('ref', body.get('name'))
                value = body.get('value')
                if not isinstance(value, int) or isinstance(value, bool):
                    raise AppError('bad_request', 'value must be an integer')
                kind = body.get('kind')
                if kind in ('base', 'legend') and isinstance(ref, str) and not ref.startswith(('base:', 'legend:')):
                    ref = kind + ':' + ref
                save.setSkill(ref, value)
                with LOCK:
                    STATE['open'] = open_meta()
                    STATE['error'] = None
                    STATE['message'] = 'Changed skill %s to %s' % (ref, value)
                self._json(200, save_state())
                return
            if path == '/api/save/progression':
                body = self._json_body()
                entry, save = require_open()
                require_dl2(save)
                name = body.get('name')
                level = body.get('level')
                points = body.get('points')
                if level in ('', None):
                    level = None
                if points in ('', None):
                    points = None
                if isinstance(level, str) and level.strip().lstrip('-').isdigit():
                    level = int(level)
                if isinstance(points, str) and points.strip().lstrip('-').isdigit():
                    points = int(points)
                bucket = save.setProgression(name, level=level, points=points)
                with LOCK:
                    STATE['open'] = open_meta()
                    STATE['error'] = None
                    STATE['message'] = 'Changed progression %s (level %s, points %s)' % (
                        bucket.get('name'), bucket.get('level'), bucket.get('points'))
                self._json(200, save_state())
                return
            if path == '/api/save/weapon-preset':
                body = self._json_body()
                entry, save = require_open()
                require_dl2(save)
                ref = body.get('ref')
                if isinstance(ref, list):
                    ref = tuple(ref)
                new_id = body.get('id')
                if not isinstance(new_id, str) or not new_id:
                    raise AppError('bad_request', 'Weapon ID is required')
                item = save.applyWeaponPreset(ref, new_id)
                with LOCK:
                    STATE['open'] = open_meta()
                    STATE['error'] = None
                    STATE['message'] = 'Replaced weapon with %s (Level %d, Seed %d, Durability %.0f)' % (
                        item.name, dl2save.WEAPON_PRESET_LEVEL, dl2save.WEAPON_PRESET_SEED,
                        dl2save.WEAPON_PRESET_DURABILITY)
                add_log('Weapon preset applied: %s (level %d, seed %d, durability %.0f)' % (
                    item.name, dl2save.WEAPON_PRESET_LEVEL, dl2save.WEAPON_PRESET_SEED,
                    dl2save.WEAPON_PRESET_DURABILITY))
                self._json(200, save_state())
                return
            if path == '/api/save/field':
                body = self._json_body()
                entry, save = require_open()
                if isinstance(save, dl2save.SaveFile) or not hasattr(save, 'setField'):
                    raise AppError('wrong_game', 'Field editing is for The Beast / Dying Light 1 saves; '
                                   'use the Dying Light 2 item/skill editors for DL2 saves.')
                path_f = body.get('path')
                value = body.get('value')
                if not isinstance(path_f, str) or not path_f:
                    raise AppError('bad_request', 'field path is required')
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise AppError('bad_request', 'value must be a number')
                fld = save.setField(path_f, value)
                with LOCK:
                    STATE['open'] = open_meta()
                    STATE['error'] = None
                    STATE['message'] = 'Changed %s to %s' % (getattr(fld, 'path', path_f), getattr(fld, 'value', value))
                self._json(200, save_state())
                return
            if path == '/api/save/item':
                body = self._json_body()
                entry, save = require_open()
                require_dl2(save)
                ref = body.get('ref')
                if isinstance(ref, list):
                    ref = tuple(ref)
                field = str(body.get('field') or '')
                value = body.get('value')
                if field == 'id':
                    if not isinstance(value, str):
                        raise AppError('bad_request', 'ID must be a string')
                    save.swapItemId(ref, value)
                else:
                    if field in ('level', 'seed', 'amount'):
                        if not isinstance(value, int) or isinstance(value, bool):
                            raise AppError('bad_request', '%s must be an integer' % field)
                    elif field == 'durability':
                        if not isinstance(value, (int, float)) or isinstance(value, bool):
                            raise AppError('bad_request', 'durability must be a number')
                    else:
                        raise AppError('bad_request', 'unknown field %r' % field)
                    save.setItemField(ref, field, value)
                with LOCK:
                    STATE['open'] = open_meta()
                    STATE['error'] = None
                    STATE['message'] = 'Changed item %s %s' % (str(ref), field)
                self._json(200, save_state())
                return
            if path == '/api/save/undo':
                body = self._json_body()
                entry, save = require_open()
                undone = save.undo_last()
                with LOCK:
                    STATE['open'] = open_meta()
                    STATE['error'] = None
                    STATE['message'] = 'Undid %s' % (undone.get('field') if undone else 'nothing')
                self._json(200, save_state())
                return
            if path == '/api/save/fixcrc':
                body = self._json_body()
                entry, save = require_open()
                fixed = save.fixCrc()
                with LOCK:
                    STATE['open'] = open_meta()
                    STATE['error'] = None
                    STATE['message'] = 'Fixed %d CRC(s)' % fixed
                self._json(200, save_state())
                return
            if path == '/api/save/reset':
                body = self._json_body()
                entry, save = require_open()
                open_save_from_session(entry, load_edited=False)
                self._json(200, save_state())
                return
            if path == '/api/save/apply':
                body = self._json_body()
                apply_open()
                self._json(200, save_state())
                return
            if path == '/api/send/confirm':
                body = self._json_body()
                with LOCK:
                    s = STATE.get('send') or {}
                    if not s.get('sessionId'):
                        raise AppError('bad_request', 'Nothing is ready to send')
                    if s.get('stage') in ('sending', 'preparing'):
                        raise AppError('busy', 'A transfer is already running')
                    if 'deleteConfirmed' in body:
                        want = body.get('deleteConfirmed') is True
                        if want and not s.get('canStart'):
                            raise AppError('not_prepared', 'Prepare the encrypted save first')
                        s['deleteConfirmed'] = want
                    if 'allowStale' in body:
                        s['allowStale'] = body.get('allowStale') is True
                self._json(200, snapshot())
                return
            if path == '/api/send/prepare':
                body = self._json_body()
                start_send_prepare(body.get('allowStale') is True)
                self._json(200, snapshot())
                return
            if path == '/api/send/start':
                body = self._json_body()
                start_send(body.get('deleteConfirmed') is True, body.get('allowStale') is True)
                self._json(200, snapshot())
                return
            if path == '/api/send/cancel':
                self._body()
                CANCEL.set()
                p = PROC.get('p')
                if p is not None and p.poll() is None:
                    try:
                        p.terminate()
                    except OSError:
                        pass
                with LOCK:
                    if STATE.get('send', {}).get('stage') in ('sending', 'preparing'):
                        STATE['send'].update({'stage': 'error', 'error': 'Cancelled', 'message': 'Cancelled'})
                self._json(200, snapshot())
                return
            self._json(404, {'error': 'not_found'})
        except AppError as e:
            with LOCK:
                STATE['error'] = {'code': e.code, 'message': e.detail or e.code}
            self._json(e.status, {'error': e.code, 'message': e.detail or e.code})
        except dl2garlic.GarlicClientError as e:
            d = public_error(e)
            with LOCK:
                STATE['error'] = d
            self._json(400, d)
        except garlic.GarlicError as e:
            d = public_error(e)
            with LOCK:
                STATE['error'] = d
            self._json(400, d)
        except dl2save.DL2Error as e:
            self._json(400, {'error': 'save_error', 'message': '%s: %s' % (type(e).__name__, e)})
        except BaseException as e:
            d = public_error(e)
            add_log('Error: %s' % json.dumps(d))
            self._json(500, {'error': d.get('code'), 'message': d.get('message')})


def open_folder(folder: Path) -> bool:
    """Open a folder in the OS file manager (no shell)."""
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if os.name == 'nt':
            os.startfile(str(folder))  # type: ignore[attr-defined]
            return True
        if sys.platform == 'darwin':
            exe = shutil.which('open')
        else:
            exe = shutil.which('xdg-open')
        if not exe:
            return False
        subprocess.Popen([exe, str(folder)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL)
        return True
    except Exception:
        return False


def init_state(data_dir_override: str | Path | None = None) -> None:
    global DATA
    if data_dir_override is not None:
        DATA = Path(data_dir_override).expanduser().resolve()
    else:
        DATA = credstore._default_data_dir()
    ensure_data()
    load_config()
    with LOCK:
        STATE.clear()
        STATE.update(default_state())
        con = CONFIG.get('console')
        if isinstance(con, dict) and con.get('hostId') and con.get('firmware'):
            STATE['console'] = console_public(con)
            STATE['paired'] = bool(STATE['console'].get('paired'))
            STATE['stage'] = 'paired' if STATE['paired'] else 'console_selected'
        refresh_public()


class AppServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def make_server(host: str = '127.0.0.1', port: int = 7283, data_dir_override: str | Path | None = None) -> AppServer:
    init_state(data_dir_override)
    return AppServer((host, port), Handler)


def _is_pilgrim_running(host: str, port: int, timeout: float = 0.8) -> bool:
    """True if something at host:port answers /api/state as Pilgrim Garage."""
    probe_host = host if host not in ('0.0.0.0', '::', '') else '127.0.0.1'
    try:
        with urllib.request.urlopen('http://%s:%d/api/state' % (probe_host, port), timeout=timeout) as r:
            data = json.loads(r.read().decode('utf-8', 'replace'))
            return isinstance(data, dict) and data.get('appName') == APP_NAME
    except Exception:
        return False


def main(argv: list[str] | None = None) -> int:
    import argparse
    import errno as _errno
    p = argparse.ArgumentParser(prog='python -m engine.dl2app', description='Pilgrim Garage desktop app')
    p.add_argument('--host', default='127.0.0.1')
    p.add_argument('--port', type=int, default=None,
                   help='web UI port (default 7283; if taken by another program the next free port is used)')
    p.add_argument('--data-dir', default=None, help='data folder (default per-OS; PILGRIM_DATA overrides)')
    p.add_argument('--no-browser', action='store_true')
    args = p.parse_args(argv)
    explicit_port = args.port is not None
    base_port = args.port if explicit_port else 7283
    httpd = None
    chosen = None
    for offset in range(0, 1 if explicit_port else 20):
        port = base_port + offset
        try:
            httpd = make_server(args.host, port, args.data_dir)
            chosen = port
            break
        except OSError as e:
            busy = getattr(e, 'errno', None) in (_errno.EADDRINUSE, 48, 98, 10048)
            if busy and _is_pilgrim_running(args.host, port):
                url = 'http://%s:%d/' % (args.host if args.host not in ('0.0.0.0', '::', '') else '127.0.0.1', port)
                print('Pilgrim Garage is already running at %s — opening it.' % url, flush=True)
                if not args.no_browser:
                    threading.Thread(target=lambda: (time.sleep(0.2), webbrowser.open(url)), daemon=True).start()
                return 0
            if busy and explicit_port:
                print('Port %d is already in use by another program; choose another with --port N.' % port, flush=True)
                return 1
            if busy:
                continue
            print('Pilgrim Garage could not listen on %s:%d: %s' % (args.host, port, e), flush=True)
            return 1
    if httpd is None:
        print('No free port found between %d and %d; close the other program or use --port N.' % (base_port, base_port + 19), flush=True)
        return 1
    host, port = httpd.server_address[:2]
    url = 'http://%s:%d/' % (args.host if args.host not in ('0.0.0.0', '::', '') else '127.0.0.1', port)
    print('Pilgrim Garage %s — open %s%s' % (APP_VERSION, url, '' if chosen == base_port or explicit_port else ' (port %d was busy, using %d)' % (base_port, chosen)), flush=True)
    if not args.no_browser:
        threading.Thread(target=lambda: (time.sleep(0.4), webbrowser.open(url)), daemon=True).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
