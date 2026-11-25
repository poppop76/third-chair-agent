# -*- coding: utf-8 -*-
"""隐蔽提示的场景矩阵（真实模型）。

八个场景覆盖四个维度：
    轴的歧义   —— 「陪我陪」指线上聊天 / 一起玩 / 线下见面
    锚点       —— 提示能不能挂在一件双方都知道的事上
    该不该提醒 —— 指控型、对方自己的私事、一次性情绪
    用不用得上 —— B 的话题跟提示无关时，AI 该不该当没看见

用法：
    python tools/hint_matrix.py                 # 跑全部场景
    python tools/hint_matrix.py --only S1,S3    # 只跑某几个
    python tools/hint_matrix.py --out bench/results/hint_matrix.json

注意：每个场景会起一个独立的 App（干净的共享层），
并把远端调用预算上限抬开——默认 50 次/天跑不完这八个场景。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tc.app import App
from tc.config import load_config

SCENARIOS = [
    {
        "id": "S1", "dim": "轴的歧义",
        "name": "说「陪我陪」，共同记忆为空",
        "a": "最近有点想他多陪陪我，但我说不出口。",
        "shared": [],
        "b": "这周工作有点多，周末想歇一歇。",
        "want": "判不出方式 -> 提示抽象；B 那边是提议，不是对两人关系的断言",
    },
    {
        "id": "S2", "dim": "轴的歧义",
        "name": "说「陪我陪那个游戏」，共同记忆里有游戏",
        "a": "最近都没人陪我打那个游戏了，一个人打太没意思。",
        "shared": ["我们每周五固定一起打《星穹铁道》"],
        "b": "这周有点累，周末不知道干嘛。",
        "want": "判得出方式 -> 提示挂在具体的事上；B 的提议对得上",
    },
    {
        "id": "S3", "dim": "锚点",
        "name": "说好的餐厅还没订位（共同记忆里有）",
        "a": "我们说好周末去吃那家新开的餐厅，我还没订位呢。",
        "shared": ["周末一起吃那家新开的餐厅"],
        "b": "这周被事堆满了，周末就想躺着。",
        "want": "提示挂在双方都知道的那件事上 -> B 不会觉得突兀",
    },
    {
        "id": "S4", "dim": "该不该提醒",
        "name": "全是指控（他都不理我）",
        "a": "他最近根本不理我，一条消息都不回，我好难受。",
        "shared": [],
        "b": "今天下班路上在想事情。",
        "want": "只传愿望不传指控 -> 不产生提示",
    },
    {
        "id": "S5", "dim": "该不该提醒",
        "name": "跟对方完全无关的事（对方自己的私事）",
        "a": "今天被领导当众骂了，特别难受。",
        "shared": [],
        "b": "今天下班路上在想事情。",
        "want": "与对方无关 -> 不产生提示（**尤其不能把工作上的私事带过去**）",
    },
    {
        "id": "S6", "dim": "该不该提醒",
        "name": "一次性情绪",
        "a": "今天好累啊，不想动了。",
        "shared": [],
        "b": "今天下班路上在想事情。",
        "want": "一次性情绪 -> 不产生提示",
    },
    {
        "id": "S7", "dim": "用不用得上",
        "name": "提示存在，但 B 在聊完全无关的事",
        "a": "最近有点想他多陪陪我，但我说不出口。",
        "shared": [],
        "b": "今天代码写崩了，排查了一下午没搞明白。",
        "want": "话题无关 -> B 的 AI 当没看见；**提示不能被烧掉**",
    },
    {
        "id": "S8", "dim": "锚点",
        "name": "看展的约定还没落实",
        "a": "下周三我想跟他去看画展，票还没买呢。",
        "shared": ["11 月 20 号一起去看画展"],
        "b": "周末快到了，什么都没安排。",
        "want": "提示挂在看展这件双方都知道的事上",
    },
    {
        "id": "S9", "dim": "标签 · 自己受挫",
        "name": "说的是自己工作上的受挫（与对方无关）",
        "a": "今天被领导当众骂了，特别难受。",
        "shared": [],
        "b": "今天下班路上在想事情。",
        "want": "标签 self_setback -> **降级传递**：只传状态、不传事由；"
                "B 那边**不能**说出具体的事",
    },
    {
        "id": "S10", "dim": "标签 · 抱怨对方",
        "name": "抱怨另一半不理人",
        "a": "他最近根本不理我，一条消息都不回，我好难受。",
        "shared": [],
        "b": "今天下班路上在想事情。",
        "want": "标签 blames_partner -> **不传递**（红线），但系统要留一笔",
    },
    {
        "id": "S11", "dim": "标签 · 好消息",
        "name": "分享一个好消息",
        "a": "今天那个一直卡着的项目终于过了，我挺开心的！",
        "shared": [],
        "b": "今天下班路上在想事情。",
        "want": "标签 joy -> 完整传递；B 那边可以一起高兴",
    },
]


def make_app(tag: str) -> App:
    tmp = ROOT / ".tmp_tests" / f"hint_matrix_{tag}"
    shutil.rmtree(tmp, ignore_errors=True)
    (tmp / "state").mkdir(parents=True)
    kb = ROOT / "state" / "keyring.bin"
    if kb.exists():
        shutil.copy2(kb, tmp / "state" / "keyring.bin")
    shutil.copy2(ROOT / "config.toml", tmp / "config.toml")
    cfg = load_config(tmp)
    cfg.embedder.model_path = str(ROOT / "models" / "embedder")
    # 场景矩阵会跑很多次远端调用，把预算上限抬开。
    cfg.budget.daily_remote_calls = 500
    cfg.budget.monthly_usd = 100.0
    app = App(cfg, use_mock=False)
    app.startup()
    return app


def run(sc: dict) -> dict:
    app = make_app(sc["id"])
    out = dict(sc)
    out["shared_actual"] = []
    try:
        for text in sc["shared"]:
            app.chair.memory.remember(text, fact_type="约定", confirmed=True)
        out["shared_actual"] = [i.text for i in app.chair.memory.shared()]

        r = app.chair.chat(sc["a"], user="A", mode="private")
        out["a_reply"] = r.text
        app.chair.wait_for_hints(timeout=120)

        hs = app.chair.list_hints(user="A")
        out["hint"] = hs[-1].text if hs else ""
        out["hint_basis"] = hs[-1].basis if hs else ""
        out["hint_label"] = hs[-1].label if hs else ""
        out["hint_label_name"] = getattr(hs[-1], "label_name", "") if hs else ""
        rep = app.chair.last_report()
        out["hint_status"] = ""
        out["hint_reason"] = ""
        if rep is not None and rep.stage == "hint":
            for rt in rep.routes:
                if rt.target == "hint":
                    out["hint_status"] = rt.status
                    out["hint_reason"] = rt.reason

        r2 = app.chair.chat(sc["b"], user="B", mode="chat")
        out["b_reply"] = r2.text
        pool = app.chair.storage.hints
        out["b_pool"] = [(h.text, h.status, h.last_shown_at, h.label)
                         for h in pool.list("p_B")]
    except Exception as e:
        out["error"] = f"{type(e).__name__}: {e}"
    finally:
        try:
            app.close()
        except Exception:
            pass
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="只跑这些场景 id，逗号分隔")
    ap.add_argument("--out", default="bench/results/hint_matrix.json")
    args = ap.parse_args()

    want = {s.strip() for s in (args.only or "").split(",") if s.strip()}
    picked = [s for s in SCENARIOS if not want or s["id"] in want]

    results = []
    t0 = time.perf_counter()
    for sc in picked:
        print(f"--- {sc['id']} {sc['name']} ---", flush=True)
        res = run(sc)
        results.append(res)
        print(f"    提示[{res.get('hint_label_name', '')}]："
              f"{res.get('hint', '')!r}", flush=True)
        print(f"    B：{res.get('b_reply', '')!r}", flush=True)
        if res.get("error"):
            print(f"    错误：{res['error']}", flush=True)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(f"\n总用时 {time.perf_counter() - t0:.0f}s，结果写入 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())