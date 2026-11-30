# -*- coding: utf-8 -*-
"""日记：写入口 + 视图。

守的是三件事：

    1. **事件不再静默写进去**——AI 觉得发生了什么，先给用户看一张卡片，
       用户改、确认，才落盘。
    2. **「双方都知道」由用户点头**，不由模型判。
       AI 猜不准「你昨天跟她说的那个安排，她知不知道」。
    3. **日记不进检索路径**——它是记忆层里带 confirmed 标记的那部分，
       同一个 MD、同一个索引、同一次检索，
       所以 AI 回答时不会多出一个「先查日记再查记忆」的步骤。
"""

from __future__ import annotations
import sys
from pathlib import Path

import io
import json
import unittest
from contextlib import redirect_stdout

# 测试目录要在路径上：这样按模块名跑（python -m unittest tests.test_x）
# 也能 import 到 helpers——两种跑法都能跑，才不会有人踩坑。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import ROOT, TempAppCase  # noqa: F401
from tc.orchestrator import PendingFact, _FactLike
from tc.plugin import (
    LEVEL_PRIVATE, LEVEL_SHARED, ThirdChair,
)
from tc.plugin.results import PendingMemory
from tc.plugin.storage import InMemoryStorage


class _DiaryTarget:
    """按 schema 分派的假目标：回复说「值得记」，提取给一条事实。"""

    name = "diary"
    is_local = True
    supports_json_schema = True

    def __init__(self, *, worth: bool = True, ftype: str = "事件",
                 content: str = "今天加班到十点，加班费被扣了一半",
                 detail: str = "临时加了个班，赶出来的方案没过"):
        self.worth = worth
        self.ftype = ftype
        self.content = content
        self.detail = detail
        self.calls: list[dict] = []

    @staticmethod
    def _submit(args: dict) -> dict:
        return {"content": "", "usage": {}, "raw": {},
                "tool_calls": [{"id": "c1", "name": "submit",
                                "arguments": json.dumps(args,
                                                       ensure_ascii=False)}]}

    def chat(self, messages, *, schema=None, temperature=0.35, max_tokens=400,
             timeout_s=30.0, purpose="chat", tools=None, tool_choice=None):
        self.calls.append({"messages": messages, "schema": schema})
        props = set((schema or {}).get("properties", {}) or {})
        if not props and tools:
            # agent 循环直接把 submit 工具的声明发过来，
            # schema 不在参数里——从工具声明里读。
            for t in tools:
                fn = t.get("function") or {}
                if fn.get("name") == "submit":
                    params = fn.get("parameters") or {}
                    props = set(params.get("properties") or {})
                    break
        if not props:
            # 能力探测：它只问「你会不会调工具」。
            return self._submit({"value": "ok"})
        args = self._args_for(props)
        res = self._submit(args)
        # 文本协议那条路也要有内容。
        res["content"] = json.dumps(args, ensure_ascii=False)
        return res

    def _args_for(self, props) -> dict:
        # ---- 提取器（fact schema）----
        if "worth" in props:
            return {
                "worth": self.worth, "type": self.ftype,
                "content": self.content, "subject": "",
                "event_date": "", "promote": False, "detail": self.detail,
                "reason": "值得记", "topic": "工作压力",
                "impression": "", "impression_key": "",
                "impression_deny": False, "hint_label": "",
                "hint_for_partner": "",
            }
        # ---- 合并调用（reply schema）----
        if "reply" in props:
            return {
                "reply": "嗯，听着就挺累的。今天是发生了什么吗？",
                "state": "neutral", "wants_continue": True,
                "reply_closing": False, "crisis_risk": "none",
                "addressing_partner": False, "used_hint": False,
                "relay_text": "", "worth_remembering": self.worth,
                "memory_type": self.ftype, "memory_content": self.content,
                "memory_promote": False,
            }
        return {}


def _chair(target) -> ThirdChair:
    return ThirdChair(target=target, storage=InMemoryStorage())


class TestDiaryCard(unittest.TestCase):
    """事件不再静默写进去——先给用户看一张卡片。"""

    def _run(self, target):
        chair = _chair(target)
        self.addCleanup(chair.close)
        reply = chair.chat("今天加班到十点，加班费被扣了一半",
                           user="A", mode="chat")
        return chair, reply

    def test_event_becomes_a_card_not_a_silent_write(self):
        chair, reply = self._run(_DiaryTarget())
        self.assertEqual(len(reply.pending), 1, "事件应该变成一张卡片")
        self.assertEqual(reply.wrote, [], "没确认之前不许写")
        p = reply.pending[0]
        self.assertEqual(p.fact_type, "事件")
        self.assertEqual(p.text, "今天加班到十点，加班费被扣了一半")
        # 级别默认「隐私」
        self.assertEqual(p.level, LEVEL_PRIVATE)

    def test_confirm_writes_to_private_layer_with_the_confirmed_flag(self):
        chair, reply = self._run(_DiaryTarget())
        written = chair.confirm(reply.pending, confirmed=True)
        self.assertEqual(len(written), 1)
        item = written[0]
        self.assertEqual(item.scope, "p_A")
        self.assertTrue(item.confirmed, "确认过的条目要带 confirmed 标记")

    def test_user_can_promote_to_shared(self):
        """「公开」由用户点头，不由模型判。"""
        chair, reply = self._run(_DiaryTarget())
        written = chair.confirm(reply.pending, confirmed=True,
                                level=LEVEL_SHARED)
        self.assertEqual(written[0].scope, "shared")

    def test_user_can_keep_it_private(self):
        """约定类默认提议「公开」，但用户可以改回隐私。"""
        chair, reply = self._run(_DiaryTarget(ftype="约定"))
        self.assertEqual(reply.pending[0].level, LEVEL_SHARED,
                         "约定默认提议公开")
        written = chair.confirm(reply.pending, confirmed=True,
                                level=LEVEL_PRIVATE)
        self.assertEqual(written[0].scope, "p_A")

    def test_user_can_edit_the_text(self):
        chair, reply = self._run(_DiaryTarget())
        written = chair.confirm(reply.pending, confirmed=True,
                                text="今天加班到十点，没加班费")
        self.assertEqual(written[0].text, "今天加班到十点，没加班费")

    def test_user_can_change_the_type(self):
        chair, reply = self._run(_DiaryTarget())
        written = chair.confirm(reply.pending, confirmed=True,
                                fact_type="偏好")
        self.assertEqual(written[0].fact_type, "偏好")

    def test_reject_writes_nothing(self):
        chair, reply = self._run(_DiaryTarget())
        written = chair.confirm(reply.pending, confirmed=False)
        self.assertEqual(written, [])


class TestDiaryView(unittest.TestCase):
    """日记是视图：记忆层里带 confirmed 标记的那部分。"""

    def test_diary_lists_only_confirmed_entries(self):
        chair = _chair(_DiaryTarget())
        self.addCleanup(chair.close)
        reply = chair.chat("今天加班到十点，加班费被扣了一半",
                           user="A", mode="chat")
        self.assertEqual(chair.memory.diary(user="A"), [])
        chair.confirm(reply.pending, confirmed=True)
        d = chair.memory.diary(user="A")
        self.assertEqual(len(d), 1)
        self.assertEqual(d[0].text, "今天加班到十点，加班费被扣了一半")

    def test_diary_entry_is_retrievable_by_the_same_search(self):
        """日记条目**就在同一个索引里**——不多一个检索步骤。"""
        chair = _chair(_DiaryTarget())
        self.addCleanup(chair.close)
        reply = chair.chat("今天加班到十点，加班费被扣了一半",
                           user="A", mode="chat")
        chair.confirm(reply.pending, confirmed=True)
        ctx = chair.context(user="A", mode="chat")
        hits = chair.storage.search("加班费", ctx)
        self.assertTrue([h for h in hits if "加班费" in h.text],
                        "确认过的日记条目要能被同一次检索命中")

    def test_diary_entry_can_be_edited_and_deleted(self):
        chair = _chair(_DiaryTarget())
        self.addCleanup(chair.close)
        reply = chair.chat("今天加班到十点，加班费被扣了一半",
                           user="A", mode="chat")
        written = chair.confirm(reply.pending, confirmed=True)
        h = written[0].content_hash
        self.assertTrue(chair.memory.edit_entry("p_A", h, "改成这样"))
        d = chair.memory.diary(user="A")
        self.assertEqual([i.text for i in d], ["改成这样"])
        self.assertTrue(chair.memory.forget_entry("p_A",
                                                   d[0].content_hash))
        self.assertEqual(chair.memory.diary(user="A"), [])


class _NoUI:
    """不出字符的假动效。"""

    enabled = False

    def start(self):
        pass

    def stop(self):
        pass

    def set_phase(self, phase):
        pass

    def handle_event(self, event):
        pass


class TestDiaryCLI(TempAppCase):
    """终端上的日记卡片与命令。"""

    def _cli(self):
        from tc.cli import Repl
        return Repl(self.app, ui=_NoUI())

    def _pending(self, *, text="今天加班到十点", ftype="事件",
                 level=LEVEL_PRIVATE):
        fact = _FactLike({"type": ftype, "subject": "", "promote": False,
                           "relay": ""}, text)
        pf = PendingFact(fact=fact, scope="p_A", text=text, fact_type=ftype,
                         level=level)
        return PendingMemory(text=text, scope="p_A", fact_type=ftype,
                             level=level, _pending=pf)

    def test_card_shows_level_type_and_event(self):
        """卡片上就三格：级别 / 性质 / 事件。"""
        cli = self._cli()
        cli.pending = [self._pending()]
        buf = io.StringIO()
        with redirect_stdout(buf):
            cli._say_card()
        out = buf.getvalue()
        self.assertIn("级别", out)
        self.assertIn("隐私", out)
        self.assertIn("性质", out)
        self.assertIn("事件", out)
        self.assertIn("今天加班到十点", out)
        # 级别那一格要写清「这一档意味着什么」
        self.assertIn("只有你看得见", out)

    def test_confirm_yes_shared_writes_to_shared(self):
        cli = self._cli()
        cli.pending = [self._pending()]
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli._confirm("yes shared")
        self.assertEqual(code, 0)
        d = self.app.chair.memory.diary(user="A")
        self.assertEqual(len(d), 1)
        self.assertEqual(d[0].scope, "shared")

    def test_confirm_yes_private_keeps_it_local(self):
        cli = self._cli()
        cli.pending = [self._pending(ftype="约定", level=LEVEL_SHARED)]
        buf = io.StringIO()
        with redirect_stdout(buf):
            cli._confirm("yes private")
        d = self.app.chair.memory.diary(user="A")
        self.assertEqual(len(d), 1)
        self.assertEqual(d[0].scope, "p_A")

    def test_confirm_with_text_replaces_the_content(self):
        cli = self._cli()
        cli.pending = [self._pending()]
        buf = io.StringIO()
        with redirect_stdout(buf):
            cli._confirm("yes --text 今天加班到十点，没加班费")
        d = self.app.chair.memory.diary(user="A")
        self.assertEqual([i.text for i in d], ["今天加班到十点，没加班费"])

    def test_confirm_no_writes_nothing(self):
        cli = self._cli()
        cli.pending = [self._pending()]
        buf = io.StringIO()
        with redirect_stdout(buf):
            cli._confirm("no")
        self.assertEqual(self.app.chair.memory.diary(user="A"), [])

    def test_diary_command_lists_entries(self):
        cli = self._cli()
        cli.pending = [self._pending()]
        buf = io.StringIO()
        with redirect_stdout(buf):
            cli._confirm("yes")
            cli._diary("")
        out = buf.getvalue()
        self.assertIn("今天加班到十点", out)
        self.assertIn("/diary edit", out)


if __name__ == "__main__":
    unittest.main()
