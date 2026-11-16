"""事件日志。

一次操作 = 一个 span：name / attributes / status / duration_ms。
attrs 里禁止出现原文，只放 id、hash、scope、计数、耗时（5.6 E25）。
日志文件按日切分，保留 14 天；测试结束后全清。
"""

from __future__ import annotations

import json
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from ..core.protocol import Span

SPAN_NAMES = {
    "retrieve", "inject", "generate", "write", "translate",
    "proactive", "judge", "sync", "extract", "handle",
}

# 这些键名出现在 attrs 里时一律拒绝，防止误把原文写进日志。
FORBIDDEN_ATTR_KEYS = {"text", "content", "reply", "statement", "payload", "raw"}


class SpanLog:
    def __init__(self, dirpath: Path, enabled: bool = True) -> None:
        self.dirpath = Path(dirpath)
        self.enabled = enabled
        self.dirpath.mkdir(parents=True, exist_ok=True)

    def _path(self, now: datetime) -> Path:
        return self.dirpath / f"session-{now.strftime('%Y-%m-%d')}.jsonl"

    def write(self, span: Span, now: datetime | None = None) -> None:
        if not self.enabled:
            return
        now = now or datetime.now(timezone.utc)
        rec = {
            "ts": now.isoformat(),
            "span": span.name,
            "attrs": self._scrub(span.attributes),
            "status": span.status,
            "dur_ms": round(span.duration_ms, 2),
        }
        with open(self._path(now), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    @staticmethod
    def _scrub(attrs: dict[str, Any]) -> dict[str, Any]:
        out = {}
        for k, v in attrs.items():
            if k.lower() in FORBIDDEN_ATTR_KEYS:
                continue
            out[k] = v
        return out

    @contextmanager
    def span(self, name: str, **attrs: Any) -> Iterator[dict[str, Any]]:
        bag: dict[str, Any] = dict(attrs)
        t0 = time.perf_counter()
        status = "ok"
        try:
            yield bag
        except Exception:
            status = "error"
            raise
        finally:
            self.write(Span(name=name, attributes=bag, status=status,
                           duration_ms=(time.perf_counter() - t0) * 1000))

    def read(self, day: str) -> list[dict[str, Any]]:
        p = self.dirpath / f"session-{day}.jsonl"
        if not p.exists():
            return []
        out = []
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                out.append(json.loads(line))
        return out
