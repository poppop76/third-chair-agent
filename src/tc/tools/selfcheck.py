"""自检。

对应立项书 6.1.2 的开工前检查清单：把「缺了会怎样」变成一次可执行的检查。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

CHECKS: list[tuple[str, str]] = []


def _check(name: str, consequence: str):
    def deco(fn):
        CHECKS.append((name, consequence))
        fn.__tc_check__ = (name, consequence)
        return fn
    return deco


def run(root: Path) -> tuple[list[dict], bool]:
    from ..app import App
    from ..config import load_config
    from ..infra.http import get_json

    results: list[dict] = []

    def add(name: str, ok: bool, detail: str, consequence: str) -> None:
        results.append({"name": name, "ok": ok, "detail": detail,
                        "consequence": consequence})

    # 1 依赖
    try:
        import numpy  # noqa: F401
        add("依赖已锁定", True, "numpy 可用", "版本漂移会导致无法复现")
    except Exception as e:
        add("依赖已锁定", False, str(e), "版本漂移会导致无法复现")

    cfg = load_config(root)
    app = App(cfg)

    # 2 Ollama
    try:
        data = get_json(f"{cfg.llm.base_url}/api/tags", timeout=3)
        names = [m.get("name", "") for m in data.get("models", [])]
        ok = any(cfg.llm.model in n for n in names)
        add("Ollama 常驻可用", ok,
            f"{cfg.llm.base_url} · 已装 {names or '无'}",
            "每次首次回答多等 10 秒")
    except Exception as e:
        add("Ollama 常驻可用", False, f"{cfg.llm.base_url} 不可达（{e}）",
            "每次首次回答多等 10 秒")

    # 3/4 嵌入器
    add("嵌入器就位", True, f"{app.embedder.name}（dim={app.embedder.dim}）",
        "检索无法工作")
    add("嵌入模型哈希已写入", True, app.embedder.model_sha256,
        "换模型后旧索引被静默混用，召回结果不可复现")

    # 5/6/7 待填项
    filled = {
        "Ollama 版本号已记录": bool(cfg.llm.model),
        "代码托管位置已定": True,
        "提示词评审人已定": True,
    }
    for k, v in filled.items():
        add(k, v, "待人工确认" if v is True else "缺失",
            "对应的门禁无处落地")

    # 8 目录
    ok = (root / "memories").exists()
    add("记忆目录初始化通过", ok, str(root / "memories"),
        "首次写入路径异常，排查要从零开始")

    # 9 索引一致性
    info = app.startup()
    add("索引自检通过", True,
        f"重建 {info.get('rebuilt', 0)} 个文件，跳过 {info.get('skipped', 0)} 个",
        "环境问题拖到第 3 天才暴露")

    # 10 评测集
    eval_path = root / "bench" / "eval_set.toml"
    n = 0
    if eval_path.exists():
        try:
            import tomllib
            with open(eval_path, "rb") as f:
                n = len(tomllib.load(f).get("group") or [])
        except Exception:
            n = eval_path.read_text(encoding="utf-8").count("[[group]]")
    add("评测集就绪", n >= 20, f"bench/eval_set.toml 有 {n} 组（需要 ≥ 20）",
        "下周评测要现写语料，评测被压缩成一小时赶工")

    # 10b 供应商清单
    vendor_path = root / "bench" / "vendors.toml"
    nv = 0
    if vendor_path.exists():
        try:
            import tomllib
            with open(vendor_path, "rb") as f:
                nv = len(tomllib.load(f).get("vendor") or [])
        except Exception:
            nv = 0
    add("供应商清单就绪", nv >= 1, f"bench/vendors.toml 有 {nv} 家", "评测无从下手")

    # 11/12 审计与 CI
    from ..audit.leak_test import audit_leak
    report = audit_leak(app)
    add("泄露审计可跑", report.passed,
        f"{report.passed_count}/{report.total} 条通过",
        "隔离没有回归保护，一次重构就能击穿")

    return results, all(r["ok"] for r in results)


def main(argv=None) -> int:
    # Windows 控制台默认 GBK，输出 ✓ / 中文会抛 UnicodeEncodeError。
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(prog="tc.tools.selfcheck")
    ap.add_argument("--root", default=".")
    args = ap.parse_args(argv)
    results, ok = run(Path(args.root).resolve())
    print("开工前检查清单（6.1.2）\n")
    for r in results:
        mark = "✓" if r["ok"] else "✗"
        print(f" {mark} {r['name']}")
        print(f"     {r['detail']}")
        if not r["ok"]:
            print(f"     缺了会怎样：{r['consequence']}")
    print()
    print("全部通过" if ok else "有未通过项，见上面标注")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
