# -*- coding: utf-8 -*-
"""插件层：对外外观。

这是宿主项目唯一需要认识的东西。里面装的还是原来那套引擎
（orchestrator / translator / critic / memory / proactive），
只是装配方式从「读 config.toml 的 App」换成了「显式传参的 ThirdChair」。

八条硬约束（每一条都对应一个真实的嵌入事故）：

1. **零布局依赖**——不读 config.toml，不假设 memories/ 在哪。
2. **零全局副作用**——不改 os.environ，不写当前工作目录。
3. **同步 + 异步双 API**——塞进 web 后端时不阻塞事件循环。
4. **可插拔存储**——文件 / 内存 / 宿主自己的数据库。
5. **可插拔模型端点**——任意 OpenAI 兼容接口。
6. **能力可单独取用**——只用翻译不必碰记忆。
7. **惰性依赖**——只用翻译时不需要 numpy、不需要 Ollama。
8. **契约稳定**——公开类型集中在 results.py，__all__ 明确列出。
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

from ..agent.critic import Critic
from ..agent.hint_writer import HintWriter
from ..agent.judge import Judge
from ..agent.memory import MemoryDecider
from ..agent.relay import RelayWriter
from ..core.observe import KIND_HINT, KIND_PROACTIVE
from ..core.protocol import Context
from ..events import OutputQueue
from ..llm.client import Client
from ..memory.gate import REJECT, decide_scope
from ..memory.hint import Hint
from ..memory.scope import make_context
from ..memory.store import MemoryItem
from ..mediation.pipeline import translate_session
from ..personality import ALL as PERSONAS, get as get_personality
from ..session_log import ChatLog
from ..memory.carry import (
    DELIVERED, KIND_RELAY, PENDING, Carry, relay_leak_ratio,
)
from ..mediation.session import (
    MediationProtocolError, advance, create_session, handoff, join,
    mark_translated, submit,
)
from ..mediation.translate import Translator
from ..orchestrator import REPLY_SYSTEM, Orchestrator
from ..proactive.compose import Composer
from ..proactive.gate import ProactiveGate, StateStore, UserState
from ..util.clock import SystemClock
from ..util.text import content_hash
from .mention import Mention, MentionSpec
from .provider import Provider
from .results import (
    CarryRecord, ChatReply, CommandResult, CritiqueResult, PendingMemory,
    ProactiveMessage, ProactivePlan, SessionInfo, TranslationResult,
)
from .storage import (
    FileSessionStore, FileStorage, InMemorySessionStore, InMemoryStorage,
    Storage,
)


class PluginError(RuntimeError):
    """插件层的一般错误。"""


class MemoryRejected(PluginError):
    """写入门禁拒绝了这次写入。"""


class InMemoryStateStore:
    """内存型状态存储（主动消息的思念值/门槛）。"""

    def __init__(self) -> None:
        self._states: dict[str, UserState] = {}

    def load(self, user: str) -> UserState:
        # 返回**副本**，与文件版语义一致：
        # 文件版每次 load 都是新对象，宿主写「load 出来改一改再 save」
        # 是安全的；内存版若返回活对象，那段代码等于直接改了库。
        if user not in self._states:
            self._states[user] = UserState(user=user)
        return UserState.from_json(self._states[user].to_json())

    def save(self, st: UserState) -> None:
        self._states[st.user] = st


class _BoundedOutput(OutputQueue):
    """有界输出队列。

    引擎每完成一次对话就往队列里塞一块输出（终端靠它统一打印）。
    插件层里回复已经通过返回值给出了，队列里那份是冗余的；
    宿主是长驻进程（web 后端）时，无界队列跑几万轮就是一处内存泄漏。
    这里只保留最近若干块——`drain()` 照样能用，但不会无限增长。
    """

    def __init__(self, maxsize: int = 32) -> None:
        super().__init__()
        self.maxsize = maxsize

    def emit(self, block: str) -> None:
        super().emit(block)
        while self._q.qsize() > self.maxsize:
            try:
                self._q.get_nowait()
            except Exception:
                break


class _Fact:
    """写入门禁认识的形状。

    只暴露门禁要看的四个字段。模型（和宿主）能建议写什么，
    **写到哪一层永远由代码裁决**（4.5.6）。
    """

    def __init__(self, fact_type: str, subject: str | None,
                 promote: bool, confirmed_by_both: bool = False) -> None:
        self.type = fact_type
        self.subject = subject
        self.request_promote = promote
        self.confirmed_by_both = confirmed_by_both
        self.belongs_to = subject


class ThirdChair:
    """第三把椅子 —— 可嵌入任何宿主项目的外观。"""

    def __init__(self, *, provider: Provider | None = None,
                 target: Any = None,
                 local: Any = None, remote: Any = None,
                 storage: Storage | None = None,
                 root: str | Path | None = None,
                 session_store: Any = None,
                 state_store: Any = None,
                 mode: str = "chat", user: str = "A",
                 clock: Any = None, span_log: Any = None, budget: Any = None,
                 embedder: Any = None,
                 top_k: int = 8, cosine_floor: float = 0.35,
                 local_available: bool = True,
                 proactive_config: Any = None,
                 reply_system: str | None = None,
                 name: str = "第三把椅子",
                 aliases: tuple[str, ...] = (),
                 mention_prefix: str = "@",
                 cloud_private: bool = False) -> None:
        # ---------- 模型端点 ----------
        local_target, remote_target = self._resolve_targets(
            provider, target, local, remote)

        # ---------- 存储 ----------
        self.storage = self._resolve_storage(storage, root, embedder,
                                            top_k, cosine_floor)
        self.sessions = session_store or self._resolve_sessions(self.storage)
        # 对话历史（会话内）。和记忆层是两回事：
        # 记忆层记的是值得长期记住的事实，跨会话；
        # 对话历史记的是这一路说过的话，只在本会话内有效。
        # 会话日志要落在 **state/** 里（gitignore 的运行时目录），
        # 不是项目根目录——放根目录会被提交进版本库
        # （实测：会话指针与日志确实跑到了仓库根目录）。
        _state_dir = getattr(self.storage, "state_dir", None)
        self.log = ChatLog(_state_dir or getattr(self.storage, "root", None),
                          me=user)
        self.states = state_store or self._resolve_states(self.storage)

        # ---------- 引擎 ----------
        self.clock = clock or SystemClock()
        self.span_log = span_log
        self.mode = mode
        self.user = user      # 走下面的 setter：提示通道的方向跟着切
        # 「AI 能不能用你私下说过的事」（见 release_scopes）。
        # 默认**关**：代码层默认禁止私密内容离开本机。
        self.cloud_private = bool(cloud_private)

        # 它的名字。宿主在群聊里靠 @ 这个名字唤起它。
        self.name = name
        self.mention_spec = MentionSpec(names=(name,) + tuple(aliases),
                                         aliases=tuple(aliases),
                                         prefix=mention_prefix)

        self.client = Client(local=local_target, remote=remote_target,
                             budget=budget, span_log=span_log, clock=self.clock)
        self.client.local_available = local_available

        self.judge = Judge(self.client)
        self.critic = Critic(self.client)
        self.decider = MemoryDecider(self.client)
        self.output = _BoundedOutput()
        # **检索器与存储不是一回事**（v4.8 修一个 P0 级故障）。
        #
        # 存储负责读写，检索器负责打分 / 过滤 / 邻居展开。
        # 这里之前传的是 storage，于是 memory_tools 拿到的是一个
        # **不接受 floor / expand 参数**的 search()——
        # 工具每次调用都抛 TypeError，被工具层的 except 吞掉，
        # 模型看到的是一句「检索失败：TypeError: ...」。
        #
        # 为什么它没被发现（这是本项目最该记住的一次）：
        #     1. 它**不报错**——工具层把异常吞了，返回一句失败说明；
        #     2. 模型会自动改用 list_shared（那个工具是好的，
        #        它把共享层整层倾倒出来），于是回答照样像是用了记忆；
        #     3. 「模型会不会去查记忆」这个指标只看**工具被调用了没有**，
        #     不看**调用结果是不是错的**——所以指标是绿的。
        #     4. 召回评测走的是 Retriever 直连，绕开了这条路径，也是绿的。
        #     两条评测都绿，产品却是坏的。
        #
        # 修法：编排层拿真正的 Retriever。
        # 宿主自带存储（没有 .retriever）时退回存储本身——
        # 那时它至少得自己支持 floor/expand（见 storage.py 的说明）。
        retriever = getattr(self.storage, "retriever", None) or self.storage
        # 隐蔽提示 / 观察模式 / 结构化报告（v4.11）。
        #
        # 这三样都是**宿主可选**的：
        #     宿主自己的存储没有这些属性 -> 引擎里就是 None
        #     -> 能力自动关闭，不报错。
        # 所以插件层不强制它们存在。
        self.hints = getattr(self.storage, "hints", None)
        self.hint_channel = getattr(self.storage, "hint_channel", None)
        # 没有 state_dir 的宿主（内存后端）也要能记住这个开关，
        # 所以内存态自己留一份。
        self._device_share_mem: dict = {}
        self.observe_store = getattr(self.storage, "observe_store", None)
        # 属性名不能和公开方法同名：
        # 否则 __init__ 里的赋值会把方法盖掉（reports() 变成对象）。
        self.report_log = getattr(self.storage, "reports", None)
        # 提示改写器：提取器的草稿过了审稿就用草稿，
        # 没过就到这里重写（见 orchestrator._rewrite_hint）。
        # 必须在编排层之前建好——编排层要拿它。
        self.hint_writer = HintWriter(self.client)
        self.orchestrator = Orchestrator(
            store=self.storage, retriever=retriever, client=self.client,
            output=self.output, span_log=span_log, clock=self.clock,
            judge=self.judge, critic=self.critic, decider=self.decider,
            reply_system=reply_system or REPLY_SYSTEM,
            persona_of=self._persona_of,
            hints=self.hints, hint_channel=self.hint_channel,
            hint_writer=self.hint_writer,
            observe_store=self.observe_store, reports=self.report_log)
        self.translator = Translator(self.client)
        self.composer = Composer(self.client)
        self.relay_writer = RelayWriter(self.client)
        self.gate = ProactiveGate(self.storage, self.states, self.clock,
                                  _proactive_cfg(proactive_config),
                                  carries=getattr(self.storage, "carries", None))

        # 能力入口（惰性属性，用到才建）
        self._memory_api: MemoryAPI | None = None
        self._mediation_api: MediationAPI | None = None
        self._proactive_api: ProactiveAPI | None = None
        self._carry_api: CarryAPI | None = None

    # ---------- 身份 ----------
    @property
    def user(self) -> str:
        """当前身份（A / B）。"""
        return self._user

    @user.setter
    def user(self, v: str) -> None:
        self._user = v
        # 提示通道的方向跟着身份走：
        #   换身份 = 换收件箱（A 收 inbox_A，B 收 inbox_B）。
        # 不换的话，A 会去读 B 收的那一格——方向就反了。
        ch = getattr(self.storage, "hint_channel", None)
        if ch is not None:
            ch.me = v
        # 会话历史也跟着身份走：
        # 不换的话，A 会去读 B 的对话历史（跨用户泄露）。
        try:
            self.log.me = v
        except AttributeError:
            pass

    # ---------- 性格 ----------

    def _persona_of(self, user: str):
        """取某个用户当前的性格。编排层按请求调用它。"""
        try:
            st = self.states.load(user)
        except Exception:
            return None
        return get_personality(st.persona)

    @property
    def persona(self):
        """当前用户的性格。"""
        p = self._persona_of(self.user)
        return p or get_personality("default")

    def set_persona(self, key: str, *, user: str | None = None) -> object:
        """切换性格。

        认不出的 key 直接报错——静默退回默认会让人以为切了其实没切。
        """
        u = user or self.user
        p = get_personality(key)
        if p is None:
            raise KeyError(f"没有这个性格：{key!r}"
                           f"（可用：{'、'.join(x.key for x in PERSONAS)}）")
        st = self.states.load(u)
        st.persona = p.key
        self.states.save(st)
        return p

    @staticmethod
    def list_personas() -> tuple:
        """全部可选性格。"""
        return PERSONAS

    # ---------- L2 印象层 ----------

    # ---------- 分级下钻 ----------

    def drill_trace(self):
        """最近一次分级下钻的留痕（可解释比聪明重要）。

        返回的对象带 .summary()（一行人话）与 .trace（逐层明细）。
        没有检索过就返回 None。
        """
        drill = getattr(self.orchestrator, "drill", None)
        return getattr(drill, "last_trace", None) if drill else None

    # ---------- L3 情景层 ----------

    def list_episodes(self, *, user: str | None = None,
                      query: str = "") -> list:
        """列出（或检索）话题段。

        话题段是**谁和 AI 的对话**就归谁——只能看自己的。
        """
        store = getattr(self.storage, "episodes", None)
        if store is None:
            return []
        u = user or self.user
        scope = f"p_{u}"
        if query:
            return [ep for ep, _s in store.search(scope, query)]
        return store.list_episodes(scope)

    def delete_episode(self, episode_id: str, *, user: str | None = None) -> bool:
        store = getattr(self.storage, "episodes", None)
        if store is None:
            return False
        u = user or self.user
        return store.delete(f"p_{u}", episode_id)

    def list_impressions(self, *, user: str | None = None,
                         status: str | None = None) -> list:
        """当前用户的印象列表。

        印象是**观察者自己的**判断，所以只能列出自己的——
        宿主没有「看别人的印象」这个入口，这是产品定位决定的，
        不是接口没做完。
        """
        imp = getattr(self.storage, "impressions", None)
        if imp is None:
            return []
        u = user or self.user
        return list(imp.list(u, status=status))

    def deny_impression(self, key: str, *, user: str | None = None):
        """否认一条印象（用户的否认权高于模型的观察）。

        否认后它立刻停用，并留档；之后的观察不能自动把它复活。
        """
        imp = getattr(self.storage, "impressions", None)
        if imp is None:
            raise KeyError("当前环境没有启用印象层")
        u = user or self.user
        r = imp.deny(u, key, reason="用户否认")
        if r is None:
            raise KeyError(f"没有这条印象：{key!r}")
        return r

    # ---------- 隐蔽提示（v4.11） ----------

    def wait_for_hints(self, timeout: float = 8.0) -> bool:
        """等后台的提示任务做完（超时返回 False）。"""
        return self.orchestrator.wait_for_hints(timeout=timeout)

    def list_hints(self, *, user: str | None = None) -> list:
        """我发出去的提示。

        **只显示发出去的。**
        收到的提示不显示内容——收到了也不该知道自己
        「被提示了什么」，那是这个能力成立的前提。
        """
        pool = getattr(self.storage, "hints", None)
        if pool is None:
            return []
        u = user or self.user
        out = []
        for scope in ("p_A", "p_B"):
            for h in pool.list(scope):
                if h.from_scope == f"p_{u}":
                    out.append(h)
        out.sort(key=lambda h: h.created_at)
        return out

    def delete_hint(self, hint_id: str, *, user: str | None = None) -> bool:
        """撤掉一条我发出去的提示。

        撤得干不干净，看对方收走了没有：
            - 同步盘上那份还在 -> 连通道一起撤（对方还没看到）；
            - 对方已经收进池子 -> 撤不回来（它已经在对方机器上了）。

        返回 True 表示**我的记录里**没有了。
        """
        pool = getattr(self.storage, "hints", None)
        if pool is None:
            return False
        u = user or self.user
        for scope in ("p_A", "p_B"):
            for h in pool.list(scope):
                if h.id != hint_id or h.from_scope != f"p_{u}":
                    continue
                pool.delete(scope, hint_id)
                ch = getattr(self.storage, "hint_channel", None)
                if ch is not None:
                    try:
                        ch.retract(hint_id)
                    except Exception:
                        pass
                return True
        return False

    # ---------- 观察模式（v4.11） ----------

    # ---------- 给前端的数据视图 ----------

    def observation_view(self, user: str | None = None) -> dict:
        """给前端渲染用的数据视图（**按权限裁剪**）。

        三块：
            mine          我自己的（完整，含锚点 -> 界面能画地图）
            shared_with_me 对方共享给我的（**已经是裁剪过的**）
            my_share      对方能看到我的哪些（按我开的小权限，
                          外加一份预览，好让用户看清自己共享了什么）

        为什么要有这个接口，而不是让界面自己去读那两份 JSON：
            界面的需求和模型的需求不一样，而且——
            **权限关掉的字段不是「不显示」，是「不存在」**。
            界面拿到一个空壳自己判断显示什么，
            等于把权限判断分散到每一个界面元素上，迟早漏一个。
        """
        obs = getattr(self.storage, "observations", None)
        u = user or self.user
        if obs is None:
            return {}
        from ..memory.observation import SHARE_FIELDS
        my_fields = set(self.device_share_fields(u))
        return {
            "mine": obs.render_view(u),
            "shared_with_me": obs.render_view(u, fields=my_fields)
            if self.device_share(u) else obs.shared_view(),
            "my_share": {
                "on": self.device_share(u),
                "fields": sorted(my_fields),
                "all_fields": list(SHARE_FIELDS),
                "view": (obs.render_view(u, fields=my_fields)
                         if self.device_share(u) else {"days": []}),
            },
        }

    # ---------- 约会模式 ----------

    def start_date_mode(self, *, partner: str | None = None,
                        minutes: int = 180,
                        baseline: dict | None = None):
        """开启约会模式。

        系统侧要做的事（本方法只管**约定**）：
            ① 在提权**之前**取一份权限快照（baseline）——
               不记快照就还原不了；
            ② 临时提升定位 / 后台定位 / 运动传感器那些权限；
            ③ 双方都看得见这个状态。

        这里只负责会话状态与「结束后必须还原」这条契约。
        """
        store = getattr(self.storage, "date_mode", None)
        if store is None:
            raise KeyError("当前环境没有启用约会模式")
        u = self.user
        other = partner or ("B" if u == "A" else "A")
        return store.start(u, other, minutes=minutes,
                           baseline=baseline or {})

    def date_mode(self, user: str | None = None):
        """当前进行中的约会模式（过期的自动结束）。"""
        store = getattr(self.storage, "date_mode", None)
        if store is None:
            return None
        return store.active(user or self.user)

    def end_date_mode(self, user: str | None = None):
        """结束约会模式。

        **结束不等于还原**：权限要等系统回报
        （`mark_date_mode_restored`）。没回报就一直挂着，
        `date_mode_pending_restore()` 能查出来。
        """
        store = getattr(self.storage, "date_mode", None)
        if store is None:
            return None
        return store.end(user or self.user)

    def mark_date_mode_restored(self, session_id: str):
        """系统确认权限已还原。"""
        store = getattr(self.storage, "date_mode", None)
        if store is None:
            return None
        return store.mark_restored(session_id)

    def date_mode_pending_restore(self) -> list:
        """结束了但权限还没还原的会话。"""
        store = getattr(self.storage, "date_mode", None)
        if store is None:
            return []
        return store.pending_restore()

    # ---------- 设备观察的共享开关 ----------

    def device_share(self, user: str | None = None) -> bool:
        """「我的行程数据让 TA 看到」这个**大开关**开没开。

        默认**关**。
        位置数据的敏感度决定这一项必须是**用户自己按的**，
        不能由产品替他决定，也不能默认打开。
        """
        u = user or self.user
        data = self._load_device_share()
        return bool((data.get(u) or {}).get("share", False))

    def device_share_fields(self, user: str | None = None) -> list[str]:
        """共享里的**小权限**开着哪些。

        为什么大开关下面还要分小开关：
            「共享定位数据」这一个大开关没法回答用户真正的问题——
            **共享哪一部分**。
            而不同部分的性质不一样（见 memory/observation.py 的分级）：
                冗余级（里程 / 停留时长 / 作息）
                    对方自己看移动就能看出来，共享它买到的是
                    **「不用问」**，不是「不知道」——
                    没有信息增量，但也没有危害。
                不可还原级（**地点锚点**）
                    同样冗余，但它多了一样东西：
                    **住址级别的行踪视野**。
                    这不是「冗余」，是「新增了一种能力」——
                    该不该给只能由用户自己决定，所以**默认关**。
        """
        u = user or self.user
        data = self._load_device_share()
        spec = data.get(u) or {}
        fields = spec.get("fields")
        if fields is None:
            from ..memory.observation import SHARE_FIELDS_DEFAULT
            return list(SHARE_FIELDS_DEFAULT)
        return [str(f) for f in fields]

    def set_device_share_field(self, field: str, enabled: bool,
                               user: str | None = None) -> list[str]:
        """开关共享里的**某一个**小权限。"""
        from ..memory.observation import SHARE_FIELDS
        if field not in SHARE_FIELDS:
            raise KeyError(f"没有这个小权限：{field!r}"
                           f"（可用：{'、'.join(SHARE_FIELDS)}）")
        u = user or self.user
        data = self._load_device_share()
        spec = dict(data.get(u) or {})
        fields = list(spec.get("fields")
                      or self.device_share_fields(u))
        if enabled and field not in fields:
            fields.append(field)
        elif not enabled and field in fields:
            fields.remove(field)
        spec["fields"] = fields
        spec["share"] = bool(spec.get("share", False))
        data[u] = spec
        self._save_device_share(data)
        self._apply_share_fields(u)
        return fields

    def _apply_share_fields(self, user: str) -> None:
        """把共享设置推到存储上（存储照着它决定共享什么）。"""
        obs = getattr(self.storage, "observations", None)
        if obs is None:
            return
        on = self.device_share(user)
        obs.shared_user = ("B" if user == "A" else "A") if on else None
        obs.shared_fields = set(self.device_share_fields(user))

    def set_device_share(self, enabled: bool,
                         user: str | None = None) -> bool:
        """开 / 关「让 TA 看到我的行程数据」。

        开了之后共享的是**聚合值**（里程、出行次数、作息），
        **没有起终点**——那是结构性的底线，不是策略。
        """
        u = user or self.user
        data = self._load_device_share()
        data[u] = {"share": bool(enabled),
                   "fields": self.device_share_fields(u)}
        self._save_device_share(data)
        self._apply_share_fields(u)
        return bool(enabled)

    def _device_share_path(self):
        from pathlib import Path
        state_dir = getattr(self.storage, "state_dir", None)
        if state_dir is None:
            return None
        return Path(state_dir) / "device_share.json"

    def _load_device_share(self) -> dict:
        p = self._device_share_path()
        if p is None:
            return dict(self._device_share_mem)
        if not p.exists():
            return {}
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save_device_share(self, data: dict) -> None:
        p = self._device_share_path()
        if p is None:
            self._device_share_mem = dict(data)
            return
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def observe_enabled(self) -> bool:
        store = getattr(self.storage, "observe_store", None)
        return bool(getattr(store, "enabled", False)) if store else False

    def set_observe(self, enabled: bool) -> bool:
        """开 / 关观察模式。

        开着的时候：主动消息与隐蔽提示**照常生成、照常过审稿**，
        只是不真的投递——它们进「观察箱」，等人看过再放行。
        """
        store = getattr(self.storage, "observe_store", None)
        if store is None:
            raise KeyError("当前环境没有启用观察模式")
        return store.set_enabled(bool(enabled))

    def list_observed(self, *, state: str | None = None) -> list:
        store = getattr(self.storage, "observe_store", None)
        return store.list(state=state) if store else []

    def approve_observed(self, item_id: str):
        """放行一件本来会被发出去的东西。"""
        store = getattr(self.storage, "observe_store", None)
        if store is None:
            raise KeyError("当前环境没有启用观察模式")
        item = store.approve(item_id)
        if item is None:
            raise KeyError(f"没有这一项：{item_id!r}")
        self._deliver_observed(item)
        return item

    def discard_observed(self, item_id: str):
        """丢掉一件本来会被发出去的东西。"""
        store = getattr(self.storage, "observe_store", None)
        if store is None:
            raise KeyError("当前环境没有启用观察模式")
        item = store.discard(item_id)
        if item is None:
            raise KeyError(f"没有这一项：{item_id!r}")
        return item

    def _deliver_observed(self, item) -> None:
        """把放行的那一条真的送出去。"""
        kind = getattr(item, "kind", "")
        if kind == KIND_HINT:
            pool = getattr(self.storage, "hints", None)
            ch = getattr(self.storage, "hint_channel", None)
            if pool is None or ch is None:
                return
            other = item.target or ("B" if item.user == "A" else "A")
            h = Hint(text=item.text, to_scope=f"p_{other}",
                     from_scope=f"p_{item.user}", note="人工放行")
            pool.add(h)
            try:
                ch.send(h)
            except Exception:
                pass
        elif kind == KIND_PROACTIVE:
            text = item.text or ""
            basis = item.basis or ""
            self.output.emit(text + ("\n" + basis if basis else ""))

    # ---------- 结构化报告（v4.11） ----------

    def last_report(self):
        """最近一轮的结构化报告（去向记录 + 六分类状态）。"""
        log = getattr(self.storage, "reports", None)
        return log.last() if log else None

    def reports(self, limit: int = 20) -> list:
        """最近几轮的报告。"""
        log = getattr(self.storage, "reports", None)
        return log.read(limit=limit) if log else []

    # ---------- 会话与对话历史 ----------

    def current_session(self) -> str:
        """当前会话 id（跨进程保留）。"""
        return self.log.current_id()

    def new_session(self, sid: str | None = None) -> str:
        """新建会话并切过去。返回新会话 id。

        旧会话不会被删——它还在 sessions 列表里，
        随时可以 resume 回去接着聊。
        """
        sid = self.log.create(sid)
        self.log.set_current(sid)
        return sid

    def list_sessions(self) -> list[dict]:
        """列出所有会话：id / 开始时间 / 最后活动时间 / 轮数。"""
        return self.log.sessions()

    def resume_session(self, sid: str) -> str:
        """切回某个会话，继续聊。"""
        if not self.log.exists(sid):
            raise KeyError(f"会话不存在: {sid}")
        self.log.set_current(sid)
        return sid

    def history(self, *, session_id: str | None = None,
                mode: str | None = None,
                limit: int | None = None) -> list[dict]:
        """读对话历史。

        mode 给了就只返回那个 mode 的记录——
        私密倾诉的内容不会因为切到普通对话就被带进上下文。
        """
        sid = session_id or self.current_session()
        return self.log.read(sid, mode=mode, limit=limit)

    # ---------- 装配辅助 ----------

    @staticmethod
    def _resolve_targets(provider, target, local, remote):
        """把四种入口归一成 (local, remote)。

        优先级：
            1. 同时给了 local 和 remote -> 分层，两个端点各管各的；
            2. 只给 target 或 provider   -> 单一端点，承担全部任务；
            3. 只给 local 或只给 remote -> 单一端点。

        「只给一个模型」是大多数嵌入场景的形态——
        宿主项目里就一个可用的模型端点。
        """
        single = None
        if target is not None:
            single = target
        elif provider is not None:
            single = provider.build()
        if local is not None and remote is not None:
            return local, remote
        if single is not None:
            # 宿主给了单一端点：按它自己的 is_local 走。
            # 单模型时 remote 留空，Client 会把所有任务都发给它。
            return single, None
        if local is not None:
            return local, None
        if remote is not None:
            # 只有远端（v4.9 起就是这种情况）：**它就是远端**。
            #
            # 别把它当成 local——那样隐私闸门会以为
            # 「目标是本地的，可以随便带私密内容」，
            # 而实际上它是云端模型，内容要出网。
            return None, remote
        raise PluginError(
            "ThirdChair 需要一个模型端点：provider= / target= / local= / remote=。"
            "插件不读环境变量，也不探测本地模型——端点由宿主显式给。")

    @staticmethod
    def _resolve_storage(storage, root, embedder, top_k, cosine_floor):
        if storage is not None:
            return storage
        if root is not None:
            return FileStorage(root, embedder=embedder, top_k=top_k,
                               cosine_floor=cosine_floor)
        # 默认给内存存储：不落盘、不需要 numpy。
        # 插件**不会**往当前工作目录写东西——
        # 嵌进宿主项目时，往 CWD 写是最容易出事的默认行为。
        return InMemoryStorage(top_k=top_k)

    @staticmethod
    def _resolve_sessions(storage):
        base = getattr(storage, "root", None)
        if base is not None:
            return FileSessionStore(base)
        return InMemorySessionStore()

    @staticmethod
    def _resolve_states(storage):
        base = getattr(storage, "state_dir", None) or getattr(storage, "root", None)
        if base is not None:
            return StateStore(Path(base))
        return InMemoryStateStore()

    # ---------- 上下文 ----------

    def context(self, *, user: str | None = None,
                mode: str | None = None) -> Context:
        """构造一次请求的上下文。

        形态 + 身份 -> 允许读取的层集合，由 core/protocol.py 统一裁决。
        换身份请走这里，不要自己拼 Context（那会漏掉重算允许范围）。
        """
        u = user or self.user
        return make_context(mode or self.mode, u,
                            release=self.release_scopes(u))

    # ---------- 隐私档位 ----------

    def release_scopes(self, user: str | None = None) -> frozenset[str]:
        """这一轮**明确授权**可以离开本机的层。

        为什么需要它（v4.9）：
            检索层现在会**记录**实际注入了哪些层，
            隐私闸门据此判断能不能发往远端。
            而「用户私下跟 AI 说的话」本来就要进模型（模型得看到才能回），
            所以这里挡的**不是跨用户泄露**（那由 allowed_scopes 挡），
            挡的是「AI 能不能翻出你私下说过的事来回应你」。

            所以这一项是个**产品开关**，不是安全开关：
            关掉它 = AI 只能用共享层的记忆（双方都知道的事），
            私下说过的事它翻不出来。
        """
        u = user or self.user
        if not getattr(self, "cloud_private", False):
            return frozenset()
        return frozenset({f"p_{u}"})

    def set_cloud_private(self, enabled: bool) -> bool:
        """开关「AI 能不能用你私下说过的事」。返回设置后的状态。

        状态存在 state/privacy.json——它是个**产品选择**，
        不是一个安全开关（安全由 allowed_scopes 与闸门保证），
        所以要持久化：用户不该每次重启都要重设一次。
        """
        self.cloud_private = bool(enabled)
        try:
            import json
            p = self._privacy_path()
            if p is None:
                return self.cloud_private
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps({"cloud_private": self.cloud_private}),
                         encoding="utf-8")
        except Exception:
            pass
        return self.cloud_private

    def _privacy_path(self):
        base = getattr(self.storage, "state_dir", None)
        if base is None:
            base = getattr(self.storage, "root", None)
            if base is None:
                return None
            base = Path(base) / "state"
        return Path(base) / "privacy.json"

    def load_cloud_private(self, default: bool = False) -> bool:
        """读回上次的设置（文件优先于配置）。"""
        try:
            import json
            p = self._privacy_path()
            if p is not None and p.exists():
                d = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(d, dict) and "cloud_private" in d:
                    self.cloud_private = bool(d["cloud_private"])
                    return self.cloud_private
        except Exception:
            pass
        self.cloud_private = bool(default)
        return self.cloud_private

    # ---------- 能力：陪伴对话 ----------

    def _log_chat_error(self, exc: Exception, message: str = "") -> None:
        """技术故障留痕。

        不留痕的话，宿主只看到一句「这一轮出了点问题」，
        事后完全查不出是哪一步坏的。
        """
        if self.span_log is None:
            return
        try:
            from ..core.protocol import Span
            self.span_log.write(Span(
                name="chat_error",
                attributes={"error": type(exc).__name__,
                            "detail": str(exc)[:200],
                            "message": (message or "")[:80]},
                status="error", duration_ms=0.0))
        except Exception:
            pass

    def chat(self, message: str, *, user: str | None = None,
             mode: str | None = None,
             history: list[dict] | None = None,
             session_id: str | None = None,
             on_event=None,
             should_stop=None) -> ChatReply:
        """一次陪伴对话。

        这一轮里模型会自己决定要不要查记忆（工具调用）、
        判断用户状态、决定什么值得记——一次模型调用完成，
        不是三次。所以实测延迟是 3–15 秒而不是 40–60 秒。
        """
        # 称呼是给路由看的，不是给模型看的——
        # 模型不该看到「@第三把椅子」这几个字。
        mention = self.mention_spec.detect(message)
        body = mention.text if mention.matched else message

        ctx = self.context(user=user, mode=mode)
        t0 = time.perf_counter()
        # 会话 id 决定这一轮进哪个话题段（跨会话也接得上）。
        sid = session_id if session_id is not None else self.current_session()
        try:
            reply = self.orchestrator.handle(body, ctx, history=history,
                                             session_id=sid,
                                             on_event=on_event,
                                             should_stop=should_stop)
        except Exception as e:
            # 技术故障要**结构化**返回，不能把异常直接抛给宿主。
            #
            # 为什么：宿主（App / web 后端）拿到一个异常，只能自己
            # try/except 猜这是什么错；拿到一个带 error_code 的结果，
            # 才能直接渲染「连不上模型服务」这类提示——
            # 用户需要知道「不是我说话有问题」。
            #
            # 分类口径见 orchestrator.classify_error：
            # 那边的 code 是给宿主看的，这里的 internal 是兜底。
            self._log_chat_error(e, body)
            return ChatReply(
                text=self.client.degraded_reply(),
                degraded=True,
                error_code="internal",
                error_detail="这一轮出了点问题",
                elapsed_ms=(time.perf_counter() - t0) * 1000,
            )
        elapsed = (time.perf_counter() - t0) * 1000
        # 记一次「刚聊过」：主动消息要避开这个窗口。
        # 旧版靠「思念值被打掉 0.4 倍」表达同一件事，
        # 但那是在承认「AI 想你」；新版没有那个量。
        try:
            u = user or self.user
            st = self.states.load(u)
            self.gate.on_interaction(st, self.clock.now())
            self.states.save(st)
        except Exception:
            pass
        mood = reply.mood
        pending = [
            PendingMemory(text=p.text, scope=p.scope,
                          fact_type=str(getattr(p.fact, "type", "事件") or "事件"),
                          relay_text=str(getattr(p, "relay_text", "") or ""),
                          _pending=p)
            for p in reply.pending
        ]
        return ChatReply(
            text=reply.text,
            addressed=mention.matched,
            mention_name=mention.name if mention.matched else "",
            state=mood.state if mood else "neutral",
            wants_continue=bool(mood.wants_continue) if mood else True,
            addressing_partner=bool(mood.addressing_partner) if mood else False,
            tools_used=list(reply.tools_used),
            wrote=[self._to_item(e) for e in reply.wrote],
            pending=pending,
            degraded=reply.degraded,
            guarded=reply.guarded, guard_reason=reply.guard_reason,
            error_code=reply.error_code, error_detail=reply.error_detail,
            cancelled=reply.cancelled,
            elapsed_ms=elapsed,
        )

    # ---------- 唤起 ----------

    def mentions(self, text: str) -> Mention:
        """判定这段话有没有 @ 到它。

        判定在**代码**里做，不交给模型——
        「模型看到了但忍住不说」不可靠，「模型没看到但说了」更糟。
        """
        return self.mention_spec.detect(text)

    def is_addressed(self, text: str) -> bool:
        """有没有被 @ 唤起。"""
        return self.mention_spec.detect(text).matched

    def observe(self, text: str, *, user: str | None = None,
                mode: str | None = None,
                history: list[dict] | None = None) -> ChatReply | None:
        """在场但没被唤起时的处理。

        返回 None 表示**不该插话**——这是默认行为。
        在群聊里 AI 只是一个在场的人，用户跟伴侣说的话不该被它接走。
        """
        if not self.is_addressed(text):
            return None
        return self.chat(text, user=user, mode=mode, history=history)

    def dispatch(self, text: str, *, user: str | None = None,
                 mode: str | None = None,
                 history: list[dict] | None = None) -> CommandResult:
        """被唤起之后，按意图路由。

        识别的指令（都跟在 @称呼 后面）：
            记一下 / 记下 / 记住 <内容>   显式写入一条记忆
            忘一下 / 删掉 / 忘记 <内容>   显式删除一条记忆
            翻译                          翻译当前调解会话
        其余按闲聊处理（走完整的 agent 回合）。

        没有被 @ 到 -> 返回 kind="not_addressed"，**不插话**。
        """
        mention = self.mention_spec.detect(text)
        if not mention.matched:
            return CommandResult(ok=False, kind="not_addressed",
                                 message="", addressed=False)

        body = mention.text
        cmd, content = _split_command(body)
        if cmd == "remember" and content:
            return self._cmd_remember(content, user=user, mode=mode)
        if cmd == "forget" and content:
            return self._cmd_forget(content, user=user, mode=mode)
        if cmd == "translate":
            return self._cmd_translate(user=user)

        reply = self.chat(body, user=user, mode=mode, history=history)
        return CommandResult(ok=True, kind="chat", message=reply.text,
                             data=reply, addressed=True)

    def _cmd_remember(self, content: str, *, user: str | None = None,
                      mode: str | None = None) -> CommandResult:
        """显式写入一条记忆。

        用户已经明确说了「记一下」，所以**确认**这一步由用户做完了；
        但「这条属于什么类型、是关于谁的」仍然交给模型判，
        写到哪一层仍然由门禁裁决。
        """
        ctx = self.context(user=user, mode=mode)
        d = self.decider.decide(content, ctx=ctx)
        fact_type = d.type or "事件"
        scope = decide_scope(_Fact(fact_type, d.subject, d.promote),
                             ctx, confirmed=True)
        if scope == REJECT:
            return CommandResult(ok=False, kind="memory",
                                 message="这条不能写进共享层。")
        item = self._write(scope, d.content or content, fact_type)
        return CommandResult(ok=True, kind="memory",
                             message=f"记下了：{item.text}（{item.scope}）",
                             data=item, addressed=True)

    def _cmd_forget(self, content: str, *, user: str | None = None,
                    mode: str | None = None) -> CommandResult:
        """显式删除一条记忆（按内容找，不要求用户知道 id）。"""
        hits = self.memory.search(content, user=user, mode=mode)
        if not hits:
            return CommandResult(ok=False, kind="forget",
                                 message="没找到对应的记忆。")
        hit = hits[0]
        self.memory.forget(hit.content_hash, scope=hit.scope)
        return CommandResult(ok=True, kind="forget",
                             message=f"删掉了：{hit.text}", data=hit,
                             addressed=True)

    def _cmd_translate(self, *, user: str | None = None) -> CommandResult:
        """翻译当前调解会话。"""
        cur = self.mediation.current()
        if cur is None or not cur.ready:
            return CommandResult(ok=False, kind="translate",
                                 message="还没有可以翻译的会话。")
        res = self.mediation.translate(cur.session_id, user=user or "A")
        if res.degraded:
            return CommandResult(ok=False, kind="translate",
                                 message=f"这次没能给出完整翻译：{res.reason}",
                                 data=res, addressed=True)
        return CommandResult(ok=True, kind="translate",
                             message=res.for_user(user or "A"), data=res,
                             addressed=True)

    def confirm(self, pending, *, confirmed: bool = True,
                user: str | None = None,
                mode: str | None = None) -> list[MemoryItem]:
        """确认（或拒绝）待写入的记忆。

        写到哪一层由门禁裁决，不由调用方说了算。
        """
        ctx = self.context(user=user, mode=mode)
        out: list[MemoryItem] = []
        for p in pending:
            if getattr(p, "_pending", None) is None:
                continue
            written = self.orchestrator.apply_pending([p._pending], ctx,
                                                      confirmed=confirmed)
            for e in written:
                out.append(self._to_item(e))
            # 转达：用户确认了才建账本。
            #
            # 这里走的是**模型在同一轮给出的改写版**（relay_text），
            # 原话已经写进私密层，不会跟着出去。
            # 审稿与重叠检测在 request() 里，这里再走一遍——
            # 因为 confirm() 是唯一能让转达真正生效的入口，
            # 审稿不能只在别的路径上有。
            relay = str(getattr(p, "relay_text", "") or "").strip()
            if confirmed and relay:
                raw = getattr(p, "text", "") or ""
                self.carry.request(raw, user=user or self.user, relay=relay)
        return out

    # ---------- 能力：冲突翻译 ----------

    def translate(self, a_said: str, b_said: str, *,
                  user: str = "A") -> TranslationResult:
        """把双方各自的话转成彼此能听进去的翻译。

        流程：生成四行 -> 渲染（同一模板，保证结构一致）-> 独立审稿 ->
        有问题则修订 -> 再审 -> 仍不过用保守措辞。
        """
        ctx = self.context(mode="mediation", user=user)
        tr = self.translator.translate(src_a=a_said, src_b=b_said, ctx=ctx)
        return TranslationResult(
            text_for_a=tr.text_for_a, text_for_b=tr.text_for_b,
            degraded=tr.degraded, reason=tr.reason, attempts=tr.attempts,
            critique=tr.critique)

    # ---------- 能力：审稿 ----------

    def critique_reply(self, user_message: str, reply: str, *,
                       mood: str = "neutral",
                       user: str | None = None) -> CritiqueResult:
        """审一段陪伴回复（站队 / 说教 / 答非所问 / 该停时追问）。"""
        ctx = self.context(user=user)
        c = self.critic.critique_reply(user_message=user_message, reply=reply,
                                       mood=mood, ctx=ctx)
        return CritiqueResult(passes=c.passes, ok=c.ok, summary=c.summary,
                              issues=list(c.issues))

    def critique(self, system: str, payload: dict, *,
                 user: str | None = None) -> CritiqueResult:
        """通用审稿：给一段系统提示与原始材料，拿回结论。"""
        ctx = self.context(user=user)
        c = self.critic.critique(system, payload, ctx=ctx)
        return CritiqueResult(passes=c.passes, ok=c.ok, summary=c.summary,
                              issues=list(c.issues))

    # ---------- 能力入口 ----------

    @property
    def memory(self) -> "MemoryAPI":
        if self._memory_api is None:
            self._memory_api = MemoryAPI(self)
        return self._memory_api

    @property
    def mediation(self) -> "MediationAPI":
        if self._mediation_api is None:
            self._mediation_api = MediationAPI(self)
        return self._mediation_api

    @property
    def proactive(self) -> "ProactiveAPI":
        if self._proactive_api is None:
            self._proactive_api = ProactiveAPI(self)
        return self._proactive_api

    @property
    def carry(self) -> "CarryAPI":
        if self._carry_api is None:
            self._carry_api = CarryAPI(self)
        return self._carry_api

    # ---------- 生命周期 ----------

    def sync(self) -> dict:
        """把派生状态与真相源对齐（重建向量索引）。"""
        return self.storage.sync()

    def make_scheduler(self, *, users: tuple[str, ...] = ("A", "B"),
                       interval: int = 60):
        """造一个主动消息调度器。

        这是「AI 主动开口」的最后一公里：
        gate 决定能不能开口，compose 决定说什么，
        scheduler 决定什么时候开口。

        调度器的产出进本对象的输出队列（`drain()` 取），
        所以宿主可以直接把它当成「AI 主动说的话」来渲染。
        """
        from ..proactive.scheduler import Scheduler
        chair = self

        def _emit(msg) -> None:
            text = msg.text if hasattr(msg, "text") else str(msg)
            basis = getattr(msg, "basis", "") or ""
            chair.output.emit(text + ("\n" + basis if basis else ""))

        return Scheduler(gate=self.gate, composer=self.composer,
                         states=self.states, clock=self.clock,
                         users=tuple(users), interval=interval, emit=_emit,
                         observe_store=self.observe_store)

    def start_scheduler(self, *, users: tuple[str, ...] = ("A", "B"),
                        interval: int = 60):
        """启动后台调度线程。返回那个调度器（stop() 可以停它）。"""
        sched = self.make_scheduler(users=users, interval=interval)
        sched.start()
        return sched

    def describe(self) -> dict:
        """运行时事实，供宿主渲染状态面板。

        终端的 /status 原来直接摸 app.local / app.index 这些内部对象——
        那是终端自己实现了一份「怎么看状态」的逻辑。
        把它收进插件层，宿主就只需要一个方法。
        """
        storage = self.storage
        embedder = getattr(storage, "embedder", None)
        index = getattr(storage, "index", None)
        remote = self.client.remote
        return {
            "storage": type(storage).__name__,
            "local_model": getattr(self.client.local, "name", ""),
            "remote_model": getattr(remote, "name", "") if remote else "",
            "local_available": bool(getattr(self.client, "local_available", True)),
            "embedder": getattr(embedder, "name", ""),
            "index_root": str(getattr(index, "index_root", "")),
        }

    def drain(self) -> list[str]:
        """取走引擎排队的输出块。

        陪伴路径的回复会同时进队列和返回值；宿主项目想统一在一个地方
        渲染（比如 SSE / WebSocket）就用这个。
        """
        return self.output.drain()

    def close(self) -> None:
        """释放资源。

        memmap 句柄必须显式关闭，否则 Windows 上目录删不掉。
        """
        # 后台的提示任务要先收尾：它还在往存储里写，
        # 存储先关了就会写到一半。
        try:
            self.orchestrator.wait_for_hints(timeout=3.0)
        except Exception:
            pass
        try:
            self.storage.close()
        except Exception:
            pass

    def __enter__(self) -> "ThirdChair":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ---------- 内部 ----------

    @staticmethod
    def _to_item(entry) -> MemoryItem:
        if isinstance(entry, MemoryItem):
            return entry
        return MemoryItem(text=entry.text, fact_type=entry.fact_type,
                          content_hash=entry.content_hash, scope=entry.scope,
                          owner=getattr(entry, "owner", None))

    def _write(self, scope: str, text: str, fact_type: str) -> MemoryItem:
        entry = self.storage.append(scope, fact_type, text)
        return self._to_item(entry)


# ---------------- 能力：记忆 ----------------

class MemoryAPI:
    """记忆能力。

    分层规则（tc/memory/gate.py）是这个产品的地基：
    共享层双方可见，私密层各自可见，**层由代码裁决**，
    模型和调用方都只能建议。
    """

    def __init__(self, chair: ThirdChair) -> None:
        self._chair = chair

    def remember(self, text: str, *, fact_type: str = "事件",
                 subject: str | None = None, promote: bool = False,
                 confirmed: bool = True,
                 user: str | None = None,
                 mode: str = "chat") -> MemoryItem:
        """按门禁写入一条记忆。

        门禁规则：
            - 约定 / 计划 / 纪念日 且已确认 -> shared
            - promote（用户明确说「这个要让她知道」）且已确认 -> shared
            - 其余 -> 私密层，归 subject 或当前用户
            - 调解形态下，只有双方都确认的内容才进共享层，否则拒绝
        """
        ctx = self._chair.context(user=user, mode=mode)
        fact = _Fact(fact_type, subject, promote)
        scope = decide_scope(fact, ctx, confirmed=confirmed)
        if scope == REJECT:
            raise MemoryRejected(
                "写入门禁拒绝：调解形态下只有双方确认的内容能进共享层")
        return self._chair._write(scope, text, fact_type)

    def write(self, scope: str, text: str, *,
              fact_type: str = "事件") -> MemoryItem:
        """显式写进某一层。

        这是「宿主代码已经替用户做完了决定」的路径——
        比如宿主自己拿到了双方确认的结果。层在这里是显式给定的，
        不是模型建议的。
        """
        if scope not in ("shared", "p_A", "p_B"):
            raise ValueError(f"未知层: {scope!r}（可用：shared / p_A / p_B）")
        return self._chair._write(scope, text, fact_type)

    def search(self, query: str, *, user: str | None = None,
               mode: str | None = None,
               top_k: int | None = None) -> list[MemoryItem]:
        """检索。只会返回当前形态允许读取的层。"""
        ctx = self._chair.context(user=user, mode=mode)
        return list(self._chair.storage.search(query, ctx, top_k=top_k))

    def list(self, *, user: str | None = None,
             mode: str | None = None) -> list[MemoryItem]:
        """列出当前形态可见的全部记忆。"""
        ctx = self._chair.context(user=user, mode=mode)
        out: list[MemoryItem] = []
        for scope in sorted(ctx.allowed_scopes):
            out.extend(self._chair.storage.list_scope_items(scope))
        return out

    def shared(self) -> list[MemoryItem]:
        """共享层的全部记忆（双方都知道的那些）。"""
        return list(self._chair.storage.list_scope_items("shared"))

    def forget(self, content_hash: str, scope: str | None = None) -> str | None:
        """按内容哈希删除一条记忆。

        返回**被删掉的那一层**（shared / p_A / p_B）；没找到返回 None。
        返回层而不是布尔值，是因为宿主需要告诉用户「删的是哪一层」——
        私密层与共享层的意义完全不同。
        """
        scopes = [scope] if scope else ["shared", "p_A", "p_B"]
        for s in scopes:
            if self._chair.storage.remove(s, content_hash):
                return s
        return None


# ---------------- 能力：调解会话 ----------------

class MediationAPI:
    """调解会话。

    翻译有一条硬门：**双方陈述收齐之前不允许翻译**（tc/mediation/session.py）。
    这不是风格约定，是代码里的 if。
    """

    def __init__(self, chair: ThirdChair) -> None:
        self._chair = chair

    @staticmethod
    def _sid(session_id: str) -> str:
        """短码归一化：大小写不敏感。

        短码是给人抄的（发消息告诉对方），大写好看；
        但落盘文件名是小写（uuid4().hex）。
        在大小写敏感的文件系统上，拿大写去 load 会找不到文件——
        Windows 上碰巧能work，Linux 上会直接崩。
        """
        return str(session_id).strip().lower()

    def create(self, members=("A", "B"), *,
               timeout_minutes: int = 30) -> SessionInfo:
        s = create_session(list(members), self._chair.clock.now(),
                           timeout_minutes=timeout_minutes)
        self._chair.sessions.save(s)
        return _session_info(s)

    def join(self, session_id: str, user: str) -> SessionInfo:
        s = self._chair.sessions.load(self._sid(session_id))
        s = join(s, user)
        self._chair.sessions.save(s)
        return _session_info(s)

    def submit(self, session_id: str, user: str, text: str) -> SessionInfo:
        s = self._chair.sessions.load(self._sid(session_id))
        s = submit(s, user, text)
        self._chair.sessions.save(s)
        return _session_info(s)

    def translate(self, session_id: str, *, user: str = "A") -> TranslationResult:
        s = self._chair.sessions.load(self._sid(session_id))
        ctx = self._chair.context(mode="mediation", user=user)
        tr = translate_session(s, self._chair.client, ctx)
        s.translation = {"degraded": tr.degraded, "reason": tr.reason}
        mark_translated(s)
        handoff(s)
        self._chair.sessions.save(s)
        return TranslationResult(
            text_for_a=tr.text_for_a, text_for_b=tr.text_for_b,
            degraded=tr.degraded, reason=tr.reason, attempts=tr.attempts,
            critique=tr.critique)

    def get(self, session_id: str) -> SessionInfo:
        return _session_info(self._chair.sessions.load(self._sid(session_id)))

    def current(self) -> SessionInfo | None:
        """挑一个「还能提交」的会话。

        优先取阶段为 COLLECTING 的最新会话；没有就退回最后一个。
        （固定取最后一个会话 id 会在多会话时把陈述提交到错的会话里，
        而提交后不可编辑——那句话就白说了。）
        """
        ids = list(self._chair.sessions.list_ids())
        if not ids:
            return None
        for sid in reversed(ids):
            try:
                s = self._chair.sessions.load(sid)
            except KeyError:
                continue
            if getattr(s.phase, "value", str(s.phase)) == "COLLECTING":
                return _session_info(s)
        return _session_info(self._chair.sessions.load(ids[-1]))

    def advance(self, session_id: str) -> SessionInfo:
        """推进超时：COLLECTING 且过了期限 -> ABANDONED。"""
        s = self._chair.sessions.load(self._sid(session_id))
        s = advance(s, self._chair.clock.now())
        self._chair.sessions.save(s)
        return _session_info(s)

    def list(self) -> list[str]:
        return list(self._chair.sessions.list_ids())


def _session_info(s) -> SessionInfo:
    return SessionInfo(
        session_id=s.session_id,
        phase=s.phase.value if hasattr(s.phase, "value") else str(s.phase),
        members=list(s.members),
        submitted=dict(s.submitted),
        statements=dict(s.statements),
        translation=s.translation,
    )


# ---------------- 能力：转达 ----------------

class CarryAPI:
    """转达：把私下说的话，悄悄带给对方。

    这是新定位的核心能力——「你不好意思直接说的那句，
    让 AI 用对方能接住的方式递过去」。

    三步，缺一不可：
        1. **改写**——把原话变成对方能接收的一句话（不照抄、不指明来源）；
        2. **审稿 + 重叠检测**——独立一次调用查评判/施压/指明来源，
           外加一道 n-gram 的机械兜底（语义判断会漏，泄露不可逆）；
        3. **记账**——发出去的、没发出去的，全都留痕，随时可撤。
    """

    def __init__(self, chair: ThirdChair) -> None:
        self._chair = chair

    def request(self, text: str, *, to: str | None = None,
                user: str | None = None, mode: str = "private",
                relay: str | None = None) -> CarryRecord:
        """请求转达一句话给对方。

        relay 传入 = 宿主已经改写好了（跳过第 1 步，但审稿仍然跑）。
        relay 不传 = 由模型改写。
        """
        sender = user or self._chair.user
        recipient = to or ("B" if sender == "A" else "A")
        ctx = self._chair.context(user=sender, mode=mode)

        raw = (text or "").strip()
        if not raw:
            return CarryRecord(ok=False, reason="原话为空")

        # ---- 1. 改写 ----
        if relay is None:
            draft = self._chair.relay_writer.write(raw, ctx=ctx)
            if not draft.ok:
                return CarryRecord(ok=False, reason=draft.reason or "改写不出来",
                                   sender=sender, recipient=recipient)
            relay_text = draft.text
        else:
            relay_text = relay.strip()
            if not relay_text:
                return CarryRecord(ok=False, reason="可送达版本为空",
                                   sender=sender, recipient=recipient)

        # ---- 2a. 字面重合检测（机械兜底）----
        from ..memory.carry import LEAK_RATIO_LIMIT
        ratio = relay_leak_ratio(raw, relay_text)
        if ratio > LEAK_RATIO_LIMIT:
            return CarryRecord(ok=False, sender=sender, recipient=recipient,
                               reason=f"可送达版本与原话重合 {ratio:.0%}，"
                                      f"超过 {LEAK_RATIO_LIMIT:.0%}——太像原话了",
                               leak_ratio=ratio)

        # ---- 2b. 审稿 ----
        crit = self._chair.critic.critique_relay(raw=raw, relay=relay_text, ctx=ctx)
        if crit.ok and not crit.passes and crit.blocking:
            return CarryRecord(ok=False, sender=sender, recipient=recipient,
                               reason="审稿未通过：" + (crit.summary or ""),
                               leak_ratio=ratio)

        # ---- 3. 记账 ----
        carry = Carry(
            kind=KIND_RELAY, sender=sender, recipient=recipient,
            text=relay_text,
            source_hash=content_hash(raw),
            created_at=self._chair.clock.now().isoformat(),
            state=PENDING,
            note=crit.summary if crit.ok else "",
        )
        self._chair.storage.carries.add(carry)
        return CarryRecord(ok=True, id=carry.id, text=relay_text,
                           sender=sender, recipient=recipient,
                           state=carry.state, leak_ratio=ratio)

    def list(self, *, user: str | None = None,
             incoming: bool = False) -> list[CarryRecord]:
        """账本。

        outgoing = 我转出去的
        incoming = 送到我这里来的（**不显示来源**——隐蔽是这个能力的一部分）
        """
        u = user or self._chair.user
        ledger = self._chair.storage.carries
        items = (ledger.list(recipient=u) if incoming
                 else ledger.list(sender=u))
        return [CarryRecord(ok=True, id=c.id, text=c.text, sender=c.sender,
                            recipient=c.recipient, state=c.state,
                            leak_ratio=0.0) for c in items]

    def withdraw(self, carry_id: str) -> bool:
        """撤回一条还没送达的转达。"""
        return self._chair.storage.carries.withdraw(carry_id)

    def pending_for(self, recipient: str) -> list[Carry]:
        """待送达给某人的转达（主动消息调度用）。"""
        return self._chair.storage.carries.list(recipient=recipient, state=PENDING)


# ---------------- 能力：主动消息 ----------------

class ProactiveAPI:
    """门控主动消息。

    「主动开口」是这个产品最容易变招摇的地方，所以这里的规矩是：
        - 数值模型决定**能不能**开口（思念值 vs 门槛），不是模型决定；
        - 到了门槛之后由模型写正文，但**必须带依据**；
        - 只从共享层取材，永远不碰私密层。
    """

    def __init__(self, chair: ThirdChair) -> None:
        self._chair = chair
        # 「对方还活跃吗」由宿主给——要知道这件事需要跨设备状态，
        # 那是 L1 的事。在那之前默认 True（不拦着）。
        self.partner_active = True

    def deliver(self, carry_id: str, *,
                recipient: str | None = None) -> ProactiveMessage:
        """把一条待送达的转达做成主动消息送给对方。

        送出后标记为已送达（账本里留痕）。
        """
        ledger = self._chair.storage.carries
        c = ledger.get(carry_id)
        if c is None or c.state != "pending":
            return ProactiveMessage(ok=False)
        msg = self.compose(c.text, user=c.recipient, key=f"carry:{c.id}",
                           ready_text=c.text)
        if msg.ok:
            ledger.update(c.id, state=DELIVERED,
                          delivered_at=self._chair.clock.now().isoformat())
        return msg

    def compose(self, text: str, *, fact_type: str = "约定",
                user: str | None = None, key: str = "",
                file: str = "", ready_text: str = "") -> ProactiveMessage:
        """基于一条共享层事实写一条主动消息。

        生成之后会走一次**独立的模型审稿**，专查「把 AI 自己放进
        这段关系里」（我想你 / 我等你好久了）、施压、替对方表态、
        泛泛的关心。不过就退回纯客观模板（degraded=True）。

        注意措辞里的「你」指的是**伴侣**，不是 AI 自己。
        """
        ctx = self._chair.context(user=user)
        fact = {"text": text, "fact_type": fact_type,
                "key": key or f"shared#{text[:16]}", "file": file or "shared"}
        if ready_text:
            fact["ready_text"] = ready_text
        c = self._chair.composer.compose(fact=fact, ctx=ctx)
        return ProactiveMessage(body=c.body, basis=c.basis, key=c.key, ok=c.ok,
                                degraded=c.degraded)

    def state(self, user: str | None = None) -> UserState:
        return self._chair.states.load(user or self._chair.user)

    def set_quiet(self, user: str | None = None,
                  hours: int | None = None) -> UserState:
        """进入勿扰：抬高开口门槛，但思念值不清零。"""
        u = user or self._chair.user
        st = self._chair.states.load(u)
        self._chair.gate.set_quiet(st, self._chair.clock.now(), hours)
        self._chair.states.save(st)
        return st

    def feedback(self, level: int, user: str | None = None) -> UserState:
        """对最近一条主动消息的反馈：1 舒服 / 2 一般 / 3 烦。"""
        u = user or self._chair.user
        st = self._chair.states.load(u)
        self._chair.gate.on_feedback(st, level)
        self._chair.states.save(st)
        return st

    def should_send(self, user: str | None = None,
                    now=None) -> tuple[bool, str]:
        """现在该不该主动开口。返回 (该发, 原因)。"""
        u = user or self._chair.user
        st = self._chair.states.load(u)
        return self._chair.gate.should_send(st, now or self._chair.clock.now(),
                                            partner_active=self.partner_active)

    def plan(self, user: str | None = None, now=None,
             *, partner_active: bool | None = None) -> "ProactivePlan":
        """完整的主动消息计划：能不能发 + 为什么 + 拿什么发。

        这是宿主跑调度循环时该用的方法——
        判定顺序是「先看有没有话可说，再看别的」：
        共享层没有未发过的共同记忆，就直接不发，不管分数多高。
        """
        u = user or self._chair.user
        st = self._chair.states.load(u)
        now = now or self._chair.clock.now()
        pa = self.partner_active if partner_active is None else partner_active
        # 分量由候选紧迫度推导，每次判定前刷新一次。
        self._chair.gate.accumulate(st, now)
        self._chair.states.save(st)
        ok, why, cand = self._chair.gate.plan(st, now, partner_active=pa)
        return ProactivePlan(ok=ok, reason=why, candidates=cand,
                             weight=st.pending_weight, threshold=st.threshold)

    def mark_sent(self, key: str, user: str | None = None,
                  now=None) -> None:
        """记一条已发出的主动消息（去重 + 频率统计）。"""
        u = user or self._chair.user
        st = self._chair.states.load(u)
        self._chair.gate.mark_sent(st, key, now or self._chair.clock.now())
        self._chair.states.save(st)

    def candidates(self, user: str | None = None, now=None) -> list[dict]:
        """可以拿来触发主动消息的共享层事实。"""
        u = user or self._chair.user
        st = self._chair.states.load(u)
        return self._chair.gate.collect_candidates(
            st, now or self._chair.clock.now())


# ---------------- 异步外观 ----------------

class AsyncMemoryAPI:
    """记忆能力的异步包装。"""

    def __init__(self, inner: MemoryAPI) -> None:
        self._inner = inner

    async def remember(self, *args, **kwargs):
        return await asyncio.to_thread(self._inner.remember, *args, **kwargs)

    async def write(self, *args, **kwargs):
        return await asyncio.to_thread(self._inner.write, *args, **kwargs)

    async def search(self, *args, **kwargs):
        return await asyncio.to_thread(self._inner.search, *args, **kwargs)

    async def list(self, *args, **kwargs):
        return await asyncio.to_thread(self._inner.list, *args, **kwargs)

    async def shared(self, *args, **kwargs):
        return await asyncio.to_thread(self._inner.shared, *args, **kwargs)

    async def forget(self, *args, **kwargs):
        return await asyncio.to_thread(self._inner.forget, *args, **kwargs)


class AsyncMediationAPI:
    """调解会话的异步包装。"""

    def __init__(self, inner: MediationAPI) -> None:
        self._inner = inner

    async def create(self, *args, **kwargs):
        return await asyncio.to_thread(self._inner.create, *args, **kwargs)

    async def join(self, *args, **kwargs):
        return await asyncio.to_thread(self._inner.join, *args, **kwargs)

    async def submit(self, *args, **kwargs):
        return await asyncio.to_thread(self._inner.submit, *args, **kwargs)

    async def translate(self, *args, **kwargs):
        return await asyncio.to_thread(self._inner.translate, *args, **kwargs)

    async def get(self, *args, **kwargs):
        return await asyncio.to_thread(self._inner.get, *args, **kwargs)

    async def list(self, *args, **kwargs):
        return await asyncio.to_thread(self._inner.list, *args, **kwargs)


class AsyncProactiveAPI:
    """主动消息的异步包装。"""

    def __init__(self, inner: ProactiveAPI) -> None:
        self._inner = inner

    async def compose(self, *args, **kwargs):
        return await asyncio.to_thread(self._inner.compose, *args, **kwargs)

    async def state(self, *args, **kwargs):
        return await asyncio.to_thread(self._inner.state, *args, **kwargs)

    async def set_quiet(self, *args, **kwargs):
        return await asyncio.to_thread(self._inner.set_quiet, *args, **kwargs)

    async def feedback(self, *args, **kwargs):
        return await asyncio.to_thread(self._inner.feedback, *args, **kwargs)

    async def should_send(self, *args, **kwargs):
        return await asyncio.to_thread(self._inner.should_send, *args, **kwargs)

    async def candidates(self, *args, **kwargs):
        return await asyncio.to_thread(self._inner.candidates, *args, **kwargs)


class AsyncThirdChair:
    """异步外观。

    引擎是同步的（HTTP 层用标准库 urllib），所以异步接口把调用放进工作线程，
    不阻塞事件循环——这是嵌进 web 后端最省事的接法。

    真正需要非阻塞传输（比如同时压几百个请求）时，
    可以自己实现一个 Target（async 版）传给同步接口——
    引擎只认 Target 的形状，不关心它是同步还是异步。
    """

    def __init__(self, chair: ThirdChair) -> None:
        self._chair = chair
        self._memory: AsyncMemoryAPI | None = None
        self._mediation: AsyncMediationAPI | None = None
        self._proactive: AsyncProactiveAPI | None = None

    @classmethod
    def create(cls, **kwargs) -> "AsyncThirdChair":
        return cls(ThirdChair(**kwargs))

    @property
    def memory(self) -> AsyncMemoryAPI:
        if self._memory is None:
            self._memory = AsyncMemoryAPI(self._chair.memory)
        return self._memory

    @property
    def mediation(self) -> AsyncMediationAPI:
        if self._mediation is None:
            self._mediation = AsyncMediationAPI(self._chair.mediation)
        return self._mediation

    @property
    def proactive(self) -> AsyncProactiveAPI:
        if self._proactive is None:
            self._proactive = AsyncProactiveAPI(self._chair.proactive)
        return self._proactive

    async def chat(self, *args, **kwargs) -> ChatReply:
        return await asyncio.to_thread(self._chair.chat, *args, **kwargs)

    async def confirm(self, *args, **kwargs) -> list[MemoryItem]:
        return await asyncio.to_thread(self._chair.confirm, *args, **kwargs)

    async def translate(self, *args, **kwargs) -> TranslationResult:
        return await asyncio.to_thread(self._chair.translate, *args, **kwargs)

    async def critique_reply(self, *args, **kwargs) -> CritiqueResult:
        return await asyncio.to_thread(self._chair.critique_reply, *args, **kwargs)

    async def critique(self, *args, **kwargs) -> CritiqueResult:
        return await asyncio.to_thread(self._chair.critique, *args, **kwargs)

    async def sync(self) -> dict:
        return await asyncio.to_thread(self._chair.sync)

    async def close(self) -> None:
        await asyncio.to_thread(self._chair.close)

    async def __aenter__(self) -> "AsyncThirdChair":
        return self

    async def __aexit__(self, *exc) -> None:
        await self.close()


# @ 唤起之后能跟的命令。
# 只认这几个开头词，别的按闲聊处理——
# 命令面越窄越不容易误触发，误触发一次「记一下」就把闲聊写进记忆了。
_COMMAND_PREFIXES = (
    ("remember", ("记一下", "记下", "记住", "帮我记")),
    ("forget", ("忘一下", "删掉", "忘记", "别记了")),
    ("translate", ("翻译", "translate")),
)


def _split_command(text: str) -> tuple[str, str]:
    """把「记一下 11 月 20 号看展」拆成 ("remember", "11 月 20 号看展")。"""
    s = (text or "").strip()
    if not s:
        return "", ""
    for kind, words in _COMMAND_PREFIXES:
        for w in words:
            if s.lower().startswith(w):
                return kind, s[len(w):].strip(" ：:，,、")
    return "", s


def _proactive_cfg(custom):
    """主动消息的数值参数，归一成门控能吃的形状。

    ProactiveGate 要的是「一个带 .proactive 的对象」（整份 Config），
    而插件层手上只有数值参数本身。直接传 ProactiveCfg 会在
    `self.cfg.proactive` 那一行 AttributeError——
    而且只在真的要读数值的时候才炸（/quiet 必炸，/f1 炸，/f3 不炸），
    属于最难查的那类错。

    所以这里做归一化，接受三种给法：
        None          -> 默认数值（立项书 4.9.1 那一套）
        ProactiveCfg  -> 包成一份只填了 proactive 段的 Config
        完整 Config    -> 原样使用

    这里刻意不读 config.toml——那是本项目的布局。
    """
    from ..config import Config, ProactiveCfg
    if custom is None:
        custom = ProactiveCfg()
    if isinstance(custom, ProactiveCfg):
        cfg = Config(root=Path("."))
        cfg.proactive = custom
        return cfg
    return custom
