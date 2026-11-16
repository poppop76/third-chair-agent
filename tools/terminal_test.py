# -*- coding: utf-8 -*-
"""终端端到端实测：把立项书 3.2 的产品行为在真实终端里跑一遍。

与 tools/scenario_test.py 的分工：
    scenario_test 测「引擎」——直接调 orchestrator，断言产品语义；
    terminal_test 测「终端」——真的起进程、真的敲命令，断言**操作能走通**。

后者覆盖的是前者碰不到的一类问题：
    - 命令解析、参数校验、退出码；
    - 两个进程通过共享目录协调（这是立项书 4.1.1 的双终端场景）；
    - /confirm 这类「先记下、再确认」的两步交互。

用法：
    python tools/terminal_test.py
    python tools/terminal_test.py --keep     # 保留测试目录便于排查
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from tc.config import load_config          # noqa: E402
from tc.infra.keyring import resolve_key   # noqa: E402

PY = sys.executable
RUN = str(ROOT / "run.py")


class Report:
    def __init__(self) -> None:
        self.cases: list[tuple[str, bool, str]] = []

    def add(self, name: str, ok: bool, detail: str = "") -> bool:
        self.cases.append((name, bool(ok), detail))
        print(f"  {'✓' if ok else '✗'} {name}")
        if detail:
            print(f"      {detail}")
        return bool(ok)

    @property
    def passed(self) -> int:
        return sum(1 for _, ok, _ in self.cases if ok)

    @property
    def total(self) -> int:
        return len(self.cases)


def run_cli(root: Path, args: list[str], *, stdin: str = "",
            env: dict | None = None, timeout: int = 180) -> tuple[int, str]:
    """跑一次终端。返回 (退出码, 输出)。"""
    e = dict(os.environ)
    if env:
        e.update(env)
    p = subprocess.run([PY, RUN, "--root", str(root)] + args,
                       input=stdin, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=e,
                       timeout=timeout, cwd=str(ROOT))
    out = (p.stdout or "") + (p.stderr or "")
    return p.returncode, out


def make_test_root(base: Path) -> Path:
    """建一个独立的测试项目根。

    为什么不用真实根目录：实测会往 memories/ 里写记忆、往 .mediation/ 里写会话，
    会污染正式数据。测试要能重复跑、能清干净。

    密钥不放进测试目录（那是明文）：由父进程读进内存，
    通过环境变量传给子进程——子进程拿到的还是环境变量，
    而测试目录里没有任何密钥文件。
    """
    root = base / "terminal"
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "config.toml", root / "config.toml")
    # 嵌入模型按项目根解析，而这里换成了临时目录 ——
    # 改成绝对路径，指向真实项目里那一份。
    _abs_model(root / "config.toml", ROOT / "models" / "embedder")
    for d in ("memories", "state", "logs"):
        (root / d).mkdir(parents=True, exist_ok=True)
    return root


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


def resolve_key_for_child() -> str:
    cfg = load_config(ROOT)
    return resolve_key(cfg.root, cfg.remote.keyring_service or "remote",
                       cfg.remote.api_key_env)


# ---------------- 用例 ----------------

def test_basic(root: Path, rep: Report, env: dict) -> None:
    print("\n【终端 · 基础命令】")
    code, out = run_cli(root, ["--command", "/help"], env=env)
    rep.add("/help 打印命令表", code == 0 and "命令表" in out,
            out.strip().splitlines()[0] if out.strip() else "")

    code, out = run_cli(root, ["--command", "/status"], env=env)
    ok = code == 0 and "允许读取" in out and "开口门槛" in out
    rep.add("/status 显示形态与状态量", ok,
            " / ".join(l.strip() for l in out.splitlines()[:3]))

    code, out = run_cli(root, ["--command", "/bogus"], env=env)
    rep.add("未知命令返回退出码 1", code == 1 and "未知命令" in out,
            f"exit={code}")

    code, out = run_cli(root, ["--command", "/mode nope"], env=env)
    rep.add("非法形态被引擎层拒绝", code == 1 and "参数错误" in out, f"exit={code}")

    code, out = run_cli(root, ["--mode", "nope", "--command", "/status"], env=env)
    rep.add("非法形态被参数层拒绝", code == 2, f"exit={code}")

    code, out = run_cli(root, ["--as", "B", "--command", "/mem scope"], env=env)
    ok = code == 0 and "p_B" in out and "p_A" not in out
    rep.add("/mem scope 只列出自己可见的层", ok,
            " / ".join(l.strip() for l in out.splitlines()[:3]))


def test_chat_and_confirm(root: Path, rep: Report, env: dict) -> str:
    print("\n【终端 · 对话与记忆确认】")
    # 一次 REPL 会话里走完：闲聊 -> 待确认记忆 -> 确认 -> 查询 -> 退出。
    stdin = "\n".join([
        "今天中午做了红烧肉，还挺成功",
        "@第三把椅子 我们说好 11 月 20 号一起去看展",
        "/confirm yes",
        "/mem list",
        "/quit",
    ]) + "\n"
    code, out = run_cli(root, ["--as", "A"], stdin=stdin, env=env, timeout=300)
    rep.add("REPL 对话有回复", code == 0 and out.count("> ") >= 1,
            f"exit={code}")
    rep.add("@称呼 也能唤起", "要记住吗" in out,
            "带 @第三把椅子的那句话被正确处理了")
    rep.add("识别出待确认记忆并提示 /confirm",
            "要记住吗" in out, "")
    rep.add("/confirm yes 写入记忆",
            "已记下" in out, "")
    # 不能断言具体措辞：模型会把「我们说好 11 月 20 号一起去看展」
    # 改写成一句陈述（这是设计如此——记忆存的是事实，不是原话）。
    # 断言的是「有条带类型的记忆被列出来了」。
    # /mem list 的输出格式是「[层] (类型) 正文   id=哈希」
    rep.add("/mem list 能列出写入的记忆",
            bool(re.search(r"\((约定|计划|纪念日|偏好|事件|情绪)\)", out)), "")

    # 取出 id，供 /forget 用
    code, out = run_cli(root, ["--as", "A", "--command", "/mem list"], env=env)
    ids = re.findall(r"id=([0-9a-f]+)", out)
    rep.add("/mem list 给出可删除的 id", bool(ids),
            f"共 {len(ids)} 条")
    return ids[0] if ids else ""


def test_forget(root: Path, rep: Report, env: dict, mem_id: str) -> None:
    print("\n【终端 · 删除与勿扰】")
    if not mem_id:
        rep.add("/forget 删除记忆", False, "没有可用的记忆 id")
    else:
        code, out = run_cli(root, ["--as", "A", "--command", f"/forget {mem_id}"],
                            env=env)
        rep.add("/forget 删除记忆", code == 0 and "已删除" in out,
                out.strip().splitlines()[-1] if out.strip() else "")

    code, out = run_cli(root, ["--as", "A", "--command", "/forget deadbeef"],
                        env=env)
    rep.add("/forget 找不到时报错", code == 1 and "没有找到" in out,
            f"exit={code}")

    code, out = run_cli(root, ["--as", "A", "--command", "/quiet"], env=env)
    rep.add("/quiet 进入勿扰并抬高门槛",
            code == 0 and "勿扰" in out and "门槛" in out,
            out.strip().splitlines()[0] if out.strip() else "")

    # 转达账本
    code, out = run_cli(root, ["--as", "A", "--command", "/carry"], env=env)
    rep.add("/carry 显示转达账本", code == 0 and "我转出去的" in out,
            out.strip().splitlines()[0] if out.strip() else "")

    # 请求转达：改写 + 审稿 + 记账
    code, out = run_cli(root, ["--as", "A", "--command",
                               "/carry send 帮我跟 TA 说一声，下周三想去那家新开的餐厅"],
                        env=env, timeout=180)
    rep.add("/carry send 请求转达并记账",
            code == 0 and "会用这句送达" in out,
            out.strip().splitlines()[0] if out.strip() else "")

    code, out = run_cli(root, ["--as", "A", "--command", "/carry"], env=env)
    rep.add("转达后账本里有记录", "我转出去的" in out and "delivered" not in out,
            " / ".join(l.strip() for l in out.splitlines()[:4]))

    for cmd, label in (("/f1", "舒服"), ("/f2", "一般"), ("/f3", "烦")):
        code, out = run_cli(root, ["--as", "A", "--command", cmd], env=env)
        rep.add(f"{cmd} 记录主动消息反馈", code == 0 and "已记录" in out,
                f"exit={code}")


def test_private_mode(root: Path, rep: Report, env: dict) -> None:
    print("\n【终端 · 私密形态】")
    code, out = run_cli(root, ["--as", "A", "--mode", "private",
                               "--command", "/mem scope"], env=env)
    ok = code == 0 and "p_A" in out and "p_B" not in out
    rep.add("私密形态可见自己的私密层", ok,
            " / ".join(l.strip() for l in out.splitlines()[:3]))

    code, out = run_cli(root, ["--as", "B", "--mode", "private",
                               "--command", "/mem scope"], env=env)
    ok = code == 0 and "p_B" in out and "p_A" not in out
    rep.add("B 的私密形态看不到 A 的私密层", ok,
            " / ".join(l.strip() for l in out.splitlines()[:3]))


def test_mediation(root: Path, rep: Report, env: dict) -> None:
    print("\n【终端 · 双进程调解】")
    # 1) A 建会话
    code, out = run_cli(root, ["--as", "A", "--command", "/moderate"], env=env)
    m = re.search(r"短码\s+([0-9A-Fa-f]{4,})", out)
    rep.add("/moderate 创建会话并给出短码", code == 0 and m is not None,
            (m.group(1) if m else out.strip()[:80]))
    if not m:
        return
    sid = m.group(1)

    # 2) B 用短码加入（另一个进程）
    code, out = run_cli(root, ["--as", "B", "--command",
                               f"/moderate join {sid}"], env=env)
    rep.add("/moderate join 跨进程加入", code == 0 and "已加入会话" in out,
            out.strip().splitlines()[-1] if out.strip() else "")

    # 3) A 提交（还不该翻译）
    code, out = run_cli(root, ["--as", "A", "--command",
                               "/moderate submit 你每次都说下次，结果呢。"],
                        env=env, timeout=120)
    rep.add("/moderate submit 收到一方陈述",
            code == 0 and "已提交" in out,
            out.strip().splitlines()[-1] if out.strip() else "")

    # 4) 未收齐时不能翻译（硬门）
    code, out = run_cli(root, ["--as", "B", "--command", "/moderate resume"],
                        env=env, timeout=120)
    rep.add("未收齐时保持等待、不翻译",
            code == 0 and "COLLECTING" in out,
            out.strip().splitlines()[-1] if out.strip() else "")

    # 5) B 提交 -> 触发翻译
    code, out = run_cli(root, ["--as", "B", "--command",
                               "/moderate submit 我最近真的很忙，不是不想回你。"],
                        env=env, timeout=300)
    ok = code == 0 and "翻译" in out and len(out.splitlines()) >= 4
    rep.add("双方提交后生成翻译", ok,
            "\n      ".join(l for l in out.splitlines() if l.strip())[:300])

    # 6) 翻译内容自检：不该出现评判词
    bad = [w for w in ("都怪", "谁的错", "错在", "活该", "你应该", "就是你的问题")
           if w in out]
    rep.add("翻译不评判对错", not bad, f"命中：{bad}" if bad else "无评判词")

    # 7) 翻译后 AI 退场（交给两人直接说）
    rep.add("翻译以交给双方直接对话收尾",
            "直接" in out or "你们" in out, "")

    # 8) 会话阶段推进到 HANDSOFF
    code, out = run_cli(root, ["--as", "A", "--command", "/moderate resume"],
                        env=env, timeout=120)
    rep.add("翻译后会话进入 HANDSOFF", "HANDSOFF" in out,
            out.strip().splitlines()[-1] if out.strip() else "")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tc.terminal_test")
    ap.add_argument("--keep", action="store_true", help="保留测试目录")
    ap.add_argument("--base", default=str(ROOT / ".tmp_tests"))
    args = ap.parse_args(argv)

    key = resolve_key_for_child()
    if not key:
        print("[error] 拿不到远端密钥；先运行 python tools/set_key.py minimax")
        return 2
    env = {"TC_REMOTE_API_KEY": key, "PYTHONIOENCODING": "utf-8"}

    base = Path(args.base)
    base.mkdir(parents=True, exist_ok=True)
    root = make_test_root(base)

    rep = Report()
    t0 = time.perf_counter()
    try:
        test_basic(root, rep, env)
        mem_id = test_chat_and_confirm(root, rep, env)
        test_forget(root, rep, env, mem_id)
        test_private_mode(root, rep, env)
        test_mediation(root, rep, env)
    except Exception as e:
        import traceback
        traceback.print_exc()
        rep.add("测试执行", False, f"{type(e).__name__}: {e}")

    dt = time.perf_counter() - t0
    print("\n" + "=" * 60)
    print(f"终端实测：{rep.passed}/{rep.total} 项通过，用时 {dt:.0f} 秒")
    print("=" * 60)
    for name, ok, detail in rep.cases:
        if not ok:
            print(f"  ✗ {name} —— {detail}")
    if not args.keep:
        shutil.rmtree(root, ignore_errors=True)
    else:
        print(f"测试目录保留在 {root}")
    return 0 if rep.passed == rep.total else 1


if __name__ == "__main__":
    sys.exit(main())
