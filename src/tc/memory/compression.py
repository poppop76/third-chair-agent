# -*- coding: utf-8 -*-
"""会话上下文压缩。

问题
    陪伴对话是**长跑**——一段关系可能聊几个月。
    会话历史全塞进上下文会：贵、慢、而且模型会被几百轮旧对话带偏
    （它开始复述三个月前的事，而不是接她现在这句）。

做法
    历史超过阈值时，把**旧的部分**压成一段摘要，
    只把**最近几轮**原样带进上下文。

    摘要**不是记忆**：
    它是「为了塞进上下文」的技术产物，是可丢弃的派生物。
    真正值得长期记住的东西，由记忆提取那一路单独判断、写进记忆层。
    所以摘要不进 memories/，它跟着会话走。

    与记忆层的分工：
        记忆层  = 她说过、值得长期记住的**事实**（跨会话、跨形态）
        摘要    = 这段会话到目前为止的**过程**（本会话内、可重建）
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..infra.atomicio import atomic_write_json

# 默认阈值：超过这么多 token 才压。
#
# 为什么不是更小：陪伴场景的上下文本来就不长，
# 太早压缩会把「她刚说的那句」也压掉，反而丢信息。
DEFAULT_THRESHOLD_TOKENS = 8000

# 压缩后保留最近几轮。
#
# 为什么是 3：最近三轮是「她现在在说什么」的最小可用窗口——
# 一问一答至少要两轮才接得住。
DEFAULT_KEEP_TURNS = 3

SUMMARY_SYSTEM = """你在给一段已经很长的对话做**过程摘要**。

写给「这枚椅子」自己看，所以用**第三人称**写「她」。

要写到的：
    - 她这段时间在经历什么（处境、情绪的走向）；
    - 已经说定的事（约定、计划、提到过的具体安排）；
    - 她反复在意的点。

不要写的：
    - 客套话、情绪的逐帧记录；
    - 你给她的建议或评价；
    - 推测（只写她说过的）。

**长度**：三到五句，像一段笔记，不像一段总结报告。
直接给正文，不要标题、不要列表、不要解释。
"""


@dataclass
class CompressionSnapshot:
    """一次压缩的产物。"""

    id: str = ""
    session_id: str = ""
    summary_text: str = ""
    covered_up_to_index: int = 0   # 摘要覆盖到第几条（不含）
    tail_start_index: int = 0      # 保留的尾部从第几条开始
    message_count: int = 0
    token_count: int = 0
    created_at: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id, "session_id": self.session_id,
            "summary_text": self.summary_text,
            "covered_up_to_index": self.covered_up_to_index,
            "tail_start_index": self.tail_start_index,
            "message_count": self.message_count,
            "token_count": self.token_count,
            "created_at": self.created_at,
        }

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> "CompressionSnapshot":
        return cls(
            id=str(d.get("id", "")), session_id=str(d.get("session_id", "")),
            summary_text=str(d.get("summary_text", "")),
            covered_up_to_index=int(d.get("covered_up_to_index", 0) or 0),
            tail_start_index=int(d.get("tail_start_index", 0) or 0),
            message_count=int(d.get("message_count", 0) or 0),
            token_count=int(d.get("token_count", 0) or 0),
            created_at=str(d.get("created_at", "")),
        )

    def as_context(self) -> dict[str, Any]:
        """进上下文的形状。

        用 system 而不是 user：摘要**不是她说的**，
        放进 user 消息里会让模型以为她在转述自己。
        但它也不是协议，所以措辞要像一段笔记，不像指令。
        """
        return {
            "role": "system",
            "content": ("【之前几轮聊过什么】（这是你自己对 earlier 对话的笔记，"
                        "不是她说的话）：\n" + self.summary_text),
        }


def estimate_tokens(messages: list[dict]) -> int:
    """粗估 token 数。

    为什么粗估够用：压缩的触发点是「够不够大」，
    不是「精确多少」。中英混排按 2 个字符 1 token 估，
    误差在 20% 以内——而阈值本来就留了余量。
    """
    total = 0
    for m in messages or []:
        total += len(str(m.get("content", ""))) // 2 + 4
    return total


class CompressionStore:
    """压缩快照的存储。跟着会话走，不进记忆层。"""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    def _load(self) -> list[dict]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except Exception:
                continue
        return out

    def list(self, session_id: str = "") -> list[CompressionSnapshot]:
        items = [CompressionSnapshot.from_json(d) for d in self._load()]
        if session_id:
            items = [s for s in items if s.session_id == session_id]
        return items

    def latest(self, session_id: str) -> CompressionSnapshot | None:
        items = self.list(session_id)
        return items[-1] if items else None

    def append(self, snap: CompressionSnapshot) -> CompressionSnapshot:
        rows = self._load()
        rows.append(snap.to_json())
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.path.with_suffix(".json"), {"items": rows})
        # 同时写一份 jsonl，方便人看
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(snap.to_json(), ensure_ascii=False) + "\n")
        return snap


def compress_history(client, history: list[dict], *, session_id: str = "",
                     keep_turns: int = DEFAULT_KEEP_TURNS,
                     threshold_tokens: int = DEFAULT_THRESHOLD_TOKENS,
                     store: CompressionStore | None = None,
                     on_summary=None) -> tuple[list[dict], CompressionSnapshot | None]:
    """压历史。返回 (新的历史, 快照或 None)。

    没超阈值就原样返回——**压缩是最后手段**，
    平时不动历史（她需要「上次说过什么」的原文，
    压成摘要就丢了细节）。
    """
    history = list(history or [])
    if len(history) <= keep_turns * 2:
        return history, None
    if estimate_tokens(history) < threshold_tokens:
        return history, None

    head = history[:-keep_turns] if keep_turns else history
    tail = history[-keep_turns:] if keep_turns else []
    transcript = "\n".join(
        f"{'她' if m.get('role') == 'user' else '我'}：{m.get('content', '')}"
        for m in head)
    try:
        from ..agent.channel import Channel, as_tool
        schema = {"type": "object",
                  "properties": {"summary": {"type": "string",
                                            "description": "三到五句的正文"}},
                  "required": ["summary"]}
        ch = Channel(client, submit_tool=as_tool("submit", "提交摘要", schema))
        res = ch.submit([{"role": "system", "content": SUMMARY_SYSTEM},
                         {"role": "user", "content": transcript}],
                        schema=schema, purpose="chat", temperature=0.2,
                        # 不能低于 Channel.MIN_TOKENS：推理模型的思维链
                        # 也吃 max_tokens，给小了会被截断在思维链里——
                        # 结果是「没提交」，压缩静默失效。
                        max_tokens=max(1200, Channel.MIN_TOKENS))
        text = ""
        if res.ok and isinstance(res.data, dict):
            text = str(res.data.get("summary", "") or "").strip()
    except Exception:
        text = ""
    if not text:
        # 压缩失败就**不压**——宁可上下文长一点，也不能丢历史。
        return history, None

    snap = CompressionSnapshot(
        id=f"cmp_{int(time.time() * 1000)}",
        session_id=session_id,
        summary_text=text,
        covered_up_to_index=len(head),
        tail_start_index=len(head),
        message_count=len(history),
        token_count=estimate_tokens(history),
        created_at=time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()),
    )
    if store is not None:
        store.append(snap)
    if on_summary is not None:
        try:
            on_summary(snap)
        except Exception:
            pass
    return [snap.as_context()] + tail, snap
