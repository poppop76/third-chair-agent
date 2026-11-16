# -*- coding: utf-8 -*-
"""下载嵌入模型权重。

需要联网。

为什么有镜像列表：
    原来只试 huggingface.co，实测在很多国内网络环境下**根本连不上**
    （WinError 10060 超时），工具直接失败，用户只能手工下载。
    现在按顺序试镜像与主站，第一个能用的就用。

为什么文件路径指向 Xenova 仓库：
    BAAI/bge-small-zh-v1.5 原仓库**没有 onnx/ 目录**（实测 404），
    ONNX 导出的版本在 Xenova/bge-small-zh-v1.5 下，
    权重与原模型一致（同一个 bge-small-zh-v1.5）。
"""

from __future__ import annotations

import argparse
import sys
import urllib.request
from pathlib import Path

# 依次尝试；第一个能用的就赢。
REPOS = [
    ("https://hf-mirror.com/Xenova/bge-small-zh-v1.5/resolve/main/", "Xenova 镜像"),
    ("https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/main/", "HF 主站"),
    ("https://hf-mirror.com/BAAI/bge-small-zh-v1.5/resolve/main/", "BAAI 镜像"),
]

FILES = {
    "model.onnx": "onnx/model.onnx",
    "tokenizer.json": "tokenizer.json",
    "config.json": "config.json",
}

UA = {"User-Agent": "Mozilla/5.0"}


def _download(url: str, dst: Path, timeout: float = 120.0) -> bool:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        total = resp.headers.get("Content-Length")
        total = int(total) if total else 0
        tmp = dst.with_suffix(dst.suffix + ".part")
        got = 0
        with open(tmp, "wb") as f:
            while True:
                chunk = resp.read(262144)
                if not chunk:
                    break
                f.write(chunk)
                got += len(chunk)
                if total:
                    pct = got * 100 // total
                    print(f"    {pct:3d}%  {got // 1024} KB", end="\r")
        if total and got != total:
            tmp.unlink(missing_ok=True)
            return False
        tmp.replace(dst)
        print(f"    完成 {dst.name}（{got // 1024} KB）")
        return True


def fetch(out: Path, timeout: float = 120.0) -> int:
    out.mkdir(parents=True, exist_ok=True)
    ok = 0
    for name, rel in FILES.items():
        dst = out / name
        if dst.exists() and dst.stat().st_size > 0:
            print(f"已存在，跳过：{name}")
            ok += 1
            continue
        done = False
        for base, label in REPOS:
            url = base + rel
            print(f"下载 {name}（{label}）…")
            try:
                if _download(url, dst, timeout):
                    done = True
                    break
            except Exception as e:
                print(f"    失败：{str(e)[:90]}")
        if done:
            ok += 1
        else:
            print(f"[warn] {name} 全部来源都失败，可手工放到 {dst}")
    return ok


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="下载嵌入模型权重")
    ap.add_argument("--out", default="models/embedder", help="目标目录")
    ap.add_argument("--timeout", type=float, default=120.0, help="单次下载超时（秒）")
    args = ap.parse_args(argv)
    out = Path(args.out)
    n = fetch(out, args.timeout)
    print(f"完成 {n}/{len(FILES)} 个文件 -> {out}")
    if n == len(FILES):
        print("记得把 config.toml 的 [embedder] kind 改成 \"onnx\"")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
