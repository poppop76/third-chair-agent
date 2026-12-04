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

from ..core.observe import ObserveStore
from ..core.protocol import Context, PRIVATE
from ..core.report import ReportLog
from ..memory.carry import CarryLedger, InMemoryCarryLedger
from ..memory.channel import HintChannel
from ..memory.date_mode import DateModeStore
from ..memory.hint import HintPool
from ..memory.store import MemoryItem
from ..util.text import content_hash, overlap_ratio


@runtime_checkable
class Storage(Protocol):
    """记忆存储。

    协议里的方法就是引擎用到的全部存储操作。
    引擎不碰文件系统结构，因此实现可以是任何东西。
    """

    def append(self, scope: str, fact_type: str, text: str) -> Any:
        """写入一条记忆，返回条目。

        可选实现 confirmed（用户确认过 / 日记条目）：
            宿主自己的存储实现可以先不支持——
            引擎会看签名再决定传不传。
        """
        ...

    def remove(self, scope: str, content_hash: str) -> bool:
        """按内容哈希删除一条记忆。"""
        ...

    def search(self, query: str, ctx: Context,
               top_k: int | None = None,
               layers: tuple[str, ...] = ("L1",)) -> list[Any]:
        """检索。**必须**只返回 ctx.allowed_scopes 里的层。

        layers 决定查哪一层记忆（见 FileStorage.search）。
        """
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
        root/memories/private/A/*.md   A 私密
        root/memories/private/B/*.md   B 私密
        root/memories/index/*.sqlite   向量索引（可随时重建）
        root/state/users/*.json        用户状态（当前性格）
    """

    def __init__(self, root: str | Path, *, embedder=None, top_k: int = 8,
                 cosine_floor: float = 0.35,
                 strong_floor: float = 0.52,
                 embedder_dir: str | Path | None = None,
                 memories_dir: str | Path | None = None,
                 state_dir: str | Path | None = None,
                 hint_channel_dir: str | Path | None = None) -> None:
        # 延迟导入：numpy 只在真的用文件后端时才加载。
        # 只要「翻译」能力的宿主项目不该被 numpy 拖住。
        from ..infra.embedder import HashEmbedder, OnnxEmbedder
        from ..memory.episode import EpisodeStore
        from ..memory.impression import ImpressionStore
        from ..memory.index import VectorIndex
        from ..memory.media import MediaStore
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
        # L2 印象层（v4.8）：关于人的**可变**判断。
        # 按**观察者**分目录（private/<owner>），没有 shared——
        # 「B 不喜欢被追问」是 A 的观察，B 不该看到。
        self.impressions = ImpressionStore(self.memories / "impressions")
        # 提示池：对方那边「有一件想让你知道、但不想明说」的事。
        #
        # **它留在本地**（不跟同步盘走）：
        # 同步盘里只放 hint_channel/，那边是「投递口」，
        # 这边是「我自己的记录」——发出去的提示我要能查，
        # 收到的提示只有我的 AI 能用。
        self.hints = HintPool(self.memories / "hints", embedder=self.embedder)
        # 单向通道：共享目录（同步盘）里的 inbox_A / inbox_B。
        # me 跟着当前用户走（切身份时要一起切）。
        self.hint_channel = HintChannel(
            (Path(hint_channel_dir).resolve() if hint_channel_dir
             else self.root / "hint_channel"),
            me="A", pool=self.hints)
        # 设备观察层（v4.15）：行程 / 里程 / 作息。
        # **没有坐标**，只有语义锚点；**默认不出设备**（见第 16 章）。
        from ..memory.observation import ObservationStore
        self.observations = ObservationStore(self.memories / "observations")
        # L3 情景层：一整件事的原文（按话题切）。
        # 话题段是**谁和 AI 的对话**就归谁，所以只有私密层，没有 shared。
        self.episodes = EpisodeStore(self.memories / "episodes")
        # 图片：和记忆同一个真相源目录，scope 分层 + 月份分目录。
        self.media = MediaStore(self.memories / "media")
        self.retriever = Retriever(self.store, self.index, self.embedder,
                                   floor=cosine_floor, top_k=top_k,
                                   strong_floor=strong_floor,
                                   impressions=self.impressions)
        # 转达账本：单独一份 JSON，不进记忆层（理由见 memory/carry.py）。
        self.carries = CarryLedger(self.state_dir / "carries.json")
        # 观察模式：先不真的发出去，给人看过再放行。
        self.observe_store = ObserveStore(self.state_dir)
        # 约会模式：临时提权 -> 限时共享 -> 还原原本的设置。
        # 内存后端有、文件后端原来没有 —— 于是生产用的那个后端
        # 开不了约会模式（facade.start_date_mode 抛「当前环境没有启用约会模式」）。
        self.date_mode = DateModeStore(self.state_dir / "date_mode")
        # 结构化报告：去向记录 + 六分类状态。
        self.reports = ReportLog(self.state_dir / "reports.jsonl")

    # ---- 存储协议 ----
    def append(self, scope: str, fact_type: str, text: str,
               *, owner: str | None = None,
               topic: list[str] | None = None,
               confirmed: bool = False) -> MemoryItem:
        """写一条记忆。

        owner 是**条目的属性**（这条是谁的）：
            私密层只有**一个**（private），scope 字符串里没有身份信息，
            所以「这条是谁的」必须由调用方明确告诉存储层。
        """
        entry = self.store.append(scope, fact_type, text, owner=owner,
                                  topic=topic, confirmed=confirmed)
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
               top_k: int | None = None,
               floor: float | None = None,
               expand: bool = False,
               layers: tuple[str, ...] = ("L1",)) -> list[MemoryItem]:
        # **floor / expand 必须在这里也接受**（v4.8）。
        #
        # 记忆工具调用的是 retriever.search(query, ctx, floor=..., expand=True)。
        # 存储层的 search 早就是「检索器 + 存储协议」的双重身份，
        # 工具层因此直接调它——而它当时只认 (query, ctx, top_k)，
        # 于是每次工具调用都抛 TypeError。
        #
        # 这类「签名少一个可选参数」的故障有一个恶劣性质：
        #     它不抛到顶层（工具层吞掉了），模型看到的是「检索失败」，
        #     然后自动改用另一个能用的工具，于是**功能降级但看起来正常**。
        # 所以存储层的 search 必须与检索器**同签名**。
        hits = self.retriever.search(query, ctx, top_k=top_k,
                                     floor=floor, expand=expand,
                                     layers=layers)
        out: list[MemoryItem] = []
        for h in hits:
            out.append(MemoryItem(
                text=h.text, fact_type=h.fact_type,
                content_hash=h.content_hash, scope=h.scope, file=h.file,
                key=f"{h.file}#{h.content_hash}", score=float(h.score),
                line_start=h.line_start,
                owner=getattr(h, "owner", "") or None,
                mentions=h.mentions,
                mentioned_at=list(h.mentioned_at),
                created_at=h.created_at,
                last_updated=h.last_updated,
                metadata={"cosine": round(h.cosine, 4),
                          "keyword": round(h.keyword, 4),
                          "is_neighbor": h.is_neighbor,
                          "is_impression": h.is_impression,
                          "confidence": round(h.confidence, 4)},
            ))
        return out

    @property
    def strong_floor(self) -> float:
        """给 agent 用的严格相关线。

        工具层用 getattr(retriever, "strong_floor", None) 取它，
        取不到就退回宽松线——那时噪声记忆也会被塞给模型。
        """
        return float(getattr(self.retriever, "strong_floor", 0.52))

    def list_scope_entries(self, scope: str,
                           *, owner: str | None = None) -> list[Any]:
        return self.store.list_scope_entries(scope, owner=owner)

    def list_scope_items(self, scope: str,
                         *, owner: str | None = None) -> list[MemoryItem]:
        return self.store.list_scope_items(scope, owner=owner)

    def sync(self) -> dict:
        """把派生索引与真相源对齐。

        顺序不能换：
            1. 重建 —— 把非 IN_SYNC 的文件重新入索引；
            2. 对账 —— 账本说的块数与向量表实际行数对不上就重建账本；
            3. 清理 —— 旧载体（.npy/.meta.json）在新库建好之后就是冗余。
        """
        stats = dict(self.index.sync_all())
        stats.update(self.index.reconcile())
        stats["legacy_removed"] = self.index.cleanup_legacy()
        return stats

    def close(self) -> None:
        # Windows 上 memmap 句柄不释放会导致目录删不掉。
        self.index.close()

    # ---- 内部 ----
    @staticmethod
    def _item(entry) -> MemoryItem:
        # file / line_start 必须带上（v4.8）：
        #     印象层的证据要指向「哪个文件第几行」，
        #     没有行号，「可核对」就只是说说而已。
        return MemoryItem(text=entry.text, fact_type=entry.fact_type,
                          content_hash=entry.content_hash, scope=entry.scope,
                          file=getattr(entry, "path", "") or "",
                          key=f"#{entry.content_hash}",
                          owner=entry.owner,
                          line_start=getattr(entry, "line_start", 0),
                          mentions=getattr(entry, "mentions", 1),
                          mentioned_at=list(getattr(entry, "mentioned_at", []) or []),
                          created_at=getattr(entry, "created_at", ""),
                          last_updated=getattr(entry, "last_updated", ""),
                          confirmed=getattr(entry, "confirmed", False))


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
        # L2 印象层（内存版，语义与文件版一致）
        from ..core.observe import ObserveStore
        from ..core.report import ReportLog
        from ..memory.date_mode import DateModeStore
        from ..memory.observation import ObservationStore
        from ..memory.episode import InMemoryEpisodeStore
        from ..memory.hint import HintPool
        from ..memory.impression import InMemoryImpressionStore
        self.impressions = InMemoryImpressionStore()
        # 内存版提示池：**不落盘**。内存后端本来就是「进程结束就忘」。
        self.hints = HintPool()
        # 内存版通道：走内存邮箱，方向规则跟文件版一样。
        self.hint_channel = HintChannel(None, me="A", pool=self.hints)
        self.episodes = InMemoryEpisodeStore()
        self.observe_store = ObserveStore()
        self.reports = ReportLog()
        # 设备观察层（内存版）：行程 / 里程 / 作息。
        self.observations = ObservationStore()
        # 约会模式（内存版）。
        self.date_mode = DateModeStore()

    def append(self, scope: str, fact_type: str, text: str,
               *, owner: str | None = None,
               topic: list[str] | None = None,
               confirmed: bool = False) -> MemoryItem:
        h = content_hash(text)
        item = MemoryItem(text=text, fact_type=fact_type, content_hash=h,
                          scope=scope, file="memory", key=f"memory#{h}",
                          owner=owner,
                          topic=list(topic or []),
                          confirmed=confirmed)
        self._scopes.setdefault(scope, []).append(item)
        return item

    def remove(self, scope: str, content_hash: str) -> bool:
        items = self._scopes.get(scope) or []
        keep = [i for i in items if i.content_hash != content_hash]
        self._scopes[scope] = keep
        return len(keep) != len(items)

    def search(self, query: str, ctx: Context,
               top_k: int | None = None,
               floor: float | None = None,
               expand: bool = False,
               layers: tuple[str, ...] = ("L1",)) -> list[MemoryItem]:
        # floor / expand 与文件后端**同签名**（v4.8）。
        # 记忆工具是按统一签名调用的，签名少一个可选参数就是
        # 「工具每次调用都失败」——而失败被吞掉，看起来只是效果差一点。
        # 内存后端没有向量，所以 expand（时间邻居展开）不适用，直接忽略。
        # 隔离在代码里：只遍历 ctx.allowed_scopes 的层，
        # 不存在「模型看到了但忍住没说」的可能。
        #
        # floor 覆盖过滤线；agent 的检索工具传 strong_floor。
        k = top_k or self.top_k
        floor = self.floor if floor is None else floor
        out: list[MemoryItem] = []
        for scope in sorted(ctx.allowed_scopes):
            # 私密层只有一个 -> 隔离靠**行级归属**：
            #     只取 owner 是「我」的那些条目。
            owner = ctx.user if scope == PRIVATE else None
            for item in self._scopes.get(scope, []):
                if owner and item.owner and item.owner != owner:
                    continue
                # 类型名也算进可检索文本（与文件后端一致）：
                # 「我们有哪些纪念日」这类按类型问的查询，
                # 目标记忆的正文里往往没有「纪念日」三个字。
                searchable = item.text + " " + item.fact_type
                score = overlap_ratio(searchable, query)
                if score <= 0.0 or score < floor:
                    continue
                out.append(replace(item, score=round(score, 4)))
        out.sort(key=lambda i: (-i.score, i.key))
        out = out[:k]
        # L2 印象层：与查询相关的**生效中**印象。
        #
        # 两道门：
        #   1. 可见性——自己的私密层不在允许范围里，就一条都不给
        #      （调解形态下 allowed_scopes 只有 shared，于是没有印象）；
        #   2. 状态——只有 active 的（证据够、没过期、没被否认）。
        # 印象不参与事实的 floor 线：它有自己的相关度门槛。
        scope = PRIVATE
        if scope in ctx.allowed_scopes:
            try:
                matches = self.impressions.match(query, ctx.user)
            except Exception:
                matches = []
            for m in matches:
                imp = m.impression
                out.append(MemoryItem(
                    text=imp.statement, fact_type="印象",
                    content_hash=imp.id, scope=scope,
                    file=f"impressions/{scope}/{imp.key}",
                    key=f"impressions/{imp.id}",
                    score=float(m.score),
                    created_at=imp.first_asserted,
                    last_updated=imp.last_updated,
                    metadata={"is_impression": True,
                              "impression_id": imp.id,
                              "confidence": round(imp.confidence, 4)},
                ))
        return out

    def list_scope_entries(self, scope: str,
                           *, owner: str | None = None) -> list[Any]:
        return self._filtered(scope, owner)

    def list_scope_items(self, scope: str,
                         *, owner: str | None = None) -> list[MemoryItem]:
        return self._filtered(scope, owner)

    def _filtered(self, scope: str, owner: str | None) -> list:
        """按 owner 过滤。

        私密层只有一个，隔离靠**行级归属**——
        空的 owner 一律放行（宁可多给，也不因缺字段丢记忆）。
        """
        items = list(self._scopes.get(scope, []))
        if not owner:
            return items
        return [i for i in items if not getattr(i, "owner", None)
                or getattr(i, "owner", None) == owner]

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
