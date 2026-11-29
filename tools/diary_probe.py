# -*- coding: utf-8 -*-
"""日记流程的真实模型验证（MiniMax）。

走一遍用户真正会走的路：
    说一件事 -> AI 说值得记 -> 弹卡片 -> 改内容 / 改层 -> 确认 -> 进日记
然后回头验证：
    1. 日记里看得到；
    2. **同一次检索**能命中（不多一个检索步骤）；
    3. 共享层边界由用户点头决定。
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tc.app import App
from tc.config import load_config


def make_app(tag: str) -> App:
    tmp = ROOT / ".tmp_tests" / f"diary_{tag}"
    shutil.rmtree(tmp, ignore_errors=True)
    (tmp / "state").mkdir(parents=True)
    kb = ROOT / "state" / "keyring.bin"
    if kb.exists():
        shutil.copy2(kb, tmp / "state" / "keyring.bin")
    shutil.copy2(ROOT / "config.toml", tmp / "config.toml")
    cfg = load_config(tmp)
    cfg.embedder.model_path = str(ROOT / "models" / "embedder")
    cfg.budget.daily_remote_calls = 500
    cfg.budget.monthly_usd = 100.0
    app = App(cfg, use_mock=False)
    app.startup()
    return app


def show_card(pending) -> None:
    for i, p in enumerate(pending, 1):
        print(f"┌ 日记卡片 {i} ──────────────────────────")
        print(f"│ 事件  {p.text}")
        if getattr(p, "detail", ""):
            print(f"│ 描述  {p.detail}")
        print(f"│ 类型  {getattr(p, 'fact_type', '')}")
        layer = getattr(p, "shared", None)
        print(f"│ 层    {'双方都知道' if layer else '只有自己知道'}")
        print("└──────────────────────────────────────")


def main() -> int:
    out = {}
    app = make_app("probe")
    try:
        r = app.chair.chat("下周三我要去出差三天，住公司附近那个酒店。",
                           user="A", mode="chat")
        out["reply"] = r.text
        out["pending"] = [{"text": p.text, "detail": getattr(p, "detail", ""),
                           "type": getattr(p, "fact_type", ""),
                           "shared": getattr(p, "shared", None)}
                          for p in r.pending]
        print("--- 卡片 ---")
        show_card(r.pending)

        if not r.pending:
            out["note"] = "这一轮没有产生待确认的记忆（模型认为不值得记）"
        else:
            # 用户改内容 + 选「双方都知道」
            written = app.chair.confirm(r.pending, confirmed=True,
                                        shared=True,
                                        text="下周三到下周五出差，住公司附近那家酒店")
            out["written"] = [{"text": w.text, "scope": w.scope,
                               "type": w.fact_type,
                               "confirmed": getattr(w, "confirmed", False)}
                              for w in written]
            d = app.chair.memory.diary(user="A")
            out["diary"] = [{"text": i.text, "scope": i.scope,
                             "type": i.fact_type,
                             "confirmed": getattr(i, "confirmed", False)}
                            for i in d]
            # 关键验证：同一次检索能命中吗？
            ctx = app.chair.context(user="A", mode="chat")
            hits = app.chair.storage.search("出差 酒店", ctx)
            out["retrieved"] = [h.text for h in hits]
            print("--- 日记 ---")
            for i in d:
                print(f"  [{i.fact_type}·{i.scope}] {i.text}")
            print("--- 同一次检索命中 ---")
            for h in hits:
                print(f"  {h.scope}: {h.text}")
    except Exception as e:
        out["error"] = f"{type(e).__name__}: {e}"
    finally:
        try:
            app.close()
        except Exception:
            pass

    p = ROOT / "bench" / "results" / "diary_probe.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
