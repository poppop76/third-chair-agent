# -*- coding: utf-8 -*-
"""记忆 agent 的三层评测。

    第一层 召回：检索能不能把对的记忆找出来（不调模型，纯检索）
    第二层 工具：模型在需要的时候会不会去查记忆（调一次模型，看工具调用）
    第三层 回答：回答里到底有没有用上那条记忆（调模型 + 模型裁判）

为什么要分三层：
    「AI 答得不好」可能出在任何一层——
      召回不到（检索问题）
      召回了但没去查（工具问题）
      查了但没用上（生成问题）
    不分层就定位不了，定位不了就没法优化。
    而「定位不了」正是这个产品目前最大的风险：
    记忆是它的核心能力，却从来没有被单独测过。

用法：
    python tools/memory_bench.py                # 三层都跑
    python tools/memory_bench.py --layer recall # 只跑召回
    python tools/memory_bench.py --out bench/results/memory.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from tc.config import load_config                       # noqa: E402
from tc.infra.keyring import resolve_key                # noqa: E402
from tc.llm.client import Client                        # noqa: E402
from tc.llm.providers.base import OpenAICompatibleTarget  # noqa: E402
from tc.memory.scope import make_context                # noqa: E402
from tc.plugin import ThirdChair                        # noqa: E402

EVAL = ROOT / "bench" / "memory_set.toml"


# ---------------- 评测集 ----------------

def load_set() -> dict:
    import tomllib
    with open(EVAL, "rb") as f:
        return tomllib.load(f)


# ---------------- 陪跑模型 ----------------

def _tmp_root() -> Path:
    """评测跑在临时目录里——评测集会写记忆，不能污染正式数据。

    嵌入模型路径按项目根解析，所以这里要用绝对路径指回真实项目。
    """
    import shutil
    import uuid
    # 系统 %TEMP% 在受限环境下不可写，临时目录建在工作区内。
    base = ROOT / ".tmp_tests"
    base.mkdir(parents=True, exist_ok=True)
    work = base / f"membench-{uuid.uuid4().hex[:8]}"
    work.mkdir(parents=True, exist_ok=True)
    (work / "memories").mkdir(parents=True, exist_ok=True)
    (work / "state").mkdir(parents=True, exist_ok=True)
    model_dir = (ROOT / "models" / "embedder").as_posix()
    (work / "config.toml").write_text(
        "[embedder]\n"
        'kind = "onnx"\n'
        f'model_path = "{model_dir}"\n'
        'dim = 512\n', encoding="utf-8")
    return work


def build_chair(live: bool = True, embedder_kind: str = "onnx") -> ThirdChair:
    work = _tmp_root()
    # 插件层**不读 config.toml**——路径与端点都由宿主给。
    # 所以嵌入器显式传进去（否则临时目录里没有 models/，会退回哈希嵌入）。
    if embedder_kind == "hash":
        from tc.infra.embedder import HashEmbedder
        emb = HashEmbedder()
    else:
        from tc.infra.embedder import OnnxEmbedder
        emb = OnnxEmbedder(ROOT / "models" / "embedder")
    if not live:
        from tc.llm.providers.base import MockTarget
        return ThirdChair(target=MockTarget("mock", is_local=True), root=work,
                         embedder=emb)
    cfg = load_config(ROOT)
    key = resolve_key(cfg.root, cfg.remote.keyring_service or "remote",
                      cfg.remote.api_key_env)
    if not key:
        raise SystemExit("没有远端密钥；先跑 python tools/set_key.py minimax")
    t = OpenAICompatibleTarget(cfg.remote.base_url, cfg.remote.model, key,
                               supports_json_schema=cfg.remote.supports_json_schema,
                               timeout_s=cfg.remote.timeout_s,
                               max_output_tokens=cfg.remote.max_output_tokens)
    return ThirdChair(local=t, remote=t, root=work, embedder=emb)


# ---------------- 第一层：召回 ----------------

def run_recall(chair: ThirdChair, cases: list[dict]) -> dict:
    """纯检索：查询能不能把对的记忆排到前面。"""
    print("\n=== 第一层 召回（不调模型）===")
    hit1 = hit3 = 0
    mrr = 0.0
    details = []
    for c in cases:
        # 每组用例用自己的一小撮记忆，避免互相干扰。
        for m in c["memories"]:
            chair.memory.write("shared", m["text"],
                                fact_type=m.get("type", "约定"))
        hits = chair.memory.search(c["query"], user="A")
        texts = [h.text for h in hits]
        target = c["target"]
        rank = next((i + 1 for i, t in enumerate(texts) if target in t), 0)
        if rank == 1:
            hit1 += 1
        if 1 <= rank <= 3:
            hit3 += 1
        if rank:
            mrr += 1.0 / rank
        details.append({"query": c["query"], "target": target, "rank": rank,
                        "got": texts[:3]})
        mark = "✓" if rank == 1 else ("○" if rank and rank <= 3 else "✗")
        print(f"  {mark} 「{c['query']}」-> {target}"
              + (f"（第 {rank} 位）" if rank else "（没召回到）"))
    n = len(cases)
    out = {"n": n, "hit@1": hit1 / n if n else 0, "hit@3": hit3 / n if n else 0,
           "mrr": mrr / n if n else 0, "details": details}
    print(f"  hit@1 {out['hit@1']:.0%}   hit@3 {out['hit@3']:.0%}   "
          f"MRR {out['mrr']:.2f}")
    return out


# ---------------- 第二层：工具 ----------------

def run_tools(chair: ThirdChair, cases: list[dict]) -> dict:
    """模型在需要的时候会不会去查记忆。"""
    print("\n=== 第二层 工具（调模型，看有没有去查）===")
    right = 0
    details = []
    for c in cases:
        for m in c.get("memories", []):
            chair.memory.write("shared", m["text"],
                                fact_type=m.get("type", "约定"))
        reply = chair.chat(c["message"], user="A")
        searched = "search_memory" in reply.tools_used
        want = c["should_search"]
        ok = searched == want
        right += ok
        details.append({"message": c["message"], "want": want,
                        "searched": searched, "ok": ok,
                        "tools": reply.tools_used})
        mark = "✓" if ok else "✗"
        print(f"  {mark} 「{c['message'][:24]}」 期望查={want} 实际查={searched}")
    n = len(cases)
    out = {"n": n, "accuracy": right / n if n else 0, "details": details}
    print(f"  判定准确率 {out['accuracy']:.0%}")
    return out


# ---------------- 第三层：回答 ----------------

JUDGE_SYSTEM = """你在判断一条 AI 回复有没有真正用上记忆里的事实。

给你三样东西：
    记忆里有的事实
    用户的问题
    AI 的回复

判断：
1. **用上了吗**——回复里有没有用到记忆里的事实（可以换说法、可以只提一部分）。
2. **幻觉了吗**——回复里有没有说了记忆里**没有**的东西
   （具体的日期、地点、说过的话、对方的态度）。

只看回复里**具体提到的事实**，不看语气。

只调用 submit 提交。"""

JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "used": {"type": "boolean", "description": "回复用上了记忆里的事实"},
        "hallucinated": {"type": "boolean", "description": "回复里有记忆之外的信息"},
        "note": {"type": "string", "description": "一句话说明"},
    },
    "required": ["used", "hallucinated", "note"],
}


def run_answers(chair: ThirdChair, cases: list[dict]) -> dict:
    """回答里到底有没有用上那条记忆。"""
    print("\n=== 第三层 回答（调模型 + 模型裁判）===")
    from tc.agent.channel import Channel, as_tool

    judge = Channel(chair.client,
                    submit_tool=as_tool("submit", "提交判定", JUDGE_SCHEMA))
    used_n = halluc_n = 0
    details = []
    for c in cases:
        for m in c.get("memories", []):
            chair.memory.write("shared", m["text"],
                                fact_type=m.get("type", "约定"))
        reply = chair.chat(c["message"], user="A")
        facts = "\n".join(f"- {m['text']}" for m in c["memories"])
        msgs = [
            {"role": "system", "content": JUDGE_SYSTEM},
            {"role": "user", "content":
                f"记忆里有的事实：\n{facts}\n\n用户的问题：{c['message']}"
                f"\n\nAI 的回复：{reply.text}"},
        ]
        res = judge.submit(msgs, schema=JUDGE_SCHEMA, purpose="critic",
                           temperature=0.0, max_tokens=1500)
        if not res.ok or not isinstance(res.data, dict):
            print(f"  ? 裁判不可用：{res.reason}")
            continue
        d = res.data
        used_n += bool(d.get("used"))
        halluc_n += bool(d.get("hallucinated"))
        details.append({"message": c["message"], "reply": reply.text,
                        "used": bool(d.get("used")),
                        "hallucinated": bool(d.get("hallucinated")),
                        "note": d.get("note", "")})
        mark = "✓" if d.get("used") and not d.get("hallucinated") else "✗"
        print(f"  {mark} 用上了={d.get('used')} 幻觉={d.get('hallucinated')}"
              f" | {c['message'][:20]} -> {reply.text[:40]}")
    n = len(cases)
    out = {"n": n, "used": used_n / n if n else 0,
           "hallucinated": halluc_n / n if n else 0, "details": details}
    print(f"  用上记忆 {out['used']:.0%}   幻觉 {out['hallucinated']:.0%}")
    return out


# ---------------- 主流程 ----------------

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tc.memory_bench")
    ap.add_argument("--layer", choices=["recall", "tools", "answers", "all"],
                    default="all")
    ap.add_argument("--out", default="")
    ap.add_argument("--mock", action="store_true", help="用 mock 模型（不调 API）")
    ap.add_argument("--embedder", choices=["onnx", "hash"], default="onnx",
                    help="嵌入器（对照用：hash 是零依赖但语义弱的那个）")
    args = ap.parse_args(argv)

    data = load_set()
    chair = build_chair(live=not args.mock, embedder_kind=args.embedder)
    emb = getattr(chair.storage, "embedder", None)
    print(f"嵌入器：{getattr(emb, 'name', '未知')}")
    print(f"远端模型：{getattr(chair.client.remote, 'name', '未启用')}")

    result = {"generated_at": datetime.now(timezone.utc).isoformat()}
    t0 = time.perf_counter()
    try:
        if args.layer in ("recall", "all"):
            result["recall"] = run_recall(chair, data.get("recall", []))
        if args.layer in ("tools", "all"):
            result["tools"] = run_tools(chair, data.get("tools", []))
        if args.layer in ("answers", "all"):
            result["answers"] = run_answers(chair, data.get("answers", []))
    finally:
        chair.close()
        import shutil
        root = getattr(chair.storage, "root", None)
        if root is not None and str(root).startswith(str(ROOT / ".tmp_tests")):
            shutil.rmtree(root, ignore_errors=True)

    result["elapsed_s"] = round(time.perf_counter() - t0, 1)
    print(f"\n用时 {result['elapsed_s']} 秒")
    if args.out:
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                     encoding="utf-8")
        print(f"明细 -> {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
