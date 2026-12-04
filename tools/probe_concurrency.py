# -*- coding: utf-8 -*-
"""并发回归探针：索引层在多线程下不许炸。

为什么要有这个探针：
    sqlite3 的连接对象默认 check_same_thread=True，
    跨线程用同一个连接会抛
    ProgrammingError: SQLite objects created in a thread
    can only be used in that same thread.
    索引层早先是「锁内惰性创建 + 全局缓存」，
    于是第二个并发线程拿到的是别人建的连接 -> 崩。
    （实测：4 个并发线程，3 个 ProgrammingError。）

    现在连接按线程隔离。但这个坑很容易被改回去，
    所以留一个能一键跑的探针。

跑法：
    python tools/probe_concurrency.py

退出码 0 = 通过，1 = 有并发错误。
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
import threading
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tc.infra.embedder import HashEmbedder  # noqa: E402
from tc.memory.index import VectorIndex  # noqa: E402
from tc.memory.store import MemoryStore  # noqa: E402


def run(threads: int, per_thread: int) -> tuple[list[str], int]:
    # 临时目录放在仓库内的 .tmp_tests/（已 gitignore）。
    # 系统临时目录在某些环境里是只读的。
    # 用固定名字而不是 mkdtemp：省得每次留一堆随机目录。
    tmp_root = ROOT / ".tmp_tests"
    tmp_root.mkdir(parents=True, exist_ok=True)
    tmp = tmp_root / "conc_probe"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    ok_count = 0
    lock = threading.Lock()

    try:
        store = MemoryStore(tmp)
        index = VectorIndex(store, HashEmbedder(dim=64))

        def worker(n: int) -> None:
            nonlocal ok_count
            try:
                scope = "shared" if n % 2 == 0 else "private"
                for i in range(per_thread):
                    entry = store.append(
                        scope, "事件", f"并发条目 {n}-{i}",
                        owner=None if scope == "shared" else "u_probe",
                    )
                    index.rebuild_file(tmp / entry.path)
                index.load_scope(scope)
                with lock:
                    ok_count += 1
            except Exception as exc:  # noqa: BLE001
                with lock:
                    errors.append(f"线程 {n}: {type(exc).__name__}: {exc}")
                    traceback.print_exc()

        ts = [threading.Thread(target=worker, args=(i,)) for i in range(threads)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        index.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return errors, ok_count


def main(argv: list[str] | None = None) -> int:
    # Windows 控制台默认 GBK，输出 ✓ / 中文会抛 UnicodeEncodeError。
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="索引层并发回归探针")
    ap.add_argument("--threads", type=int, default=8)
    ap.add_argument("--per-thread", type=int, default=5)
    args = ap.parse_args(argv)

    errors, ok = run(args.threads, args.per_thread)

    print(f"线程数      : {args.threads}")
    print(f"正常完成    : {ok}/{args.threads}")
    print(f"并发错误    : {len(errors)}")
    for e in errors:
        print(f"  {e}")
    if errors:
        print("\n✗ 并发下有错——索引层不能跨线程共用连接。")
        return 1
    print("\n✓ 并发通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
