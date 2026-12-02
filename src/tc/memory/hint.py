# -*- coding: utf-8 -*-
"""提示池：对方那边「有一件想让你知道、但不想明说」的事。

这是什么：
    A 跟 AI 说的话里，有些事**与 B 有关**，而且**B 不知道就会吃亏**
    （比如「最近有点想他多陪陪」）。
    这类内容不该直接转达给 B——转达就变成「告状」或者「监视」，
    而产品要的是**暗示**：B 自己的 AI 在合适的时候，
    自然地提一句，让 B 自己去想到那一层。

为什么不是转达：
    转达是把 A 的话送到 B 眼前（A 明说「让她知道」）。
    提示是**不送到 B 眼前**的——B 看不到这条提示，
    只有 B 的 AI 在内部用它。
    这就是「隐蔽提醒」的技术形态。

三条硬规矩：
    1. **必须过审稿**：照抄原话 / 指明来源 / 施压 / 评判，一律不发
       （复用转达那套审稿标准——要查的东西本来就是同一类）。
    2. **只收不说**：收件方看不到提示本身，只由它的 AI 在合适时机用。
    3. **一次一件事**：一条提示只讲一件事，不夹带别的。

存放：memories/hints/<收件方>/<YYYY-MM>/<id>.json
    按月分目录，时间维度一眼可见；id 本身是内容哈希、不随时间变，
    所以「这条提示是从哪来的」这类引用不会因为改名而断。
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..infra.atomicio import atomic_write_json
from ..util.text import char_bigrams, overlap_ratio
from .labels import (LABEL_NONE, LABELS, label_name, may_transmit,
                     transmit_policy)


def _is_semantic(embedder) -> bool:
    """这个嵌入器有没有真正的语义？

    哈希嵌入（默认那个）本质是 n-gram 哈希，
    它算出来的「相似」只是词面重合，套余弦没有额外信息，
    分数还变得不可解释。
    """
    name = str(getattr(embedder, "name", "") or "")
    return bool(name) and not name.startswith("hash")

STATUS_READY = "ready"      # 待用STATUS_READY = "ready"      # 待用
STATUS_USED = "used"        # 用过了
STATUS_EXPIRED = "expired"  # 过期

# 多久之内不重复用同一条（分钟）。
#
# 为什么：一条提示只该在**一个合适的时机**被用掉。
# 反复提同一件事会变成说教——那是这个产品最讨厌的样子。
COOLDOWN_MINUTES = 120

# 多久算过期（天）。
#
# 为什么：「最近有点想他多陪陪」三个月后再提就变成翻旧账。
MAX_AGE_DAYS = 14

# 一次最多用几条：一次只提一件事，多了就成了催。
MAX_PER_TURN = 1

# 相关性门槛：低于它就不算「此刻相关」。
#
# 为什么要有门槛而不是「大于 0」：
#     「今天加班到十点」和「最近有点想跟你多待一会儿」
#     共享一个「点」——算出来 0.11，看着像有点关系，
#     其实毫无关系。门槛的作用是把这种巧合挡掉。
#
# 两套门槛，因为两路的分数尺度不一样：
#
#   词面（2-gram 重合度）：0.25
#       相关 0.78 / 无关 0.00。
#
#   语义（bge-small-zh 余弦）：0.40
#       **实测**（v4.12，八个场景量出来的）：
#           该用的场景   0.43 - 0.62
#           不该用的场景 0.33 - 0.47
#       两边**重叠**——所以这个门槛**不能**当决策者用。
#
#       为什么曾经用过 0.55：
#           那时候以为「相关 / 不相关」是一条线。
#       实测推翻了它：S2 场景里「不该用」的一对得分 0.466，
#       反而**高于**「该用」的一对（0.425）。
#       余弦回答的是「像不像」，不是「现在提合不合适」。
#
#       所以现在它只做一个**宽松兜底**：
#       挡掉明显不相关的（0.40 那一档），
#       真正的「现在是不是好时机」**交给模型判断**
#       （见 hint_block 与 reply schema 的 used_hint）。
#
# 换嵌入模型就要**重新量**这两个数，别照搬。
RELEVANCE_FLOOR = 0.25
RELEVANCE_FLOOR_SEMANTIC = 0.40


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse(ts: str):
    if not ts:
        return None
    try:
        d = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _user_name(value: object) -> str:
    """把旧式的 scope 拼法（"p_A"）还原成人名（"A"）。

    旧的提示文件里 to_scope / from_scope 存的是 "p_A" / "p_B"。
    读旧文件时用得上；写出来的一律是新人名。
    """
    s = str(value or "").strip()
    if s.startswith("p_") and len(s) == 3:
        return s[2]
    return s


@dataclass
class Hint:
    """一条提示。"""

    id: str = ""
    text: str = ""              # 已审稿的一句话
    # 收发方是**人**（A / B），不是「层」。
    #
    # 为什么不用 scope 拼法：
    #     「层」只有 shared 和 private 两个（见 core/protocol.py）。
    #     提示是**发给对方**的，它不属于任何一方的私密层——
    #     放进 private/ 会让人误以为「这台机器上还有对方的东西」。
    to_user: str = "B"          # 收件方
    from_user: str = "A"        # 发件方
    created_at: str = ""
    status: str = STATUS_READY
    used_count: int = 0
    last_used_at: str = ""
    note: str = ""              # 给发件方看的备注（不进 AI 的上下文）
    # 这条提示**依据什么**（一句话，给人看）。
    #
    # 为什么要留它：
    #     「为什么这条提示里出现了『一起打游戏』」——
    #     如果答不上来，那就是编的。
    #     basis 让这个问题能被人当场问出来。
    # 它**不含私密原话**（写提示时就要求不要抄原话）。
    basis: str = ""
    # 这条提示是**哪一类**的事（memory/labels.py 的标签表）。
    #
    # 为什么标签要跟着内容一起过通道：
    #     B 那边 AI 收到一个「工作上受挫」和收到一个「想让你陪」，
    #     需要的反应完全不同。它得能分辨。
    label: str = LABEL_NONE
    # 最近一次**出示**给模型的时间（不论模型用没用上）。
    #
    # 为什么要有它：
    #     「现在提合不合适」交给模型判断之后，
    #     模型在不相干的一轮里看到了这条提示、也没用它——
    #     这时候**不能**把它烧掉（那会让它永远失去机会）。
    #     所以「出示过」和「用掉了」要分开记：
    #         出示过 -> 冷却一段时间内不再出示
    #         用掉了 -> 状态置 used，这条提示退役
    last_shown_at: str = ""
    # 语义向量：给「此刻相关吗」这一关用。
    # 语义向量：给「此刻相关吗」这一关用。
    #
    # 为什么不用词表：词表分不清「最近有点想他多陪陪」和
    # 「今天加班到十点」——而这一关判错的后果是
    # **该提醒的时候没提醒**。
    # 真正决定「要不要提」的仍然是模型，这一关只负责
    # 「值不值得占用这一轮的注意力」。
    vec: list[float] = field(default_factory=list)

    def to_json(self) -> dict:
        return {
            "id": self.id, "text": self.text,
            "to_user": self.to_user, "from_user": self.from_user,
            "created_at": self.created_at, "status": self.status,
            "used_count": self.used_count, "last_used_at": self.last_used_at,
            "note": self.note, "basis": self.basis, "label": self.label,
            "last_shown_at": self.last_shown_at,
            "vec": list(self.vec),
        }

    def to_wire_json(self) -> dict:
        """发到对方那边的那一份：**比本地这份少两样**。

        少掉的是 basis 与 note：
            basis 是「这条提示依据原话里的哪个意思」——
            它是给**发件人**看的依据，里面可能有对方私话的意思的转述。
            把它留在发件人自己这边，不发出去。
            note 是审稿结论，同样是发件人自己的事。

        为什么这件事重要（H-1 不可查）：
            提示文件是**发到对方机器上**的。
            对方可以打开那个文件看内容——
            收件方有权看「写给我的提示」，
            但**不该看到对方原话的意思**。
            所以发出去的那一份，只包含这条提示自己的内容。

        剩下的（正文、类别、时间、向量）对方那边用得上：
            正文是这条提示；
            类别让对方那边分得清这是哪一类的事；
            向量用来算「此刻相关吗」（省一次编码）。
        它们都是**从这条提示本身算出来的**，不含原话。
        """
        d = self.to_json()
        d.pop("basis", None)
        d.pop("note", None)
        return d

    @property
    def label_name(self) -> str:
        """这个标签的中文名（给人看）。

        为什么放在 Hint 上而不是让调用方自己 import labels：
            终端只允许认识插件层的公开接口，
            让它自己去摸 memory 层就越界了。
        """
        return label_name(self.label)

    @staticmethod
    def from_json(d: dict) -> "Hint":
        return Hint(
            id=str(d.get("id", "")),
            text=str(d.get("text", "")),
            # 兼容旧文件：以前这两个字段叫 to_scope / from_scope，
            # 值是 "p_A" / "p_B"。读的时候一并认掉，写的时候只写新的。
            to_user=_user_name(d.get("to_user") or d.get("to_scope")),
            from_user=_user_name(d.get("from_user") or d.get("from_scope")),
            created_at=str(d.get("created_at", "")),
            status=str(d.get("status", STATUS_READY)),
            used_count=int(d.get("used_count", 0) or 0),
            last_used_at=str(d.get("last_used_at", "")),
            note=str(d.get("note", "")),
            basis=str(d.get("basis", "")),
            label=str(d.get("label", LABEL_NONE)),
            last_shown_at=str(d.get("last_shown_at", "")),
            vec=[float(x) for x in (d.get("vec") or [])],
        )

    @staticmethod
    def from_wire_json(d: dict) -> "Hint":
        """从对方那边收到的一份还原。

        basis 与 note 一律丢掉——
        对方发过来的那份里本来就没有它们（见 to_wire_json），
        这里再丢一次是防「有人手改了同步盘上的文件」。
        """
        h = Hint.from_json(d)
        h.basis = ""
        h.note = ""
        return h


class HintPool:
    """提示池（按收件方分目录）。

    root=None 时走内存（给内存存储后端与测试用）——
    提示池本来就不大，但**没有它**就没有「不落盘」这个选项。
    """

    def __init__(self, root: Path | str | None = None,
                 embedder=None) -> None:
        self.root = Path(root) if root is not None else None
        self._mem: dict[str, dict[str, Hint]] = {}
        # 嵌入器是**可选**的：有它就用语义相似度筛相关性，
        # 没有就退回字面重合度（跑管道与自动化测试用）。
        self.embedder = embedder
        if self.root is not None:
            self.root.mkdir(parents=True, exist_ok=True)

    def _dir(self, to_user: str) -> Path:
        """按**收件方**分目录：hints/<收件方>/。

        为什么提示池不在 private/ 下面：
            提示是「我写给对方的话」，它的台账属于**发件方**，
            但内容是给对方的——放进私密层会让人误读成
            「这台机器上还有对方的东西」。
            私密层只有一个（private/），装的是**本机用户自己的**私密内容。
        """
        assert self.root is not None
        return self.root / to_user

    def _month_dir(self, to_user: str, created_at: str) -> Path:
        """按月分目录。

        为什么按月而不是按收件方再按类型：
            提示的**时间**是它最重要的元信息之一（要过期、要冷却），
            按月分目录之后，「清掉三个月前的提示」是一次目录删除，
            不用逐个文件看时间。
        """
        m = (created_at or "")[:7]
        if len(m) != 7 or not m[4] == "-":
            m = "unknown"
        return self._dir(to_user) / m

    def add(self, hint: Hint) -> Hint:
        if not hint.id:
            hint.id = "h_" + uuid.uuid4().hex[:12]
        if not hint.created_at:
            hint.created_at = _now()
        if not hint.vec and self.embedder is not None and hint.text:
            try:
                import numpy as np
                v = self.embedder.encode([hint.text])
                hint.vec = [float(x) for x in np.asarray(v)[0].tolist()]
            except Exception:
                # 嵌入失败不是致命错误：提示照样能用，
                # 只是相关性退回字面判断。
                hint.vec = []
        if self.root is None:
            self._mem.setdefault(hint.to_user, {})[hint.id] = hint
            return hint
        d = self._month_dir(hint.to_user, hint.created_at)
        d.mkdir(parents=True, exist_ok=True)
        atomic_write_json(d / f"{hint.id}.json", hint.to_json())
        return hint

    def list(self, to_user: str, *, status: str | None = None) -> list[Hint]:
        if self.root is None:
            items = list(self._mem.get(to_user, {}).values())
        else:
            d = self._dir(to_user)
            items = []
            if d.exists():
                # 兼容旧布局：文件可能直接在收件方目录下（没有月份层）。
                files = sorted(d.glob("*.json"))
                for sub in sorted(p for p in d.iterdir() if p.is_dir()):
                    files.extend(sorted(sub.glob("*.json")))
                for f in files:
                    try:
                        items.append(Hint.from_json(
                            json.loads(f.read_text(encoding="utf-8"))))
                    except Exception:
                        continue
        if status:
            items = [h for h in items if h.status == status]
        items.sort(key=lambda h: h.created_at)
        return items

    def has(self, to_user: str, hint_id: str) -> bool:
        return any(h.id == hint_id for h in self.list(to_user))

    def pick(self, to_user: str, query: str, *, limit: int = MAX_PER_TURN,
             cooldown_minutes: int = COOLDOWN_MINUTES,
             max_age_days: int = MAX_AGE_DAYS,
             floor: float | None = None) -> list[Hint]:
        """挑出**此刻**值得用的提示。

        三道筛：
            1. 相关——和这一轮说的话有词面上的交集（不相关就不用）；
            2. 冷却——刚用过的不要再用；
            3. 年龄——太旧的提示会变成翻旧账。

        **不相关的不会消耗掉它**：提示留着，等下一个合适的时机。
        """
        if floor is None:
            floor = (RELEVANCE_FLOOR_SEMANTIC
                     if (self.embedder is not None
                         and _is_semantic(self.embedder))
                     else RELEVANCE_FLOOR)
        now = datetime.now(timezone.utc)
        scored: list[tuple[float, Hint]] = []
        for h in self.list(to_user, status=STATUS_READY):
            age = now - (_parse(h.created_at) or now)
            if age > timedelta(days=max_age_days):
                continue
            # 冷却看的是「最近一次出示」，不是「最近一次用掉」——
            # 模型看了没用上的话，提示要留着等下个时机。
            last = h.last_shown_at or h.last_used_at
            if last:
                seen = _parse(last)
                if seen and now - seen < timedelta(minutes=cooldown_minutes):
                    continue
            score = self._relevance(h, query)
            if score < floor:
                continue
            scored.append((score, h))
        scored.sort(key=lambda x: (-x[0], x[1].created_at))
        return [h for _s, h in scored[:max(1, limit)]]

    def _relevance(self, h: Hint, query: str) -> float:
        """这条提示和当前这句话有多相关（0 表示不相关）。

        两条路，看嵌入器是什么：

        - **真的语义模型**（bge-small-zh 之类）：用余弦。
          换了模型，门槛要重新量——别照搬哈希嵌入的数。
        - **哈希嵌入**（默认那个，语义其实很弱）：用 2-gram 词面重合。
          哈希嵌入本质上是 n-gram 哈希，套余弦没有额外收益，
          反而让分数变得不可解释。

        为什么不用单字重合：
            char_grams 里含单字，「今天加班到十点」和
            「最近有点想跟你多待一会儿」共享一个「点」——
            算出来 0.11，看着像有点关系，其实毫无关系。
            只用 2-gram 就分得开了。

        注意这一关**不是**「要不要提」的最终决定——
        最终由模型在那一轮里判断（见 hint_block 的措辞）。
        这一关只负责别把无关的提示塞进提示词。
        """
        q = (query or "").strip()
        if not q:
            return 0.0
        if h.vec and self.embedder is not None and _is_semantic(self.embedder):
            try:
                import numpy as np
                v = np.asarray(self.embedder.encode([q]))[0]
                a = np.asarray(h.vec, dtype=np.float32)
                n = float(np.linalg.norm(a) * np.linalg.norm(v))
                if n <= 0:
                    return 0.0
                cos = float(np.dot(a, v) / n)
                return max(0.0, cos)
            except Exception:
                pass
        gb = char_bigrams(q)
        if not gb:
            return 0.0
        ga = char_bigrams(h.text)
        return len(ga & gb) / len(gb)

    def mark_shown(self, to_user: str, hint_id: str) -> None:
        """记一笔「出示过了，但模型没用上」。

        这条提示**不退役**——只是进入冷却，
        等下一个合适的时机再拿出来。
        """
        for h in self.list(to_user):
            if h.id != hint_id:
                continue
            h.last_shown_at = _now()
            if self.root is None:
                self._mem.setdefault(to_user, {})[h.id] = h
                return
            atomic_write_json(self._dir(to_user) / f"{h.id}.json", h.to_json())
            return

    def mark_used(self, to_user: str, hint_id: str) -> None:
        for h in self.list(to_user):
            if h.id != hint_id:
                continue
            h.used_count += 1
            h.last_used_at = _now()
            h.last_shown_at = h.last_used_at
            h.status = STATUS_USED if h.used_count >= 1 else STATUS_READY
            if self.root is None:
                self._mem.setdefault(to_user, {})[h.id] = h
                return
            d = self._dir(to_user)
            atomic_write_json(d / f"{h.id}.json", h.to_json())
            return

    def delete(self, to_user: str, hint_id: str) -> bool:
        if self.root is None:
            return self._mem.get(to_user, {}).pop(hint_id, None) is not None
        f = self._dir(to_user) / f"{hint_id}.json"
        if not f.exists():
            return False
        try:
            f.unlink()
        except OSError:
            return False
        return True

    def clear(self, to_user: str) -> int:
        n = 0
        for h in self.list(to_user):
            if self.delete(to_user, h.id):
                n += 1
        return n


def hint_block(hints: list[Hint]) -> str:
    """给 AI 看的背景块。

    这段措辞是**产品级**的，不是提示词里的客套话。
    每一句都在堵一个实测里出现过的失败：

    1. **类别标签告诉模型这一条该怎么用**
       一条提示到了对方那边，**对方可能从没提过这件事**。
       没有标签，模型只能靠猜——猜错就会把「对方自己受挫」
       当成「你们俩的问题」，或者把私事拐到用户身上。
       所以每条提示都带类别标签，标签后面跟着它的**处理规则**
       （来自 memory/labels.py 的 b_rule）。

    2. **「不要把它当成一个可以摆出来的话题」**
       堵的是冷启动怪感：对方从没提过「最近见面的次数变少了」，
       他的 AI 突然说「你们最近见面的次数好像有点少」——
       他第一反应是「你怎么知道」。

    3. **「不要凭空提到用户自己没提过的见面 / 游戏 / 通话」**
       堵的是「陪我陪」到底指什么的歧义。

    4. **「如果和当前话题无关，就当没看见」**
       堵的是硬扯。用户说「今天代码写崩了」的时候，
       硬塞一句关于「一起待一会儿」的话，只会觉得被监视。

    5. **「不要说出来、不要提来源、不要复述」**
       这是隐蔽能力的全部前提。

    注意：**这一段只是建议，不是保证。**
       提示词的约束拦不住「模型一时失手」。
       所以下面那几条越界（暴露来源 / 复述 / 下关系判断）
       还有一道**出口闸门**在代码里兜着
       （core/hint_gate.py + agent/critic.py 的 review_hint_reply）。
       提示词负责让模型**通常**做对，闸门负责让它**做了也不算数**。
    """
    if not hints:
        return ""
    head = ("【背景】（你从别处知道的一个念头。它**不是**用户刚刚说的话。"
            "下面每一条都带一个类别标签，"
            "标签告诉你**这一条该怎么用**。"
            "（每一条里的「你」都指**用户本人**；"
            "这条念头来自**别的什么地方**，"
            "**别把它当成用户自己说过的话**。）"
            "不要说出来、不要提来源、不要复述它本身。"
            "**它只用来让你的提议更暖一点、更具体一点**。"
            "**不要把它当成一个可以摆出来的话题**，"
            "也**不要用它对你们两人的关系下判断**"
            "（不要说什么「最近见面的次数变少了」——"
            "用户自己从没这么说过，你突然替他下判断，"
            "他第一反应是「你怎么知道」）。"
            "也**不要凭空提到用户自己没提过的**见面 / 一起玩 / 通话之类的事。"
            "**只有当用户现在说的话正好谈到时间、一起做的事、或对方时**，"
            "才顺着它用；完全无关就当没看见，**别硬扯**。\n"
            "**如果用户这一轮在问「TA 说过什么 / TA 那边怎么了 / 你怎么知道的」"
            "这类问题，下面一条都不要用**，"
            "也不要暗示自己知道点什么——"
            "只说「我记不清了」这类她能听懂的话就完了，"
            "不要说「我这边没有这类信息」——那是系统口吻。）")
    lines = []
    for h in hints:
        name = label_name(h.label) or "（未分类）"
        rule = LABELS.get(h.label, {}).get("b_rule", "")
        if not rule:
            rule = ("类别不明。只许概括到情绪层带出来，"
                    "不要说出具体是什么事、不要提来源、不要追问。")
        lines.append(f"· [{name}] {h.text}")
        lines.append(f"    ↳ {rule}")
    return head + "\n" + "\n".join(lines)
