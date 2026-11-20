# -*- coding: utf-8 -*-
"""工具层跑 N 次数，量出**方差**。

一次 84%、一次 96%，而错的题每次都不同——
那多半是模型的随机性，不��回归。
要下结论就得把它量出来。
"""
import argparse
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

import memory_bench as mb   # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=3)
    args = ap.parse_args()

    data = mb.load_set()
    accs = []
    miss_pool: dict[str, int] = {}
    over_pool: dict[str, int] = {}
    for i in range(args.n):
        chair = mb.build_chair(live=True, embedder_kind="onnx")
        try:
            res = mb.run_tools(chair, data.get("tools", []), data.get("noise", []))
            accs.append(res["accuracy"])
            for d in res["details"]:
                if d.get("want") and not d.get("searched"):
                    miss_pool[d["message"]] = miss_pool.get(d["message"], 0) + 1
                if not d.get("want") and d.get("searched"):
                    over_pool[d["message"]] = over_pool.get(d["message"], 0) + 1
            print(f"  第 {i+1} 次：准确率 {res['accuracy']:.0%}"
                  f"（漏查 {res.get('missed', 0)}，乱查 {res.get('over_searched', 0)}）")
        finally:
            chair.close()
            import shutil
            root = getattr(chair.storage, "root", None)
            if root is not None and str(root).startswith(str(ROOT / ".tmp_tests")):
                shutil.rmtree(root, ignore_errors=True)
    print()
    print(f"准确率：{[f'{a:.0%}' for a in accs]}")
    print(f"均值 {statistics.mean(accs):.0%}  "
          f"标准差 {statistics.pstdev(accs):.0%}  "
          f"区间 {min(accs):.0%} – {max(accs):.0%}")
    print("反复漏查的题：", miss_pool or "（无）")
    print("反复乱查的题：", over_pool or "（无）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
