# Pilgrim Garage - command line interface.
#
# Dying Light 2 save commands (offline, zero network):
#   python -m engine.dl2 inspect FILE [--json]
#   python -m engine.dl2 verify FILE [--json]
#   python -m engine.dl2 fix-crc FILE [-o OUT | --in-place]
#   python -m engine.dl2 set-skill FILE SKILL VALUE [-o OUT | --in-place]
#   python -m engine.dl2 set-item FILE ITEM FIELD=VALUE [FIELD=VALUE ...] [-o OUT | --in-place]
#       FIELD: level, seed, amount, durability, id (or use --swap-id)
#
# GarlicSaves commands live in engine/garlic_cli.py and are reachable as `python -m engine.dl2 garlic ...`.
import argparse
import json
import sys
from pathlib import Path

from . import dl2save
from .dl2save import (DL2Error, EditError, InvalidSaveError, ItemIdTooLongError, loadSaveFile)

EXIT_OK = 0
EXIT_CRC = 1
EXIT_SAVE = 3


def _out_path(args, src: Path, suffix: str = '.edited') -> Path:
    if getattr(args, 'in_place', False):
        return src
    if getattr(args, 'output', None):
        return Path(args.output)
    return src.with_name(src.stem + suffix + src.suffix)


def _write_out(save: dl2save.SaveFile, path: Path) -> None:
    data = save.serialize()
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_bytes(data)
    tmp.replace(path)


def cmd_inspect(args) -> int:
    save = loadSaveFile(args.file)
    if args.json:
        print(json.dumps(save.to_dict(include_items=not args.no_items), indent=2))
        return EXIT_OK
    problems = save.verify()
    print('file:        %s' % args.file)
    print('version:     %s' % save.version)
    print('gzip:        %s' % ('yes' if save.gzipped else 'no'))
    print('length:      %d bytes%s' % (len(save.data), '' if len(save.data) == len(save.original_body) else ' (CHANGED)'))
    print('crc:         %s' % ('OK' if save.crc_ok() else 'MISMATCH (%d segment(s))' % len(save.crc_problems())))
    print('skills:      %d base, %d legend' % (len(save.base_skills), len(save.legend_skills)))
    print('unlockables: %d' % len(save.unlockables))
    print('inventory:   %d row(s), %d item(s)' % (len(save.rows), len(save.items)))
    for row in save.rows:
        print('  [%s] %d item(s)' % (row.name, len(row.items)))
        if not args.no_items:
            for slot, item in enumerate(row.items[:args.limit]):
                c = item.chunk
                print('    %d:%d %-42s size=%-3d lvl=%-6d seed=%-6d amt=%-10d dur=%.1f mods=%d'
                      % (row_idx(save, row), slot, item.name, item.size, c.level, c.seed, c.amount,
                         c.durability, len(item.mods)))
    print('segments:    %d (%d type-2, %d type-1)' % (
        len(save.segments),
        sum(1 for s in save.segments if s.type == 2),
        sum(1 for s in save.segments if s.type == 1)))
    if problems:
        print('problems:')
        for p in problems:
            print('  - %s' % p)
    return EXIT_OK if not problems else EXIT_CRC


def row_idx(save, row) -> int:
    for i, r in enumerate(save.rows):
        if r is row:
            return i
    return -1


def cmd_verify(args) -> int:
    save = loadSaveFile(args.file)
    problems = save.verify()
    ok = not problems
    if args.json:
        print(json.dumps({'ok': ok, 'problems': problems, 'version': save.version,
                          'segments': len(save.segments),
                          'crcOk': save.crc_ok(),
                          'sizePreserved': len(save.data) == len(save.original_body)}, indent=2))
    else:
        print('%s: %s' % (args.file, 'OK' if ok else 'INVALID'))
        for p in problems:
            print('  - %s' % p)
    return EXIT_OK if ok else EXIT_CRC


def cmd_fix_crc(args) -> int:
    save = loadSaveFile(args.file)
    fixed = save.fixCrc()
    out = _out_path(args, Path(args.file), '.fixed')
    _write_out(save, out)
    problems = save.verify()
    print('Fixed %d CRC(s); wrote %s; verification: %s'
          % (fixed, out, 'OK' if not problems else '; '.join(problems)))
    return EXIT_OK if not problems else EXIT_CRC


def _apply_and_write(save, args, apply_fn) -> int:
    apply_fn(save)
    problems = save.verify()
    if problems:
        print('Refusing to write: %s' % '; '.join(problems), file=sys.stderr)
        return EXIT_CRC
    out = _out_path(args, Path(args.file))
    _write_out(save, out)
    print('Wrote %s (%d change(s), CRC OK, length %d unchanged)'
          % (out, len(save.changes), len(save.data)))
    return EXIT_OK


def cmd_set_skill(args) -> int:
    save = loadSaveFile(args.file)
    ref = args.skill
    if args.legend and not ref.startswith(('legend:', 'base:')):
        ref = 'legend:' + ref
    return _apply_and_write(save, args, lambda s: s.setSkill(ref, args.value))


def cmd_set_item(args) -> int:
    save = loadSaveFile(args.file)

    def apply(s):
        item = s.find_item(args.item)
        for pair in args.pairs:
            if '=' not in pair:
                raise EditError('expected FIELD=VALUE, got %r' % pair)
            field, _, value = pair.partition('=')
            field = field.strip().lower()
            if field == 'id':
                s.swapItemId((item.row, item.slot), value)
            elif field in ('level', 'seed', 'amount'):
                try:
                    iv = int(value, 0)
                except ValueError:
                    raise EditError('%s needs an integer, got %r' % (field, value)) from None
                s.setItemField((item.row, item.slot), field, iv)
            elif field == 'durability':
                try:
                    fv = float(value)
                except ValueError:
                    raise EditError('durability needs a number, got %r' % value) from None
                s.setItemField((item.row, item.slot), field, fv)
            else:
                raise EditError('unknown field %r (level, seed, amount, durability, id)' % field)
        if args.swap_id is not None:
            s.swapItemId((item.row, item.slot), args.swap_id)

    return _apply_and_write(save, args, apply)


def _add_out_args(p):
    g = p.add_mutually_exclusive_group()
    g.add_argument('-o', '--output', help='output file (default: <name>.edited.sav)')
    g.add_argument('--in-place', action='store_true', help='overwrite the input file (backup it yourself)')


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog='python -m engine.dl2',
                                description='Pilgrim Garage — Dying Light 2 save CLI (offline core)')
    sub = p.add_subparsers(dest='command', required=True)

    pi = sub.add_parser('inspect', help='parse and print a save summary / full JSON')
    pi.add_argument('file')
    pi.add_argument('--json', action='store_true')
    pi.add_argument('--no-items', action='store_true')
    pi.add_argument('--limit', type=int, default=100, help='items printed per row (default 100)')
    pi.set_defaults(fn=cmd_inspect)

    pv = sub.add_parser('verify', help='verify structure, length and every type-2 CRC')
    pv.add_argument('file')
    pv.add_argument('--json', action='store_true')
    pv.set_defaults(fn=cmd_verify)

    pf = sub.add_parser('fix-crc', help='recompute every mismatched type-2 SGDS/SGDD CRC')
    pf.add_argument('file')
    _add_out_args(pf)
    pf.set_defaults(fn=cmd_fix_crc)

    ps = sub.add_parser('set-skill', help='set a skill value (u16)')
    ps.add_argument('file')
    ps.add_argument('skill', help='skill name, or base:NAME / legend:NAME, or index with base:/legend:')
    ps.add_argument('value', type=int)
    ps.add_argument('--legend', action='store_true', help='treat SKILL as a legend skill name')
    _add_out_args(ps)
    ps.set_defaults(fn=cmd_set_skill)

    pitem = sub.add_parser('set-item', help='edit item stats and/or swap the item ID in place')
    pitem.add_argument('file')
    pitem.add_argument('item', help='flat item index, row:slot, or ID substring')
    pitem.add_argument('pairs', nargs='*', metavar='FIELD=VALUE',
                       help='level=, seed=, amount=, durability=, id=')
    pitem.add_argument('--swap-id', help='replacement item ID (must fit the existing record)')
    _add_out_args(pitem)
    pitem.set_defaults(fn=cmd_set_item)

    # GarlicSaves client commands (Phase 2) live in engine.garlic_cli
    pg = sub.add_parser('garlic', help='GarlicSaves client: login|jobs|job|decrypt|encrypt|derive|resign')
    pg.add_argument('garlic_args', nargs=argparse.REMAINDER)
    pg.set_defaults(fn=None)

    # Local desktop app (web UI + PS5 / PC flows)
    pa = sub.add_parser('app', help='start the Pilgrim Garage app (local web UI)')
    pa.add_argument('app_args', nargs=argparse.REMAINDER)
    pa.set_defaults(fn=None)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == 'garlic':
        try:
            from . import garlic_cli
        except ImportError as e:  # pragma: no cover
            print('GarlicSaves CLI unavailable: %s' % e, file=sys.stderr)
            return 2
        return garlic_cli.main(args.garlic_args or ['--help'])
    if args.command == 'app':
        from . import dl2app
        return dl2app.main(args.app_args or [])
    try:
        return args.fn(args)
    except ItemIdTooLongError as e:
        print('error: %s' % e, file=sys.stderr)
        return EXIT_SAVE
    except DL2Error as e:
        print('error (%s): %s' % (type(e).__name__, e), file=sys.stderr)
        return EXIT_SAVE
    except OSError as e:
        print('error: %s' % e, file=sys.stderr)
        return EXIT_SAVE
    except KeyboardInterrupt:
        return 130


if __name__ == '__main__':
    sys.exit(main())
