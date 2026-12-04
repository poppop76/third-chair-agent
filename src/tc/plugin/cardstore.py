# -*- coding: utf-8 -*-
"""待确认卡片的落盘。

**\u4e3a\u4ec0\u4e48\u5361\u7247\u8981\u843d\u76d8**

    \u624b\u673a\u7cfb\u7edf\u63d0\u793a\u8fd9\u4e2a\u529f\u80fd\u8981\u6c42\u300c\u5e94\u7528\u88ab\u6740\u6389\u3001\u7528\u6237\u8fc7\u4e00\u4f1a\u513f\u624d\u56de\u6765\u300d
    \u4e5f\u80fd\u7ee7\u7eed\u786e\u8ba4\u90a3\u5f20\u5361\u3002\u800c\u5361\u7247\u539f\u6765\u53ea\u5728\u5185\u5b58\u91cc
    \uff08facade \u7684 _cards\uff09\u2014\u2014\u8fdb\u7a0b\u4e00\u6b7b\u5c31\u6ca1\u4e86\u3002

    \u6240\u4ee5\uff1a**\u5361\u7247\u662f\u300c\u5f85\u529e\u300d\uff0c\u4e0d\u662f\u300c\u6d88\u606f\u300d**\u3002
    \u6d88\u606f\u4e22\u4e86\u5c31\u4e22\u4e86\uff08\u7528\u6237\u4e0d\u5fc3\u75bc\uff09\uff0c\u5f85\u529e\u4e22\u4e86\u662f\u529f\u80fd\u574f\u4e86\u3002

    \u5b58\u5728\u54ea\uff1a``state/pending_cards.json``\uff08\u8fd0\u884c\u65f6\u76ee\u5f55\uff0c\u4e0d\u8fdb\u5907\u4efd\uff09\u3002
    """

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..infra.atomicio import atomic_write_json
from ..orchestrator import PendingFact, _FactLike
from .cards import Card, CardAction, CardField

#: \u5b58\u591a\u5c11\u5f20\u5361\u3002\u4e0e\u5185\u5b58\u91cc\u7684\u4e0a\u9650\u4e00\u81f4\u3002
DEFAULT_LIMIT = 64


def _fact_to_dict(f: Any) -> dict:
    return {
        "type": str(getattr(f, "type", "") or ""),
        "subject": str(getattr(f, "subject", "") or ""),
        "promote": bool(getattr(f, "request_promote", False)),
        "content": str(getattr(f, "content", "") or ""),
        "relay": str(getattr(f, "relay", "") or ""),
    }


def _fact_from_dict(d: dict) -> _FactLike:
    return _FactLike({
        "type": str(d.get("type", "") or ""),
        "subject": str(d.get("subject", "") or ""),
        "promote": bool(d.get("promote", False)),
        "relay": str(d.get("relay", "") or ""),
    }, str(d.get("content", "") or ""))


def _payload_to_dict(payload: Any) -> dict:
    """\u5361\u7684\u5185\u90e8\u8d1f\u8f7d -> \u53ef\u5e8f\u5217\u5316\u7684\u5b57\u5178\u3002"""
    if isinstance(payload, PendingFact):
        return {
            "kind": "pending_fact",
            "fact": _fact_to_dict(payload.fact),
            "scope": str(payload.scope or ""),
            "text": str(payload.text or ""),
            "relay_text": str(payload.relay_text or ""),
            "relay_kind": str(payload.relay_kind or ""),
            "fact_type": str(payload.fact_type or ""),
            "level": payload.level,
        }
    if isinstance(payload, dict):
        return {
            "kind": "dict",
            "data": {str(k): v for k, v in payload.items()
                     if isinstance(v, (str, int, float, bool)) or v is None},
        }
    return {"kind": "none"}


def _payload_from_dict(d: dict) -> Any:
    kind = str(d.get("kind", "none") or "none")
    if kind == "pending_fact":
        level = d.get("level")
        return PendingFact(
            fact=_fact_from_dict(d.get("fact") or {}),
            scope=str(d.get("scope", "") or ""),
            text=str(d.get("text", "") or ""),
            relay_text=str(d.get("relay_text", "") or ""),
            relay_kind=str(d.get("relay_kind", "") or ""),
            fact_type=str(d.get("fact_type", "") or ""),
            level=(str(level) if level else None),
        )
    if kind == "dict":
        return dict(d.get("data") or {})
    return None


def _card_to_dict(card: Card) -> dict:
    d = card.to_dict()
    d["_payload"] = _payload_to_dict(card._payload)
    return d


def _card_from_dict(d: dict) -> Card | None:
    try:
        card = Card(
            id=str(d.get("id", "") or ""),
            type=str(d.get("type", "") or "memory"),
            title=str(d.get("title", "") or ""),
            summary=str(d.get("summary", "") or ""),
            fields=[
                CardField(
                    key=str(f.get("key", "") or ""),
                    label=str(f.get("label", "") or ""),
                    value=str(f.get("value", "") or ""),
                    editable=bool(f.get("editable", True)),
                    options=tuple(f.get("options") or ()),
                )
                for f in (d.get("fields") or [])
                if isinstance(f, dict)
            ],
            actions=[
                CardAction(
                    id=str(a.get("id", "") or ""),
                    label=str(a.get("label", "") or ""),
                    primary=bool(a.get("primary", False)),
                    executes=bool(a.get("executes", False)),
                )
                for a in (d.get("actions") or [])
                if isinstance(a, dict)
            ],
            note=str(d.get("note", "") or ""),
            created_at=str(d.get("created_at", "") or ""),
        )
        card._payload = _payload_from_dict(d.get("_payload") or {})
        return card
    except Exception:
        return None


class CardStore:
    """\u5f85\u786e\u8ba4\u5361\u7247\u7684\u843d\u76d8\uff08\u5e94\u7528\u88ab\u6740\u4e5f\u4e0d\u4e22\uff09\u3002"""

    def __init__(self, path: Path | str | None = None, *,
                 limit: int = DEFAULT_LIMIT) -> None:
        self.path = Path(path) if path is not None else None
        self.limit = max(1, int(limit))

    # ---- \u8bfb ----

    def load(self) -> list[Card]:
        """\u8bfb\u56de\u5269\u4e0b\u7684\u5361\uff08\u6309\u4ea7\u751f\u987a\u5e8f\uff09\u3002"""
        if self.path is None or not self.path.exists():
            return []
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return []
        items = raw.get("cards") if isinstance(raw, dict) else raw
        if not isinstance(items, list):
            return []
        out: list[Card] = []
        for d in items:
            if not isinstance(d, dict):
                continue
            c = _card_from_dict(d)
            if c is not None:
                out.append(c)
        return out

    # ---- \u5199 ----

    def save(self, cards: list[Card]) -> None:
        """\u628a\u5269\u4e0b\u7684\u5361\u5199\u56de\u53bb\u3002"""
        if self.path is None:
            return
        keep = list(cards)[-self.limit:]
        data = {
            "version": 1,
            "cards": [_card_to_dict(c) for c in keep],
        }
        try:
            atomic_write_json(self.path, data)
        except Exception:
            pass
