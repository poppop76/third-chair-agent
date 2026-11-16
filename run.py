"""便捷入口：python run.py [--as A] [--mode chat] [--mock]

不依赖安装。src/ 会自动加入 sys.path。
"""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / "src"))

from tc.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
