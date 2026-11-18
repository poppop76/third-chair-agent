# -*- coding: utf-8 -*-
"""性格定制测试。

守护三件事：
    1. 性格是**行为**，不只是措辞——句数上限、追问、emoji 必须真的进到生成里；
    2. 切换**持久化**，且认不出的 key 会报错（不静默退回默认）；
    3. 默认性格 = 产品本来的样子（不注入任何东西）。

为什么第 1 条要用「看发出去的提示词和 schema」来测：
    性格最终是通过系统提示 + submit 工具的 schema 传给模型的。
    直接断言模型输出内容，测的是模型今天心情好不好；
    断言「发出去的那份东西变了」，测的才是接线有没有接对。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

from helpers import ROOT, make_tempdir, remove_tempdir  # noqa: F401

sys.path.insert(0, str(ROOT / "src"))

from tc.llm.providers.base import MockTarget          # noqa: E402
from tc.personality import (                           # noqa: E402
    ALL, BY_KEY, DEFAULT, get, with_persona,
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
        self.assertEqual(get("  WARM  ").key, "warm")

    def test_default_has_no_tone(self):
        """default = 产品本来的样子，所以不注入任何东西。"""
        self.assertEqual(DEFAULT.tone, "")
        self.assertEqual(DEFAULT.prompt_block(), "")
        self.assertEqual(DEFAULT.apply_to_prompt("BASE"), "BASE")

    def test_all_keys_unique(self):
        keys = [p.key for p in ALL]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(set(keys), set(BY_KEY))

    def test_prompt_block_contains_name_and_tone(self):
        p = get("warm")
        block = p.prompt_block()
        self.assertIn(p.name, block)
        self.assertIn(p.tone, block)

    def test_prompt_block_encodes_behaviour_flags(self):
        """「不要追问」/「不用 emoji」必须写进提示词。

        这些是模型只能靠文字知道的约束，schema 里没有对应字段。
        """
        self.assertIn("不要追问", get("restrained").prompt_block())
        self.assertIn("不要用 emoji", get("restrained").prompt_block())
        self.assertIn("可以偶尔用一个 emoji", get("playful").prompt_block())

    def test_apply_to_prompt_keeps_base(self):
        p = get("warm")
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
        out = get("restrained").apply_to_schema(base)
        desc = out["properties"]["reply"]["description"]
        self.assertIn("最多 1 句", desc)
        self.assertIn("最多 3 句", get("warm").apply_to_schema(base)["properties"]["reply"]["description"])

    def test_apply_to_schema_does_not_mutate_base(self):
        """不能就地改 base——base 是模块级常量，被改了就是全局事故。"""
        base = {"type": "object",
                "properties": {"reply": {"type": "string", "description": "原描述"}}}
        before = str(base)
        get("restrained").apply_to_schema(base)
        self.assertEqual(str(base), before)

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

    def test_restrained_warm_tone_matches_its_cap(self):
        p = get("restrained_warm")
        self.assertEqual(p.max_sentences, 1)
        self.assertNotIn("两句", p.tone)
        self.assertIn("一句话说完", p.tone)

    def test_playful_tone_matches_its_cap(self):
        p = get("playful")
        self.assertEqual(p.max_sentences, 2)
        self.assertIn("最多两句", p.tone)

    def test_with_persona_derives(self):
        p = with_persona(get("warm"), max_sentences=1)
        self.assertEqual(p.max_sentences, 1)
        self.assertEqual(p.key, "warm")


# ---------------- 状态层 ----------------

class TestPersonaState(unittest.TestCase):

    def test_new_state_defaults_to_default_persona(self):
        self.assertEqual(UserState(user="A").persona, "default")

    def test_from_json_reads_persona(self):
        st = UserState.from_json({"user": "A", "persona": "playful"})
        self.assertEqual(st.persona, "playful")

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
        st = UserState(user="A", persona="restrained")
        self.assertAlmostEqual(ProactiveGate._persona_mult(st), 0.6, places=3)
        st2 = UserState(user="A", persona="warm")
        self.assertAlmostEqual(ProactiveGate._persona_mult(st2), 1.2, places=3)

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
        p = self.chair.set_persona("playful", user="A")
        self.assertEqual(p.key, "playful")
        self.assertEqual(self.chair.persona.key, "playful")
        # 落盘了（重新 load 还在）
        st = self.chair.states.load("A")
        self.assertEqual(st.persona, "playful")

    def test_set_persona_unknown_raises(self):
        """认不出的 key 必须报错，不能静默变成默认。"""
        with self.assertRaises(KeyError):
            self.chair.set_persona("根本不存在", user="A")
        self.assertEqual(self.chair.persona.key, "default")

    def test_set_persona_is_per_user(self):
        self.chair.set_persona("playful", user="A")
        self.chair.set_persona("restrained", user="B")
        self.assertEqual(self.chair.states.load("A").persona, "playful")
        self.assertEqual(self.chair.states.load("B").persona, "restrained")

    def test_switch_back_to_default(self):
        self.chair.set_persona("playful", user="A")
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
        self._reply("warm")
        prompts = self.target.system_prompts()
        self.assertTrue(prompts, "一次模型调用都没有")
        self.assertTrue(any("【性格：温软】" in s for s in prompts),
                        f"性格块没进到系统提示：{prompts}")

    def test_sentence_cap_reaches_the_submit_schema(self):
        """句数上限要出现在 submit 工具的 schema 里。"""
        self._reply("restrained")
        schemas = self.target.submit_tools()
        self.assertTrue(schemas, "没找到 submit 工具")
        descs = [s.get("properties", {}).get("reply", {}).get("description", "")
                 for s in schemas]
        self.assertTrue(any("最多 1 句" in d for d in descs),
                        f"句数上限没进到 schema：{descs}")

    def test_switching_changes_what_is_sent(self):
        """同一句话，两个性格 -> 发出去的东西必须不同。"""
        self._reply("restrained")
        first = self.target.system_prompts()[-1]
        first_schema = self.target.submit_tools()[-1]
        self.target.seen.clear()

        self.chair.set_persona("warm", user="A")
        self.chair.chat("今天好累啊", user="A")
        second = self.target.system_prompts()[-1]
        second_schema = self.target.submit_tools()[-1]

        self.assertNotEqual(first, second)
        self.assertIn("【性格：温软】", second)
        self.assertNotEqual(
            first_schema["properties"]["reply"]["description"],
            second_schema["properties"]["reply"]["description"])

    def test_chat_still_works_after_switch(self):
        """切了之后对话本身不能坏。"""
        self.chair.set_persona("playful", user="A")
        r = self.chair.chat("今天好累啊", user="A")
        self.assertTrue(r.text)


if __name__ == "__main__":
    unittest.main()
