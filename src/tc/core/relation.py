# -*- coding: utf-8 -*-
"""src/tc/core/relation.py：成员身份与关系匹配绑定。

**为什么是邀请码/二维码，不是「选 A 方 / B 方」**

    「A 方 / B 方」是一个**实现细节**被当成了产品概念。
    真实的产品里，用户不该被问「你是 A 还是 B」——
    他只知道「我」和「TA」。

    正确的建立方式：
        1. 装上 App -> 自动得到一个**成员标识**（member id），什么都不用选
        2. 点「邀请 TA」-> 得到一个**邀请码**（或同一个码的二维码）
        3. TA 扫码或输入 -> 发起绑定
        4. **双方各自确认** -> 绑定成立

    第 4 步不能省：单向扫码就绑定 = 任何人都能冒充 TA。

**两个人之间靠绑定，不靠选择**

    绑定后双方拿到的是各自的成员标识（member id），
    比如 ``u_7f3a2b`` 与 ``u_zz91kd``。
    关系 id 由双方标识派生，**两端算出来一样**——
    这样提示通道、共同记忆的命名空间才对得上。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..infra.atomicio import atomic_write_json

# 邀请码长度。
#
# 为什么是 8 位：异地恋的现实场景是**微信里发一串码**，
# 太长会被截断、不好念；太短会被枚举。
# 8 位 base32 ≈ 40 bit，配合时效与尝试次数限制够用。
INVITE_LEN = 8

# 邀请码有效期（秒）。默认 24 小时。
#
# 为什么要有时效：
#     邀请码会经过聊天软件转发、截图、缓存。
#     一张截图在半年后仍然可用，就成了隐患。
INVITE_TTL_S = 24 * 3600

# 同一台机器上允许的绑定尝试次数上限（防本地暴力枚举）。
INVITE_MAX_ATTEMPTS = 10

# 成员标识前缀。看得见前缀是为了让人一眼认出「这是个标识」，
# 而不是随机噪声。
MEMBER_PREFIX = "u_"

# 邀请码字符集：去掉 0/O/1/I/L 这些容易读错的。
_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def _now() -> int:
    return int(time.time())


def new_member_id() -> str:
    """生成一个新的成员标识。

    用 CSPRNG 而不是生日、姓名、性别：
    那些既容易被猜到，又等于「让用户选一个身份」——
    我们要的是**没有身份可选**，只有一台机器一个标识。
    """
    return MEMBER_PREFIX + secrets.token_hex(5)     # u_ + 10 位 hex


def new_invite_code() -> str:
    """生成一个邀请码。"""
    return "".join(secrets.choice(_ALPHABET) for _ in range(INVITE_LEN))


def derive_relation_id(member_a: str, member_b: str) -> str:
    """由双方成员标识派生关系 id。

    **两端算出来必须一样**：把两个 id 排序后拼接再哈希。
    顺序无所谓，是为了让 A 算出来的和 B 算出来的一致。
    """
    a, b = sorted([str(member_a), str(member_b)])
    digest = hashlib.sha256(f"{a}|{b}".encode("utf-8")).hexdigest()
    return "rel_" + digest[:16]


def code_digest(code: str) -> str:
    """邀请码的摘要。

    状态文件里存摘要而不是明文：
    即使状态文件被复制出去，邀请码也**不能直接用**。
    """
    return hashlib.sha256(f"tc-invite:{code}".encode("utf-8")).hexdigest()


@dataclass
class Invite:
    """一个待使用的邀请码。

    ``code`` 只活在内存里（生成的那一刻返回一次），
    ``digest`` 是**独立字段**——
    早先把它做成 ``code`` 的派生属性，
    结果从磁盘读回来时 code 是空的、摘要也跟着空了，
    重启之后码就再也校验不了。
    """

    code: str = ""               # 明文，只在内存里
    digest: str = ""             # 摘要，落盘
    created_at: int = 0
    expires_at: int = 0
    attempts: int = 0
    state: str = "issued"        # issued | consumed | expired
    used_by: str = ""            # 使用者的成员标识
    used_at: int = 0

    def expired(self, now: int | None = None) -> bool:
        now = now if now is not None else _now()
        return self.expires_at > 0 and now >= self.expires_at

    def usable(self, now: int | None = None) -> bool:
        now = now if now is not None else _now()
        return self.state == "issued" and not self.expired(now)

    def to_json(self) -> dict[str, Any]:
        return {
            "digest": self.digest,           # **不存明文**
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "attempts": self.attempts,
            "state": self.state,
            "used_by": self.used_by,
            "used_at": self.used_at,
        }

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> "Invite":
        return cls(
            code="",                      # 明文不落盘
            digest=str(d.get("digest") or d.get("code_digest") or ""),
            created_at=int(d.get("created_at", 0) or 0),
            expires_at=int(d.get("expires_at", 0) or 0),
            attempts=int(d.get("attempts", 0) or 0),
            state=str(d.get("state", "issued")),
            used_by=str(d.get("used_by", "")),
            used_at=int(d.get("used_at", 0) or 0),
        )


@dataclass
class Relation:
    """关系绑定状态。"""

    state: str = "unbound"        # unbound | pending | bound
    my_id: str = ""
    peer_id: str = ""
    relation_id: str = ""
    bound_at: int = 0
    invite: Invite | None = None
    # 对方发起的绑定请求（我还没确认）
    pending_peer_id: str = ""
    pending_relation_id: str = ""
    pending_at: int = 0

    @property
    def bound(self) -> bool:
        return self.state == "bound" and bool(self.peer_id)

    def to_json(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "my_id": self.my_id,
            "peer_id": self.peer_id,
            "relation_id": self.relation_id,
            "bound_at": self.bound_at,
            "invite": self.invite.to_json() if self.invite else None,
            "pending_peer_id": self.pending_peer_id,
            "pending_relation_id": self.pending_relation_id,
            "pending_at": self.pending_at,
        }

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> "Relation":
        inv = d.get("invite")
        return cls(
            state=str(d.get("state", "unbound")),
            my_id=str(d.get("my_id", "")),
            peer_id=str(d.get("peer_id", "")),
            relation_id=str(d.get("relation_id", "")),
            bound_at=int(d.get("bound_at", 0) or 0),
            invite=Invite.from_json(inv) if isinstance(inv, dict) else None,
            pending_peer_id=str(d.get("pending_peer_id", "")),
            pending_relation_id=str(d.get("pending_relation_id", "")),
            pending_at=int(d.get("pending_at", 0) or 0),
        )


class RelationStore:
    """成员身份与关系绑定的持久化。

    落在 ``state/relation.json``（运行态，不进记忆层）——
    它是**关系凭据**，不是记忆。
    """

    def __init__(self, state_dir: Path | str) -> None:
        self.state_dir = Path(state_dir)
        self.path = self.state_dir / "relation.json"

    # ---------- 读 ----------

    def load(self) -> Relation:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            raw = {}
        rel = Relation.from_json(raw if isinstance(raw, dict) else {})
        if not rel.my_id:
            rel.my_id = new_member_id()
            self.save(rel)
        return rel

    def save(self, rel: Relation) -> Relation:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.path, rel.to_json())
        return rel

    # ---------- 邀请 ----------

    def issue_invite(self, rel: Relation | None = None,
                     *, ttl_s: int | None = INVITE_TTL_S) -> tuple[Relation, str]:
        """生成一个邀请码。返回 (关系状态, 邀请码明文)。

        明文**只在这一次返回**——状态文件里只存摘要。
        """
        rel = rel or self.load()
        code = new_invite_code()
        now = _now()
        ttl = INVITE_TTL_S if ttl_s is None else int(ttl_s)
        rel.invite = Invite(code=code, digest=code_digest(code),
                            created_at=now,
                            expires_at=now + ttl, state="issued")
        rel.state = "pending" if rel.state == "unbound" else rel.state
        self.save(rel)
        return rel, code

    def invite_payload(self, code: str) -> dict[str, Any]:
        """二维码的内容。

        两种载体，**同一个码**：
            - 二维码里放一个 URL（扫码直接跳）
            - 文本里放纯码（微信里粘贴更省事）

        为什么两种都要：
            异地恋的现实场景是**微信里发消息**，
            纯文本比二维码更容易被复制、被念出来。
        """
        return {
            "code": code,
            "uri": f"thirdchair://join?code={code}",
            "hint": "在对方 App 里输入这串码，或直接扫二维码",
        }

    def redeem_invite(self, code: str, *, peer_id: str,
                      rel: Relation | None = None) -> Relation:
        """对方把邀请码送来了（**在发行方这边调用**）。

        这**不是**绑定完成——它只是「对方表明了身份」。
        真正的绑定要等**我方确认**（见 accept_pending）。

        为什么要双向确认：
            单向扫码就绑定 = 任何人都能冒充 TA。
            这一步是整个绑定流程里唯一防冒充的地方。

        码的正确性用**摘要**比对（``hmac.compare_digest``），
        所以即使进程重启、状态文件里只剩摘要，校验照样成立——
        明文从一开始就不落盘。
        """
        rel = rel or self.load()
        if rel.bound:
            raise ValueError("已经绑定过了")
        code = (code or "").strip().upper()
        inv = rel.invite
        if inv is None or not inv.digest:
            raise ValueError("当前没有待使用的邀请码")
        if not hmac.compare_digest(inv.digest, code_digest(code)):
            inv.attempts += 1
            if inv.attempts > INVITE_MAX_ATTEMPTS:
                inv.state = "expired"
            self.save(rel)
            if inv.attempts > INVITE_MAX_ATTEMPTS:
                raise ValueError("尝试次数过多，这个邀请码已作废")
            raise ValueError("邀请码不对")
        if not inv.usable():
            raise ValueError("邀请码已过期或已被使用")
        if not peer_id:
            raise ValueError("缺少对方标识")
        rel.pending_peer_id = peer_id
        rel.pending_relation_id = derive_relation_id(rel.my_id, peer_id)
        rel.pending_at = _now()
        inv.state = "consumed"
        inv.used_by = peer_id
        inv.used_at = _now()
        self.save(rel)
        return rel

    def bind_to(self, *, peer_id: str, relation_id: str = "",
                rel: Relation | None = None) -> Relation:
        """对方写入「绑定已成立」的结果。

        对方不需要自己校验码——那是发行方的事。
        对方只需要**接受发行方返回的关系 id**，
        然后把它记下来（这样两边的关系 id 才一致）。
        """
        rel = rel or self.load()
        if not peer_id:
            raise ValueError("缺少对方标识")
        rel.peer_id = peer_id
        rel.relation_id = relation_id or derive_relation_id(rel.my_id, peer_id)
        rel.state = "bound"
        rel.bound_at = _now()
        rel.pending_peer_id = ""
        rel.pending_relation_id = ""
        rel.pending_at = 0
        rel.invite = None
        self.save(rel)
        return rel

    def accept_pending(self, rel: Relation | None = None) -> Relation:
        """我方确认对方的绑定请求 -> 绑定成立。"""
        rel = rel or self.load()
        if not rel.pending_peer_id:
            raise ValueError("没有待确认的绑定请求")
        peer = rel.pending_peer_id
        rel.peer_id = peer
        rel.relation_id = rel.pending_relation_id or derive_relation_id(
            rel.my_id, peer)
        rel.state = "bound"
        rel.bound_at = _now()
        rel.pending_peer_id = ""
        rel.pending_relation_id = ""
        rel.pending_at = 0
        rel.invite = None
        self.save(rel)
        return rel

    def reject_pending(self, rel: Relation | None = None) -> Relation:
        """我方拒绝对方的绑定请求。"""
        rel = rel or self.load()
        rel.pending_peer_id = ""
        rel.pending_relation_id = ""
        rel.pending_at = 0
        if rel.state == "pending" and not rel.bound:
            rel.state = "unbound"
        self.save(rel)
        return rel

    def unbind(self, rel: Relation | None = None) -> Relation:
        """解除绑定。**不删任何记忆**——记忆是用户的，不是关系的。"""
        rel = rel or self.load()
        rel.state = "unbound"
        rel.peer_id = ""
        rel.relation_id = ""
        rel.bound_at = 0
        rel.invite = None
        rel.pending_peer_id = ""
        rel.pending_relation_id = ""
        rel.pending_at = 0
        self.save(rel)
        return rel
