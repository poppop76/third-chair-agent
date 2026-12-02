# -*- coding: utf-8 -*-
"""提示的单向通道：A 写 -> B 收。

为什么要「单向」：
    提示的整个价值在于**收件方不知道**。
    收件方如果能翻到发件人的提示文件，那「隐蔽」就没了。

怎么做到单向（而不用服务器）：
    目录按**收件方**分：
        <共享目录>/inbox_A/   <- 写给 A 的（由 B 写）
        <共享目录>/inbox_B/   <- 写给 B 的（由 A 写）
    于是：
        - A 只能从 inbox_A 收（那是 B 写给 A 的）；
        - B 只能从 inbox_B 收（那是 A 写给 B 的）；
        - 谁都读不到**对方发出去、但不是写给自己的**东西——
          因为每个 inbox 里只有**写给这个收件人**的内容。

    也就是说：共享目录里没有任何一份内容是「只有对方看得到」的，
    它是**对称**的——每个人都能看到写给自己的那份，
    但看不到对方写给自己的那份（因为那在自己的 inbox 里，自己写的）。
    等一下——**对方写给自己的那份在自己的 inbox 里**，
    所以自己当然看得到自己写的东西，那本来就是自己的。

    结论：inbox 方案下，**A 读 inbox_A 只能读到 B 写给 A 的**，
    B 读 inbox_B 只能读到 A 写给 B 的。方向是对的。

    剩下的诚实说明：**共享目录本身是双方都能翻的**，
    所以「B 完全不知道」靠的是**程序不读对方的目录**，
    不是文件系统级的隔离。想要真正的单向，得有一个只投递不存储的服务
    （立项书 12 章的形态）。

另一条诚实说明：**投递出去的那一份是减过料的**。
    文件里只有这条提示自己的内容（正文、类别、时间、向量），
    「依据原话里的哪个意思」与审稿结论**不发出去**——
    那些是发件人自己的东西，收件方拿到就等于拿到了对方的原话意思。
    见 Hint.to_wire_json。
"""

from __future__ import annotations

import json
from pathlib import Path

from ..infra.atomicio import atomic_write_json
from ..core.protocol import PRIVATE
from .hint import Hint, HintPool


class HintChannel:
    """A -> B 的单向提示通道（共享目录 / 同步盘）。

    root=None 时走内存邮箱（测试与内存后端用）。
    """

    def __init__(self, root: Path | str | None = None, me: str = "A",
                 pool: HintPool | None = None,
                 mailbox: dict | None = None) -> None:
        self.root = Path(root) if root is not None else None
        self.me = me
        self.pool = pool
        # 内存邮箱：{收件方: {提示 id: Hint}}。
        # 按**收件方**分格——跟目录版一个道理：
        # 谁发出来的，格子名就是收件人，方向天然不会乱。
        self.mailbox = mailbox if mailbox is not None else (
            {} if self.root is None else None)
        if self.root is not None:
            self.root.mkdir(parents=True, exist_ok=True)

    @property
    def other(self) -> str:
        return "B" if self.me == "A" else "A"

    # ---------- 目录 ----------
    def out_dir(self) -> Path:
        """我发出去的东西 -> 写给对方收件的目录。"""
        assert self.root is not None
        return self.root / f"inbox_{self.other}"

    def in_dir(self) -> Path:
        """我收进来的东西 -> 对方写给我的那个目录。"""
        assert self.root is not None
        return self.root / f"inbox_{self.me}"

    # ---------- 发 ----------
    def send(self, hint: Hint):
        """把提示投递给收件方。

        返回投递位置（文件路径），内存模式下返回 None。
        """
        if self.root is None:
            self.mailbox.setdefault(hint.to_user, {})[hint.id] = hint
            return None
        d = self.out_dir()
        d.mkdir(parents=True, exist_ok=True)
        # 与提示池同布局：按月分目录，时间维度一致。
        m = (hint.created_at or "")[:7]
        if len(m) != 7 or not m[4] == "-":
            m = "unknown"
        d = d / m
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{hint.id}.json"
        # 发出去的是**减过料**的那一份（见 Hint.to_wire_json）：
        # 依据与审稿结论留在发件人自己这边，不跟着走。
        atomic_write_json(f, hint.to_wire_json())
        return f

    # ---------- 撤 ----------
    def retract(self, hint_id: str) -> bool:
        """撤回一条**还没被对方收走**的提示。

        撤不撤得掉，看对方收走了没有：
        同步盘上那份还在 -> 撤得掉；
        对方已经收进池子 -> 撤不回来（它已经在对方机器上了）。

        诚实地返回「撤掉了几处」，不假装能全撤。
        """
        if self.root is None:
            n = 0
            for items in self.mailbox.values():
                if items.pop(hint_id, None) is not None:
                    n += 1
            return n > 0
        n = 0
        for d in (self.root / "inbox_A", self.root / "inbox_B"):
            f = d / f"{hint_id}.json"
            try:
                if f.exists():
                    f.unlink()
                    n += 1
            except OSError:
                pass
        return n > 0

    # ---------- 收 ----------
    def receive(self, pool: HintPool | None = None,
                me: str | None = None) -> list[Hint]:
        """把对方写给我的提示收进池子。

        收进来的文件**不删**（对方可能还在写），
        靠「池子里已经有这个 id」去重。
        """
        target = pool or self.pool
        if target is None:
            return []
        # me 可以显式指定：编排层按**这一次请求的身份**收，
        # 而不是按通道自己的默认身份——两者不一致时以请求为准。
        who = me or self.me
        # 收件方是**人名**（A / B），不是层名——
        # 提示池按收件方分目录：memories/hints/<收件方>/。
        scope = who
        got: list[Hint] = []
        if self.root is None:
            for h in list((self.mailbox.get(scope) or {}).values()):
                if target.has(scope, h.id):
                    continue
                target.add(h)
                got.append(h)
            return got
        d = self.in_dir()
        if not d.exists():
            return []
        for f in sorted(d.glob("*.json")):
            try:
                h = Hint.from_wire_json(
                    json.loads(f.read_text(encoding="utf-8")))
            except Exception:
                continue
            if not h.id or h.to_user != scope:
                continue
            if target.has(scope, h.id):
                continue
            target.add(h)
            got.append(h)
        return got
