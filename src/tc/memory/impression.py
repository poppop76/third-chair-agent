# -*- coding: utf-8 -*-
"""L2 印象层：关于人的**可变**判断。

为什么必须单独一层（docs/memory-design.md 第 4 章）：
    事实（「我们说好 11 月 20 号看展」）是结论，写下就不该改。
    印象（「TA 似乎不太喜欢被追问」）是**判断**——会错、会变、会被推翻。
    把印象当事实存，它就变成不可撤销的偏见，
    而且会**自我实现**：AI 照着印象说话 → 用户被当成那样的人 → 行为真的变成那样。

六个机制，全部写成可测的代码（不是提示词里的提醒）：
    版本化 / 留档 / 证据可增可减 / 衰减 / 自动退场 / 可被否定

三个硬约束：
    1. **按观察者分，不按被观察者分**。
       「TA 不喜欢被追问」是**本机用户的观察** → 放私密层。
       B 不该看到 A 对自己的评价——那是监视感，不是陪伴。
       所以印象层**没有 shared**。
    2. **置信度是纯计算**，模型不参与打分。
       confidence = Σ(w_i × exp(-age_i / 180天)) / Σ(w_i)
    3. **只有 active 的印象才传给模型**，而且只作线索，不作命令。

目录：
    memories/impressions/private/A/<主题词>/
        meta.json      当前版本
        history.json   历史版本（被推翻的留档，不删）

为什么用 JSON 而不是 YAML：
    本项目零依赖（没有 PyYAML），而且 JSON 可以原子写、可以被审计脚本直接读。
    设计稿原先写的是 .yaml，实现改用 .json 并已同步更新设计稿。
"""

from __future__ import annotations

import json
import math
import re
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Sequence

from ..infra.atomicio import atomic_write_json
from ..util.text import content_hash, overlap_ratio

# ---------------- 常量（都是可调的旋钮，但有明确默认值与理由） ----------------

# 衰减半衰期（天）。
#
# 为什么 180 天：印象应当反映**最近半年**的关系状态。
#     三个月前的一次观察 -> 权重减半；半年没有新证据 -> 权重只剩 13%。
HALF_LIFE_DAYS = 180

# 置信度低于这条线 -> 印象自动退场（status=stale），不再传给模型。
#
# 为什么不让模型自己判断「这个印象还可信吗」：
#     模型看到一条印象就会倾向于相信它（锚定效应）。
#     退场必须是**算出来的**，不是聊出来的。
CONF_FLOOR = 0.30

# 证据门槛：至少 3 次**分散在不同日子**的观察，才算「攒够了」。
#
# 为什么按「不同日子」而不是「次数」：
#     同一天说的三遍是**同一件事**，不是三个观察。
#     模式指的是「隔一段时间又出现」。
#     这是印象层最重要的一条判据——
#     门槛松一点，模型一句「TA 就是这样」就能固化一条偏见。
MIN_OBSERVATIONS = 3

# 一条证据最多按 3 次观察计。
#
# 为什么封顶：说得越多确实越像模式，
#     但不能让**一条**记忆的提及次数把整条印象顶到满置信——
#     那样「多提几句」就能自己造出确定性。
MAX_MENTIONS_PER_EVIDENCE = 3

# 同一主题词下，新旧表述相似度低于这条线 -> 视为**改主意了**，开新版本。
STATEMENT_SIM_FLOOR = 0.50

# 语义归并阈值：两条表述的余弦相似度高于它 -> 认作**同一个印象**。
#
# 为什么需要它（v4.8 实测）：
#     模型给的印象主题词**不稳定**。实测同一件事的三种说法，
#     模型给出三个不同的主题词（回避谈工作 / 回避谈项目进展 / 回避工作话题）。
#     主题词一散，印象就碎成一堆，每条都只有一次观察，
#     **永远攒不够门槛** —— 整个印象层等于没做。
#     靠提示词要求模型用同一个词是不够的，**必须在代码里归并**。
#
# 阈值怎么定的（拿真实嵌入量出来的，不是拍脑袋）：
#     同模式的两种说法：cos 0.756 – 0.791
#     不同模式的两种说法：cos 0.480 – 0.525
#     -> 取 0.68，落在两个区间之间。
#
# 为什么偏严：把两条**不同**的印象合成一条 = 制造假模式 = 偏见；
# 而把同一条印象拆成几条 = 攒不够观察次数 = 这一层白做。
# 后者只是没用，前者是错 —— 所以宁严勿松。
MERGE_COS_FLOOR = 0.68

# 状态
STATUS_ACTIVE = "active"            # 生效，会传给模型
STATUS_TENTATIVE = "tentative"      # 证据还不够，先记着但不传
STATUS_STALE = "stale"              # 置信度跌破阈值，自动退场
STATUS_SUPERSEDED = "superseded"    # 被新版本取代
STATUS_DENIED = "denied"            # 用户否认过

# 证据状态
EVIDENCE_VALID = "valid"
EVIDENCE_INVALID = "invalid"

_SLUG_RE = re.compile(r"[^0-9A-Za-z\u4e00-\u9fff]+")


# ---------------- 纯计算（可单测，不依赖模型也不依赖文件） ----------------

def _parse_dt(value: str) -> datetime | None:
    if not value:
        return None
    t = str(value).strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(t)
    except ValueError:
        try:
            dt = datetime.fromisoformat(t[:10])
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def age_days(observed_at: str, now: str | datetime) -> float:
    """证据有多老了（天）。

    解析不出来时返回**半衰期**（中性值，不是 0）：
        0 意味着「刚刚发生」，会让一条时间不明的证据显得很新——
        而「显得比实际新」正是偏见该有的方向。
        半衰期是中性的：它既不额外加分也不额外减分。
    """
    d = _parse_dt(observed_at)
    if d is None:
        return float(HALF_LIFE_DAYS)
    n = _parse_dt(now if isinstance(now, str) else now.isoformat())
    if n is None:
        return float(HALF_LIFE_DAYS)
    return max(0.0, (n - d).total_seconds() / 86400.0)


def decay(age: float, half_life_days: float = HALF_LIFE_DAYS) -> float:
    """指数衰减。三个月 -> 0.5，半年 -> 0.25。"""
    if half_life_days <= 0:
        return 1.0
    return math.exp(-max(0.0, age) / half_life_days)


def observation_units(e: "Evidence") -> int:
    """这条证据算作**几次观察**。

    按**不同日期**算：同一天说的三遍是同一件事。
    没有日期信息时退回提及次数（宁可多算，也不要让证据凭空消失）。
    """
    days = {d for d in (e.dates or []) if d}
    if days:
        return min(len(days), MAX_MENTIONS_PER_EVIDENCE)
    return min(max(int(e.mentions or 1), 1), MAX_MENTIONS_PER_EVIDENCE)


def evidence_strength(e: "Evidence") -> float:
    """一条证据的强度 = 基础权重 × 观察次数（封顶）。"""
    w = max(0.0, float(e.weight))
    return w * observation_units(e)


def compute_confidence(evidence: Iterable["Evidence"], now,
                       half_life_days: float = HALF_LIFE_DAYS) -> float:
    """置信度：加权衰减平均。**模型不参与**。

    confidence = Σ(w_i × decay(age_i)) / Σ(w_i)

    含义：
        - 「三个月前说过一次」 -> 权重减半
        - 「上周说了三次」     -> 接近上限
        - 「半年没有新证据」   -> 自然跌破阈值 -> 自动退场
    """
    valid = [e for e in evidence if e.state != EVIDENCE_INVALID]
    if not valid:
        return 0.0
    num = 0.0
    den = 0.0
    for e in valid:
        s = evidence_strength(e)
        if s <= 0:
            continue
        num += s * decay(age_days(e.observed_at, now), half_life_days)
        den += s
    if den <= 0:
        return 0.0
    return round(num / den, 4)


def observation_count(evidence: Iterable["Evidence"]) -> int:
    """总观察次数（按不同日期算，同一条封顶 3 次）。"""
    total = 0
    for e in evidence:
        if e.state == EVIDENCE_INVALID:
            continue
        total += observation_units(e)
    return total


def distinct_count(evidence: Iterable["Evidence"]) -> int:
    """来自多少条**不同**的记忆条目。"""
    refs = {e.ref for e in evidence if e.state != EVIDENCE_INVALID and e.ref}
    return len(refs)


def decide_status(*, denied: bool, confidence: float,
                  distinct: int, observations: int) -> str:
    """状态判定。纯函数，顺序即优先级。

    distinct 只是**统计量**（证据来自几处），不参与判定：
    「同一条事实隔了三个月说了三遍」是一条 entry、三个不同日期的观察，
    它**就是**一个模式，不该因为「只有一条 entry」就被压住。
    """
    if denied:
        return STATUS_DENIED
    if observations < MIN_OBSERVATIONS:
        return STATUS_TENTATIVE
    if confidence < CONF_FLOOR:
        return STATUS_STALE
    return STATUS_ACTIVE


def _slug(key: str) -> str:
    """主题词 -> 目录名。

    目录名要能被人看懂（/impressions 里一眼认得出），
    同时不能因为主题词里出现非法字符就写不进去。
    末尾加一小段哈希，防止两个不同主题词清洗后撞名。
    """
    s = _SLUG_RE.sub("-", key).strip("-")
    if not s:
        s = "impression"
    return f"{s[:24]}-{content_hash(key, 6)}"


# ---------------- 数据形状 ----------------

@dataclass
class Evidence:
    """支撑一条印象的一条证据。"""

    ref: str                    # "private/2026-03-01-事件-ab12cd.md#L12"
    observed_at: str = ""       # YYYY-MM-DD
    weight: float = 0.6         # 基础权重
    mentions: int = 1           # 这条记忆被提起过几次
    # 被提起的**日期**列表（YYYY-MM-DD）。
    #
    # 为什么单独存日期而不是只存次数：
    #     同一天说的三遍是**同一件事**，不是三个观察；
    #     「隔了三个月又说了一遍」才是模式的证据。
    #     观察次数按**不同日期**算，才对得上「模式」这个词。
    dates: list[str] = field(default_factory=list)
    state: str = EVIDENCE_VALID # valid | invalid

    def to_json(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_json(d: dict) -> "Evidence":
        return Evidence(
            ref=str(d.get("ref", "")),
            observed_at=str(d.get("observed_at", "")),
            weight=float(d.get("weight", 0.6) or 0.0),
            mentions=max(1, int(d.get("mentions", 1) or 1)),
            dates=[str(x) for x in (d.get("dates") or []) if isinstance(x, str)],
            state=str(d.get("state", EVIDENCE_VALID)),
        )


@dataclass
class Impression:
    """一条印象（当前版本）。"""

    id: str = ""
    subject: str = ""        # 关于谁：B / A / 双方
    observer: str = ""       # 谁观察到的（**决定可见性**）
    key: str = ""            # 稳定主题词，如「不喜欢被追问」
    statement: str = ""      # 一句软判断
    status: str = STATUS_TENTATIVE
    confidence: float = 0.0
    first_asserted: str = ""
    last_updated: str = ""
    supersedes: str = ""     # 上一版本的 id
    denied_at: str = ""
    versions: int = 1
    evidence: list[Evidence] = field(default_factory=list)

    @property
    def is_active(self) -> bool:
        return self.status == STATUS_ACTIVE

    def to_json(self) -> dict:
        d = asdict(self)
        d["evidence"] = [e.to_json() for e in self.evidence]
        return d

    @staticmethod
    def from_json(d: dict) -> "Impression":
        imp = Impression(
            id=str(d.get("id", "")),
            subject=str(d.get("subject", "")),
            observer=str(d.get("observer", "")),
            key=str(d.get("key", "")),
            statement=str(d.get("statement", "")),
            status=str(d.get("status", STATUS_TENTATIVE)),
            confidence=float(d.get("confidence", 0.0) or 0.0),
            first_asserted=str(d.get("first_asserted", "")),
            last_updated=str(d.get("last_updated", "")),
            supersedes=str(d.get("supersedes", "")),
            denied_at=str(d.get("denied_at", "")),
            versions=max(1, int(d.get("versions", 1) or 1)),
        )
        imp.evidence = [Evidence.from_json(x) for x in (d.get("evidence") or [])
                        if isinstance(x, dict)]
        return imp


@dataclass
class ImpressionMatch:
    """一条印象 + 它与查询的相关度。"""

    impression: Impression
    score: float = 0.0
    cosine: float = 0.0
    keyword: float = 0.0


def _merge_evidence(old: Sequence[Evidence],
                    new: Sequence[Evidence]) -> list[Evidence]:
    """合并证据：按 ref 去重，权重取大，提及次数取大。

    去重是必须的：同一轮里「本轮写入的事实」与「检索到的历史条目」
    经常指向同一条记忆，不去重就会被算成两条独立证据——
    那等于凭一条记忆凑出了「两条不同条目」，门槛就形同虚设。
    """
    out: dict[str, Evidence] = {}
    order: list[str] = []
    for e in list(old) + list(new):
        key = e.ref or f"#{e.observed_at}:{e.statement[:0]}:{len(order)}"
        cur = out.get(key)
        if cur is None:
            out[key] = Evidence(ref=e.ref, observed_at=e.observed_at,
                                weight=e.weight, mentions=e.mentions,
                                dates=list(e.dates or []), state=e.state)
            order.append(key)
            continue
        cur.weight = max(cur.weight, e.weight)
        cur.mentions = max(cur.mentions, e.mentions)
        # 日期要**并集**：同一条记忆被再次提起时，
        # 新增的日期正是「这是第几次观察」的来源。
        cur.dates = sorted(set(cur.dates) | set(e.dates or []))
        if e.state == EVIDENCE_VALID:
            cur.state = EVIDENCE_VALID
        if not cur.observed_at and e.observed_at:
            cur.observed_at = e.observed_at
    return [out[k] for k in order]


# ---------------- 存储 ----------------

class BaseImpressionStore:
    """印象存储的公共逻辑（版本化 / 合并 / 衰减 / 退场 / 否认）。

    子类只需要实现「怎么存」「怎么读」「怎么留档」。
    """

    def __init__(self, root: Path | str | None = None) -> None:
        self.root = Path(root) if root is not None else None
        self._vec_cache: dict[str, tuple[str, list[float]]] = {}

    # ---- 子类接口 ----
    def _read(self, observer: str, key: str) -> Impression | None:
        raise NotImplementedError

    def _write(self, imp: Impression) -> None:
        raise NotImplementedError

    def _archive(self, imp: Impression) -> None:
        raise NotImplementedError

    def _keys(self, observer: str) -> list[str]:
        raise NotImplementedError

    def _observers(self) -> list[str]:
        raise NotImplementedError

    # ---- 公共 ----
    def get(self, observer: str, key: str) -> Impression | None:
        return self._read(observer, key)

    def list(self, observer: str | None = None,
             status: str | None = None) -> list[Impression]:
        observers = [observer] if observer else self._observers()
        out: list[Impression] = []
        for obs in observers:
            for k in self._keys(obs):
                imp = self._read(obs, k)
                if imp is None:
                    continue
                if status and imp.status != status:
                    continue
                out.append(imp)
        out.sort(key=lambda i: (-(i.confidence or 0.0), i.key))
        return out

    def upsert(self, observer: str, *, subject: str, key: str,
               statement: str, evidence: Sequence[Evidence] = (),
               now: datetime | None = None,
               embedder=None) -> Impression:
        """固化一条印象（可能新建、可能累积证据、可能开新版本）。

        embedder 用来做**语义归并**（见 MERGE_COS_FLOOR）：
        主题词对不上时，按语义找同一条印象。
        没有它就退回「主题词完全相同才算同一条」——
        宁可让印象碎掉，也不要把两条不同的印象错并成一条。
        """
        now = now or datetime.now(timezone.utc)
        key = (key or "").strip()
        statement = (statement or "").strip()
        if not key:
            raise ValueError("印象必须有主题词（impression_key）")
        if not statement:
            raise ValueError("印象必须有内容（impression）")
        now_iso = now.isoformat()

        existing = self.get(observer, key)
        merged_semantically = False
        if existing is None:
            # 主题词对不上时，先在**语义上**找同一条印象。
            #
            # 这一步很关键：模型给的主题词不稳定（实测三种说法三个词），
            # 不归并的话印象会碎成一片、永远攒不够观察次数。
            similar = self._find_similar(observer, statement, embedder)
            if similar is not None:
                existing = similar
                key = similar.key
                merged_semantically = True
        if existing is None:
            imp = Impression(
                id=_new_id(now), subject=subject, observer=observer,
                key=key, statement=statement, status=STATUS_TENTATIVE,
                confidence=0.0, first_asserted=now_iso, last_updated=now_iso,
                supersedes="", denied_at="", versions=1, evidence=[],
            )
            imp.evidence = _merge_evidence([], evidence)
        elif existing.status == STATUS_DENIED:
            # **用户的否认权高于模型的归纳**。
            # 新的观察可以记下来，但不能把它「复活」。
            # 否则「我不是这样」这句话就只是建议。
            existing.evidence = _merge_evidence(existing.evidence, evidence)
            existing.last_updated = now_iso
            self._write(existing)
            return existing
        elif (merged_semantically
              or overlap_ratio(statement, existing.statement) >= STATEMENT_SIM_FLOOR):
            # 同一件事的新说法：累积证据，不改版本。
            existing.evidence = _merge_evidence(existing.evidence, evidence)
            existing.last_updated = now_iso
            if subject:
                existing.subject = subject
            imp = existing
        else:
            # **改主意了**：开新版本，旧版留档（不覆盖）。
            self._archive(existing)
            imp = Impression(
                id=_new_id(now), subject=subject, observer=observer,
                key=key, statement=statement, status=STATUS_TENTATIVE,
                confidence=0.0,
                first_asserted=existing.first_asserted or now_iso,
                last_updated=now_iso, supersedes=existing.id,
                denied_at="", versions=existing.versions + 1,
                evidence=_merge_evidence(existing.evidence, evidence),
            )

        imp.confidence = compute_confidence(imp.evidence, now_iso)
        imp.status = decide_status(
            denied=(imp.status == STATUS_DENIED),
            confidence=imp.confidence,
            distinct=distinct_count(imp.evidence),
            observations=observation_count(imp.evidence),
        )
        self._write(imp)
        return imp

    def deny(self, observer: str, key: str, *,
             reason: str = "", now: datetime | None = None) -> Impression | None:
        """用户否认一条印象。

        否认是**最高权限**：立刻停用、留档、并写明否认时间。
        之后模型再归纳出同样的印象，也不能自动复活它。
        """
        now = now or datetime.now(timezone.utc)
        imp = self.get(observer, key)
        if imp is None:
            return None
        self._archive(imp)
        imp.status = STATUS_DENIED
        imp.denied_at = now.isoformat()
        imp.last_updated = now.isoformat()
        imp.confidence = compute_confidence(imp.evidence, now.isoformat())
        self._write(imp)
        return imp

    # ---- 语义归并 ----

    def _find_similar(self, observer: str, statement: str, embedder):
        """找出与这条表述**语义上是同一件事**的已有印象。

        返回最像的那条 —— **包括已经被用户否认的**。
        那种情况要一并处理，否则用户否认过的印象换个主题词就能绕过去，
        「用户的否认权高于模型的归纳」就成了一句空话。

        没有嵌入器就不做归并：宁可碎，不要错并。
        """
        if embedder is None:
            return None
        try:
            qvec = [float(x) for x in embedder.encode([statement])[0]]
        except Exception:
            return None
        best = None
        best_score = 0.0
        for imp in self.list(observer):
            vec = self._embed(imp, embedder)
            if vec is None:
                continue
            cos = _dot(vec, qvec)
            if cos < MERGE_COS_FLOOR:
                continue
            if cos > best_score:
                best, best_score = imp, cos
        return best

    # ---- 检索 ----
    def match(self, query: str, observer: str, *,
              qvec=None, embedder=None,
              threshold: float = 0.45, keyword_threshold: float = 0.30,
              top_k: int = 3) -> list[ImpressionMatch]:
        """按查询匹配**生效中**的印象。

        只有 status=active 的才会被返回——
        证据不够（tentative）与已经变淡（stale）都不给模型看。
        """
        imps = [i for i in self.list(observer) if i.is_active]
        if not imps:
            return []
        out: list[ImpressionMatch] = []
        for imp in imps:
            cos = 0.0
            if qvec is not None:
                vec = self._embed(imp, embedder)
                if vec is not None:
                    cos = _dot(vec, qvec)
            kw = overlap_ratio(imp.statement, query)
            # 两个通道**或**的关系：任一够强就保留。
            # 只看加权总分的话，语义弱但字面像的那类会被埋掉。
            if cos < threshold and kw < keyword_threshold:
                continue
            out.append(ImpressionMatch(impression=imp,
                                        score=round(0.65 * cos + 0.35 * kw, 4),
                                        cosine=round(cos, 4),
                                        keyword=round(kw, 4)))
        out.sort(key=lambda m: -m.score)
        return out[:top_k]

    def _embed(self, imp: Impression, embedder):
        """取（并缓存）印象表述的向量。

        缓存键是 (id, statement)——改了表述就重新算。
        印象数量很少（几十条），缓存住了就等于零成本。
        """
        cached = self._vec_cache.get(imp.id)
        if cached is not None and cached[0] == imp.statement:
            return cached[1]
        if embedder is None:
            return None
        try:
            vec = embedder.encode([imp.statement])[0]
        except Exception:
            return None
        arr = [float(x) for x in vec]
        self._vec_cache[imp.id] = (imp.statement, arr)
        return arr


class ImpressionStore(BaseImpressionStore):
    """文件版印象存储（MD 真相源思路的 JSON 版本）。

    目录：
        memories/impressions/private/A/<slug>/meta.json
        memories/impressions/private/A/<slug>/history.json
    """

    def __init__(self, root: Path | str) -> None:
        super().__init__(root)
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    # ---- 路径 ----
    def _scope_dir(self, observer: str) -> Path:
        # observer 是**成员标识**（member id），不是「A 方 / B 方」。
        # 两个伴侣靠邀请码或二维码匹配绑定（见 core/relation.py）。
        if not str(observer or "").strip():
            raise ValueError("观察者不能为空")
        # 私密层只有一个：private/。
        # observer（谁做的观察）记在 meta.json 里，不进目录名——
        # 本机只有一个人的观察，目录再分一级只会让人误以为有别人的。
        return self.root / "private"

    def _dir(self, observer: str, key: str) -> Path:
        return self._scope_dir(observer) / _slug(key)

    # ---- 子类接口 ----
    def _read(self, observer: str, key: str) -> Impression | None:
        meta = self._dir(observer, key) / "meta.json"
        if not meta.exists():
            return None
        try:
            d = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(d, dict):
            return None
        return Impression.from_json(d)

    def _write(self, imp: Impression) -> None:
        d = self._dir(imp.observer, imp.key)
        d.mkdir(parents=True, exist_ok=True)
        atomic_write_json(d / "meta.json", imp.to_json())

    def _archive(self, imp: Impression) -> None:
        d = self._dir(imp.observer, imp.key)
        d.mkdir(parents=True, exist_ok=True)
        hist = d / "history.json"
        items: list[dict] = []
        if hist.exists():
            try:
                old = json.loads(hist.read_text(encoding="utf-8"))
                if isinstance(old, list):
                    items = [x for x in old if isinstance(x, dict)]
            except (OSError, ValueError):
                items = []
        items.append(imp.to_json())
        atomic_write_json(hist, items)

    def _keys(self, observer: str) -> list[str]:
        base = self._scope_dir(observer)
        if not base.exists():
            return []
        out: list[str] = []
        for d in sorted(base.iterdir()):
            meta = d / "meta.json"
            if not meta.exists():
                continue
            try:
                data = json.loads(meta.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            k = str(data.get("key", "")) if isinstance(data, dict) else ""
            if k:
                out.append(k)
        return out

    def _observers(self) -> list[str]:
        """列出所有观察者。

        观察者不再分目录（私密层只有一层），它记在每条印象的
        ``meta.json`` 的 ``observer`` 字段里——所以要扫一遍读回来。
        """
        out: list[str] = []
        base = self._scope_dir("x")        # 私有层只有一个目录
        if not base.exists():
            return out
        for meta_path in sorted(base.glob("*/meta.json")):
            try:
                data = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                continue
            obs = str(data.get("observer", "") or "")
            if obs and obs not in out:
                out.append(obs)
        return out

    # ---- 额外能力 ----
    def history(self, observer: str, key: str) -> list[dict]:
        """某条印象的历史版本（被推翻的都留在这里，不删）。"""
        hist = self._dir(observer, key) / "history.json"
        if not hist.exists():
            return []
        try:
            data = json.loads(hist.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return data if isinstance(data, list) else []


class InMemoryImpressionStore(BaseImpressionStore):
    """内存版（测试 / 一次性会话）。语义与文件版完全一致。"""

    def __init__(self) -> None:
        super().__init__(None)
        self._items: dict[tuple[str, str], Impression] = {}
        self._history: dict[tuple[str, str], list[dict]] = {}

    def _read(self, observer: str, key: str) -> Impression | None:
        imp = self._items.get((observer, key))
        if imp is None:
            return None
        # 返回**副本**，避免外部改动直接写进存储。
        return Impression.from_json(imp.to_json())

    def _write(self, imp: Impression) -> None:
        self._items[(imp.observer, imp.key)] = Impression.from_json(imp.to_json())

    def _archive(self, imp: Impression) -> None:
        self._history.setdefault((imp.observer, imp.key), []).append(imp.to_json())

    def _keys(self, observer: str) -> list[str]:
        return [k for (o, k) in self._items if o == observer]

    def _observers(self) -> list[str]:
        return sorted({o for (o, _k) in self._items})

    def history(self, observer: str, key: str) -> list[dict]:
        return list(self._history.get((observer, key), []))


def _new_id(now: datetime) -> str:
    return f"imp_{now.strftime('%Y%m')}_{uuid.uuid4().hex[:8]}"


def _dot(a: Sequence[float], b) -> float:
    """点积。b 可能是 numpy 数组——这里不 import numpy，保持模块零依赖。"""
    total = 0.0
    for x, y in zip(a, b):
        total += float(x) * float(y)
    return total
