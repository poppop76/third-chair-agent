"""向量分片与增量索引。

每个 MD 文件一个 .vec.npy + 一个 .meta.json（4.5.3）：
    - 追加条目 -> 只编码新增段落，向 .npy 追加行；
    - 编辑或删除 -> md_hash 变化 -> 该文件整体重算并原子替换；
    - 模型哈希变化 -> 全部索引失效。

一致性由 meta.json 决定，MD 永远是真相源（5.1 E1）。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

import numpy as np

from ..infra.atomicio import atomic_write_bytes, atomic_write_json
from ..infra.embedder import Embedder
from .store import MemoryStore

INDEX_FORMAT_VERSION = 2


@dataclass
class ChunkMeta:
    id: int
    text: str
    content_hash: str
    line_start: int
    fact_type: str


@dataclass
class FileMeta:
    file: str
    scope: str
    md_hash: str
    model: str
    model_sha256: str
    dim: int
    count: int
    chunks: list[ChunkMeta]

    def to_json(self) -> dict:
        return {
            "format_version": INDEX_FORMAT_VERSION,
            "file": self.file,
            "scope": self.scope,
            "md_hash": self.md_hash,
            "model": self.model,
            "model_sha256": self.model_sha256,
            "dim": self.dim,
            "count": self.count,
            "chunks": [
                {"id": c.id, "text": c.text, "content_hash": c.content_hash,
                 "line_start": c.line_start, "fact_type": c.fact_type}
                for c in self.chunks
            ],
        }

    @staticmethod
    def from_json(d: dict) -> "FileMeta":
        return FileMeta(
            file=d["file"], scope=d["scope"], md_hash=d["md_hash"],
            model=d.get("model", ""), model_sha256=d.get("model_sha256", ""),
            dim=d["dim"], count=d["count"],
            chunks=[ChunkMeta(**c) for c in d["chunks"]],
        )


class FileState:
    IN_SYNC = "IN_SYNC"
    STALE = "STALE"
    REBUILDING = "REBUILDING"


class VectorIndex:
    def __init__(self, store: MemoryStore, embedder: Embedder) -> None:
        self.store = store
        self.embedder = embedder
        self.index_root = Path(store.root) / "index"
        # Windows 上 memmap 句柄不释放会导致文件删不掉，这里登记以便显式关闭
        self._open: dict[str, np.ndarray] = {}

    # ---------- 路径 ----------
    # 写与读必须用同一套命名，否则索引写了读不回来。
    def _names(self, rel_file: str) -> tuple[Path, Path]:
        base = self.index_root / rel_file.replace("/", "__")
        return (base.with_name(base.name + ".vec.npy"),
                base.with_name(base.name + ".meta.json"))

    def _rel(self, md_path: Path) -> str:
        return md_path.relative_to(self.store.root).as_posix()

    def vec_path(self, md_path: Path) -> Path:
        return self._names(self._rel(md_path))[0]

    def meta_path(self, md_path: Path) -> Path:
        return self._names(self._rel(md_path))[1]

    # ---------- 一致性 ----------
    @staticmethod
    def md_hash(path: Path) -> str:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    def check(self, md_path: Path) -> str:
        meta_p = self.meta_path(md_path)
        vec_p = self.vec_path(md_path)
        if vec_p.with_suffix(vec_p.suffix + ".tmp").exists():
            return FileState.REBUILDING
        if not meta_p.exists():
            return FileState.STALE
        try:
            meta = FileMeta.from_json(json.loads(meta_p.read_text(encoding="utf-8")))
        except Exception:
            return FileState.STALE
        if meta.model_sha256 != self.embedder.model_sha256:
            return FileState.STALE
        if meta.md_hash != self.md_hash(md_path):
            return FileState.STALE
        return FileState.IN_SYNC

    # ---------- 构建 ----------
    def rebuild_file(self, md_path: Path) -> FileMeta:
        entries = self.store.read_entries(md_path)
        texts = [e.text for e in entries]
        vecs = (self.embedder.encode(texts) if texts
                else np.zeros((0, self.embedder.dim), dtype=np.float32))
        chunks = [
            ChunkMeta(id=i, text=e.text, content_hash=e.content_hash,
                      line_start=e.line_start, fact_type=e.fact_type)
            for i, e in enumerate(entries)
        ]
        meta = FileMeta(
            file=md_path.relative_to(self.store.root).as_posix(),
            scope=self.store._scope_of(md_path),
            md_hash=self.md_hash(md_path),
            model=self.embedder.name,
            model_sha256=self.embedder.model_sha256,
            dim=self.embedder.dim,
            count=len(chunks),
            chunks=chunks,
        )
        self._write(meta, vecs)
        return meta

    def _write(self, meta: FileMeta, vecs: np.ndarray) -> None:
        vec_p, meta_p = self._names(meta.file)
        atomic_write_bytes(vec_p, _npy_bytes(vecs))
        atomic_write_json(meta_p, meta.to_json())

    def sync_all(self) -> dict[str, int]:
        """扫描全部文件，把非 IN_SYNC 的重建掉。启动时调用。"""
        stats = {"rebuilt": 0, "skipped": 0}
        for scope_dir_name in ("shared", "p_A", "p_B"):
            for md_path in self.store.files(scope_dir_name):
                state = self.check(md_path)
                if state == FileState.IN_SYNC:
                    stats["skipped"] += 1
                else:
                    self.rebuild_file(md_path)
                    stats["rebuilt"] += 1
        return stats

    def rebuild_scope(self, scope: str) -> int:
        n = 0
        for md_path in self.store.files(scope):
            # 先把这一份的 memmap 句柄放掉。
            # Windows 上 .npy 被 mmap 打开时，os.replace 会失败
            # （PermissionError: 拒绝访问）——文件句柄还开着，
            # 新文件写出来了也换不上去。
            self._release(md_path)
            self.rebuild_file(md_path)
            n += 1
        return n

    def _release(self, md_path: Path) -> None:
        """放掉某个文件占用的 memmap 句柄。"""
        key = str(self.vec_path(md_path))
        arr = self._open.pop(key, None)
        if arr is None:
            return
        mm = getattr(arr, "_mmap", None)
        if mm is not None:
            try:
                mm.close()
            except Exception:
                pass

    # ---------- 检索支撑 ----------
    def load_meta(self, md_path: Path) -> FileMeta | None:
        p = self.meta_path(md_path)
        if not p.exists():
            return None
        try:
            return FileMeta.from_json(json.loads(p.read_text(encoding="utf-8")))
        except Exception:
            return None

    def load_vecs(self, md_path: Path) -> np.ndarray | None:
        p = self.vec_path(md_path)
        if not p.exists():
            return None
        key = str(p)
        if key in self._open:
            return self._open[key]
        try:
            arr = np.load(p, mmap_mode="r")
        except Exception:
            return None
        self._open[key] = arr
        return arr

    def close(self) -> None:
        """关闭所有 memmap 句柄。Windows 上必须显式关闭，否则文件删不掉。"""
        for arr in list(self._open.values()):
            mm = getattr(arr, "_mmap", None)
            if mm is not None:
                try:
                    mm.close()
                except Exception:
                    pass
        self._open.clear()


def _npy_bytes(arr: np.ndarray) -> bytes:
    import io
    buf = io.BytesIO()
    np.save(buf, arr.astype(np.float32), allow_pickle=False)
    return buf.getvalue()
