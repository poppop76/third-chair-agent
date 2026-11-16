"""对称性检查器。

对模拟会话批量运行翻译，检查两段输出的结构与语气强度（4.8.4）。
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

from ..mediation.translate import Translator, render_pair


@dataclass
class Pair:
    a: str
    b: str


def simulate(n: int = 20) -> list[Pair]:
    """构造 n 组语气强度不同的陈述对，用于压测检查器的灵敏度。"""
    feelings = [
        ("听起来有点委屈", "可能有点紧绷"),
        ("很难受", "还好"),
        ("有点难过，但也算过去了", "嗯，就是有点烦"),
        ("希望被认真听一次", "希望别被当成在挑事"),
        ("说不清", "可能有点失落"),
    ]
    out: list[Pair] = []
    for i in range(n):
        f_a, f_b = feelings[i % len(feelings)]
        # 交替制造「强度相当」与「强度悬殊」两种情形
        if i % 2 == 0:
            out.append(Pair(f_a, f_b))
        else:
            out.append(Pair(f_a + "，而且真的很想被理解",
                            f_b + "，感觉被忽视了，很委屈"))
    return out


def run(n: int = 20, *, client=None) -> tuple[int, int, list]:
    """批量跑翻译并让模型审稿。

    旧版靠数词判断对称（empathy.txt / tone.txt），
    现在换成模型审稿——对称性是语义上的对称，不是词数上的对称。
    """
    if client is None:
        from ..app import App
        from ..config import load_config
        from pathlib import Path
        app = App(load_config(Path.cwd()))
        client = app.client

    translator = Translator(client)
    ok = 0
    details = []
    for i, p in enumerate(simulate(n)):
        tr = translator.translate(src_a=p.a, src_b=p.b)
        passed = (not tr.degraded) and (tr.critique is None or tr.critique.passes)
        if passed:
            ok += 1
        else:
            summary = tr.critique.summary if tr.critique else tr.reason
            details.append((i, summary, tr.degraded))
    return ok, n, details


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tc.audit.symmetry")
    ap.add_argument("--n", type=int, default=20)
    args = ap.parse_args(argv)
    ok, n, details = run(args.n)
    print(f"对称性审稿：{ok}/{n} 组通过")
    for i, summary, degraded in details:
        print(f"  组 {i}: degraded={degraded} {summary}")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
