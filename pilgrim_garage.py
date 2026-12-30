#!/usr/bin/env python3
"""Pilgrim Garage entry point (source and PyInstaller builds)."""
import sys
from engine.dl2app import main

if __name__ == '__main__':
    sys.exit(main())
