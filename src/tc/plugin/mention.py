# -*- coding: utf-8 -*-
"""@ 唤起。

在群聊里，AI 是**在场**的一个角色，不是唯一对话方。
于是有两个必须分清的状态：
    - **被唤起**：用户 @ 了它，它该回应；
    - **在场**：用户说的是给别人听的，它不该插话。

这一层只做一件事：把「有没有被唤起」这件事**在代码里判定清楚**，
不交给模型判断。原因和隔离同源——
「模型看到了但忍住不说」不可靠，「模型没看到但说了」更糟。

判定规则（为什么是这三条）：
    1. 名字前面不能是「词字符」。
       否则 `abc@第三把椅子`（邮箱）、`a@b` 会误命中。
    2. 名字后面不能是「词字符」。
       否则 `@第三把椅子们` 会命中「第三把椅子」——
       中文没有词边界，只能靠左右字符判断。
    3. 只认前缀 + 完整名字，不做模糊匹配。
       否则「@三把椅子」也会命中，唤起变得不可预测。

名字内部允许空格（「第三 把椅子」也算），
因为用户打字时可能随手加空格——这不算模糊匹配，是同一个名字的排版差异。

中文字符的判定不能只用 `isalnum()`——
「椅」不是字母，所以要单独判 CJK 码位。
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class Mention:
    """一次 @ 唤起的结果。"""

    matched: bool = False
    name: str = ""        # 命中的名字（不含 @）
    text: str = ""        # 去掉称呼之后的正文
    start: int = -1       # 称呼在原文中的位置
    end: int = -1
    alias: bool = False   # 命中的是别名而不是主名

    def __bool__(self) -> bool:
        return self.matched


@dataclass
class MentionSpec:
    """怎么算「@ 到它了」。

    names   主名与别名。
    prefix  唤起前缀，默认 @。想让「小椅」也能唤起就把前缀设为空。
    """

    names: tuple[str, ...] = ("第三把椅子",)
    aliases: tuple[str, ...] = ()
    prefix: str = "@"
    case_sensitive: bool = False
    strip_trailing_punct: bool = True

    @property
    def all_names(self) -> tuple[str, ...]:
        return tuple(n for n in (tuple(self.names) + tuple(self.aliases)) if n)

    # ---------- 判定 ----------

    def detect(self, text: str) -> Mention:
        """找出 @称呼，并给出去掉称呼后的正文。"""
        if not text:
            return Mention()
        best: Mention | None = None
        for name in self.all_names:
            for m in self._pattern(name).finditer(text):
                if not self._boundaries_ok(text, m.start(), m.end()):
                    continue
                alias = name not in self.names
                if best is None or m.start() < best.start:
                    best = Mention(matched=True, name=name, text="",
                                   start=m.start(), end=m.end(), alias=alias)
                break
        if best is None:
            return Mention(text=text)
        best.text = self._strip(text, best.start, best.end)
        return best

    def _pattern(self, name: str) -> re.Pattern:
        """名字编译成正则：字符之间允许有空格。"""
        body = r"\s*".join(re.escape(ch) for ch in name)
        flags = 0 if self.case_sensitive else re.IGNORECASE
        return re.compile(re.escape(self.prefix) + body, flags)

    def _boundaries_ok(self, text: str, start: int, end: int) -> bool:
        before = text[start - 1] if start > 0 else ""
        after = text[end] if end < len(text) else ""
        if before and _is_word_char(before):
            return False
        if after and _is_word_char(after):
            return False
        return True

    def _strip(self, text: str, start: int, end: int) -> str:
        body = (text[:start] + " " + text[end:]) if end < len(text) \
            else text[:start]
        if self.strip_trailing_punct:
            # 去掉称呼后面紧跟的冒号、逗号、空格——
            # 「@第三把椅子：帮我记一下」里的冒号只是分隔符。
            body = re.sub(r"^[\s:：,，、。.!?！？]+", "", body)
            body = re.sub(r"[\s:：,，、。.!?！？]+$", "", body)
        # 剥掉称呼会在原处留个空隙，两个空格并成一个。
        body = re.sub(r"[ \t]{2,}", " ", body)
        return body.strip()


def _is_word_char(ch: str) -> bool:
    """是不是「词字符」。

    中文要用 `isalnum()` 判断是错的——「椅」不是字母，
    所以要单独判 CJK 码位。
    """
    if ch.isalnum() or ch == "_":
        return True
    cp = ord(ch)
    return (
        0x4E00 <= cp <= 0x9FFF        # 基本汉字
        or 0x3400 <= cp <= 0x4DBF     # 扩展 A
        or 0xF900 <= cp <= 0xFAFF     # 兼容表意文字
        or 0x20000 <= cp <= 0x2A6DF   # 扩展 B–F
        or 0x3040 <= cp <= 0x30FF     # 日文假名
        or 0xAC00 <= cp <= 0xD7AF     # 韩文
    )
