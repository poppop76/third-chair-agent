# -*- coding: utf-8 -*-
"""算给地图平台用的签名 SHA1。

跑法：
    python tools/android_sha1.py                 # 调试版 + 发布版（有就都算）
    python tools/android_sha1.py --debug         # 只算调试版
    python tools/android_sha1.py --release <keystore路径> <别名> <密码>

为什么需要它：
    高德 / 百度 / 腾讯都要「包名 + 签名 SHA1」才能用 key。
    而**调试版和发布版的 SHA1 不一样**——
    同一个 key 在调试包上能跑、在发布包上跑不了（或者反过来），
    是这类接入最常见的坑。

它算的是**签名证书的 SHA1 指纹**，
跟用这个证书签出来的 APK 里的签名是同一个值，
所以申请平台时填这个就行。

需要 JDK（keytool 随 JDK 一起装）。
"""
from __future__ import annotations

import argparse
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

#: Android SDK 默认的调试签名。
DEBUG_KEYSTORE = "debug.keystore"
DEBUG_ALIAS = "androiddebugkey"
DEBUG_PASSWORD = "android"

_SHA1_RE = re.compile(r"SHA1:\s*([0-9A-Fa-f:]{40,})")


def _keytool() -> str | None:
    """找 keytool。"""
    found = shutil.which("keytool")
    if found:
        return found
    java_home = os.environ.get("JAVA_HOME")
    if java_home:
        candidate = Path(java_home) / "bin" / "keytool"
        if candidate.exists():
            return str(candidate)
    # Windows 上常见的 JDK 位置
    for base in ("C:/Program Files/Java", "C:/Program Files/Eclipse Adoptium",
                 "E:/JDK17", "E:/nvm"):
        p = Path(base)
        if not p.exists():
            continue
        for child in sorted(p.glob("*/bin/keytool.exe")):
            return str(child)
        for child in sorted(p.glob("bin/keytool.exe")):
            return str(child)
    return None


def _debug_keystore_path() -> Path | None:
    home = Path(os.environ.get("ANDROID_SDK_HOME")
                or os.environ.get("ANDROID_USER_HOME")
                or Path.home())
    candidate = home / ".android" / DEBUG_KEYSTORE
    if candidate.exists():
        return candidate
    # 老位置：ANDROID_SDK_ROOT/.android
    sdk = os.environ.get("ANDROID_SDK_ROOT") or os.environ.get("ANDROID_HOME")
    if sdk:
        candidate = Path(sdk) / ".android" / DEBUG_KEYSTORE
        if candidate.exists():
            return candidate
    return None


def sha1_of_keystore(keystore: Path, alias: str, password: str) -> str | None:
    """从 keystore 里取出 SHA1 指纹。"""
    tool = _keytool()
    if tool is None:
        print("  ! 找不到 keytool（要装 JDK）")
        return None
    cmd = [tool, "-list", "-v", "-keystore", str(keystore),
           "-alias", alias, "-storepass", password]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=60)
    except Exception as exc:   # noqa: BLE001
        print(f"  ! keytool 跑失败：{exc}")
        return None
    blob = (proc.stdout or "") + (proc.stderr or "")
    m = _SHA1_RE.search(blob)
    if not m:
        print("  ! 没在输出里找到 SHA1（keystore 路径 / 别名 / 密码错了吧？）")
        return None
    return m.group(1).upper()


def main() -> int:
    ap = argparse.ArgumentParser(description="算 Android 签名 SHA1")
    ap.add_argument("--debug", action="store_true", help="只算调试版")
    ap.add_argument("--release", nargs=3, metavar=("KEYSTORE", "ALIAS", "PASSWORD"),
                    help="发布版：keystore 路径、别名、密码")
    args = ap.parse_args()

    print("== 调试版 ==")
    ks = _debug_keystore_path()
    if ks is None:
        print("  ! 没找到 debug.keystore")
        print("    （先在 Android Studio 里跑一次，SDK 才会生成它）")
    else:
        print(f"  keystore: {ks}")
        sha = sha1_of_keystore(ks, DEBUG_ALIAS, DEBUG_PASSWORD)
        if sha:
            print(f"  SHA1: {sha}")
            print("  填到高德 / 百度 / 腾讯的控制台里")
            print("  （三家都可以填同一个 SHA1，但**包名要各自填对**）")

    if args.release:
        print("== 发布版 ==")
        path = Path(args.release[0])
        if not path.exists():
            print(f"  ! 找不到 {path}")
            return 1
        sha = sha1_of_keystore(path, args.release[1], args.release[2])
        if sha:
            print(f"  SHA1: {sha}")
    elif not args.debug:
        print("== 发布版 ==")
        print("  没给参数，跳过。")
        print("  用法：python tools/android_sha1.py --release <keystore> <别名> <密码>")
        print("  注意：**密码会出现在命令行里**，别在共享机器上这么干。")

    print("——")
    print("包名（applicationId）也要跟平台申请时填的一致。")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
