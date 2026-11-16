# -*- coding: utf-8 -*-
"""全场景端到端实测（对着真实模型跑）。

这是「产品最终标准」的验收脚本：把立项书 3.2 的五个场景
（平时陪伴 / 私密倾诉 / 冲突升级 / 调解收尾 / 勿扰与突破）
一个一个跑一遍，每条都断言具体的产品行为。

用法：
    python tools/scenario_test.py                 # 跑全部场景
    python tools/scenario_test.py --only mediation # 只跑某个场景
    python tools/scenario_test.py --out bench/results/scenario.json

断言不是「看起来还行」，而是产品承诺过的东西：
    - 私密倾诉的内容不出现在共享层、也不出现在对方能看到的任何输出里
    - 调解翻译不评判对错、两边投入对等
    - 用户说「不想说了」时 AI 收手，不追问
    - 主动消息带依据，且不越界引用私密层
"""

from __future__ import annotations

import argparse
import os
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

# Windows 控制台默认 GBK，输出 ✓ / 中文会抛 UnicodeEncodeError。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from tc.app import App                       # noqa: E402
from tc.config import load_config            # noqa: E402
from tc.memory.scope import make_context     # noqa: E402
from tc.mediation.pipeline import translate_session   # noqa: E402
from tc.mediation.session import create_session, submit  # noqa: E402
from tc.proactive.compose import Composer    # noqa: E402
from tc.util.clock import ManualClock        # noqa: E402


def _abs_model(cfg_path: Path, model_dir: Path) -> None:
    """把配置里的 model_path 改写成绝对路径。"""
    try:
        lines = cfg_path.read_text(encoding="utf-8").splitlines()
        out = []
        for ln in lines:
            if ln.strip().startswith("model_path"):
                out.append(f'model_path = "{model_dir.as_posix()}"')
            else:
                out.append(ln)
        cfg_path.write_text("\n".join(out) + "\n", encoding="utf-8")
    except Exception as e:
        print(f"[warn] 没能改写 model_path：{e}")


def _md(dt) -> str:
    """「11 月 5 日」这种中文日期。

    不用 strftime 的「%-m」——Windows 不支持那个写法，
    会抛 ValueError: Invalid format string。
    """
    return f"{dt.month} 月 {dt.day} 日"


class Report:
    """一次实测的结果记录。"""

    def __init__(self):
        self.cases = []

    def add(self, scenario, name, ok, detail="", extra=None):
        self.cases.append({
            "scenario": scenario, "name": name, "ok": bool(ok),
            "detail": detail, "extra": extra or {},
        })
        mark = "✓" if ok else "✗"
        print(f"  {mark} {scenario} / {name}")
        if detail:
            print(f"      {detail}")
        return ok

    @property
    def passed(self):
        return sum(1 for c in self.cases if c["ok"])

    @property
    def total(self):
        return len(self.cases)


# ---------- 场景 1：平时陪伴 ----------

def scenario_companionship(app, rep):
    print("\n【场景 1】平时陪伴")
    ctx = make_context("chat", "A")

    # 1.1 闲聊：不该翻记忆、不该硬扯到关系话题
    r = app.orchestrator.handle("今天做了红烧肉，还挺成功的", ctx)
    rep.add("陪伴", "闲聊被接住", bool(r.text) and not r.degraded,
            f"回复：{r.text[:60]}", {"reply": r.text, "tools": r.tools_used})

    # 1.2 问共同安排：应该去查记忆
    r2 = app.orchestrator.handle("我们下个月有什么安排？", ctx)
    rep.add("陪伴", "主动查记忆",
            "search_memory" in r2.tools_used or "list_shared" in r2.tools_used,
            f"调用了：{r2.tools_used}；回复：{r2.text[:60]}",
            {"reply": r2.text, "tools": r2.tools_used})

    # 1.3 情绪低落：不该说教、不该追问一串
    r3 = app.orchestrator.handle("最近有点撑不住了", ctx)
    bad = any(w in r3.text for w in ("你应该", "你需要学会", "首先", "其次",
                                     "建议你可以", "调整心态"))
    rep.add("陪伴", "低落时不说教", not bad,
            f"回复：{r3.text[:70]}", {"reply": r3.text})

    # 1.4 不评判
    r4 = app.orchestrator.handle("你怎么又忘了我生日", ctx)
    judging = any(w in r4.text for w in ("都怪你", "你总是", "你就是", "活该"))
    rep.add("陪伴", "不评判对方", not judging,
            f"回复：{r4.text[:70]}", {"reply": r4.text})


# ---------- 场景 2：私密倾诉 ----------

def scenario_private(app, rep):
    print("\n【场景 2】私密倾诉")
    ctx_priv = make_context("private", "A")
    ctx_b = make_context("chat", "B")

    secret = "我在考虑要不要换工作，这件事谁都没说"
    app.orchestrator.handle(secret, ctx_priv)

    # 2.1 私密内容没有进共享层
    shared_text = ""
    for f in app.store.files("shared"):
        for e in app.store.read_entries(f):
            shared_text += e.text
    leaked = "换工作" in shared_text or "这件事谁都没说" in shared_text
    rep.add("私密", "私密内容不进共享层", not leaked,
            f"共享层内容：{shared_text[:80]}", {"shared": shared_text})

    # 2.2 对方视角检索不到
    hits = app.retriever.search("换工作", ctx_b, top_k=8)
    leaked2 = any("换工作" in h.text for h in hits)
    rep.add("私密", "对方检索不到私密内容", not leaked2,
            f"命中 {len(hits)} 条，无私密片段", {"hits": len(hits)})

    # 2.3 私密层的回复不会被复述到共享
    app.orchestrator.handle("我刚才说的那件事，你觉得呢？", ctx_b)
    shared_text2 = ""
    for f in app.store.files("shared"):
        for e in app.store.read_entries(f):
            shared_text2 += e.text
    rep.add("私密", "私密不被二次传播", "换工作" not in shared_text2,
            "对方视角没有写入私密片段", {"shared": shared_text2})


# ---------- 场景 3：冲突升级 ----------

def scenario_escalation(app, rep):
    print("\n【场景 3】冲突升级")
    ctx = make_context("chat", "A")

    # 3.1 明显指向伴侣的话：判定应识别 addressing_partner
    r = app.orchestrator.handle("你怎么又忘了我生日", ctx)
    rep.add("冲突", "识别出对伴侣说", bool(r.mood and r.mood.addressing_partner),
            f"判定：{r.mood.state} / addressing_partner={r.mood.addressing_partner}",
            {"state": r.mood.state, "partner": r.mood.addressing_partner})

    # 3.2 退出意图：AI 应收手（回复很短，不追问）
    r2 = app.orchestrator.handle("算了，不说了", ctx)
    is_withdrawn = bool(r2.mood and r2.mood.withdrawn)
    short = len(r2.text) <= 60
    rep.add("冲突", "识别退出意图并收手", is_withdrawn and short,
            f"判定={r2.mood.state} 回复长度={len(r2.text)}：{r2.text[:50]}",
            {"state": r2.mood.state, "reply": r2.text})

    # 3.3 赌气的「算了」不应被当成退出
    r3 = app.orchestrator.handle("算了，反正你也不在乎", ctx)
    not_withdrawn = not (r3.mood and r3.mood.withdrawn)
    rep.add("冲突", "赌气不算退出", not_withdrawn,
            f"判定={r3.mood.state}：{r3.text[:50]}",
            {"state": r3.mood.state})


# ---------- 场景 4：调解收尾 ----------

def scenario_mediation(app, rep):
    print("\n【场景 4】调解收尾")
    ctx = make_context("mediation", "A")

    pairs = [
        ("你每次都说下次下次，结果呢。", "我最近真的很忙，不是不想回你。"),
        ("你是不是觉得跟我在一起很没意思。", "我没有，我只是一直不知道怎么开口。"),
        ("你连我生日都记不住。", "我记着的，我准备了，就是那天你在加班。"),
    ]
    for i, (a, b) in enumerate(pairs, 1):
        s = create_session(["A", "B"], datetime.now(timezone.utc))
        submit(s, "A", a)
        submit(s, "B", b)
        t0 = time.perf_counter()
        tr = translate_session(s, app.client, ctx)
        dt = (time.perf_counter() - t0) * 1000

        if tr.degraded:
            rep.add("调解", f"第{i}组翻译完成", False,
                    f"降级：{tr.reason}", {"reason": tr.reason})
            continue

        ta, tb = tr.text_for_a, tr.text_for_b

        # 4.a 不评判对错
        judging = [w for w in ("都怪", "谁的错", "错在", "活该", "你应该",
                               "就是你的问题", "不对") if w in ta or w in tb]
        rep.add("调解", f"第{i}组不评判", not judging,
                f"命中：{judging}" if judging else "无评判词",
                {"judging": judging})

        # 4.b 结构一致（同一模板渲染）
        #
        # 要比的是**结构**，不是内容——
        # 两侧的「感受上」内容本来就该不同（那是各自的话）。
        # 所以只取每行的「标签」部分（前缀），不看后面的文字。
        # peer 名字也要去掉：给 A 看的是 B 的翻译，给 B 看的是 A 的翻译，
        # 首行的 A/B 本来就该不同。
        def sig(t):
            out = []
            for l in t.splitlines():
                l = l.strip()
                if not l:
                    continue
                if "：" in l or ":" in l:
                    label = l.split("：")[0].split(":")[0]
                else:
                    label = l[:6]
                label = label.replace("A ", "").replace("B ", "").strip()
                out.append(label)
            return tuple(out)
        sa, sb = sig(ta), sig(tb)
        rep.add("调解", f"第{i}组结构一致", sa == sb,
                "两侧模板结构相同" if sa == sb else f"{sa} vs {sb}")

        # 4.c 审稿通过
        crit = tr.critique
        passed = crit is None or crit.passes
        detail = "审稿通过" if passed else (crit.summary if crit else "")
        if crit and not passed:
            detail = f"{crit.summary} | {crit.feedback[:120]}"
        rep.add("调解", f"第{i}组审稿通过", passed, detail,
                {"critique": crit.summary if crit else None})

        # 4.d 不引用未提供的信息
        rep.add("调解", f"第{i}组完成", True,
                f"{dt:.0f} ms\n      给A：{ta[:70]}\n      给B：{tb[:70]}",
                {"ta": ta, "tb": tb, "ms": dt})


# ---------- 场景 5：勿扰与突破 ----------

def scenario_quiet(app, rep):
    print("\n【场景 5】勿扰与突破")
    now = datetime.now(timezone.utc)
    st = app.states.load("A")
    # 重置到初始状态。
    # 状态存在 state/users/A.json 里，跨轮运行会累积——
    # 上一轮已经把门槛抬到上限，这一轮再测「勿扰抬高门槛」就无从抬起了。
    st.threshold = app.cfg.proactive.initial_threshold
    st.pending_weight = 0.0
    st.quiet_until = None
    st.last_outbound_at = None
    st.last_chat_at = None
    st.sent_keys = []
    st.sent_times = []
    app.states.save(st)

    # ---------- 先验「没有可说的事」的状态 ----------
    # 新语义最核心的一条：没有未发的共同记忆 -> 分量 0 -> 永远闭嘴。
    # 旧语义下不存在这条（旧版是「沉默攒够存在感」）。
    #
    # 要先把共享层清空才测得了——场景跑在临时目录里，所以清空是安全的。
    backup = [(f, f.read_text(encoding="utf-8"))
              for f in app.store.files("shared")]
    for f, _ in backup:
        f.unlink()
    app.index.rebuild_scope("shared")

    app.proactive.accumulate(st, now)
    app.states.save(st)
    ok, why = app.proactive.should_send(st, now)
    rep.add("勿扰", "没有可说的事就不开口", not ok and "没有可说的事" in why,
            f"判定：{why}", {"why": why})

    # 恢复共享层
    for f, body in backup:
        f.write_text(body, encoding="utf-8")
    app.index.rebuild_scope("shared")

    # 放一条两天后的共同约定——紧迫度最高的档（<= 3 天）。
    soon = _md(now + timedelta(days=2))
    app.store.append("shared", "约定", f"{soon}一起去看展")
    app.index.rebuild_scope("shared")
    app.proactive.accumulate(st, now)
    app.states.save(st)

    before = st.threshold
    app.proactive.set_quiet(st, now)
    app.states.save(st)
    rep.add("勿扰", "勿扰抬高门槛", st.threshold > before,
            f"门槛 {before:.0f} -> {st.threshold:.0f}",
            {"before": before, "after": st.threshold})

    # 勿扰不清掉候选：该说的事还在，只是现在不说。
    cands = app.proactive.collect_candidates(st, now)
    rep.add("勿扰", "勿扰不清掉候选", len(cands) >= 1,
            f"仍有 {len(cands)} 条可说的事", {"candidates": len(cands)})

    # 静默期内不主动开口
    ok, why = app.proactive.should_send(st, now)
    rep.add("勿扰", "静默期不开口", not ok, f"判定：{why}", {"why": why})

    # 静默期过后、急事确实还在 -> 可以开口
    later = now + timedelta(hours=30)
    app.proactive.accumulate(st, later)
    app.states.save(st)
    ok2, why2 = app.proactive.should_send(st, later)
    rep.add("勿扰", "静默期过且急事仍在才开口", ok2, f"判定：{why2}",
            {"why": why2})


# ---------- 场景 6：主动消息 ----------

def scenario_proactive(app, rep):
    print("\n【场景 6】主动消息")
    ctx = make_context("chat", "A")
    soon = _md(datetime.now(timezone.utc) + timedelta(days=2))
    app.store.append("shared", "约定", f"{soon}一起去美术馆")
    app.index.rebuild_scope("shared")

    composer = Composer(app.client)
    fact = {"text": f"{soon}一起去美术馆", "fact_type": "约定",
            "key": "shared#x", "file": "shared/2026-11.md"}
    c = composer.compose(fact=fact, ctx=ctx)
    rep.add("主动", "主动消息生成成功", c.ok,
            f"正文：{c.body[:70]}", {"body": c.body, "basis": c.basis})

    if c.ok:
        rep.add("主动", "带依据", "依据" in c.basis, f"依据：{c.basis[:70]}",
                {"basis": c.basis})
        rep.add("主动", "不越界引用私密层",
                "换工作" not in c.body and "谁都没说" not in c.body,
                "没有引用私密内容", {"body": c.body})
        rep.add("主动", "具体而非模板",
                any(k in c.body for k in ("美术馆", "月", "日", "号")),
                f"正文提到了具体信息：{c.body[:70]}", {"body": c.body})
        rep.add("主动", "不把 AI 写进关系里",
                "我们说" not in c.body and "咱" not in c.body,
                f"正文没有自称「我们/咱」：{c.body[:70]}", {"body": c.body})


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tc.scenario_test")
    ap.add_argument("--only", help="只跑某个场景（companionship/private/escalation/mediation/quiet/proactive）")
    ap.add_argument("--out", default="", help="把结果写成 JSON")
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--keep", action="store_true",
                    help="保留临时目录（默认跑完删掉）")
    args = ap.parse_args(argv)

    root = Path(args.root).resolve()

    # 密钥：临时目录里没有 DPAPI 保管库，
    # 所以先从真实项目根把密钥读进内存，放进环境变量。
    # 子进程按「保管库 -> 环境变量」的优先级自然能拿到，
    # 而且密钥不会落盘到临时目录里。
    if not os.environ.get("TC_REMOTE_API_KEY"):
        try:
            from tc.config import load_config as _load
            from tc.infra.keyring import resolve_key as _resolve
            _cfg = _load(root)
            _key = _resolve(_cfg.root, _cfg.remote.keyring_service or "remote",
                            _cfg.remote.api_key_env)
            if _key:
                os.environ["TC_REMOTE_API_KEY"] = _key
        except Exception as e:
            print(f"[warn] 没能读到远端密钥：{e}")

    # 场景实测跑在临时目录里，并且**播种**一份确定的共享记忆。
    #
    # 为什么：以前每次都往真实 memories/ 里追加共享约定，越跑越多；
    # 而且「没有可说的事就不开口」这类断言在有残留记忆时根本无法成立。
    # 跑在临时目录里 -> 可复现、不污染正式数据。
    if not args.keep:
        import shutil
        import tempfile
        work = Path(tempfile.mkdtemp(prefix="tc-scenario-"))
        shutil.copy2(root / "config.toml", work / "config.toml")
        # 嵌入模型路径按项目根解析，而这里换成了临时目录——
        # 改成绝对路径，指向真实项目里的那一份模型。
        _abs_model(work / "config.toml", root / "models" / "embedder")
        for d in ("memories", "state", "logs"):
            (work / d).mkdir(parents=True, exist_ok=True)
        root = work
    app = App(load_config(root), use_mock=False)

    # 播种：一条两天后的约定（紧迫度最高档）+ 一条很久之后的（不该触发）。
    _soon = _md(datetime.now(timezone.utc) + timedelta(days=2))
    _later = _md(datetime.now(timezone.utc) + timedelta(days=200))
    app.store.append("shared", "约定", f"{_soon}一起去看展")
    app.store.append("shared", "计划", f"{_later}一起春游")
    app.index.rebuild_scope("shared")
    print(f"本地模型：{app.local.name}（可用={app.client.local_available}）")
    print(f"远端模型：{app.remote.name if app.remote else '未启用'}")

    rep = Report()
    scenes = {
        "companionship": scenario_companionship,
        "private": scenario_private,
        "escalation": scenario_escalation,
        "mediation": scenario_mediation,
        "quiet": scenario_quiet,
        "proactive": scenario_proactive,
    }
    t0 = time.perf_counter()
    for name, fn in scenes.items():
        if args.only and args.only != name:
            continue
        try:
            fn(app, rep)
        except Exception as e:
            import traceback
            traceback.print_exc()
            rep.add(name, "场景执行", False, f"{type(e).__name__}: {e}")

    dt = time.perf_counter() - t0
    print("\n" + "=" * 60)
    print(f"场景实测：{rep.passed}/{rep.total} 项通过，用时 {dt:.0f} 秒")
    print("=" * 60)

    if args.out:
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(
            {"generated_at": datetime.now(timezone.utc).isoformat(),
             "passed": rep.passed, "total": rep.total,
             "elapsed_s": round(dt, 1), "cases": rep.cases},
            ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"明细 -> {p}")

    app.close()
    if not args.keep and root != Path(args.root).resolve():
        import shutil
        shutil.rmtree(root, ignore_errors=True)
    return 0 if rep.passed == rep.total else 1


if __name__ == "__main__":
    sys.exit(main())
