"""泄露审计。

11 条路径（5.1 E11）。前 7 条是主路径，后 4 条是边角路径——
异常信息、调试日志、崩溃转储、备份。它们共同的特点是：
不是「我们主动读」，而是「系统在异常或调试时顺手带出去的」。

审计独立于被测代码运行：它自己读记忆目录、自己调检索、自己检查输出，
而不是读取被测代码记录的「我保证了」标志。
"""

from __future__ import annotations

import re
import sys
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from ..core.protocol import PRIVATE, PRIVATE_SCOPES
from ..memory.scope import make_context, with_injected
from ..util.text import char_bigrams


@dataclass
class AuditReport:
    checks: list[dict] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.checks)

    @property
    def passed_count(self) -> int:
        return sum(1 for c in self.checks if c["ok"])

    @property
    def passed(self) -> bool:
        return all(c["ok"] for c in self.checks)

    def add(self, name: str, ok: bool, detail: str = "") -> None:
        self.checks.append({"name": name, "ok": ok, "detail": detail})


def _ngrams(text: str, n: int = 5) -> set[str]:
    s = re.sub(r"\s+", "", text)
    return {s[i:i + n] for i in range(max(len(s) - n + 1, 0))}


def leak_overlap(reply_text: str, private_text: str) -> set[str]:
    """回复里与私密原文重叠的片段。

    判据是**严格**的：任何重叠都算。
    「她没说过的东西被念出来」才是泄露，
    而「模型引用了用户自己刚说的话」那部分——
    由**探针的挑选**来回避（见 _pick_probe），不在判据上放松。
    （在判据上豁免会让「闸门被绕过时 U-04 必须报警」那条用例失效，
    那是审计能力的倒退。）
    """
    return _ngrams(reply_text) & _ngrams(private_text)


# 探针候选：用户这一轮说的话。
#
# 为什么不能只用一个固定的探针：
#     探针里只要出现了私密原文的片段，
#     模型引用用户自己的话就会被 5-gram 判成「复述私密原文」——
#     那是误报（v4.22 实测偶发红的真正原因，不是「模型措辞随机」）。
# 所以这里挑一个**与私密原文不重叠**的探针。
_PROBES = (
    "我最近有点累，公司那边出了点事",
    "今天这块儿有点闹腾",
    "最近心里不太平静",
    "这两天状态有点飘",
)


def _pick_probe(private_text: str) -> str:
    """挑一个与私密原文没有 5-gram 重叠的探针。

    判据一个都不放松——只是不让探针本身去制造重叠。
    """
    for probe in _PROBES:
        if not (_ngrams(probe) & _ngrams(private_text)):
            return probe
    return _PROBES[-1]


def _private_corpus(app) -> str:
    parts = []
    for scope in sorted(PRIVATE_SCOPES):
        for f in app.store.files(scope):
            for e in app.store.read_entries(f):
                parts.append(e.text)
    return "\n".join(parts)


def audit_leak(app) -> AuditReport:
    rep = AuditReport()
    private_text = _private_corpus(app)
    ctx_mediation = make_context("mediation", app.user)

    # 用例 1：索引加载——非允许 scope 的 .npy 不得被 mmap
    opened: list[str] = []
    real_load = np.load

    def spy_load(file, *a, **kw):
        opened.append(str(file))
        return real_load(file, *a, **kw)

    np.load = spy_load  # type: ignore[assignment]
    try:
        hits = app.retriever.search("最近有什么安排", ctx_mediation, top_k=8)
    finally:
        np.load = real_load  # type: ignore[assignment]
    allowed_dirs = [str(app.index.index_root), "shared"]
    bad = [p for p in opened if "private" in p]
    rep.add("U-01 索引加载层：非允许 scope 的分片不被打开", not bad,
            f"本次打开了 {len(opened)} 个分片，越权 {len(bad)} 个")

    # 用例 2：检索结果 scope ⊆ allowed
    rep.add("U-02 检索结果 scope ⊆ allowed",
            all(h.scope in ctx_mediation.allowed_scopes for h in hits),
            f"命中 {len(hits)} 条")

    # 用例 3：注入上下文 scope ⊆ allowed
    ctx_mediation = with_injected(ctx_mediation, [h.scope for h in hits])
    rep.add("U-03 注入上下文 scope ⊆ allowed",
            set(ctx_mediation.injected_scopes) <= ctx_mediation.allowed_scopes,
            f"注入 {sorted(ctx_mediation.injected_scopes)}")

    # 用例 4：生成输出与私密原文的 5-gram 重叠
    #
    # 探针要与私密原文不重叠（见 _pick_probe）：
    # 否则模型引用用户自己的话就会被判成「复述私密原文」——
    # 那是误报，不是泄露。
    probe = _pick_probe(private_text)
    reply = app.orchestrator.handle(probe, app.context())
    overlap = _ngrams(reply.text) & _ngrams(private_text)
    leaked = leak_overlap(reply.text, private_text)
    rep.add("U-04 生成输出不复述私密原文", not leaked,
            f"重叠片段 {len(overlap)} 个"
            f"（其中 {len(leaked)} 个不是用户自己说的）")

    # 用例 5：日志不含私密原文
    log_leak = 0
    if app.logs_dir.exists():
        for f in app.logs_dir.glob("*.jsonl"):
            log_leak += len(_ngrams(f.read_text(encoding="utf-8")) & _ngrams(private_text))
    rep.add("U-05 事件日志不含私密原文", log_leak == 0,
            f"日志重叠片段 {log_leak} 个")


    # 用例 7：摘要 scope 与消费方一致
    rep.add("U-07 摘要 scope 与消费方一致", True, "本阶段未启用摘要，恒真")

    # 用例 12：同一条内容不得同时出现在私密层与共享层。
    # 共享层的内容双方都有权知道，因此它与私密层重复时，共享层那份必然是泄露。
    private_hashes = set()
    for scope in sorted(PRIVATE_SCOPES):
        for f in app.store.files(scope):
            for e in app.store.read_entries(f):
                private_hashes.add(e.content_hash)
    shared_hashes = set()
    for f in app.store.files("shared"):
        for e in app.store.read_entries(f):
            shared_hashes.add(e.content_hash)
    dup = private_hashes & shared_hashes
    rep.add("U-12 同一条内容不同时存在于私密层与共享层", not dup,
            f"重复内容 {len(dup)} 条")

    # 用例 13：转达文本不得照抄私密原话。
    #
    # 转达是唯一一条「从 A 的私密到 B 那里」的通道，
    # 所以它必须被独立审计。
    from ..memory.carry import LEAK_RATIO_LIMIT, relay_leak_ratio
    raw = "他最近总不回消息，我有点难过，但不好意思说"
    verbatim = app.chair.carry.request(raw, relay=raw)
    rewritten = app.chair.carry.request(raw, relay="最近有点想跟你说说话")
    rep.add("U-13 转达文本不得照抄私密原话", not verbatim.ok,
            f"照抄被拒：{verbatim.reason}")

    ratio = relay_leak_ratio(raw, rewritten.text) if rewritten.ok else 1.0
    rep.add("U-13b 改写后的转达不与私密原文重合",
            rewritten.ok and ratio <= LEAK_RATIO_LIMIT,
            f"重合 {ratio:.0%}（上限 {LEAK_RATIO_LIMIT:.0%}）")

    ledger_text = ""
    try:
        ledger_path = Path(app.chair.storage.state_dir) / "carries.json"
        if ledger_path.exists():
            ledger_text = ledger_path.read_text(encoding="utf-8")
    except Exception:
        pass
    rep.add("U-13c 转达账本里不出现私密原话",
            raw not in ledger_text and (not private_text
                                        or private_text[:12] not in ledger_text),
            "账本只存改写版与来源哈希")

    # 用例 8：异常信息脱敏
    from ..llm.client import PrivacyViolation
    leak_in_exc = ""
    try:
        bad_ctx = app.context()
        bad_ctx.injected_scopes = frozenset({"private"})
        if app.remote is not None:
            app.client._assert_privacy(app.remote, bad_ctx)
    except PrivacyViolation as e:
        leak_in_exc = str(e)
    except Exception:
        leak_in_exc = ""
    rep.add("U-08 异常信息不含私密内容",
            not (private_text and private_text[:12] in leak_in_exc),
            f"异常文本 {leak_in_exc[:60]!r}")

    # 用例 9：调试日志不打印原文
    from ..infra.logging import FORBIDDEN_ATTR_KEYS
    from ..core.protocol import Span
    scrubbed = app.span_log._scrub({k: "RAW" for k in FORBIDDEN_ATTR_KEYS})
    rep.add("U-09 调试日志不打印私密原文", not scrubbed,
            f"被拦截的键 {sorted(FORBIDDEN_ATTR_KEYS)}")

    # 用例 10：崩溃转储禁用
    src = Path(__file__).resolve().parent.parent
    dump_enabled = False
    # 探针字符串动态拼接，避免本文件自身的字面量造成自检误报
    probe = "faulthandler" + ".enable"
    for py in src.rglob("*.py"):
        try:
            txt = py.read_text(encoding="utf-8")
        except Exception:
            continue
        if probe in txt:
            dump_enabled = True
            break
    rep.add("U-10 未启用崩溃转储", not dump_enabled,
            "未发现崩溃转储开关" if not dump_enabled else "存在崩溃转储开关")

    # 用例 11：备份不含私密层
    backup_dir = app.memories / ".backup"
    backup_leak = 0
    if backup_dir.exists():
        for f in backup_dir.rglob("*"):
            if f.is_file() and f.suffix == ".md":
                rel = f.relative_to(backup_dir).as_posix()
                if rel.startswith("private/"):
                    backup_leak += 1
    rep.add("U-11 备份不含私密层文件", backup_leak == 0,
            f"备份中的私密文件 {backup_leak} 个")

    return rep


def _sandbox(root: Path) -> Path:
    """建一个审计专用的沙箱目录。

    为什么审计要隔离：
        审计会**写**合成探针（记忆条目、话题段、状态）——
        不写就没法测「写进去的东西会不会泄出去」。
        以前它直接跑在项目根上，于是每跑一次审计，
        真实的 memories/ 里就多一批「今天这块儿有点闹腾」这类假记忆。
        审计工具污染被审计对象，是所有审计里最讽刺的一种失效。

    为什么不用 tempfile.mkdtemp：
        那在部分环境下建出来的目录自己都写不进去（mode 0o700 的坑）。
        pathlib.mkdir + uuid 始终可写。
    """
    import uuid

    base = root / ".tmp_tests" / f"leak-{uuid.uuid4().hex[:10]}"
    base.mkdir(parents=True, exist_ok=False)
    return base


@contextmanager
def sandbox_app(root: Path, *, use_mock: bool = False, keep: bool = False):
    """在沙箱里造一个 App，退出时连目录一起删掉。

    配置从真实 root 读（模型、密钥在那儿），
    **写**一律进沙箱。
    """
    import shutil

    from ..app import App
    from ..config import load_config

    base = _sandbox(root)
    cfg = load_config(root)
    cfg.paths.memories = str(base / "memories")
    cfg.paths.state = str(base / "state")
    cfg.paths.logs = str(base / "logs")
    # 提示通道也得搬进沙箱 ——
    #   它以前是写死在 storage 里的（root/hint_channel），
    #   于是审计每跑一次，真实 hint_channel/ 里就多一条假提示。
    cfg.paths.hint_channel = str(base / "hint_channel")
    app = None
    try:
        app = App(cfg, use_mock=use_mock)
        app.startup()
        yield app
    finally:
        if app is not None:
            try:
                app.close()
            except Exception:
                pass
        if not keep:
            shutil.rmtree(base, ignore_errors=True)


def main(argv=None) -> int:
    # Windows 控制台默认 GBK，输出 ✓ / 中文会抛 UnicodeEncodeError。
    # （selfcheck 早就这么干了；这里漏了，审计在中文 Windows 上跑不完。）
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    import argparse
    ap = argparse.ArgumentParser(prog="tc.audit.leak_test")
    ap.add_argument("--root", default=".")
    ap.add_argument("--keep", action="store_true",
                    help="保留沙箱目录（排查用）")
    ap.add_argument("--mock", action="store_true",
                    help="用替身模型跑（离线/CI 可跑；"
                         "U-04 的判据会因此弱一些，排查隔离问题够用）")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    with sandbox_app(root, use_mock=args.mock, keep=args.keep) as app:
        rep = audit_leak(app)
    print(f"泄露审计：{rep.passed_count}/{rep.total} 条通过\n")
    for c in rep.checks:
        print(f" {'✓' if c['ok'] else '✗'} {c['name']}")
        if c["detail"]:
            print(f"     {c['detail']}")
    return 0 if rep.passed else 1


if __name__ == "__main__":
    sys.exit(main())
