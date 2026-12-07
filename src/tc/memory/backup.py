# -*- coding: utf-8 -*-
"""数据迁移：打包 -> 加密 -> 上传；下载 -> 解密 -> 验证 -> 落回本机。

**服务器只见密文。**

这个模块只管三件事：

    encrypt_bundle   把内容打包成**密文**
    decrypt_bundle   把密文还原成内容（口令错就抛）
    restore_bundle  把内容写回本机各层

它**不知道**云上是什么、也不知道有谁在用——
密文怎么传是宿主的事（见 docs/backend-architecture.md 的 9.2）。

## 加密为什么这么设计

    算法      AES-256-GCM
    密钥      口令经 scrypt 派生（每包独立的盐）
    nonce     每包独立
    AAD       「包里有什么」这串清单

**AAD 绑清单**是这里唯一有点特别的地方：
改了清单（说包里多了一项 / 少了一项），AEAD 标签就验不过，
包直接解不开。这样「包里有啥」这件事也不信云上的，
而是**跟着密文一起被保护**。

## 口令强度

    scrypt N=2^15, r=8, p=1 -> 16MB 内存

比 OWASP 推荐的 N=2^17 低一档，理由：
    · 迁移口令是**用户自己起的**（不是 6 位验证码），强度由用户负责；
    · 密文在云上只停留**几天**（迁移包有有效期）；
    · 手机上 N=2^17 要 128MB 内存，跑不动。

想调高改这里的常量就行（记忆和提醒的成本都在上面）。
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from datetime import datetime, timezone
from typing import Any


# 迁移包的格式标记。版本变了这里也要变——
# 解密时先看它，不认就报错，不要「尽力解析」。
PACK_FORMAT = "third-chair-migration/v1"

# scrypt 参数
SCRYPT_N = 2 ** 15
SCRYPT_R = 8
SCRYPT_P = 1
KEY_LEN = 32          # AES-256
SALT_LEN = 16
NONCE_LEN = 12        # GCM 推荐 96 位（12 字节）

# 可以单独迁移的内容。
#
# 为什么是这六项：
#     memories      记忆条目
#     episodes      聊天（话题段）
#     hints         提示
#     observations  观察数据（行程 / 停留）
#     persona       提示词（性格措辞）
#     permissions   权限（共享开关）
#
# 可整体迁，也可**分项**迁（记忆要、观察数据不要，各选各的）。
MIGRATION_SECTIONS = ("memories", "episodes", "hints",
                      "observations", "persona", "permissions")


class WrongPassphrase(Exception):
    """口令不对，或者密文被动过。

    这两种情况**没法区分**，也不该区分——
    对外都是同一句「口令不对」。
    """


class MissingCrypto(Exception):
    """这台设备上没有加密库，迁移包用不了。

    **为什么会有这个情况**：cryptography 没有 Android 的 wheel，
    Chaquopy 打 APK 时不一定带得上（要现场编译 Rust，很重）。

    所以顶层**不 import** 它——不然一个只有迁移包才用得上的库
    会把整个引擎拖死（真机上就是这么炸的：设备域根本没起来，
    聊天、记忆、调用链全用不了）。

    到真要用迁移包的时候再报这个错。
    """


def _crypto():
    """拿加密库——**用到才 import**。

    见 MissingCrypto 的说明：顶层 import 会拖死整个引擎。
    """
    try:
        from cryptography.exceptions import InvalidTag
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as exc:
        raise MissingCrypto(
            "这台设备上没有加密库，迁移包用不了"
            "（记忆、聊天、其余功能不受影响）"
        ) from exc
    return AESGCM, InvalidTag


def _derive(passphrase: str, salt: bytes) -> bytes:
    """口令 -> 密钥。"""
    return hashlib.scrypt(
        passphrase.encode("utf-8"), salt=salt,
        n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=KEY_LEN,
        maxmem=64 * 1024 * 1024,
    )


def _aad(sections: list[str]) -> bytes:
    """把「带哪几项」绑进密文。

    改了它，AEAD 标签就验不过 —— 「包里有什么」也跟着被保护。
    """
    payload = json.dumps(sorted(str(x) for x in sections),
                         ensure_ascii=False, separators=(",", ":"))
    return payload.encode("utf-8")


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _unb64(text: str) -> bytes:
    try:
        return base64.b64decode(str(text or ""), validate=True)
    except Exception as exc:
        raise WrongPassphrase("密文不是合法的 base64") from exc


def encrypt_bundle(bundle: dict, passphrase: str, *,
                   sections: list[str] | None = None) -> dict:
    """内容 -> 密文包。

    返回的是**可以直接塞进 JSON** 的东西（都是字符串 / 数字）。
    """
    if not passphrase:
        raise ValueError("迁移口令不能为空")
    secs = list(sections if sections is not None else MIGRATION_SECTIONS)
    plain = json.dumps(bundle, ensure_ascii=False, sort_keys=True,
                       separators=(",", ":")).encode("utf-8")
    salt = os.urandom(SALT_LEN)
    nonce = os.urandom(NONCE_LEN)
    AESGCM, _ = _crypto()
    cipher = AESGCM(_derive(passphrase, salt)).encrypt(nonce, plain, _aad(secs))
    return {
        "format": PACK_FORMAT,
        "salt": _b64(salt),
        "nonce": _b64(nonce),
        "ciphertext": _b64(cipher),
        "sections": secs,
        "size_bytes": len(plain),
    }


def decrypt_bundle(package: dict, passphrase: str) -> dict:
    """密文包 -> 内容。

    **口令错就抛 WrongPassphrase**，不返回半个东西。
    """
    if not passphrase:
        raise WrongPassphrase("口令不能为空")
    fmt = str(package.get("format", "") or "")
    if fmt != PACK_FORMAT:
        raise WrongPassphrase(f"不认识的迁移包格式：{fmt!r}")
    try:
        salt = _unb64(package.get("salt", ""))
        nonce = _unb64(package.get("nonce", ""))
        cipher = _unb64(package.get("ciphertext", ""))
    except WrongPassphrase:
        raise
    except Exception as exc:
        raise WrongPassphrase("迁移包缺东西") from exc
    secs = [str(x) for x in (package.get("sections") or MIGRATION_SECTIONS)]
    AESGCM, InvalidTag = _crypto()
    try:
        plain = AESGCM(_derive(passphrase, salt)).decrypt(
            nonce, cipher, _aad(secs))
    except InvalidTag as exc:
        # 标签验不过 = 口令不对，或者密文/清单被动过。
        raise WrongPassphrase("口令不对") from exc
    try:
        return json.loads(plain.decode("utf-8"))
    except Exception as exc:
        raise WrongPassphrase("解出来的东西不是 JSON") from exc


def _parse_dt(value: Any) -> datetime | None:
    """把导出里的时间串还原成 datetime。"""
    s = str(value or "").strip()
    if not s:
        return None
    s = s.replace(" ", "T")
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def restore_bundle(bundle: dict, *, storage, user: str = "A",
                   sections: list[str] | None = None) -> dict:
    """把内容写回本机。

    返回每层恢复了几条。

    为什么**不先清空**：迁移是「搬过去」，不是「覆盖」。
    新设备上可能已经有了一些东西（用户自己建的），清空等于把那些也删了。
    重复的记忆会被存储层**折叠**（同层同 hash 加一次提及），
    这正是我们要的行为——不会搬出两条一模一样的记忆。
    """
    secs = set(sections if sections is not None else MIGRATION_SECTIONS)
    out: dict[str, int] = {}

    # ---- 记忆 ----
    n = 0
    if "memories" in secs:
        # 写回要走**底层 store**：
        #     FileStorage.append 不收 now（时间戳会变成「现在」），
        #     而迁移的意义就是把**当时**的时间也搬过去。
        store = getattr(storage, "store", storage)
        for scope, entries in (bundle.get("memories") or {}).items():
            scope = str(scope)
            for e in entries or []:
                text = str(e.get("text", "") or "")
                if not text:
                    continue
                try:
                    store.append(scope, str(e.get("type", "") or "事件"),
                                 text,
                                 owner=str(e.get("owner", "") or "") or user,
                                 now=_parse_dt(e.get("created_at")),
                                 confirmed=True,
                                 topic=list(e.get("topics") or []) or None)
                except Exception:
                    continue
                n += 1
    out["memories"] = n

    # ---- 聊天（话题段）----
    n = 0
    if "episodes" in secs:
        episodes_store = getattr(storage, "episodes", None)
        if episodes_store is not None:
            for ep in bundle.get("episodes") or []:
                scope = str(ep.get("scope", "") or "private")
                turns = list(ep.get("turns_list") or [])
                for i, t in enumerate(turns):
                    last = (i == len(turns) - 1)
                    try:
                        episodes_store.append_turn(
                            scope,
                            session_id=str(ep.get("session_id", "") or ""),
                            mode=str(t.get("mode", "") or "chat"),
                            user_text=str(t.get("user_text", "") or ""),
                            assistant_text=str(t.get("assistant_text", "") or ""),
                            topic=str(ep.get("topic", "") or ""),
                            closed=bool(ep.get("closed", False)) and last,
                            now=_parse_dt(t.get("at")),
                        )
                        n += 1
                    except Exception:
                        continue
    out["episodes"] = n

    # ---- 提示 ----
    n = 0
    if "hints" in secs:
        hints_pool = getattr(storage, "hints", None)
        if hints_pool is not None:
            from .hint import Hint
            for h in bundle.get("hints") or []:
                try:
                    # **from_json**，不是 from_wire_json：
                    #     wire 那份故意丢掉 basis 与 note（那是给**发件人**看的），
                    #     迁移是把本机的东西搬到本机，这些要留着。
                    hints_pool.add(Hint.from_json(h))
                    n += 1
                except Exception:
                    continue
    out["hints"] = n

    # ---- 观察数据 ----
    n = 0
    if "observations" in secs:
        obs = getattr(storage, "observations", None)
        if obs is not None:
            for day in bundle.get("observations") or []:
                try:
                    from .observation import Daily
                    obs.set_daily(Daily.from_json(day))
                    n += 1
                except Exception:
                    continue
    out["observations"] = n

    # ---- 提示词 / 权限 ----
    # 这两项**不在这一层还原**：它们不住在 storage 上
    # （提示词在 states、权限在 state/device_share.json），
    # 只有 facade 知道怎么读写。facade.import_encrypted 负责。
    out["persona"] = 0
    out["permissions"] = 0

    return out
