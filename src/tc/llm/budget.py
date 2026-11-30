"""成本计数与熔断。

熔断不是为了控成本（日常用量下月成本不足 0.4 美元），而是为了防失控循环：
重试风暴、指数退避写错、同一请求被重复触发（5.6 E27 / 8.4）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import threading

from ..infra.atomicio import atomic_write_json
from ..infra.filelock import FileLock, LockTimeout


@dataclass
class BudgetState:
    daily_calls: int = 0
    month_usd: float = 0.0
    day: str = ""
    month: str = ""

    def to_json(self) -> dict:
        return {
            "daily_calls": self.daily_calls,
            "month_usd": round(self.month_usd, 6),
            "day": self.day,
            "month": self.month,
        }


class Budget:
    def __init__(self, path: Path, *, daily_calls: int = 50,
                 monthly_usd: float = 20.0) -> None:
        self.path = Path(path)
        self.daily_calls_limit = daily_calls
        self.monthly_usd_limit = monthly_usd
        # 预算状态是**读-改-写文件**，并发调用会丢计数。
        # v4.7 之后每轮会并发发两个模型调用（生成回复 + 提取记忆），
        # 所以这里必须加锁。
        self._lock = threading.Lock()
        # 进程内的锁只挡**同一个 Budget 对象**的并发。
        # 两个实例（终端 + 插件宿主，或两个进程）指向同一个状态文件时，
        # 它们各有一把锁、彼此不排斥——读-改-写照样丢计数。
        # 所以再加一把**文件锁**：跟记忆库（memory/store.py）用的是同一套。
        self._lock_path = self.path.with_name(self.path.name + ".lock")

    def _load(self, today: str, month: str) -> BudgetState:
        st = BudgetState()
        if self.path.exists():
            try:
                d = json.loads(self.path.read_text(encoding="utf-8"))
                st = BudgetState(
                    daily_calls=int(d.get("daily_calls", 0)),
                    month_usd=float(d.get("month_usd", 0.0)),
                    day=d.get("day", ""), month=d.get("month", ""),
                )
            except Exception:
                st = BudgetState()
        if st.day != today:
            st.daily_calls = 0
            st.day = today
        if st.month != month:
            st.month_usd = 0.0
            st.month = month
        return st

    def _save(self, st: BudgetState) -> None:
        atomic_write_json(self.path, st.to_json())

    def allow(self, today: str, month: str, est_usd: float = 0.0) -> tuple[bool, str]:
        """记一次调用并判断是否超预算。

        整个读-改-写都在锁里——
        v4.7 之后每轮会并发发两个模型调用（生成回复 + 提取记忆），
        不加锁会丢计数，超预算了也不知道。
        """
        # 顺序永远是「进程内锁 -> 文件锁」，不会死锁：
        # 文件锁按路径、全局唯一；进程内锁按实例，不参与排序。
        with self._lock:
            try:
                with FileLock(self._lock_path, timeout=5.0):
                    st = self._load(today, month)
                    if st.daily_calls >= self.daily_calls_limit:
                        return False, f"日调用上限 {self.daily_calls_limit} 已达"
                    if st.month_usd >= self.monthly_usd_limit:
                        return False, f"月金额上限 {self.monthly_usd_limit} 美元已达"
                    st.daily_calls += 1
                    st.month_usd += est_usd
                    self._save(st)
                    return True, "ok"
            except LockTimeout:
                # 拿不到锁就不记——宁可这一次不放行，
                # 也不能出现「超预算了却不知道」。
                return False, "预算锁获取超时，本次调用不放行"

    def snapshot(self, today: str, month: str) -> BudgetState:
        return self._load(today, month)
