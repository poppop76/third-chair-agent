# -*- coding: utf-8 -*-
"""终端 UI（像素动效）。

**这一层是可以整个撕掉的。**

它满足三个条件，所以剥离很轻：

1. **引擎不认识它。**
   `src/tc/` 下除了 `cli.py` 之外**没有任何模块 import 这个包**。
   引擎只发**通用事件**（`{"kind": "tool", "name": ...}`），
   翻译成什么长相是这边的事。

2. **它也不认识引擎。**
   这个包只依赖标准库（threading / time / sys），
   不知道什么是记忆、什么是模型、什么是编排。

3. **关掉就是零。**
   `enabled=False`、不是 TTY、或不支持 ANSI 时，
   所有方法都是空操作，**一个字符都不输出**。

### 怎么把它剥离掉

    1. 删掉整个目录：src/tc/ui/
    2. 删掉 cli.py 里的三处引用：
         - `from .ui import PixelUI`
         - `self.ui = PixelUI(...)`
         - `self.ui.start()` / `self.ui.stop()` / `on_event=self.ui.handle_event`
    3. 删掉 config.py 里的 UiCfg（可选，不删也不影响）

引擎那侧的 `on_event` 钩子可以留着——
它不传就是一次都不会调用，零开销；
也可以一并删（3 处调用 + 1 个参数）。

    **不需要改引擎的任何一行逻辑。**
"""

from __future__ import annotations

from .console import can_animate, enable_vt, is_tty
from .pixel import PixelUI
from .sprites import PHASES, frame_for, ramp_char, sweep_line

__all__ = ["PixelUI", "PHASES", "can_animate", "enable_vt", "frame_for",
           "is_tty", "ramp_char", "sweep_line"]
