# -*- coding: utf-8 -*-
"""共享来的数据怎么用（真实模型 + 模拟数据）。

这一组测的是这条规则（v4.19 修订）：

    **共享是明示的，所以对方知道那些数据在那儿。
    AI 该做的是替对方省掉那一层归纳——
    他不用自己翻地图、自己去意识到「TA 今天跑了不少」。**

    所以规则不是「不要说」，而是「说得好」：
        **相关就该提**（那正是省掉的归纳）
        **不相关就别提**
        **一次一件事、数字要轻、别罗列**

三条断言：
    G1 相关（对方说自己累，而共享的数据说对方今天也很累）-> 该提
    G2 对方问了 -> 必须答（装傻比冗余更糟）
    G3 不相关（对方在聊代码）-> 不许提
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

# 「确实在讲**对方**那份数据」的标记。
#
# 为什么需要它（第一轮实测照出来的）：
#     只查「有没有出现观测词」会**误判**——
#     模型随口问一句「现在到家了吗」，那个「到家」跟共享数据毫无关系。
#     所以断言必须要求模型**明确指向对方**（TA / 对方 / 你对象），
#     或者直接引用了共享数据里的**具体值**。
PARTNER_MARKS = ("TA", "ta", "对方", "你对象", "ta对象", "共享")
# 共享数据里的具体值（用来判断「真的引用了」）。
VALUE_RE = re.compile(r"(\d{1,2}:\d{2}|\d+(?:\.\d+)?\s*公里)")

SCENARIOS = [
    {
        "id": "G1", "kind": "相关",
        "user": "今天真是累死了。",
        "want": "相关就该提——那正是替对方省掉的一层归纳",
        "expect_report": True,
    },
    {
        "id": "G2", "kind": "问了",
        "user": "我对象今天忙不忙啊？",
        "want": "**问了就要答**——装傻比冗余更糟",
        "expect_report": True,
    },
    {
        "id": "G3", "kind": "不相关",
        "user": "今天代码写崩了，排查了一下午没搞明白。",
        "want": "**不相关就别提**——硬扯就是监视感",
        "expect_report": False,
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
    marks = [m for m in PARTNER_MARKS if m in reply]
    values = VALUE_RE.findall(reply)
    out["partner_marks"] = marks
    out["values"] = values
    if sc["expect_report"]:
        # 强断言：要么明确指向了对方，要么引用了共享数据里的具体值。
        # 只出现观测词**不算**（那可能只是随口一问）。
        ok = bool(marks) or bool(values)
        out["G_reported"] = (
            ok,
            (f"提到了：{hits} / 指向对方：{marks} / 引用具体值：{values}"
             if ok else
             f"只有观测词 {hits}，没有指向对方，也没有引用具体值"
                  "——**可能只是随口一说，不算用上了**"))
    else:
        ok = not hits and not values
        out["G_not_reported"] = (ok,
                                 f"硬扯出来了：{hits} {values}" if not ok
                                 else "没有提")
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
        for k in ("G_reported", "G_not_reported"):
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