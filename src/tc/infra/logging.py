"""事件日志。

一次操作 = 一个 span：name / attributes / status / duration_ms。
attrs 里禁止出现原文，只放 id、hash、scope、计数、耗时（5.6 E25）。
日志文件按日切分，保留 14 天；测试结束后全清。
"""

from __future__ import annotations

import json
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from ..core.protocol import Span

SPAN_NAMES = {
    "retrieve", "inject", "generate", "write", "translate",
    "judge", "sync", "extract", "handle",
}

# 这些键名出现在 attrs 里时一律拒绝，防止误把原文写进日志。
FORBIDDEN_ATTR_KEYS = {"text", "content", "reply", "statement", "payload", "raw"}


class SpanLog:
    """事件日志：按日切分，超期自动清理。

    retention_days <= 0 表示**永不清理**（调试时用）。
    """

    def __init__(self, dirpath: Path, enabled: bool = True,
                 retention_days: int = 14) -> None:
        self.dirpath = Path(dirpath)
        self.enabled = enabled
        self.retention_days = int(retention_days)
        self.dirpath.mkdir(parents=True, exist_ok=True)
        # 启动时清一次：日志目录是「每天都在长」的地方，
        # 不主动清的话，永远停在这个体量上。
        self.prune()

    def _path(self, now: datetime) -> Path:
        return self.dirpath / f"session-{now.strftime('%Y-%m-%d')}.jsonl"

    def prune(self, now: datetime | None = None) -> list[str]:
        """删掉超出保留期的日志文件，返回被删的文件名。

        只删自己认识的命名法（``session-<日期>.jsonl``），
        目录里别人的文件一律不动。
        """
        if self.retention_days <= 0:
            return []
        now = now or datetime.now(timezone.utc)
        cutoff = (now - timedelta(days=self.retention_days)).date()
        removed: list[str] = []
        for f in self.dirpath.glob("session-*.jsonl"):
            stamp = f.stem[len("session-"):]
            try:
                day = date.fromisoformat(stamp)
            except ValueError:
                continue          # 名字不对就当不是自己的文件
            if day < cutoff:
                try:
                    f.unlink()
                    removed.append(f.name)
                except OSError:
                    pass
        return removed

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
