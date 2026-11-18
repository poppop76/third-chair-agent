# -*- coding: utf-8 -*-
"""插件层：可插拔存储。

引擎层只认 Storage 协议里的方法，不认「存储就是一个目录」。
换实现 = 换一个类，宿主项目不用改引擎一行。

三个实现：
    FileStorage      MD 真相源 + 向量分片（立项书 4.5.3），需要 numpy
    InMemoryStorage  纯内存，零依赖，适合测试 / 演示 / 短期会话
    宿主自定义        实现协议即可（数据库、对象存储、宿主自己的 ORM）
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from ..core.protocol import Context
from ..memory.carry import CarryLedger, InMemoryCarryLedger
from ..memory.store import MemoryItem
from ..util.text import content_hash, overlap_ratio


@runtime_checkable
class Storage(Protocol):
    """记忆存储。

    协议里的方法就是引擎用到的全部存储操作。
    引擎不碰文件系统结构，因此实现可以是任何东西。
    """

    def append(self, scope: str, fact_type: str, text: str) -> Any:
        """写入一条记忆，返回条目。"""
        ...

    def remove(self, scope: str, content_hash: str) -> bool:
        """按内容哈希删除一条记忆。"""
        ...

    def search(self, query: str, ctx: Context,
               top_k: int | None = None) -> list[Any]:
        """检索。**必须**只返回 ctx.allowed_scopes 里的层。"""
        ...

    def list_scope_entries(self, scope: str) -> list[Any]:
        """某一层的全部条目。"""
        ...

    def list_scope_items(self, scope: str) -> list[Any]:
        """某一层的条目视图（带来源与稳定 key）。"""
        ...

    def sync(self) -> dict:
        """把派生状态与真相源对齐，返回统计。"""
        ...

    def close(self) -> None:
        """释放资源。"""
        ...


# ---------------- 文件后端 ----------------

class FileStorage:
    """文件存储：MD 为唯一真相源，向量分片只是派生索引。

    目录结构（全部在 root 下面，**不碰工作目录**）：
        root/memories/shared/*.md      双方可见
        root/memories/p_A/*.md         A 私密
        root/memories/p_B/*.md         B 私密
        root/memories/index/*.npy      向量分片（可随时重建）
        root/state/users/*.json        主动消息状态
    """

    def __init__(self, root: str | Path, *, embedder=None, top_k: int = 8,
                 cosine_floor: float = 0.35,
                 strong_floor: float = 0.52,
                 embedder_dir: str | Path | None = None,
                 memories_dir: str | Path | None = None,
                 state_dir: str | Path | None = None) -> None:
        # 延迟导入：numpy 只在真的用文件后端时才加载。
        # 只要「翻译」能力的宿主项目不该被 numpy 拖住。
        from ..infra.embedder import HashEmbedder, OnnxEmbedder
        from ..memory.index import VectorIndex
        from ..memory.retrieve import Retriever
        from ..memory.store import MemoryStore

        self.root = Path(root).resolve()
        # 默认布局是 root/memories + root/state；
        # 宿主有自己的一套路径约定时（比如配置项可配），显式指定。
        self.memories = (Path(memories_dir).resolve() if memories_dir
                         else self.root / "memories")
        self.state_dir = (Path(state_dir).resolve() if state_dir
                          else self.root / "state")
        self.memories.mkdir(parents=True, exist_ok=True)
        self.state_dir.mkdir(parents=True, exist_ok=True)

        self.store = MemoryStore(self.memories)
        self.embedder = embedder or _pick_embedder(
            Path(embedder_dir) if embedder_dir
            else self.root / "models" / "embedder")
        self.index = VectorIndex(self.store, self.embedder)
        self.retriever = Retriever(self.store, self.index, self.embedder,
                                   floor=cosine_floor, top_k=top_k,
                                   strong_floor=strong_floor)
        # 转达账本：单独一份 JSON，不进记忆层（理由见 memory/carry.py）。
        self.carries = CarryLedger(self.state_dir / "carries.json")

    # ---- 存储协议 ----
    def append(self, scope: str, fact_type: str, text: str) -> MemoryItem:
        entry = self.store.append(scope, fact_type, text)
        # 写完立刻重算这一层的索引。
        # 否则「刚记下的事马上问」会查不到——记忆写入与可检索之间
        # 不该有时间差。
        self.index.rebuild_scope(scope)
        return self._item(entry)

    def remove(self, scope: str, content_hash: str) -> bool:
        ok = self.store.remove(scope, content_hash)
        if ok:
            self.index.rebuild_scope(scope)
        return ok

    def search(self, query: str, ctx: Context,
               top_k: int | None = None) -> list[MemoryItem]:
        hits = self.retriever.search(query, ctx, top_k=top_k)
        out: list[MemoryItem] = []
        for h in hits:
            out.append(MemoryItem(
                text=h.text, fact_type=h.fact_type,
                content_hash=h.content_hash, scope=h.scope, file=h.file,
                key=f"{h.file}#{h.content_hash}", score=float(h.score),
                metadata={"cosine": round(h.cosine, 4),
                          "keyword": round(h.keyword, 4)},
            ))
        return out

    def list_scope_entries(self, scope: str) -> list[Any]:
        return self.store.list_scope_entries(scope)

    def list_scope_items(self, scope: str) -> list[MemoryItem]:
        return self.store.list_scope_items(scope)

    def sync(self) -> dict:
        return self.index.sync_all()

    def close(self) -> None:
        # Windows 上 memmap 句柄不释放会导致目录删不掉。
        self.index.close()

    # ---- 内部 ----
    @staticmethod
    def _item(entry) -> MemoryItem:
        return MemoryItem(text=entry.text, fact_type=entry.fact_type,
                          content_hash=entry.content_hash, scope=entry.scope,
                          file="", key=f"#{entry.content_hash}",
                          owner=entry.owner)


def _pick_embedder(model_dir: Path):
    """有 ONNX 权重就用真的，没有就用哈希嵌入。

    哈希嵌入语义很弱（字面匹配为主），但链路是真的——
    零下载、零依赖，适合先把管道跑通。
    """
    from ..infra.embedder import HashEmbedder, OnnxEmbedder
    if model_dir and Path(model_dir, "model.onnx").exists():
        try:
            return OnnxEmbedder(Path(model_dir))
        except Exception:
            pass
    return HashEmbedder()


# ---------------- 内存后端 ----------------

class InMemoryStorage:
    """纯内存存储：不落盘、不需要 numpy。

    适合三种场景：
      - 单元测试与演示；
      - 宿主项目自己接管持久化（把 items 同步进自己的数据库）；
      - 短期会话，进程结束就忘。

    检索是关键词兜底，没有向量语义。要语义检索请用 FileStorage。
    """

    def __init__(self, *, top_k: int = 8,
                 strong_floor: float = 0.52) -> None:
        self.top_k = top_k
        self.floor = 0.35            # 对外检索的宽松线
        # 强相关线：低于它的记忆不给 agent 看（与文件后端同口径）。
        # 理由见 memory/retrieve.py 的 Retriever.strong_floor。
        self.strong_floor = strong_floor
        self._scopes: dict[str, list[MemoryItem]] = {}
        # 转达账本（内存版）
        self.carries = InMemoryCarryLedger()

    def append(self, scope: str, fact_type: str, text: str) -> MemoryItem:
        h = content_hash(text)
        item = MemoryItem(text=text, fact_type=fact_type, content_hash=h,
                          scope=scope, file="memory", key=f"memory#{h}",
                          owner=None if scope == "shared" else scope[-1])
        self._scopes.setdefault(scope, []).append(item)
        return item

    def remove(self, scope: str, content_hash: str) -> bool:
        items = self._scopes.get(scope) or []
        keep = [i for i in items if i.content_hash != content_hash]
        self._scopes[scope] = keep
        return len(keep) != len(items)

    def search(self, query: str, ctx: Context,
               top_k: int | None = None,
               floor: float | None = None) -> list[MemoryItem]:
        # 隔离在代码里：只遍历 ctx.allowed_scopes 的层，
        # 不存在「模型看到了但忍住没说」的可能。
        #
        # floor 覆盖过滤线；agent 的检索工具传 strong_floor。
        k = top_k or self.top_k
        floor = self.floor if floor is None else floor
        out: list[MemoryItem] = []
        for scope in sorted(ctx.allowed_scopes):
            for item in self._scopes.get(scope, []):
                # 类型名也算进可检索文本（与文件后端一致）：
                # 「我们有哪些纪念日」这类按类型问的查询，
                # 目标记忆的正文里往往没有「纪念日」三个字。
                searchable = item.text + " " + item.fact_type
                score = overlap_ratio(searchable, query)
                if score <= 0.0 or score < floor:
                    continue
                out.append(replace(item, score=round(score, 4)))
        out.sort(key=lambda i: (-i.score, i.key))
        return out[:k]

    def list_scope_entries(self, scope: str) -> list[Any]:
        return list(self._scopes.get(scope, []))

    def list_scope_items(self, scope: str) -> list[MemoryItem]:
        return list(self._scopes.get(scope, []))

    def sync(self) -> dict:
        return {"rebuilt": 0, "skipped": len(self._all())}

    def close(self) -> None:
        return None

    def _all(self) -> list[MemoryItem]:
        out: list[MemoryItem] = []
        for items in self._scopes.values():
            out.extend(items)
        return out


# ---------------- 会话存储 ----------------

@runtime_checkable
class SessionStore(Protocol):
    """调解会话的存储。两个客户端进程靠它协调。"""

    def save(self, session: Any) -> None: ...
    def load(self, session_id: str) -> Any: ...
    def list_ids(self) -> list[str]: ...


class FileSessionStore:
    """文件型会话存储：JSON 落盘，多进程共享。"""

    def __init__(self, base_dir: str | Path) -> None:
        from ..mediation.session import SessionStore as _SessionStore
        self._inner = _SessionStore(Path(base_dir))

    def save(self, session: Any) -> None:
        self._inner.save(session)

    def load(self, session_id: str) -> Any:
        return self._inner.load(session_id)

    def list_ids(self) -> list[str]:
        return self._inner.list_ids()


class InMemorySessionStore:
    """内存型会话存储。"""

    def __init__(self) -> None:
        self._items: dict[str, Any] = {}

    def save(self, session: Any) -> None:
        self._items[session.session_id] = session

    def load(self, session_id: str) -> Any:
        if session_id not in self._items:
            raise KeyError(f"会话不存在: {session_id}")
        return self._items[session_id]

    def list_ids(self) -> list[str]:
        return sorted(self._items)
