"""文本工具：字符 2-gram、句子切分、数字与日期抽取。

中文短文本的关键词兜底不用分词器（立项书 5.1 E3）：
字符 2-gram 对「10 月 25 日」「美术馆」「3000 以内」这类短专名的召回表现接近词级分词，
且零依赖、无词典维护成本。
"""

from __future__ import annotations

import re
from typing import Iterable

_PUNCT = re.compile(r"[\s，。！？；、,.!?;:\"'「」『』（）()\[\]【】…—\-~·]+")
_NUMBER = re.compile(r"\d+(?:[.:/-]\d+)*\s*(?:月|日|年|号|点|块|元|万|%|％)?")
_SENT_END = re.compile(r"[。！？!?；;]")

_STRONG = ("的", "了", "着", "过", "是", "在", "我", "你", "他", "她", "们", "和", "就")


def safe_text(text: str) -> str:
    """把落单的代理字符换成 U+FFFD。

    什么时候会有：**从管道里读进来的输入**按本地代码页解码失败时，
    Python 会用 surrogateescape 留下落单代理（\\udcaf 这种）。
    它们不是合法 Unicode，写 UTF-8 时会抛 UnicodeEncodeError——
    一个坏字节把整轮对话崩掉，这不该发生。

    只换掉落单代理，正常文字一个都不动。
    """
    if not text:
        return ""
    if not any(0xD800 <= ord(ch) <= 0xDFFF for ch in text):
        return text
    return "".join("\ufffd" if 0xD800 <= ord(ch) <= 0xDFFF else ch
                   for ch in text)


def strip_punct(text: str) -> str:
    return _PUNCT.sub("", text)


def char_bigrams(text: str) -> set[str]:
    s = strip_punct(text)
    if len(s) < 2:
        return {s} if s else set()
    return {s[i:i + 2] for i in range(len(s) - 1)}


def sentences(text: str) -> list[str]:
    parts = [p.strip() for p in _SENT_END.split(text) if p.strip()]
    return parts or ([text.strip()] if text.strip() else [])


def avg_sentence_len(text: str) -> float:
    ss = sentences(text)
    if not ss:
        return 0.0
    return sum(len(strip_punct(s)) for s in ss) / len(ss)


def count_occurrences(text: str, needles: Iterable[str]) -> int:
    return sum(text.count(n) for n in needles if n)


def has_number_or_date(text: str) -> bool:
    return bool(_NUMBER.search(text))


def char_grams(text: str) -> set[str]:
    """字符 2-gram **加上**单字。

    为什么要加单字：
        一个字的查询（「猫」），它的 2-gram 集合里只有「猫」自己；
        而「她怕猫」的 2-gram 是 {"她怕", "怕猫"}——**交集永远为空**。
        实测这一条就让哈希嵌入漏掉了「猫」->「她怕猫」、
        「吃饭」->「约好周末一起吃火锅」两组召回。

    char_bigrams 保持原样：泄露审计要的是严格的 n-gram 匹配，
    不能因为加了单字就变得更敏感。
    """
    s = strip_punct(text)
    if not s:
        return set()
    out = {s[i:i + 2] for i in range(len(s) - 1)} if len(s) >= 2 else set()
    out |= set(s)
    return out


def overlap_ratio(a: str, b: str) -> float:
    """a 相对 b 的 2-gram 覆盖度，取值 0..1。"""
    ga, gb = char_grams(a), char_grams(b)
    if not gb:
        return 0.0
    return len(ga & gb) / len(gb)


def content_hash(text: str, length: int = 8) -> str:
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:length]
