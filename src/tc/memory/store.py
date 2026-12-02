"""MD 真相源。

MD 文件是唯一真相源；向量分片只是它的派生索引（4.5.3）。
格式（附录 B）：
    ---
    scope: shared
    owner: null
    created: ...
    updated: ...
    format_version: 2
    ---

    ## 2026-10-12 · 共同约定

    - [约定] 10 月 25 日一起去美术馆，票已买，双方确认

条目类型：约定 / 计划 / 纪念日 / 偏好 / 事件 / 情绪
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from ..infra.atomicio import atomic_write_text
from ..infra.filelock import FileLock
from ..util.text import content_hash
from .scope import scope_dir

FORMAT_VERSION = 2

FACT_TYPES = ("约定", "计划", "纪念日", "偏好", "事件", "情绪")


_ENTRY_RE = re.compile(r"^- \[(?P<type>[^\]]+)\]\s*(?P<text>.+?)\s*$")
_SECTION_RE = re.compile(r"^##\s*(?P<date>[\d\-]+)\s*(?:·\s*(?P<title>.+))?$")
# 条目后面跟的一行元数据（缩进的 JSON）。
#
# 为什么放 MD 里而不是索引里：MD 是真相源，索引是派生数据——
# 元数据放索引里，MD 就不完整了，而且索引会被重建冲掉。
# 为什么要缩进：这样它不是列表项，读条目时不会被当成新条目；
# 向量索引只编码 e.text（条目正文），所以这行不会污染向量。
_META_RE = re.compile(r"^\s*(?P<json>\{.*\})\s*$")

# 类型优先级：同一条内容被多次提到时，类型取**高的**那个。
#
# 为什么重要（v4.7 实测踩到）：
#     检索打分里 type_prior 占 0.15 权重（约定/计划/纪念日 = 1.00，
#     事件 = 0.50，情绪 = 0.20）。
#     所以同一条内容如果先以「事件」写下、后来以「约定」再写，
#     折叠后若沿用先写的那个，类型就停在「事件」——
#     分数凭空掉一截，召回排名跟着掉。
#     实测这让 hit@1 从 96.5% 掉到 87.7%。
_TYPE_RANK = {"约定": 3, "计划": 3, "纪念日": 3, "偏好": 2, "事件": 1, "情绪": 0}


@dataclass
class MemoryItem:
    """一条记忆的统一视图。

    引擎层不关心它来自 MD 文件、向量分片还是宿主给的数据库——
    换存储实现时，接口不变。这是「可插拔存储」能成立的前提。
    """

    text: str
    fact_type: str
    content_hash: str
    scope: str = "shared"
    file: str = ""
    key: str = ""
    score: float = 0.0
    owner: str | None = None
    metadata: dict = field(default_factory=dict)
    # ---- 时间与频次元数据（v4.7）----
    mentions: int = 1
    mentioned_at: list[str] = field(default_factory=list)
    created_at: str = ""
    last_updated: str = ""
    topic: list[str] = field(default_factory=list)
    # 这条是不是**用户确认过**的（日记条目）。
    #
    # 为什么要有：
    #     日记不是新的记忆层，而是**用户确认过的那部分记忆**。
    #     这个标记就是「确认过」这件事本身——
    #     有了它，日记视图能筛出来，检索输出也能标出来。
    confirmed: bool = False
    # 条目在 MD 文件里的行号（1 起）。
    #
    # 为什么要有（v4.8）：印象层的证据要指向**原文的具体位置**
    # （「private/xxx.md#L12」），否则「可核对」就是空话——
    # 用户说「这条印象凭什么这么写」，得能直接翻到那一行。
    line_start: int = 0


@dataclass
class Entry:
    text: str
    fact_type: str
    content_hash: str
    line_start: int
    scope: str = "shared"
    owner: str | None = None
    confirmed_by_both: bool = False
    # 用户确认过（日记条目）。
    #
    # 为什么与 confirmed_by_both 分开：
    #     confirmed_by_both = 「双方都知道」（可见性）
    #     confirmed        = 「用户本人确认过要记」（来源可信度）
    #     一件事可以「用户确认过但只留在自己这边」，
    #     也可以「双方都知道但还没经过用户确认」。
    confirmed: bool = False
    # ---- 时间与频次元数据（v4.7）----
    # 为什么要这些：检索结果如果不带它们，模型拿到的是三行一模一样的话，
    # 既说不出「你上周也说过」，也看不出「周一累 → 周五好了」的变化。
    # 实测：同一条内容隔 10 天说了 3 次，召回 3 条 score 完全相同、
    # 没有日期没有次数——信息在 MD 里一直有，是**读的时候没读出来**。
    mentions: int = 1                 # 被提起过几次
    mentioned_at: list[str] = field(default_factory=list)   # 每次提起的时间
    created_at: str = ""              # 第一次记下来的时间
    last_updated: str = ""            # 最后一次被提起的时间
    topic: list[str] = field(default_factory=list)  # 话题标签
    # 相对记忆根目录的路径（v4.8）。印象层的证据引用要指向具体文件。
    path: str = ""

    @property
    def line_text(self) -> str:
        return f"- [{self.fact_type}] {self.text}"


class MemoryStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        # scope -> {content_hash: 文件路径}
        #
        # 为什么要有这个缓存：折叠逻辑要按内容哈希找已有条目，
        # 不缓存就得每次写入都全量扫描这一层的所有文件——
        # 几千条记忆时写路径变成 O(n)，「几年的数据」根本撑不住。
        #
        # 缓存的失效点：remove() 与 append() 都会更新它；
        # 进程启动时调用 invalidate_cache() 重建
        # （因为用户可能手工改过 MD）。
        self._hash_cache: dict[str, dict[str, Path]] = {}

    # ---------- 路径 ----------
    def scope_path(self, scope: str) -> Path:
        return self.root / scope_dir(scope)

    def lock_path(self, scope: str) -> Path:
        return self.root / ".locks" / f"{scope_dir(scope)}.lock"

    def files(self, scope: str) -> list[Path]:
        d = self.scope_path(scope)
        if not d.exists():
            return []
        return sorted(p for p in d.glob("*.md") if p.is_file())

    def ensure_scope(self, scope: str) -> Path:
        d = self.scope_path(scope)
        d.mkdir(parents=True, exist_ok=True)
        return d

    # ---------- 读取 ----------
    def read_entries(self, path: Path) -> list[Entry]:
        scope = self._scope_of(path)
        entries: list[Entry] = []
        current_type = "事件"
        created, updated, owner = self._read_front_matter(path)
        rel = self._rel(path)
        for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if raw.startswith("---"):
                continue
            m = _ENTRY_RE.match(raw)
            if m:
                text = m.group("text")
                entries.append(Entry(
                    text=text,
                    fact_type=m.group("type"),
                    content_hash=content_hash(text),
                    line_start=lineno,
                    scope=scope,
                    owner=owner,
                    created_at=created,
                    last_updated=updated,
                    mentioned_at=[created[:10]] if created else [],
                    path=rel,
                ))
                continue
            # 元数据行：挂在**上一条**条目上。
            mm = _META_RE.match(raw)
            if mm and entries:
                self._apply_meta(entries[-1], mm.group("json"))
        return entries

    @staticmethod
    def _read_front_matter(path: Path) -> tuple[str, str, str | None]:
        """读 front-matter 里的 created / updated / owner。

        没有 front-matter 的老文件返回空串——
        缺失要能缺失，不能编一个假的时间出来。

        owner 为什么从文件里读、而不是从 scope 推导：
            私密层只有**一个**（private），scope 字符串里已经没有身份信息了。
            「这条是谁的」是**条目的属性**，所以它写在条目自己的文件里。
        """
        created = updated = ""
        owner: str | None = None
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return "", "", None
        if not lines or lines[0].strip() != "---":
            return "", "", None
        for raw in lines[1:]:
            if raw.strip() == "---":
                break
            if raw.startswith("created:"):
                created = raw.split(":", 1)[1].strip()
            elif raw.startswith("updated:"):
                updated = raw.split(":", 1)[1].strip()
            elif raw.startswith("owner:"):
                val = raw.split(":", 1)[1].strip()
                owner = None if (not val or val == "null") else val
        return created, updated, owner

    @staticmethod
    def _apply_meta(entry: Entry, blob: str) -> None:
        """把元数据 JSON 贴到条目上。

        解析失败就忽略——元数据是辅助信息，
        不能因为它坏了就让整条记忆读不出来。
        """
        try:
            d = json.loads(blob)
        except Exception:
            return
        if not isinstance(d, dict):
            return
        try:
            n = int(d.get("mentions", 1) or 1)
            entry.mentions = max(1, n)
        except (TypeError, ValueError):
            pass
        for key in ("mentioned_at", "topic"):
            v = d.get(key)
            if isinstance(v, list):
                setattr(entry, key, [str(x) for x in v])
        lu = d.get("last_updated")
        if isinstance(lu, str) and lu:
            entry.last_updated = lu
        # 「用户确认过」——日记条目的标记。
        # 老文件没有这个键 -> 缺省 False（没确认过）。
        if d.get("confirmed") is True:
            entry.confirmed = True

    def list_scope_entries(self, scope: str,
                           *, owner: str | None = None) -> list[Entry]:
        """读出某一层的全部条目。

        这是给「可插拔存储」留的口子：引擎层只认这一个方法，
        不再直接摸 files() + read_entries()（那把文件系统结构漏进了引擎）。

        owner：只返回「这条是谁的」匹配的条目。
            私密层只有一个，隔离靠的是**行级归属**——
            空的 owner（老文件）一律放行，
            宁可多给，也不因为缺字段就把记忆整个丢掉。
        """
        out: list[Entry] = []
        for f in self.files(scope):
            entries = self.read_entries(f)
            if owner:
                entries = [e for e in entries
                           if not e.owner or e.owner == owner]
            out.extend(entries)
        return out

    def list_scope_items(self, scope: str,
                         *, owner: str | None = None) -> list[MemoryItem]:
        """某一层的条目视图（带来源文件与稳定 key）。

        key 的格式是 "<相对路径>#<内容哈希>"：
        去重用：同一条记忆不会反复出现。

        owner：只返回「这条是谁的」匹配的条目。
            私密层只有一个，隔离靠**行级归属**——
            空的 owner（老文件）一律放行。
        """
        out: list[MemoryItem] = []
        for f in self.files(scope):
            rel = f.relative_to(self.root).as_posix()
            for e in self.read_entries(f):
                if owner and e.owner and e.owner != owner:
                    continue
                out.append(MemoryItem(
                    text=e.text, fact_type=e.fact_type,
                    content_hash=e.content_hash, scope=scope, file=rel,
                    key=f"{rel}#{e.content_hash}",
                    owner=e.owner,
                    mentions=e.mentions,
                    mentioned_at=list(e.mentioned_at),
                    created_at=e.created_at,
                    last_updated=e.last_updated,
                    topic=list(e.topic),
                    confirmed=e.confirmed,
                    line_start=e.line_start,
                ))
        return out

    def all_entries(self, scopes: Iterable[str]) -> list[Entry]:
        out: list[Entry] = []
        for s in scopes:
            for f in self.files(s):
                out.extend(self.read_entries(f))
        return out

    # ---------- 写入 ----------
    def append(self, scope: str, fact_type: str, text: str,
               *, owner: str | None = None, now: datetime | None = None,
               confirmed_by_both: bool = False,
               confirmed: bool = False,
               topic: list[str] | None = None) -> Entry:
        """在 scope 锁内追加一条记忆。只改 MD，索引由 index 层重算。

        **重复陈述会被折叠**（v4.7）：
        同一层里 content_hash 相同的内容不再新建文件，
        而是给原条目加一次提及（mentions + 1、mentioned_at 追加一个日期）。

        为什么要折叠：
            用户说三次「我最近很累」，如果落三个文件，
            检索会召回三条一模一样的、score 完全相同的，
            而且模型看不出用户说过三次——
            「你上周也说过」这句话就说不出来了。
            而**次数本身是有价值的信息**（提三次 = 这事很重要）。

        折叠必须做在 MD 层（可见、可控、可审计），
        不能做在向量层（不可见，会静默丢信息）。
        """
        now = now or datetime.now(timezone.utc)
        self.ensure_scope(scope)
        h = content_hash(text)
        # owner 是**条目的属性**：私密层只有一个，
        # 「这条是谁的」只能由调用方告诉存储层。
        if scope != "shared" and not owner:
            raise ValueError(
                f"写入私密层必须给出 owner（这条是谁的）：scope={scope!r}")
        with FileLock(self.lock_path(scope)):
            found = self._find_by_hash(scope, h)
            if found is not None:
                path, entry = found
                # 折叠时也要把「确认过」补上：
                #     同一件事，用户后来确认了，
                #     那它就是日记条目了。
                if confirmed and not entry.confirmed:
                    entry.confirmed = True
                return self._touch(path, entry, now, fact_type=fact_type,
                                   topic=topic,
                                   confirmed=entry.confirmed)
            name = f"{now.strftime('%Y-%m-%d')}-{fact_type}-{content_hash(text, 6)}.md"
            path = self.scope_path(scope) / name
            entry = Entry(text=text, fact_type=fact_type,
                          content_hash=h,
                          line_start=0, scope=scope, owner=owner,
                          confirmed_by_both=confirmed_by_both,
                          confirmed=confirmed,
                          mentions=1,
                          mentioned_at=[now.strftime("%Y-%m-%d")],
                          created_at=now.isoformat(),
                          last_updated=now.isoformat(),
                          topic=list(topic or []))
            header = (
                "---\n"
                f"scope: {scope}\n"
                f"owner: {owner if owner else 'null'}\n"
                f"created: {now.isoformat()}\n"
                f"updated: {now.isoformat()}\n"
                f"format_version: {FORMAT_VERSION}\n"
                "---\n\n"
                f"## {now.strftime('%Y-%m-%d')} · 新记忆\n\n"
            )
            body = header + entry.line_text + "\n" + self._render_meta(entry) + "\n"
            atomic_write_text(path, body)
            entry.line_start = len(header.splitlines()) + 1
            entry.path = self._rel(path)
            self._hash_cache.setdefault(scope, {})[h] = path
        return entry

    # ---------- 重复折叠 ----------

    def _find_by_hash(self, scope: str, h: str) -> tuple[Path, Entry] | None:
        """在某一层里找 content_hash 相同的条目。"""
        path = self._hash_map(scope).get(h)
        if path is None or not path.exists():
            return None
        for e in self.read_entries(path):
            if e.content_hash == h:
                return path, e
        return None

    def _hash_map(self, scope: str) -> dict[str, Path]:
        """scope 内 content_hash -> 文件路径（按需建缓存）。"""
        m = self._hash_cache.get(scope)
        if m is None:
            m = {}
            for path in self.files(scope):
                for e in self.read_entries(path):
                    m.setdefault(e.content_hash, path)
            self._hash_cache[scope] = m
        return m

    def invalidate_cache(self) -> None:
        """丢掉缓存，下次访问时重建。

        进程启动时调一次——用户可能手工改过 MD 文件。
        """
        self._hash_cache.clear()

    @staticmethod
    def _render_meta(entry: Entry) -> str:
        """把条目元数据渲染成那一行缩进 JSON。

        topic 放在这里（而不是单独一行）是为了不破坏 MD 的格式约定：
        条目行 + 一行缩进元数据。读取方只认这两种行。
        """
        # confirmed 只在 True 时写。
        # 为什么不在 False 时也写：
        #     这一行元数据是 MD 格式的一部分，
        #     老文件没有这个字段——**缺省就是没确认过**，
        #     不需要为了「写一个 false」把每个文件的格式都改一遍。
        # 注意逗号：这一行是**整个 JSON**，
        # 少一个逗号它就不是合法 JSON 了——
        # 而 _apply_meta 解析失败会**整块忽略**，
        # 于是 mentions / topic 也一起丢了（静默丢数据）。
        extra = ', "confirmed": true' if entry.confirmed else ''
        return ('  {"mentions": %d, "mentioned_at": %s, "last_updated": "%s", '
                '"topic": %s%s}') % (
            entry.mentions,
            json.dumps(entry.mentioned_at, ensure_ascii=False),
            entry.last_updated,
            json.dumps(list(entry.topic or []), ensure_ascii=False),
            extra,
        )

    def _touch(self, path: Path, entry: Entry, now: datetime,
              fact_type: str | None = None,
              topic: list[str] | None = None,
              confirmed: bool | None = None) -> Entry:
        """给已有条目加一次提及。返回更新后的条目。

        类型也一起合并：取优先级更高的那个（见 _TYPE_RANK）。
        """
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        idx = None
        for i, raw in enumerate(lines):
            m = _ENTRY_RE.match(raw.rstrip("\n"))
            if m and content_hash(m.group("text")) == entry.content_hash:
                idx = i
                break
        if idx is None:
            return entry
        entry.mentions += 1
        entry.mentioned_at = list(entry.mentioned_at) + [now.strftime("%Y-%m-%d")]
        entry.last_updated = now.isoformat()
        if confirmed is not None:
            entry.confirmed = bool(confirmed)
        # 话题取**并集**：同一件事被再次提起时，
        # 这次用到的话题词也应该被记下来——
        # 话题标签的消费者是「话题段聚合」，
        # 漏掉一个标签就等于那一段少了一条线索。
        for t in (topic or []):
            if t and t not in entry.topic:
                entry.topic.append(t)
        # 类型合并：同一条内容被当成不同类型写过时，取优先级高的。
        if (fact_type
                and _TYPE_RANK.get(fact_type, 1) > _TYPE_RANK.get(entry.fact_type, 1)):
            entry.fact_type = fact_type
            lines[idx] = f"- [{fact_type}] {entry.text}\n"
        meta_line = self._render_meta(entry) + "\n"
        if (idx + 1 < len(lines)
                and _META_RE.match(lines[idx + 1].rstrip("\n"))):
            lines[idx + 1] = meta_line
        else:
            lines.insert(idx + 1, meta_line)
        body = self._bump_updated("".join(lines), now.isoformat())
        atomic_write_text(path, body)
        entry.line_start = idx + 1
        return entry

    @staticmethod
    def _bump_updated(body: str, ts: str) -> str:
        """更新 front-matter 里的 updated。没有 front-matter 就原样返回。"""
        lines = body.splitlines(keepends=True)
        if not lines or lines[0].strip() != "---":
            return body
        for i, raw in enumerate(lines[1:], 1):
            if raw.strip() == "---":
                break
            if raw.startswith("updated:"):
                lines[i] = f"updated: {ts}\n"
                break
        return "".join(lines)

    def remove(self, scope: str, target_hash: str) -> bool:
        """按 content_hash 删除一条记忆。只改 MD。"""
        removed = False
        with FileLock(self.lock_path(scope)):
            for path in self.files(scope):
                lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
                keep: list[str] = []
                skip_next = False
                for raw in lines:
                    # 条目被删了，它后面那行元数据也要删，
                    # 否则会挂到下一条条目上——那就是串味了。
                    if skip_next and _META_RE.match(raw.rstrip("\n")):
                        skip_next = False
                        continue
                    skip_next = False
                    m = _ENTRY_RE.match(raw.rstrip("\n"))
                    if m and content_hash(m.group("text")) == target_hash:
                        removed = True
                        skip_next = True
                        continue
                    keep.append(raw)
                if removed:
                    atomic_write_text(path, "".join(keep))
                    break
        return removed

    # ---------- 内部 ----------
    def _rel(self, path: Path) -> str:
        """相对记忆根目录的路径（posix 风格）。

        路径要能直接当成「证据引用」用，所以统一用 / 分隔，
        Windows 上也不会出现反斜杠混进 JSON 的情况。
        """
        try:
            return Path(path).relative_to(self.root).as_posix()
        except ValueError:
            return Path(path).name

    def _scope_of(self, path: Path) -> str:
        """从目录反推 scope。

        目录布局：``shared/`` 与 ``private/``——只有这两个层。
        """
        try:
            parts = Path(path).relative_to(self.root).parts
        except ValueError:
            parts = ()
        if parts and parts[0] == "shared":
            return "shared"
        if parts and parts[0] == "private":
            return "private"
        raise ValueError(f"无法从目录推断 scope: {path}")
