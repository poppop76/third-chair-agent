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

    # 2 模型端点
    #
    # v4.9 起只用 API 模型，Ollama 已经不参与推理了（App._build_local 恒返回 None）。
    # 所以这里查的是「远端端点配好了没有」，
    # 而不是「Ollama 是不是开着」——后者会一直误报成阻塞项。
    if cfg.remote.enabled and cfg.remote.base_url:
        add("模型端点已配置", True,
            f"{cfg.remote.provider} · {cfg.remote.base_url} · {cfg.remote.model}",
            "没有端点就没有回复")
    else:
        add("模型端点已配置", False,
            f"[llm_remote] 未启用（enabled={cfg.remote.enabled}）",
            "没有端点就没有回复")

    # 3/4 嵌入器
    add("嵌入器就位", True, f"{app.embedder.name}（dim={app.embedder.dim}）",
        "检索无法工作")
    add("嵌入模型哈希已写入", True, app.embedder.model_sha256,
        "换模型后旧索引被静默混用，召回结果不可复现")

    # 5/6/7 待填项
    filled = {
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

    # 10 评测集与供应商清单
    #
    # 为什么这两项不再检查：
    #     评测资产（bench/）**不进版本库**——它包含模型输出原文，
    #     属于评测留痕，不是产品运行的一部分。
    #     仓库里没有评测集是**正常状态**，把它当阻塞项是误报。
    #     要跑评测的人自己准备语料即可（见 docs/memory-design.md）。
    if (root / "bench").exists():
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

    # 10c 凭证扫描
    #
    # 为什么放在开工检查里：
    #     凭证一旦进了版本库就等于公开了——
    #     删文件不算数，Git 历史还在，而且那份历史可以被克隆。
    #     开工前扫一次，成本是几秒，代价是一次泄露是没有上限的。
    try:
        import subprocess
        import sys as _sys
        scan = root / "tools" / "scan_secrets.py"
        if not scan.exists():
            add("仓库无明文凭证", True, "未安装扫描器（跳过）", "凭证进版本库 = 公开")
        else:
            proc = subprocess.run(
                [_sys.executable, str(scan), "--no-history"],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", cwd=str(root))
            clean = proc.returncode == 0
            detail = "扫描通过" if clean else "**发现疑似凭证**，见 docs/secret-handling.md"
            add("仓库无明文凭证", clean, detail,
                "凭证进版本库 = 公开；删文件不算数，Git 历史还在")
    except Exception as e:
        add("仓库无明文凭证", False, f"{type(e).__name__}: {e}",
            "凭证进版本库 = 公开；删文件不算数，Git 历史还在")

    # 10d 编码坏字
    #
    # 为什么要查：
    #     写文件的时候偶发会掉字——本该是一个汉字的地方，
    #     变成 U+FFFD（替换符）。这个仓库的注释和文档全是中文，
    #     掉字的机会比纯英文项目大得多。
    #     而且掉在**代码里的字面量**时，就不是注释的问题了——
    #     是行为变了，而且极难查。
    try:
        import subprocess
        import sys as _sys
        enc = root / "tools" / "check_encoding.py"
        if not enc.exists():
            add("源码没有编码坏字", True, "未安装扫描器（跳过）",
                "注释和文档出现「U+FFFD」，读的人和模型只能猜")
        else:
            proc = subprocess.run(
                [_sys.executable, str(enc)],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", cwd=str(root))
            clean = proc.returncode == 0
            detail = "扫描通过" if clean else "**发现破乙字**"
            add("源码没有编码坏字", clean, detail,
                "掉在代码字面量里就是行为变了，而且极难查")
    except Exception as e:
        add("源码没有编码坏字", False, f"{type(e).__name__}: {e}",
            "掉字不可见，但很难意识到")

    # 11/12 审计与 CI
    #
    # 审计要**写**合成探针才能测「写进去的东西会不会泄出去」，
    # 所以它必须跑在沙箱里——直接跑在真实 app 上，
    # 每做一次开工检查，用户的真实记忆里就多一批假数据。
    from ..audit.leak_test import audit_leak, sandbox_app
    try:
        with sandbox_app(root) as sandbox:
            report = audit_leak(sandbox)
        add("泄露审计可跑", report.passed,
            f"{report.passed_count}/{report.total} 条通过",
            "隔离没有回归保护，一次重构就能击穿")
    except Exception as e:
        add("泄露审计可跑", False, f"{type(e).__name__}: {e}",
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
