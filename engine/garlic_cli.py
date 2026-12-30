# Pilgrim Garage - GarlicSaves client CLI (python -m engine.garlic_cli ... or python -m engine.dl2 garlic ...)
# Never prints worker_key, job_token or signed URLs.
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path

from . import garlic
from .dl2garlic import GarlicClient, describe_error


def _client(args) -> GarlicClient:
    return GarlicClient.from_store(data_dir=getattr(args, 'data_dir', None), server=getattr(args, 'server', None))


def _progress_printer(quiet: bool = False):
    last = {'status': None, 'pos': None}

    def on_progress(info):
        if quiet:
            return
        status = info.get('status')
        pos = info.get('position')
        if status != last['status'] or pos != last['pos']:
            last['status'], last['pos'] = status, pos
            bits = ['status=%s' % (status or '?')]
            if pos is not None:
                bits.append('queue position=%s' % pos)
            if info.get('eta') is not None:
                bits.append('eta=%ss' % info['eta'])
            if info.get('sent') is not None and info.get('size'):
                bits.append('sent=%s/%s' % (info['sent'], info['size']))
            print('  ' + ' '.join(bits), flush=True)
    return on_progress, (lambda msg: (None if quiet else print('  ' + str(msg), flush=True)))


def _fail(e: BaseException, client: GarlicClient | None = None) -> int:
    d = describe_error(e, client.g.key if client else None)
    print('error [%s]: %s' % (d['code'], d['message']), file=sys.stderr)
    if d.get('retry_after'):
        print('  retry after %s s' % d['retry_after'], file=sys.stderr)
    if d.get('action') == 're-auth' or d.get('action') == 'sign-in':
        print('  action: sign in again (python -m engine.dl2 garlic login)', file=sys.stderr)
    return 1


def cmd_login(args) -> int:
    client = _client(args)
    stop = threading.Event()
    shown = {}

    def on_code(user_code, link, seconds):
        shown['code'] = user_code
        print('Open %s and enter this code: %s' % (link, user_code), flush=True)
        print('(code valid for about %d s; waiting for approval...)' % int(seconds), flush=True)

    def on_wait(seconds):
        print('  GarlicSaves asked to slow down; retrying in %s s' % seconds, flush=True)

    try:
        creds = client.deviceAuthorize(name=garlic.DEVICE_NAME, on_code=on_code, stop=stop, on_wait=on_wait)
    except KeyboardInterrupt:
        return 130
    except BaseException as e:
        return _fail(e, client)
    print('Signed in as %s (%s)' % (creds.get('username') or 'unknown',
                                    client.credentials.get('source') if client.credentials else 'memory'))
    return 0


def cmd_whoami(args) -> int:
    client = _client(args)
    if not client.signed_in:
        print('not signed in')
        return 1
    print('signed in as %s (credential source: %s)' % (client.username or 'unknown', client.key_source or 'unknown'))
    try:
        acct = client.account()
        if acct:
            print('account: %s%s' % (acct.get('username') or 'unknown',
                                     ' (Priority)' if acct.get('priority') else ''))
    except BaseException as e:
        d = describe_error(e, client.g.key)
        print('account check: %s' % d['message'])
    return 0


def cmd_logout(args) -> int:
    client = _client(args)
    removed = client.signOut()
    print('signed out (cleared: %s)' % (', '.join(removed) or 'nothing stored'))
    return 0


def cmd_jobs(args) -> int:
    client = _client(args)
    try:
        ans = client.listJobs()
    except BaseException as e:
        return _fail(e, client)
    jobs = ans.get('jobs') if isinstance(ans, dict) else ans
    if args.json:
        print(json.dumps(ans, indent=2))
        return 0
    if not isinstance(jobs, list):
        print(json.dumps(ans, indent=2))
        return 0
    if not jobs:
        print('no jobs')
        return 0
    for j in jobs[:50]:
        if not isinstance(j, dict):
            continue
        print('%s  %-10s %-10s %s' % (j.get('job_id') or j.get('id') or '?', j.get('status') or '?',
                                      j.get('operation') or '', (j.get('created_at') or '')))
    return 0


def cmd_job(args) -> int:
    client = _client(args)
    on_progress, on_status = _progress_printer(args.quiet)
    try:
        if args.wait:
            j = client.pollJob(args.job_id, on_progress=on_progress, on_status=on_status,
                               timeout=args.timeout)
        else:
            j = client.jobStatus(args.job_id)
    except BaseException as e:
        return _fail(e, client)
    if args.json:
        print(json.dumps(j, indent=2))
    else:
        print('job %s: %s' % (args.job_id, j.get('status') or '?'))
        if j.get('error'):
            print('error: %s' % json.dumps(j.get('error'))[:300])
    return 0 if (not args.wait or j.get('status') == 'done') else 1


def cmd_decrypt(args) -> int:
    client = _client(args)
    on_progress, on_status = _progress_printer(args.quiet)
    try:
        top = client.decryptImage(args.image, args.output, companion=args.companion,
                                  on_status=on_status, on_progress=on_progress, timeout=args.timeout)
    except BaseException as e:
        return _fail(e, client)
    print('decrypted to %s' % top)
    files = sorted(p for p in Path(top).rglob('*') if p.is_file())
    for p in files[:200]:
        print('  %s (%d bytes)' % (p.relative_to(top).as_posix(), p.stat().st_size))
    if len(files) > 200:
        print('  ... %d more file(s)' % (len(files) - 200))
    return 0


def cmd_encrypt(args) -> int:
    client = _client(args)
    on_progress, on_status = _progress_printer(args.quiet)
    files = args.files if len(args.files) > 1 else args.files[0]
    try:
        out = client.encryptFiles(files, args.account, args.output, on_status=on_status,
                                  on_progress=on_progress, timeout=args.timeout)
    except BaseException as e:
        return _fail(e, client)
    print('encrypted image written to %s (%d bytes)' % (out, out.stat().st_size))
    return 0


def cmd_resign(args) -> int:
    client = _client(args)
    on_progress, on_status = _progress_printer(args.quiet)
    try:
        out = client.resignImage(args.image, args.account, args.output, on_status=on_status,
                                 on_progress=on_progress, timeout=args.timeout)
    except BaseException as e:
        return _fail(e, client)
    print('resigned image written to %s (%d bytes)' % (out, out.stat().st_size))
    return 0


def cmd_derive(args) -> int:
    client = _client(args)
    if not client.signed_in:
        return _fail(garlic.NotSignedIn(), client)
    try:
        keys = client.pprDerive(args.client_value, args.server_value, timeout=args.timeout)
    except BaseException as e:
        return _fail(e, client)
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    import os
    fd = os.open(str(out), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, keys)
    finally:
        os.close(fd)
    print('wrote %d key bytes to %s' % (len(keys), out))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog='python -m engine.garlic_cli',
                                description='Pilgrim Garage — GarlicSaves client (title-agnostic)')
    p.add_argument('--server', default=None, help='GarlicSaves server (default https://garlicsaves.com or GARLICSAVES_SERVER)')
    p.add_argument('--data-dir', default=None, help='data folder (default per-OS; PILGRIM_DATA overrides)')
    p.add_argument('--json', action='store_true', help='JSON output where supported')
    sub = p.add_subparsers(dest='command', required=True)

    s = sub.add_parser('login', help='device-code sign-in (once per computer)'); s.set_defaults(fn=cmd_login)
    s = sub.add_parser('whoami', help='show the signed-in account'); s.set_defaults(fn=cmd_whoami)
    s = sub.add_parser('logout', help='remove stored credentials'); s.set_defaults(fn=cmd_logout)
    s = sub.add_parser('jobs', help='list recent jobs'); s.set_defaults(fn=cmd_jobs)

    s = sub.add_parser('job', help='show or wait for a job')
    s.add_argument('job_id'); s.add_argument('--wait', action='store_true'); s.add_argument('--quiet', action='store_true')
    s.add_argument('--timeout', type=float, default=None)
    s.set_defaults(fn=cmd_job)

    s = sub.add_parser('decrypt', help='decrypt a PS5 save image (plus optional sealed-key .bin)')
    s.add_argument('image'); s.add_argument('--companion', default=None)
    s.add_argument('-o', '--output', required=True); s.add_argument('--quiet', action='store_true')
    s.add_argument('--timeout', type=float, default=None)
    s.set_defaults(fn=cmd_decrypt)

    s = sub.add_parser('encrypt', help='encrypt decrypted save files/ZIP for an account')
    s.add_argument('files', nargs='+'); s.add_argument('--account', required=True)
    s.add_argument('-o', '--output', required=True); s.add_argument('--quiet', action='store_true')
    s.add_argument('--timeout', type=float, default=None)
    s.set_defaults(fn=cmd_encrypt)

    s = sub.add_parser('resign', help='resign an encrypted image for another account')
    s.add_argument('image'); s.add_argument('--account', required=True)
    s.add_argument('-o', '--output', required=True); s.add_argument('--quiet', action='store_true')
    s.add_argument('--timeout', type=float, default=None)
    s.set_defaults(fn=cmd_resign)

    s = sub.add_parser('derive', help='derive transfer keys (ppr_derive) to a private file')
    s.add_argument('--client', dest='client_value', required=True); s.add_argument('--server', dest='server_value', required=True)
    s.add_argument('-o', '--output', required=True); s.add_argument('--timeout', type=float, default=None)
    s.set_defaults(fn=cmd_derive)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except KeyboardInterrupt:
        return 130
    except BaseException as e:
        return _fail(e)


if __name__ == '__main__':
    sys.exit(main())
