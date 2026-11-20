# -*- coding: utf-8 -*-
"""调解翻译：技术性失败重试一次。"""
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tc.agent.critic import Critique                    # noqa: E402
from tc.mediation.translate import Translator          # noqa: E402


class _Res:
    def __init__(self, ok, data=None, reason=""):
        self.ok = ok
        self.data = data
        self.reason = reason
        self.usage = {}


class _FlakyChannel:
    """前 n 次提交失败，之后成功。"""

    def __init__(self, fail_times):
        self.fail_times = fail_times
        self.calls = 0

    def submit(self, msgs, schema=None, purpose="", temperature=0.0,
               max_tokens=0, ctx=None):
        self.calls += 1
        if self.calls <= self.fail_times:
            return _Res(False, None, "输出被截断")
        return _Res(True, {
            "A": {"feeling": "有点失落", "need": "想要一个准话"},
            "B": {"feeling": "忙不过来", "need": "希望被理解"},
        })


class _FakeCritic:
    def review_and_fix(self, **kw):
        return Critique(passes=True, ok=True, summary="没问题"), None

    def critique_translation(self, **kw):
        return Critique(passes=True, ok=True, summary="没问题")


class TestTranslateRetry(unittest.TestCase):
    """技术性失败重试一次；「审稿未通过」不重试。"""

    def _translator(self, fail_times):
        ch = _FlakyChannel(fail_times)
        return Translator(client=None, channel=ch, critic=_FakeCritic()), ch

    def test_technical_failure_is_retried(self):
        tr, ch = self._translator(fail_times=1)
        r = tr.translate(src_a="a", src_b="b")
        self.assertFalse(r.degraded, "技术性失败应重试到成功")
        self.assertEqual(ch.calls, 2, "应该重试一次")

    def test_second_failure_gives_up(self):
        tr, ch = self._translator(fail_times=99)
        r = tr.translate(src_a="a", src_b="b")
        self.assertTrue(r.degraded)
        # 一次 translate 最多跑两遍（每遍内部还有它自己的重试）
        self.assertLessEqual(ch.calls, 4)

    def test_judgement_failure_is_not_retried(self):
        class _JudgeFail:
            def review_and_fix(self, **kw):
                return Critique(passes=False, ok=True, summary="偏心",
                                issues=[{"kind": "asymmetric",
                                         "severity": "blocking",
                                         "explanation": "x"}]), None

            def critique_translation(self, **kw):
                return Critique(passes=True, ok=True)

        ch = _FlakyChannel(fail_times=0)
        tr = Translator(client=None, channel=ch, critic=_JudgeFail())
        r = tr.translate(src_a="a", src_b="b")
        self.assertTrue(r.degraded)
        self.assertTrue(r.reason.startswith("审稿未通过"))
        self.assertEqual(ch.calls, 1, "判断类失败不重试")


if __name__ == "__main__":
    unittest.main()
