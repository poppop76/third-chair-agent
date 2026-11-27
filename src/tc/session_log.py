# -*- coding: utf-8 -*-
"""对话历史（会话内）。

**它和记忆层是两回事，别混。**

    对话历史  这一路说过的话。只在本会话内有效，不进记忆层，
              不跨会话，也不该被当成「值得记住的事实」。
    记忆层    值得长期记住的事（约定、计划、纪念日、偏好），
              跨会话，而且写在哪一层由门禁裁决。

为什么必须分开：如果对话历史也进记忆层，记忆层会积累一堆
「他说他今天很累」这种没价值的转述，越滚越脏，
还会稀释真正重要的记忆。

三条约束：
    1. **按 mode 分开**。私密倾诉（private）的话只在自己的 mode 里出现，
       切到普通对话时不会被带进上下文——否则私密内容就泄了。
       判断依据是**那一轮的 mode**，不是消息内容本身
       （同一句「我今天很难受」，chat 模式是普通对话，
       private 模式是私密倾诉）。
    2. **只在本地**。落在 state/ 下（已 gitignore）。
    3. **追加写**。每轮一行，不重写整个文件——崩了最多丢最后一行。
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ChatLog:
    """会话内的对话历史。

    落盘格式：state/sessions/<sid>.jsonl，一行一条记录。
    """

    def __init__(self, root: Path | str | None = None,
                 me: str = "A") -> None:
        # 会话历史**按身份隔离**。
        # 不隔离的话，两个身份共用同一个 sid，A 的对话会被当成
        # B 的上下文喂给模型——这是跨用户泄露的一条路径：
        # 它**不经过记忆层**，所以隐私闸门拦不住它。
        self.me = me
        self.root = Path(root) if root is not None else None
        self.dir = (self.root / "sessions") if self.root is not None else None
        if self.dir is not None:
            self.dir.mkdir(parents=True, exist_ok=True)
        self._mem: dict[str, list[dict]] = {}

    # ---------- 路径 ----------

    def _key(self, sid: str) -> str:
        """落盘键：带身份前缀。"""
        return "%s__%s" % (self.me, sid)

    def path(self, sid: str) -> Path:
        assert self.dir is not None
        return self.dir / f"{self._key(sid)}.jsonl"

    # ---------- 写入 ----------

    def append(self, sid: str, role: str, text: str, *,
               mode: str = "chat", ts: str | None = None) -> dict:
        """追加一条。

        role: user | assistant
        mode: 这一轮所在的形态（chat / private / mediation）
        """
        from .util.text import safe_text
        rec = {"ts": ts or _now(), "role": role, "mode": mode,
               "text": safe_text(text or "")}
        if self.dir is None:
            self._mem.setdefault(self._key(sid), []).append(rec)
            return rec
        with open(self.path(sid), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return rec

    def append_turn(self, sid: str, user_text: str, assistant_text: str, *,
                    mode: str = "chat") -> None:
        """一轮对话 = 用户一条 + AI 一条。"""
        self.append(sid, "user", user_text, mode=mode)
        self.append(sid, "assistant", assistant_text, mode=mode)

    # ---------- 读取 ----------

    def read(self, sid: str, *, mode: str | None = None,
             limit: int | None = None) -> list[dict]:
        """读会话记录。

        mode 给定时**只返回那个 mode 的记录**——
        私密倾诉的内容不会因为切到普通对话就被带进上下文。
        """
        recs = self._read_all(sid)
        if mode:
            recs = [r for r in recs if r.get("mode") == mode]
        if limit is not None and limit >= 0:
            recs = recs[-limit:]
        return recs

    def context(self, sid: str, *, mode: str | None = None,
                turns: int = 6) -> list[dict]:
        """给模型当上下文用的消息列表。

        只取**完整的轮**（用户+AI 各一条）——半轮对话喂进去
        会让模型看到「用户问了」却没有回答，行为会很怪。
        """
        recs = self.read(sid, mode=mode)
        pairs: list[dict] = []
        i = 0
        while i + 1 < len(recs):
            if recs[i].get("role") == "user" and recs[i + 1].get("role") == "assistant":
                pairs.append({"role": "user", "content": recs[i].get("text", "")})
                pairs.append({"role": "assistant",
                              "content": recs[i + 1].get("text", "")})
                i += 2
            else:
                i += 1
        if turns >= 0:
            pairs = pairs[-turns * 2:]
        return pairs

    def _read_all(self, sid: str) -> list[dict]:
        if self.dir is None:
            return list(self._mem.get(self._key(sid), []))
        p = self.path(sid)
        if not p.exists():
            return []
        out: list[dict] = []
        try:
            with open(p, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except Exception:
                        # 崩在写入中途的行是残的——跳过，不要让整个历史读不出来。
                        continue
                    if isinstance(rec, dict):
                        out.append(rec)
        except OSError:
            return []
        return out

    # ---------- 会话 ----------

    def create(self, sid: str | None = None) -> str:
        """新建一个会话，返回它的 id。"""
        sid = sid or self._new_id()
        if self.dir is None:
            self._mem.setdefault(self._key(sid), [])
        else:
            p = self.path(sid)
            if not p.exists():
                p.touch()
        return sid

    @staticmethod
    def _new_id() -> str:
        return datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]

    def sessions(self) -> list[dict]:
        """列出所有会话：id、开始时间、最后活动时间、轮数。"""
        out: list[dict] = []
        if self.dir is None:
            pref = self.me + "__"
            for sid, recs in self._mem.items():
                if not sid.startswith(pref):
                    continue
                out.append(self._summary(sid[len(pref):], recs))
            return out
        pref = self.me + "__"
        for p in sorted(self.dir.glob("*.jsonl")):
            sid = p.stem
            if not sid.startswith(pref):
                continue          # 别人的会话不看
            out.append(self._summary(sid[len(pref):],
                                     self._read_all(sid[len(pref):])))
        out.sort(key=lambda s: s.get("updated_at") or "", reverse=True)
        return out

    @staticmethod
    def _summary(sid: str, recs: list[dict]) -> dict:
        turns = sum(1 for r in recs if r.get("role") == "user")
        return {
            "id": sid,
            "turns": turns,
            "started_at": recs[0].get("ts", "") if recs else "",
            "updated_at": recs[-1].get("ts", "") if recs else "",
        }

    def exists(self, sid: str) -> bool:
        if self.dir is None:
            return self._key(sid) in self._mem
        return self.path(sid).exists()

    def delete(self, sid: str) -> bool:
        if self.dir is None:
            return self._mem.pop(self._key(sid), None) is not None
        p = self.path(sid)
        if p.exists():
            p.unlink()
            return True
        return False

    # ---------- 当前会话指针 ----------

    @property
    def _pointer(self) -> Path | None:
        """当前会话指针：按身份分文件。

        共享一个指针的话，A 新建会话会把 B 也切走。
        """
        if self.root is None:
            return None
        return self.root / "sessions" / f"{self.me}.current"

    def current_id(self, default: str = "default") -> str:
        """当前会话 id（跨进程保留）。"""
        p = self._pointer
        if p is None or not p.exists():
            return default
        try:
            sid = p.read_text(encoding="utf-8").strip()
        except OSError:
            return default
        return sid or default

    def set_current(self, sid: str) -> None:
        p = self._pointer
        if p is None:
            return
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(sid, encoding="utf-8")
        os.replace(tmp, p)
