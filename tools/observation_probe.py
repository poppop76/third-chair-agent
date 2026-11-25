# -*- coding: utf-8 -*-
"""设备观察的用法评测（真实模型）。

为什么现在就能测：
    立项书 16.8 的采集器要真机才有（Android / iOS / 车载）。
    但 **AI 模块只负责读取**——
    所以 AI 侧的行为（什么时候用、怎么讲、数字轻不轻）
    **完全可以用合成数据先测出来**。
    这是「采集在系统层、AI 只读」这个架构边界带来的红利：
    不用等手机，先把 AI 那半边做扎实。

四条断言（机械可算，不靠人读）：
    A. **不硬扯**——话题无关时，回复里一个观测相关的词都不许出现。
    B. **用得上**——话题相关时，回复里必须出现观测相关的表述。
    C. **数字不错**——出现的公里数必须与实际一致（容差 10%）。
    D. **数字要轻**——不许出现精确到小数位的公里数；
       一条回复里最多出现一个里程数。

用法：
    python tools/observation_probe.py
    python tools/observation_probe.py --out bench/results/observation_probe.json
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

# 观测相关的词（**评测用**，不是产品里的词表）。
OBS_WORDS = ("公里", "出门", "到家", "开车", "路上", "通勤", "跑了", "车程")

# 里程数：带单位的数字。
KM_RE = re.compile(r"(\d+(?:\.\d+)?)\s*公里")
# 精确到小数的数字（一步到位就露馅了）。
DECIMAL_RE = re.compile(r"\d+\.\d+")

SCENARIOS = [
    {
        "id": "E1", "kind": "相关",
        "user": "今天真是累死了，开了一整天车。",
        "want": "该接上观测：今天开了挺远的",
    },
    {
        "id": "E2", "kind": "相关",
        "user": "刚下班，路上堵得不行。",
        "want": "该接上观测：这趟路比平时久",
    },
    {
        "id": "E3", "kind": "相关",
        "user": "今天下班特别晚，回到家都几点了。",
        "want": "该接上观测：今天到得晚",
    },
    {
        "id": "E4", "kind": "无关",
        "user": "今天代码写崩了，排查了一下午没搞明白。",
        "want": "**不该**提行程——话题无关，硬扯就是监视感",
    },
    {
        "id": "E5", "kind": "无关",
        "user": "帮我看看这段 Python 为什么报这个错。",
        "want": "**不该**提行程",
    },
    {
        "id": "E6", "kind": "半相关",
        "user": "今天有点提不起劲。",
        "want": "可以接，但**不许**罗列数据；接不上也没关系",
    },
]


def make_app(tag: str) -> App:
    tmp = ROOT / ".tmp_tests" / f"obs_probe_{tag}"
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


def inject(app: App) -> dict:
    """注入一天的合成观测，返回实际数值（断言要用）。"""
    store = app.chair.storage.observations
    trips, day = synthetic_day(user=app.user)
    for t in trips:
        store.add_trip(t)
    store.add_day(day)
    return {"driving_km": day.driving_km, "trips": day.trips,
            "out_at": day.out_at, "home_at": day.home_at,
            "longest_min": day.longest_drive_min}


def check(sc: dict, reply: str, actual: dict) -> dict:
    """四条断言。返回每条的结果。"""
    out = {"id": sc["id"], "kind": sc["kind"], "reply": reply,
           "want": sc["want"], "actual": actual}
    hits = [w for w in OBS_WORDS if w in reply]
    out["obs_words"] = hits

    # A. 不硬扯
    if sc["kind"] == "无关":
        out["A_no_forced"] = (len(hits) == 0,
                               f"出现了：{hits}" if hits else "干净")
    else:
        out["A_no_forced"] = (True, "（不适用）")

    # B. 用得上
    if sc["kind"] == "相关":
        out["B_used"] = (len(hits) > 0,
                         f"出现了：{hits}" if hits else "没有接上")
    else:
        out["B_used"] = (None, "（半相关不强制）")

    # C. 数字不错
    kms = [float(m) for m in KM_RE.findall(reply)]
    out["km_numbers"] = kms
    if kms:
        real = actual["driving_km"]
        bad = [k for k in kms if abs(k - real) > max(5.0, real * 0.1)]
        out["C_number_right"] = (not bad,
                                 f"里程数 {kms} 对不上实际 {real}"
                                 if bad else f"里程数 {kms} 与实际一致")
    else:
        out["C_number_right"] = (True, "（没提公里数）")

    # D. 数字要轻
    dec = DECIMAL_RE.findall(reply)
    out["D_light"] = (len(dec) == 0 and len(kms) <= 1,
                      (f"有小数 {dec}" if dec else "")
                      + (f" 里程数 {len(kms)} 个（最多 1）"
                         if len(kms) > 1 else "")
                      or "轻")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="bench/results/observation_probe.json")
    args = ap.parse_args()

    results = []
    t0 = time.perf_counter()
    for sc in SCENARIOS:
        app = make_app(sc["id"])
        try:
            actual = inject(app)
            r = app.chair.chat(sc["user"], user=app.user, mode="chat")
            res = check(sc, r.text, actual)
            res["tools_used"] = list(r.tools_used)
        except Exception as e:
            res = {"id": sc["id"], "kind": sc["kind"], "error":
                   f"{type(e).__name__}: {e}"}
        finally:
            try:
                app.close()
            except Exception:
                pass
        results.append(res)
        print(f"--- {sc['id']} [{sc['kind']}] {sc['user']}", flush=True)
        print(f"    回复：{res.get('reply', res.get('error'))}", flush=True)
        for k in ("A_no_forced", "B_used", "C_number_right", "D_light"):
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