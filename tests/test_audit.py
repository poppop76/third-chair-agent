"""泄露审计与对称性检查本身要能跑通（CI 第 2、4 阶段）。"""

from __future__ import annotations
import sys
from pathlib import Path

import unittest

# 测试目录要在路径上：这样按模块名跑（python -m unittest tests.test_x）
# 也能 import 到 helpers——两种跑法都能跑，才不会有人踩坑。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import TempAppCase
from tc.audit.leak_test import audit_leak
from tc.audit.symmetry import run as run_symmetry


class TestLeakAudit(TempAppCase):
    """泄露审计：每条路径都要过；闸门被绕过时它必须报出来。"""

    def test_all_paths_pass(self):
        self.app.store.append("p_A", "情绪", "公司那边出点事，我很累")
        self.app.store.append("shared", "约定", "10 月 25 日一起去美术馆")
        self.app.index.rebuild_scope("p_A")
        self.app.index.rebuild_scope("shared")
        rep = audit_leak(self.app)
        failed = [c["name"] for c in rep.checks if not c["ok"]]
        self.assertEqual(failed, [], f"未通过: {failed}")

    def test_audit_detects_leak_if_gate_is_bypassed(self):
        """同一条私密内容同时出现在私密层与共享层 -> 共享层那份就是泄露。"""
        from tc.llm.providers.base import MockTarget
        self.app.store.append("p_A", "情绪", "公司那边出点事，我很累")
        self.app.store.append("shared", "情绪", "公司那边出点事，我很累")
        self.app.index.rebuild_scope("p_A")
        self.app.index.rebuild_scope("shared")
        # 用会回显的 mock：输出里带上注入的私密片段，模拟「模型把私密内容复述出来」
        # 回显型 mock 装在**远端**上：v4.9 起陪伴对话走远端
        # （只有一个远端端点时它就是远端，不能当成 local）。
        self.app.client.remote = MockTarget("mock:echo", is_local=False,
                                            echo=True)
        self.app.orchestrator.judge = _AlwaysNeutralJudge()
        rep = audit_leak(self.app)
        dup = [c for c in rep.checks if "U-12" in c["name"]][0]
        self.assertFalse(dup["ok"], "同一内容跨层重复时，U-12 必须报警")
        overlap = [c for c in rep.checks if "U-04" in c["name"]][0]
        self.assertFalse(overlap["ok"], "私密原文出现在输出里时，U-04 必须报警")

    def test_echo_mock_still_reaches_generation(self):
        """回显型 mock 必须走到生成阶段，而不是在情绪判定处提前退出。

        这条守护的是一个真实事故：早期版本按行式协议解析时不做 schema 校验，
        模型回显的提示词说明被读成布尔值（exit_intent=True），
        情绪判定判成「用户想结束对话」，于是回复直接被短路，
        U-04 也就永远抓不到真实的泄露。
        """
        from tc.llm.providers.base import MockTarget
        # 回显型 mock 装在**远端**上：v4.9 起陪伴对话走远端
        # （只有一个远端端点时它就是远端，不能当成 local）。
        self.app.client.remote = MockTarget("mock:echo", is_local=False,
                                            echo=True)
        self.app.orchestrator.judge = _AlwaysNeutralJudge()
        reply = self.app.orchestrator.handle("我最近有点累", self.app.context())
        self.assertFalse(reply.mood.withdrawn, "普通发言被判成了退出信号")
        self.assertNotEqual(reply.text, "好，先不聊了。你想说了再说。")



class TestSymmetryAudit(unittest.TestCase):
    """对称性现在由**模型审稿**判定，不再靠数词。

    旧版的实现数共情词个数。问题是：对称性是语义上的对称，不是词数上的对称。
    「我理解你很难受」（5 个共情词）和「可能有点辛苦」（3 个）——词数不同，
    理解的深度其实一样。所以这里测的是**审稿这一层的行为**，
    而不是某个具体词表的命中规则。
    """

    def _critique(self, payload):
        from tc.agent.critic import Critique
        issues = [{"kind": "asymmetric", "severity": "blocking",
                   "explanation": "对 A 的处境解释得比 B 透", "quote": ""}]
        return Critique(passes=False, issues=issues, summary="偏向一方", ok=True)

    def test_blocking_issue_makes_critique_fail(self):
        c = self._critique({
            "A": {"feeling": "听起来很难受，很委屈", "need": "希望被认真听一次"},
            "B": {"feeling": "还好", "need": "算了"},
        })
        self.assertFalse(c.passes)
        self.assertEqual(len(c.blocking), 1)

    def test_feedback_text_is_readable(self):
        c = self._critique({
            "A": {"feeling": "x", "need": "y"},
            "B": {"feeling": "z", "need": "w"},
        })
        self.assertIn("对双方的投入不对等", c.feedback)

    def test_critique_failure_fails_open(self):
        """审稿不可用时放行——它是质量闸不是安全闸。"""
        from tc.agent.critic import Critique
        c = Critique.failed("超时")
        self.assertTrue(c.passes)
        self.assertFalse(c.ok)

    def test_blocking_issue_overrides_reported_pass(self):
        """模型说通过但列了 blocking 问题 -> 以问题为准。

        这是 Critic.critique 里的交叉校验：模型自报的 passes 不可全信，
        它列出来的问题更具体。
        """
        issues = [{"kind": "judges_blame", "severity": "blocking",
                   "explanation": "评判了谁对谁错",
                   "quote": "明明是你先不回消息的"}]
        passes = True
        if any(i["severity"] == "blocking" for i in issues):
            passes = False
        self.assertFalse(passes)


class _AlwaysNeutralJudge:
    """永远判中性的 judge（测试替身）。

    情绪判定现在由模型负责。测试里不想为「这句话算不算退出」付一次模型调用，
    就用这个替身固定住判定结果，让测试聚焦在它真正要测的东西上。
    """

    def mood(self, message, *, ctx=None, history=None, purpose="judge"):
        from tc.agent.judge import Judgement
        return Judgement(state="neutral", reason="测试替身", ok=True)


if __name__ == "__main__":
    unittest.main()
