# -*- coding: utf-8 -*-
"""@ 唤起的用例。

这一组守的是一条产品行为：
    在群聊里，AI 只是一个**在场**的人。
    被 @ 唤起 -> 该回应；没被 @ -> **不该插话**。
判定在代码里做，不交给模型。
"""

from __future__ import annotations
import sys
from pathlib import Path

import unittest

# 测试目录要在路径上：这样按模块名跑（python -m unittest tests.test_x）
# 也能 import 到 helpers——两种跑法都能跑，才不会有人踩坑。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import ROOT
from tc.llm.providers.base import MockTarget
from tc.plugin import Mention, MentionSpec, ThirdChair


class TestMentionDetection(unittest.TestCase):
    """唤起判定：@名字、别名；像邮箱的不算。"""

    def setUp(self):
        self.spec = MentionSpec(names=("第三把椅子",), aliases=("小椅",))

    def test_addressed(self):
        m = self.spec.detect("@第三把椅子 今天做了红烧肉")
        self.assertTrue(m.matched)
        self.assertEqual(m.name, "第三把椅子")
        self.assertEqual(m.text, "今天做了红烧肉")

    def test_not_addressed(self):
        m = self.spec.detect("今天做了红烧肉")
        self.assertFalse(m.matched)
        self.assertEqual(m.text, "今天做了红烧肉")

    def test_alias(self):
        m = self.spec.detect("@小椅 你在吗")
        self.assertTrue(m.matched)
        self.assertEqual(m.name, "小椅")
        self.assertTrue(m.alias)

    def test_email_like_is_not_a_mention(self):
        """abc@第三把椅子 是邮箱，不是唤起。"""
        self.assertFalse(self.spec.detect("abc@第三把椅子").matched)

    def test_longer_word_is_not_a_mention(self):
        """@第三把椅子们 不是在叫「第三把椅子」。"""
        self.assertFalse(self.spec.detect("@第三把椅子们").matched)

    def test_space_inside_name_is_allowed(self):
        m = self.spec.detect("@第三 把椅子 走")
        self.assertTrue(m.matched)
        self.assertEqual(m.text, "走")

    def test_colon_after_name_is_stripped(self):
        m = self.spec.detect("@第三把椅子：帮我记一下")
        self.assertTrue(m.matched)
        self.assertEqual(m.text, "帮我记一下")

    def test_mid_message_mention_keeps_the_rest(self):
        m = self.spec.detect("我们明天去美术馆吧，@第三把椅子 记得提醒我")
        self.assertTrue(m.matched)
        self.assertIn("美术馆", m.text)
        self.assertIn("提醒我", m.text)
        self.assertNotIn("@", m.text)

    def test_empty_body(self):
        m = self.spec.detect("@第三把椅子")
        self.assertTrue(m.matched)
        self.assertEqual(m.text, "")

    def test_mention_result_is_truthy(self):
        self.assertTrue(self.spec.detect("@第三把椅子"))
        self.assertFalse(self.spec.detect("你好"))


class TestChairInvocation(unittest.TestCase):
    """被叫到才回答；@要从正文里摘掉。"""

    def setUp(self):
        self.chair = ThirdChair(target=MockTarget("mock", is_local=True),
                                name="第三把椅子", aliases=("小椅",))

    def tearDown(self):
        self.chair.close()

    def test_is_addressed(self):
        self.assertTrue(self.chair.is_addressed("@第三把椅子 在吗"))
        self.assertFalse(self.chair.is_addressed("在吗"))

    def test_observe_returns_none_when_not_addressed(self):
        """没被 @ 就不插话——这是群聊里最重要的一条。"""
        self.assertIsNone(self.chair.observe("在吗"))

    def test_observe_answers_when_addressed(self):
        reply = self.chair.observe("@第三把椅子 在吗")
        self.assertIsNotNone(reply)
        self.assertTrue(reply.addressed)
        self.assertEqual(reply.mention_name, "第三把椅子")

    def test_chat_strips_the_mention(self):
        """模型不该看到「@第三把椅子」这几个字。"""
        reply = self.chair.chat("@第三把椅子 今天做了红烧肉")
        self.assertTrue(reply.addressed)
        # 回复里不该出现称呼本身
        self.assertNotIn("@第三把椅子", reply.text)

    def test_dispatch_not_addressed(self):
        r = self.chair.dispatch("今天做了红烧肉")
        self.assertEqual(r.kind, "not_addressed")
        self.assertFalse(r.ok)
        self.assertFalse(r.addressed)

    def test_dispatch_chat(self):
        r = self.chair.dispatch("@第三把椅子 今天做了红烧肉")
        self.assertEqual(r.kind, "chat")
        self.assertTrue(r.ok)

    def test_dispatch_remember(self):
        r = self.chair.dispatch("@第三把椅子 记一下 11 月 20 号一起看展")
        self.assertEqual(r.kind, "memory")
        self.assertTrue(r.ok, r.message)

    def test_dispatch_forget_when_nothing_matches(self):
        r = self.chair.dispatch("@第三把椅子 忘一下 根本没有这件事")
        self.assertEqual(r.kind, "forget")
        self.assertFalse(r.ok)

    def test_dispatch_translate_without_session(self):
        r = self.chair.dispatch("@第三把椅子 翻译")
        self.assertEqual(r.kind, "translate")
        self.assertFalse(r.ok)

    def test_custom_name(self):
        chair = ThirdChair(target=MockTarget("mock", is_local=True),
                           name="小椅")
        self.assertTrue(chair.is_addressed("@小椅 在吗"))
        self.assertFalse(chair.is_addressed("@第三把椅子 在吗"))
        chair.close()


if __name__ == "__main__":
    unittest.main()
