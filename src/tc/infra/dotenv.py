# -*- coding: utf-8 -*-
"""读取 .env（仅本机、未纳入版本库）。

密钥只从环境变量或 .env 读，绝不写进 config.toml ——
配置文件很容易被提交进版本库，而密钥一旦进了 Git 历史就很难真正删除。
"""

from __future__ import annotations

import os
from pathlib import Path


def load_env(path: Path | None = None, *, override: bool = False) -> dict[str, str]:
    """读取 .env，返回解析出的键值；同时设置到 os.environ（已存在则不覆盖）。"""
    p = Path(path) if path else (Path.cwd() / ".env")
    loaded: dict[str, str] = {}
    if not p.exists():
        return loaded
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        loaded[k] = v
        if override or k not in os.environ:
            os.environ[k] = v
    return loaded
