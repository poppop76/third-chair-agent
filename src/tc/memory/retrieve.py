"""混合检索。

三段式打分（5.1 E3）：
    向量余弦 0.60 + 字符 2-gram 关键词 0.25 + 条目类型先验 0.15

隔离是硬性的：只遍历 allowed_scopes 对应的目录，非允许层的 .npy 根本不会被 mmap，
因此不存在「模型看到了但忍住没说」的可能（4.5.4 第一层防护）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

import numpy as np

from ..core.protocol import Context, Document
from ..util.text import char_bigrams, has_number_or_date, overlap_ratio
from .index import VectorIndex
from .scope import PRIVATE, SHARED, scope_dir
from .store import MemoryStore

W_VECTOR = 0.60
W_KEYWORD = 0.25
W_PRIOR = 0.15

TYPE_PRIOR = {
    "约定": 1.00, "计划": 1.00, "纪念日": 1.00,
    "偏好": 0.70, "事件": 0.50, "情绪": 0.20,
}


@dataclass
class Hit:
    scope: str
    file: str
    line_start: int
    text: str
    content_hash: str
    fact_type: str
    cosine: float
    keyword: float
    score: float
    # ---- 时间与频次元数据（v4.7）----
    # 没有它们，模型拿到的是几行一模一样的话，
    # 既说不出「你上周也说过」，也看不出变化。
    mentions: int = 1
    mentioned_at: list[str] = field(default_factory=list)
    created_at: str = ""
    last_updated: str = ""
    topic: list[str] = field(default_factory=list)
    # 是不是「时间邻居」展开进来的（不是直接命中）
    is_neighbor: bool = False
    # ---- L2 印象层（v4.8）----
    # 这条命中不是 L1 的事实，而是一条**印象**（关于人的软判断）。
    is_impression: bool = False
    impression_id: str = ""
    confidence: float = 0.0
    # 这条命中代表多少条**独立证据**（L1 事实 = 1，L2 印象 = 它自己的证据数）
    evidence_count: int = 1
    # 这条是谁的（私密层里用它隔人）。
    # 私密层只有一个，隔离靠**行级归属**，不靠目录层级。
    owner: str = ""

    def to_document(self) -> Document:
        return Document(page_content=self.text, metadata={
            "scope": self.scope,
            "file": self.file,
            "line_start": self.line_start,
            "content_hash": self.content_hash,
            "fact_type": self.fact_type,
            "cosine": round(self.cosine, 4),
            "score": round(self.score, 4),
            # 时间与频次：宿主要用它们判断「这条是不是被反复提起」
            "mentions": self.mentions,
            "mentioned_at": list(self.mentioned_at),
            "created_at": self.created_at,
            "last_updated": self.last_updated,
            "topic": list(self.topic),
            "is_neighbor": self.is_neighbor,
            # 印象层：模型必须知道这条是**软判断**，不是事实。
            "is_impression": self.is_impression,
            "impression_id": self.impression_id,
            "confidence": round(self.confidence, 4),
            "evidence_count": self.evidence_count,
        })


def scopes_of(documents) -> frozenset[str]:
    """从召回结果里取出涉及到的层集合。"""
    return frozenset(d.metadata.get("scope", "") for d in documents)


def _days_between(a: str, b: str) -> int:
    """两个 ISO 日期相差几天（取绝对值）。

    解析不了就返回一个很大的数——
    宁可当成「离得很远、不算邻居」，
    也不要因为一个日期格式怪就把不相干的记忆拉进来。
    """
    from datetime import date
    try:
        da = date.fromisoformat(a[:10])
        db = date.fromisoformat(b[:10])
    except (ValueError, TypeError):
        return 10**6
    return abs((da - db).days)


class Retriever:
    """按 allowed_scopes 硬过滤的检索器。"""

    def __init__(self, store: MemoryStore, index: VectorIndex, embedder,
                 *, floor: float = 0.35, top_k: int = 8,
                 strong_floor: float = 0.52,
                 impressions=None) -> None:
        self.store = store
        self.index = index
        self.embedder = embedder
        # L2 印象层（v4.8）。可以是 None（宿主没提供印象存储）。
        self.impressions = impressions
        self.floor = floor
        self.top_k = top_k
        # 强相关线：低于它的记忆**不给 agent 看**。
        #
        # 为什么需要两条线：
        #   floor        —— 对外检索的宽松线。宿主自己用、调试用，
        #                   召回多一点没关系，宿主能自己看分数。
        #   strong_floor —— 给 agent 的严格线。
        #                   实测：噪声记忆的相似度中位 0.467、最高 0.514，
        #                   宽松线 0.35 之下噪声全都过了线，
        #                   于是模型看到一串「都挺相关」的记忆，
        #                   问什么它都能抓一条来回答——包括问一个
        #                   记忆里根本没有答案的问题。
        #                   0.52 是量出来的分界点（负样本误召 0/4）。
        self.strong_floor = strong_floor

    # ---------- 朴素检索（向量不可用时的回退，垂直切片阶段用） ----------
    def _naive(self, ctx: Context, top_k: int) -> list[Hit]:
        hits: list[Hit] = []
        for scope in sorted(ctx.allowed_scopes):
            for f in self.store.files(scope):
                for e in self.store.read_entries(f):
                    hits.append(Hit(
                        scope=scope,
                        file=f.relative_to(self.store.root).as_posix(),
                        line_start=e.line_start,
                        text=e.text,
                        content_hash=e.content_hash,
                        fact_type=e.fact_type,
                        cosine=0.0,
                        keyword=0.0,
                        score=0.0,
                    ))
        hits.sort(key=lambda h: h.line_start, reverse=True)
        return hits[:top_k]

    # ---------- 向量 + 关键词 ----------
    def _vector_hits(self, ctx: Context, qvec: np.ndarray, top_k: int) -> list[Hit]:
        """向量召回。

        一次取回每个 scope 的全部块与向量（SQLite 载体）：
        一次 SQL + 一次矩阵乘，而不是旧载体那样每个文件一次小矩阵乘。

        召回口径：**每个文件最多 top_k 条，跨文件按分数统一排序**。
        「每文件各取 top_k」是旧口径，候选池大小按它保持不变；
        但旧代码拼接完是**按文件顺序**排的——0.268 分的会排在
        0.342 分的前面，后面再取全局 top_k 就可能取错。
        这里跨文件按分数排，顺序才对。
        """
        hits: list[Hit] = []
        for scope in sorted(ctx.allowed_scopes):
            # 私密层只有一个 -> 隔离靠**行级归属**：
            #     只取 owner 是「我」的那些条目。
            owner = ctx.user if scope == PRIVATE else None
            rows, mat = self.index.load_scope(scope, owner=owner)
            if not rows or len(mat) == 0:
                continue
            sims = np.asarray(mat) @ qvec          # 已归一化 -> 点积即余弦
            # **稳定的 top-k 选择**（v4.7）。
            #
            # 为什么不用 argpartition：它对**同分**条目没有确定的次序，
            # 于是同一个查询每次召回的顺序可能不同——
            # 实测这会让 hit@1 在 87.7% - 96.5% 之间飘。
            # 召回的确定性是基本要求：同一份记忆库、同一个问题，
            # 每次都应该给出同一个顺序。
            #
            # 做法：lexsort 主键 -sims（降序），次键全局序号（升序）。
            # 全局序号按「文件 -> 块」累加，取数时已 ORDER BY file, chunk_index，
            # 所以次序完全确定。
            order = np.lexsort((np.arange(len(sims)), -sims))
            per_file: dict[str, int] = {}
            for idx in order:
                i = int(idx)
                r = rows[i]
                f = r["file"]
                c = per_file.get(f, 0)
                if c >= top_k:
                    continue
                per_file[f] = c + 1
                hits.append(Hit(
                    scope=scope,
                    file=f,
                    line_start=int(r["line_start"]),
                    text=r["text"],
                    content_hash=r["content_hash"],
                    fact_type=r["fact_type"] or "",
                    cosine=float(sims[i]),
                    keyword=0.0,
                    score=0.0,
                    owner=str(r["owner"] or "") if "owner" in r.keys() else "",
                ))
        return hits

    def _keyword_score(self, text: str, query: str,
                        fact_type: str = "", topic=None) -> float:
        """关键词项：**查询被记忆覆盖**的比例。

        类型名也算进可检索文本——
        「我们有哪些纪念日」这种**按类型问**的查询，
        目标记忆的正文里往往没有「纪念日」三个字
        （「11 月 11 日一起过双十一」是纪念日，但字面上没有）。
        不把类型名算进去，这类查询就一条都召不回。

        方向很重要。算「记忆被查询覆盖」的话，
        一条长记忆里只命中两个字会被摊薄成 0.18，
        反而不如一条短记忆——而那不是相关度，是长度。
        查询里的字眼在记忆里出现了多少，才是相关不相关。

        数字/日期同现给 0.25 的加成：
        「十月二十五号」和「10 月 25 号」字面不一样，
        但它们指的是同一件事。
        """
        # 话题标签也算进可检索文本——
        # 「我们最近工作上的事怎么样」这种查询，
        # 目标记忆的正文里可能一个「工作」都没有，
        # 但它的话题标签写着「工作压力」。
        # 不把标签算进去，这类查询就一条都召不回。
        bits = [text]
        if fact_type:
            bits.append(fact_type)
        for t in (topic or []):
            bits.append(str(t))
        searchable = " ".join(bits)
        cover = overlap_ratio(searchable, query)
        bonus = 0.25 if has_number_or_date(text) and has_number_or_date(query) else 0.0
        return min(1.0, cover + bonus)

    # ---------- 对外 ----------
    def invoke(self, query: str, ctx: Context, top_k: int | None = None) -> list[Document]:
        """只返回结果，不改 ctx。

        需要知道注入了哪些层时，用 scopes_of(documents) 取，
        或直接用 search() 并配合 with_injected() 构造新的 Context。
        """
        return [h.to_document() for h in self.search(query, ctx, top_k)]

    def search(self, query: str, ctx: Context, top_k: int | None = None,
               floor: float | None = None, expand: bool = False,
               neighbor_days: int = 3, neighbor_limit: int = 3,
               layers: tuple[str, ...] = ("L1",)) -> list[Hit]:
        """检索（对外入口）。

        **层由参数决定，不由这个入口替所有人决定。**
        以前这里是「L1 事实 + L2 印象」一把梭——
        于是所有走这个入口的调用方（插件 API、审计、工具回退）
        都会一次拿到两层，模型看到的是**混在一起排的**事实和印象，
        而「这是事实还是印象」这件事本来就该由**问法**决定：
            问「我们之前说过什么」 -> L1 事实
            问「他是个什么样的人」 -> L2 印象
            问「上次那次我们聊了什么」 -> L3 情景（原话，另有工具）
        所以层现在是显式参数：默认只查 L1，
        要 L2 就写清楚（`layers=("L1", "L2")`）。

        分级下钻（drill）仍然是另一条路：
        它是「先 L1、不够再 L2」的**策略**，不是「两层一起查」。
        """
        out: list[Hit] = []
        want = {str(x).upper() for x in (layers or ("L1",))}
        if "L1" in want:
            out.extend(self.search_facts(
                query, ctx, top_k=top_k, floor=floor, expand=expand,
                neighbor_days=neighbor_days, neighbor_limit=neighbor_limit))
        if "L2" in want:
            out.extend(self.search_impressions(query, ctx))
        return out

    def search_impressions(self, query: str, ctx: Context,
                           top_k: int = 3) -> list[Hit]:
        """只查 L2 印象层。"""
        try:
            qvec = self.embedder.encode([query])[0]
        except Exception:
            qvec = None
        return self._impression_hits(query, ctx, qvec, top_k=top_k)

    def search_facts(self, query: str, ctx: Context, top_k: int | None = None,
                     floor: float | None = None, expand: bool = False,
                     neighbor_days: int = 3,
                     neighbor_limit: int = 3) -> list[Hit]:
        """只查 L1 事实层。

        floor 参数覆盖过滤线。agent 的检索工具传 strong_floor，
        只把**够相关**的记忆给模型；对外的 memory.search() 用默认的宽松线。
        """
        top_k = top_k or self.top_k
        floor = self.floor if floor is None else floor
        try:
            qvec = self.embedder.encode([query])[0]
            hits = self._vector_hits(ctx, qvec, top_k * 3)
        except Exception:
            hits = self._naive(ctx, top_k)

        # 失效过滤：content_hash 在当前 MD 里找不到的条目直接剔除（5.1 E2）
        hits = self._enrich(hits)

        for h in hits:
            # getattr 而不是直接取属性：
            # 命中对象的形状不保证一致（宿主可能给自定义的命中类型，
            # 测试里也有精简的替身）。这里多读一个**可选**字段，
            # 缺了就当没有话题标签，不该让整条检索挂掉。
            h.keyword = self._keyword_score(h.text, query, h.fact_type,
                                            getattr(h, "topic", None))
            # 负余弦截到 0：词袋语义下负相关就是「没关系」，
            # 不是「更不像」。留着负数会让哈希嵌入器的噪声
            # 把关键词命中的条目硬压到门槛以下。
            h.cosine = max(0.0, h.cosine)
            h.score = (W_VECTOR * h.cosine + W_KEYWORD * h.keyword
                       + W_PRIOR * TYPE_PRIOR.get(h.fact_type, 0.5))

        # L2 印象：与查询相关的**生效中**印象。
        #
        # 顺序上放在这里算、最后拼在结果后面：
        #     印象是**线索**，事实才是**答案**。
        #     两者混在一起排序，会让一条印象压过一条确定的事实。
        imp_hits = self._impression_hits(query, ctx, qvec)

        if not hits:
            return imp_hits
        # 过滤用「或」：两个证据通道里至少一个够强就保留。
        #
        # 为什么不能只看总分：先验最多只贡献 0.15，
        # 所以「关键词完全命中 + 向量是噪声」的组合总分只有 0.25，
        # 永远过不了 0.35 的门槛——关键词这条路会被彻底堵死。
        # 而门槛的本来目的是「别把不相关的召回出来」，
        # 那就该问「有没有一条证据够强」，而不是「加权后够不够高」。
        # 排序仍然用加权和，两个通道都强的东西排在前面。
        best = max(max(h.cosine, h.keyword) for h in hits)
        if best < floor:
            return imp_hits
        hits.sort(key=lambda h: -h.score)
        top = hits[:top_k]
        if expand:
            # 时间邻居：命中点前后几天的其他条目。
            # 它们**不是答案**，是让模型看得出「变化」的上下文，
            # 所以用 is_neighbor 标出来，工具层会分开显示。
            top = top + self.expand_neighbors(top, ctx,
                                              days=neighbor_days,
                                              limit=neighbor_limit)
        return top + imp_hits

    # ---------- L2 印象层 ----------

    def _impression_hits(self, query: str, ctx: Context, qvec,
                         top_k: int = 3) -> list[Hit]:
        """把相关的**生效中**印象转成命中。

        三道门（都在代码里，不靠模型自觉）：

        1. **可见性**：只有 ctx.allowed_scopes 里含自己的私密层时才有印象。
           调解形态的 allowed_scopes 只有 shared —— 所以调解时一条印象都不给。
           这不是「小心一点」，是结构上取不到。
        2. **状态**：只有 status=active 的（证据够、没过期、没被否认）。
        3. **相关度**：语义或字面任一通道够强。
        """
        # getattr 而不是 self.impressions：
        #     有一批测试用 Retriever.__new__(Retriever) 直接造对象（不走 __init__），
        #     那种对象上没有这个属性。用属性访问会 AttributeError，
        #     而这条路径只是「没有印象层」，不该炸。
        if getattr(self, "impressions", None) is None:
            return []
        scope = PRIVATE
        if scope not in ctx.allowed_scopes:
            return []
        try:
            matches = self.impressions.match(query, ctx.user, qvec=qvec,
                                             embedder=self.embedder)
        except Exception:
            return []
        out: list[Hit] = []
        for m in matches[:max(1, top_k)]:
            imp = m.impression
            out.append(Hit(
                scope=scope,
                file=f"impressions/{scope}/{imp.key}",
                line_start=0,
                text=imp.statement,
                content_hash=imp.id,
                fact_type="印象",
                cosine=m.cosine,
                keyword=m.keyword,
                score=m.score,
                is_impression=True,
                impression_id=imp.id,
                confidence=imp.confidence,
                # 印象是**多条事实的归纳**，一条印象顶多条证据——
                # 下钻的「证据已够」判据要用这个数。
                evidence_count=len(imp.evidence),
                created_at=imp.first_asserted,
                last_updated=imp.last_updated,
                topic=[imp.key],
            ))
        return out

    def _enrich(self, hits: Iterable[Hit]) -> list[Hit]:
        """剔除失效条目，并**把元数据贴上去**。

        为什么必须做这一步（v4.7）：
            实测：同一条内容隔 10 天说了 3 次，召回 3 条、score 完全相同、
            **没有日期没有次数**。模型拿到的是三行一模一样的话，
            既说不出「你上周也说过」，也看不出「周一累 → 周五好了」的变化。

        信息一直在 MD 里（front-matter + 元数据行），
            是**读的时候没读出来**——不是没有，是没带。
        """
        alive: dict[str, dict[str, object]] = {}
        out: list[Hit] = []
        for h in hits:
            if h.scope not in alive:
                alive[h.scope] = {
                    e.content_hash: e
                    for f in self.store.files(h.scope)
                    for e in self.store.read_entries(f)
                }
            e = alive[h.scope].get(h.content_hash)
            if e is None:
                # MD 里已经没有了 -> 失效条目（5.1 E2）
                continue
            h.mentions = e.mentions
            h.mentioned_at = list(e.mentioned_at)
            h.created_at = e.created_at
            h.last_updated = e.last_updated
            h.topic = list(e.topic)
            out.append(h)
        return out

    # ---------- 时间邻居展开 ----------

    def expand_neighbors(self, hits: list[Hit], ctx: Context, *,
                         days: int = 3, limit: int = 3) -> list[Hit]:
        """展开**时间邻居**：命中点前后若干天内的其他条目。

        为什么需要：
            近重复会把「变化」吃掉——周一「我好累」、周五「今天好多了」，
            只召回一条的话，模型会得出「TA 一直在为这事困扰」的错误结论。
            把同一段时间里前后发生的事一起给它，它才看得出变化。

        邻居的定义是**时间相邻**，不是语义相近：
            语义相近的本来就进 top_k 了。
            这里要补的是「同一段时间里前后发生的事」——那是纯时间关系，
            而向量恰恰看不见时间。

        边界：只展开**同一层**、且不超过 limit 条。
            邻居是上下文，不是答案——给太多就变成噪音。
        """
        if not hits or limit <= 0:
            return []
        seen = {(h.scope, h.content_hash) for h in hits}
        # 收集命中点的日期
        anchors: list[tuple[str, str]] = []
        for h in hits:
            d = (h.created_at or "")[:10]
            if d:
                anchors.append((h.scope, d))
        if not anchors:
            return []
        out: list[Hit] = []
        for scope in sorted(ctx.allowed_scopes):
            scope_dates = [d for sc, d in anchors if sc == scope]
            if not scope_dates:
                continue
            for f in self.store.files(scope):
                for e in self.store.read_entries(f):
                    key = (scope, e.content_hash)
                    if key in seen:
                        continue
                    d = (e.created_at or "")[:10]
                    if not d:
                        continue
                    delta = min(_days_between(d, a) for a in scope_dates)
                    if delta > days:
                        continue
                    out.append(Hit(
                        scope=scope,
                        file=f.relative_to(self.store.root).as_posix(),
                        line_start=e.line_start,
                        text=e.text,
                        content_hash=e.content_hash,
                        fact_type=e.fact_type,
                        cosine=0.0, keyword=0.0, score=0.0,
                        mentions=e.mentions,
                        mentioned_at=list(e.mentioned_at),
                        created_at=e.created_at,
                        last_updated=e.last_updated,
                        topic=list(e.topic),
                        is_neighbor=True,
                    ))
        out.sort(key=lambda h: h.created_at)
        return out[:limit]
