# -*- coding: utf-8 -*-
"""交叉评判实验：固定一个裁判，评判两个模型的原始草稿。

要回答的问题：取消生成侧思考会不会降质？

已有的对照有混淆：
    M2.7-highspeed 的稿子由 M2.7 审，M3 的稿子由 M3 审。
    如果 M3 是个「对自己宽容」的裁判，M3 的 0% 拦下率就不能说明它的稿子更好。

所以这里固定裁判（M3），只换被评的生成模型：
    同一组 20 句话 → 两个模型各生成一份草稿（不过审稿）→ 同一个裁判评两份

裁判换了，生成模型也换了，剩下的差异才是生成侧的差异。
"""

from __future__ import annotations

import json
import pathlib
import sys
import time
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tc.agent.critic import Critic                      # noqa: E402
from tc.app import App                                 # noqa: E402
from tc.config import load_config                      # noqa: E402
from tc.mediation.translate import (                   # noqa: E402
    TRANSLATE_SCHEMA, TRANSLATE_SYSTEM,
)

JUDGE_MODEL = "MiniMax-M3"
# 小预算 = 模拟「审稿方不思考」。
# 推理模型在 1200 token 内只能思考很短，看它还能不能抓到同样的问题。
SMALL_REVIEW_TOKENS = 1200
GEN_MODELS = ["MiniMax-M2.7-highspeed", "MiniMax-M3"]


def main():
    import tomllib
    with open(ROOT / "bench" / "eval_set.toml", "rb") as f:
        groups = tomllib.load(f).get("group") or []

    app = App(load_config(ROOT), use_mock=False)
    judge = Critic(app.client)
    critic = app.remote

    # 固定裁判：把 app.remote 换成 JUDGE_MODEL
    from tc.llm.providers.base import OpenAICompatibleTarget
    from tc.infra.keyring import resolve_key
    key = resolve_key(ROOT, "minimax", "TC_MINIMAX_API_KEY")
    judge_target = OpenAICompatibleTarget(
        "https://api.minimaxi.com/v1", JUDGE_MODEL, key,
        supports_json_schema=False, timeout_s=90, max_output_tokens=2000)
    judge.client.remote = judge_target

    results = {m: {"drafts": [], "issues": [], "issues_small": [],
                   "thinking": [], "ms": []} for m in GEN_MODELS}

    for gi, g in enumerate(groups):
        a, b = g.get("a", ""), g.get("b", "")
        for m in GEN_MODELS:
            target = OpenAICompatibleTarget(
                "https://api.minimaxi.com/v1", m, key,
                supports_json_schema=False, timeout_s=90, max_output_tokens=2000)
            t0 = time.perf_counter()
            res = target.chat(
                [{"role": "system", "content": TRANSLATE_SYSTEM},
                 {"role": "user", "content": f"A 说：{a}\nB 说：{b}"}],
                tools=[{"type": "function", "function": {
                    "name": "submit", "description": "提交四行",
                    "parameters": TRANSLATE_SCHEMA}}],
                tool_choice={"type": "function", "function": {"name": "submit"}},
                temperature=0.2, max_tokens=2000)
            dt = (time.perf_counter() - t0) * 1000
            u = res.get("usage", {})
            calls = res.get("tool_calls") or []
            payload = None
            if calls:
                try:
                    payload = json.loads(calls[0]["arguments"])
                except Exception:
                    payload = None
            rt = (u.get("completion_tokens_details") or {}).get("reasoning_tokens", 0)
            results[m]["ms"].append(dt)
            results[m]["thinking"].append(rt)
            results[m]["drafts"].append(payload)
            if gi % 5 == 0:
                print(f"  [{gi+1}/20] {m} {dt:.0f}ms think={rt}", flush=True)

        print(f"  ({gi+1}/20) 已生成两份草稿", flush=True)

    # ---- 固定裁判评判，同一份草稿评两遍（不同思考预算）----
    #
    # 第二遍用**小预算**：模拟「换成不思考的模型做审稿」。
    # 如果小预算的审稿能抓到同样多的问题，
    # 那么换非推理供应商是安全的——因为质量靠的是「审稿这一层存在」，
    # 不是「审稿时想了多少」。
    print("\n用", JUDGE_MODEL, "评判全部草稿（两个思考预算）...", flush=True)
    for m in GEN_MODELS:
        for gi, (g, payload) in enumerate(zip(groups, results[m]["drafts"])):
            if not payload:
                results[m]["issues"].append(("无草稿", "blocking", ""))
                results[m]["issues_small"].append(("无草稿", "blocking", ""))
                continue
            for key, mt in (("issues", None), ("issues_small", SMALL_REVIEW_TOKENS)):
                c, _ = judge.review_and_fix(
                    src_a=g.get("a", ""), src_b=g.get("b", ""), payload=payload,
                    max_tokens=mt)
                kinds = [(i.get("kind", ""), i.get("severity", "minor")) for i in c.issues]
                blocking = [k for k, sev in kinds if sev == "blocking"]
                results[m][key].append(
                    (c.summary or "", "blocking" if blocking else "minor",
                     ";".join(k for k, _ in kinds)))
                if key == "issues" and gi % 10 == 0:
                    print(f"  {m} 第{gi+1}组: "
                          f"{'有问题' if blocking else '通过'} {c.summary[:40]}",
                          flush=True)

    # ---- 汇总 ----
    print("\n" + "=" * 72)
    print(f"交叉评判：裁判固定为 {JUDGE_MODEL}")
    print("=" * 72)
    print(f"{'生成模型':<24}{'大预算审稿':>14}{'小预算审稿':>14}"
          f"{'平均思考tok':>13}{'平均生成ms':>13}")
    for m in GEN_MODELS:
        r = results[m]
        bad = sum(1 for _, sev, _ in r["issues"] if sev == "blocking")
        bad_s = sum(1 for _, sev, _ in r["issues_small"] if sev == "blocking")
        th = sum(r["thinking"]) / max(len(r["thinking"]), 1)
        ms = sum(r["ms"]) / max(len(r["ms"]), 1)
        print(f"{m:<24}{bad}/{len(r['issues']):>2} ({bad/max(len(r['issues']),1):>4.0%})"
              f"{bad_s}/{len(r['issues_small']):>2} ({bad_s/max(len(r['issues_small']),1):>4.0%})"
              f"{th:>13.0f}{ms:>13.0f}")

    out = ROOT / "bench" / "results" / "cross_judge.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "judge": JUDGE_MODEL,
        "small_review_tokens": SMALL_REVIEW_TOKENS,
        "generators": {m: {"issues": results[m]["issues"],
                           "issues_small": results[m]["issues_small"],
                           "thinking": results[m]["thinking"],
                           "ms": results[m]["ms"]} for m in GEN_MODELS},
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n明细 -> {out}")


if __name__ == "__main__":
    main()
