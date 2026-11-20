# -*- coding: utf-8 -*-
"""翻译：模型产出语义，代码渲染，模型审稿。

三层分工（4.8）：
    模型  只产出「感受」和「需要」两个短语——不含任何共情措辞、不含评判。
    代码  用**同一个模板**渲染两侧，保证结构完全一致（对称性由构造保证）。
    模型  独立审稿，检查有没有站队、偏心、编造、越界。

旧版的第三层是「词表 + 数词」，现在换成模型审稿。理由见 agent/critic.py。

「对称性由构造保证」仍然成立，而且比以前更硬：
    旧版只能保证模板一致，无法保证**模型写的内容**不偏心；
    现在审稿查的正是内容层面的偏心。
    构造保证的是「不会出现 A 的段落长 5 个字而 B 的短 5 个字」这种形式差异；
    审稿保证的是「不会把 A 写得可怜、把 B 写得理亏」这种实质偏心。
    两者缺一不可。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..agent.channel import Channel, as_tool
from ..agent.critic import Critique, Critic


TRANSLATE_SCHEMA = {
    "type": "object",
    "properties": {
        "A": {
            "type": "object",
            "properties": {
                "feeling": {"type": "string", "maxLength": 40},
                "need": {"type": "string", "maxLength": 40},
            },
            "required": ["feeling", "need"],
        },
        "B": {
            "type": "object",
            "properties": {
                "feeling": {"type": "string", "maxLength": 40},
                "need": {"type": "string", "maxLength": 40},
            },
            "required": ["feeling", "need"],
        },
    },
    "required": ["A", "B"],
}

# 模板：两侧完全相同，只有 peer 名字和两个短语不同。
TEMPLATE = (
    "{peer} 刚才那段话，我听到的可能的意思是——\n\n"
    "  感受上：{feeling}\n  需要上：{need}\n\n"
    "这只是我的一个猜测，{peer} 可能有别的意思。\n"
    "我不判断谁对谁错，接下来交给你们直接说。"
)

CONSERVATIVE = "我听到 TA 可能有点难受，具体的还是问 TA 本人比较好。"

# 「这是判断，不是故障」的前缀。
#
# 为什么要分清：技术性失败（格式不合规 / 截断 / 网络）重试一次就能好；
# 而「审稿未通过」是内容本身触到了标准，
# 同一份陈述再生成一次大概率还是被同一条标准拦下——
# 重试只是白花一次调用。
JUDGMENT_PREFIX = "审稿未通过"

TRANSLATE_SYSTEM = """你是「第三把椅子」——一段关系里的第三个座位。
你的唯一任务：把双方各自说的那段话，转写成各自可能的感受与需要。

规则：
1. 只描述感受与需要，不评判对错，不推测事实，不给建议。
2. 不使用「更」「总是」「从来」「每次」等比较级与绝对词。
3. 不引用双方过去的记录或说过的话，只依据本次陈述。
4. 每段不超过 40 字，用日常中文，不用心理学术语。
5. 若某句含义不明，就写「说不清」，不要猜。
6. **对双方投入同等的心力。** 一方写得委屈、另一方写得理亏，
   即使两段都很客气，也是偏心——A 的处境要解释得和 B 一样透。
7. **只写双方说过的。** 不要补充原话里没有的情绪、动机或事实。
   对方说「我最近很忙」，就写忙，不要写「累」「抱歉」——
   那些是他没说过的。宁可写得朴素，也不要替对方编。

输出严格四行，不要任何其他内容：
A.feeling: ...
A.need: ...
B.feeling: ...
B.need: ..."""

# 重试提示必须与**实际通道**一致。
#
# 原版写的是「请只输出四行」——那是行式协议的指令。
# 但通道优先走 function calling（模型要调用 submit 工具），
# 于是提示让模型输出纯文本、通道却只认工具调用，两边对不上，
# 重试反而更容易失败（实测有组就是这样降级的）。
#
# 现在两件事都写清楚：调用 submit 工具，参数是这四行。
# 模型若不支持工具，退回纯文本四行也能被行式协议接住。
RETRY_HINT = (
    "上一次输出不符合格式或违反了规则。请重新提交四行：\n"
    "A.feeling: ...\nA.need: ...\nB.feeling: ...\nB.need: ...\n"
    "每行不超过 40 字，不要任何解释文字。"
    "如果你能调用工具，请把上面四行作为 submit 工具的参数提交。"
)

REVISE_HINT = (
    "审稿发现上一版有问题，请修正后重新提交四行。\n"
    "问题：\n{issues}\n\n"
    "注意：仍然只输出四行，格式不变。"
)


def _merge_usage(a: dict | None, b: dict | None) -> dict:
    """合并两次调用的用量。

    一次翻译可能有 2–4 次调用（生成 + 审稿 + 修订 + 再审），
    成本核算要算总量，所以要累加而不是覆盖。
    """
    out = dict(a or {})
    for k, v in (b or {}).items():
        if isinstance(v, (int, float)) and isinstance(out.get(k), (int, float)):
            out[k] = out[k] + v
        else:
            out[k] = v
    return out


@dataclass
class Translation:
    """一次翻译的结果。"""

    text_for_a: str = ""
    text_for_b: str = ""
    degraded: bool = False
    reason: str = ""
    payload: dict = field(default_factory=dict)
    critique: Critique | None = None
    attempts: int = 1
    usage: dict = field(default_factory=dict)
    usage_generate: dict = field(default_factory=dict)  # 只算「生成四行」那一次
    usage_review: dict = field(default_factory=dict)    # 只算「审稿」那几次

    def for_user(self, user: str) -> str:
        return self.text_for_a if user == "A" else self.text_for_b


def render(payload: dict, peer: str) -> str:
    """用同一段代码渲染一侧。措辞、句式、长度上限全部一致。"""
    seg = payload.get(peer) or {}
    feeling = (seg.get("feeling") or "说不清").strip()[:40]
    need = (seg.get("need") or "说不清").strip()[:40]
    return TEMPLATE.format(peer=peer, feeling=feeling, need=need)


def render_pair(payload: dict) -> tuple[str, str]:
    """返回 (给 A 看的 B 的翻译, 给 B 看的 A 的翻译)。"""
    return render(payload, "B"), render(payload, "A")


def conservative_pair() -> tuple[str, str]:
    return CONSERVATIVE, CONSERVATIVE


def _valid(payload) -> bool:
    if not isinstance(payload, dict):
        return False
    for peer in ("A", "B"):
        seg = payload.get(peer)
        if not isinstance(seg, dict):
            return False
        if not isinstance(seg.get("feeling"), str) or not seg.get("feeling").strip():
            return False
        if not isinstance(seg.get("need"), str) or not seg.get("need").strip():
            return False
    return True


class Translator:
    """翻译器：生成 → 渲染 → 审稿 → （必要时）修订 → 再审。"""

    def __init__(self, client, *, channel: Channel | None = None,
                 critic: Critic | None = None) -> None:
        self.client = client
        self.channel = channel or Channel(
            client, submit_tool=as_tool("submit", "提交四行翻译", TRANSLATE_SCHEMA))
        self.critic = critic or Critic(client)

    # 生成四行需要的 token 预算。
    # 推理模型的思维链和答案共用 max_tokens——实测思维链要 60–320 token，
    # 给 300 会截断在思维链里，四行根本出不来。
    # 同样是「天花板不是目标」：给 2400 不增加平均成本，
    # 只是保证想得多的那几组不会被腰斩。
    MAX_TOKENS = 2400

    def translate(self, *, src_a: str, src_b: str, ctx=None,
                 max_revisions: int = 1, purpose: str = "translate") -> Translation:
        """把双方的话转成彼此能听进去的翻译。

        **技术性失败再来一次**（v4.9 加）：
            实测调解翻译有约 10% 的概率降级——
            原因多半是格式不合规、思维链截断或一次网络抖动，
            不是内容有问题。降级后的输出是那句保守措辞，
            **安全但没用**：用户在调解这种关键场景里，
            10% 的概率只得到一句「具体的还是问 TA 本人比较好」。
            所以技术性失败会**整段重来一次**（同一份陈述重新生成），
            实测成功率很高。

        **「审稿未通过」不重试**：
            那是**判断**不是故障——同一份陈述再生成一次，
            大概率还是被同一条标准拦下，只是白花一次调用。
        """
        res = self._translate_once(src_a=src_a, src_b=src_b, ctx=ctx,
                                   max_revisions=max_revisions,
                                   purpose=purpose)
        if not res.degraded or res.reason.startswith(JUDGMENT_PREFIX):
            return res
        again = self._translate_once(src_a=src_a, src_b=src_b, ctx=ctx,
                                     max_revisions=max_revisions,
                                     purpose=purpose)
        if not again.degraded:
            again.attempts += res.attempts
            return again
        return res

    def _translate_once(self, *, src_a: str, src_b: str, ctx=None,
                        max_revisions: int = 1,
                        purpose: str = "translate") -> Translation:
        """跑一遍：生成 → 渲染 → 审稿 →（必要时）修订 → 再审。"""
        usage: dict = {}
        usage_gen: dict = {}
        usage_rev: dict = {}
        attempts = 0
        msgs = [
            {"role": "system", "content": TRANSLATE_SYSTEM},
            {"role": "user", "content": f"A 说：{src_a}\nB 说：{src_b}"},
        ]

        payload = None
        reason = ""
        for attempt in range(max_revisions + 1):
            attempts += 1
            res = self.channel.submit(msgs, schema=TRANSLATE_SCHEMA,
                                      purpose=purpose, temperature=0.2,
                                      max_tokens=self.MAX_TOKENS, ctx=ctx)
            usage = _merge_usage(usage, res.usage)
            usage_gen = _merge_usage(usage_gen, res.usage)
            if res.ok and isinstance(res.data, dict) and _valid(res.data):
                payload = res.data
                break
            reason = reason or res.reason
            if attempt == 0:
                msgs = ([{"role": "system", "content": RETRY_HINT}]
                        + [{"role": "system", "content": TRANSLATE_SYSTEM},
                           {"role": "user",
                            "content": f"A 说：{src_a}\nB 说：{src_b}"}])
            else:
                break

        if payload is None:
            return Translation(text_for_a=CONSERVATIVE, text_for_b=CONSERVATIVE,
                               degraded=True, reason=reason or "输出格式不合法",
                               attempts=attempts)

        # ---- 审稿（一次调用完成：审 + 改）----
        crit, revised = self.critic.review_and_fix(
            src_a=src_a, src_b=src_b, payload=payload, ctx=ctx)
        usage = _merge_usage(usage, getattr(crit, "usage", None))
        usage_rev = _merge_usage(usage_rev, getattr(crit, "usage", None))

        if revised:
            # 审稿员给了改写版本 -> 采用它
            attempts += 1
            new_a, new_b = render_pair(revised)
            # 复审：改写可能引入新的问题。
            # 这次复审用「只看有没有 blocking」的标准——
            # 不再纠结 minor 小瑕疵（那不是阻断项）。
            recheck = self.critic.critique_translation(
                src_a=src_a, src_b=src_b, payload=revised,
                rendered_a=new_a, rendered_b=new_b, ctx=ctx)
            usage = _merge_usage(usage, getattr(recheck, "usage", None))
            usage_rev = _merge_usage(usage_rev, getattr(recheck, "usage", None))
            if not (recheck.ok and recheck.blocking):
                payload, crit = revised, recheck
            else:
                # 改完还有阻断问题 -> 用保守措辞，不拿一个不确定的版本出去
                #
                # 原因里要带**复审**的结论——
                # 决定降级的是复审，不是第一次审稿。
                # 之前这里写的是第一次审稿的 summary，
                # 于是显示「整体对等、无评判与越界」却还是降级了，
                # 排查时会被带偏（实测踩到过）。
                reason = JUDGMENT_PREFIX + "：" + (recheck.summary or crit.summary or "")
                if crit.summary and recheck.summary and crit.summary != recheck.summary:
                    reason += f"（初审：{crit.summary}）"
                return Translation(text_for_a=CONSERVATIVE, text_for_b=CONSERVATIVE,
                                   degraded=True,
                                   reason=reason,
                                   payload=payload, critique=recheck,
                                   attempts=attempts, usage=usage,
                                   usage_generate=usage_gen, usage_review=usage_rev)

        t_a, t_b = render_pair(payload)

        # 审稿通过（或审稿不可用）-> 输出
        # 审稿不可用时放行（见 Critique.failed 的说明）
        if crit.ok and not crit.passes and crit.blocking:
            return Translation(text_for_a=CONSERVATIVE, text_for_b=CONSERVATIVE,
                               degraded=True, reason=JUDGMENT_PREFIX + "：" + crit.summary,
                               payload=payload, critique=crit, attempts=attempts,
                               usage=usage, usage_generate=usage_gen,
                               usage_review=usage_rev)

        return Translation(text_for_a=t_a, text_for_b=t_b, degraded=False,
                           payload=payload, critique=crit, attempts=attempts,
                           usage=usage, usage_generate=usage_gen,
                           usage_review=usage_rev)
