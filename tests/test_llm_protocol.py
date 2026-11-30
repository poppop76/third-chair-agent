# -*- coding: utf-8 -*-
"""结构化输出的解析：JSON / 行式协议 / 类型不匹配时的行为。

这些用例守护的是一条真实事故：模型把提示词里的说明当输出回显，
"exit_intent: 是否表达了…" 被当成 True，情绪判定从此误判成「用户想结束对话」。
"""

from __future__ import annotations
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import unittest

from tc.llm.protocol import (
    coerce_to_schema, nested, parse_kv_lines, strip_think,
)


JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "valence": {"type": "number"},
        "intensity": {"type": "number"},
        "wants_continue": {"type": "boolean"},
        "exit_intent": {"type": "boolean"},
        "addressing_partner": {"type": "boolean"},
    },
    "required": ["valence", "intensity", "wants_continue", "exit_intent",
                 "addressing_partner"],
}

REPLY_SCHEMA = {
    "type": "object",
    "properties": {
        "reply": {"type": "string"},
        "valence": {"type": "number"},
        "intensity": {"type": "number"},
        "wants_continue": {"type": "boolean"},
        "exit_intent": {"type": "boolean"},
        "addressing_partner": {"type": "boolean"},
    },
}

TRANSLATE_SCHEMA = {
    "type": "object",
    "properties": {
        "A": {"type": "object",
              "properties": {"feeling": {"type": "string"},
                             "need": {"type": "string"}},
              "required": ["feeling", "need"]},
        "B": {"type": "object",
              "properties": {"feeling": {"type": "string"},
                             "need": {"type": "string"}},
              "required": ["feeling", "need"]},
    },
}


class TestCoerce(unittest.TestCase):
    """类型清洗：转不了就丢掉，绝不猜。"""

    def test_keeps_correct_types(self):
        out = coerce_to_schema(
            {"valence": -0.3, "intensity": 0.4, "wants_continue": True,
             "exit_intent": False, "addressing_partner": False},
            JUDGE_SCHEMA)
        self.assertEqual(out["valence"], -0.3)
        self.assertIs(out["wants_continue"], True)

    def test_drops_non_boolean_text_instead_of_guessing_true(self):
        """回显的提示词说明不能被读成布尔值。"""
        out = coerce_to_schema(
            {"exit_intent": "是否表达了「不想说了 / 别理我」这类停止意图。"},
            JUDGE_SCHEMA)
        self.assertNotIn("exit_intent", out)

    def test_drops_range_text_instead_of_taking_first_number(self):
        """'0..1，越高越激烈' 不能变成 0。"""
        out = coerce_to_schema({"intensity": "0..1，越高越激烈。"}, JUDGE_SCHEMA)
        self.assertNotIn("intensity", out)

    def test_string_numbers_are_coerced(self):
        out = coerce_to_schema({"valence": "-0.3"}, JUDGE_SCHEMA)
        self.assertEqual(out["valence"], -0.3)

    def test_unknown_keys_are_dropped(self):
        out = coerce_to_schema({"exit_intent": True, "reasoning": "随便说说"},
                                JUDGE_SCHEMA)
        self.assertNotIn("reasoning", out)

    def test_nested_objects(self):
        out = coerce_to_schema(
            {"A": {"feeling": "有点委屈", "need": "想被听见"}}, TRANSLATE_SCHEMA)
        self.assertEqual(out["A"]["feeling"], "有点委屈")

    def test_nan_and_inf_are_rejected(self):
        out = coerce_to_schema({"valence": float("nan")}, JUDGE_SCHEMA)
        self.assertNotIn("valence", out)


class TestLineProtocol(unittest.TestCase):
    """行式协议：点号键、只认允许的键、思维链要剥掉。"""

    def test_parses_dotted_keys(self):
        lines = parse_kv_lines(
            "A.feeling: 听起来有点委屈\nA.need: 想被认真听见")
        self.assertEqual(lines["A.feeling"], "听起来有点委屈")

    def test_filters_by_allowed_keys(self):
        lines = parse_kv_lines(
            "A.feeling: x\n结论: 我觉得都是对方的错",
            allowed={"A.feeling"})
        self.assertEqual(lines, {"A.feeling": "x"})

    def test_strips_think_block(self):
        text = "<think>模型在思考 exit_intent: yes</think>\nvalence: -0.3"
        self.assertNotIn("think", strip_think(text))
        self.assertEqual(parse_kv_lines(text)["valence"], "-0.3")

    def test_strips_think_with_odd_closing_tag(self):
        # 实测漏掉过：MiniMax 偶尔把闭合标签写成带 mm: 前缀、
        # 还夹一个零宽字符的样子。用户会直接看到这串东西。
        zw = chr(0x200B)
        text = ("先说是什么事。" + "</" + zw + "mm:think>我先不急着给答案")
        out = strip_think(text)
        self.assertNotIn("think", out)
        self.assertNotIn("mm:think", out)
        self.assertIn("先说是什么事", out)

    def test_strips_standalone_closing_tag(self):
        text = "</think>你先把事情说清楚。"
        out = strip_think(text)
        self.assertNotIn("think", out)
        self.assertIn("你先把事情说清楚", out)
    def test_nested_roundtrip(self):
        lines = parse_kv_lines("A.feeling: x\nB.need: y")
        self.assertEqual(nested(lines),
                         {"A": {"feeling": "x"}, "B": {"need": "y"}})


class TestClientParse(unittest.TestCase):
    """Client._parse 的整体行为。"""

    def _parse(self, content, schema):
        from tc.llm.client import Client
        return Client._parse(content, schema)

    def test_json_path(self):
        out = self._parse('{"valence": -0.3, "exit_intent": false}', JUDGE_SCHEMA)
        self.assertEqual(out["valence"], -0.3)

    def test_line_protocol_path(self):
        out = self._parse("valence: -0.3\nexit_intent: false", JUDGE_SCHEMA)
        self.assertEqual(out["valence"], -0.3)
        self.assertIs(out["exit_intent"], False)

    def test_echoed_prompt_yields_nothing_usable(self):
        """把提示词里的说明当输出回显时，不能解析出任何布尔值。"""
        echoed = (
            "判断用户这句话的情绪状态。只输出 JSON。\n"
            "valence: -1..1，越负越消极。\n"
            "intensity: 0..1，越高越激烈。\n"
            "wants_continue: 用户还想继续聊吗。\n"
            "exit_intent: 是否表达了「不想说了 / 别理我」这类停止意图。\n"
            "addressing_partner: 这句话是在对伴侣说，还是在自言自语。"
        )
        out = self._parse(echoed, JUDGE_SCHEMA)
        self.assertIn(out, (None, {}), f"回显文本被解析出了字段：{out}")

    def test_translate_line_protocol(self):
        out = self._parse(
            "A.feeling: 听起来有点委屈\nA.need: 想被认真听见\n"
            "B.feeling: 可能有点紧绷\nB.need: 希望别被当成在挑事",
            TRANSLATE_SCHEMA)
        self.assertEqual(out["A"]["feeling"], "听起来有点委屈")
        self.assertEqual(out["B"]["need"], "希望别被当成在挑事")

    def test_think_block_before_lines(self):
        out = self._parse(
            "<think>让我想想 A 和 B 各自在说什么</think>\n"
            "A.feeling: 有点委屈\nA.need: 想被听见\n"
            "B.feeling: 有点紧绷\nB.need: 想被理解",
            TRANSLATE_SCHEMA)
        self.assertEqual(out["A"]["feeling"], "有点委屈")

    def test_empty_content(self):
        self.assertIsNone(self._parse("", JUDGE_SCHEMA))


if __name__ == "__main__":
    unittest.main()
