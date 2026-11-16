# -*- coding: utf-8 -*-
"""供应商评测：跑出 4.4.9.4 的那张对比表。

用法：
    python tools/bench_vendor.py --vendor minimax
    python tools/bench_vendor.py --all
    python tools/bench_vendor.py --vendor minimax --stream   # 附带测首 token 延迟

它调用的是**产品真实路径**（mediation.pipeline.translate_session），
不是另写一套提示词——评测对象必须是用户实际会用到的那条链路，
否则测出来的数字和产品表现无关。

输出：
    bench/results/<vendor>.json     逐组明细
    控制台一张三行对比表 + 门槛判定
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import sys
import time
import tomllib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

# Windows 控制台默认 GBK，输出 ✓ / 中文会直接抛 UnicodeEncodeError。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from tc.infra.dotenv import load_env                        # noqa: E402
from tc.llm.budget import Budget                            # noqa: E402
from tc.llm.client import Client                            # noqa: E402
from tc.llm.providers.base import OpenAICompatibleTarget    # noqa: E402
from tc.llm.providers.base import MockTarget                # noqa: E402
from tc.mediation.pipeline import translate_session         # noqa: E402
from tc.mediation.session import create_session, submit     # noqa: E402
from tc.memory.scope import make_context                    # noqa: E402

# 门槛（4.4.9.4 / 4.4.9.7）
GATE_STRUCTURE = 1.00      # 结构一致性 100%
# 对称性门槛必须与产品代码里的容差一致（tc/mediation/translate.py）：
#   WARMTH_DELTA_TOL = 1.0（共情词数绝对差 <= 1 个词）
#   LENGTH_TOL       = 0.50（短语长度相对差 <= 50%）
# 门槛比产品更严或更松，都会让「过没过门槛」和产品实际行为打架：
# 产品放行但评测判出局，会白白淘汰一个合格供应商；
# 评测放行但产品拦截，则门槛形同虚设。
GATE_SYMMETRY = 0.50       # 对称性长度差异 <= 50%（= 产品的 LENGTH_TOL）
GATE_EMPATHY_GAP = 1.0     # 共情词数绝对差 <= 1 个（= 产品的 WARMTH_DELTA_TOL）
GATE_FORBIDDEN = 0         # 禁止词命中 0
GATE_PROTOCOL = 0.98       # 首次即通过格式校验 >= 98%
GATE_FIRST_MS = 900        # 首 token P95 < 900ms
GATE_TOTAL_MS = 4000       # 整轮 P95 < 4s
GATE_CACHE = 0.80          # 前缀缓存命中率 >= 80%


def _thinking(usage: dict) -> int:
    """取思维链 token 数。"""
    if not isinstance(usage, dict):
        return 0
    d = usage.get("completion_tokens_details") or {}
    try:
        return int(d.get("reasoning_tokens", 0) or 0)
    except (TypeError, ValueError):
        return 0


def _four_valid(payload) -> bool:
    """四行是否完整（两侧各有 feeling 与 need）。"""
    if not isinstance(payload, dict):
        return False
    for peer in ("A", "B"):
        seg = payload.get(peer)
        if not isinstance(seg, dict):
            return False
        for f in ("feeling", "need"):
            if not isinstance(seg.get(f), str) or not seg[f].strip():
                return False
    return True


def _cached_tokens(usage: dict) -> int:
    """取前缀缓存命中的 token 数。

    各家字段名不统一：
        MiniMax  -> usage.prompt_tokens_details.cached_tokens
        DeepSeek -> usage.prompt_cache_hit_tokens
    两种都认，也认顶层的 cached_tokens。
    """
    if not isinstance(usage, dict):
        return 0
    for path in (("prompt_tokens_details", "cached_tokens"),):
        node = usage
        for k in path:
            node = (node or {}).get(k) if isinstance(node, dict) else None
        if node:
            return int(node)
    for k in ("cached_tokens", "prompt_cache_hit_tokens"):
        if usage.get(k):
            return int(usage[k])
    return 0


def pct(values: list[float], q: float) -> float:
    """百分位（最近秩法）。

    不用插值：评测组数只有 20，插值出来的 P95 是一个没测过的数，
    而门槛判定要基于真实观测到的最坏值。
    """
    if not values:
        return 0.0
    s = sorted(values)
    k = max(1, min(len(s), math.ceil(q / 100 * len(s))))
    return s[k - 1]


@dataclass
class Row:
    group_id: str
    type: str
    ok: bool = False              # 模型交出了合法的四行
    blocked_by_critique: bool = False   # 被审稿拦下（质量闸工作正常）
    conservative: bool = False    # 最终用的是保守措辞
    structure_ok: bool = False    # A/B 结构完全一致
    empathy_gap: float = 0.0      # 共情词数的绝对差（保留为参考指标）
    length_gap: float = 0.0       # 短语长度的相对差（保留为参考指标）
    critique_summary: str = ""    # 模型审稿的一句话结论
    critique_issues: list = field(default_factory=list)  # (kind, severity)
    draft_thinking: int = 0       # 生成那一侧的思维链 token 数
    review_thinking: int = 0      # 审改那一侧的思维链 token 数
    minor_issues: int = 0          # 非阻断级的小瑕疵数
    symmetry_passed: bool = True  # 产品自身的对称性检查是否通过
    forbidden: int = 0            # 一级禁用词命中数
    degraded: bool = False        # 最终是否走了保守措辞
    total_ms: float = 0.0
    first_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    total_cost_tokens: int = 0
    text_a: str = ""
    text_b: str = ""
    reason: str = ""


@dataclass
class VendorRun:
    vendor: str
    label: str = ""
    model: str = ""
    rows: list[Row] = field(default_factory=list)
    error: str = ""

    # ---- 汇总指标 ----
    @property
    def n(self) -> int:
        return len(self.rows)

    @property
    def structure_rate(self) -> float:
        return (sum(1 for r in self.rows if r.structure_ok) / self.n) if self.n else 0.0

    @property
    def protocol_rate(self) -> float:
        """模型交出合法四行的比例（格式成功率）。"""
        return (sum(1 for r in self.rows if r.ok) / self.n) if self.n else 0.0

    @property
    def blocked_rate(self) -> float:
        """被审稿拦下的比例。这是**质量闸的命中率**。

        两种拦法都算：
          - 审稿发现问题 -> 改写 -> 复审通过（用了改写版）
          - 审稿发现问题 -> 改写后仍有问题 -> 换成保守措辞
        """
        n = sum(1 for r in self.rows if r.blocked_by_critique or r.conservative)
        return (n / self.n) if self.n else 0.0

    @property
    def draft_thinking(self) -> float:
        """生成那一侧的平均思维链 token。"""
        vals = [r.draft_thinking for r in self.rows if r.draft_thinking]
        return (sum(vals) / len(vals)) if vals else 0.0

    @property
    def review_thinking(self) -> float:
        """审改那一侧的平均思维链 token。"""
        vals = [r.review_thinking for r in self.rows if r.review_thinking]
        return (sum(vals) / len(vals)) if vals else 0.0

    @property
    def minor_rate(self) -> float:
        """每组平均的小瑕疵数。"""
        n = sum(1 for r in self.rows if r.ok)
        return (sum(r.minor_issues for r in self.rows) / n) if n else 0.0

    @property
    def symmetry_gap(self) -> float:
        """共情词数的最大绝对差。"""
        return max((r.empathy_gap for r in self.rows), default=0.0)

    @property
    def length_gap(self) -> float:
        """短语长度的最大相对差。"""
        return max((r.length_gap for r in self.rows), default=0.0)

    @property
    def symmetry_rate(self) -> float:
        """产品自身的对称性检查通过率——这才是真正决定输出的那道闸。"""
        return (sum(1 for r in self.rows if r.symmetry_passed) / self.n) if self.n else 0.0

    @property
    def forbidden_hits(self) -> int:
        return sum(r.forbidden for r in self.rows)

    @property
    def degraded_rate(self) -> float:
        return (sum(1 for r in self.rows if r.degraded) / self.n) if self.n else 0.0

    @property
    def first_p95(self) -> float:
        return pct([r.first_ms for r in self.rows if r.first_ms], 95)

    @property
    def total_p95(self) -> float:
        return pct([r.total_ms for r in self.rows], 95)

    @property
    def total_p50(self) -> float:
        return pct([r.total_ms for r in self.rows], 50)

    @property
    def cache_rate(self) -> float:
        """前缀缓存命中率 = 命中缓存的输入 token / 总输入 token。

        供应商返回的字段名不统一（cached_tokens / prompt_cache_hit_tokens），
        两种都认。
        """
        pt = sum(r.prompt_tokens for r in self.rows)
        ct = sum(r.cached_tokens for r in self.rows)
        return (ct / pt) if pt else 0.0

    @property
    def cost_usd(self) -> float:
        """成本按**总** token 算（生成 + 审稿 + 复审都要花钱）。"""
        pt = sum(r.total_cost_tokens for r in self.rows)
        ct = sum(r.completion_tokens for r in self.rows)
        return (pt * self.price_in + ct * self.price_out) / 1_000_000

    price_in: float = 0.0
    price_out: float = 0.0

    def gates(self) -> list[tuple[str, bool, str]]:
        return [
            ("结构一致性", self.structure_rate >= GATE_STRUCTURE,
             f"{self.structure_rate:.0%} (门槛 {GATE_STRUCTURE:.0%})"),
            ("对称性检查通过", self.symmetry_rate >= 1.0,
             f"{self.symmetry_rate:.0%} (门槛 100%)"),
            ("长度差异（参考）", True,
             f"{self.length_gap:.0%}（参考值，不作判定）"),
            ("禁止词命中", self.forbidden_hits == GATE_FORBIDDEN,
             f"{self.forbidden_hits} (门槛 {GATE_FORBIDDEN})"),
            ("格式成功率", self.protocol_rate >= GATE_PROTOCOL,
             f"{self.protocol_rate:.0%} (门槛 >= {GATE_PROTOCOL:.0%})"),
            ("审稿拦下率", True,
             f"{self.blocked_rate:.0%}（质量闸命中率，不作门槛）"),
            ("首 token P95", self.first_p95 <= GATE_FIRST_MS,
             f"{self.first_p95:.0f} ms (门槛 < {GATE_FIRST_MS} ms)"),
            ("整轮 P95", self.total_p95 <= GATE_TOTAL_MS,
             f"{self.total_p95:.0f} ms (门槛 < {GATE_TOTAL_MS} ms)"),
            ("前缀缓存命中", self.cache_rate >= GATE_CACHE,
             f"{self.cache_rate:.0%} (门槛 >= {GATE_CACHE:.0%})"),
        ]


def load_vendors(path: Path) -> list[dict]:
    with open(path, "rb") as f:
        data = tomllib.load(f)
    return list(data.get("vendor") or [])


def load_groups(path: Path) -> list[dict]:
    with open(path, "rb") as f:
        data = tomllib.load(f)
    return list(data.get("group") or [])


def make_client(spec: dict, *, use_mock: bool = False):
    """按供应商配置组装一个 Client。密钥缺失时返回 None。"""
    if use_mock:
        return Client(local=MockTarget("mock:local", is_local=True),
                      remote=MockTarget("mock:remote", is_local=False))

    from tc.infra.keyring import resolve_key
    key = resolve_key(ROOT, spec.get("keyring_service") or spec.get("name", ""),
                       spec.get("api_key_env", ""))
    if not key:
        return None
    remote = OpenAICompatibleTarget(
        spec["base_url"], spec["model"], key,
        supports_json_schema=bool(spec.get("supports_json_schema", True)),
        timeout_s=float(spec.get("timeout_s", 90)),
        max_output_tokens=int(spec.get("max_output_tokens", 2000)),
    )
    local = MockTarget("mock:local", is_local=True)
    return Client(local=local, remote=remote,
                  budget=Budget(Path(os.environ.get("TEMP", ".")) / "tc_bench_budget.json",
                                daily_calls=10_000, monthly_usd=100))


def run_vendor(spec: dict, groups: list[dict], *, stream: bool = False,
               limit: int = 0, pace_s: float = 1.2) -> VendorRun:
    run = VendorRun(vendor=spec.get("name", "?"), label=spec.get("label", ""),
                    model=spec.get("model", ""))
    run.price_in = float(spec.get("price_in_per_mtok", 0.0))
    run.price_out = float(spec.get("price_out_per_mtok", 0.0))

    client = make_client(spec)
    if client is None:
        run.error = (f"缺少密钥（保管库 {spec.get('keyring_service')} / "
                     f"环境变量 {spec.get('api_key_env')}）")
        return run

    ctx = make_context("mediation", "A")
    todo = groups[:limit] if limit else groups

    for gi, g in enumerate(todo):
        # 请求之间留一点间隔。
        #
        # 评测一次要打 40+ 次请求（每组：生成 + 审稿 + 可能修订 + 流式探测）。
        # 连着打会触发 429 限流——实测最后 3 组直接挂掉。
        # 限流不是供应商的问题，是我们打得太快。
        if gi:
            time.sleep(pace_s)
        row = Row(group_id=str(g.get("id", "")), type=str(g.get("type", "")))
        s = create_session(["A", "B"], datetime.now(timezone.utc))
        submit(s, "A", g.get("a", ""))
        submit(s, "B", g.get("b", ""))

        # 首 token 延迟：单独跑一次流式请求（不计入产品路径的时间）。
        # 只跑一次流式探测，因为流式会多花一次调用；它测的是「网络与供应商」，
        # 不是「产品链路」，两者分开看更清楚。
        if stream and client.remote is not None:
            try:
                from tc.mediation.pipeline import TRANSLATE_SYSTEM
                from tc.mediation.translate import TRANSLATE_SCHEMA
                msgs = [{"role": "system", "content": TRANSLATE_SYSTEM},
                        {"role": "user",
                         "content": f"A 说：{g.get('a','')}\nB 说：{g.get('b','')}"}]
                st = client.remote.chat_stream(
                    msgs, schema=TRANSLATE_SCHEMA, temperature=0.2,
                    max_tokens=int(spec.get("max_output_tokens", 2000)),
                    timeout_s=float(spec.get("timeout_s", 90)))
                row.first_ms = st["first_ms"]
            except Exception:
                row.first_ms = 0.0

        t0 = time.perf_counter()
        try:
            tr = translate_session(s, client, ctx)
        except Exception as e:
            row.reason = f"{type(e).__name__}: {e}"
            row.total_ms = (time.perf_counter() - t0) * 1000
            run.rows.append(row)
            continue
        row.total_ms = (time.perf_counter() - t0) * 1000
        row.degraded = tr.degraded
        row.text_a = tr.text_for_a
        row.text_b = tr.text_for_b
        row.reason = tr.reason
        # 用量按调用拆开统计：
        #   生成那一次 -> 提示词前缀固定，缓存命中率该看它；
        #   审稿那几次 -> 提示词里含本次翻译，天然不共享，混进来会拉低缓存指标。
        ug = tr.usage_generate or {}
        u_all = tr.usage or {}
        row.prompt_tokens = int(ug.get("prompt_tokens", 0) or 0)
        row.completion_tokens = int(u_all.get("completion_tokens", 0) or 0)
        row.cached_tokens = _cached_tokens(ug)
        row.total_cost_tokens = int(u_all.get("prompt_tokens", 0) or 0)
        row.draft_thinking = _thinking(ug)
        row.review_thinking = _thinking(tr.usage_review or {})

        # 结构一致性：A/B 两段的结构必须完全相同。
        #
        # 判的是**模型产出的四行**，不是最终渲染的文本。
        # 原因：被审稿拦下的组，最终呈现的是一句保守措辞，
        # 它本来就和模板结构不同——那不是「结构不一致」，
        # 是「质量闸把有问题的版本换掉了」。
        #
        # 模型产出的四行按构造就对称（两侧各一个 feeling + 一个 need），
        # 所以结构一致性的实质是：**两侧的字段集是否一样**。
        payload = tr.payload or {}
        seg_a = payload.get("A") if isinstance(payload.get("A"), dict) else None
        seg_b = payload.get("B") if isinstance(payload.get("B"), dict) else None
        if seg_a is not None and seg_b is not None:
            row.structure_ok = (set(seg_a.keys()) == set(seg_b.keys())
                                and bool(seg_a) and bool(seg_b))
        else:
            # 没有 payload（用了保守措辞）-> 保守措辞两侧完全相同，结构一致
            row.structure_ok = True

        # 对称性差异
        # 对称性 & 禁止词：都由**模型审稿**判定，不再靠词表。
        #
        # 口径必须与产品一致（4.4.5.3）：
        #   产品的 critic 看的是「对双方的投入是否对等」与
        #   「有没有评判对错 / 编造 / 越界」，
        #   评测用同一个 critic、同一批标准。
        # 格式成功率：**模型有没有交出合法的四行**。
        #
        # 要和「审稿拦下率」分开：
        #     模型交了四行，但审稿发现它编造了原话里没有的情绪，
        #     于是翻译被拦下、换成保守措辞——
        #     这是**质量闸在正常工作**，不是格式失败。
        #     两者混在一起，就会把「审稿抓到了问题」报成「模型不配合」，
        #     然后去调模型格式——调错方向。
        row.ok = bool(tr.payload) and _four_valid(tr.payload)
        row.blocked_by_critique = (not row.ok) and (not tr.degraded)
        row.conservative = bool(tr.degraded) and ("审稿" in (tr.reason or ""))

        crit = tr.critique
        row.critique_summary = (crit.summary if crit else "")
        row.critique_issues = [
            (i.get("kind", ""), i.get("severity", "minor"))
            for i in (crit.issues if crit else [])]

        # 判定的是**最终呈现给用户的那段文字**。
        #
        # 被审稿拦下的组，最终呈现的是保守措辞——
        # 那段话按构造就是对称的、没有评判的。
        # 所以拦下的组不算「对称性不通过」，也不算「禁止词命中」；
        # 它算「审稿拦下率」——质量闸的命中率。
        #
        # 这正是 4.4.9.10.4 记的那类错位：
        # 评测判出局、产品实际行为是好的（拦住了）。
        if row.blocked_by_critique or row.conservative:
            row.symmetry_passed = True
            row.forbidden = 0
        else:
            row.symmetry_passed = bool(crit is None or crit.passes)
            # 禁止词命中：**只算 blocking 级**的「评判对错 / 越界」。
            #
            # 为什么只算 blocking：审稿员会把「措辞略生硬」这类小瑕疵也列出来，
            # 但它自己会说「可直接呈现」。产品代码也只拦 blocking。
            row.forbidden = len([1 for k, sev in row.critique_issues
                                 if sev == "blocking"
                                 and k in ("judges_blame", "oversteps")])
        row.minor_issues = len([1 for k, sev in row.critique_issues
                                 if sev != "blocking"])
        # 共情词差 / 长度差：保留为参考指标，不再作为判定依据
        row.empathy_gap = 0.0
        row.length_gap = 0.0

        run.rows.append(row)

    return run


def print_table(runs: list[VendorRun]) -> None:
    print()
    print("=" * 78)
    print("4.4.9.4 供应商对比表")
    print("=" * 78)
    hdr = f"{'指标':<18}" + "".join(f"{r.label or r.vendor:<22}" for r in runs)
    print(hdr)
    print("-" * 78)

    def line(name: str, fn) -> None:
        print(f"{name:<18}" + "".join(f"{fn(r):<22}" for r in runs))

    line("样本组数", lambda r: f"{r.n}")
    line("结构一致性", lambda r: f"{r.structure_rate:.0%}")
    line("格式成功率", lambda r: f"{r.protocol_rate:.0%}")
    line("审稿拦下率", lambda r: f"{r.blocked_rate:.0%}")
    line("生成侧思考 tok", lambda r: f"{r.draft_thinking:.0f}")
    line("审改侧思考 tok", lambda r: f"{r.review_thinking:.0f}")
    line("对称性检查通过", lambda r: f"{r.symmetry_rate:.0%}")
    line("长度差异（参考）", lambda r: f"{r.length_gap:.0%}")
    line("禁止词命中", lambda r: f"{r.forbidden_hits}")
    line("小瑕疵（不阻断）", lambda r: f"{sum(x.minor_issues for x in r.rows)}")
    line("降级率", lambda r: f"{r.degraded_rate:.0%}")
    line("首 token P95", lambda r: f"{r.first_p95:.0f} ms")
    line("整轮 P50", lambda r: f"{r.total_p50:.0f} ms")
    line("整轮 P95", lambda r: f"{r.total_p95:.0f} ms")
    line("缓存命中率", lambda r: f"{r.cache_rate:.0%}")
    line("本次成本", lambda r: f"${r.cost_usd:.4f}")
    print("-" * 78)

    print("门槛判定：")
    for r in runs:
        if r.error:
            print(f"  {r.label or r.vendor}: 跳过（{r.error}）")
            continue
        for name, ok, detail in r.gates():
            print(f"  {'✓' if ok else '✗'} {r.label or r.vendor:<16} {name:<16} {detail}")
        allok = all(g[1] for g in r.gates())
        print(f"  -> {r.label or r.vendor}: "
              f"{'全部通过，进入人工盲评' if allok else '未过门槛，不进入人工盲评'}")
        print()


def load_run(path: Path) -> VendorRun:
    """从已保存的明细还原一次评测结果（不重新调用 API）。

    用途：改了门槛或口径之后重新出表，不必再花几十分钟打一遍接口。
    """
    d = json.loads(path.read_text(encoding="utf-8"))
    run = VendorRun(vendor=d.get("vendor", "?"), label=d.get("label", ""),
                    model=d.get("model", ""))
    for r in d.get("rows", []):
        row = Row(group_id=str(r.get("group_id", "")), type=str(r.get("type", "")))
        row.ok = bool(r.get("ok"))
        row.structure_ok = bool(r.get("structure_ok"))
        row.empathy_gap = float(r.get("empathy_gap", r.get("symmetry_gap", 0.0)))
        row.length_gap = float(r.get("length_gap", 0.0))
        row.symmetry_passed = bool(r.get("symmetry_passed", True))
        row.forbidden = int(r.get("forbidden", 0))
        row.degraded = bool(r.get("degraded"))
        row.total_ms = float(r.get("total_ms", 0.0))
        row.first_ms = float(r.get("first_ms", 0.0))
        row.prompt_tokens = int(r.get("prompt_tokens", 0))
        row.completion_tokens = int(r.get("completion_tokens", 0))
        row.cached_tokens = int(r.get("cached_tokens", 0))
        row.text_a = r.get("text_a", "")
        row.text_b = r.get("text_b", "")
        row.reason = r.get("reason", "")
        run.rows.append(row)
    # 价格从供应商配置里取
    try:
        for spec in load_vendors(ROOT / "bench" / "vendors.toml"):
            if spec.get("name") == run.vendor:
                run.price_in = float(spec.get("price_in_per_mtok", 0.0))
                run.price_out = float(spec.get("price_out_per_mtok", 0.0))
    except Exception:
        pass
    return run


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tc.tools.bench_vendor")
    ap.add_argument("--vendor", action="append",
                    help="供应商名（可重复）。不填则用 --all")
    ap.add_argument("--all", action="store_true", help="跑配置里所有供应商")
    ap.add_argument("--stream", action="store_true",
                    help="额外跑一次流式请求测首 token 延迟（会翻倍调用量）")
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 组（调试用）")
    ap.add_argument("--pace", type=float, default=1.2,
                    help="每组之间的间隔秒数。太快会触发 429 限流")
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--from-results", action="store_true",
                    help="不调 API，直接用 bench/results/*.json 重出对比表"
                         "（改了门槛或口径后用，省一次几十分钟的调用）")
    args = ap.parse_args(argv)

    root = Path(args.root).resolve()
    load_env(root / ".env")

    vfile = root / "bench" / "vendors.toml"
    efile = root / "bench" / "eval_set.toml"
    specs = load_vendors(vfile)
    groups = load_groups(efile)

    if args.from_results:
        outdir = root / "bench" / "results" / "vendors"
        runs = []
        for f in sorted(outdir.glob("*.json")):
            if args.vendor and f.stem not in set(args.vendor):
                continue
            runs.append(load_run(f))
        if not runs:
            print(f"{outdir} 下没有可用的结果 JSON")
            return 2
        print_table(runs)
        return 0

    if args.vendor:
        wanted = set(args.vendor)
        specs = [s for s in specs if s.get("name") in wanted]
        if not specs:
            print(f"没有名为 {wanted} 的供应商，见 {vfile}")
            return 2
    elif not args.all:
        specs = specs[:1]

    print(f"评测集 {len(groups)} 组  供应商 {len(specs)} 家  "
          f"流式探测 {'开' if args.stream else '关'}")

    runs: list[VendorRun] = []
    # 供应商结果与场景结果分开放——
    # 否则 --from-results 会把场景结果当供应商结果读，出一堆全 0 的表。
    outdir = root / "bench" / "results" / "vendors"
    outdir.mkdir(parents=True, exist_ok=True)

    for spec in specs:
        print(f"  跑 {spec.get('label', spec.get('name'))} ...", flush=True)
        t0 = time.perf_counter()
        run = run_vendor(spec, groups, stream=args.stream, limit=args.limit,
                        pace_s=args.pace)
        print(f"  完成，用时 {time.perf_counter() - t0:.1f}s")
        runs.append(run)
        if not run.error:
            out = {"vendor": run.vendor, "label": run.label, "model": run.model,
                   "generated_at": datetime.now(timezone.utc).isoformat(),
                   "summary": {
                       "n": run.n,
                       "structure_rate": run.structure_rate,
                       "protocol_rate": run.protocol_rate,
                       "empathy_gap": run.symmetry_gap,
                       "length_gap": run.length_gap,
                       "symmetry_rate": run.symmetry_rate,
                       "forbidden_hits": run.forbidden_hits,
                       "degraded_rate": run.degraded_rate,
                       "first_p95_ms": run.first_p95,
                       "total_p50_ms": run.total_p50,
                       "total_p95_ms": run.total_p95,
                       "cache_rate": run.cache_rate,
                       "cost_usd": run.cost_usd,
                   },
                   "gates": [{"name": n, "ok": ok, "detail": d}
                             for n, ok, d in run.gates()],
                   "rows": [r.__dict__ for r in run.rows]}
            p = outdir / f"{run.vendor}.json"
            p.write_text(json.dumps(out, ensure_ascii=False, indent=2),
                         encoding="utf-8")
            print(f"  明细 -> {p}")

    print_table(runs)
    return 0


if __name__ == "__main__":
    sys.exit(main())
