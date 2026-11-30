# -*- coding: utf-8 -*-
"""预算与熔断：计数要准，跨天跨月要重置，并发不许丢数。

熔断不是为了控成本（日常用量下月成本不足 0.4 美元），而是为了防失控循环：
重试风暴、指数退避写错、同一请求被重复触发。

这组用例守三件事：
    1. **一次调用算一次**。allow() 里曾经有一段 return 之后的死代码——
       留着不影响行为，但只要有人「顺手整理」让它落下去，
       计数就会变成两次，而超预算这件事**悄无声息**。
    2. **跨天跨月要重置**，但只重置该重置的那一半：
       跨天清日计数、**不清**月金额；跨月清月金额。
       两边一起清 = 月金额被每天清零，月上限形同虚设。
    3. **并发不许丢数**。v4.7 之后每轮并发发两个模型调用
       （生成回复 + 提取记忆），预算的读-改-写必须加锁，
       否则超预算了都不知道。
"""

from __future__ import annotations

import json
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from tc.llm.budget import Budget  # noqa: E402


class _BudgetCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(__file__).resolve().parent.parent / ".tmp_tests"
        self.tmp.mkdir(parents=True, exist_ok=True)
        self.path = self.tmp / "ai_budget_state.json"
        if self.path.exists():
            self.path.unlink()

    def budget(self, **kw):
        kw.setdefault("daily_calls", 50)
        kw.setdefault("monthly_usd", 20.0)
        return Budget(self.path, **kw)


class TestCounting(_BudgetCase):
    """计数：一次调用算一次。"""

    def test_one_call_counts_once(self):
        b = self.budget()
        ok, why = b.allow("2026-01-01", "2026-01")
        self.assertTrue(ok, why)
        self.assertEqual(b.snapshot("2026-01-01", "2026-01").daily_calls, 1)

    def test_repeated_calls_count_one_by_one(self):
        b = self.budget()
        for _ in range(5):
            b.allow("2026-01-01", "2026-01")
        self.assertEqual(b.snapshot("2026-01-01", "2026-01").daily_calls, 5)

    def test_estimated_cost_accumulates(self):
        b = self.budget()
        b.allow("2026-01-01", "2026-01", est_usd=0.25)
        b.allow("2026-01-01", "2026-01", est_usd=0.75)
        st = b.snapshot("2026-01-01", "2026-01")
        self.assertAlmostEqual(st.month_usd, 1.0, places=6)

    def test_blocked_call_is_not_counted(self):
        """被拒的调用不该占用配额——它根本没发出去。"""
        b = self.budget(daily_calls=1)
        self.assertTrue(b.allow("2026-01-01", "2026-01")[0])
        self.assertFalse(b.allow("2026-01-01", "2026-01")[0])
        st = b.snapshot("2026-01-01", "2026-01")
        self.assertEqual(st.daily_calls, 1)


class TestLimits(_BudgetCase):
    """上限：日调用数与月金额，两个都要拦。"""

    def test_daily_limit_blocks(self):
        b = self.budget(daily_calls=2)
        self.assertTrue(b.allow("2026-01-01", "2026-01")[0])
        self.assertTrue(b.allow("2026-01-01", "2026-01")[0])
        ok, why = b.allow("2026-01-01", "2026-01")
        self.assertFalse(ok)
        self.assertIn("日调用上限", why)

    def test_monthly_limit_blocks(self):
        """月金额上限是按**已累计金额**判的，不是按「这次花完会不会超」。

        所以它的语义跟日调用数不完全一样：
            日调用数：第 N+1 次被拒（精确到次）；
            月金额  ：累计额**达到**上限之后才被拒，
                       最后一次调用允许把总额略微推过线。

        这是可以接受的：熔断的用途是防失控循环（4.4.6），
        不是精确计费。多出来的那一点不会失控。
        这条用例把实际语义钉住——将来若要改成「按预计额判」，
        这条会红，提示要同步改另一条。
        """
        b = self.budget(monthly_usd=1.0)
        b.allow("2026-01-01", "2026-01", est_usd=0.6)
        b.allow("2026-01-01", "2026-01", est_usd=0.6)
        # 累计 1.2 >= 1.0 -> 这一次该被拒
        ok, why = b.allow("2026-01-01", "2026-01", est_usd=0.1)
        self.assertFalse(ok)
        self.assertIn("月金额上限", why)

    def test_monthly_limit_does_not_block_the_first_call(self):
        b = self.budget(monthly_usd=1.0)
        ok, why = b.allow("2026-01-01", "2026-01", est_usd=5.0)
        self.assertTrue(ok, why)

    def test_daily_limit_is_exact(self):
        """日调用数是精确的：上限几次就是几次。"""
        b = self.budget(daily_calls=3)
        for _ in range(3):
            self.assertTrue(b.allow("2026-01-01", "2026-01")[0])
        self.assertFalse(b.allow("2026-01-01", "2026-01")[0])


class TestRollover(_BudgetCase):
    """跨天跨月：只重置该重置的那一半。"""

    def test_new_day_resets_daily_count(self):
        b = self.budget()
        b.allow("2026-01-01", "2026-01")
        b.allow("2026-01-01", "2026-01")
        self.assertEqual(b.snapshot("2026-01-02", "2026-01").daily_calls, 0)

    def test_new_day_keeps_month_amount(self):
        """跨天**不能**清月金额——清了等于月上限形同虚设。"""
        b = self.budget()
        b.allow("2026-01-01", "2026-01", est_usd=5.0)
        st = b.snapshot("2026-01-02", "2026-01")
        self.assertAlmostEqual(st.month_usd, 5.0, places=6)

    def test_new_month_resets_month_amount(self):
        b = self.budget()
        b.allow("2026-01-15", "2026-01", est_usd=5.0)
        st = b.snapshot("2026-02-01", "2026-02")
        self.assertAlmostEqual(st.month_usd, 0.0, places=6)

    def test_new_month_also_resets_daily_count(self):
        b = self.budget()
        b.allow("2026-01-15", "2026-01")
        st = b.snapshot("2026-02-01", "2026-02")
        self.assertEqual(st.daily_calls, 0)

    def test_rollover_writes_the_new_period_to_disk(self):
        """重置之后要落盘——否则下一次 load 又读到旧周期。"""
        b = self.budget()
        b.allow("2026-01-15", "2026-01", est_usd=5.0)
        b.allow("2026-02-01", "2026-02")
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(saved["day"], "2026-02-01")
        self.assertEqual(saved["month"], "2026-02")


class TestConcurrency(_BudgetCase):
    """并发：读-改-写必须加锁，否则丢计数。"""

    def test_concurrent_calls_do_not_lose_counts(self):
        """v4.7 之后每轮并发发两个模型调用（生成 + 提取）。"""
        b = self.budget(daily_calls=1000)
        n = 40
        threads = [threading.Thread(target=b.allow, args=("2026-01-01", "2026-01"))
                   for _ in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        st = b.snapshot("2026-01-01", "2026-01")
        self.assertEqual(st.daily_calls, n, "并发下计数丢了")

    def test_two_instances_sharing_a_file_do_not_lose_counts(self):
        """两个 Budget 实例指向同一个状态文件时，计数也不许丢。

        进程内的锁是**每个实例一把**——两个实例彼此不排斥。
        曾经只靠这把锁，于是终端与插件宿主同时写同一个预算文件时，
        读-改-写互相覆盖：实测 100 次并发写只记下 5-75 次，
        而「超预算了却不知道」正是这个模块要防的事。
        """
        b1 = self.budget(daily_calls=1000)
        b2 = self.budget(daily_calls=1000)
        errors = []
        lock = threading.Lock()

        def worker(b, n):
            for _ in range(n):
                try:
                    b.allow("2026-01-01", "2026-01")
                except Exception as e:              # noqa: BLE001
                    with lock:
                        errors.append(f"{type(e).__name__}: {e}")

        threads = [threading.Thread(target=worker, args=(b1, 50)),
                   threading.Thread(target=worker, args=(b2, 50))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [], f"并发写不该抛异常：{errors[:3]}")
        st = self.budget().snapshot("2026-01-01", "2026-01")
        self.assertEqual(st.daily_calls, 100, "计数丢了")

    def test_concurrent_calls_respect_the_limit(self):
        """并发也不能突破上限——超额的那次必须被拒。"""
        b = self.budget(daily_calls=10)
        results = []
        lock = threading.Lock()

        def worker():
            ok, _ = b.allow("2026-01-01", "2026-01")
            with lock:
                results.append(ok)

        threads = [threading.Thread(target=worker) for _ in range(30)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        st = b.snapshot("2026-01-01", "2026-01")
        self.assertEqual(st.daily_calls, 10, "不该超限")
        self.assertEqual(results.count(True), 10, "放行的次数不该超限")


class TestRobustness(_BudgetCase):
    """状态文件坏了不该把整个会话带崩。"""

    def test_corrupt_state_is_treated_as_fresh(self):
        self.path.write_text("{ this is not json", encoding="utf-8")
        b = self.budget()
        ok, why = b.allow("2026-01-01", "2026-01")
        self.assertTrue(ok, why)
        self.assertEqual(b.snapshot("2026-01-01", "2026-01").daily_calls, 1)

    def test_missing_state_is_treated_as_fresh(self):
        b = self.budget()
        self.assertTrue(b.allow("2026-01-01", "2026-01")[0])

    def test_snapshot_does_not_mutate_the_counters(self):
        """snapshot 是只读的——看状态不该改状态。"""
        b = self.budget()
        b.allow("2026-01-01", "2026-01")
        b.snapshot("2026-01-01", "2026-01")
        b.snapshot("2026-01-01", "2026-01")
        self.assertEqual(b.snapshot("2026-01-01", "2026-01").daily_calls, 1)

    def test_state_file_is_valid_json(self):
        b = self.budget()
        b.allow("2026-01-01", "2026-01")
        d = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(d["daily_calls"], 1)
        self.assertEqual(d["day"], "2026-01-01")
        self.assertEqual(d["month"], "2026-01")

    def test_state_survives_a_reload(self):
        """重新打开预算对象，计数要接着走。"""
        b1 = self.budget()
        b1.allow("2026-01-01", "2026-01")
        b2 = self.budget()
        self.assertEqual(b2.snapshot("2026-01-01", "2026-01").daily_calls, 1)


if __name__ == "__main__":
    unittest.main()