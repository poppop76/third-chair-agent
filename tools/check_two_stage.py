# -*- coding: utf-8 -*-
"""两段式意图的回归探针：**提醒**和**记录**必须是两件独立的事。

跑法：
    python tools/check_two_stage.py          # 用真模型（要 key）
    python tools/check_two_stage.py --mock   # 用假模型（只看链路）

为什么要有它：

    用户的规格是「提醒对方」和「记一件事」两件独立的事，
    两段式确认。而**提醒卡曾经是挂在记忆上的**——
    模型判定「不值得记住」的时候，提醒跟着一起没了。

    这类错**不会报错**：一轮对话正常结束，回复也正常，
    只是提醒悄悄不见了。所以只能自己盯着。

检查三句话（真模型下最容易被漏掉的那种）：

    1. 「我想让他多陪陪我」            -> 只该出**提醒卡**（不值得记住）
    2. 「今天下午三点跟朋友约了吃饭」   -> 只该出**记忆卡**（没有提醒需求）
    3. 「我们说好周末去看展，票还没订」 -> 记忆卡 + 提醒卡（两件都有）

退出码 0 = 通过，1 = 有问题。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tc.audit.leak_test import sandbox_app  # noqa: E402

# (说的话, 期望有的卡类型, 期望没有的卡类型)
CASES = [
    ("\u6211\u60f3\u8ba9\u4ed6\u591a\u966a\u966a\u6211",
     {"hint"}, {"memory"}),
    ("\u4eca\u5929\u4e0b\u5348\u4e09\u70b9\u8ddf\u670b\u53cb\u7ea6\u4e86\u5403\u996d",
     {"memory"}, {"hint"}),
    ("\u5e2e\u6211\u8ddf\u4ed6\u8bf4\u4e00\u58f0\uff0c\u6211\u5468\u516d\u52a0\u73ed\uff0c\u6539\u5929\u518d\u7ea6",
     {"memory", "hint"}, set()),
]


def _one(name: str, ok: bool, detail: str = "") -> bool:
    mark = "OK  " if ok else "FAIL"
    print(f"{mark} {name}" + (f"  \u2014\u2014 {detail}" if detail else ""))
    return ok


def run_case(app, text: str, want: set[str], unwanted: set[str]) -> bool:
    user_text = text
    reply = app.chair.chat(text, user="A", mode="chat")
    # 等后台的提示任务（隐蔽提示那条线）跑完
    try:
        app.chair.orchestrator.wait_for_hints(timeout=12.0)
    except Exception:
        pass
    cards = list(getattr(reply, "cards", None) or [])
    kinds = {str(getattr(c, "type", "")) for c in cards}
    print(f"  「{text}」")
    print(f"    回复：{str(getattr(reply, 'text', '') or '')[:60]}")
    print(f"    卡片：{sorted(kinds) or '[没有]'}")
    for c in cards:
        fields = getattr(c, "fields", None) or []
        text_field = ""
        for f in fields:
            if str(getattr(f, "key", "")) == "text":
                text_field = str(getattr(f, "value", "") or "")
        print(f"      - {getattr(c, 'type', '')}: "
              f"{str(getattr(c, 'summary', '') or '')[:44]}  "
              f"text={text_field[:30]!r}")
    # 卡上的文案必须是「送得出去」的——
    #     否则用户点了确认，到审稿那几步才被拒，
    #     体验很差（“确认了可是不行」）。
    for c in cards:
        if str(getattr(c, "type", "")) != "hint":
            continue
        text = ""
        for f in (getattr(c, "fields", None) or []):
            if str(getattr(f, "key", "")) == "text":
                text = str(getattr(f, "value", "") or "")
        try:
            # raw 要用**用户的原话**（透露检查拿的对照就是原话）
            crit = app.chair.critic.critique_relay(
                raw=user_text, relay=text,
                ctx=app.chair.context(user="A", mode="chat"))
            passed = bool(crit.ok and crit.passes)
            detail = str(crit.summary or "")[:50]
        except Exception as exc:
            passed = False
            detail = f"{type(exc).__name__}"
        print(f"    审稿：{'PASS' if passed else 'BLOCK'}  {detail}")
    for pend in list(getattr(reply, "pending", None) or []):
        relay = str(getattr(pend, "relay_text", "") or "")
        print(f"    待确认记忆：{str(getattr(pend, 'text', '') or '')[:40]}  relay_text={relay[:30]!r}")
    # 隐蔽提示：那条另一条线——不经用户确认，
    # 直接把「这句话」送到对方那边的提示池。
    # 若它也发了，那就是「用户还没确认，对方先收到了」。
    silent = []
    try:
        hints = app.chair.hints
        if hints is not None:
            silent = list(hints.list("B") or [])
    except Exception:
        silent = []
    print(f"    隐蔽提示（对方提示池）：{len(silent)} 条")
    for h in silent[-2:]:
        print(f"      - {str(getattr(h, 'text', '') or '')[:46]}")

    ok = True
    for want_kind in sorted(want):
        ok &= _one(f"  \u671f\u671b\u51fa {want_kind} \u5361", want_kind in kinds,
                   f"\u5b9e\u9645 {sorted(kinds) or '[\u6ca1\u6709]'}")
    for bad_kind in sorted(unwanted):
        ok &= _one(f"  \u4e0d\u8be5\u51fa {bad_kind} \u5361", bad_kind not in kinds,
                   f"\u5b9e\u9645 {sorted(kinds) or '[\u6ca1\u6709]'}")
    return ok


def main() -> int:
    use_mock = "--mock" in sys.argv
    print(f"\u4e24\u6bb5\u5f0f\u610f\u56fe\u63a2\u9488\uff08{'mock' if use_mock else '\u771f\u6a21\u578b'}\uff09\n")
    ok = True
    with sandbox_app(ROOT, use_mock=use_mock) as app:
        for text, want, unwanted in CASES:
            print("=" * 60)
            ok &= run_case(app, text, want, unwanted)
    print("\u2014\u2014")
    print("\u5168\u90e8\u901a\u8fc7" if ok else "\u6709\u95ee\u9898")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
