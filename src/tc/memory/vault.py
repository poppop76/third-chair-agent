# -*- coding: utf-8 -*-
"""记忆的展示视图、导出包、彻底删除。

存储形态的结论（2026-11-28 定）
--------------------------------
    真相源仍然是 **Markdown 原文**；向量只做检索索引；**不引入数据库**。

    为什么不用向量当展示源
        向量不可读、不可编辑、不可导出。
        前端要显示的是「AI 记得我什么」——那必须是**人能读的字**。
        向量回答的是「怎么找」，不是「是什么」。
        把向量当真相源，等于把「AI 记得什么」变成用户看不懂的东西。

    为什么不用数据库
        当前规模（几千条）MD + 文件级向量完全够用，检索 30–80 ms。
        数据库换来的只是「前端能查」——而前端本来就不该直接读文件，
        它该走一层 API。多一个依赖（SQLite 也要驱动），
        换来的只是把同一件事做两遍。
        而且 MD 的可携带性是**天然的**：导出 = 复制目录，任何工具都能读；
        数据库要另外写一个导出器，还要保证它跟库里的内容一致。

    所以前端的正确姿势
        引擎侧保持 MD 真相源
          -> 暴露一个**列表 API**（结构化 JSON，带过滤 / 分页）
          -> 前端自己渲染。
        要显示原文、要改、要导出，拿到的都是原文，不是向量、不是行号。

    这个模块提供三件事
        display_view   给前端的列表视图
        export_bundle  给用户的导出包（一切可读的东西）
        wipe_scope     彻底删除某一层
"""

from __future__ import annotations

from typing import Any, Iterable


def display_view(items: Iterable[Any], *, limit: int = 50, offset: int = 0,
                 kinds: Iterable[str] | None = None,
                 query: str | None = None,
                 since: str | None = None, until: str | None = None,
                 scopes: Iterable[str] | None = None) -> dict:
    """把记忆条目整理成前端能直接渲染的形状。

    为什么要有这一层：存储给的是「一层一个文件、条目在文件里」，
    前端要的是「一页条目 + 过滤条件」。
    这一层只做**形状转换与筛选**，一条内容都不改。

    limit <= 0 表示不分页（导出用得上）。
    """
    kinds = set(kinds) if kinds else None
    scopes = set(scopes) if scopes else None
    rows: list[dict] = []
    for it in items:
        scope = str(getattr(it, "scope", "") or "")
        if scopes and scope not in scopes:
            continue
        kind = str(getattr(it, "fact_type", "") or "")
        if kinds and kind not in kinds:
            continue
        text = str(getattr(it, "text", "") or "")
        if query and query not in text:
            continue
        created = str(getattr(it, "created_at", "") or "")
        updated = str(getattr(it, "last_updated", "") or created or "")
        if since and updated and updated < since:
            continue
        if until and updated and updated > until:
            continue
        rows.append({
            "id": str(getattr(it, "content_hash", "") or ""),
            "scope": scope,
            "type": kind,
            "text": text,
            "owner": getattr(it, "owner", None),
            "created_at": created,
            "updated_at": updated,
            "mentions": int(getattr(it, "mentions", 1) or 1),
            "topics": list(getattr(it, "topic", []) or []),
        })
    rows.sort(key=lambda r: (r["updated_at"], r["id"]), reverse=True)
    total = len(rows)
    page = rows[offset:] if limit and limit > 0 else rows[offset:]
    if limit and limit > 0:
        page = page[:limit]
    return {"total": total, "offset": offset, "limit": limit, "items": page}


def export_bundle(items: Iterable[Any], *, scopes: Iterable[str] | None = None,
                  episodes: Iterable[Any] | None = None,
                  hints: Iterable[Any] | None = None,
                  sessions: Iterable[Any] | None = None,
                  observations: Iterable[Any] | None = None,
                  persona: dict | None = None,
                  permissions: dict | None = None,
                  extra: dict | None = None) -> dict:
    """导出包：一切可读的东西，按层分好。

    为什么是「一个字典」而不是一堆文件：宿主可能把它塞进一个 JSON 响应，
    也可能写成一份文件——两种都要，所以先给结构。

    导出的每一条都是**原文**：用户拿到的应该是「AI 记得我什么」这句话本身，
    不是向量、不是行号、不是内部 id。
    """
    scopes = set(scopes) if scopes else None
    by_scope: dict[str, list[dict]] = {}
    for it in items:
        scope = str(getattr(it, "scope", "") or "")
        if scopes and scope not in scopes:
            continue
        by_scope.setdefault(scope, []).append({
            "id": str(getattr(it, "content_hash", "") or ""),
            "type": str(getattr(it, "fact_type", "") or ""),
            "text": str(getattr(it, "text", "") or ""),
            # owner 要带上：**迁移是换设备，不是换人**——
            # 身份得跟着这条记忆走，不然还原出来就成别人的了。
            "owner": str(getattr(it, "owner", "") or ""),
            "created_at": str(getattr(it, "created_at", "") or ""),
            "updated_at": str(getattr(it, "last_updated", "") or ""),
            "mentions": int(getattr(it, "mentions", 1) or 1),
            "topics": list(getattr(it, "topic", []) or []),
        })
    out: dict[str, Any] = {
        "format": "third-chair-memory-export/v1",
        "memories": by_scope,
        "counts": {k: len(v) for k, v in by_scope.items()},
    }
    if episodes is not None:
        out["episodes"] = [_ep_view(e) for e in episodes]
    if hints is not None:
        out["hints"] = [_hint_view(h) for h in hints]
    if sessions is not None:
        out["sessions"] = list(sessions)
    if observations is not None:
        # 观察数据按天存，每天一坨。存成 list 而不是 dict，
        # 因为**日期会重复**（同一天多次写），dict 会覆盖掉。
        out["observations"] = list(observations)
    if persona is not None:
        out["persona"] = dict(persona)
    if permissions is not None:
        out["permissions"] = dict(permissions)
    if extra:
        out.update(extra)
    return out


def _ep_view(ep: Any) -> dict:
    """一个话题段的视图。

    **turns 导出的是内容，不是条数**——
    迁移的意义就是「把对话搬过去」，
    只导出「这一段有 7 句话」等于什么都没搬。
    """
    return {
        "id": str(getattr(ep, "episode_id", "") or getattr(ep, "id", "") or ""),
        "scope": str(getattr(ep, "scope", "") or ""),
        "topic": str(getattr(ep, "topic", "") or ""),
        "session_id": str(getattr(ep, "session_id", "") or ""),
        "started_at": str(getattr(ep, "started_at", "") or ""),
        "closed": not bool(getattr(ep, "is_open", True)),
        "turns": [
            {
                "ts": str(getattr(t, "ts", "") or ""),
                "role": str(getattr(t, "role", "") or "user"),
                "mode": str(getattr(t, "mode", "") or "chat"),
                "text": str(getattr(t, "text", "") or ""),
            }
            for t in (getattr(ep, "turns", []) or [])
        ],
    }


def _hint_view(h: Any) -> dict:
    """一条提示的视图。

    **收发方要导**——不然迁过去的提示不知道该放谁池子里。
    """
    return {
        "id": str(getattr(h, "id", "") or ""),
        "text": str(getattr(h, "text", "") or ""),
        "label": str(getattr(h, "label", "") or ""),
        "status": str(getattr(h, "status", "") or ""),
        "to_user": str(getattr(h, "to_user", "") or ""),
        "from_user": str(getattr(h, "from_user", "") or ""),
        "basis": str(getattr(h, "basis", "") or ""),
        "note": str(getattr(h, "note", "") or ""),
        "created_at": str(getattr(h, "created_at", "") or ""),
    }


def wipe_scope(store, index, scope: str, *, episodes=None,
               hints=None) -> dict:
    """把某一层彻底删掉。

    删的：MD 文件 + 索引分片 + 话题段 + 提示。
    不删的：日志——那是运行痕迹，有自己的保留期，
    而且日志里本来就不该出现记忆原文。

    返回删掉了多少：用户要一个交代。
    """
    files = 0
    entries = 0
    for md in list(store.files(scope)):
        try:
            entries += len(store.read_entries(md))
        except Exception:
            entries += 0
        if index is not None:
            try:
                index._release(md)
            except Exception:
                pass
        try:
            md.unlink()
            files += 1
        except OSError:
            pass
    try:
        store.invalidate_cache()
    except Exception:
        pass
    ep_n = 0
    if episodes is not None:
        try:
            ep_n = int(episodes.clear(scope) or 0)
        except Exception:
            ep_n = 0
    hint_n = 0
    if hints is not None:
        try:
            hint_n = int(hints.clear(scope) or 0)
        except Exception:
            hint_n = 0
    return {"scope": scope, "files": files, "entries": entries,
            "episodes": ep_n, "hints": hint_n}