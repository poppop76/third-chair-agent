# -*- coding: utf-8 -*-
"""主动消息的产出检查：草稿 -> 审稿 -> 改写 -> 最终。

这是给「主动消息」这条路径的专项探针。
它存在的理由和 tools/bench_vendor.py 一样：
主动消息每周最多两条，真实场景里很难反复观察到，
所以要有一个能反复跑、能看见中间过程的脚本。

用法：
    python tools/proactive_probe.py
    python tools/proactive_probe.py --fact "10 月 25 日一起去看展" --type 约定
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from tc.config import load_config            # noqa: E402
from tc.infra.keyring import resolve_key     # noqa: E402
from tc.llm.client import Client             # noqa: E402
from tc.llm.providers.base import OpenAICompatibleTarget   # noqa: E402
from tc.proactive.compose import Composer     # noqa: E402
import tc.agent.critic as critic_mod         # noqa: E402

DEFAULT_FACTS = [
    ("10 月 25 日一起去看展", "约定"),
    ("10 月 25 日一起去美术馆", "约定"),
    ("12 月 24 日一起跨年", "计划"),
    ("我们说好 3 月 8 日一起去春游", "约定"),
]


def build_client():
    cfg = load_config(ROOT)
    key = resolve_key(cfg.root, cfg.remote.keyring_service or "remote",
                      cfg.remote.api_key_env)
    if not key:
        raise SystemExit("没有远端密钥；先跑 python tools/set_key.py minimax")
    t = OpenAICompatibleTarget(cfg.remote.base_url, cfg.remote.model, key,
                               supports_json_schema=cfg.remote.supports_json_schema,
                               timeout_s=cfg.remote.timeout_s,
                               max_output_tokens=cfg.remote.max_output_tokens)
    return Client(local=t, remote=t)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fact", default="")
    ap.add_argument("--type", default="约定", dest="fact_type")
    ap.add_argument("--trace", action="store_true", help="打印草稿与审稿过程")
    args = ap.parse_args(argv)

    client = build_client()
    composer = Composer(client)

    if args.trace:
        orig = critic_mod.Critic.review_and_fix_proactive

        def spy(self, *, fact, message, ctx=None):
            print(f"    草稿：{message}")
            c, rev = orig(self, fact=fact, message=message, ctx=ctx)
            print(f"    审稿：{c.summary}")
            for i in c.issues:
                print(f"      - [{i['severity']}] {i['kind']}：{i['explanation']}")
            if rev:
                print(f"    改写：{rev}")
            return c, rev

        critic_mod.Critic.review_and_fix_proactive = spy

    facts = ([(args.fact, args.fact_type)] if args.fact else DEFAULT_FACTS)
    print(f"探针：{len(facts)} 条事实\n")
    degraded = 0
    for text, ftype in facts:
        r = composer.compose(fact={"text": text, "fact_type": ftype,
                                   "key": f"shared#{text[:12]}",
                                   "file": "shared/probe.md"})
        flag = " [已降级]" if r.degraded else ""
        if r.degraded:
            degraded += 1
        print(f"  事实：{text}")
        print(f"  正文：{r.body}{flag}")
        print(f"  依据：{r.basis}\n")
    print(f"降级 {degraded}/{len(facts)} 条")
    return 0


if __name__ == "__main__":
    sys.exit(main())
