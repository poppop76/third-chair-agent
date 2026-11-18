# -*- coding: utf-8 -*-
"""检索阈值探针：量相似度分布 + 扫阈值。

为什么要它：强相关线 0.52 不是拍的，是量出来的。
这个脚本把「量」这件事变成可复现的——
改��嵌入模型、改评测集、换供应商之后都能重跑一遍，
看看阈值还成不成立。

用法：
    python tools/retrieval_probe.py
    python tools/retrieval_probe.py --embedder hash
"""

from __future__ import annotations

import argparse
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

import numpy as np

from tc.infra.embedder import HashEmbedder, OnnxEmbedder
from tc.util.text import overlap_ratio

EVAL = ROOT / "bench" / "memory_set.toml"


def make_embedder(kind: str):
    if kind == "hash":
        return HashEmbedder()
    return OnnxEmbedder(ROOT / "models" / "embedder")


def evidence(emb, query: str, texts: list[str]):
    """混合证据 = max(向量余弦, 关键词覆盖)。"""
    if not texts:
        return np.array([]), np.array([]), np.array([])
    v = emb.encode([query] + texts)
    cos = v[0] @ v[1:].T
    kw = np.array([overlap_ratio(t, query) for t in texts])
    return np.maximum(cos, kw), cos, kw


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--embedder", choices=["onnx", "hash"], default="onnx")
    args = ap.parse_args(argv)

    data = tomllib.load(open(EVAL, "rb"))
    emb = make_embedder(args.embedder)
    noise = [m["text"] for m in data.get("noise", [])]
    print(f"嵌入器：{emb.name}   干扰池 {len(noise)} 条\n")

    # ---- 正样本：查询 vs 目标 ----
    pos = []
    for c in data.get("answers", []):
        if not c.get("should_use", True):
            continue
        tgt = c["memories"][0]["text"]
        ev, _, _ = evidence(emb, c["message"], [tgt])
        pos.append(float(ev[0]))

    # ---- 负样本：查询 vs 整个池子 ----
    neg = []
    for c in data.get("answers", []):
        if c.get("should_use", True):
            continue
        ev, _, _ = evidence(emb, c["message"], noise)
        neg.append(float(ev.max()) if len(ev) else 0.0)

    # ---- 召回用例：目标 vs 池中最高 ----
    rec = []
    for c in data.get("recall", []):
        tgt = c["target"]
        pool = [n for n in noise if n != tgt] + [
            m["text"] for m in c["memories"] if m["text"] != tgt]
        ev_t, _, _ = evidence(emb, c["query"], [tgt])
        ev_p, _, _ = evidence(emb, c["query"], pool)
        rec.append((float(ev_t[0]), float(ev_p.max()) if len(ev_p) else 0.0))

    print("=== 分布 ===")
    print("  正样本（查询 vs 目标）  min %.3f  中位 %.3f  max %.3f" % (
        min(pos), np.median(pos), max(pos)))
    print("  负样本（查询 vs 池中最高）min %.3f  中位 %.3f  max %.3f" % (
        min(neg), np.median(neg), max(neg)))

    p1 = np.array([a for a, _ in rec])
    p2 = np.array([b for _, b in rec])
    print("  召回用例 目标 ev       min %.3f  中位 %.3f" % (p1.min(), np.median(p1)))
    print("  召回用例 池中最高 ev   min %.3f  中位 %.3f  max %.3f" % (
        p2.min(), np.median(p2), p2.max()))

    print("\n=== 阈值扫描 ===")
    print("  阈值   召回命中   负样本误召   备注")
    for th in [0.35, 0.40, 0.45, 0.50, 0.52, 0.55, 0.60, 0.65]:
        hit = int((p1 >= th).sum())
        fp = int((np.array(neg) >= th).sum())
        note = ""
        if th == 0.52:
            note = "<= 当前的 strong_floor"
        print("  %.2f    %2d/%2d     %d/%d        %s" % (
            th, hit, len(p1), fp, len(neg), note))
    print("\n取舍：宁可漏、不可编——「我不知道」远好于「编一个」。")
    print("强相关线就是挑那个「负样本误召 = 0」的阈值。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
