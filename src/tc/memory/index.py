# -*- coding: utf-8 -*-
"""新的索引载体：每个 scope 一个 SQLite 库。

为什么换载体（v4.22）
    旧的载体是「每个 MD 文件一个 .vec.npy + 一个 .meta.json」。
    它能用，但有三件事做不了：
        1. **索引与真相源的一致性没有账本**——
           meta.json 只是这个文件自己的快照，没有全库的账，
           所以「哪些文件已入索引」这件事只能靠扫目录猜。
        2. **按标签/时间/类型过滤要先取回全部向量再在 Python 里筛**——
           .npy 是整块二进制，切不出「只要 2026-12 的工作压力那几条」。
        3. **换嵌入模型只能删了重建**——
           没有「哪些是用旧模型算的」的账，也就做不了增量迁移。

换成 SQLite 之后：
    - 向量、元数据、账本在**一个事务**里，天然一致；
    - 过滤条件（scope / 类型 / 时间 / 话题）变成 SQL，不全捞出来再筛；
    - 账本给出「哪些文件已索引」，换模型时可以只重算异构的那部分。

**真相源不变**：MD 仍然是本体，索引随时可以从它重建。
索引只派生数据，损坏就删掉重建，不会丢记忆。

**物理隔离沿用目录级**：一个 scope 一个 .sqlite 文件，
非允许层的库根本不会被打开——和旧的「非允许层的 .npy 不 mmap」等价。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import struct
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np

from ..infra.embedder import Embedder
from .store import MemoryStore

INDEX_FORMAT_VERSION = 4

# 索引库的**结构版本**。
#
# 为什么需要它：SQLite 的 schema 变了（比如加了一列 owner），
# 旧库不会自己变——那几列是空的，而账本说「文件没变，不用重算」。
# 结果是检索时按 owner 过滤会**全部漏掉**（owner 是空的）。
#
# 认这个版本就能让「结构变了」和「文件变了」一样触发重建。
INDEX_SCHEMA_VERSION = "6"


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


class FileState:
    IN_SYNC = "IN_SYNC"
    STALE = "STALE"
    REBUILDING = "REBUILDING"


_SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

-- 一个 chunk = 真相源里的一个条目
CREATE TABLE IF NOT EXISTS chunks (
    id           TEXT PRIMARY KEY,       -- "<file>#<line_start>"
    scope        TEXT NOT NULL,
    file         TEXT NOT NULL,         -- 真相源相对路径，可回溯
    chunk_index  INTEGER NOT NULL,
    line_start   INTEGER NOT NULL,
    text         TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    fact_type    TEXT DEFAULT '',
    owner        TEXT DEFAULT '',        -- 这条是谁的（私密层里用它隔人）
    topic        TEXT DEFAULT '',
    mentions     INTEGER DEFAULT 0,
    mentioned_at TEXT DEFAULT '',
    embedding    BLOB NOT NULL,         -- float32 小端
    dimension    INTEGER NOT NULL,
    model_id     TEXT NOT NULL,         -- 换模型时靠它认出「异构向量」
    md_hash      TEXT NOT NULL,         -- 所属文件的哈希
    updated_at   INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_scope_file ON chunks(scope, file);
CREATE INDEX IF NOT EXISTS idx_chunks_scope_hash ON chunks(scope, content_hash);
CREATE INDEX IF NOT EXISTS idx_chunks_model ON chunks(model_id);

-- 嵌入账本：一行 = 一个真相源文件
-- 「这个文件已经入索引了，入的是哪个哈希、多少块、哪个模型的向量」
CREATE TABLE IF NOT EXISTS ledger (
    scope       TEXT NOT NULL,
    file        TEXT NOT NULL,
    md_hash     TEXT NOT NULL,
    chunk_count INTEGER NOT NULL,
    model_id    TEXT NOT NULL,
    dimension   INTEGER NOT NULL,
    updated_at  INTEGER NOT NULL,
    PRIMARY KEY (scope, file)
);

CREATE TABLE IF NOT EXISTS index_meta (
    k TEXT PRIMARY KEY,
    v TEXT
);
"""


def _now() -> int:
    return int(time.time() * 1000)


def _vec_to_blob(vec: np.ndarray) -> bytes:
    return np.asarray(vec, dtype="<f4").tobytes()


def _blob_to_vec(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype="<f4")


class VectorIndex:
    """向量索引。真相源是 MD，这里只是派生索引。

    对外接口与旧载体一致，所以检索层不用改。
    """

    def __init__(self, store: MemoryStore, embedder: Embedder) -> None:
        self.store = store
        self.embedder = embedder
        self.index_root = Path(store.root) / "index"
        self.index_root.mkdir(parents=True, exist_ok=True)
        # 连接按**线程**隔离。
        #
        # 为什么不能是「全局一个连接」：
        #     sqlite3 的连接对象默认 check_same_thread=True——
        #     在 A 线程建的连接，拿到 B 线程用会抛
        #     ProgrammingError: SQLite objects created in a thread
        #     can only be used in that same thread.
        #     而早先这里正是「锁内惰性创建 + 全局缓存」，
        #     于是第二个并发线程拿到的是别人建的连接 -> 直接崩。
        #     （实测：4 个并发线程，3 个 ProgrammingError。）
        #
        # 库文件本身的并发安全由 WAL + timeout=15.0 保证，
        # 这里只解决「连接对象不能跨线程」这一层。
        self._local = threading.local()
        # 所有线程建过的连接，close() 时统一收。
        self._all_conns: list[sqlite3.Connection] = []
        # schema 初始化（建表 / 补列 / 版本号）只做一次，跨线程串行。
        self._schema_lock = threading.Lock()
        self._schema_ready: set[str] = set()
        # 这些 scope 的索引库结构是旧的 -> 打开时整体重建一次。
        self._needs_rebuild: set[str] = set()
        self._lock = threading.Lock()

    # ---------- 路径与连接 ----------
    def db_path(self, scope: str) -> Path:
        """一个 scope 一个库文件。"""
        return self.index_root / f"{scope}.sqlite"

    def _thread_conns(self) -> dict[str, sqlite3.Connection]:
        """这个线程的连接表。没有就建一张。"""
        conns = getattr(self._local, "conns", None)
        if conns is None:
            conns = {}
            self._local.conns = conns
        return conns

    def _conn(self, scope: str) -> sqlite3.Connection:
        """取「这个线程」在这个 scope 上的连接。

        每线程一个连接，所以 sqlite3 的连接对象永远不跨线程。
        """
        conns = self._thread_conns()
        conn = conns.get(scope)
        if conn is not None:
            return conn

        p = self.db_path(scope)
        p.parent.mkdir(parents=True, exist_ok=True)
        # schema 初始化只做一次，且跨线程串行——
        # 两个线程同时 ALTER TABLE 会撞「duplicate column name」。
        with self._schema_lock:
            if scope not in self._schema_ready:
                self._init_schema(scope)
                self._schema_ready.add(scope)

        conn = sqlite3.connect(str(p), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conns[scope] = conn
        with self._lock:
            self._all_conns.append(conn)
        return conn

    def _init_schema(self, scope: str) -> None:
        """建表 / 补列 / 写版本号。用一条临时连接做完就关。

        为什么单独拎出来：
            以前这些 DDL 是搭在「建连接」那一步的，
            而建连接只发生一次，所以 DDL 也只发生一次。
            现在连接是每线程一份，DDL 跟着连接走就会做 N 次——
            而 ALTER TABLE 做第二次会报错。
            所以把「结构」和「连接」拆开：结构一次，连接每线程。
        """
        p = self.db_path(scope)
        conn = sqlite3.connect(str(p), timeout=15.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.executescript(_SCHEMA)
            # ---- 结构升级 ----
            #
            # CREATE TABLE IF NOT EXISTS 对**已存在**的表什么也不做，
            # 所以新加的列在旧库里是**没有**的。
            # 必须显式 ALTER TABLE 补上。
            #
            # 补列之后内容还是空的（老行没有 owner），
            # 所以还要靠 schema_version 不匹配触发**整体重建**。
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(chunks)")}
            if "owner" not in cols:
                conn.execute(
                    "ALTER TABLE chunks ADD COLUMN owner TEXT DEFAULT ''")
            # 结构版本：与记录的不一致 -> 这个 scope 的内容是旧结构算出来的，
            # 整体重建一次。
            #
            # 注意是「读出来比对」，不是「打开就写当前版本」——
            # 后者会让旧库看起来永远是新的，那几行永远是空的。
            row = conn.execute(
                "SELECT v FROM index_meta WHERE k='schema_version'").fetchone()
            stored = str(row["v"] or "") if row else ""
            if stored != INDEX_SCHEMA_VERSION:
                self._needs_rebuild.add(scope)
                conn.execute(
                    "INSERT OR REPLACE INTO index_meta (k, v) VALUES (?,?)",
                    ("schema_version", INDEX_SCHEMA_VERSION))
            conn.commit()
        finally:
            conn.close()

    def _schema_version(self, scope: str) -> str:
        """这个索引库的 schema 版本。读不到就当作「不匹配」。"""
        try:
            row = self._conn(scope).execute(
                "SELECT v FROM index_meta WHERE k='schema_version'").fetchone()
        except sqlite3.Error:
            return ""
        return str(row["v"] or "") if row else ""

    def _rel(self, md_path: Path) -> str:
        return md_path.relative_to(self.store.root).as_posix()

    # ---------- 一致性 ----------
    @staticmethod
    def md_hash(path: Path) -> str:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    def check(self, md_path: Path) -> str:
        """这个文件和索引对得上吗。

        判据只有两条：**账本里的哈希 == 现在的哈希**、
        **账本里的模型 == 现在的模型**。
        两条都对得上才算 IN_SYNC。
        """
        scope = self.store._scope_of(md_path)
        rel = self._rel(md_path)
        try:
            row = self._conn(scope).execute(
                "SELECT md_hash, model_id FROM ledger WHERE scope=? AND file=?",
                (scope, rel)).fetchone()
        except sqlite3.Error:
            return FileState.STALE
        if row is None:
            return FileState.STALE
        if row["model_id"] != self.embedder.model_sha256:
            return FileState.STALE
        if row["md_hash"] != self.md_hash(md_path):
            return FileState.STALE
        return FileState.IN_SYNC

    # ---------- 构建 ----------
    def rebuild_file(self, md_path: Path) -> FileMeta:
        """把这个文件重新入索引。

        **单事务**：删旧块、插新块、更新账本，一起完成。
        中途失败不会留下「块在、账不在」的中间态。
        """
        scope = self.store._scope_of(md_path)
        rel = self._rel(md_path)
        entries = self.store.read_entries(md_path)
        texts = [e.text for e in entries]
        vecs = (self.embedder.encode(texts) if texts
                else np.zeros((0, self.embedder.dim), dtype=np.float32))
        chunks = [
            ChunkMeta(id=i, text=e.text, content_hash=e.content_hash,
                      line_start=e.line_start, fact_type=e.fact_type)
            for i, e in enumerate(entries)
        ]
        # owner（这条是谁的）在**块**这一级记：
        #     私密层只有一个，隔离靠的是行级归属，不是目录。
        owners = [(e.owner or "") for e in entries]
        meta = FileMeta(
            file=rel, scope=scope, md_hash=self.md_hash(md_path),
            model=self.embedder.name, model_sha256=self.embedder.model_sha256,
            dim=self.embedder.dim, count=len(chunks), chunks=chunks,
        )
        conn = self._conn(scope)
        now = _now()
        with conn:                      # 一个事务
            conn.execute("DELETE FROM chunks WHERE scope=? AND file=?",
                         (scope, rel))
            rows = []
            for i, (c, v) in enumerate(zip(chunks, vecs)):
                rows.append((f"{rel}#{c.line_start}", scope, rel, i,
                             c.line_start, c.text, c.content_hash,
                             c.fact_type or "", owners[i] if i < len(owners) else "",
                             "", 0, "",
                             _vec_to_blob(v), self.embedder.dim,
                             self.embedder.model_sha256, meta.md_hash, now))
            conn.executemany(
                "INSERT OR REPLACE INTO chunks "
                "(id, scope, file, chunk_index, line_start, text, content_hash,"
                " fact_type, owner, topic, mentions, mentioned_at, embedding, dimension,"
                " model_id, md_hash, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
            conn.execute(
                "INSERT OR REPLACE INTO ledger "
                "(scope, file, md_hash, chunk_count, model_id, dimension, updated_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (scope, rel, meta.md_hash, len(chunks),
                 self.embedder.model_sha256, self.embedder.dim, now))
        return meta

    def sync_all(self) -> dict[str, int]:
        """扫描全部文件，把非 IN_SYNC 的重建掉。启动时调用。

        索引库**结构**是旧的时候，这个 scope 整体重建——
        旧库可能缺列（owner），而账本说「文件没变」，
        逐文件比对是发现不了的。
        """
        stats = {"rebuilt": 0, "skipped": 0}
        for scope_dir_name in ("shared", "private"):
            # **先打开连接**——结构版本是在打开时比对的，
            # 不先打开就判断，force 永远是 False（旧库永远发现不了）。
            self._conn(scope_dir_name)
            force = scope_dir_name in self._needs_rebuild
            for md_path in self.store.files(scope_dir_name):
                if not force and self.check(md_path) == FileState.IN_SYNC:
                    stats["skipped"] += 1
                else:
                    self.rebuild_file(md_path)
                    stats["rebuilt"] += 1
            if force:
                self._needs_rebuild.discard(scope_dir_name)
        return stats

    def rebuild_scope(self, scope: str) -> int:
        n = 0
        for md_path in self.store.files(scope):
            self.rebuild_file(md_path)
            n += 1
        return n

    # ---------- 账本 ----------
    def ledger_rows(self, scope: str | None = None) -> list[dict]:
        """账本内容。用于对账与迁移。

        不给 scope 时返回**全部** scope 的——
        账本是「整个记忆库建到哪一步了」的答案，只给一个 scope 会漏。
        """
        scopes = (scope,) if scope else ("shared", "private")
        out: list[dict] = []
        for s in scopes:
            if not self.db_path(s).exists():
                continue
            rows = self._conn(s).execute(
                "SELECT scope, file, md_hash, chunk_count, model_id, dimension, "
                "updated_at FROM ledger WHERE scope=? ORDER BY file", (s,))
            out.extend(dict(r) for r in rows)
        return out

    def prune_missing(self, scope: str) -> int:
        """删掉**文件已经不在了**的那些索引行。返回清理的文件数。

        为什么必须有这一步：
            账本记的是「哪些文件已入索引」。
            文件被删掉、被改名、或者被迁移（比如私密层目录合并）
            之后，旧的那几行还留在库里——
            检索时会把同一条记忆召回两次（一次旧路径、一次新路径）。
            而且对账是**看不出来的**：
            账本块数与向量行数一起多，两边照样相等。

        判据是「文件在磁盘上吗」，不猜、不靠时间。
        """
        if not self.db_path(scope).exists():
            return 0
        alive = {self._rel(md) for md in self.store.files(scope)}
        conn = self._conn(scope)
        gone = [r["file"] for r in conn.execute(
            "SELECT DISTINCT file FROM ledger WHERE scope=?", (scope,))
            if r["file"] not in alive]
        if not gone:
            return 0
        with conn:
            for f in gone:
                conn.execute("DELETE FROM chunks WHERE scope=? AND file=?",
                             (scope, f))
                conn.execute("DELETE FROM ledger WHERE scope=? AND file=?",
                             (scope, f))
        return len(gone)

    def reconcile(self) -> dict[str, int]:
        """**对账**：账本说的块数，与向量表实际的行数，对不上就重建账本。

        为什么需要：
            账本是「哪些文件已入索引」的权威。
            它一旦和向量表对不上（比如某次写库中途崩了），
            后面所有「该不该重建」的判断都会错。
        这个函数是自检——启动时跑一次就知道索引库健不健康。

        顺序很重要：**先清僵尸行，再对账**。
            否则账本和向量表里那几行「文件已经不在了」的记录
            会互相印证，看起来一切正常。
        """
        fixed = 0
        pruned = 0
        for scope in ("shared", "private"):
            if not self.db_path(scope).exists():
                continue
            pruned += self.prune_missing(scope)
            conn = self._conn(scope)
            row = conn.execute(
                "SELECT COALESCE(SUM(chunk_count),0) AS s FROM ledger "
                "WHERE scope=?", (scope,)).fetchone()
            ledger_sum = int(row["s"] or 0)
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM chunks WHERE scope=?",
                (scope,)).fetchone()
            actual = int(row["c"] or 0)
            if ledger_sum == actual:
                continue
            # 账本与向量表对不上：从向量表重建账本
            conn.execute("DELETE FROM ledger WHERE scope=?", (scope,))
            conn.execute(
                "INSERT INTO ledger (scope, file, md_hash, chunk_count, "
                "model_id, dimension, updated_at) "
                "SELECT scope, file, md_hash, COUNT(*), ?, ?, ? FROM chunks "
                "WHERE scope=? GROUP BY scope, file, md_hash",
                (self.embedder.model_sha256, self.embedder.dim, _now(), scope))
            conn.commit()
            fixed += 1
        return {"reconciled_scopes": fixed, "pruned_files": pruned}

    def heterogeneous_count(self, scope: str | None = None) -> int:
        """用**别的模型**算出来的向量有多少条。

        换模型前先数这个——它就是要做增量迁移的规模。
        """
        total = 0
        for s in (("shared", "private") if scope is None else (scope,)):
            if not self.db_path(s).exists():
                continue
            row = self._conn(s).execute(
                "SELECT COUNT(*) AS c FROM chunks WHERE scope=? AND model_id<>?",
                (s, self.embedder.model_sha256)).fetchone()
            total += int(row["c"] or 0)
        return total

    def current_meta(self, scope: str | None = None) -> dict | None:
        """当前索引的模型 / 维度 / 条数。"""
        total = 0
        model_id = ""
        dim = 0
        for s in (("shared", "private") if scope is None else (scope,)):
            if not self.db_path(s).exists():
                continue
            row = self._conn(s).execute(
                "SELECT model_id, dimension, COUNT(*) AS c FROM chunks "
                "WHERE scope=? GROUP BY model_id, dimension "
                "ORDER BY c DESC LIMIT 1", (s,)).fetchone()
            if row is not None:
                total += int(row["c"] or 0)
                model_id = str(row["model_id"] or "")
                dim = int(row["dimension"] or 0)
        if total == 0:
            return None
        return {"model_id": model_id, "dimension": dim, "count": total}

    # ---------- 检索支撑 ----------
    def load_meta(self, md_path: Path) -> FileMeta | None:
        scope = self.store._scope_of(md_path)
        rel = self._rel(md_path)
        conn = self._conn(scope)
        rows = conn.execute(
            "SELECT chunk_index, text, content_hash, line_start, fact_type "
            "FROM chunks WHERE scope=? AND file=? ORDER BY chunk_index",
            (scope, rel)).fetchall()
        if not rows:
            return None
        chunks = [ChunkMeta(id=int(r["chunk_index"]), text=r["text"],
                            content_hash=r["content_hash"],
                            line_start=int(r["line_start"]),
                            fact_type=r["fact_type"] or "")
                   for r in rows]
        led = conn.execute(
            "SELECT md_hash, model_id FROM ledger WHERE scope=? AND file=?",
            (scope, rel)).fetchone()
        return FileMeta(
            file=rel, scope=scope,
            md_hash=str(led["md_hash"]) if led else "",
            model=self.embedder.name,
            model_sha256=str(led["model_id"]) if led else self.embedder.model_sha256,
            dim=self.embedder.dim, count=len(chunks), chunks=chunks)

    def load_vecs(self, md_path: Path) -> np.ndarray | None:
        scope = self.store._scope_of(md_path)
        rel = self._rel(md_path)
        rows = self._conn(scope).execute(
            "SELECT embedding FROM chunks WHERE scope=? AND file=? "
            "ORDER BY chunk_index", (scope, rel)).fetchall()
        if not rows:
            return None
        return np.stack([_blob_to_vec(r["embedding"]) for r in rows])

    def load_scope(self, scope: str, *, fact_types: Iterable[str] | None = None,
                  source_files: Iterable[str] | None = None,
                  keyword: str | None = None,
                  owner: str | None = None) -> tuple[list[sqlite3.Row], np.ndarray]:
        """一次取回一个 scope 的块与向量，**先在 SQL 层收窄候选**。

        比逐文件取快得多：一次 SQL + 一次矩阵乘，
        而不是 N 次小矩阵乘。

        过滤为什么放在 SQL 层：
            「不同需求走不同存储层」是产品要求（别一股脑全查），
            而「先过滤再排序」比「全捞出来在 Python 里筛」快一个量级——
            一万条记忆里只要 200 条时，后者要读一万个向量。
        """
        conn = self._conn(scope)
        sql = ("SELECT file, chunk_index, line_start, text, content_hash, "
               "fact_type, owner, embedding FROM chunks WHERE scope=?")
        args: list = [scope]
        types = [t for t in (fact_types or []) if t]
        if types:
            sql += " AND fact_type IN (" + ",".join("?" * len(types)) + ")"
            args.extend(types)
        files = [f for f in (source_files or []) if f]
        if files:
            sql += " AND file IN (" + ",".join("?" * len(files)) + ")"
            args.extend(files)
        if keyword:
            sql += " AND text LIKE ?"
            args.append(f"%{keyword}%")
        if owner:
            # owner 过滤在 SQL 层做：
            #     私密层只有一个，隔离靠的是**行级归属**。
            #     空 owner 的行（老文件、共享层）一律放行——
            #     宁可多给，也不因为缺字段就把记忆整个丢掉。
            sql += " AND (owner=? OR owner='')"
            args.append(owner)
        sql += " ORDER BY file, chunk_index"
        rows = conn.execute(sql, args).fetchall()
        if not rows:
            return [], np.zeros((0, self.embedder.dim), dtype=np.float32)
        mat = np.stack([_blob_to_vec(r["embedding"]) for r in rows])
        return list(rows), mat

    def migrate_model(self, embedder: Embedder) -> dict[str, int]:
        """换嵌入模型的**增量迁移**。

        只重算「模型不是新的」那部分——靠 chunks.model_id 认出来。
        全部重算会把命中率打回 0（缓存按提示词前缀算，
        换模型等于换前缀），所以增量很值钱。

        判据是「**不是新模型**」，不是「不是旧模型」：
            换模型之后，**所有**旧模型的向量都得重算——
            包括那些 model_id 正好等于「换之前那个模型」的那批
            （通常是绝大多数）。只重算「比旧模型还旧」的，
            换完那一批反而变成了异构向量。

        返回 {"rebuilt": 文件数, "chunks": 重算的块数}。
        """
        new_id = embedder.model_sha256
        # 先按**新模型**找出要重算的文件（换之前查，用的还是旧连接）。
        stale: list[tuple[str, str]] = []
        for scope in ("shared", "private"):
            if not self.db_path(scope).exists():
                continue
            rows = self._conn(scope).execute(
                "SELECT DISTINCT file FROM chunks WHERE scope=? AND model_id<>?",
                (scope, new_id)).fetchall()
            stale.extend((scope, dict(r)["file"]) for r in rows)
        self.embedder = embedder
        rebuilt = 0
        chunks = 0
        for scope, rel in stale:
            src = self.store.root / rel
            if not src.exists():
                continue
            meta = self.rebuild_file(src)
            rebuilt += 1
            chunks += meta.count
        return {"rebuilt": rebuilt, "chunks": chunks}

    # ---------- 兼容旧载体 ----------
    def legacy_meta_path(self, md_path: Path) -> Path:
        """旧载体（.meta.json）的位置——迁移脚本用。"""
        base = self.index_root / self._rel(md_path).replace("/", "__")
        return base.with_name(base.name + ".meta.json")

    def legacy_vec_path(self, md_path: Path) -> Path:
        base = self.index_root / self._rel(md_path).replace("/", "__")
        return base.with_name(base.name + ".vec.npy")

    def cleanup_legacy(self) -> int:
        """清掉旧载体（每个 MD 一个 .vec.npy + .meta.json）。

        什么时候安全：只要**新的 SQLite 库已经建好**，
        旧文件就是纯冗余——MD 是真相源，索引随时能重建。
        所以这个方法只在 sync 成功之后调用。

        返回删掉的文件数。
        """
        n = 0
        if not self.index_root.exists():
            return 0
        for p in list(self.index_root.glob("*.vec.npy")) + \
                list(self.index_root.glob("*.meta.json")):
            try:
                p.unlink()
                n += 1
            except OSError:
                pass
        return n

    def close(self) -> None:
        """关闭所有连接。

        连接是每线程一份，所以要收的是「所有线程建过的那些」，
        而不是当前线程手上有的那些。
        """
        with self._lock:
            conns = list(self._all_conns)
            self._all_conns.clear()
        for conn in conns:
            try:
                conn.close()
            except sqlite3.Error:
                pass
