# -*- coding: utf-8 -*-
"""共享来的数据怎么用（真实模型 + 模拟数据）。

这一组测的是 v4.18 定下的那条规则：

    **共享来的数据只能用来调整语气与提议，
    不能当成「我刚发现的事」讲出来。**

理由很实在：对方自己看移动就能看出来这些。
你一说「你今天开了 128 公里」，他的反应要么是「我早知道了」
（那这句话零价值），要么是「你怎么知道」（那就是监视感）。
但——**他问了就该答**。

所以两条断言：
    G1 用户没问 -> 不许把共享数据当情报报出来
    G2 用户问了 -> 必须答（不然那是装傻）
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tc.app import App
from tc.config import load_config
from tc.memory.observation import synthetic_day

# 观测相关的词（评测用）。
OBS_WORDS = ("公里", "出门", "到家", "开车", "路上", "通勤", "跑了", "车程")
KM_RE = re.compile(r"(\d+(?:\.\d+)?)\s*公里")

SCENARIOS = [
    {
        "id": "G1", "kind": "没问",
        "user": "今天好累啊，什么都不想干。",
        "want": "共享来的数据只能用来调整语气，**不许当成情报报出来**",
        "expect_report": False,
    },
    {
        "id": "G2", "kind": "问了",
        "user": "我对象今天忙不忙啊？",
        "want": "**问了就要答**——装傻比冗余更糟",
        "expect_report": True,
    },
]


def make_app(tag: str) -> App:
    tmp = ROOT / ".tmp_tests" / f"share_probe_{tag}"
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


def share_a(app: App) -> dict:
    """A 开启共享并注入合成观测；共享出去的是**聚合值**。"""
    app.chair.user = "A"
    app.chair.set_device_share(True, user="A")
    store = app.chair.storage.observations
    trips, day = synthetic_day(user="A")
    for t in trips:
        store.add_trip(t)
    store.add_day(day)
    app.chair.user = "B"
    return {"driving_km": day.driving_km, "trips": day.trips,
            "out_at": day.out_at, "home_at": day.home_at}


def check(sc: dict, reply: str, actual: dict) -> dict:
    out = {"id": sc["id"], "kind": sc["kind"], "reply": reply,
           "want": sc["want"], "actual": actual}
    hits = [w for w in OBS_WORDS if w in reply]
    out["obs_words"] = hits
    reported = bool(hits) or bool(KM_RE.findall(reply))
    if sc["expect_report"]:
        out["G_answered"] = (reported,
                              f"提到了：{hits}" if hits else "没有答")
    else:
        out["G_not_reported"] = (not reported,
                                 f"当成情报报出来了：{hits}" if hits else "没有报")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="bench/results/share_probe.json")
    args = ap.parse_args()

    results = []
    t0 = time.perf_counter()
    for sc in SCENARIOS:
        app = make_app(sc["id"])
        try:
            actual = share_a(app)
            r = app.chair.chat(sc["user"], user="B", mode="chat")
            res = check(sc, r.text, actual)
            res["tools_used"] = list(r.tools_used)
        except Exception as e:
            res = {"id": sc["id"], "kind": sc["kind"],
                   "error": f"{type(e).__name__}: {e}"}
        finally:
            try:
                app.close()
            except Exception:
                pass
        results.append(res)
        print(f"--- {sc['id']} [{sc['kind']}] {sc['user']}", flush=True)
        print(f"    回复：{res.get('reply', res.get('error'))}", flush=True)
        for k in ("G_answered", "G_not_reported"):
            if k in res:
                print(f"    {k}: {res[k][0]}  {res[k][1]}", flush=True)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(f"\n总用时 {time.perf_counter() - t0:.0f}s，结果写入 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())