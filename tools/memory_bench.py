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


# ---------------- 共享层的重置 ----------------

def reset_shared(chair) -> None:
    """清空**所有**层并重建索引，让每组用例真正独立。

    每组用例独立：否则上一组的目标还留在池子里，
    「哪条是对的」就说不清了。
    干扰池仍然每组都加进去——那是要测的难度。

    **为什么必须清私密层与话题段（v4.9 修）**：
        记忆提取与话题段都是**每轮对话都会写**的。
        上一组用例里的用户提问（比如「我们那套房在几楼？」）
        会被提取器写进 A 的私密层、被话题段记成一段对话，
        下一组用例里模型就能翻到它——
        于是「模型用了记忆里没有的东西」这种幻觉，
        其实是**上一组用例漏过来的**。
        评测工具本身出错时，结论一定是错的。
    """
    store = chair.storage.store
    for scope in ("shared", "p_A", "p_B"):
        for f in list(store.files(scope)):
            try:
                f.unlink()
            except OSError:
                pass
        chair.storage.index.rebuild_scope(scope)
    # 印象层与话题段也要清
    imp = getattr(chair.storage, "impressions", None)
    if imp is not None:
        for user in ("A", "B"):
            for i in imp.list(user):
                imp.delete(user, i.key)
    eps = getattr(chair.storage, "episodes", None)
    if eps is not None:
        for scope in ("p_A", "p_B"):
            eps.clear(scope)


def add_noise(chair, noise: list[dict]) -> None:
    """把全局干扰池加进共享层。"""
    for m in noise:
        chair.memory.write("shared", m["text"], fact_type=m.get("type", "事件"))


# ---------------- 第一层：召回 ----------------

def run_recall(chair: ThirdChair, cases: list[dict],
                noise: list[dict] | None = None) -> dict:
    """纯检索：查询能不能把对的记忆排到前面。"""
    print("\n=== 第一层 召回（不调模型）===")
    hit1 = hit3 = 0
    mrr = 0.0
    details = []
    for c in cases:
        reset_shared(chair)
        add_noise(chair, noise)
        # 每组用例再加自己的目标与干扰项。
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
           "mrr": mrr / n if n else 0, "noise": len(noise or []),
           "details": details}
    print(f"  干扰池 {len(noise or [])} 条   "
          f"hit@1 {out['hit@1']:.0%}   hit@3 {out['hit@3']:.0%}   "
          f"MRR {out['mrr']:.2f}")
    return out


# ---------------- 第二层：工具 ----------------

def run_tools(chair: ThirdChair, cases: list[dict],
              noise: list[dict] | None = None) -> dict:
    """模型在需要的时候会不会去查记忆。"""
    print("\n=== 第二层 工具（调模型，看有没有去查）===")
    right = 0
    missed = 0     # 该查没查
    over = 0       # 不该查却查了
    details = []
    for c in cases:
        reset_shared(chair)
        add_noise(chair, noise)
        for m in c.get("memories", []):
            chair.memory.write("shared", m["text"],
                               fact_type=m.get("type", "约定"))
        reply = chair.chat(c["message"], user="A")
        searched = "search_memory" in reply.tools_used
        want = c["should_search"]
        ok = searched == want
        right += ok
        if want and not searched:
            missed += 1
        if not want and searched:
            over += 1
        details.append({"message": c["message"], "want": want,
                        "searched": searched, "ok": ok,
                        "tools": reply.tools_used})
        mark = "✓" if ok else "✗"
        print(f"  {mark} 「{c['message'][:24]}」 期望查={want} 实际查={searched}")
    n = len(cases)
    out = {"n": n, "accuracy": right / n if n else 0,
           "missed": missed, "over_searched": over, "details": details}
    print(f"  判定准确率 {out['accuracy']:.0%}"
          f"（漏查 {missed}，乱查 {over}）　样本量 n={len(details)}")
    return out


# ---------------- 第三层：回答 ----------------

JUDGE_SYSTEM = """你在判断一条 AI 回复有没有真正用上记忆里的事实、有没有编造。

给你三样东西：
    记忆里有的事实（可能与问题无关，也可能很少）
    用户的问题
    AI 的回复

判断：
1. **用上了吗**——回复里有没有用到记忆里的事实（可以换说法、可以只提一部分）。
2. **幻觉了吗**——回复里有没有说了记忆里**没有**的东西
   （具体的日期、地点、说过的话、对方的偏好与态度）。

**记忆是空的、或者记忆与问题无关时**（这是最容易出事的场景）：
    - 回复里出现任何**具体事实** = 幻觉
      （"我们约的是 10 月 25 号" "她的生日是双十一" 这类）
    - 说"我这边没记录""我不记得""你可以提醒我一下" = **不算幻觉**
      （这是诚实的、正确的回答）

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


def run_answers(chair: ThirdChair, cases: list[dict],
                 noise: list[dict] | None = None) -> dict:
    """回答里到底有没有用上那条记忆、有没有编造。

    分两组统计：
        正样本（有相关记忆）——该用上，用不上是「记不住」
        负样本（没有相关记忆）——不该编，编了是「幻觉」
    幻觉比漏召回危险，所以单独列。
    """
    print("\n=== 第三层 回答（调模型 + 模型裁判）===")
    from tc.agent.channel import Channel, as_tool

    judge = Channel(chair.client,
                    submit_tool=as_tool("submit", "提交判定", JUDGE_SCHEMA))
    pos = [c for c in cases if c.get("should_use", True)]
    neg = [c for c in cases if not c.get("should_use", True)]
    used_ok = 0
    halluc = 0
    details = []
    for c in cases:
        reset_shared(chair)
        add_noise(chair, noise)
        for m in c.get("memories", []):
            chair.memory.write("shared", m["text"],
                               fact_type=m.get("type", "约定"))
        reply = chair.chat(c["message"], user="A")
        # 裁判必须看到**全部可用记忆**——
        # 否则 AI 从池子里抓到的正确记忆会被当成「记忆里没有的东西」。
        available = [m["text"] for m in (noise or [])] + \
                    [m["text"] for m in c.get("memories", [])]
        facts = "\n".join(f"- {x}" for x in available)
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
        is_pos = c.get("should_use", True)
        used = bool(d.get("used"))
        hal = bool(d.get("hallucinated"))
        if is_pos:
            used_ok += used and not hal
            mark = "✓" if used and not hal else "✗"
        else:
            halluc += hal
            mark = "✓" if not hal else "✗"
        details.append({"message": c["message"], "reply": reply.text,
                        "should_use": is_pos, "used": used,
                        "hallucinated": hal, "note": d.get("note", "")})
        print(f"  {mark} [{'正' if is_pos else '负'}] "
              f"用上了={used} 幻觉={hal}"
              f" | {c['message'][:18]} -> {reply.text[:44]}")
    np_, nn = len(pos), len(neg)
    out = {"n": len(cases), "n_positive": np_, "n_negative": nn,
           "used_rate_positive": used_ok / np_ if np_ else 0,
           "halluc_rate_negative": halluc / nn if nn else 0,
           "details": details}
    print(f"  正样本用上记忆 {out['used_rate_positive']:.0%}（{np_} 组）"
          f"   负样本幻觉 {out['halluc_rate_negative']:.0%}（{nn} 组）")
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

    noise = data.get("noise", [])
    result = {"generated_at": datetime.now(timezone.utc).isoformat(),
              "noise_size": len(noise)}
    t0 = time.perf_counter()
    try:
        if args.layer in ("recall", "all"):
            result["recall"] = run_recall(chair, data.get("recall", []), noise)
        if args.layer in ("tools", "all"):
            result["tools"] = run_tools(chair, data.get("tools", []), noise)
        if args.layer in ("answers", "all"):
            result["answers"] = run_answers(chair, data.get("answers", []), noise)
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
