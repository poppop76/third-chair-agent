# -*- coding: utf-8 -*-
"""结构化输出的行式协议。

为什么不用 JSON Schema 当唯一格式：
    MiniMax 的 OpenAI 兼容接口**不支持** response_format（json_object 与
    json_schema 都被忽略，返回的是普通文本）。而各家模型对 JSON 的支持程度不一，
    行式协议是唯一到处都能用的格式。

行式协议长这样：
    A.feeling: 听起来有点委屈
    A.need: 想被认真听见
    B.feeling: 可能有点紧绷
    B.need: 想被好好听见

解析规则：
    - 允许点号前缀表达嵌套键（"A.feeling"）
    - 键必须出现在目标 schema 里，否则丢弃
    - 值按 schema 声明的类型转换；转不了就丢弃，**绝不猜**
    - 先剥离思维链块

「绝不猜」是这里最重要的一条：
    模型把提示词里的说明当输出回显时，
    "exit_intent: 是否表达了「不想说了」这类停止意图。" 会被读成 True，
    于是每一次发言都被判定成「用户想结束对话」。
    猜出来的布尔值会让整条判定链路失真，比解析失败危险得多。
"""

from __future__ import annotations

import math
import re

# 思维链的标签在各家模型上不统一：
#    <think>...</think>          标准写法
#    <think>...</think>         MiniMax 某些版本带 mm: 前缀
#    </think>                   还会夹一个零宽字符（U+200B）
# 所以闭合标签**不能按字面匹配**——实测漏掉它时，
# 用户会直接看到「</think>我先不急着给答案」这种东西。
_THINK_CLOSE = r"</[^<>]{0,16}?think[^<>]{0,16}?>"
_THINK_RE = re.compile(r"<think\b[^>]*>.*?" + _THINK_CLOSE, re.S | re.I)
_THINK_OPEN_RE = re.compile(r"<think\b[^>]*>.*\Z", re.S | re.I)
# 落单的闭合标签（开标签被别的逻辑吃掉了，或者模型只写了闭合那半截）
_THINK_STRAY_CLOSE_RE = re.compile(_THINK_CLOSE, re.I)

_KV_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_.\-]*)\s*[:：]\s*(.*?)\s*$")

TRUE_TOKENS = frozenset({"true", "yes", "是", "1", "y", "on"})
FALSE_TOKENS = frozenset({"false", "no", "否", "0", "n", "off"})

# 内部哨兵：表示「这个值按 schema 转不了」
_DROP = object()


def strip_think(text: str) -> str:
    """剥离推理模型的思维链。

    MiniMax-M3 / DeepSeek-R1 这类模型每次回复前都有 <think>...</think>，
    它既不是给用户看的内容，也会把结构化输出顶到 JSON 之外。
    """
    if not text:
        return ""
    out = _THINK_RE.sub("", text)
    out = _THINK_OPEN_RE.sub("", out)
    out = _THINK_STRAY_CLOSE_RE.sub("", out)
    return out.strip()


def parse_kv_lines(text: str, allowed: set[str] | None = None,
                   *, include_think: bool = False) -> dict:
    """把行式协议解析成「点号路径 -> 原始字符串」。

    allowed 给出目标 schema 允许的键（点号形式，如 "A.feeling"）。
    不在白名单里的键直接丢弃——模型的解释性文字不该混进结构化输出。

    include_think=False 时先剥掉 <think>...</think>。
    include_think=True 时保留它——推理模型有时**把答案写在思维链里**
    （实测 MiniMax-M3 会先在 <think> 里用四行格式起草，然后 </think> 之后
    什么都不输出）。这时只剥思维链会把答案一起丢掉。

    同一个键出现多次时，**后出现的覆盖先出现的**：
    思维链里的草稿在前，正式答案在后，后者才是要的那个。
    """
    if not text:
        return {}
    if not include_think:
        text = strip_think(text)
    out: dict[str, str] = {}
    for raw in text.splitlines():
        m = _KV_RE.match(raw)
        if not m:
            continue
        key, val = m.group(1), m.group(2)
        if not val:
            continue
        if allowed is not None and key not in allowed:
            continue
        out[key] = val
    return out


def nested(d: dict) -> dict:
    """把点号键还原成嵌套字典：{"A.feeling": x} -> {"A": {"feeling": x}}"""
    out: dict[str, object] = {}
    for k, v in d.items():
        if "." in k:
            head, tail = k.split(".", 1)
            out.setdefault(head, {})
            if isinstance(out[head], dict):
                out[head][tail] = v
        else:
            out[k] = v
    return out


def hint_keys(schema: dict) -> list[str]:
    """schema 里所有字段名（嵌套用点号），用于判断提示词是否已写清格式。"""
    out: list[str] = []
    for name, sub in (schema.get("properties") or {}).items():
        if isinstance(sub, dict) and sub.get("type") == "object":
            for k2 in (sub.get("properties") or {}):
                out.append(f"{name}.{k2}")
        else:
            out.append(name)
    return out


def schema_to_lines_hint(schema: dict) -> str:
    """把 JSON Schema 转成行式格式说明。

    供应商不支持 response_format 时，光给 schema 没用（模型不知道要输出什么），
    必须把格式写进提示词里。
    """
    out: list[str] = []
    for name, sub in (schema.get("properties") or {}).items():
        if isinstance(sub, dict) and sub.get("type") == "object":
            for k2 in (sub.get("properties") or {}):
                out.append(f"{name}.{k2}: ...")
        else:
            out.append(f"{name}: ...")
    return "\n".join(out)


def render_kv_lines(data: dict, order: list[str]) -> str:
    """按给定顺序渲染成行式协议（用于提示词示例）。"""
    lines = []
    for k in order:
        if k in data:
            lines.append(f"{k}: {data[k]}")
    return "\n".join(lines)


# ---------- 按 schema 定向转换 ----------

def _to_number(value):
    """把原始值转成数字。转不了返回 _DROP。

    严格：整串必须是一个数。不能用「取第一个数字」——
    那会让提示词里的 "0..1，越高越激烈" 变成 0，把判断带偏。
    """
    if isinstance(value, bool):
        return _DROP
    if isinstance(value, (int, float)):
        f = float(value)
        return value if math.isfinite(f) else _DROP
    if isinstance(value, str):
        s = value.strip().rstrip("%").replace(",", "")
        try:
            f = float(s)
        except ValueError:
            return _DROP
        if not math.isfinite(f):
            return _DROP
        return int(f) if f.is_integer() and "." not in s else f
    return _DROP


def _to_bool(value):
    """把原始值转成布尔。只有明确的真假词才算数。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value) if value in (0, 1) else _DROP
    if isinstance(value, str):
        s = value.strip().lower()
        if s in TRUE_TOKENS:
            return True
        if s in FALSE_TOKENS:
            return False
    return _DROP


def _coerce_value(value, subschema: dict):
    """把一个原始值转成 subschema 声明的类型。转不了返回 _DROP。"""
    t = subschema.get("type")

    if t == "object":
        if not isinstance(value, dict):
            return _DROP
        out: dict[str, object] = {}
        for name, sub in (subschema.get("properties") or {}).items():
            if name in value:
                c = _coerce_value(value[name], sub)
                if c is not _DROP:
                    out[name] = c
        return out

    if t == "array":
        if not isinstance(value, list):
            return _DROP
        item_schema = subschema.get("items") or {}
        items = []
        for it in value:
            c = _coerce_value(it, item_schema)
            if c is not _DROP:
                items.append(c)
        return items

    if t == "string":
        if not isinstance(value, str):
            return _DROP
        s = value.strip()
        return s if s else _DROP

    if t == "boolean":
        return _to_bool(value)

    if t in ("number", "integer"):
        return _to_number(value)

    return value


def coerce_to_schema(payload: dict, schema: dict) -> dict:
    """按 schema 的类型声明清洗一份原始解析结果。

    规则只有一条：**转不了就丢掉，绝不猜。**

    - 未知键（不在 schema 里）一律丢弃
    - 类型对不上的值一律丢弃（而不是转成 True / 0）
    - 保留下来的键，值一定是对的类型

    调用方负责决定「缺字段能不能接受」（翻译要求 A/B 齐全，
    情绪判定允许缺省）。解析层只负责「拿到的这些值是不是真的」。
    """
    out: dict[str, object] = {}
    for name, sub in (schema.get("properties") or {}).items():
        if name not in payload:
            continue
        c = _coerce_value(payload[name], sub)
        if c is _DROP:
            continue
        out[name] = c
    return out
