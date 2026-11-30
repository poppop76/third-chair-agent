# -*- coding: utf-8 -*-
"""记忆判定（MemoryDecider）：这句话值不值得记住、是什么类型、关于谁。

这一层替代的是旧版的正则词表——旧版用一条正则把「你好/嗯/好的/谢谢…」
挡掉，再按类型加几条长度门槛。换成模型之后，
「挡不住」和「误伤」两类问题都解决了，
但**新的**风险也来了：模型也会说反话、也会填出自相矛盾的字段。

这组用例守三件事：
    1. **自相矛盾要由代码纠正**：worth=true 而 content 为空，
       这条记忆等于没记——判定层必须把它按「不值得记」处理，
       而不是把矛盾原样放行。
    2. **scope 由代码裁决**：模型只能「建议」，不能「指定」——
       所以 schema 里根本不该有 scope 字段。
    3. **字段类型脏了要丢掉**：模型有时把数组字段回成一个字符串，
       清洗层会把整个字段丢掉；所以 topic 用字符串收、自己拆。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from tc.agent.channel import ChannelResult        # noqa: E402
from tc.agent.memory import (                     # noqa: E402
    FACT_SCHEMA, FactDecision, MemoryDecider, _split_topics,
)


class _FakeChannel:
    """记录调用并返回固定结果的假通道。"""

    def __init__(self, data=None, *, ok=True, reason=""):
        self.data = data
        self.ok = ok
        self.reason = reason
        self.calls: list[dict] = []

    def submit(self, messages, *, schema=None, purpose="chat",
               temperature=0.35, max_tokens=800, ctx=None, target=None):
        self.calls.append({"messages": list(messages), "purpose": purpose,
                           "temperature": temperature, "max_tokens": max_tokens,
                           "ctx": ctx})
        if not self.ok:
            return ChannelResult(ok=False, reason=self.reason)
        return ChannelResult(data=self.data, ok=True)


def _decider(data=None, **kw):
    ch = _FakeChannel(data, **kw)
    return MemoryDecider(None, channel=ch), ch


class TestSelfContradiction(unittest.TestCase):
    """自相矛盾由代码纠正，不放行。"""

    def test_worth_true_with_empty_content_is_forced_to_false(self):
        """worth=true 而 content 为空 = 这条记忆等于没记。

        项目里认定的最糟失败是「嘴上答应、实际没记」，
        而这里就是那个矛盾的源头——判定层放行它，
        后面就会存下一条空记忆，用户回头查却什么都没有。
        """
        d, _ = _decider({"worth": True, "type": "约定",
                         "content": "   ", "reason": "重要"})
        res = d.decide("我们约好下周去")
        self.assertTrue(res.ok)
        self.assertFalse(res.worth, "内容为空的「值得记」必须按不值得记处理")

    def test_worth_true_with_content_is_kept(self):
        d, _ = _decider({"worth": True, "type": "约定",
                         "content": "下周三一起去看展"})
        res = d.decide("我们约好下周去")
        self.assertTrue(res.worth)
        self.assertEqual(res.content, "下周三一起去看展")

    def test_content_is_stripped(self):
        d, _ = _decider({"worth": True, "type": "偏好",
                         "content": "  怕猫  "})
        res = d.decide("我怕猫")
        self.assertEqual(res.content, "怕猫")


class TestSubject(unittest.TestCase):
    """身份归一化：A / B，不能是别的。"""

    def test_lowercase_is_uppercased(self):
        d, _ = _decider({"worth": True, "type": "偏好", "content": "x",
                         "subject": "a"})
        self.assertEqual(d.decide("x").subject, "A")

    def test_only_the_first_character_is_kept(self):
        d, _ = _decider({"worth": True, "type": "偏好", "content": "x",
                         "subject": "AB"})
        self.assertEqual(d.decide("x").subject, "A")

    def test_empty_subject_is_allowed(self):
        """双方的事没有单一主体——空是合法的。"""
        d, _ = _decider({"worth": True, "type": "约定", "content": "x",
                         "subject": ""})
        self.assertEqual(d.decide("x").subject, "")

    def test_whitespace_is_trimmed(self):
        d, _ = _decider({"worth": True, "type": "偏好", "content": "x",
                         "subject": "  b  "})
        self.assertEqual(d.decide("x").subject, "B")


class TestTopics(unittest.TestCase):
    """话题标签：字符串收、自己拆。"""

    def test_topics_are_split_on_chinese_comma(self):
        d, _ = _decider({"worth": True, "type": "情绪", "content": "x",
                         "topic": "工作压力、失眠"})
        self.assertEqual(d.decide("x").topic, ["工作压力", "失眠"])

    def test_topics_are_split_on_english_comma(self):
        d, _ = _decider({"worth": True, "type": "情绪", "content": "x",
                         "topic": "工作压力,失眠"})
        self.assertEqual(d.decide("x").topic, ["工作压力", "失眠"])

    def test_topics_are_deduplicated(self):
        d, _ = _decider({"worth": True, "type": "情绪", "content": "x",
                         "topic": "工作压力、工作压力"})
        self.assertEqual(d.decide("x").topic, ["工作压力"])

    def test_topics_are_capped_at_four(self):
        d, _ = _decider({"worth": True, "type": "情绪", "content": "x",
                         "topic": "a、b、c、d、e、f"})
        self.assertEqual(len(d.decide("x").topic), 4)

    def test_empty_topic_yields_no_tags(self):
        d, _ = _decider({"worth": True, "type": "情绪", "content": "x",
                         "topic": ""})
        self.assertEqual(d.decide("x").topic, [])

    def test_split_topics_helper_handles_none(self):
        self.assertEqual(_split_topics(None), [])

    def test_split_topics_helper_keeps_order(self):
        self.assertEqual(_split_topics("工作压力、失眠"),
                         ["工作压力", "失眠"])


class TestFailure(unittest.TestCase):
    """判定不可用时，按「不值得记」处理。"""

    def test_channel_failure_yields_a_failed_decision(self):
        d, _ = _decider(None, ok=False, reason="调用失败")
        res = d.decide("x")
        self.assertFalse(res.ok)
        self.assertFalse(res.worth)

    def test_failure_does_not_raise(self):
        """判定失败不该把整轮对话带崩。"""
        d, _ = _decider(None, ok=False, reason="调用失败")
        res = d.decide("x")
        self.assertTrue(res.reason)


class TestSchemaContract(unittest.TestCase):
    """schema 的约定：模型能建议什么，不能指定什么。"""

    def test_schema_has_no_scope_field(self):
        """scope 由写入门禁裁决，模型无权指定（4.5.6）。

        所以 schema 里连这个字段都不该有——
        模型填了也会被清洗层丢掉，但更好的做法是压根不给。
        """
        self.assertNotIn("scope", FACT_SCHEMA["properties"])

    def test_schema_declares_the_six_fact_types(self):
        types = FACT_SCHEMA["properties"]["type"]["enum"]
        self.assertEqual(set(types),
                         {"约定", "计划", "纪念日", "偏好", "事件", "情绪"})

    def test_schema_requires_the_core_fields(self):
        """核心字段必须必填——少了任何一条都该是失败而不是默认值。"""
        required = set(FACT_SCHEMA["required"])
        for field in ("worth", "type", "content", "subject",
                      "event_date", "promote", "reason"):
            self.assertIn(field, required)


class TestCarriedFields(unittest.TestCase):
    """旁路字段要原样带出去：印象、对方的暗示。"""

    def test_impression_fields_are_carried_through(self):
        d, _ = _decider({"worth": True, "type": "情绪", "content": "x",
                         "impression": "似乎不太喜欢被追问",
                         "impression_key": "不喜欢被追问"})
        res = d.decide("x")
        self.assertEqual(res.impression, "似乎不太喜欢被追问")
        self.assertEqual(res.impression_key, "不喜欢被追问")

    def test_hint_fields_are_carried_through(self):
        d, _ = _decider({"worth": True, "type": "情绪", "content": "x",
                         "hint_for_partner": "最近有点想被陪",
                         "hint_kind": "needs_companion"})
        res = d.decide("x")
        self.assertEqual(res.hint_for_partner, "最近有点想被陪")
        self.assertEqual(res.hint_kind, "needs_companion")

    def test_impression_deny_is_carried_through(self):
        """用户的否认优先于模型的观察。"""
        d, _ = _decider({"worth": True, "type": "情绪", "content": "x",
                         "impression_deny": True,
                         "impression_key": "不喜欢被追问"})
        res = d.decide("x")
        self.assertTrue(res.impression_deny)


class TestCallShape(unittest.TestCase):
    """调用的形状：上下文、历史条数、温度。"""

    def test_history_is_limited_to_the_last_three_turns(self):
        """历史太多会让提示词膨胀，也会稀释当下这一句。"""
        d, ch = _decider({"worth": False, "type": "情绪", "content": "",
                          "reason": "闲聊"})
        history = [{"role": "user", "content": f"第{i}句"} for i in range(10)]
        d.decide("这一句", history=history)
        msgs = ch.calls[0]["messages"]
        # 1 条 system + 最多 3 条历史 + 1 条当前
        self.assertLessEqual(len(msgs), 5)
        self.assertEqual(msgs[-1]["content"], "这一句")
        self.assertIn("第9句", "\n".join(str(m["content"]) for m in msgs))

    def test_decision_is_deterministic(self):
        """判定不该有随机性——temperature 必须是 0。"""
        d, ch = _decider({"worth": False, "type": "情绪", "content": "",
                          "reason": "闲聊"})
        d.decide("x")
        self.assertEqual(ch.calls[0]["temperature"], 0.0)

    def test_empty_history_is_fine(self):
        d, ch = _decider({"worth": False, "type": "情绪", "content": "",
                          "reason": "闲聊"})
        d.decide("x")
        msgs = ch.calls[0]["messages"]
        self.assertEqual(len(msgs), 2)
        self.assertEqual(msgs[0]["role"], "system")
        self.assertEqual(msgs[1]["content"], "x")

    def test_max_tokens_has_a_floor(self):
        """推理模型的思维链会吃掉 max_tokens——给小了会被截断在思维链里。"""
        d, ch = _decider({"worth": False, "type": "情绪", "content": "",
                          "reason": "闲聊"})
        d.decide("x")
        self.assertGreaterEqual(ch.calls[0]["max_tokens"], 1000)


if __name__ == "__main__":
    unittest.main()