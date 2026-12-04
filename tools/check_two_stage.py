# -*- coding: utf-8 -*-
"""两段式意图的回归探针：**提醒（暗示型）**与**显示提醒**是两类，不许混。

跑法：
    python tools/check_two_stage.py          # 用真模型（要 key）
    python tools/check_two_stage.py --mock   # 用假模型（只看链路）

## 两类的区别（这是产品定义，不是实现细节）

    提醒（暗示型）
        她**没有明说**要传什么，话里有个需要；或者你们正在吵、
        她需要对方那边软一点。
        -> AI 识别出这个需要，润色成**你们之间现在是什么样**的一句，
           送到对方的提醒池，让对方自己想到那一层。
        -> **不指明是谁说的、不施压、不评判、不写结论。**

    显示提醒
        她**明说**要你转达一件具体的事（「帮我跟他说一声」）。
        -> 直接把**那件事**说出来：日期、地点、要做的事，可以直说事实。

    记录（第三件事，跟上面两类都无关）
        值不值得记住 -> 记忆卡。

## 三句话覆盖三种组合

    1. 「我想让他多陪陪我」              -> 暗示型（她没说，AI 识别出来的）
    2. 「帮我跟他说一声，我周六加班，改天再约」 -> 显示提醒（她明说了）
    3. 「今天下午三点跟朋友约了吃饭」      -> 纯记录（没有提醒需求）

退出码 0 = 通过，1 = 有问题。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tc.audit.leak_test import sandbox_app  # noqa: E402

# (类别, 说的话, 期望有的卡类型, 期望没有的卡类型)
CASES = [
    ("\u6697\u793a\u578b\uff08\u5979\u6ca1\u8bf4\uff0cAI \u8bc6\u522b\u51fa\u6765\u7684\uff09",
     "\u6211\u60f3\u8ba9\u4ed6\u591a\u966a\u966a\u6211",
     {"hint"}, {"memory"}, "让 TA 知道一点"),
    ("\u663e\u793a\u63d0\u9192\uff08\u5979\u660e\u8bf4\u4e86\uff09",
     "\u5e2e\u6211\u8ddf\u4ed6\u8bf4\u4e00\u58f0\uff0c\u6211\u5468\u516d\u52a0\u73ed\uff0c\u6539\u5929\u518d\u7ea6",
     {"hint"}, set(), "给 TA 捎一句"),
    ("\u7eaf\u8bb0\u5f55\uff08\u6ca1\u6709\u63d0\u9192\u9700\u6c42\uff09",
     "\u4eca\u5929\u4e0b\u5348\u4e09\u70b9\u8ddf\u670b\u53cb\u7ea6\u4e86\u5403\u996d",
     {"memory"}, {"hint"}, ""),
]


def _one(name: str, ok: bool, detail: str = "") -> bool:
    mark = "OK  " if ok else "FAIL"
    print(f"{mark} {name}" + (f"  \u2014\u2014 {detail}" if detail else ""))
    return ok


def run_case(app, text: str, want: set[str], unwanted: set[str],
             want_title: str = "") -> bool:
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
              f"{str(getattr(c, 'summary', '') or '')[:40]}  "
              f"title={str(getattr(c, 'title', '') or '')!r}  "
              f"text={text_field[:26]!r}")
    # 卡上的文案必须是「送得出去」的——
    #     否则用户点了确认，到审稿那几步才被拒，
    #     体验很差（「确认了可是不行」）。
    for c in cards:
        if str(getattr(c, "type", "")) != "hint":
            continue
        t = ""
        for f in (getattr(c, "fields", None) or []):
            if str(getattr(f, "key", "")) == "text":
                t = str(getattr(f, "value", "") or "")
        try:
            crit = app.chair.critic.critique_relay(
                raw=user_text, relay=t,
                ctx=app.chair.context(user="A", mode="chat"))
            passed = bool(crit.ok and crit.passes)
            detail = str(crit.summary or "")[:50]
        except Exception as exc:
            passed = False
            detail = f"{type(exc).__name__}"
        print(f"    审稿：{'PASS' if passed else 'BLOCK'}  {detail}")
    for pend in list(getattr(reply, "pending", None) or []):
        relay = str(getattr(pend, "relay_text", "") or "")
        print(f"    待确认记忆："
              f"{str(getattr(pend, 'text', '') or '')[:40]}  relay_text={relay[:30]!r}")
    # 隐蔽提示：那条另一条线——不经用户确认，
    # 直接把「这句话」送到对方那边的提示池。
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
    if want_title:
        titles = [str(getattr(c, "title", "") or "")
                  for c in cards if str(getattr(c, "type", "")) == "hint"]
        ok &= _one("  卡的标题要对应类别",
                   titles == [want_title],
                   f"实际 {titles}")
    for want_kind in sorted(want):
        ok &= _one(f"  期望出 {want_kind} 卡", want_kind in kinds,
                   f"实际 {sorted(kinds) or '[没有]'}")
    for bad_kind in sorted(unwanted):
        ok &= _one(f"  不该出 {bad_kind} 卡", bad_kind not in kinds,
                   f"实际 {sorted(kinds) or '[没有]'}")
    return ok


def main() -> int:
    use_mock = "--mock" in sys.argv
    print(f"\u4e24\u6bb5\u5f0f\u610f\u56fe\u63a2\u9488\uff08{'mock' if use_mock else '\u771f\u6a21\u578b'}\uff09\n")
    ok = True
    with sandbox_app(ROOT, use_mock=use_mock) as app:
        for label, text, want, unwanted, want_title in CASES:
            print("=" * 66)
            print(f"\u3010{label}\u3011")
            ok &= run_case(app, text, want, unwanted, want_title)
    print("\u2014\u2014")
    print("\u5168\u90e8\u901a\u8fc7" if ok else "\u6709\u95ee\u9898")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
