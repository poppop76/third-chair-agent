# -*- coding: utf-8 -*-
"""终端动效预览：直接看横扫的样子。

    python tools/ui_preview.py
"""
import pathlib
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "src"))

from tc.ui.console import CLEAR_LINE
from tc.ui.sprites import frame_for

PHASES = ["think", "search", "episode", "impression", "write"]


def main() -> int:
    for phase in PHASES:
        sys.stdout.write(f"\n[{phase}]\n")
        for i in range(10):
            sys.stdout.write(CLEAR_LINE + frame_for(phase, i, color=True))
            sys.stdout.flush()
            time.sleep(0.06)
        sys.stdout.write(CLEAR_LINE + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
