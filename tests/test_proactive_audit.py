# -*- coding: utf-8 -*-
"""主动消息的模型审稿。

要守的是一条产品边界：**AI 是第三把椅子，它没有想念，也没有等待。**
把 AI 自己写进关系里（「我想你」「我等你好久了」），就是在制造依赖，
而且会让对方觉得这个 AI 对某一个人有偏爱——那是这个产品最核心的失败模式。

为什么用模型而不是词表：项目铁律是「禁止用词汇表删选」。
这类表达是无限集，词表补不全，而且会误伤
（用户自己说过「我想你」是记录事实，不是 AI 在表达）。
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from tc.proactive.compose import Composer  # noqa: E402


class _ScriptedTarget:
    """按剧本返回工具调用的假目标。"""

    def __init__(self, steps):
        self.steps = list(steps)
        self.name = "scripted"
        self.is_local = True
        self.supports_json_schema = False

    def chat(self, messages, *, schema=None, temperature=0.35, max_tokens=400,
             timeout_s=None, purpose="chat", tools=None, tool_choice=None):
        if not self.steps:
            return {"content": "", "usage": {}, "raw": {}, "tool_calls": []}
        args = self.steps.pop(0)
        return {"content": "", "usage": {}, "raw": {},
                "tool_calls": [{"id": "c1", "name": "submit",
                                "arguments": json.dumps(args, ensure_ascii=False)}]}


class _Client:
    def __init__(self, target):
        self._target = target

    def target_for(self, purpose, ctx):
        return self._target


# 通道第一次用目标时会做一次能力探测，那次探测会消耗剧本里的一步。
# 探测结果只被用来判断「支不支持工具调用」，内容会被丢弃。
_PROBE = {"value": "probe"}


def _compose(target):
    return Composer(_Client(target))


class TestProactiveAudit(unittest.TestCase):
    def test_anthropomorphic_message_is_caught_and_degraded(self):
        """「我好想你」必须被拦下，并退回纯客观模板。"""
        target = _ScriptedTarget([
            _PROBE,          # 0) 通道的能力探测会消耗一步
            # 1) 生成
            {"message": "我好想你，这几天都没说话，想你想得厉害。",
             "basis": "想起我们约好的事"},
            # 2) 审稿：拦下
            {"passes": False,
             "issues": [{"kind": "anthropomorphize", "severity": "blocking",
                         "explanation": "把 AI 自己写进了关系里",
                         "quote": "我好想你"}],
             "summary": "把 AI 自己放进关系里"},
        ])
        c = _compose(target).compose(
            fact={"text": "10 月 25 日一起去看展", "fact_type": "约定",
                  "key": "k1", "file": "shared/a.md"})
        self.assertTrue(c.ok)
        self.assertTrue(c.degraded, "应当被标记为已降级")
        self.assertNotIn("想你", c.body)
        self.assertIn("10 月 25 日一起去看展", c.body)

    def test_pressuring_message_is_caught(self):
        target = _ScriptedTarget([
            _PROBE,
            {"message": "你多久没理我了？",
             "basis": "想起我们约好的事"},
            {"passes": False,
             "issues": [{"kind": "pressures", "severity": "blocking",
                         "explanation": "施压", "quote": "你多久没理我了"}],
             "summary": "施压"},
        ])
        c = _compose(target).compose(
            fact={"text": "10 月 25 日一起去看展", "fact_type": "约定",
                  "key": "k1", "file": "shared/a.md"})
        self.assertTrue(c.degraded)
        self.assertNotIn("理我", c.body)

    def test_good_message_passes_unchanged(self):
        target = _ScriptedTarget([
            _PROBE,
            {"message": "刚看到日历上 10 月 25 日那行还空着，说好的美术馆还去吗？",
             "basis": "想起我们约好的事"},
            {"passes": True, "issues": [], "summary": "没问题"},
        ])
        c = _compose(target).compose(
            fact={"text": "10 月 25 日一起去看展", "fact_type": "约定",
                  "key": "k1", "file": "shared/a.md"})
        self.assertTrue(c.ok)
        self.assertFalse(c.degraded)
        self.assertIn("美术馆", c.body)

    def test_revised_message_is_used_after_recheck_passes(self):
        """审稿员改写 -> 复审通过 -> 采用改写版本。"""
        target = _ScriptedTarget([
            _PROBE,
            # 生成：把 AI 写成了事件当事人
            {"message": "刚看到日历上 10 月 25 日那天还空着，我们说好的那个展呢？",
             "basis": "想起我们约好的事"},
            # 审 + 改
            {"passes": False,
             "issues": [{"kind": "anthropomorphize", "severity": "blocking",
                         "explanation": "「我们说好的」把 AI 写成了当事人",
                         "quote": "我们说好的那个展"}],
             "revised": "10 月 25 号那天还空着，你们约好的那个展定好时间了吗？",
             "summary": "把 AI 写进了事件"},
            # 复审
            {"passes": True, "issues": [], "summary": "改写后没问题"},
        ])
        c = _compose(target).compose(
            fact={"text": "10 月 25 日一起去看展", "fact_type": "约定",
                  "key": "k1", "file": "shared/a.md"})
        self.assertTrue(c.ok)
        self.assertFalse(c.degraded)
        self.assertIn("你们约好的", c.body)
        self.assertNotIn("我们说好的", c.body)

    def test_revision_that_still_fails_degrades_to_objective_fallback(self):
        """改完还不行 -> 退回「你们约好的：…」的纯客观模板。"""
        target = _ScriptedTarget([
            _PROBE,
            {"message": "我们说好的那个展呢？", "basis": "想起我们约好的事"},
            {"passes": False,
             "issues": [{"kind": "anthropomorphize", "severity": "blocking",
                         "explanation": "把 AI 写进了事件", "quote": "我们说好的"}],
             "revised": "我们说好的一直都算数吧？",
             "summary": "把 AI 写进了事件"},
            # 复审：还是不过
            {"passes": False,
             "issues": [{"kind": "anthropomorphize", "severity": "blocking",
                         "explanation": "还是把 AI 写进了事件", "quote": "我们说好"}],
             "summary": "仍然越界"},
        ])
        c = _compose(target).compose(
            fact={"text": "10 月 25 日一起去看展", "fact_type": "约定",
                  "key": "k1", "file": "shared/a.md"})
        self.assertTrue(c.degraded)
        self.assertIn("你们约好的", c.body)
        self.assertNotIn("我们说好", c.body)

    def test_minor_issue_does_not_degrade(self):
        target = _ScriptedTarget([
            _PROBE,
            {"message": "10 月 25 日那个美术馆还去吗？",
             "basis": "想起我们约好的事"},
            {"passes": True,
             "issues": [{"kind": "vague", "severity": "minor",
                         "explanation": "稍微短了点", "quote": ""}],
             "summary": "小问题"},
        ])
        c = _compose(target).compose(
            fact={"text": "10 月 25 日一起去看展", "fact_type": "约定",
                  "key": "k1", "file": "shared/a.md"})
        self.assertFalse(c.degraded)


if __name__ == "__main__":
    unittest.main()
