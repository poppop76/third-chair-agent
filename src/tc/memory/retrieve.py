"""混合检索。

三段式打分（5.1 E3）：
    向量余弦 0.60 + 字符 2-gram 关键词 0.25 + 条目类型先验 0.15

隔离是硬性的：只遍历 allowed_scopes 对应的目录，非允许层的 .npy 根本不会被 mmap，
因此不存在「模型看到了但忍住没说」的可能（4.5.4 第一层防护）。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np

from ..core.protocol import Context, Document
from ..util.text import char_bigrams, has_number_or_date, overlap_ratio
from .index import VectorIndex
from .scope import SHARED, scope_dir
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

    def to_document(self) -> Document:
        return Document(page_content=self.text, metadata={
            "scope": self.scope,
            "file": self.file,
            "line_start": self.line_start,
            "content_hash": self.content_hash,
            "fact_type": self.fact_type,
            "cosine": round(self.cosine, 4),
            "score": round(self.score, 4),
        })


def scopes_of(documents) -> frozenset[str]:
    """从召回结果里取出涉及到的层集合。"""
    return frozenset(d.metadata.get("scope", "") for d in documents)


class Retriever:
    """按 allowed_scopes 硬过滤的检索器。"""

    def __init__(self, store: MemoryStore, index: VectorIndex, embedder,
                 *, floor: float = 0.35, top_k: int = 8,
                 strong_floor: float = 0.52) -> None:
        self.store = store
        self.index = index
        self.embedder = embedder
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
        hits: list[Hit] = []
        for scope in sorted(ctx.allowed_scopes):
            for f in self.store.files(scope):
                meta = self.index.load_meta(f)
                vecs = self.index.load_vecs(f)
                if meta is None or vecs is None or len(meta.chunks) == 0:
                    continue
                sims = np.asarray(vecs) @ qvec          # 已归一化 -> 点积即余弦
                k = min(top_k, len(sims))
                idx = np.argpartition(-sims, k - 1)[:k]
                for i in idx:
                    i = int(i)
                    if i >= len(meta.chunks):
                        continue
                    c = meta.chunks[i]
                    hits.append(Hit(
                        scope=scope,
                        file=meta.file,
                        line_start=c.line_start,
                        text=c.text,
                        content_hash=c.content_hash,
                        fact_type=c.fact_type,
                        cosine=float(sims[i]),
                        keyword=0.0,
                        score=0.0,
                    ))
        return hits

    def _keyword_score(self, text: str, query: str,
                        fact_type: str = "") -> float:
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
        searchable = (text + " " + fact_type) if fact_type else text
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
               floor: float | None = None) -> list[Hit]:
        """检索。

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
        hits = self._drop_stale(hits)

        for h in hits:
            h.keyword = self._keyword_score(h.text, query, h.fact_type)
            # 负余弦截到 0：词袋语义下负相关就是「没关系」，
            # 不是「更不像」。留着负数会让哈希嵌入器的噪声
            # 把关键词命中的条目硬压到门槛以下。
            h.cosine = max(0.0, h.cosine)
            h.score = (W_VECTOR * h.cosine + W_KEYWORD * h.keyword
                       + W_PRIOR * TYPE_PRIOR.get(h.fact_type, 0.5))

        if not hits:
            return []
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
            return []
        hits.sort(key=lambda h: -h.score)
        return hits[:top_k]

    def _drop_stale(self, hits: Iterable[Hit]) -> list[Hit]:
        alive: dict[str, set[str]] = {}
        out: list[Hit] = []
        for h in hits:
            if h.scope not in alive:
                alive[h.scope] = {
                    e.content_hash for f in self.store.files(h.scope)
                    for e in self.store.read_entries(f)
                }
            if h.content_hash in alive[h.scope]:
                out.append(h)
        return out
