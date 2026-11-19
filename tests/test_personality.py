# -*- coding: utf-8 -*-
"""性格定制测试。

守护四件事：
    1. 性格是**行为**，不只是措辞——句数上限、追问、emoji 必须真的进到生成里；
    2. 切换**持久化**，且认不出的 key 会报错（不静默退回默认）；
    3. 默认性格 = 产品本来的样子（不注入任何东西）；
    4. **带锋芒的性格（毒舌、腹黑）的回复必须过审稿闸门**——
       这是产品红线，不是风格偏好。

为什么第 4 条要用「看有没有多发一次 critic 调用」来测：
    闸门是「出口处拦一道」，不是「提示词里写一句」。
    只测提示词的话，模型这次听话、下次不听，测试照样绿。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

from helpers import ROOT, make_tempdir, remove_tempdir  # noqa: F401

sys.path.insert(0, str(ROOT / "src"))

from tc.agent.critic import Critique                 # noqa: E402
from tc.llm.providers.base import MockTarget          # noqa: E402
from tc.personality import (                           # noqa: E402
    ALIASES, ALL, BY_KEY, DEFAULT, get, with_persona,
)
from tc.plugin import ThirdChair                       # noqa: E402
from tc.proactive.gate import UserState                # noqa: E402


# ---------------- 观测用的假目标 ----------------

class SpyTarget(MockTarget):
    """记录每次调用实际发出去的 messages / tools。

    性格是「改提示词 + 改 schema」，那就得能看见**发出去的那份**，
    否则只能靠猜。
    """

    def __init__(self, *a, **kw) -> None:
        super().__init__(*a, **kw)
        self.seen: list[dict] = []

    def chat(self, messages, *, schema=None, temperature=0.35, max_tokens=400,
             timeout_s=30.0, purpose="chat", tools=None, tool_choice=None):
        self.seen.append({"messages": messages, "schema": schema,
                          "tools": tools or [], "purpose": purpose})
        return super().chat(messages, schema=schema, temperature=temperature,
                            max_tokens=max_tokens, timeout_s=timeout_s,
                            purpose=purpose, tools=tools,
                            tool_choice=tool_choice)

    def system_prompts(self) -> list[str]:
        out = []
        for c in self.seen:
            for m in c["messages"]:
                if m.get("role") == "system":
                    out.append(str(m.get("content", "")))
        return out

    def submit_tools(self) -> list[dict]:
        """所有 submit 工具的 parameters（schema 就在里面）。"""
        out = []
        for c in self.seen:
            for t in c["tools"]:
                fn = t.get("function", {})
                if fn.get("name") == "submit":
                    out.append(fn.get("parameters") or {})
        return out

    def calls_with(self, purpose: str) -> int:
        return sum(1 for c in self.seen if c["purpose"] == purpose)


class StubCritic:
    """假审稿员：按预设返回结论，并记下它收到的材料。"""

    def __init__(self, *, passes=True, ok=True, raises=False,
                 revised=None) -> None:
        self.passes = passes
        self.ok = ok
        self.raises = raises
        self.revised = revised
        self.calls = []

    def critique_reply(self, *, user_message, reply, mood="neutral",
                       ctx=None, extra=""):
        self.calls.append({"user_message": user_message, "reply": reply,
                           "mood": mood, "extra": extra})
        return self._result(reply)

    def review_and_fix_reply(self, *, user_message, reply, mood="neutral",
                             ctx=None, extra="", persona_hint=""):
        self.calls.append({"user_message": user_message, "reply": reply,
                           "mood": mood, "extra": extra,
                           "persona_hint": persona_hint})
        return self._result(reply)

    def _result(self, reply):
        if self.raises:
            raise RuntimeError("审稿挂了")
        if not self.ok:
            return Critique.failed("审稿不可用"), None
        issues = [] if self.passes else [{
            "kind": "condescending", "severity": "blocking",
            "explanation": "在嘲讽用户", "quote": reply[:10]}]
        return (Critique(passes=self.passes, issues=issues,
                         summary="测试", ok=True),
                self.revised)


# ---------------- 单元层 ----------------

class TestPersonalityUnit(unittest.TestCase):

    def test_unknown_key_returns_none(self):
        """认不出的 key 返回 None——不静默退回默认。

        静默退回默认是最阴的一种 bug：用户以为切了，其实没切，
        然后得出「性格开关没用」的错误结论。
        """
        self.assertIsNone(get("不存在的性格"))
        self.assertIsNone(get(""))
        self.assertIsNone(get(None))

    def test_get_is_case_insensitive_and_strips(self):
        self.assertEqual(get("  GENTLE  ").key, "gentle")

    def test_default_has_no_tone(self):
        """default = 产品本来的样子，所以不注入任何东西。"""
        self.assertEqual(DEFAULT.tone, "")
        self.assertEqual(DEFAULT.prompt_block(), "")
        self.assertEqual(DEFAULT.apply_to_prompt("BASE"), "BASE")

    def test_all_keys_unique(self):
        keys = [p.key for p in ALL]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(set(keys), set(BY_KEY))

    def test_four_user_facing_personas_exist(self):
        """这四种是产品对外提供的性格。

        v4.4 下线了毒舌与腹黑——不是因为做不好，
        而是它们需要的出口审稿与流式输出互斥，
        且闸门误杀率与改写成本都高（见 personality.py 的模块说明）。
        """
        self.assertEqual({"cold", "gentle", "energetic"},
                         set(BY_KEY) - {"default"})

    def test_aliases_resolve(self):
        """旧版 key 必须解析到现在的性格。

        性格存在状态文件里；换一套预设之后老 key 会成孤儿，
        而 get() 对认不出的 key 返回 None——那会让老用户
        突然发现性格「没生效」却不知道为什么。
        """
        for old, new in ALIASES.items():
            p = get(old)
            self.assertIsNotNone(p, f"别名 {old} 解析失败")
            self.assertEqual(p.key, new)

    def test_alias_of_removed_persona_falls_to_default(self):
        """务实这一版在新 lineup 里没有对应，退回默认而不是乱变。"""
        self.assertEqual(get("pragmatic").key, "default")

    def test_prompt_block_contains_name_and_tone(self):
        p = get("gentle")
        block = p.prompt_block()
        self.assertIn(p.name, block)
        self.assertIn(p.tone, block)

    def test_prompt_block_encodes_behaviour_flags(self):
        """「不要追问」/「不用 emoji」必须写进提示词。

        这些是模型只能靠文字知道的约束，schema 里没有对应字段。
        """
        self.assertIn("不要追问", get("cold").prompt_block())
        self.assertIn("不要用 emoji", get("cold").prompt_block())
        self.assertIn("可以偶尔用一个 emoji", get("energetic").prompt_block())

    def test_prompt_block_carries_the_guard(self):
        """边界必须进系统提示——这是模型那一侧的防线。

        注意 default 不带边界：它就是「没有风格」，
        加了边界就等于把默认也变成了一种性格。
        """
        for p in ALL:
            if p.key == "default":
                self.assertEqual(p.guard, "")
                continue
            self.assertTrue(p.guard, f"{p.key} 没有边界")
            self.assertIn(p.guard, p.prompt_block())
            self.assertIn("边界", p.prompt_block())

    def test_no_preset_enables_the_sharp_gate(self):
        """内置预设全部不触发出口审稿。

        这是「流式 + 出口审稿」互斥的解法：
        没有带锋芒的性格，所有性格都能真流式。
        """
        for p in ALL:
            self.assertFalse(p.sharp,
                             f"{p.key} 不该触发锋芒闸门（会阻断流式）")

    def test_retired_presets_fall_back_to_default(self):
        """毒舌与腹黑下线了，不是改名——所以回到默认。"""
        for retired in ("sharp", "scheming"):
            self.assertEqual(get(retired).key, "default")

    def test_sharp_mechanism_still_available_for_custom_personas(self):
        """闸门机制保留为自定义性格的口子（且它有测试守着）。"""
        custom = with_persona(get("gentle"), key="custom_sharp", sharp=True)
        self.assertTrue(custom.sharp)
        self.assertTrue(custom.guard)

    def test_apply_to_prompt_keeps_base(self):
        p = get("gentle")
        out = p.apply_to_prompt("BASE PROMPT")
        self.assertTrue(out.startswith("BASE PROMPT"))
        self.assertIn("【性格：", out)

    def test_apply_to_schema_rewrites_sentence_cap(self):
        """句数上限写进 schema 的字段描述。

        为什么放 schema：description 是模型填这个字段时**直接看**的说明，
        比系统提示里的约束更贴近生成那一刻。
        """
        base = {"type": "object",
                "properties": {"reply": {"type": "string",
                                          "description": "要发给用户的话。1–3 句，口语化。"}}}
        out = get("cold").apply_to_schema(base)
        desc = out["properties"]["reply"]["description"]
        self.assertIn("最多 1 句", desc)
        self.assertIn("最多 3 句",
                      get("gentle").apply_to_schema(base)["properties"]["reply"]["description"])

    def test_apply_to_schema_does_not_mutate_base(self):
        """不能就地改 base——base 是模块级常量，被改了就是全局事故。"""
        base = {"type": "object",
                "properties": {"reply": {"type": "string", "description": "原描述"}}}
        before = str(base)
        get("cold").apply_to_schema(base)
        self.assertEqual(str(base), before)

    def test_with_persona_derives(self):
        p = with_persona(get("gentle"), max_sentences=1)
        self.assertEqual(p.max_sentences, 1)
        self.assertEqual(p.key, "gentle")

    def test_tight_caps_do_not_promise_more_sentences(self):
        """句数上限 ≤ 2 的性格，措辞里不能承诺比上限更多的句子。

        自相矛盾时模型会取两者的中间值——
        实测「cap=1 但 tone 说『一到两句』」的那个性格，
        6 条回复里有 1 条写成了 2 句，上限形同虚设。
        """
        for p in ALL:
            if p.max_sentences >= 3:
                continue
            self.assertNotIn("三句", p.tone,
                             f"{p.key} 的上限是 {p.max_sentences} 句，"
                             f"但措辞里说了「三句」")


# ---------------- 状态层 ----------------

class TestPersonaState(unittest.TestCase):

    def test_new_state_defaults_to_default_persona(self):
        self.assertEqual(UserState(user="A").persona, "default")

    def test_from_json_reads_persona(self):
        st = UserState.from_json({"user": "A", "persona": "energetic"})
        self.assertEqual(st.persona, "energetic")

    def test_from_json_legacy_without_persona(self):
        """老状态文件没有 persona 字段——要退回 default，不能崩。"""
        st = UserState.from_json({"user": "A", "missing_value": 12.0})
        self.assertEqual(st.persona, "default")

    def test_from_json_legacy_picks_pending_weight(self):
        st = UserState.from_json({"user": "A", "missing_value": 12.0})
        self.assertEqual(st.pending_weight, 12.0)

    def test_persona_mult(self):
        """性格影响主动消息的活跃度。"""
        from tc.proactive.gate import ProactiveGate
        self.assertAlmostEqual(
            ProactiveGate._persona_mult(UserState(user="A", persona="cold")), 0.6,
            places=3)
        self.assertAlmostEqual(
            ProactiveGate._persona_mult(UserState(user="A", persona="gentle")), 1.2,
            places=3)

    def test_persona_mult_unknown_is_one(self):
        from tc.proactive.gate import ProactiveGate
        st = UserState(user="A", persona="??")
        self.assertEqual(ProactiveGate._persona_mult(st), 1.0)


# ---------------- 插件层 ----------------

class TestPluginPersona(unittest.TestCase):

    def setUp(self) -> None:
        self.tmp = make_tempdir("persona-")
        self.chair = ThirdChair(target=MockTarget("mock", is_local=True),
                                root=self.tmp)

    def tearDown(self) -> None:
        try:
            self.chair.close()
        except Exception:
            pass
        remove_tempdir(self.tmp)

    def test_list_personas(self):
        self.assertEqual(len(self.chair.list_personas()), len(ALL))

    def test_default_persona(self):
        self.assertEqual(self.chair.persona.key, "default")

    def test_set_persona_persists(self):
        p = self.chair.set_persona("energetic", user="A")
        self.assertEqual(p.key, "energetic")
        self.assertEqual(self.chair.persona.key, "energetic")
        st = self.chair.states.load("A")
        self.assertEqual(st.persona, "energetic")

    def test_set_persona_unknown_raises(self):
        """认不出的 key 必须报错，不能静默变成默认。"""
        with self.assertRaises(KeyError):
            self.chair.set_persona("根本不存在", user="A")
        self.assertEqual(self.chair.persona.key, "default")

    def test_set_persona_accepts_old_keys(self):
        """老 key 也能切（升级无感）。"""
        p = self.chair.set_persona("warm", user="A")
        self.assertEqual(p.key, "gentle")

    def test_set_persona_is_per_user(self):
        self.chair.set_persona("energetic", user="A")
        self.chair.set_persona("cold", user="B")
        self.assertEqual(self.chair.states.load("A").persona, "energetic")
        self.assertEqual(self.chair.states.load("B").persona, "cold")

    def test_switch_back_to_default(self):
        self.chair.set_persona("sharp", user="A")
        self.chair.set_persona("default", user="A")
        self.assertEqual(self.chair.persona.key, "default")


# ---------------- 接线层（关键） ----------------

class TestPersonaInjection(unittest.TestCase):
    """性格必须真的进到「发出去的那份请求」里。

    这一层是最容易假通过的地方：
    personality.py 写得很漂亮，但只要 orchestrator 忘了调用
    apply_to_prompt / apply_to_schema，切了跟没切一样。
    """

    def setUp(self) -> None:
        self.tmp = make_tempdir("persona-inject-")
        self.target = SpyTarget("mock", is_local=True)
        self.chair = ThirdChair(target=self.target, root=self.tmp)

    def tearDown(self) -> None:
        try:
            self.chair.close()
        except Exception:
            pass
        remove_tempdir(self.tmp)

    def _reply(self, persona: str | None) -> None:
        if persona:
            self.chair.set_persona(persona, user="A")
        self.chair.chat("今天好累啊", user="A")

    def test_default_sends_plain_system_prompt(self):
        """default 不该多注入一个字。"""
        self._reply(None)
        for s in self.target.system_prompts():
            self.assertNotIn("【性格：", s)

    def test_persona_block_reaches_the_model(self):
        self._reply("gentle")
        prompts = self.target.system_prompts()
        self.assertTrue(prompts, "一次模型调用都没有")
        self.assertTrue(any("【性格：温柔体贴】" in s for s in prompts),
                        f"性格块没进到系统提示：{prompts}")

    def test_guard_reaches_the_model(self):
        """边界必须进到系统提示——模型那一侧的防线。"""
        self._reply("gentle")
        prompts = self.target.system_prompts()
        self.assertTrue(any(get("gentle").guard in s for s in prompts),
                        f"边界没进到系统提示：{prompts}")

    def test_sentence_cap_reaches_the_submit_schema(self):
        """句数上限要出现在 submit 工具的 schema 里。"""
        self._reply("cold")
        schemas = self.target.submit_tools()
        self.assertTrue(schemas, "没找到 submit 工具")
        descs = [s.get("properties", {}).get("reply", {}).get("description", "")
                 for s in schemas]
        self.assertTrue(any("最多 1 句" in d for d in descs),
                        f"句数上限没进到 schema：{descs}")

    def _reply_schema(self) -> dict:
        """找出**回复那一次**的 submit schema。

        v4.7 之后每轮并发两个调用，submit 工具也有两个——
        提取器的 schema 里没有 reply 字段。
        """
        for s in reversed(self.target.submit_tools()):
            if "reply" in (s.get("properties") or {}):
                return s
        raise AssertionError("没找到带 reply 字段的 submit schema")

    def _reply_prompt(self, marker: str) -> str:
        """找出**回复那一次**的系统提示词。

        v4.7 之后每轮会并发发两个调用（生成回复 + 提取记忆），
        所以 system_prompts() 里有两个系统提示词——
        取最后一个会拿到提取器的那个。按内容找才稳。
        """
        for s in reversed(self.target.system_prompts()):
            if marker in s:
                return s
        raise AssertionError(
            "没找到含「" + marker + "」的系统提示词：" + str(self.target.system_prompts()))

    def test_switching_changes_what_is_sent(self):
        """同一句话，两个性格 -> 发出去的东西必须不同。"""
        self._reply("cold")
        first = self._reply_prompt("【性格：冷酷】")
        first_schema = self._reply_schema()
        self.target.seen.clear()

        self.chair.set_persona("gentle", user="A")
        self.chair.chat("今天好累啊", user="A")
        second = self._reply_prompt("【性格：温柔体贴】")
        second_schema = self._reply_schema()

        self.assertNotEqual(first, second)
        self.assertIn("【性格：温柔体贴】", second)
        self.assertNotEqual(
            first_schema["properties"]["reply"]["description"],
            second_schema["properties"]["reply"]["description"])

    def test_chat_still_works_after_switch(self):
        """切了之后对话本身不能坏。"""
        self.chair.set_persona("energetic", user="A")
        r = self.chair.chat("今天好累啊", user="A")
        self.assertTrue(r.text)


# ---------------- 锋芒闸门（扩展点） ----------------

class TestSharpGuard(unittest.TestCase):
    """闸门机制本身：毒舌/腹黑下线后，它保留为自定义性格的口子。

    为什么还留着：
        ① 它是「边界可执行化」的基础设施——
           将来任何需要它的性格（或者宿主自己加的性格）能直接用；
        ② 它在编排层正好是一个图节点（v4.4 的图化改造会用到）；
        ③ 它有完整的用例守着，不是没测过的死代码。

    为什么现在的预设都不用它：
        出口审稿与流式输出互斥——审稿没过就不能发，
        而流式一旦发出就撤不回。
        为了两个性格把主路径变复杂不划算。
    """

    def setUp(self) -> None:
        self.tmp = make_tempdir("sharp-guard-")
        self.target = SpyTarget("mock", is_local=True)
        self.chair = ThirdChair(target=self.target, root=self.tmp)
        self.stub = StubCritic()
        self.chair.orchestrator.critic = self.stub
        # 注册一个带锋芒的派生性格，让真实路径能取到它。
        self.custom = with_persona(get("gentle"), key="test_sharp",
                                   sharp=True,
                                   guard="不拿创伤开玩笑；用户撑不住时收起刺。")
        self._saved = dict(BY_KEY)
        BY_KEY[self.custom.key] = self.custom

    def tearDown(self) -> None:
        BY_KEY.clear()
        BY_KEY.update(self._saved)
        try:
            self.chair.close()
        except Exception:
            pass
        remove_tempdir(self.tmp)

    def test_shipped_presets_never_reach_the_gate(self):
        """内置预设不该多付这一次审稿调用。"""
        for key in ("cold", "gentle", "energetic"):
            self.stub.calls.clear()
            self.chair.set_persona(key, user="A")
            self.chair.chat("今天好累啊", user="A")
            self.assertEqual(self.stub.calls, [],
                             f"{key} 不该走审稿闸门")

    def test_non_sharp_persona_does_not_pay_for_the_gate(self):
        """普通性格不该多花那一次往返。"""
        self.chair.set_persona("gentle", user="A")
        self.chair.chat("今天好累啊", user="A")
        self.assertEqual(self.stub.calls, [], "普通性格不该走审稿闸门")

    def test_sharp_persona_goes_through_the_gate(self):
        self.chair.set_persona("test_sharp", user="A")
        self.chair.chat("今天好累啊", user="A")
        self.assertEqual(len(self.stub.calls), 1, "锋芒性格必须过审稿")

    def test_gate_receives_the_persona_guard_as_criteria(self):
        """审稿标准用的是**这个性格的边界**——一处定义，两处使用。"""
        self.chair.set_persona("test_sharp", user="A")
        self.chair.chat("今天好累啊", user="A")
        extra = self.stub.calls[0]["extra"]
        self.assertIn("不拿创伤", extra)
        self.assertEqual(extra, self.custom.guard)

    def test_blocking_review_uses_the_rewrite_when_available(self):
        """能改写就改写，不要整条丢掉。

        丢掉的代价是性格消失：用户切到毒舌，
        结果每三句就冒出一句「行，不逗你了」——
        那还不如不提供这个性格。
        """
        self.chair.orchestrator.critic = StubCritic(
            passes=False, revised="你这反应有点过头了，不过难受就先别硬扛。")
        self.chair.set_persona("test_sharp", user="A")
        r = self.chair.chat("今天好累啊", user="A")
        self.assertEqual(r.text, "你这反应有点过头了，不过难受就先别硬扛。")
        self.assertTrue(r.guarded)
        self.assertIn("已改写", r.guard_reason)

    def test_blocking_without_rewrite_falls_back(self):
        """审稿说不清该怎么改 -> 换固定那句收手话。"""
        self.chair.orchestrator.critic = StubCritic(passes=False, revised=None)
        self.chair.set_persona("test_sharp", user="A")
        r = self.chair.chat("今天好累啊", user="A")
        self.assertEqual(r.text, "行，不逗你了。想说的时候再说。")
        self.assertTrue(r.guarded)

    def test_passing_review_keeps_the_reply(self):
        self.chair.orchestrator.critic = StubCritic(passes=True)
        self.chair.set_persona("test_sharp", user="A")
        r = self.chair.chat("今天好累啊", user="A")
        self.assertNotEqual(r.text, "行，不逗你了。想说的时候再说.")
        self.assertTrue(r.text)

    def test_review_failure_fails_closed(self):
        """审稿跑不起来 -> 也换收手那句。

        这个闸门只给高风险性格用，失败了就该往安全那边倒。
        """
        self.chair.orchestrator.critic = StubCritic(ok=False)
        self.chair.set_persona("test_sharp", user="A")
        r = self.chair.chat("今天好累啊", user="A")
        self.assertEqual(r.text, "行，不逗你了。想说的时候再说。")

    def test_review_exception_fails_closed(self):
        self.chair.orchestrator.critic = StubCritic(raises=True)
        self.chair.set_persona("test_sharp", user="A")
        r = self.chair.chat("今天好累啊", user="A")
        self.assertEqual(r.text, "行，不逗你了。想说的时候再说。")

if __name__ == "__main__":
    unittest.main()
