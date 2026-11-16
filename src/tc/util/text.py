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


def overlap_ratio(a: str, b: str) -> float:
    """a 相对 b 的 2-gram 覆盖度，取值 0..1。"""
    ga, gb = char_bigrams(a), char_bigrams(b)
    if not gb:
        return 0.0
    return len(ga & gb) / len(gb)


def content_hash(text: str, length: int = 8) -> str:
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:length]
