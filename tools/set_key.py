# -*- coding: utf-8 -*-
"""把 API 密钥安全地存进加密保管库。

用法：
    python tools/set_key.py minimax
    python tools/set_key.py minimax --from-env TC_MINIMAX_API_KEY
    python tools/set_key.py --list
    python tools/set_key.py --remove minimax

为什么要有这个工具：
    密钥如果明文躺在 .env 里，那么**整个项目目录的任何一个副本**
    （打包、提交、发给朋友、传给自己另一台电脑）都会带着它走。
    而这个项目是要给人看的。

    DPAPI 保管库把密钥用当前 Windows 用户的身份加密，
    换用户、换机器都解不开。文件本身即使泄露也没用。

安全细节：
    - 输入不回显（getpass）
    - 不接受命令行传密钥（会进 shell 历史）
    - 存完把 .env 里的明文抹掉
    - 文件权限收紧到当前用户
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from tc.infra.keyring import (  # noqa: E402
    IS_WINDOWS, keyring_path, load_key, resolve_key, scrub_plaintext,
    store_key,
)


# 已知的供应商 -> 环境变量名
KNOWN = {
    "minimax": "TC_MINIMAX_API_KEY",
    "deepseek": "TC_DEEPSEEK_API_KEY",
    "gpt": "TC_OPENAI_API_KEY",
}


def env_name(provider: str) -> str:
    return KNOWN.get(provider, f"TC_{provider.upper()}_API_KEY")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="tc.set_key",
        description="把 API 密钥存进 DPAPI 加密的保管库（仅当前 Windows 用户可解密）")
    ap.add_argument("provider", nargs="?", help="供应商名，如 minimax")
    ap.add_argument("--from-env", metavar="VAR",
                    help="从环境变量复制（适用于已经设好的 CI 环境）")
    ap.add_argument("--list", action="store_true", help="列出已配置的供应商")
    ap.add_argument("--remove", metavar="PROVIDER", help="从保管库移除")
    ap.add_argument("--root", default=str(ROOT))
    args = ap.parse_args(argv)

    root = Path(args.root).resolve()

    if args.list:
        print(f"保管库：{keyring_path(root)}")
        found = False
        for name in sorted(set(KNOWN) | {"<其它>"}):
            if name == "<其它>":
                continue
            if load_key(root, name):
                print(f"  {name:<10} 已配置（{env_name(name)}）")
                found = True
        if not found:
            print("  （空）")
        return 0

    if args.remove:
        # 移除 = 用一个空值覆盖（DPAPI 文件里没有删除单条的能力，
        # 重新存储另一个服务会覆盖它）
        if load_key(root, args.remove):
            store_key(root, args.remove, "")
            print(f"已移除 {args.remove}")
        else:
            print(f"{args.remove} 不在保管库里")
        return 0

    if not args.provider:
        ap.print_help()
        return 2

    provider = args.provider.strip().lower()
    var = env_name(provider)

    if args.from_env:
        secret = os.environ.get(args.from_env, "").strip()
        if not secret:
            print(f"环境变量 {args.from_env} 是空的")
            return 1
    else:
        if not IS_WINDOWS:
            print("当前系统没有 DPAPI，无法提供加密保管。")
            print(f"请改用环境变量：set {var}=<你的 key>")
            return 1
        print(f"请粘贴 {provider} 的 API Key（输入不回显，Ctrl+C 取消）：")
        secret = getpass.getpass("").strip()

    if not secret:
        print("没有输入密钥")
        return 1

    try:
        p = store_key(root, provider, secret)
    except Exception as e:
        print(f"存储失败：{type(e).__name__}: {e}")
        return 1

    print(f"已加密保存到：{p}")
    print(f"解密者：仅当前 Windows 用户（{os.environ.get('USERNAME', '?')}）")

    if scrub_plaintext(root, var):
        print(f"已抹掉 .env 里的明文 {var}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
