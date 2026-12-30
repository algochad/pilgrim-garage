#!/usr/bin/env python3
"""Pilgrim Garage entry point (source and PyInstaller builds).

In a packaged build this executable also runs the vendored PS5 transfer tools:
    PilgrimGarage --mod poc.dt_pair -        (same interface as `python -m poc.dt_pair -`)
The app engine spawns itself this way when frozen (sys.executable is this binary).
"""
import os
import runpy
import sys


def _base():
    return os.environ.get('_MEIPASS') or getattr(sys, '_MEIPASS', None) or os.path.dirname(os.path.abspath(__file__))


def _mod_dispatch(argv):
    # argv[1] == '--mod', argv[2] == module name, rest are the module's arguments
    if len(argv) >= 3 and argv[1] == '--mod':
        mod = argv[2]
        sys.argv = [mod] + argv[3:]
        base = _base()
        for p in (os.path.join(base, 'vendor'), os.path.join(base, 'engine'), base):
            if os.path.isdir(p) and p not in sys.path:
                sys.path.insert(0, p)
        runpy.run_module(mod, run_name='__main__', alter_sys=True)
        return 0
    return None


if __name__ == '__main__':
    rc = _mod_dispatch(sys.argv)
    if rc is not None:
        sys.exit(rc)
    from engine.dl2app import main
    sys.exit(main())
