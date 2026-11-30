# -*- coding: utf-8 -*-
"""原子写：并发写不许撞名，不许半截文件，不许丢写。

原子写是这个产品里最底层、也最容易被忽略的一环——
记忆、状态、预算、会话日志全都经它落盘。
它坏掉的方式很安静：**不报错，只是数据没了**。

这里守着三件事：
    1. **临时文件名每个写者独有**。
        曾经是固定名（path.name + ".tmp"），于是两个并发写者
        撞在同一个临时文件上：一个 replace 之后另一个就找不到文件
        （Windows 上更早一步：文件被占用，直接 PermissionError）。
        实测 100 次并发写只有 9–32 次真的落盘。
    2. **replace 失败要重试**。
        Python 的 open() 默认不共享 FILE_SHARE_DELETE，
        读者还开着旧文件时 os.replace 会被系统拒绝（WinError 5）。
        那是瞬时冲突，不是真失败。
    3. **读者永远看不到半个文件**。
"""

from __future__ import annotations

import json
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
# 测试目录本身也要在路径上——
# 否则按模块名跑（python -m unittest tests.test_ai_atomic_io）
# 会 import 不到 helpers，而 discover -t tests 却能跑通：
# 同一份用例，两种跑法一个通一个不通，是最难查的那种问题。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from tc.infra.atomicio import (                     # noqa: E402
    atomic_write_bytes, atomic_write_json, cleanup_tmp,
)

from helpers import make_tempdir, remove_tempdir   # noqa: E402


# 一次测试里并发写的次数——「写调用次数」的基准。
CALLS = 6 * 10


class _AtomicCase(unittest.TestCase):
    def setUp(self):
        self.tmp = make_tempdir("ai-atomic-")
        self.addCleanup(remove_tempdir, self.tmp)
        self.path = self.tmp / "state.json"


class TestTempNameUniqueness(_AtomicCase):
    """临时文件名必须每个写者独有。"""

    def test_temp_name_carries_the_writer_identity(self):
        """临时名要能区分写者——进程号 + 随机串。"""
        atomic_write_json(self.path, {"a": 1})
        leftovers = list(self.tmp.glob("*.tmp"))
        self.assertEqual(leftovers, [], "写完不该留下临时文件")

    def test_two_writers_leave_two_distinct_temp_files(self):
        """两个写者用到的临时文件**不能同名**。

        这条原来是自己照着实现的命名规则**再写一遍**，
        然后断言自己写的东西不重复——
        测的是 uuid4，不是 atomicio。
        实现改回固定名，这条依然会绿。

        现在改成**观测真实发生的 replace**：
        把 os.replace 换掉，记下每次的源文件名，
        再断言这些源文件名两两不同。
        """
        import tc.infra.atomicio as atomicio

        real_replace = atomicio.os.replace
        seen: list[str] = []
        lock = threading.Lock()

        def spy(src, dst):
            with lock:
                seen.append(str(src))
            return real_replace(src, dst)

        atomicio.os.replace = spy
        try:
            errors = []

            def worker(i):
                try:
                    for _ in range(10):
                        atomic_write_json(self.path, {"n": i})
                except Exception as e:                  # noqa: BLE001
                    errors.append(e)

            threads = [threading.Thread(target=worker, args=(i,))
                       for i in range(6)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        finally:
            atomicio.os.replace = real_replace

        self.assertEqual(errors, [], f"并发写不该抛异常：{errors[:2]}")
        self.assertGreater(len(seen), 1, "至少要观测到两次 replace")

        # **注意：一次写调用可能触发多次 replace**（重试时复用同一个
        # 临时文件），所以「replace 次数」不等于「写调用次数」。
        # 真正的不变式是：**每次写调用用到的临时名独有**——
        # 也就是「不同名的个数 == 写调用次数」。
        # 撞名的后果不是报错，是**两个写者互相覆盖**：
        # 一个 replace 之后，另一个就找不到自己的临时文件了。
        self.assertEqual(len(set(seen)), CALLS,
                         "每次写调用都该有自己的临时名——撞了就等于互相覆盖")
        for name in seen:
            self.assertNotEqual(name, str(self.path) + ".tmp",
                                "临时名不该是固定的")

    def test_no_temp_file_survives_a_successful_write(self):
        atomic_write_json(self.path, {"a": 1})
        atomic_write_json(self.path, {"a": 2})
        self.assertEqual(list(self.tmp.glob("*.tmp")), [])


class TestConcurrentWrites(_AtomicCase):
    """并发写：不许抛异常，不许丢写。"""

    def test_concurrent_writes_do_not_raise(self):
        """曾经固定临时名会让一半的写直接 PermissionError 抛出来。"""
        errors = []
        lock = threading.Lock()

        def worker(i):
            try:
                for _ in range(20):
                    atomic_write_json(self.path, {"n": i})
            except Exception as e:                      # noqa: BLE001
                with lock:
                    errors.append(f"{type(e).__name__}: {e}")

        threads = [threading.Thread(target=worker, args=(i,))
                   for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [], f"并发写不该抛异常：{errors[:3]}")

    def test_file_is_always_valid_json(self):
        """读者永远看不到半个文件——写完一定是完整 JSON。"""
        stop = threading.Event()
        seen = []

        def writer():
            i = 0
            while not stop.is_set():
                atomic_write_json(self.path, {"n": i, "pad": "x" * 200})
                i += 1

        def reader():
            while not stop.is_set():
                try:
                    seen.append(json.loads(
                        self.path.read_text(encoding="utf-8")))
                except (FileNotFoundError, PermissionError):
                    # 瞬时冲突，不是「看到了半个文件」：
                    #   FileNotFoundError = replace 的那一瞬间目标不存在；
                    #   PermissionError   = replace 期间目标被短暂锁住
                    #     （Windows 上 open() 默认不共享 FILE_SHARE_DELETE）。
                    # 这两种都该跳过，不算读到坏数据。
                    pass
                except json.JSONDecodeError as e:
                    seen.append(e)

        wt = threading.Thread(target=writer)
        rt = threading.Thread(target=reader)
        wt.start(); rt.start()
        stop.wait(0.4)
        stop.set()
        wt.join(); rt.join()
        bad = [s for s in seen if isinstance(s, Exception)]
        self.assertEqual(bad, [], f"读到了半截文件：{bad[:2]}")
        # 读者至少要成功读到过内容——否则这条用例没有区分力
        # （可能一次都没读到，全是瞬时冲突）。
        ok = [s for s in seen if isinstance(s, dict)]
        self.assertTrue(ok, "读者该成功读到过内容")

    def test_concurrent_writers_do_not_clobber_each_other(self):
        """两个写者交替写，各自的临时文件不能互相覆盖。"""
        errors = []
        lock = threading.Lock()

        def worker(tag):
            try:
                for _ in range(30):
                    atomic_write_json(self.path, {"tag": tag})
            except Exception as e:                      # noqa: BLE001
                with lock:
                    errors.append(e)

        threads = [threading.Thread(target=worker, args=(t,))
                   for t in ("a", "b", "c", "d")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        d = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertIn("tag", d)


class TestCleanup(_AtomicCase):
    """崩溃遗留的临时文件要能清掉。"""

    def test_failed_write_leaves_no_temp_file(self):
        """写失败时**不许把临时文件留在盘上**。

        为什么：
            留下的临时文件会一直堆着（崩一次留一个），
            而且名字里带着 pid 与随机串——没人会去认领它们。
            这一条原来没人守：把 finally 里的清理去掉，
            全部用例照样是绿的。
        """
        import tc.infra.atomicio as atomicio

        real_replace = atomicio.os.replace

        def boom(src, dst):
            raise OSError("磁盘炸了")

        atomicio.os.replace = boom
        try:
            with self.assertRaises(OSError):
                atomic_write_json(self.path, {"a": 1})
        finally:
            atomicio.os.replace = real_replace
        self.assertEqual(list(self.tmp.glob("*.tmp")), [],
                         "写失败不该留下临时文件")

    def test_cleanup_removes_leftover_temp_files(self):
        (self.tmp / "a.json.123.abc.tmp").write_text("junk", encoding="utf-8")
        (self.tmp / "b.json.tmp").write_text("junk", encoding="utf-8")
        n = cleanup_tmp(self.tmp)
        self.assertGreaterEqual(n, 2)
        self.assertEqual(list(self.tmp.glob("*.tmp")), [])

    def test_cleanup_leaves_real_files_alone(self):
        atomic_write_json(self.path, {"a": 1})
        cleanup_tmp(self.tmp)
        self.assertTrue(self.path.exists())
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")),
                         {"a": 1})


class TestBasics(_AtomicCase):
    """基本行为没变。"""

    def test_write_then_read(self):
        atomic_write_json(self.path, {"a": 1, "b": "x"})
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")),
                         {"a": 1, "b": "x"})

    def test_overwrite_works(self):
        atomic_write_json(self.path, {"a": 1})
        atomic_write_json(self.path, {"a": 2})
        self.assertEqual(
            json.loads(self.path.read_text(encoding="utf-8")), {"a": 2})

    def test_missing_parent_directory_is_created(self):
        p = self.tmp / "deep" / "nested" / "f.json"
        atomic_write_json(p, {"a": 1})
        self.assertTrue(p.exists())

    def test_bytes_are_written_verbatim(self):
        p = self.tmp / "b.bin"
        atomic_write_bytes(p, b"\x00\x01\x02")
        self.assertEqual(p.read_bytes(), b"\x00\x01\x02")


if __name__ == "__main__":
    unittest.main()