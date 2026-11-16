"""下载嵌入模型权重。

需要联网。离线环境下请手动放置 model.onnx 与 tokenizer.json 到目标目录。
"""

from __future__ import annotations

import argparse
import sys
import urllib.request
from pathlib import Path

SOURCES = {
    "model.onnx": "https://huggingface.co/BAAI/bge-small-zh-v1.5/resolve/main/onnx/model.onnx",
    "tokenizer.json": "https://huggingface.co/BAAI/bge-small-zh-v1.5/resolve/main/tokenizer.json",
    "config.json": "https://huggingface.co/BAAI/bge-small-zh-v1.5/resolve/main/config.json",
}


def fetch(out: Path) -> int:
    out.mkdir(parents=True, exist_ok=True)
    ok = 0
    for name, url in SOURCES.items():
        dst = out / name
        if dst.exists() and dst.stat().st_size > 0:
            print(f"已存在，跳过：{name}")
            ok += 1
            continue
        try:
            print(f"下载 {name} …")
            urllib.request.urlretrieve(url, dst)
            print(f"  完成 {dst} ({dst.stat().st_size // 1024} KB)")
            ok += 1
        except Exception as e:
            print(f"  失败：{e}")
            print(f"  请手动下载 {url} 并放到 {out}")
    print(f"\n{ok}/{len(SOURCES)} 个文件就绪")
    print("下载完成后把 config.toml 的 [embedder] kind 改成 \"onnx\"")
    return 0 if ok == len(SOURCES) else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tc.tools.fetch_embedder")
    ap.add_argument("--out", default="models/embedder")
    args = ap.parse_args(argv)
    return fetch(Path(args.out))


if __name__ == "__main__":
    sys.exit(main())
