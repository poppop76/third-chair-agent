# -*- coding: utf-8 -*-
"""记忆工具：让模型自己决定查什么。

旧版做法：
    每轮对话前，先用用户这句话去检索一次记忆，把召回的片段拼进提示词。
    这是「先检索后生成」——不管这句 话需不需要记忆，都先查一遍。

现在做法：
    把检索做成工具，由模型在需要时调用。
    「我下周有什么安排」这类问题，模型会主动去查；
    「今天做了红烧肉」这种不需要记忆的寒暄，模型不会查。

为什么这不只是省一次检索：
    1. 检索词可以迭代。第一轮用原句查不准，模型看到结果后可以换个词再查——
       这是「先检索后生成」做不到的。
    2. 一次可以查多个角度（实测 MiniMax 会并行发多个 search_memory）。
    3. 召回质量提升。预先塞进去的片段模型可能无视，
       而模型主动查出来的结果，它知道「这是我特意去查的」。
    4. 少一次检索 = 少一次延迟。实测一次检索 30–80 ms，
       而远端模型一次往返 3–7 秒——检索不是瓶颈，但也不是白花的。

边界（不可协商）：
    工具的实现**只读 ctx.allowed_scopes 里的层**。
    模型能决定查什么，不能决定能查什么。
    私密层在陪伴模式下对方永远查不到，因为那个目录根本不会被打开。
"""

from __future__ import annotations

from typing import Any

from ..core.protocol import Context
from .loop import STATUS_PREFIX, ToolSpec


def _is_impression(h) -> bool:
    """这条命中是不是一条印象。

    两种来源都要认：
        - Hit（编排层直接用检索器时）
        - MemoryItem（宿主把存储当检索器用时，标记放在 metadata 里）

    为什么两种都要认：工具层拿到的「检索器」可以是宿主给的任何东西，
    假定形状固定，宿主换个实现就会 AttributeError——
    而 AttributeError 发生在**工具执行里**，会被 except 吞掉，
    于是又变成「工具悄悄失效」的那一类故障。
    """
    if getattr(h, "is_impression", False):
        return True
    meta = getattr(h, "metadata", None) or {}
    return bool(meta.get("is_impression"))


def _confidence(h) -> float:
    v = getattr(h, "confidence", None)
    if v is None:
        meta = getattr(h, "metadata", None) or {}
        v = meta.get("confidence", 0.0)
    try:
        return float(v or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _stamp(h) -> str:
    """给一条记忆打上时间与频次标签。

    为什么必须有（v4.7）：
        实测：同一条内容隔 10 天说了 3 次，召回 3 条 score 完全相同、
        没有日期没有次数。模型拿到的是三行一模一样的话，
        既说不出「你上周也说过」，也看不出「周一累 → 周五好了」的变化。

        带上日期与次数之后，模型能说出的东西完全不一样：
        「你 3 月 1 号、11 号都提过这事」——
        这句才像人话，也是**记忆真正起作用**的样子。
    """
    bits = []
    d = str(getattr(h, "created_at", "") or "")[:10]
    if d:
        bits.append(d)
    mentions = int(getattr(h, "mentions", 1) or 1)
    if mentions > 1:
        bits.append(f"提过{mentions}次")
    if getattr(h, "is_neighbor", False):
        bits.append("邻近")
    return (" · " + " · ".join(bits)) if bits else ""

def _may_leave(scope: str, ctx) -> bool:
    """这一层的内容**能不能进这一轮的上下文**。

    规则：
        - 共享层：双方都知道的事，**总是可以**；
        - 私密层：**产品开关**（ctx.release）说行才可取。

    开关是什么：
        「AI 能不能用你私下说过的事来回应你」。
        关掉它 = AI 只能用共享层的记忆；打开 = 它也能翻出你私下说过的事。
        它是**产品选择**，不是安全开关——
        安全由 allowed_scopes 挡：对方那层永远进不来。

    为什么放在工具层而不是发出去之后拦：
        检索结果是通过**工具消息**回灌进上下文的，
        事后拦不住已经拼进 messages 的内容。
        **决策权必须在检索之前**——不放行的内容，
        根本就不要进检索结果。
    """
    if scope == "shared":
        return True
    release = getattr(ctx, "release", frozenset()) if ctx is not None else frozenset()
    return scope in release


def _filter_out(hits, ctx):
    """按授权过滤召回结果，并**记账**真正放进去的层。"""
    kept = []
    for h in hits:
        scope = getattr(h, "scope", "")
        if not _may_leave(scope, ctx):
            continue
        kept.append(h)
        if ctx is not None and hasattr(ctx, "injection"):
            ctx.injection.note(scope, 1)
    return kept



# ---------- 设备观察：触发闸与软描述 ----------

# 这句话**有没有指向行程 / 位置**。
#
# 为什么要在代码里把关，而不是在提示词里写「别乱用」：
#     提示词是建议，代码是保证。实测里模型在情绪场景
#     会顺手把对方的行程拉出来接情绪——那正是监视感的来源。
#     所以：**没指向行程，就不给观测数据**，模型想用也用不上。
#
# 为什么这不算「用词表做删选」：
#     它判的是**这一轮该不该调用这个工具**，
#     不是拿它去筛回复里的话。
_TRIP_INTENT = (
    "行程", "位置", "在哪", "到哪", "哪儿", "哪里", "到了", "到家", "到家了",
    "出发", "开车", "路上", "路上吗", "堵", "堵车", "热车", "走了多少",
    "开了多少", "跑了多少", "公里", "停在", "接我", "来接", "在忙吗",
    "到了吗", "出发了吗", "到哪了", "到了没", "回来了", "上车", "下车",
)


def _user_turn_text(ctx) -> str:
    """这一轮用户说的话（用来判触发条件）。

    取不到就当**没指向行程**——宁可不给观测，也不要在情绪场景里
    硬接一段行程上去。
    """
    for attr in ("last_user_text", "user_text"):
        v = getattr(ctx, attr, "") if ctx is not None else ""
        if v:
            return str(v)
    try:
        return str(ctx.session.last_user_text) if ctx is not None else ""
    except Exception:
        return ""


def _points_at_trip(user_text: str) -> bool:
    """这一轮的话有没有指向行程 / 位置。"""
    t = str(user_text or "")
    return any(w in t for w in _TRIP_INTENT)


def _soft_days(obs, user: str, limit: int = 8) -> list:
    """最近几天的聚合（用于算基线）。"""
    try:
        return list(obs.days(user, limit=limit))
    except Exception:
        return []


def _soft_view(obs, user: str, today: dict) -> list:
    """把今天的观测变成**软描述**。

    为什么不给具体数字：
        模型读到「今天开了 128 公里」会照抄，
        读到的就应该已经是「比平时久」这种话——
        **数字要轻，是这个产品跟数据面板的区别。**
        所以绝对值在进模型之前就被折成了差值与定性。
    """
    days = [d for d in _soft_days(obs, user) if d.date != today.get("date")]
    base_km = (sum(d.driving_km for d in days if d.driving_km) / len(days)
               if any(d.driving_km for d in days) else 0.0)
    base_out = (sum(d.outings for d in days if d.outings) / len(days)
                if any(d.outings for d in days) else 0.0)
    bits = []
    km = today.get("driving_km") or 0
    if km:
        if base_km and abs(km - base_km) >= max(8.0, base_km * 0.25):
            bits.append("路上比平时久" if km > base_km else "今天反而比平时短")
        else:
            bits.append("路上跟平时差不多")
    out = today.get("outings") or 0
    if out:
        if base_out and abs(out - base_out) >= 1:
            bits.append("出门比平时多" if out > base_out else "出门比平时少")
        elif out >= 3:
            bits.append("跑了好几趟")
        else:
            bits.append("出去过一趟")
    if today.get("home_at"):
        hh = str(today["home_at"])[11:16]
        try:
            late = hh >= "21:00"
        except Exception:
            late = False
        bits.append("到家挺晚" if late else "到家还算早")
    if today.get("longest_stay_min") and today["longest_stay_min"] >= 90:
        bits.append("有一段在外面待得挺久")
    return bits


def memory_tools(retriever, *, store=None, top_k: int = 6,
                 drill=None, observations=None, date_mode=None) -> list[ToolSpec]:
    """构造记忆检索工具。

    retriever.search(query, ctx, top_k) 已经把 allowed_scopes 的过滤
    写死在实现里，所以这里不需要（也不能）再做一层过滤。

    drill：分级下钻的控制器（可选）。
        给了就走「L1 事实 -> L2 印象 -> L3 情景」的策略，
        由**可算的停止条件**决定停在哪一层；
        没给就退回一次性检索（旧的行为）。
    """

    def _levels():
        """按优先级排出各检索层。

        顺序是定死的（立项书 14.3）：结论 -> 关于人的判断 -> 过程原文。
        """
        from ..memory.drill import DrillLevel
        levels = []
        floor = getattr(retriever, "strong_floor", None)
        levels.append(DrillLevel(
            "L1 事实",
            lambda q, ctx: retriever.search_facts(
                q, ctx, top_k=top_k, floor=floor, expand=True),
            top_k=top_k))
        if hasattr(retriever, "search_impressions"):
            levels.append(DrillLevel(
                "L2 印象",
                lambda q, ctx: retriever.search_impressions(q, ctx),
                top_k=3))
        eps = getattr(store, "episodes", None)
        if eps is not None:
            from ..memory.episode import episode_hits

            def _ep(q, ctx):
                scope = f"p_{ctx.user}"
                hits = eps.search(scope, q, limit=3)
                return episode_hits([ep for ep, _s in hits], limit=3)

            levels.append(DrillLevel("L3 情景", _ep, top_k=3))
        return levels

    def search(args: dict[str, Any], ctx: Context | None) -> str:
        query = str(args.get("query", "")).strip()
        if not query:
            return "检索词为空，请给出具体的关键字或短语。"
        if ctx is None:
            return "没有可用的会话上下文。"
        try:
            # 用**强相关线**：不够相关的记忆根本不给模型看。
            #
            # 理由（实测）：宽松线下，问一个记忆里没有答案的问题，
            # 模型也会从召回结果里抓一条不相干的来回答——
            # 噪声的相似度中位 0.467、最高 0.514，宽松线拦不住。
            # 强相关线 0.52 是量出来的分界点（负样本误召 0/4）。
            if drill is not None:
                # 分级下钻：先查结论，不够再查印象、再查原文；
                # 停在哪一层由**可算的停止条件**决定。
                result = drill.run(query, ctx, _levels())
                hits = list(result.items)
            else:
                floor = getattr(retriever, "strong_floor", None)
                hits = retriever.search(query, ctx, top_k=top_k, floor=floor,
                                       expand=True)
            # 按授权过滤：**没有授权的层根本不要进检索结果**。
            hits = _filter_out(hits, ctx)
        except Exception as e:
            return f"检索失败：{type(e).__name__}: {e}"
        if not hits:
            # 说得明确一点，让模型知道「真的没有」而不是「可能没查到」。
            return (f"没有找到与「{query}」足够相关的记忆。"
                    f"如果用户问的就是这件事，就说你这边没有记录，"
                    f"不要从别的记忆里挑一条相近的来回答。"
                    f"也不要换个说法再查一遍——换词不会多出东西来。")
        lines = []
        for h in hits:
            if _is_impression(h):
                # 印象必须**看起来就不像事实**：
                # 它是模型归纳出来的软判断，会变淡、会被推翻、用户能否认。
                # 混在事实里印出来，模型就会拿它当结论用——
                # 那正是「自我实现的偏见回路」的起点。
                lines.append(f"[印象·软判断·置信{_confidence(h):.2f}·仅自己可见]"
                             f" {h.text}")
                continue
            if getattr(h, "is_episode", False):
                # 情景层是**原话**，不是事实——
                # 必须标出来，否则模型会把「当时说了什么」当成「事实是什么」。
                lines.append(f"[原话·当时说的·{_stamp(h)}] {h.text}")
                continue
            scope_label = "共享" if h.scope == "shared" else "仅自己可见"
            # 下面这句是给「同一件事被整理过」的情况兜底：
            #     原始对话在 L3、整理过的那条在 L1，
            #     两边都命中时**不是用户说了两次**。
            # 「已确认」= 用户自己点头记下来的。
            #
            # 为什么标出来、但**不加权重**：
            #     标出来，模型就知道这条更可信（用户自己认过的）。
            #     不加权重，是因为加权会带来一个反效果——
            #     模型可能因为「用户确认过」就更愿意拿它
            #     去回答一个其实没有答案的问题，那反而是幻觉。
            #     召回顺序仍然由相关性决定。
            mark = "·已确认" if getattr(h, "confirmed", False) else ""
            lines.append(f"[{scope_label}{mark}{_stamp(h)}] {h.text}")
        return "\n".join(lines)


    def list_shared(args: dict[str, Any], ctx: Context | None) -> str:
        """列出共享层的事实（双方都知道的那些）。

        可选地传 query：**传了就按相关性过滤**（强相关线），
        不传才是「概览」语义（最近 20 条）。

        为什么要有这个区分：之前它不看问题，直接返回最近 20 条——
        模型拿到的可能全是与问题无关的记录，然后把它们当答案列出来
        （实测：「我们下个月有什么安排」-> 列了一堆不相干的）。
        """
        if ctx is None or store is None:
            return "没有可用的会话上下文。"
        if "shared" not in ctx.allowed_scopes:
            return "当前情境不允许读取共享层。"

        query = str(args.get("query", "") or "").strip()
        if query and retriever is not None:
            try:
                floor = getattr(retriever, "strong_floor", None)
                hits = retriever.search(query, ctx, top_k=top_k, floor=floor)
            except Exception:
                hits = []
            if not hits:
                return f"共享层里没有与「{query}」足够相关的记录。"
            return "\n".join(
                f"[{h.fact_type}"
                + ("·已确认" if getattr(h, "confirmed", False) else "")
                + f"] {h.text}" for h in hits)

        try:
            entries = store.list_scope_entries("shared")
        except Exception:
            return "读取共享记忆失败。"
        rows = []
        for e2 in entries[-20:]:
            rows.append(f"[{e2.fact_type}] {e2.text}")
        if not rows:
            return "共享层目前没有记录。"
        return "\n".join(rows[-20:])

    def list_impressions(args: dict[str, Any], ctx: Context | None) -> str:
        """列出「我观察到的关于对方的稳定印象」。

        印象是**可变**的软判断：要有反复出现的证据才成立，
        会随时间变淡，用户也可以否认。

        为什么单独给一个工具：
            检索是「按问题找事实」；印象是「这个人整体上是什么样」。
            后者没法靠关键词检索命中，只能显式地问。
            而且它必须**按需取用**——每轮都塞给模型，
            模型就会照着印象说话，那正是这个产品要防的失败。
        """
        if ctx is None:
            return "没有可用的会话上下文。"
        imp_store = getattr(store, "impressions", None)
        if imp_store is None:
            return "当前环境没有启用印象层。"
        scope = f"p_{ctx.user}"
        if not _may_leave(scope, ctx):
            return (STATUS_PREFIX + "这一层的印象没有授权外发，所以不展示。")
        try:
            imps = [i for i in imp_store.list(ctx.user) if i.status == "active"]
        except Exception as e:
            return STATUS_PREFIX + f"读取印象失败：{type(e).__name__}: {e}"
        if not imps:
            return (STATUS_PREFIX + "目前还没有形成稳定的印象。"
                    "印象需要反复出现的证据才成立，一次性的情绪不算。")
        lines = [f"- {i.statement}（置信 {i.confidence:.2f}，{len(i.evidence)} 条证据）"
                 for i in imps[:8]]
        return ("你观察到的印象（软判断，不是事实）：\n" + "\n".join(lines) +
                "\n注意：这些会随时间变淡、也可能被推翻，用户还明确否认过就不算。"
                "可以用来理解对方、调整语气，"
                "但不要当成「对方就是这样的人」下结论，也不要当成用户说过的话引用。")

    def recall_episodes(args: dict[str, Any], ctx: Context | None) -> str:
        """翻自己过去聊过的话题段（**原文**）。

        和 search_memory 的区别：
            search_memory 找的是**结论**（记下来的事实、印象）。
            recall_episodes 找的是**过程**（当时到底怎么说的）。

        什么时候用：用户问「上次那次我们聊了什么」「之前我说过…」
        「翻一下我们以前聊的」「上次那个…」，要的是**原话**而不是结论。
        """
        if ctx is None:
            return "没有可用的会话上下文。"
        ep_store = getattr(store, "episodes", None)
        if ep_store is None:
            return "当前环境没有启用情景层。"
        scope = f"p_{ctx.user}"
        if not _may_leave(scope, ctx):
            return (STATUS_PREFIX + "这一层的对话没有授权外发，所以不展示。")
        query = str(args.get("query", "") or args.get("topic", "") or "").strip()
        try:
            if not query:
                eps = ep_store.list_episodes(scope)[-6:]
                if not eps:
                    return STATUS_PREFIX + "还没有可翻的对话段。"
                rows = []
                for e in eps:
                    topic = e.topic or "（没话题）"
                    rows.append(f"- {e.started_at[:16]} · {topic} · "
                                f"{len(e.turns)} 条话 · {e.id}")
                return ("你之前聊过的话题段（要原文的话，带 query 再问一次）：\n"
                        + "\n".join(rows))
            hits = ep_store.search(scope, query, limit=3)
            if not hits:
                return (f"没有找到关于「{query}」的对话段。"
                        "如果用户问的就是这件事，就说你这边没有那次的记录。")
            out = ["（下面是**当时说过的原话**，是引语，不是事实——"
                   "用户问过什么不等于事实是什么）"]
            for ep, _score in hits:
                topic = ep.topic or "（没话题）"
                out.append(f"[{ep.started_at[:16]} · {topic} · {len(ep.turns)} 条话]")
                shown = 0
                for t in ep.turns:
                    if shown >= 8:
                        out.append("  …（后面还有，省略）")
                        break
                    who = "用户" if t.role == "user" else "AI"
                    text = t.text.strip().replace("\n", " ")
                    if len(text) > 120:
                        text = text[:120] + "…"
                    out.append(f"  {who}：{text}")
                    shown += 1
            return "\n".join(out)
        except Exception as e:
            return f"读取对话段失败：{type(e).__name__}: {e}"

    def read_date_mode(args: dict[str, Any], ctx: Context | None) -> str:
        """读约会模式的状态。

        约会模式是**双方都知道**的：一方发起，另一方也看得见，
        而且有明确的时间上限。

        只有当用户提到「见面 / 到哪了 / 还在路上 / 约好了几点」这类话时才查。
        """
        if date_mode is None:
            return STATUS_PREFIX + "当前环境没有启用约会模式。"
        if ctx is None:
            return "没有可用的会话上下文。"
        try:
            s = date_mode.active(getattr(ctx, "user", "") or "A")
        except Exception as e:
            return STATUS_PREFIX + f"读取约会模式失败：{type(e).__name__}: {e}"
        if s is None:
            return STATUS_PREFIX + "现在没有进行中的约会模式。"
        left = ""
        try:
            from datetime import datetime, timezone
            exp = datetime.fromisoformat(s.expires_at)
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            mins = int((exp - datetime.now(timezone.utc)).total_seconds() // 60)
            left = f"，还剩 {max(0, mins)} 分钟"
        except Exception:
            pass
        return (f"约会模式进行中（{s.initiator} 发起，{s.partner} 参与{left}）。"
                "这是**双方都知道**的状态，可以直接提。")

    def read_observations(args: dict[str, Any], ctx: Context | None) -> str:
        """读设备观察：今天的里程、行程与作息。

        **只有当用户提到了这趟行程本身时才查**：
        说自己**在开车**、**路上堵**、**刚到家 / 还没到**、
        **今天跑了多少**、问自己的作息。
        **不要**因为用户说「累」「忙」「今天不顺」就用——
        那些话不指向行程，硬接上去就是监视感。
        查到了也**不要罗列数字**——
        说「今天开了挺远的」而不是「128.4 公里」。
        **数字要轻**，这是陪伴，不是数据面板。
        一次只接一件事，不要把所有数据倒出来。

        另外：交通方式判不准的时候**不要说「开车」**，
        只说「出门了」。

        **两条纪律**（探针实测照出来的）：
        1. **数字要轻**：用**概括**的说法接上（挺远的、快一小时了、
           来回跑了好几趟），不要报具体数值；真要报，**只报一个**。
        2. **只说数据里有的**：别推断「你今天是去见谁了」。
           数据只有里程、段数、次数、时段——别的都是你的猜测。
        """
        if observations is None:
            return STATUS_PREFIX + "当前环境没有接入设备观察。"
        if ctx is None:
            return "没有可用的会话上下文。"
        user = getattr(ctx, "user", "") or "A"
        # 触发闸：这句话没指向行程，就不给数据。
        # （实测：情绪场景里模型会顺手把行程拉出来接情绪——那是监视感。）
        if not _points_at_trip(_user_turn_text(ctx)):
            return STATUS_PREFIX + "这句话没有指向行程或位置，不需要观测数据。"
        try:
            data = observations.summary(user)
        except Exception as e:
            return STATUS_PREFIX + f"读取设备观察失败：{type(e).__name__}: {e}"
        if not data.get("has_data"):
            return STATUS_PREFIX + "今天没有可用的设备观察数据。"
        lines = [f"[{data.get('date')} · 你的观测]"]
        lines.extend(_soft_view(observations, user, data))
        # 对方共享给你的行程不在这里——那是另一个工具
        # （read_partner_sharing）。混在一起，模型在情绪场景
        # 会顺手把对方的数据拉出来接情绪。
        return "\n".join(lines)

    def read_partner_sharing(args: dict[str, Any], ctx: Context | None) -> str:
        """读**对方共享给你的**观测：TA 的作息、里程，还有 TA 的位置。

        只在用户明确问到对方时用：
        「TA 最近怎么样」「看一下 XX 在哪」「TA 到了没」。
        **她管对方叫的昵称也是指对方**（比如「宝子」）——
        听到这类称呼，直接当对方处理，不要问是谁。

        共享是明示的：对方自己开了开关，也知道这些数据在那儿。
        所以可以直接用——**AI 的价值是替对方省掉翻地图和归纳的那一层**。

        但要**说得好**：一次一件事、数字要轻、别罗列、
        只在相关的时候提。位置用画面说（「他刚出公司」），
        不要报坐标，也不要罗列一整天。
        """
        if observations is None:
            return STATUS_PREFIX + "当前环境没有接入设备观察。"
        if ctx is None:
            return "没有可用的会话上下文。"
        if not _points_at_trip(_user_turn_text(ctx)):
            return STATUS_PREFIX + "这句话没有指向对方或位置，不需要共享数据。"
        shared = []
        try:
            shared = observations.shared_days(limit=7)
        except Exception:
            shared = []
        if not shared:
            return STATUS_PREFIX + "对方没有共享观测数据。"
        lines = ["[TA 共享的观测]"]
        for d in shared[:3]:
            bits = []
            if d.driving_km:
                bits.append("路上跑得不短")
            if d.outings:
                bits.append("出门好几趟" if d.outings >= 3 else "出去过一趟")
            if d.home_at:
                bits.append("到家挺晚" if str(d.home_at)[11:16] >= "21:00"
                            else "到家还算早")
            if bits:
                lines.append(f"[{d.date}] " + " · ".join(bits))
        # 位置段：对方开了「地点」那一档才有。
        try:
            smap = observations.shared_map(days=3) or {}
        except Exception:
            smap = {}
        for s in (smap.get("segments") or [])[:6]:
            if not (s.get("from") or s.get("to")):
                continue
            lines.append(
                f"[TA 的位置 · {s.get('date')}] "
                f"{str(s.get('start') or '')[11:16]}-{str(s.get('end') or '')[11:16]} "
                f"{s.get('from') or ''} → {s.get('to') or ''}")
        if len(lines) == 1:
            return STATUS_PREFIX + "对方没有共享观测数据。"
        return "\n".join(lines)
        #
        # 共享的是**聚合值**，没有起终点——
        # 那是结构性的，不是策略性的。
        #
        # 共享来的数据**可以直接用**——共享是**明示的**，
        # 对方知道这些数据在那儿。
        #
        # 为什么「他不用自己看地图」就是价值：
        #     「他能不能自己看出来」和「他已经知道了」之间，
        #     差着**一次注意力投入 + 一次归纳**——
        #     他得自己打开地图、扫一遍、然后意识到「TA 今天跑了不少」。
        #     你直接给，那一层归纳已经替他做完了。
        #     **AI 的价值不是提供新信息，是替对方省掉那一层归纳。**
        #
        # 所以纪律不是「不要说」，而是「**说得好**」：
        #     一次一件事、数字要轻、别罗列、只在相关的时候提。
        for d in shared:
            bits = []
            if d.driving_km:
                bits.append(f"开车 {d.driving_km} 公里")
            # 用 **outings（出门次数）**，不是 trips（行程段数）。
            # 段数当成次数说，模型就会说「四趟」——
            # 而那是四**段**行程，不是四趟出门。
            if d.outings:
                bits.append(f"出门 {d.outings} 次")
            elif d.trips:
                bits.append(f"行程 {d.trips} 段")
            if d.home_at:
                bits.append(f"到家 {str(d.home_at)[11:16]}")
            if bits:
                lines.append(f"[TA 共享的 · {d.date}] " + " · ".join(bits))
        # 对方共享给你的**行程段**——这就是 TA 的位置。
        #
        # 为什么能给锚点（家 / 公司 / TA 家）：
        #     「地点」那一档是对方**自己开的开关**，它开着就说明
        #     对方接受对方看到自己的位置。共享是明示的，
        #     跟「AI 偷偷查」是两回事。
        #
        # 为什么不给距离：
        #     数字要轻。位置本身已经具体了，再挂一个公里数就成数据面板。
        try:
            smap = observations.shared_map(days=3) or {}
        except Exception:
            smap = {}
        for s in (smap.get("segments") or [])[:6]:
            if not (s.get("from") or s.get("to")):
                continue
            lines.append(
                f"[TA 的位置 · {s.get('date')}] "
                f"{str(s.get('start') or '')[11:16]}-{str(s.get('end') or '')[11:16]} "
                f"{s.get('from') or ''} → {s.get('to') or ''}")
        return "\n".join(lines)

    return [
        ToolSpec(
            name="read_date_mode",
            description=(
                "读约会模式的状态：是否在进行中、还剩多久。"
                "**只有当用户提到见面 / 到哪了 / 还在路上 / 约好了几点时**"
                "才查。约会模式是双方都知道的，可以直接提。"
            ),
            parameters={
                "type": "object",
                "properties": {},
            },
            handler=read_date_mode,
        ),
        ToolSpec(
            name="read_observations",
            description=(
                "读设备观察：今天的里程、行程次数、几点出门几点到家，"
                "以及 TA 共享给你的行程（如果有）。"
                "**自己的观测**：只在用户提到了**这趟行程本身**时用——"
                "说自己**在开车**、**路上堵**、**刚到家/还没到**、"
                "**今天跑了多少**、或者在问自己的作息。"
                "**不要**因为用户说「累」「忙」「今天不顺」就用——"
                "那些话不指向自己的行程，硬接上去就是监视感。\n"
                "**对方共享给你的观测**：触发条件**不一样**——"
                "在「我今天好累/不顺/特别糟」「我对象最近怎么样」"
                "「想找 TA 说说话」这类话上用。"
                "理由：共享是明示的，对方自己能看到那些数据，"
                "**你直接给就替他省掉了翻地图和归纳的那一层**；"
                "而「你累的时候对方也很累」这种连接，"
                "他自己是看不出来的。"
                "**对方共享给你的行程**：那是**双方知情共享**的，"
                "对方自己能看到，"
                "所以**他不用自己去翻地图、自己去归纳**「TA 今天跑了不少」——"
                "**你可以直接用**，那正是替他省掉的一层归纳。"
                "但要**说得好**：一次一件事、数字要轻、别罗列，"
                "**只在相关的时候提**"
                "（对方说累、而共享的数据说对方今天也很晚 -> 相关，可以提一句"
                "对方那边也不轻松；对方在聊代码 -> 不相关，别扯）。"
                "**不要为了显示你知道而主动报数字**——"
                "要用来增加具体的温度，不要罗列数据。"
                "数字要轻：能说「挺远的」「快一小时了」就别报具体数值；"
                "真要报只报一个。"
                "只说数据里有的，别推断「你今天是去见谁了」。"
                "交通方式不确定时不要说是开车。\n"
                "**她会用自己给对方起的昵称指代伴侣**（比如「宝子」「老王」）。"
                "听到这类称呼，就是在问伴侣的事——"
                "直接按伴侣处理，**不要问是谁**，也不要说「你说的 XX 是谁」。"
                "如果她问的是对方现在到哪了、什么时候到，"
                "那就用上面「TA 的位置」那几段来回答，"
                "用画面说（「他刚出公司」），不要报经纬度。"
            ),
            parameters={
                "type": "object",
                "properties": {},
            },
            handler=read_observations,
        ),
        ToolSpec(
            name="read_partner_sharing",
            description=(
                "读**对方共享给你的**观测：TA 的作息与里程，"
                "以及 TA 的位置（从哪到哪、什么时段）。\n"
                "**只在用户明确问到对方时用**：\n"
                "- 「TA 最近怎么样」「TA 到了没」「看一下 TA 在哪」\n"
                "- **她管对方叫的昵称也是指对方**（比如「宝子」「老王」）——"
                "听到这类称呼，直接当对方处理，**不要问是谁**，"
                "也不要说「你说的 XX 是谁」。\n"
                "共享是明示的：对方自己开了开关，也知道数据在那儿，"
                "所以可以直接用——**AI 的价值是替对方省掉翻地图和归纳那一层**。\n"
                "但要**说得好**：一次一件事、数字要轻、别罗列、"
                "只在相关的时候提。位置用画面说（「他刚出公司」），"
                "不要报坐标，也不要罗列一整天。\n"
                "**不要在情绪场景里硬接**——她说「好累」的时候"
                "拿 TA 的行程去接，是监视感，不是陪伴。"
            ),
            parameters={
                "type": "object",
                "properties": {},
            },
            handler=read_partner_sharing,
        ),
        ToolSpec(
            name="search_memory",
            description=(
                "在可见的记忆里检索片段。用户提到过去的事、约定、计划、"
                "纪念日，或问「我们之前说过什么」时调用。"
                "可以用多个不同的关键词分别调用，拿到更全的结果。"
                "闲聊、寒暄、不涉及既往信息时不要调用。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "检索词。越具体越好，"
                                       "例如「美术馆」「十月二十五」「约定」",
                    },
                },
                "required": ["query"],
            },
            handler=search,
        ),
        ToolSpec(
            name="recall_episodes",
            description=(
                "翻你和用户之前聊过的话题段（**当时的原话**，不是结论、也不是事实）。"
                "当用户问「上次那次我们聊了什么」「之前我说过…」"
                "「翻一下我们以前聊的」「上次那件事你还记得吗」时调用。"
                "只想看有哪些话题段就不传 query。"
                "闲聊、寒暄时不要调用。"
                "**注意**：同一件事可能既有这里的原话，"
                "也有记忆层里整理过的一条。"
                "两边都出现时**那是同一件事，不是用户说了两次**——"
                "以整理过的那条为准，别重复计数。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "要翻的话题或关键词，例如「工作压力」"
                                       "「生日」「上次吵架」。"
                                       "不传就是列出最近的话题段。",
                    },
                },
            },
            handler=recall_episodes,
        ),
        ToolSpec(
            name="list_impressions",
            description=(
                "列出你观察到的、关于对方的稳定印象（可变的软判断）。"
                "当你需要了解「对方大致是怎样的人」、要调整说话的分寸，"
                "或用户问「你了解他/她吗」「你怎么看 TA」时调用。"
                "闲聊、寒暄、不涉及人的特质时不要调用。"
            ),
            parameters={
                "type": "object",
                "properties": {},
            },
            handler=list_impressions,
        ),
        ToolSpec(
            name="list_shared",
            description=(
                "列出共享层里双方都知道的记录（约定、计划、纪念日等）。"
                "当需要确认「我们共同知道些什么」时调用。"
                "只想看与某件事相关的记录时，把关键词放进 query。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "可选。只想看与某件事相关的记录时传它；"
                                       "不传就是列出共享层最近的记录。",
                    },
                },
            },
            handler=list_shared,
        ),
    ]
