# -*- coding: utf-8 -*-
"""把「第三把椅子」嵌进一个宿主项目——最小可运行示例。

这个文件模拟的是**别人的项目**：一个叫 "小栈" 的聊天服务，
它想在聊天功能里加一个「关系助手」，并且**不改自己的核心代码**。

跑法：
    python examples/embed_example.py            # 离线演示（mock 模型）
    python examples/embed_example.py --live     # 对着真实模型

设计要点（对照 docs/plugin-api.md 的八条约束）：
    - 端点由宿主显式给，插件不读环境变量、不读 config.toml；
    - 记忆落在宿主指定的目录，插件不碰工作目录；
    - 宿主只调用能力入口，AI 是一个被调用的对象，不是一条侵入的业务链路。
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from tc.plugin import (                       # noqa: E402
    AsyncThirdChair, ThirdChair, openai_compatible,
)
from tc.llm.providers.base import MockTarget   # noqa: E402


# ---------- 宿主的配置（跟插件无关，是宿主自己的事） ----------

def build_chair(live: bool, data_dir: Path) -> ThirdChair:
    """宿主装配插件的全部动作——就这么多。"""
    if not live:
        # 离线演示：用 mock 模型，管道照样是真的。
        return ThirdChair(target=MockTarget("mock", is_local=True),
                          root=data_dir)
    key = os.environ.get("TC_REMOTE_API_KEY", "").strip()
    if not key:
        raise SystemExit("需要 TC_REMOTE_API_KEY（或用 --live 之外的默认演示）")
    return ThirdChair(
        provider=openai_compatible(
            base_url="https://api.minimaxi.com/v1",
            model="MiniMax-M2.7-highspeed",
            api_key=key,
            timeout_s=90,
            max_output_tokens=2400,
        ),
        root=data_dir,
    )


# ---------- 宿主自己的业务代码（完全不知道 AI 内部长什么样） ----------

def demo_companionship(chair: ThirdChair) -> None:
    print("\n=== 1. 陪伴 ===")
    reply = chair.chat("今天做了红烧肉，还挺成功的", user="A")
    print(f"A 说了什么 -> AI 回：{reply.text}")
    print(f"   状态={reply.state}  调用了工具={reply.tools_used} "
          f"耗时={reply.elapsed_ms:.0f}ms")

    for p in reply.pending:
        print(f"   待确认记忆：{p.text}（候选层 {p.scope}）")


def demo_memory(chair: ThirdChair) -> None:
    print("\n=== 2. 分层记忆 ===")
    # 约定 -> 门禁判定进共享层
    item = chair.memory.remember("10 月 25 号一起去看展", fact_type="约定")
    print(f"写了：[{item.scope}] {item.text}")

    # 私密倾诉 -> 进 A 的私密层
    secret = chair.memory.remember("我在考虑要不要换工作，谁都没说",
                                    fact_type="情绪")
    print(f"写了：[{secret.scope}] {secret.text}")

    # B 检索不到 A 的私密内容
    a_hits = chair.memory.search("换工作", user="A")
    b_hits = chair.memory.search("换工作", user="B")
    print(f"A 搜「换工作」命中 {len(a_hits)} 条；B 搜同词命中 {len(b_hits)} 条")

    shared_hits = chair.memory.search("看展", user="B")
    print(f"B 搜「看展」命中 {len(shared_hits)} 条（共享层双方可见）")


def demo_mediation(chair: ThirdChair) -> None:
    print("\n=== 3. 冲突翻译 ===")
    s = chair.mediation.create(("A", "B"))
    print(f"会话 {s.session_id}")
    chair.mediation.submit(s.session_id, "A", "你每次都说下次，结果呢。")
    chair.mediation.submit(s.session_id, "B", "我最近真的很忙，不是不想回你。")
    res = chair.mediation.translate(s.session_id)
    print("给 A 看：")
    print(res.for_user("A"))
    print("给 B 看：")
    print(res.for_user("B"))
    print(f"会话阶段 -> {chair.mediation.get(s.session_id).phase}"
          "（AI 交还话语权，两人直接说）")


def demo_async(data_dir: Path) -> None:
    print("\n=== 4. 异步（塞进 web 后端） ===")
    chair = AsyncThirdChair.create(target=MockTarget("mock", is_local=True),
                                   root=data_dir)

    async def main():
        reply = await chair.chat("我们下个月有什么安排？", user="A")
        print(f"await chair.chat(...) -> {reply.text}")
        await chair.close()

    asyncio.run(main())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true", help="对着真实模型跑")
    ap.add_argument("--data", default=str(ROOT / ".tmp_tests" / "example"),
                    help="宿主指定的数据目录")
    args = ap.parse_args()

    data_dir = Path(args.data)
    data_dir.mkdir(parents=True, exist_ok=True)

    with build_chair(args.live, data_dir) as chair:
        demo_companionship(chair)
        demo_memory(chair)
        demo_mediation(chair)
    demo_async(data_dir)
    print("\n完成。注意：宿主项目里没有一行代码知道 AI 内部是怎么实现的。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
