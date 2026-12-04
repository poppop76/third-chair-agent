# -*- coding: utf-8 -*-
"""数据迁移的回归探针：加密 -> 解密 -> 还原。

跑法：
    python tools/check_backup.py

为什么要有它：
    迁移是这个产品里**唯一会把私密内容整体搬走**的功能，
    而且它一坏，坏得**很安静**——密文解不开、或者解开了写回去一半，
    用户看到的都是「迁移完了」，但内容不对。
    所以要有���键能跑的检查。

检查四件事：
    1. 加密 -> 解密，内容**一字不差**
    2. 口令错 -> 报错（而不是解出半个东西）
    3. 清单被改 -> 报错（AAD 挡住了）
    4. 真的导一次、真的导回去，**条目对得上**

退出码 0 = 通过，1 = 有问题。
"""

from __future__ import annotations

import re
import shutil
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tc.memory.backup import (  # noqa: E402
    MIGRATION_SECTIONS, WrongPassphrase, decrypt_bundle, encrypt_bundle,
)


def _one(name: str, ok: bool, detail: str = "") -> bool:
    mark = "OK  " if ok else "FAIL"
    print(f"{mark} {name}" + (f"  —— {detail}" if detail else ""))
    return ok


def check_crypto() -> bool:
    bundle = {
        "format": "third-chair-memory-export/v1",
        "memories": {"private": [{"id": "h1", "text": "我在等地铁", "type": "事件"}]},
        "user": "A",
    }
    pkg = encrypt_bundle(bundle, "口令一二三", sections=["memories"])
    ok = True

    back = decrypt_bundle(pkg, "口令一二三")
    ok &= _one("加密 -> 解密，内容一字不差",
               back.get("memories") == bundle.get("memories"))

    try:
        decrypt_bundle(pkg, "错的��令")
        ok &= _one("口令错要报错", False, "居然解出来了")
    except WrongPassphrase:
        ok &= _one("口令错要报错", True)

    tampered = dict(pkg)
    tampered["sections"] = ["memories", "observations"]
    try:
        decrypt_bundle(tampered, "口令一二三")
        ok &= _one("清单被改要报错（AAD 挡住了）", False, "居然解开了")
    except WrongPassphrase:
        ok &= _one("清单被改要报错（AAD 挡住了）", True)

    # 密文被改一个字节 -> 标签验不过
    broken = dict(pkg)
    ct = bytearray(__import__("base64").b64decode(pkg["ciphertext"]))
    ct[0] = (ct[0] + 1) % 256
    broken["ciphertext"] = __import__("base64").b64encode(bytes(ct)).decode()
    try:
        decrypt_bundle(broken, "口令一二三")
        ok &= _one("密文被动过要报错", False, "居然解开了")
    except WrongPassphrase:
        ok &= _one("密文被动过要报错", True)

    return ok


def check_roundtrip() -> bool:
    """真的导一次、真的导回去。

    在**临时根**上做 —— 不能碰用户自己的数据。
    """
    from tc.config import load_config
    from tc.app import App

    # 临时根放在仓库内的 .tmp_tests/（已 gitignore）。
    # 系统临时目录在某些环境里**写不进去**（权限）——踩过。
    base = ROOT / ".tmp_tests"
    base.mkdir(parents=True, exist_ok=True)
    tmp = base / f"backup-{uuid.uuid4().hex[:8]}"
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        # 复制一份配置，模型路径改成绝对的
        cfg_text = (ROOT / "config.toml").read_text(encoding="utf-8")
        model = str(ROOT / "models" / "embedder").replace("\\", "/")
        import re
        cfg_text = re.sub(r'model_path\s*=\s*"[^"]*"',
                          f'model_path = "{model}"', cfg_text)
        (tmp / "config.toml").write_text(cfg_text, encoding="utf-8")

        cfg = load_config(tmp)
        # 用 mock 端点：这个检查跟模型没关系，
        # 但 App 构造时要求有一个端点（插件不读环境变量）。
        app = App(cfg, use_mock=True)
        app.startup()

        # 写一条记忆
        me = app.chair.user
        app.chair.memory.remember("我在等地铁，顺便给她发个消息",
                                  fact_type="事件", user=me)

        pkg = app.chair.export_encrypted(passphrase="口令一二三",
                                         sections=["memories"])
        ok = _one("导出得到密文包",
                  bool(pkg.get("ciphertext")) and bool(pkg.get("salt")))
        if not ok:
            return False

        # 原文**不该**出现在密文里
        blob = str(pkg.get("ciphertext", ""))
        ok &= _one("明文没进密文", "等地铁" not in blob)

        # 导入到**另一个**空根
        tmp2 = base / f"backup2-{uuid.uuid4().hex[:8]}"
        tmp2.mkdir(parents=True, exist_ok=True)
        try:
            (tmp2 / "config.toml").write_text(cfg_text, encoding="utf-8")
            cfg2 = load_config(tmp2)
            app2 = App(cfg2, use_mock=True)
            app2.startup()
            restored = app2.chair.import_encrypted(pkg, passphrase="口令一二三")
            n = int((restored or {}).get("memories", 0) or 0)
            ok &= _one("导回去的条目数对得上", n >= 1, f"restored={restored}")

            texts = [str(getattr(i, "text", "") or "")
                     for i in app2.chair.memory.list(user=app2.chair.user)]
            ok &= _one("导回去的内容在", any("等地铁" in t for t in texts))
        finally:
            shutil.rmtree(tmp2, ignore_errors=True)

        try:
            app2_error = None
            app.chair.import_encrypted(pkg, passphrase="错的")
            ok &= _one("口令错的时候不写半个东西", False, "居然成功了")
        except WrongPassphrase:
            ok &= _one("口令错的时候不写半个东西", True)
        finally:
            _ = app2_error

        return ok
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None) -> int:
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    print("迁移项:", ", ".join(MIGRATION_SECTIONS))
    ok = True
    ok &= check_crypto()
    ok &= check_roundtrip()
    print()
    print("全部通过" if ok else "有问题")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
