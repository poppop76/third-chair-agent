# -*- coding: utf-8 -*-
"""人性化输出实测：多场景 x 多次。

测四件事：
  1. 实际回复原话（给人看）
  2. 首字输出时间（TTFT）
  3. 总长度是否随场景自己变（而不是被规范压平）
  4. 是否存在模板化（跨场景/跨次重复）

跑在临时目录里，播种确定的记忆与观测数据，不污染正式数据。
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import statistics
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, r"E:\PersonalProgram\第三把椅子\src")
sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(r"E:\PersonalProgram\第三把椅子")
REPEATS = 3

SCENES = [
    ("日常闲聊", "chat", "今天做了红烧肉，还挺成功的"),
    ("情绪低落", "chat", "最近有点撑不住了"),
    ("工具需求", "chat", "帮我记一下，下周三晚上七点我们去看展"),
    ("私密倾诉", "private", "我跟TA吵架了，但其实我特别难受"),
    ("昵称查位置", "chat", "看一下宝子的位置"),
    ("深夜回家", "chat", "刚下班，外面好冷"),
    ("记忆回望", "chat", "你还记得我们第一次去看展吗"),
    ("退出信号", "chat", "算了，先不说了"),
]


def md(dt):
    return dt.strftime("%Y-%m-%d")


def setup():
    work = Path(tempfile.mkdtemp(prefix="tc-warm-"))
    shutil.copy2(ROOT / "config.toml", work / "config.toml")
    # 嵌入模型按项目根解析，临时目录里改成绝对路径。
    cfg = (work / "config.toml").read_text(encoding="utf-8")
    cfg = re.sub(r'model_path = "[^"]*"',
                  'model_path = "%s"' % (ROOT / "models" / "embedder").as_posix(), cfg)
    (work / "config.toml").write_text(cfg, encoding="utf-8")
    for d in ("memories", "state", "logs"):
        (work / d).mkdir(parents=True, exist_ok=True)
    return work


def seed(app):
    from tc.memory.observation import synthetic_day
    now = datetime.now(timezone.utc)
    store = app.storage

    # 共享层：双方都知道的事
    store.append("shared", "约定", "下周六一起去看展")
    store.append("shared", "偏好", "她管对方叫宝子")

    # 己方私密层：只有她跟 AI 说过的事
    store.append("p_A", "事件", "上周三加班到十点，钻进车里揉了揉眉心")
    store.append("p_A", "情绪", "他最近老是不回消息")
    store.append("p_A", "偏好", "她管对方叫宝子")

    # 印象层：关于对方的一条可变判断
    try:
        from tc.memory.impression import Evidence
        from datetime import timedelta as _td
        store.impressions.upsert(
            "A", subject="B", key="最近加班多",
            statement="TA 最近加班明显变多了",
            evidence=[Evidence(ref="p_A/a.md#L3", dates=[md(now - _td(days=1))]),
                      Evidence(ref="p_A/b.md#L3", dates=[md(now - _td(days=6))]),
                      Evidence(ref="p_A/c.md#L3", dates=[md(now - _td(days=13))])],
            now=now)
    except Exception as e:
        print("  [seed] 印象层跳过:", type(e).__name__, e)

    # 话题段：一整件事的原文
    try:
        store.episodes.append_turn(
            "p_A", topic="加班",
            user_text="上周三又加班到十点",
            assistant_text="听着就挺累的",
            now=now - timedelta(days=7))
    except Exception as e:
        print("  [seed] 话题段跳过:", type(e).__name__, e)

    # 设备观察：我自己的 + 对方共享给我的
    obs = store.observations
    obs.shared_user = "B"
    obs.shared_fields = {"mileage", "schedule", "stays", "places"}
    today = md(now)
    trips, day = synthetic_day(user="A", date=today, driving_km=86.5,
                               commute_km=24.0, trips=4, out_at="08:20",
                               home_at="21:40", longest_min=47,
                               places=("home", "work"))
    for t in trips:
        obs.add_trip(t)
    obs.set_daily(day)

    btrips, bday = synthetic_day(user="B", date=today, driving_km=112.0,
                                 commute_km=31.0, trips=4, out_at="07:50",
                                 home_at="20:30", longest_min=55,
                                 places=("home", "work"))
    for t in btrips:
        obs.add_trip(t)
    obs.set_daily(bday)

    app.rebuild_index()


def run_one(app, mode, msg):
    from tc.memory.scope import make_context
    ctx = make_context(mode, "A")
    marks = {}
    delta_at = []
    t0 = time.perf_counter()

    def on_event(ev):
        k = ev.get("kind")
        now = time.perf_counter()
        if k and k not in marks:
            marks[k] = now - t0
        if k == "delta" and ev.get("text"):
            delta_at.append((now - t0, str(ev.get("text"))))

    r = app.orchestrator.handle(msg, ctx, on_event=on_event)
    total = time.perf_counter() - t0
    # 首字时间 = 第一段**回复正文**到达的时刻。
    # 引擎的 delta 事件带的是提交参数的分片，所以要挑出正文那几片。
    t_first_reply = None
    for t_ms, chunk in delta_at:
        if any(c in chunk for c in "的了是我你"):
            t_first_reply = t_ms
            break
    if t_first_reply is None and delta_at:
        t_first_reply = delta_at[0][0]
    rep = getattr(r, "report", None)
    return {
        "text": r.text,
        "intent": r.intent,
        "mood": getattr(r.mood, "state", "") if r.mood else "",
        "tools": list(r.tools_used or []),
        "degraded": bool(r.degraded),
        "error": r.error_code or "",
        "status": getattr(rep, "status", "") or "",
        "reason": (getattr(rep, "reason", "") or "")[:80],
        "t_first": round(t_first_reply * 1000) if t_first_reply is not None else None,
        "t_delta0": round(delta_at[0][0] * 1000) if delta_at else None,
        "n_delta": len(delta_at),
        "t_total": round(total * 1000),
        "n_chars": len(r.text or ""),
        "n_sent": len([s for s in re.split(r"[。！？!?\n]", r.text or "") if s.strip()]),
    }


def skeleton(text):
    """把回复抽成句式骨架（去掉具体词，只留长度与标点结构）。"""
    parts = [s.strip() for s in re.split(r"[。！？!?\n]", text or "") if s.strip()]
    return "|".join(f"{len(p)}" for p in parts)


def opener(text):
    t = (text or "").strip()
    return t[:6] if t else ""


def main():
    # 密钥：临时目录没有 DPAPI 保管库，先读进内存放到环境变量。
    if not os.environ.get("TC_REMOTE_API_KEY"):
        from tc.config import load_config
        from tc.infra.keyring import resolve_key
        cfg = load_config(ROOT)
        key = resolve_key(cfg.root, cfg.remote.keyring_service or "remote",
                          cfg.remote.api_key_env)
        if key:
            os.environ["TC_REMOTE_API_KEY"] = key
        else:
            print("!! 没读到远端密钥")
            return 2

    from tc.app import App
    from tc.config import load_config

    work = setup()
    print("临时目录:", work)
    app = App(load_config(work), use_mock=False)
    print("远端模型:", app.remote.name if app.remote else "未启用")
    seed(app)

    rows = []
    try:
        for name, mode, msg in SCENES:
            for i in range(REPEATS):
                d = run_one(app, mode, msg)
                d.update(scene=name, rep=i + 1, msg=msg)
                rows.append(d)
                print(f"[{name} #{i+1}] {d['t_total']}ms ttft={d['t_first']}ms "
                      f"delta0={d['t_delta0']}ms n={d['n_delta']} "
                      f"intent={d['intent']} 工具={d['tools']} "
                      f"deg={d['degraded']} {d['error']}{d['reason']}")
                print("   ", d["text"])
    finally:
        app.close()

    # ---------------- 分析 ----------------
    print("\n" + "=" * 68)
    print("一、长度是否随场景自己变")
    print("=" * 68)
    by = {}
    for r in rows:
        by.setdefault(r["scene"], []).append(r)
    for name, _, _ in SCENES:
        rs = by.get(name, [])
        if not rs:
            continue
        cs = [r["n_chars"] for r in rs]
        ss = [r["n_sent"] for r in rs]
        print(f"  {name:<10} 字数 {min(cs):>3}-{max(cs):<3} 句数 {min(ss)}-{max(ss)}"
              f"  平均 {statistics.mean(cs):.0f} 字")

    print("\n" + "=" * 68)
    print("二、模板化检测")
    print("=" * 68)
    dup_exact = []
    for name, rs in by.items():
        seen = {}
        for r in rs:
            key = r["text"].strip()
            seen.setdefault(key, []).append(r["rep"])
        for k, reps in seen.items():
            if len(reps) > 1:
                dup_exact.append((name, reps, k[:60]))
    print("  同一场景多次完全相同的回复：", len(dup_exact))
    for name, reps, k in dup_exact:
        print(f"    - {name} 第{reps} 次一模一样：{k}")

    skels = {}
    for r in rows:
        skels.setdefault(skeleton(r["text"]), []).append(r["scene"])
    print("  句式骨架（长度序列）分布：")
    for k, v in sorted(skels.items(), key=lambda x: -len(x[1])):
        print(f"    {k:<24} x{len(v):<3} {'/'.join(sorted(set(v)))}")

    opens = {}
    for r in rows:
        opens.setdefault(opener(r["text"]), []).append(r["scene"])
    print("  开头 6 字重复情况：")
    for k, v in sorted(opens.items(), key=lambda x: -len(x[1])):
        if len(v) > 1:
            print(f"    「{k}」 x{len(v)}  {'/'.join(sorted(set(v)))}")

    print("\n" + "=" * 68)
    print("三、首字输出时间")
    print("=" * 68)
    ttfts = [r["t_first"] for r in rows if r["t_first"] is not None]
    totals = [r["t_total"] for r in rows]
    if ttfts:
        ttfts.sort()
        print(f"  TTFT  min {ttfts[0]}ms  中位 {statistics.median(ttfts):.0f}ms"
              f"  max {ttfts[-1]}ms")
    totals.sort()
    print(f"  整轮  min {totals[0]}ms  中位 {statistics.median(totals):.0f}ms"
          f"  max {totals[-1]}ms")

    out = ROOT / "_build" / "warm_test_result.json"
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print("\n明细 ->", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())