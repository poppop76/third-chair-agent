# -*- coding: utf-8 -*-
"""插件层：对外外观。

这是宿主项目唯一需要认识的东西。里面装的还是原来那套引擎
（orchestrator / translator / critic / memory），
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
import uuid
from pathlib import Path
from typing import Any

from ..agent.critic import Critic
from ..agent.hint_writer import HintWriter
from ..agent.judge import Judge
from ..agent.memory import MemoryDecider
from ..agent.relay import RelayWriter
from ..core.observe import KIND_HINT
from dataclasses import replace

from ..core.protocol import PRIVATE, Context
from ..core.relation import RelationStore
from ..events import OutputQueue
from ..llm.client import Client
from ..memory.gate import REJECT, decide_scope
from ..memory.hint import Hint
from ..memory.scope import make_context
from ..memory.store import MemoryItem
from ..mediation.pipeline import translate_session
from ..personality import ALL as PERSONAS, get as get_personality
from ..progress import ProgressEvent, ProgressTracker, emit_progress
from ..session_log import ChatLog
from ..memory.vault import display_view, export_bundle, wipe_scope
from ..memory.backup import (MIGRATION_SECTIONS, decrypt_bundle,
                             encrypt_bundle, restore_bundle,
                             WrongPassphrase)
from ..memory.carry import (
    DELIVERED, KIND_RELAY, PENDING, Carry, relay_leak_ratio,
)
from ..mediation.session import (
    MediationProtocolError, advance, create_session, handoff, join,
    mark_translated, submit,
)
from ..mediation.translate import Translator
from ..orchestrator import REPLY_SYSTEM, Orchestrator
from ..orchestrator import classify_error
from ..core.userstate import StateStore, UserState
from ..util.clock import SystemClock
from ..util.text import content_hash
from .mention import Mention, MentionSpec
from .provider import Provider
from .cardstore import CardStore
from .cards import (
    ACTION_CONFIRM, ACTION_DECLINE, CARD_HINT, CARD_MEMORY,
    Card, CardAction, CardField, card_to_pending_view,
    hint_card, memory_card,
)
from ..trace import TraceStore
from .results import (
    CarryRecord, ChatReply, CommandResult, CritiqueResult, PendingMemory,
    SessionInfo, TranslationResult,
)
from .storage import (
    FileSessionStore, FileStorage, InMemorySessionStore, InMemoryStorage,
    Storage,
)


class PluginError(RuntimeError):
    """插件层的一般错误。"""


class MemoryRejected(PluginError):
    """写入门禁拒绝了这次写入。"""


class PendingNotFound(PluginError):
    """这张待确认卡片不在了（已回执，或引擎重启后丢了）。

    为什么单独一类：
        它**不是技术故障**，是对话状态。
        契约的 error_code 里对应的是 "empty"，
        宿主该显示「这张卡片已经不在了」，而不是「出错了」。
    """


# 待确认卡片表的上限。
# 只留最近这么多张——长驻进程不能把卡片全攒在内存里。
_PENDING_LIMIT = 64
# 待确认卡片表的上限。同一批理由：长驻进程不能把卡片全攒在内存里。
_CARD_LIMIT = 64


class InMemoryStateStore:
    """内存型状态存储（当前性格）。"""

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
                 clock: Any = None, span_log: Any = None,
                 # budget 曾经是「日调用上限 / 月金额上限」。
                 # 那是本机自带 key 形态之前的做法，现在没有意义了
                 # （钱是用户自己的，「额度」对用户没意义）。
                 # 参数留着只为不破坏旧调用方——**不再生效**。
                 budget: Any = None,
                 embedder: Any = None,
                 # 模型价格表（美元/百万 token），用来算「这一轮花了多少钱」。
                 pricing: Any = None,
                 top_k: int = 8, cosine_floor: float = 0.35,
                 local_available: bool = True,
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
        self.pricing = pricing or {}
        self.log = ChatLog(_state_dir or getattr(self.storage, "root", None),
                          me=user)
        self.states = state_store or self._resolve_states(self.storage)

        # 待确认的日记卡片（等用户点头才落盘）。
        #
        # 为什么要存起来：卡片得有一个**稳定的 id**，
        # 宿主（手机 App）拿着 id 回执，而不是把引擎内部的 pending
        # 对象跨进程传回来——那等于让宿主持有引擎的实现细节。
        # 契约里 /v1/confirm 的请求体因此只有 id + 选择，没有对象。
        #
        # 有界：只留最近 _PENDING_LIMIT 张。
        # 无界的话长驻进程会把卡片全攒在内存里。
        self._pending_cards: dict[str, PendingMemory] = {}
        self._pending_order: list[str] = []

        # 待确认卡片（等用户点头才执行）。
        #
        # 两类卡：
        #   memory  记一件事      -> 落盘（层由门禁裁决）
        #   hint    给 TA 一句提醒 -> 写本地转达账本 + 投递到对方提示池
        #
        # 有界：只留最近 _CARD_LIMIT 张。
        # 无界的话长驻进程会把卡片全攒在内存里。
        self._cards: dict[str, Card] = {}
        self._card_order: list[str] = []
        # 卡片落盘——**待办不能丢**。
        #
        # 原来卡片只在内存里，进程一死就没了。
        # 而手机系统提示这个功能要求「应用被杀掉、
        # 用户过一会儿才回来」也能继续确认。
        self._card_store = CardStore(
            (Path(_state_dir) / "pending_cards.json") if _state_dir else None,
            limit=_CARD_LIMIT)
        for c in self._card_store.load():
            self._cards[c.id] = c
            self._card_order.append(c.id)

        # 成员身份与关系绑定。
        #
        # 为什么没有「选 A 方 / B 方」：
        #     两个人之间靠**邀请码或二维码匹配绑定**。
        #     本机自动得到一个成员标识，用户什么都不用选；
        #     绑定后双方各拿到对方的标识，关系 id 两端一致。
        self.relations = RelationStore(
            getattr(self.storage, "state_dir", None) or ".")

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
                             span_log=span_log, clock=self.clock)
        # 进度账本：宿主随时能问「它现在在干嘛」。
        # 引擎只管发事件，这里负责记账与对外暴露。
        self.progress_tracker = ProgressTracker()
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
        # 调用链：给用户看自己的这轮对话（原文 + 思维链 + token + 费用）。
        # 落在 state/traces/ —— 它含原文，跟 memories 一样是运行时目录。
        _state_dir = getattr(self.storage, "state_dir", None)
        self.traces = TraceStore(
            (Path(_state_dir) / "traces") if _state_dir else None)

        # 地图供应商 + 定位采集器（设备域）。
        #
        # 为什么放在设备域而不是账号域：
        #     地图 key 是**按安装**绑的（包名 + 签名 SHA1），
        #     调试版和发布版的 SHA1 不一样 -> 换设备 key 就不成立。
        #     所以「用哪家地图」是这台设备的事，不是这个账号的事。
        from ..memory.collector import LocationCollector, PointBuffer
        from ..memory.mapprovider import MapProviderStore
        self.map_providers = MapProviderStore(
            Path(_state_dir) if _state_dir else None)
        # 采集器：原始点 -> 停留 / 行程。
        # 没有观察层的宿主（内存后端）也能用：ObservationStore 本身
        # 支持内存模式，所以这里只在**完全拿不到观察层**时才置空。
        _observations = getattr(self.storage, "observations", None)
        self.collector: "LocationCollector | None" = None
        if _observations is not None:
            _geo_root = (Path(_state_dir) / "geo") if _state_dir else None
            self.collector = LocationCollector(
                _observations,
                PointBuffer(_geo_root),
                ledger_root=_geo_root,
            )

        # 供应商注册表（模型供应商 + 地图供应商）。
        #
        # 跟 map_providers 分工：
        #   map_providers  记「原生采集用哪家」（编译期就定好的结论）
        #   registry       记「用户在 App 里配了哪些厂商、地址、Key」
        # 后者才是设置页那两页要读写的东西。
        from .registry import ProviderRegistry
        # 用 storage.root 而不是 __init__ 的 root 参数：
        # 后者可能是 None（存储由宿主给），而保管库要的是**实际的数据根**。
        _storage_root = getattr(self.storage, "root", None) or root
        self.registry = ProviderRegistry(
            root=Path(_storage_root) if _storage_root else None,
            state_dir=Path(_state_dir) if _state_dir else None,
        )

        # 启动时把**当前生效的那家模型**接成远端端点。
        self._restore_model_target()

        self.orchestrator = Orchestrator(
            store=self.storage, retriever=retriever, client=self.client,
            output=self.output, span_log=span_log, clock=self.clock,
            judge=self.judge, critic=self.critic, decider=self.decider,
            reply_system=reply_system or REPLY_SYSTEM,
            persona_of=self._persona_of,
            profile_of=self.persona_profile,
            base_system_of=self.base_system_of,
            hints=self.hints, hint_channel=self.hint_channel,
            hint_writer=self.hint_writer,
            observe_store=self.observe_store, reports=self.report_log,
            traces=self.traces, pricing=pricing)
        self.translator = Translator(self.client)
        self.relay_writer = RelayWriter(self.client)

        # 能力入口（惰性属性，用到才建）
        self._memory_api: MemoryAPI | None = None
        self._mediation_api: MediationAPI | None = None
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
        """取某个用户当前的性格。编排层按请求调用它。

        **自定义的措辞（persona_tone）覆盖预设自带的**——
        用户改过就按用户改的来。
        """
        try:
            st = self.states.load(user)
        except Exception:
            return None
        base = get_personality(st.persona)
        if base is None:
            base = get_personality("default")
        tone = str(getattr(st, "persona_tone", "") or "")
        if tone and tone != getattr(base, "tone", ""):
            from ..personality import with_persona
            base = with_persona(base, tone=tone)
        return base

    def persona_list(self) -> list:
        """全部可选性格（带各自的原始设定）。

        ## 为什么用户要看到这些

        「陪伴官设定」这一页要**把系统原来的设定显示出来**，
        让用户知道自己改的是哪一段话——不然他面对一个空输入框，
        只能凭感觉写。

        所以每个预设的原始 tone、句数上限、能不能追问、能不能用 emoji
        都要给出来。
        """
        from ..personality import ALL
        out = []
        for p in ALL:
            out.append({
                "key": p.key,
                "name": p.name,
                "desc": p.desc,
                "tone": p.tone,
                "max_sentences": int(p.max_sentences),
                "ask_followup": bool(p.ask_followup),
                "emoji": bool(p.emoji),
                "sharp": bool(p.sharp),
            })
        return out

    @property
    def persona(self):
        """当前用户的性格。"""
        p = self._persona_of(self.user)
        return p or get_personality("default")

    # ---------- 图片 ----------

    def upload_image(self, data: bytes, *, filename: str = "", mime: str = "",
                     user: str | None = None, mode: str | None = None,
                     caption: str = "", remember: bool = True):
        """存一张图片。

        为什么图片进记忆层：
            她发的那张图本身就是「她说过的一句话」。
            只放在附件目录里的话，它就是个没人会看的文件夹；
            进了记忆层，它才会被检索、被引用、被跨会话带回来。

        caption：一句话说明（谁拍的、什么场景）。
            **当前模型不支持视觉**，所以图的内容对模型是不可见的——
            有了 caption，模型至少知道「她发过一张图，说的是什么」。
            换成支持视觉的模型时，图片本体也会一起送进去
            （MediaItem.to_model_part 已留好接口）。

        返回 MediaItem。
        """
        u = user or self.user
        scope = PRIVATE
        item = self.storage.media.save(
            data, scope=scope, mime=mime, filename=filename)
        if remember:
            text = caption.strip() or "她发了一张图片"
            # 走 FileStorage.append 而不是 store.append：
            # 前者负责**重建索引**，后者只写 MD——
            # 只写不索引的话，这条记忆永远搜不到。
            self.storage.append(
                scope, "事件", f"{text}（图片 {item.id}）", owner=u)
        return item

    # ---------- 关系匹配（邀请码 / 二维码） ----------

    def relation_status(self) -> dict:
        """当前的关系绑定状态。宿主据此决定显示「邀请 TA」还是「已绑定」。"""
        rel = self.relations.load()
        return {
            "member_id": rel.my_id,
            "state": rel.state,
            "peer_id": rel.peer_id,
            "relation_id": rel.relation_id,
            "bound": rel.bound,
            "bound_at": rel.bound_at,
            "pending_peer": bool(rel.pending_peer_id),
            "invite_active": bool(rel.invite and rel.invite.usable()),
            "invite_expires_at": rel.invite.expires_at if rel.invite else 0,
        }

    def invite_peer(self, *, ttl_s: int = 0) -> dict:
        """生成邀请 TA 的邀请码。

        返回两样东西：
            ``code`` 纯码——微信里发一串字，对方粘贴就行
            ``uri``  二维码里放的内容——扫一下就跳进绑定流程

        同一个码的两种载体，因为异地恋的现实场景是**微信里发消息**：
        纯文本比二维码更容易复制、被念出来。
        """
        rel, code = self.relations.issue_invite(ttl_s=int(ttl_s or 0) or None)
        payload = self.relations.invite_payload(code)
        payload.update({
            "member_id": rel.my_id,
            "expires_at": rel.invite.expires_at if rel.invite else 0,
        })
        return payload

    def join_by_code(self, code: str, *, peer_id: str = "") -> dict:
        """用邀请码发起绑定（对方那一步）。

        码要**送到发行方**去校验——邀请码只有发行方知道。
        这里返回的是「已提交，等待对方确认」。
        """
        pid = peer_id or self.relations.load().my_id
        try:
            rel = self.relations.redeem_invite(code, peer_id=pid)
        except ValueError:
            # 码不在本机 -> 说明要送到对方那里校验。
            # 宿主负责把 code 传过去，再调本机之外的发行方接口。
            return {"ok": False, "state": "pending",
                    "message": "邀请码需要送到对方那里确认"}
        return {"ok": True, "state": rel.state,
                "relation_id": rel.pending_relation_id,
                "message": "已提交，等对方确认"}

    def confirm_peer(self) -> dict:
        """确认对方的绑定请求 -> 绑定成立。"""
        try:
            rel = self.relations.accept_pending()
        except ValueError as e:
            return {"ok": False, "message": str(e)}
        return {"ok": True, "state": rel.state,
                "relation_id": rel.relation_id, "peer_id": rel.peer_id,
                "message": "已绑定"}

    def reject_peer(self) -> dict:
        """拒绝对方的绑定请求。"""
        rel = self.relations.reject_pending()
        return {"ok": True, "state": rel.state, "message": "已拒绝"}

    def unbind_peer(self) -> dict:
        """解除绑定。**不删记忆**——记忆是用户的，不是关系的。"""
        rel = self.relations.unbind()
        return {"ok": True, "state": rel.state, "message": "已解除绑定"}

    def images(self, *, user: str | None = None) -> list:
        """列出这个用户的图片，按时间倒序。"""
        u = user or self.user
        return list(self.storage.media.list(PRIVATE))

    def _image_parts(self, image_ids, user: str | None = None) -> list:
        """把图片 id 变成多模态 parts。

        取不到图就**跳过**——不假装有图。
        宁可让模型少看一样东西，也不要给它一个坏引用。
        """
        if not image_ids:
            return []
        store = getattr(self.storage, "media", None)
        if store is None:
            return []
        root = getattr(self.storage, "memories", None)
        out: list[dict] = []
        for mid in image_ids:
            try:
                item = store.get(PRIVATE, str(mid))
            except Exception:
                item = None
            if item is None:
                continue
            try:
                part = item.to_model_part(root=root)
            except Exception:
                part = None
            if part:
                out.append(part)
        return out

    # ---------- 进度 ----------

    def _with_progress(self, on_event):
        """把引擎事件转发出去，并把 progress 事件记进账本。

        两件事一起做：
          1. 宿主给的 on_event 原样转发（一个都不改）——
             终端靠它画动效、擦掉作废的半截；
          2. progress 事件额外记一笔，
             宿主就能问「它现在在干嘛」而不用自己解析事件流。
        """
        tracker = self.progress_tracker

        def handler(ev):
            if isinstance(ev, dict) and ev.get("kind") == "progress":
                tracker.record(ProgressEvent.from_dict(ev))
            if on_event is not None:
                on_event(ev)

        return handler

    def progress(self):
        """当前进度。

            ev = chair.progress()
            ev.text        # 「查看 TA 的位置…」
            ev.done        # 这一步结束了吗
            ev.step        # 机器可读的标识

        没有任何进度时返回 None。
        """
        return self.progress_tracker.current()

    def progress_history(self):
        """这一轮（或最近几轮）的进度流水。"""
        return self.progress_tracker.history()

    # ---------- 提示词（形象 / 性格） ----------

    def persona_prompts(self, user: str | None = None) -> dict:
        """系统原来的设定 + 用户改过的部分。

        ## 为什么原样端出来

        「我的第三把椅子是谁」是**用户的东西**。
        之前界面上只有一个空输入框，用户对着它只能凭感觉写——
        看不见系统原来怎么写的，改完也不知道改的是哪一段。

        所以这里给三样：
            image   形象（用户可改）
            rules   行为规范（**只读**——产品级契约，改坏了是功能坏了）
            persona 性格的措辞（用户可改，在「性格配置」那一页）
        """
        from ..orchestrator import PROMPT_PERSONA, PROMPT_RULES
        u = user or self.user
        try:
            st = self.states.load(u)
            image = str(getattr(st, "image", "") or "")
        except Exception:
            image = ""
        p = self._persona_of(u)
        return {
            "image": image or PROMPT_PERSONA,
            "image_default": PROMPT_PERSONA,
            "image_edited": bool(image) and image != PROMPT_PERSONA,
            "rules": PROMPT_RULES,
            "rules_editable": False,
            "persona_tone": str(getattr(p, "tone", "") or ""),
            "persona_default_tone": self._persona_default_tone(u),
        }

    def _persona_default_tone(self, user: str) -> str:
        """性格预设**原本**的措辞（用户改过之后的对照）。"""
        try:
            st = self.states.load(user)
            from ..personality import get_personality
            base = get_personality(str(getattr(st, "persona", "") or "default"))
            return str(getattr(base, "tone", "") or "") if base else ""
        except Exception:
            return ""

    def set_persona_image(self, image: str, *,
                          user: str | None = None) -> dict:
        """改「形象」（它是谁）。传空串 = 恢复系统原文。"""
        u = user or self.user
        st = self.states.load(u)
        st.image = str(image or "").strip()
        self.states.save(st)
        return self.persona_prompts(u)

    def base_system_of(self, user: str) -> str:
        """这个用户的基础提示词 = 用户的形象 + 产品级行为规范。

        行为规范**永远是系统那份**——它写的是怎么处理危机、
        记忆的边界、输出格式，不是「这位陪伴官的人设」。
        """
        from ..orchestrator import PROMPT_PERSONA, PROMPT_RULES
        image = PROMPT_PERSONA
        try:
            st = self.states.load(user)
            custom = str(getattr(st, "image", "") or "").strip()
            if custom:
                image = custom
        except Exception:
            pass
        if PROMPT_RULES:
            return f"{image}\n\n{PROMPT_RULES}" if image else PROMPT_RULES
        return image

    def persona_profile(self, user: str | None = None) -> str:
        """「用户性格」——AI 归纳出来的对用户的印象。

        **用户可以改**：归纳是 AI 的活，改是用户的活。
        """
        u = user or self.user
        try:
            st = self.states.load(u)
        except Exception:
            return ""
        return str(getattr(st, "profile", "") or "")

    def set_persona_profile(self, profile: str, *,
                            user: str | None = None) -> str:
        """改「用户性格」。传空串 = 清掉，回到「没归纳过」。"""
        u = user or self.user
        st = self.states.load(u)
        st.profile = str(profile or "").strip()
        self.states.save(st)
        return st.profile

    def set_persona_tone(self, tone: str, *, user: str | None = None) -> object:
        """设置**自定义**性格提示词（措辞与口吻）。

        传空串 = 回到预设自带的。
        改动只碰**措辞**：性格的边界（guard）不归用户管，
        长度规范也不归性格管——那是产品底线，不是提示词。
        """
        u = user or self.user
        st = self.states.load(u)
        st.persona_tone = str(tone or "")
        self.states.save(st)
        return self._persona_of(u) or get_personality("default")

    def usage(self):
        """用量快照：调用次数、token、缓存命中率。

        宿主项目接监控的入口——
        不用碰内部的 provider、span 或日志格式。

            snap = chair.usage()
            snap.calls            # 调用次数
            snap.prompt_tokens    # 输入 token
            snap.completion_tokens  # 输出 token
            snap.cache_hit_ratio  # 缓存命中率 0.0 ~ 1.0
            snap.by_purpose       # {"chat": 12, "judge": 12, ...}
        """
        return self.client.usage_snapshot()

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
        scope = PRIVATE
        if query:
            return [ep for ep, _s in store.search(scope, query)]
        return store.list_episodes(scope)

    def delete_episode(self, episode_id: str, *, user: str | None = None) -> bool:
        store = getattr(self.storage, "episodes", None)
        if store is None:
            return False
        u = user or self.user
        return store.delete(PRIVATE, episode_id)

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
        for peer in ("A", "B"):
            for h in pool.list(peer):
                if h.from_user == u:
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
        for peer in ("A", "B"):
            for h in pool.list(peer):
                if h.id != hint_id or h.from_user != u:
                    continue
                pool.delete(peer, hint_id)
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

    # ---------- 定位采集 ----------

    def ingest_locations(self, points: list, *,
                         flush: bool = False) -> dict:
        """收一批原始定位点，算出停留与行程，落进观察层。

        **不接 user 参数**：位置数据是**这台设备的主人**的，
        不是「A 方 / B 方」的。设备上只有一个主人，
        聊天里的 A/B 是关系里的两个角色，不是两个设备。

        flush=True 表示「采集到此为止」——
        还开着的段落（人还在那儿 / 还在路上）也结算掉。
        """
        if self.collector is None:
            raise RuntimeError("当前存储没有观察层，采集器不可用")
        return self.collector.ingest(points, user=self.user, flush=flush)

    def apply_routes(self, segments: list) -> dict:
        """把路径规划的结果回填到已经落盘的行程上。

        宿主拿时间窗去问地图 API（真实路网距离），
        回来按时间窗对上号，覆盖掉引擎算的估算值。
        """
        if self.collector is None:
            raise RuntimeError("当前存储没有观察层，采集器不可用")
        return self.collector.apply_routes(segments, user=self.user)

    # ---------- 地图供应商 ----------

    def map_provider(self) -> dict:
        """当前选的地图供应商，和宿主探测到的可用列表。"""
        return self.map_providers.get()

    def set_map_provider(self, *, selected: str | None = None,
                         available: list[str] | None = None,
                         route_provider: str | None = None) -> dict:
        """设置地图供应商。

        selected    用户选了哪家
        available   宿主探测到哪几家能用（key 配好了、SDK 初始化成功）
        route_provider 路径规划用哪家（默认跟 selected 走）

        **这里不存 key。** key 编译期就在 APK 里了，
        这一层只存「哪几家能用」这个结论。
        """
        try:
            return self.map_providers.set(
                selected=selected, available=available,
                route_provider=route_provider)
        except KeyError as exc:
            raise ValueError(str(exc)) from exc

    def observation_track(self, user: str | None = None,
                          date: str = "") -> dict:
        """某一天的**原始轨迹**（坐标 + 停留 + 行程段）。

        ## 为什么 observation_view 不够

        observation_view 给的是**锚点**（「家 -> 公司」这种），
        界面画不出线——它没有坐标。

        而这个接口给的是**坐标序列**（已经在采集层归一成 GCJ-02），
        界面能直接画出「今天走过的路」，还能点开某一段看
        「这段多长、多久、是什么方式」。

        ## 隐私

        原始坐标**只在本机**：这个接口只被本机的 App 调用，
        地址是 127.0.0.1 上的随机端口 + 每次启动重新生成的令牌。
        原始坐标不上云——这是产品的承诺，这条接口不破坏它。

        ## 阈值（跟采集层一致）

            停留  150 米内待够 8 分钟
            行程  移动至少 200 米、且至少 1 分钟
            方式  85 百分位速度：<7 走路 / 7~20 骑车 / >=20 开车
        阈值不在这里重新定义 —— 直接用采集层的那一套，
        免得两处漂移（这个项目最烦的就是「两个地方各写一个阈值」）。
        """
        if self.collector is None:
            return {"date": date, "points": [], "stays": [], "trips": []}
        from ..memory import collector as _collector
        u = user or self.user
        try:
            allpts = self.collector.buffer.load(u)
        except Exception:
            allpts = []
        if not allpts:
            return {"date": date, "points": [], "stays": [], "trips": []}

        # 按**本地日期**筛（用户看的是「今天」）。
        def local_date(p) -> str:
            return p.ts.astimezone().strftime("%Y-%m-%d")

        if date:
            pts = [p for p in allpts if local_date(p) == date]
        else:
            pts = [p for p in allpts
                   if local_date(p) == local_date(allpts[-1])]
        if not pts:
            return {"date": date, "points": [], "stays": [], "trips": []}

        stays, trips = _collector.segment(pts, finalize=True)

        out_points = [
            {
                "ts": p.ts.isoformat(),
                "lng": round(p.lon, 6),
                "lat": round(p.lat, 6),
                "accuracy_m": p.accuracy_m,
                "speed_mps": p.speed_mps,
                "provider": p.provider,
            }
            for p in pts
        ]
        out_stays = []
        for seg in stays:
            out_stays.append({
                "start": seg.start.isoformat(),
                "end": seg.end.isoformat(),
                "minutes": round(seg.minutes, 1),
                "lng": round(sum(p.lon for p in seg.points) / len(seg.points), 6),
                "lat": round(sum(p.lat for p in seg.points) / len(seg.points), 6),
                "anchor": seg.anchor,
                "confidence": seg.confidence,
                # place / temporary：界面靠它区分「去过的地方」和「临时停留」
                "kind": seg.kind,
            })
        out_trips = []
        for seg in trips:
            out_trips.append({
                "start": seg.start.isoformat(),
                "end": seg.end.isoformat(),
                "minutes": round(seg.minutes, 1),
                "distance_m": round(seg.distance_m, 1),
                "mode": seg.mode,
                "mode_confidence": round(seg.mode_confidence, 3),
                "estimated": seg.estimated,
                "from_anchor": seg.from_anchor,
                "to_anchor": seg.to_anchor,
                "path": [[round(p.lon, 6), round(p.lat, 6)] for p in seg.points],
            })
        return {
            "date": date or local_date(pts[-1]),
            "points": out_points,
            "stays": out_stays,
            "trips": out_trips,
        }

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

        开着的时候：隐蔽提示**照常生成、照常过审稿**，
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
            h = Hint(text=item.text, to_user=other,
                     from_user=item.user, note="人工放行")
            pool.add(h)
            try:
                ch.send(h)
            except Exception:
                pass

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
        # 一个端点都没有 —— **这不是启动错误**。
        #
        # 手机上就是这样：用户还没填自己的 API Key
        # （那是「我的 → 模型与 API」里填的，第一次打开必然是空的），
        # 但引擎得先把记忆、设置、卡片、调用链准备好，
        # 等他填了 Key 才能对话。
        #
        # 「还没配模型」是**正常使用过程中的一步**，不是「装错了」。
        # 拿它当启动错误，等于说「用户没填 Key 之前整个 App 不能打开」。
        #
        # **端点仍然不猜**：不读环境变量、不探测本地模型——
        # 那条规矩不动。只是把「没有端点」从启动时挪到调用时：
        # 真要调模型时，client 会抛 TargetError("没有可用的模型端点")。
        return None, None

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
        if not getattr(self, "cloud_private", False):
            return frozenset()
        return frozenset({PRIVATE})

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
             provider: str = "", model: str = "",
             mode: str | None = None,
             history: list[dict] | None = None,
             session_id: str | None = None,
             image_ids: list[str] | None = None,
             on_event=None,
             should_stop=None,
             trace_id: str = "") -> ChatReply:
        """一次陪伴对话。

        这一轮里模型会自己决定要不要查记忆（工具调用）、
        判断用户状态、决定什么值得记——一次模型调用完成，
        不是三次。所以实测延迟是 3–15 秒而不是 40–60 秒。

        image_ids：这一轮用户发来的图片（先 upload_image 存好，再把 id 传进来）。
            支持视觉的模型（实测 deepseek-flash 支持）会真的看见图；
            不支持的模型只会看到「她发过一张图」的记忆条目。
        """
        # 称呼是给路由看的，不是给模型看的——
        # 模型不该看到「@第三把椅子」这几个字。
        mention = self.mention_spec.detect(message)
        body = mention.text if mention.matched else message

        ctx = self.context(user=user, mode=mode)
        # trace_id：宿主没传就现生成一个。
        # 这样宿主**永远知道**自己的调用链 id——
        # 否则它得自己编一个再指望后端照着用。
        trace_id = str(trace_id or "").strip() or ("t_" + uuid.uuid4().hex[:16])
        t0 = time.perf_counter()
        # 会话 id 决定这一轮进哪个话题段（跨会话也接得上）。
        sid = session_id if session_id is not None else self.current_session()
        # 图：这一轮发来的图片，放进消息里让模型看见。
        parts = self._image_parts(image_ids, user)
        if parts:
            ctx = replace(ctx, image_parts=tuple(parts))
        # 这一轮用哪个模型。
        #
        # 界面上可以在输入框旁边选（开启的模型都列出来）。
        # 换模型 = 换远端端点，所以临时换一下，完了换回来。
        restore_remote = None
        if provider:
            try:
                target = self._remote_target_for(provider, model)
            except Exception:
                target = None
            if target is not None:
                restore_remote = self.client.remote
                self.client.remote = target
        try:
            reply = self.orchestrator.handle(body, ctx, history=history,
                                             session_id=sid,
                                             on_event=self._with_progress(on_event),
                                             should_stop=should_stop,
                                             trace_id=trace_id)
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
            # **分类**，别一律 internal。
            # 宿主（App）拿到 "provider" 才能告诉用户
            # 「还没配模型端点，去设置里填一下」——
            # 只给一句「这一轮出了点问题」，用户是无从下手。
            code, detail = classify_error(str(e))
            return ChatReply(
                text=self.client.degraded_reply(),
                degraded=True,
                error_code=code or "internal",
                error_detail=detail or "这一轮出了点问题",
                elapsed_ms=(time.perf_counter() - t0) * 1000,
            )
        finally:
            # 这一轮做完了：告诉宿主「收工了」，并把「正在做什么」清掉。
            # 流水保留——宿主可能还想回看这一轮做过哪些步骤。
            emit_progress(on_event, "done")
            self.progress_tracker.finish()
            # 换上去的远端端点换回来——下一轮按「当前生效的那家」走。
            if restore_remote is not None:
                self.client.remote = restore_remote
        # 这一轮写进**会话日志**（聊天记录就是它）。
        #
        # ## 为什么这里要写
        #
        # 会话日志（state/sessions/）本来只有读、没有写——
        # 所以「对话历史」这个接口永远返回空，界面上的聊天记录是残的。
        #
        # 记忆层的话题段（episodes）是**归纳**出来的「值得长期记住的事」，
        # 不是原始对话。用户要翻的是「我昨天跟他说了什么」，
        # 那是会话日志。
        try:
            self.log.append_turn(sid, body, reply.text,
                                 mode=getattr(ctx, "mode", "chat") or "chat")
        except Exception as exc:
            self._log("chat", {"error": f"写会话日志失败: {exc}"})
        elapsed = (time.perf_counter() - t0) * 1000
        mood = reply.mood
        pending = [
            PendingMemory(text=p.text, scope=p.scope,
                          fact_type=str(getattr(p, "fact_type", "")
                                        or getattr(p.fact, "type", "事件")
                                        or "事件"),
                          level=getattr(p, "level", None),
                          relay_text=str(getattr(p, "relay_text", "") or ""),
                          relay_kind=str(getattr(p, "relay_kind", "") or ""),
                          _pending=p)
            for p in reply.pending
        ]
        # 只登记「有内容」的待确认项——
        #     「只有提醒」的那些由提醒卡自己代表，
        #     登记进去会让旧宿主的 pending 列表出现空条目。
        self._register_pending([p for p in pending
                                if str(getattr(p, "text", "") or "").strip()])
        # 卡片：一条待确认的记忆 -> 一张记忆卡；
        # 顺带的那句「提醒对方」-> 一张提醒卡。
        cards = self._build_cards(pending, raw_text=body)
        self._register_cards(cards)
        return ChatReply(
            text=reply.text,
            addressed=mention.matched,
            mention_name=mention.name if mention.matched else "",
            state=mood.state if mood else "neutral",
            wants_continue=bool(mood.wants_continue) if mood else True,
            addressing_partner=bool(mood.addressing_partner) if mood else False,
            tools_used=list(reply.tools_used),
            wrote=[self._to_item(e) for e in reply.wrote],
            pending=[self._card_to_pending(c) for c in cards
                     if c.type == CARD_MEMORY],
            cards=cards,
            cited=self._cited_to_dicts(getattr(reply, "cited", []) or []),
            trace_id=trace_id,
            degraded=reply.degraded,
            guarded=reply.guarded, guard_reason=reply.guard_reason,
            error_code=reply.error_code, error_detail=reply.error_detail,
            cancelled=reply.cancelled,
            crisis=reply.crisis, crisis_kind=reply.crisis_kind,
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

    # ---------- 待确认卡片 ----------

    def _register_pending(self, items: list[PendingMemory]) -> None:
        """给卡片发 id 并登记。已回执过的可以清掉。"""
        for pm in items:
            if not pm.id:
                pm.id = uuid.uuid4().hex[:16]
            self._pending_cards[pm.id] = pm
            self._pending_order.append(pm.id)
        while len(self._pending_order) > _PENDING_LIMIT:
            old = self._pending_order.pop(0)
            self._pending_cards.pop(old, None)

    # ---------- 调用链 ----------

    def trace(self, trace_id: str) -> dict:
        """取一条调用链。

        宿主端渲染「完整调用链」用。
        没有就返回空字典——不是技术故障，是「这条没有记录」
        （引擎重启过、或者超过保留期）。
        """
        t = self.traces.get(trace_id) if self.traces else None
        if t is None:
            return {}
        out = t.to_dict()
        # 费用：按价格表算。没配价格的模型 priced=false，
        # 宿主显示「未配置价格」，而不是显示一个假的 $0.00。
        from ..llm.pricing import estimate_cost
        priced = True
        for r in out.get("rounds", []):
            u = r.get("usage") or {}
            cost, ok = estimate_cost(
                str(u.get("model", "") or ""),
                prompt_tokens=int(u.get("prompt_tokens", 0) or 0),
                completion_tokens=int(u.get("completion_tokens", 0) or 0),
                cache_hit_tokens=int(u.get("cache_hit_tokens", 0) or 0),
                pricing=self.pricing)
            u["cost_usd"] = cost
            priced = priced and ok
        total_cost = 0.0
        for r in out.get("rounds", []):
            total_cost += float((r.get("usage") or {}).get("cost_usd", 0.0) or 0.0)
        out.setdefault("totals", {})["cost_usd"] = round(total_cost, 8)
        out["totals"]["priced"] = priced
        return out

    # ---------- 卡片 ----------

    @staticmethod
    def _cited_to_dicts(hits: list) -> list[dict]:
        """检索命中的条目 -> 契约的 cited 形状。

        三种来源在 App 里呈现不同，所以带一个 kind：
            fact       事实层
            impression 印象层（模型归纳的软判断）
            episode    情景层（当时的原话）
        """
        out: list[dict] = []
        for h in hits or []:
            kind = "fact"
            if getattr(h, "is_impression", False):
                kind = "impression"
            elif getattr(h, "is_episode", False):
                kind = "episode"
            out.append({
                "text": str(getattr(h, "text", "") or ""),
                "file": str(getattr(h, "file", "") or ""),
                "line_start": int(getattr(h, "line_start", 0) or 0),
                "scope": str(getattr(h, "scope", "") or "shared"),
                "score": float(getattr(h, "score", 0.0) or 0.0),
                "confirmed": bool(getattr(h, "confirmed", False)),
                "kind": kind,
                "created_at": str(getattr(h, "created_at", "") or ""),
            })
        return out

    @staticmethod
    def _card_to_pending(card: Card) -> PendingMemory:
        """记忆卡 -> 兼容视图（老形状）。

        显式逐字段传，不用 **dict——
        契约里多一个字段、Python 类型少一个时，
        **dict 会直接 TypeError，而且是运行到那一轮才崩。
        """
        v = card_to_pending_view(card)
        return PendingMemory(
            id=str(v.get("id", "")),
            text=str(v.get("text", "")),
            detail=str(v.get("detail", "")),
            scope=str(v.get("scope", "")),
            fact_type=str(v.get("fact_type", "事件")),
            level=v.get("level"),
            relay_text=str(v.get("relay_text", "")),
            created_at=str(v.get("created_at", "")),
        )

    def _build_cards(self, pendings: list[Any], *,
                     raw_text: str = "") -> list[Card]:
        """待确认的提议 -> 卡片。

        一条待确认记忆 -> 一张**记忆卡**；
        它顺带产出的那句「提醒对方」-> 一张**提醒卡**。

        为什么提醒卡是独立的一张，而不是记忆卡上的一个字段：
            两者落的地方不一样。
              记忆卡 -> 落盘到记忆层（层由门禁裁决）
              提醒卡 -> 写本地转达账本 + 投递到对方提示池
            而且用户可能只想提醒不想记，或者只想记不想提醒——
            绑在一张卡上就没法分别确认了。
        """
        cards: list[Card] = []
        for p in pendings:
            text = str(getattr(p, "text", "") or "").strip()
            relay = str(getattr(p, "relay_text", "") or "").strip()
            # 有内容才出记忆卡——
            #     「只有提醒」的待确认项没有要记的事，
            #     出记忆卡会让用户以为「要记些什么」。
            if text:
                cards.append(memory_card(p, level=getattr(p, "level", None),
                                         id=str(getattr(p, "id", "") or "")))
            if relay:
                other = "B" if (self.user == "A") else "A"
                hc = hint_card(relay, basis="", to_user=other,
                               kind=str(getattr(p, "relay_kind", "") or ""))
                # 提醒卡要留原话：
                # 泄露率检测（太像原话就拒收）和审稿都要拿它对照。
                hc._payload["raw"] = raw_text
                cards.append(hc)
        return cards

    def _register_cards(self, cards: list[Card]) -> None:
        """登记卡片，并清掉回执过的。"""
        for c in cards:
            self._cards[c.id] = c
            self._card_order.append(c.id)
        while len(self._card_order) > _CARD_LIMIT:
            old = self._card_order.pop(0)
            self._cards.pop(old, None)
        self._save_cards()

    def _save_cards(self) -> None:
        """把剩下的卡写回盘。"""
        try:
            self._card_store.save(self.cards())
        except Exception:
            pass

    # ---------- 数据迁移 ----------

    def export_encrypted(self, *, passphrase: str,
                         sections: list[str] | None = None,
                         user: str | None = None,
                         mode: str | None = None,
                         everything: bool = False) -> dict:
        """导出一个**加密的**迁移包。

        口令是**用户自己定的**，服务器不知道它。
        所以服务器上只有密文，验证也完全在客户端做。

        sections=None -> 全导；给了就只导这几项
        （记忆要、观察数据不要，各选各的）。

        它在**这一层**（而不是记忆能力里）是因为它搬的不只是记忆：
        聊天、提示、观察数据、提示词、权限，一整套。
        """
        secs = list(sections or MIGRATION_SECTIONS)
        bundle = self.memory.export_all(user=user, mode=mode,
                                        everything=everything, sections=secs)
        return encrypt_bundle(bundle, passphrase, sections=secs)

    def import_encrypted(self, package: dict, *, passphrase: str,
                         sections: list[str] | None = None,
                         user: str | None = None) -> dict:
        """把迁移包解出来，落回本机。

        **口令错就抛 WrongPassphrase**——不解出半个东西，
        更不会写一半进记忆层。
        """
        secs = list(sections or package.get("sections")
                    or MIGRATION_SECTIONS)
        bundle = decrypt_bundle(package, passphrase)
        u = user or self.user
        out = restore_bundle(bundle, storage=self.storage, user=u,
                             sections=secs)
        # 提示词和权限要在**这一层**还原：
        #   它们不住在 storage 上（提示词在 states、权限在
        #   state/device_share.json），这里才知道怎么读写。
        if "persona" in secs:
            out["persona"] = self._restore_persona(bundle.get("persona"), u)
        if "permissions" in secs:
            out["permissions"] = self._restore_permissions(
                bundle.get("permissions"), u)
        return out

    def _restore_persona(self, persona: Any, user: str) -> int:
        """提示词还原：性格 key + 自定义措辞。

        自定义措辞**覆盖**预设性格——
        所以两个都要还原，不然用户在新设备上会变一个人。
        """
        if not isinstance(persona, dict):
            return 0
        try:
            st = self.states.load(user)
            st.persona = str(persona.get("persona", "") or "")
            st.persona_tone = str(persona.get("persona_tone", "") or "")
            self.states.save(user, st)
            return 1
        except Exception:
            return 0

    def _restore_permissions(self, permissions: Any, user: str) -> int:
        """权限还原：共享大开关 + 小权限。

        直接写整个 dict（不走 set_device_share）——
        那个方法会把 fields 重置成当前值，
        就把「小权限」这一档弄丢了。
        """
        if not isinstance(permissions, dict):
            return 0
        try:
            data = self._load_device_share()
            spec = dict(data.get(user) or {})
            spec["share"] = bool(permissions.get("share", False))
            fields = permissions.get("fields")
            if isinstance(fields, list):
                spec["fields"] = [str(x) for x in fields]
            data[user] = spec
            self._save_device_share(data)
            return 1
        except Exception:
            return 0

    def cards(self) -> list[Card]:
        """还没确认的卡片（按产生顺序）。"""
        return [self._cards[i] for i in self._card_order
                if i in self._cards]

    def execute_card(self, card_id: str, *,
                     action: str = ACTION_CONFIRM,
                     values: dict | None = None,
                     user: str | None = None,
                     mode: str | None = None) -> dict:
        """执行一张卡。

        action 取卡片自己的 action id（confirm / decline）。
        values 是用户改过的字段（只传改了的）。

        返回 {"type", "ok", ...}。
        """
        card = self._cards.get(card_id)
        if card is None:
            raise PendingNotFound(f"没有这张卡片: {card_id}")

        # 回执过的不再重复执行。
        if card_id not in self._card_order:
            raise PendingNotFound(f"这张卡片已经回执过了: {card_id}")

        if action != ACTION_CONFIRM:
            # decline：不执行，只把它从待确认表里去掉。
            self._cards.pop(card_id, None)
            if card_id in self._card_order:
                self._card_order.remove(card_id)
            self._save_cards()
            return {"type": card.type, "ok": True, "executed": False,
                    "action": action}

        vals = dict(values or {})
        if card.type == CARD_MEMORY:
            return self._execute_memory_card(card, vals, user=user, mode=mode)
        if card.type == CARD_HINT:
            return self._execute_hint_card(card, vals, user=user)
        raise PluginError(f"未知的卡片类型: {card.type}")

    def _execute_memory_card(self, card: Card, values: dict, *,
                             user: str | None = None,
                             mode: str | None = None) -> dict:
        """记忆卡：落盘。层由门禁裁决，不由调用方指定。"""
        ctx = self.context(user=user, mode=mode)
        written = self.orchestrator.apply_pending(
            [card._payload], ctx, confirmed=True,
            level=values.get("level"),
            text=values.get("text"),
            fact_type=values.get("fact_type"))
        out = [self._to_item(e) for e in written]
        self._cards.pop(card.id, None)
        if card.id in self._card_order:
            self._card_order.remove(card.id)
        self._save_cards()
        return {"type": card.type, "ok": True, "executed": bool(written),
                "written": out}

    def _execute_hint_card(self, card: Card, values: dict, *,
                           user: str | None = None) -> dict:
        """提醒卡：**两件事**。

            1) 写自己这边的转达账本（我传达了哪些提醒，我自己看得到）
            2) 投递到对方那边的提示池（对方那边收，对方本人不知道）

        之前只有第 1 件事，而且投递那一环根本没实现——
        Carry.state 一直停在 PENDING，没人改成 DELIVERED。
        """
        f = card.field("text")
        text = str(values.get("text") or (f.value if f else "") or "").strip()
        if not text:
            return {"type": card.type, "ok": False, "executed": False,
                    "reason": "提醒内容是空的"}

        payload = card._payload if isinstance(card._payload, dict) else {}
        raw = str(payload.get("raw", "") or "")
        to_user = str(payload.get("to_user", "") or
                      ("B" if (user or self.user) == "A" else "A"))

        # ---- 1) 自己这边的账本（审稿 + 泄露率检测 + 记账）----
        rec = self.carry.request(raw, user=user or self.user, relay=text)
        if not rec.ok:
            return {"type": card.type, "ok": False, "executed": False,
                    "reason": rec.reason or "这句话送不出去"}

        # ---- 2) 投递到对方那边的提示池 ----
        delivered = self._deliver_hint(text, to_user=to_user)

        # ---- 3) 投递成功 -> 账本标记已送达 ----
        if delivered:
            try:
                self.storage.carries.update(
                    rec.id, state=DELIVERED,
                    delivered_at=self.clock.now().isoformat())
            except Exception:
                pass

        self._cards.pop(card.id, None)
        if card.id in self._card_order:
            self._card_order.remove(card.id)
        self._save_cards()
        return {"type": card.type, "ok": True, "executed": True,
                "carry_id": rec.id, "delivered": delivered,
                "text": text}

    def _deliver_hint(self, text: str, *, to_user: str) -> bool:
        """把一句提醒投到对方的提示池。

        走的是**本地目录通道**（hint_channel/，靠同步盘跨设备）。
        「只投递不存储」的服务形态是另一条路（一期不做）。
        """
        pool = getattr(self.storage, "hints", None)
        ch = getattr(self.storage, "hint_channel", None)
        if pool is None or ch is None:
            return False
        h = Hint(text=text, to_user=to_user, from_user=self.user,
                 note="用户确认传递")
        try:
            pool.add(h)
        except Exception:
            return False
        try:
            ch.send(h)
        except Exception:
            # 投递口坏了不等于没写进池子——
            # 池子是本地的，对方的 App 照样能拉到。
            pass
        return True

    def pending_cards(self) -> list[PendingMemory]:
        """还没回执的日记卡片（按产生顺序）。

        宿主重连后用它把卡片找回来——
        否则 App 被系统杀掉再打开，用户就看不到那些待确认的记忆了。
        """
        return [self._pending_cards[i] for i in self._pending_order
                if i in self._pending_cards]

    def confirm(self, pending=None, *, pending_id: str = "",
                confirmed: bool = True,
                level: str | None = None,
                text: str | None = None,
                fact_type: str | None = None,
                user: str | None = None,
                mode: str | None = None) -> list[MemoryItem]:
        """确认（或拒绝）待写入的记忆。

        参数：
            pending     卡片列表（老用法，直接把 PendingMemory 传回来）。
            pending_id  卡片 id（新用法，跨进程时用这个）。
                        两个都不给会报错。
            confirmed  用户点了头。
            level      用户选的级别："private" = 隐私、"shared" = 公开，
                        None = 用卡片上的提议。
            text       用户改写后的事件（None = 不改）。
            fact_type  用户改过的类型（None = 不改）。

        **写到哪一层由门禁裁决，不由调用方说了算**——
        调用方只能「选层」，不能「指定层」：
        调解形态下共享层要双方都确认过，那条护栏在本层里。
        """
        if pending is None:
            if not pending_id:
                raise ValueError("confirm 需要 pending 列表或 pending_id")
            # 优先走卡片执行器——
            # 记忆卡的 id 就是 PendingMemory 的 id，两边同一个。
            card_obj = self._cards.get(pending_id)
            if card_obj is not None:
                values = {}
                if text is not None:
                    values["text"] = text
                if level is not None:
                    values["level"] = level
                if fact_type is not None:
                    values["fact_type"] = fact_type
                res = self.execute_card(
                    pending_id,
                    action=ACTION_CONFIRM if confirmed else ACTION_DECLINE,
                    values=values, user=user, mode=mode)
                return res.get("written", [])
            card = self._pending_cards.get(pending_id)
            if card is None:
                # 不是技术故障，是对话状态：
                # 这张卡片已经回执过，或引擎重启后没了。
                raise PendingNotFound(
                    f"没有这张待确认卡片: {pending_id}")
            pending = [card]
        elif pending_id:
            # 两种都给了：以 id 为准，顺手把 id 补到对象上。
            card = self._pending_cards.get(pending_id)
            if card is None:
                raise PendingNotFound(
                    f"没有这张待确认卡片: {pending_id}")
            pending = [card]

        ctx = self.context(user=user, mode=mode)
        out: list[MemoryItem] = []
        for p in pending:
            if getattr(p, "_pending", None) is None:
                continue
            written = self.orchestrator.apply_pending(
                [p._pending], ctx, confirmed=confirmed,
                level=level, text=text, fact_type=fact_type)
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
                rec = self.carry.request(raw, user=user or self.user,
                                         relay=relay)
                # 「传递」是两件事：本地账本 + 投递到对方提示池。
                # 之前只做了第一件，投递那一环根本没实现。
                if rec.ok:
                    other = "B" if (user or self.user) == "A" else "A"
                    if self._deliver_hint(relay, to_user=other):
                        try:
                            self.storage.carries.update(
                                rec.id, state=DELIVERED,
                                delivered_at=self.clock.now().isoformat())
                        except Exception:
                            pass
            # 回执过了就不该再出现在待确认列表里。
            pid = getattr(p, "id", "")
            if pid:
                self._pending_cards.pop(pid, None)
                if pid in self._pending_order:
                    self._pending_order.remove(pid)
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

    def forget_memory(self, content_hash: str,
                      scope: str | None = None) -> str | None:
        """删掉一条记忆（按内容哈希）。

        返回**被删掉的那一层**（shared / private）；没找到返回 None。
        返回层而不是布尔值，是因为宿主需要告诉用户「删的是哪一层」——
        私密层与共享层的意义完全不同。
        """
        return self.memory.forget(content_hash, scope)

    @property
    def mediation(self) -> "MediationAPI":
        if self._mediation_api is None:
            self._mediation_api = MediationAPI(self)
        return self._mediation_api

    @property
    def carry(self) -> "CarryAPI":
        if self._carry_api is None:
            self._carry_api = CarryAPI(self)
        return self._carry_api

    # ---------- 生命周期 ----------

    def sync(self) -> dict:
        """把派生状态与真相源对齐（重建向量索引）。"""
        return self.storage.sync()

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

    def _write(self, scope: str, text: str, fact_type: str,
               *, user: str | None = None) -> MemoryItem:
        """写一条记忆。

        owner（这条是谁的）在这里补上：
            私密层只有一个（private），scope 里没有身份信息，
            「这条是谁的」只能由**当前身份**决定。
        """
        entry = self.storage.append(scope, fact_type, text,
                                    owner=user or self.user)
        return self._to_item(entry)


# ---------------- 能力：记忆 ----------------

    # ---------- 模型端点（用户在 App 里填的） ----------

    def _model_config_path(self) -> Path | None:
        """端点配置文件的位置。**里面没有 Key。**"""
        state_dir = getattr(self.storage, "state_dir", None)
        if not state_dir:
            return None
        return Path(state_dir) / "model.json"

    def model_endpoint_status(self) -> dict:
        """当前模型端点的状态。**永远不返回 Key。**

        ## 为什么要有这个

        开源项目不替用户付模型钱——用户得填自己的 Key。
        而手机上**没有别的地方可填**：
          - 开发机：环境变量 / .env / DPAPI 保管库
          - Android：**什么都没有**

        于是「用户填 Key」这件事在手机上根本没法做，
        App 装上去也只能看不能用。

        ## 存两样，分开放

          - Key  -> 保管库（Windows: DPAPI 加密；Android: App 私有目录）
          - 端点 -> state/model.json（base_url / model，**不含 Key**）

        分开放的理由：端点不是秘密（就是模型服务商的地址），
        可以随时显示；Key 是秘密，只进保管库。

        ## 当场生效

        填完**不用重启 App**——直接换掉 client 的远端端点。
        用户点完「存入」就期待能用，等重启太扫兴。
        """
        from ..infra.keyring import load_key
        root = getattr(self.storage, "root", None)
        data: dict = {}
        cfg_path = self._model_config_path()
        if cfg_path is not None and cfg_path.exists():
            try:
                loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data = loaded
            except Exception:
                data = {}
        key = ""
        if root is not None:
            try:
                key = load_key(Path(root), "remote") or ""
            except Exception:
                key = ""
        remote = getattr(self.client, "remote", None)
        return {
            # 配好了 = 有端点 **且** 有 Key。两个都要。
            "configured": bool(data.get("base_url")) and bool(key),
            "base_url": str(data.get("base_url", "")),
            "model": str(data.get("model", "")),
            "has_key": bool(key),
            # 当前实际在用的（可能来自配置文件，也可能来自环境变量）。
            "active_base_url": str(getattr(remote, "base_url", "") or ""),
            "active_model": str(getattr(remote, "model", "") or ""),
        }

    # ---------- 供应商（模型 / 地图） ----------

    def providers_view(self) -> dict:
        """供应商清单。**永远不含 Key**（只有 has_key）。"""
        return self.registry.view()

    def save_providers(self, kind: str, providers: list,
                       active: str = "") -> dict:
        """存供应商清单。kind: "model" / "map"。"""
        if kind == "model":
            return self.registry.save_model(providers, active)
        if kind == "map":
            return self.registry.save_map(providers, active)
        raise ValueError(f"不认识的供应商类型：{kind}")

    def set_provider_key(self, kind: str, provider_id: str, slot: str,
                         value: str) -> dict:
        """存一把 Key。Key 进保管库，配置文件里只留「有」。"""
        return self.registry.set_key(kind, provider_id, slot, value)

    def delete_provider_key(self, kind: str, provider_id: str,
                            slot: str = "") -> dict:
        """删一把 Key。"""
        return self.registry.delete_key(kind, provider_id, slot)

    def activate_provider(self, kind: str, provider_id: str) -> dict:
        """把某家设为当前生效的。

        模型侧**当场生效**——用户点完就该能用，不该等重启。
        """
        if kind != "model":
            self.registry.activate(kind, provider_id)
            return self.registry.view()
        view = self.registry.view()["model"]
        item = next((p for p in view["providers"] if p["id"] == provider_id), None)
        if item is None:
            raise ValueError(f"没有这个供应商：{provider_id}")
        models = [m["id"] for m in item["models"] if m.get("enabled")]
        if not models:
            raise ValueError("这个供应商还没选模型")
        key = self.registry.key_for("model", provider_id)
        if not key:
            raise ValueError("这个供应商还没填 API Key")
        base = (item["base_url"] or "").strip().rstrip("/")
        if not base:
            raise ValueError("这个供应商还没填服务地址")
        from ..llm.providers.base import OpenAICompatibleTarget
        self.client.remote = OpenAICompatibleTarget(
            base, models[0], key, span_log=self.client.span_log)
        self.registry.activate("model", provider_id)
        # 旧的单端点配置也要跟着更新——不然「模型端点」那个老接口
        # 报的还是上一家的地址，用户会以为没生效。
        try:
            self._sync_legacy_model_config(base, models[0], key)
        except Exception:
            pass
        return self.registry.view()

    def map_keys(self) -> dict:
        """给本机 App 用的地图 key（见 registry.map_keys 的说明）。"""
        return self.registry.map_keys()

    # ---------- 这一轮用哪个模型 ----------

    def _remote_target_for(self, provider_id: str, model: str = ""):
        """按供应商 id 造一个远端端点（拿不到就返回 None）。

        界面上可以在输入框旁边选模型——开启的模型都列出来。
        换模型 = 换远端端点，所以这里造一个给这一轮用。
        """
        try:
            view = self.registry.view().get("model", {})
            item = next((p for p in view.get("providers", [])
                         if str(p.get("id")) == provider_id), None)
            if item is None:
                return None
            key = self.registry.key_for("model", provider_id)
            base = str(item.get("base_url") or "").strip().rstrip("/")
            if not key or not base:
                return None
            names = [str(m.get("id")) for m in item.get("models", [])
                     if m.get("enabled")]
            name = model if model in names else (names[0] if names else "")
            if not name:
                return None
            from ..llm.providers.base import OpenAICompatibleTarget
            return OpenAICompatibleTarget(
                base, name, key, span_log=self.client.span_log)
        except Exception:
            return None

    # ---------- 对话历史 ----------

    def history_reply(self, *, session_id: str = "", limit: int = 0,
                      query: str = "", mode: str = "") -> dict:
        """对话历史（一直保留的那一份）。

        ## 为什么单独开一条

        记忆层给的是**话题段**（值得长期记住的事），
        而「我昨天跟他说了什么」这种**原始对话**在会话日志里
        （`state/sessions/`）。界面上要显示的是后者——
        聊天记录就该一直在。

        ## 搜索

        `query` 给了就在历史里搜（界面上的「搜索聊天记录」）。

        ## mode

        给了就**只给那个 mode 的记录**——
        私密倾诉的内容不会因为切到普通对话就冒出来。
        """
        sid = session_id or self.current_session()
        recs = self.history(session_id=sid, mode=mode or None)
        q = (query or "").strip()
        if q:
            recs = [r for r in recs if q in str(r.get("text", ""))]
        if limit and limit > 0:
            recs = recs[-limit:]
        return {"session_id": sid, "items": recs}

    def sessions_reply(self) -> dict:
        """会话列表（微信那样，一段一段的）。"""
        return {"items": self.list_sessions()}

    def provider_key_reveal(self, kind: str, provider_id: str,
                            slot: str = "") -> dict:
        """把一把 Key **取回来**。

        ## 为什么现在才开这个口

        之前是「存进去就拿不出来」——用户填错了只能删了重填。
        现在界面上要能**看着它对不对**（一个「显示」开关，
        默认藏起来、显示星号），所以得给一条回显的口子。

        ## 风险

        这条口子是**本机**的：回环地址 + 每次启动重新生成的令牌。
        能调它的人本来就能读这台机器上 App 的私有目录。
        """
        value = self.registry.key_for(kind, provider_id, slot)
        return {"kind": kind, "id": provider_id, "slot": slot, "value": value}

    # ---------- 启动时恢复模型端点 ----------

    def _restore_model_target(self) -> None:
        """把当前生效的模型供应商接成远端端点。

        ## 为什么必须有这一步

        用户在设置页配好模型、点「用这家」，是**当场生效**的
        （`activate_provider` 里直接换了 `client.remote`）。
        但 App 一重启，client 是按 **config.toml + 环境变量**重新装配的
        （`app.py` 的 `_build_remote`）——那两样在手机上永远是空的。

        结果就是：**配好了能聊，重启就不能聊了**，
        报的还是「还没配模型端点」——用户明明配过了。

        ## 从哪儿恢复

        1. **供应商注册表**（新的真相源）：当前生效的那家 +
           它的地址 + 保管库里的 Key；
        2. 老的单端点配置（`state/model.json` + 保管库里的 remote）——
           老接口 `/v1/model-config` 写的就是它。

        ## 恢复不了怎么办

        当成「没配」——不因为这个把 App 启不起来。
        用户可以在设置页重新选一次「用这家」。
        """
        if getattr(self.client, "remote", None) is not None:
            return
        base = model = key = ""
        try:
            view = self.registry.view().get("model", {})
            active = str(view.get("active") or "")
            item = next((p for p in view.get("providers", [])
                         if str(p.get("id")) == active), None)
            if item is not None:
                models = [str(m.get("id")) for m in item.get("models", [])
                          if m.get("enabled")]
                base = str(item.get("base_url") or "").strip().rstrip("/")
                model = models[0] if models else ""
                key = self.registry.key_for("model", active)
        except Exception:
            base = model = key = ""
        if not (base and model and key):
            # 注册表里没有 -> 试老的单端点配置。
            try:
                cfg_path = self._model_config_path()
                if cfg_path is not None and cfg_path.exists():
                    data = json.loads(cfg_path.read_text(encoding="utf-8"))
                    base = str(data.get("base_url") or "").strip().rstrip("/")
                    model = str(data.get("model") or "").strip()
                root = getattr(self.storage, "root", None)
                if root is not None and not key:
                    from ..infra.keyring import load_key
                    key = load_key(Path(root), "remote") or ""
            except Exception:
                return
        if not (base and model and key):
            return
        try:
            from ..llm.providers.base import OpenAICompatibleTarget
            self.client.remote = OpenAICompatibleTarget(
                base, model, key, span_log=self.client.span_log)
        except Exception:
            return
    def fetch_provider_models(self, provider_id: str) -> dict:
        """问供应商要模型清单。"""
        return self.registry.fetch_models(provider_id)

    def test_provider(self, kind: str, provider_id: str,
                      slot: str = "") -> dict:
        """试一下这家能不能用。"""
        if kind == "model":
            return self.registry.test_model(provider_id)
        if kind == "map":
            return self.registry.test_map(provider_id, slot or "web")
        raise ValueError(f"不认识的供应商类型：{kind}")

    def _sync_legacy_model_config(self, base_url: str, model: str,
                                  api_key: str) -> None:
        """把当前生效的供应商同步到老的单端点配置。

        为什么要有这一步：老接口（/v1/model-config）还在用，
        它读的是 state/model.json + 保管库里的 "remote"。
        不同步的话，两个接口会显示不一样的当前模型。
        """
        cfg_path = self._model_config_path()
        if cfg_path is None:
            return
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(
            json.dumps({"base_url": base_url, "model": model},
                       ensure_ascii=False, indent=2),
            encoding="utf-8")
        root = getattr(self.storage, "root", None)
        if root is not None:
            from ..infra.keyring import store_key
            store_key(Path(root), "remote", api_key, quiet=True)

    def set_model_endpoint(self, *, base_url: str, model: str,
                           api_key: str) -> dict:
        """设模型端点（用户在 App 里填自己的 Key）。填完当场生效。"""
        from ..infra.keyring import store_key
        from ..llm.providers.base import OpenAICompatibleTarget

        base_url = (base_url or "").strip().rstrip("/")
        model = (model or "").strip()
        api_key = (api_key or "").strip()
        if not base_url:
            raise ValueError("模型服务地址不能为空")
        if not model:
            raise ValueError("模型名不能为空")
        if not api_key:
            raise ValueError("API Key 不能为空")
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("模型服务地址得是 http:// 或 https://")

        root = getattr(self.storage, "root", None)
        if root is None:
            raise RuntimeError("这台设备没有可写的存储，存不了 Key")

        # 1. Key 进保管库（Windows DPAPI / Android App 私有目录）
        store_key(Path(root), "remote", api_key, quiet=True)

        # 2. 端点进 state/model.json（**不含 Key**）
        cfg_path = self._model_config_path()
        if cfg_path is None:
            raise RuntimeError("这台设备没有可写的存储，存不了端点")
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(
            json.dumps({"base_url": base_url, "model": model},
                       ensure_ascii=False, indent=2),
            encoding="utf-8")

        # 3. 当场换掉远端端点——用户填完就能用
        self.client.remote = OpenAICompatibleTarget(
            base_url, model, api_key, span_log=self.client.span_log)
        return self.model_endpoint_status()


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
              fact_type: str = "事件",
              user: str | None = None) -> MemoryItem:
        """显式写进某一层。

        这是「宿主代码已经替用户做完了决定」的路径——
        比如宿主自己拿到了双方确认的结果。层在这里是显式给定的，
        不是模型建议的。
        """
        if scope not in ("shared", "private"):
            raise ValueError(f"未知层: {scope!r}（可用：shared / private）")
        return self._chair._write(scope, text, fact_type, user=user)

    def search(self, query: str, *, user: str | None = None,
               mode: str | None = None,
               top_k: int | None = None,
               layers: tuple[str, ...] = ("L1",)) -> list[MemoryItem]:
        """检索。只会返回当前形态允许读取的层。

        layers 决定查哪一层记忆：
            ("L1",)        事实——「我们之前说过什么」（默认）
            ("L1", "L2")   事实 + 印象——「他是个什么样的人」
            ("L3",)        情景原话——「上次那次我们聊了什么」
        默认只查 L1：层该由**问法**决定，不是所有调用方都该拿到全部。
        """
        ctx = self._chair.context(user=user, mode=mode)
        return list(self._chair.storage.search(query, ctx, top_k=top_k,
                                              layers=layers))

    def list(self, *, user: str | None = None,
             mode: str | None = None) -> list[MemoryItem]:
        """列出当前形态可见的全部记忆。"""
        ctx = self._chair.context(user=user, mode=mode)
        out: list[MemoryItem] = []
        for scope in sorted(ctx.allowed_scopes):
            # 私密层只有一个 -> 隔离靠**行级归属**：
            #     只列「这条是谁的」等于当前身份的条目。
            owner = ctx.user if scope == PRIVATE else None
            out.extend(self._chair.storage.list_scope_items(scope, owner=owner))
        return out

    def shared(self) -> list[MemoryItem]:
        """共享层的全部记忆（双方都知道的那些）。"""
        return list(self._chair.storage.list_scope_items("shared"))

    # ---------- 日记 ----------

    def diary(self, *, user: str | None = None,
              mode: str | None = None, limit: int = 50) -> list[MemoryItem]:
        """日记：**用户确认过**的那部分记忆。

        为什么它不是新的存储层（这是整件事的关键）：
            日记 = 记忆层里带 confirmed 标记的那些条目。
            **同一个 MD、同一个索引、同一次检索**——
            所以 AI 回答的时候不需要「先查日记、再查记忆」，
            不会多出一个检索步骤，
            也就不会出现「日记里没有、全量再查一遍」的那种慢。

            日记只是**给人看的那一面**：
            按时间排、能改、能删、能导出。
            它是「写」的入口（用户在这里点头或纠正），
            也是「读」的视图（用户在这里翻自己的记录）。

        返回按时间倒序的条目。
        """
        ctx = self._chair.context(user=user, mode=mode)
        out: list[MemoryItem] = []
        for scope in sorted(ctx.allowed_scopes):
            owner = ctx.user if scope == PRIVATE else None
            for it in self._chair.storage.list_scope_items(scope, owner=owner):
                if getattr(it, "confirmed", False):
                    out.append(it)
        out.sort(key=lambda i: (str(getattr(i, "created_at", "") or ""),
                                str(getattr(i, "content_hash", "") or "")),
                 reverse=True)
        return out[:limit] if limit and limit > 0 else out

    def forget_entry(self, scope: str, content_hash: str) -> bool:
        """删掉一条日记条目（按内容哈希）。"""
        return bool(self._chair.storage.remove(scope, content_hash))


    def edit_entry(self, scope: str, content_hash: str,
                   text: str, *, fact_type: str = "") -> bool:
        """改写一条日记条目。

        怎么改：先删旧的，再写新的。
        为什么不做「原地改」：
            MD 是真相源，条目在文件里；
            原地改要重写整个文件、还要让索引跟着动，
            而「删了重写」走的是同一条已经跑通的写入路径。
            代价是**创建时间会变**——
            所以这里保留原来的创建时间写回去。
        """
        storage = self._chair.storage
        items = storage.list_scope_items(scope)
        old = None
        for it in items:
            if str(getattr(it, "content_hash", "")) == str(content_hash):
                old = it
                break
        if old is None:
            return False
        body = str(text or "").strip()
        if not body:
            return False
        if not storage.remove(scope, content_hash):
            return False
        kind = str(fact_type or getattr(old, "fact_type", "") or "事件")
        # owner 沿用原条目——改写不该把「这条是谁的」弄丢。
        owner = getattr(old, "owner", None) or self._chair.user
        storage.append(scope, kind, body, owner=owner, confirmed=True)
        return True

    # ---------- 前端要的三件事 ----------

    def list_for_display(self, *, user: str | None = None,
                         mode: str | None = None, limit: int = 50,
                         offset: int = 0, kinds=None, query: str | None = None,
                         since: str | None = None, until: str | None = None,
                         scopes=None) -> dict:
        """**前端要的列表视图**：结构化 JSON，带过滤与分页。

        为什么不让前端直接读 MD 文件：
            文件布局是引擎的实现细节（层、文件、行号），
            换个存储实现前端就得重写一遍。
            而 MD 的内容（原文）一个字都不会变——
            这一层只做形状转换与筛选。
        """
        items = self.list(user=user, mode=mode)
        return display_view(items, limit=limit, offset=offset, kinds=kinds,
                            query=query, since=since, until=until,
                            scopes=scopes)

    def export_all(self, *, user: str | None = None,
                   mode: str | None = None,
                   everything: bool = False,
                   sections: list[str] | None = None) -> dict:
        """导出包：一切可读的东西，按层分好。

        everything=False -> 只导当前用户可见的那些；
        everything=True  -> 连对方的层一起导（**要用户明确要求**）。

        sections=None -> 全导；给了就**只导这几项**——
            迁移可以整体搬，也可以分项搬（记忆要、观察数据不要）。

        导出的每一条都是**原文**——用户拿到的应该是
        「AI 记得我什么」这句话本身，而不是向量或行号。
        """
        secs = set(sections or MIGRATION_SECTIONS)
        chair = self._chair
        u = user or chair.user
        items = self.list(user=user, mode=mode) if "memories" in secs else []
        scopes = None
        if everything:
            scopes = {"shared", "private"}
        episodes = []
        if "episodes" in secs:
            try:
                for s in (scopes or {"private", "shared"}):
                    episodes.extend(chair.storage.episodes.list_episodes(s))
            except Exception:
                episodes = []
        hints = []
        if "hints" in secs:
            try:
                if chair.hints is not None:
                    # 提示按**收件方**分目录（memories/hints/<收件方>/）。
                    # 与我有关的都在里面：要么是我发的，要么是发给我的。
                    for peer in ("A", "B"):
                        for h in chair.hints.list(peer):
                            if h.from_user == u or h.to_user == u:
                                hints.append(h)
            except Exception:
                hints = []
        sessions = []
        try:
            sessions = list(chair.sessions.list_ids())
        except Exception:
            sessions = []
        observations: list[dict] = []
        if "observations" in secs:
            try:
                obs = getattr(self.storage, "observations", None)
                if obs is not None:
                    for day in obs.days(u, limit=400):
                        observations.append(day.to_json())
            except Exception:
                observations = []
        persona: dict = {}
        if "persona" in secs:
            try:
                st = self.states.load(u)
                persona = {"persona": str(getattr(st, "persona", "") or ""),
                           "persona_tone": str(getattr(st, "persona_tone", "") or "")}
            except Exception:
                persona = {}
        permissions: dict = {}
        if "permissions" in secs:
            try:
                permissions = dict(self._load_device_share().get(u) or {})
            except Exception:
                permissions = {}
        return export_bundle(items, scopes=scopes, episodes=episodes,
                             hints=hints, sessions=sessions,
                             observations=observations,
                             persona=persona, permissions=permissions,
                             extra={"user": u,
                                    "exported_at": chair.clock.now().isoformat()
                                    if hasattr(chair.clock, "now") else ""})

    def wipe(self, *, user: str | None = None,
             everything: bool = False) -> dict:
        """彻底删除。

        删的：记忆层（MD + 索引分片）、话题段、提示、会话日志。
        不删的：日志（运行痕迹，有保留期；而且日志里本来就不该有记忆原文）。

        everything=False -> 只删这个用户自己的私密层 + 他的话题段与提示；
        everything=True  -> 连共享层与对方的层一起删。

        返回删掉了多少——用户要一个交代。
        """
        chair = self._chair
        u = user or chair.user
        storage = chair.storage
        targets = ["shared", "private"] if everything else ["private"]
        report = {"user": u, "everything": bool(everything), "scopes": []}
        for scope in targets:
            r = wipe_scope(storage.store, storage.index, scope,
                           episodes=storage.episodes,
                           hints=chair.hints)
            report["scopes"].append(r)
        # 会话日志：按身份清。
        try:
            log = chair.log
            if log is not None and getattr(log, "dir", None) is not None:
                n = 0
                for f in Path(log.dir).glob("%s__*.jsonl" % u):
                    try:
                        f.unlink()
                        n += 1
                    except OSError:
                        pass
                report["session_files"] = n
        except Exception:
            report["session_files"] = 0
        return report

    def forget(self, content_hash: str, scope: str | None = None) -> str | None:
        """按内容哈希删除一条记忆。

        返回**被删掉的那一层**（shared / private）；没找到返回 None。
        返回层而不是布尔值，是因为宿主需要告诉用户「删的是哪一层」——
        私密层与共享层的意义完全不同。
        """
        scopes = [scope] if scope else ["shared", "private"]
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
        """待送达给某人的转达。"""
        return self._chair.storage.carries.list(recipient=recipient, state=PENDING)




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
