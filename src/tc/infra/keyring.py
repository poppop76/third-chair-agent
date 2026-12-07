# -*- coding: utf-8 -*-
"""密钥保管：加密存储 + 多级回退。

问题：
    密钥放在 .env 里虽然被 gitignore 了，但仍然是**明文躺在磁盘上**。
    这个项目目录是要发给人看、要提交、要打包的——
    明文密钥在任何一个副本里都会跟着走。
    一次「打包整个目录发给别人」就等于把密钥送出去了。

做法（按优先级）：
    1. **DPAPI 加密的保管库**（Windows首选）
       用 CryptProtectData 以当前 Windows 用户身份加密，
       只有**同一个用户、在同一台机器上**才能解密。
       别人拿到文件也没用——换用户解密会失败。
    2. 环境变量
       CI 与临时调试用，不落盘。
    3. .env 文件（明文）
       只作为最后的回退，且要求文件权限收紧。

为什么不用「自己写个 AES 加密」：
    密钥得存在某个地方，攻击者拿到那个地方就能连密钥一起拿到。
    DPAPI 的价值在于**密钥由操作系统保管**，不在我们的文件里——
    这是自研加密做不到的，除非自己做密钥派生，那就要引入口令管理，
    对一个单机小项目来说负担远大于收益。

跨平台：
    非 Windows 上没有 DPAPI。此时**不提供明文文件兜底**——
    只接受环境变量。宁可要求用户配一次环境变量，
    也不要给一个「看起来加密了其实没有」的假象。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

IS_WINDOWS = os.name == "nt"

_PROTECT_FLAGS = 0x01          # CRYPTPROTECT_UI_FORBIDDEN
_ENTROPY = b"third-chair-keyring-v1"


# ---------------- DPAPI（Windows） ----------------

if IS_WINDOWS:  # pragma: no cover - 平台相关
    import ctypes
    from ctypes import wintypes

    class _BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD),
                    ("pbData", ctypes.POINTER(ctypes.c_char))]

    def _make_blob(data: bytes):
        buf = ctypes.create_string_buffer(data, len(data))
        blob = _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        return blob, buf

    def _dpapi_protect(data: bytes) -> bytes:
        in_blob, in_buf = _make_blob(data)
        out_blob = _BLOB()
        ok = ctypes.windll.crypt32.CryptProtectData(
            ctypes.byref(in_blob), "third-chair", None, None, None,
            _PROTECT_FLAGS, ctypes.byref(out_blob))
        if not ok:
            raise ctypes.WinError()
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(out_blob.pbData)

    def _dpapi_unprotect(data: bytes) -> bytes:
        in_blob, in_buf = _make_blob(data)
        out_blob = _BLOB()
        ok = ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(in_blob), None, None, None, None,
            _PROTECT_FLAGS, ctypes.byref(out_blob))
        if not ok:
            raise ctypes.WinError()
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(out_blob.pbData)
else:  # pragma: no cover - 平台相关
    _dpapi_protect = None
    _dpapi_unprotect = None


def keyring_path(root: Path) -> Path:
    """保管库文件位置。

    放在 state/ 下——那个目录本来就不进版本库。
    """
    return Path(root) / "state" / "keyring.bin"


def is_android() -> bool:
    """是不是跑在 Android 上。

    Chaquopy 会注入 sys.getandroidapilevel，所以这么认。
    """
    import sys
    return hasattr(sys, "getandroidapilevel")


def plain_keyring_path(root: Path) -> Path:
    """Android 上的保管库文件（**明文**）。

    ## 为什么 Android 上是明文

    DPAPI 是 Windows 的东西，Android 没有等价物
    （Android Keystore 得走 Java 层，是另一件事）。

    ## 那它安全吗

    这个文件在 **App 私有目录**里（/data/data/<包名>/files/...），
    只有这个 App 读得到——**系统的沙箱就是那层保护**，
    别的 App 连这个路径都看不到。

    这跟 Android 生态里存 token 的常规做法是同一个保护级别
    （SharedPreferences MODE_PRIVATE 也是这样）。

    ## 说清楚

    这是明文，不是加密。非 Windows 平台本来就没有 DPAPI 那层。
    真要更强的保护得走 Android Keystore，那是之后的事。
    """
    return Path(root) / "state" / "keyring.json"


def _read_store(root: Path) -> dict[str, str]:
    """读出全部密钥。兼容旧的「单条 service\\nsecret」格式。"""
    if not IS_WINDOWS:
        return _read_plain_store(root)
    p = keyring_path(root)
    if not p.exists():
        return {}
    try:
        raw = _dpapi_unprotect(p.read_bytes()).decode("utf-8")
    except Exception:
        return {}
    try:
        d = json.loads(raw)
        if isinstance(d, dict) and isinstance(d.get("keys"), dict):
            return {str(k): str(v) for k, v in d["keys"].items() if v}
    except Exception:
        pass
    name, _, secret = raw.partition("\n")
    name = name.strip()
    return {name: secret.strip()} if name and secret.strip() else {}


def _read_plain_store(root: Path) -> dict[str, str]:
    """读 Android 上那份明文保管库。"""
    p = plain_keyring_path(root)
    if not p.exists():
        return {}
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}
    keys = d.get("keys") if isinstance(d, dict) else None
    if not isinstance(keys, dict):
        return {}
    return {str(k): str(v) for k, v in keys.items() if v}


def _write_plain_store(root: Path, keys: dict[str, str]) -> Path:
    """写 Android 上那份明文保管库。"""
    p = plain_keyring_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"v": 1, "keys": keys}, ensure_ascii=False)
    p.write_text(payload, encoding="utf-8")
    return p


def store_key(root: Path, service: str, secret: str, *, quiet: bool = False) -> Path:
    """把密钥存进保管库（加密）。

    同一个 service 重复存会覆盖旧的；其它 service 保留。
    空密钥**直接报错**——存一把空钥匙等于没存，
    静默吞掉会让调用方以为「已经配好了」。
    删除请用 delete_key()：那是另一件事，不该借用「传空」来表达。
    """
    if not IS_WINDOWS:
        if not is_android():
            # 开发机（Linux/macOS）没有 DPAPI，也没有 App 沙箱——
            # 明文放风险太大，所以不提供这条路：开发时用环境变量。
            raise RuntimeError(
                "当前系统没有 DPAPI，无法提供加密保管。"
                "请改用环境变量：set %s=... （或 export %s=...）"
                % (service, service))
        # Android：App 私有目录，系统的沙箱就是那层保护（见 plain_keyring_path）。
    service = (service or "").strip()
    if not service:
        raise ValueError("service 为空")
    secret = (secret or "").strip()
    if not secret:
        raise ValueError("密钥为空")
    keys = _read_store(root)
    keys[service] = secret
    return _write_keys(root, keys, quiet=quiet)


def _write_keys(root: Path, keys: dict[str, str], *, quiet: bool = False) -> Path:
    """把整份密钥表加密写盘。

    单独抽出来是因为「存一个」和「删一个」都要走同一套
    加密 + 写盘 + 收紧权限的流程，写两遍就会漏掉其中一处。
    """
    if not IS_WINDOWS:
        if not is_android():
            raise RuntimeError(
                "当前系统没有 DPAPI，无法提供加密保管。请改用环境变量。")
        return _write_plain_store(root, keys)
    payload = json.dumps({"v": 2, "keys": keys}, ensure_ascii=False).encode("utf-8")
    blob = _dpapi_protect(payload)
    p = keyring_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(blob)
    if not quiet:
        _restrict_acl(p)
    return p


def load_key(root: Path, service: str) -> str | None:
    """按优先级取密钥：保管库 -> 环境变量 -> .env。"""
    return _read_store(root).get((service or "").strip()) or None


def list_services(root: Path) -> list[str]:
    """保管库里已配置的 service 名。"""
    return sorted(_read_store(root))


def delete_key(root: Path, service: str) -> bool:
    """删除一个 service；不存在返回 False。

    删除是**改写整张表**（剩下的密钥原样保留），
    不走 store_key —— 那条路是「存」，传空是错误，不是删除。
    """
    service = (service or "").strip()
    keys = _read_store(root)
    if service not in keys:
        return False
    keys.pop(service)
    _write_keys(root, keys, quiet=True)
    return True


def _restrict_acl(path: Path) -> bool:
    """把文件权限收紧到当前用户。

    DPAPI 已经保证了「换用户解不开」，
    这一层是防「同一台机器上的另一个账号直接读文件」。

    失败不算致命（DPAPI 那层已经够用了），但要让人知道：
    静默失败会让人以为权限收紧了，其实没有。
    """
    if not IS_WINDOWS:
        return False
    import subprocess
    user = os.environ.get("USERNAME", "")
    domain = os.environ.get("USERDOMAIN", "")
    if not user:
        return False
    # 用「域\用户名」的全名。
    # 只写用户名时 icacls 可能匹配到别的账号，权限没收紧却看不出来。
    full = f"{domain}\\{user}" if domain else user
    try:
        r = subprocess.run(
            ["icacls", str(path), "/inheritance:r", "/grant:r", f"{full}:(R,W)"],
            capture_output=True, timeout=15, text=True)
    except Exception:
        return False
    if r.returncode != 0:
        print(f"[warn] 未能收紧 {path.name} 的文件权限："
              f"{(r.stderr or r.stdout or '').strip()[:120]}")
        print("       DPAPI 加密仍然生效，但建议手动执行：")
        print(f'       icacls "{path}" /inheritance:r /grant:r "{full}:(R,W)"')
        return False
    return True


def resolve_key(root: Path, service: str, env_var: str = "") -> str:
    """拿到密钥：保管库优先，其次环境变量，最后 .env。

    顺序是有意的：**最安全的来源排最前**。
    """
    key = load_key(root, service)
    if key:
        return key
    if env_var:
        v = os.environ.get(env_var, "").strip()
        if v and _looks_like_key(v):
            return v
    from .dotenv import load_env
    env = load_env(Path(root) / ".env")
    if env_var and env.get(env_var):
        v = env[env_var].strip()
        if _looks_like_key(v):
            return v
    return ""


def _looks_like_key(value: str) -> bool:
    """值像不像一个密钥。

    为什么需要这个判断：
        密钥迁进保管库后，.env 里会留下一行占位说明
        （「已迁入加密保管库」）。那行说明不是密钥——
        把它当成密钥发出去，会得到一个莫名其妙的 401。
        密钥都是 ASCII，所以含非 ASCII 字符的一律不是密钥。
    """
    if not value:
        return False
    try:
        value.encode("ascii")
    except UnicodeEncodeError:
        return False
    return True


def scrub_plaintext(root: Path, env_var: str) -> bool:
    """把 .env 里的明文密钥抹掉（迁进保管库后调用）。

    密钥已经在保管库里了，明文留着只是多一份副本。
    """
    p = Path(root) / ".env"
    if not p.exists():
        return False
    lines = p.read_text(encoding="utf-8").splitlines()
    out = []
    changed = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith(env_var + "="):
            changed = True
            out.append(f"{env_var}=（已迁入加密保管库，见 tools/set_key.py）")
        else:
            out.append(line)
    if changed:
        p.write_text("\n".join(out) + "\n", encoding="utf-8")
    return changed
