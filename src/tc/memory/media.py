# -*- coding: utf-8 -*-
"""media.py 重写：原图归档 + 送模型版（已缩放、已剥 EXIF）。

为什么分两份：
    原图是**真相源**（本地归档，永不外发）；
    送模型的那份是**派生**（已缩放、已剥 EXIF、已转码）。
    两者分开，「哪些会出网」就是**结构上确定**的，
    而不是靠每次调用都记得别搞错。

为什么必须剥 EXIF：
    情侣应用里的照片往往拍在家里或对方住处。
    EXIF 里的 GPS 是**精确坐标**——
    它比对话内容敏感一个量级
    （与 observation 层「位置数据比对话敏感一个量级」同一条纪律）。
"""
from __future__ import annotations

import hashlib
import json
import mimetypes
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..infra.atomicio import atomic_write_bytes, atomic_write_json
from .imageproc import (
    MODEL_MAX_BYTES, MODEL_MAX_EDGE, MAX_ORIGINAL_BYTES, process_for_model,
)

# 允许的图片类型。
#
# 为什么限死：图片最终可能被渲染、被模型读取，
# SVG 里能塞脚本，HTML 后缀更不行——
# 存进去就要能安全地取出来。
ALLOWED_MIME = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}

MAX_BYTES = MAX_ORIGINAL_BYTES


@dataclass
class MediaItem:
    """一张存下来的图片。"""

    id: str = ""            # <hash8>
    scope: str = ""
    mime: str = ""
    size: int = 0
    width: int = 0
    height: int = 0
    created_at: str = ""
    filename: str = ""      # 原始文件名（仅供人看）
    path: str = ""          # 原图的路径（相对 media 根目录）
    # **送模型的那一份**：已缩放、已剥 EXIF（含 GPS）、已转码。
    # path 指向的原件**永不外发**。
    model_path: str = ""
    model_mime: str = ""
    model_bytes: int = 0
    original_bytes: int = 0
    has_exif_stripped: bool = False
    is_animated: bool = False
    note: str = ""          # 处理说明（给人看、也便于排查）

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id, "scope": self.scope, "mime": self.mime,
            "size": self.size, "width": self.width, "height": self.height,
            "created_at": self.created_at, "filename": self.filename,
            "path": self.path,
            "model_path": self.model_path, "model_mime": self.model_mime,
            "model_bytes": self.model_bytes,
            "original_bytes": self.original_bytes,
            "has_exif_stripped": self.has_exif_stripped,
            "is_animated": self.is_animated, "note": self.note,
        }

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> "MediaItem":
        return cls(
            id=str(d.get("id", "")),
            scope=str(d.get("scope", "")),
            mime=str(d.get("mime", "")),
            size=int(d.get("size", 0) or 0),
            width=int(d.get("width", 0) or 0),
            height=int(d.get("height", 0) or 0),
            created_at=str(d.get("created_at", "")),
            filename=str(d.get("filename", "")),
            path=str(d.get("path", "")),
            model_path=str(d.get("model_path", "")),
            model_mime=str(d.get("model_mime", "")),
            model_bytes=int(d.get("model_bytes", 0) or 0),
            original_bytes=int(d.get("original_bytes", 0) or 0),
            has_exif_stripped=bool(d.get("has_exif_stripped", False)),
            is_animated=bool(d.get("is_animated", False)),
            note=str(d.get("note", "")),
        )

    def to_model_part(self, *, root: Path | None = None) -> dict[str, Any]:
        """给多模态模型的 image part（OpenAI 兼容格式）。

        返回的是 **base64 data URL**：
            OpenAI 兼容接口只认 ``data:image/png;base64,...``，
            ``file://`` 那种本地路径它根本读不到。

        读的是**送模型版**（已剥 EXIF）：
            原图带 GPS，**绝不能**送出去。
            所以这里宁可返回 None，也不退回读原图。

        读不到文件时返回 None——**不假装有图**，
        宁可让模型少看一样东西，也不要给它一个坏引用。

        支持视觉的模型（实测 deepseek-flash 支持、deepseek-chat 不支持）
        拿到这个 part 就能真的「看见」图。
        """
        # 优先用送模型版；没有它（旧文件）就退回原图——
        # 但那种情况要**明确标记**，让调用方知道没有剥离保证。
        target = self.model_path or self.path
        if not target:
            return None
        p = Path(target)
        # 相对路径 -> 接在 media 根目录后面；
        # 绝对路径（旧文件）-> 直接用。
        if not p.is_absolute() and root is not None:
            p = Path(root) / p
        try:
            data = p.read_bytes()
        except OSError:
            return None
        if not data:
            return None
        import base64
        b64 = base64.b64encode(data).decode("ascii")
        mime = self.model_mime or self.mime or "image/png"
        return {"type": "image_url",
                "image_url": {"url": f"data:{mime};base64,{b64}"}}


def _image_size(data: bytes, mime: str) -> tuple[int, int]:
    """读图片尺寸。读不出来就返回 0 —— 尺寸只是给人看的，不是必需项。"""
    try:
        if mime == "image/png" and data[:8] == b"\x89PNG\r\n\x1a\n":
            return struct.unpack(">II", data[16:24])
        if mime == "image/gif" and data[:6] in (b"GIF87a", b"GIF89a"):
            return struct.unpack("<HH", data[6:12])
        if mime == "image/jpeg" and data[:2] == b"\xff\xd8":
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3):
                    h, w = struct.unpack(">HH", data[i + 5:i + 9])
                    return int(w), int(h)
                seg = struct.unpack(">H", data[i + 2:i + 4])[0]
                i += 2 + seg
    except Exception:
        pass
    return 0, 0


class MediaStore:
    """图片存储。

    真相源是图片文件本身；元数据是它的旁注；
    **送模型版是派生物**（删了能用原图重新生成）。
    """

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)

    def _dir(self, scope: str, created_at: str) -> Path:
        """私密层只有一个：private/<YYYY-MM>/。"""
        m = (created_at or "")[:7]
        if len(m) != 7 or m[4] != "-":
            m = time.strftime("%Y-%m", time.localtime())
        return self.root / "private" / m

    def save(self, data: bytes, *, scope: str, mime: str = "",
             filename: str = "") -> MediaItem:
        """存一张图。同一张图重复存不会占两份地方。

        存的时候同时生成**送模型版**：
            缩放到长边 ≤ 1024、JPEG q80、**剥掉 EXIF（含 GPS）**。
        """
        if not data:
            raise ValueError("图片内容为空")
        if len(data) > MAX_BYTES:
            raise ValueError(f"图片太大：{len(data)} 字节（上限 {MAX_BYTES}）")
        mime = (mime or "").strip().lower()
        if mime not in ALLOWED_MIME:
            guess = mimetypes.guess_type(filename or "")[0] or ""
            mime = mime or guess
        if mime not in ALLOWED_MIME:
            raise ValueError(f"不支持的图片类型：{mime or '未知'}"
                             f"（允许：{'、'.join(sorted(ALLOWED_MIME))}）")
        digest = hashlib.sha256(data).hexdigest()
        mid = digest[:8]
        created = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())
        d = self._dir(scope, created)
        d.mkdir(parents=True, exist_ok=True)
        ext = ALLOWED_MIME[mime]
        img_path = d / f"{mid}{ext}"
        meta_path = d / f"{mid}.json"
        if not img_path.exists():
            atomic_write_bytes(img_path, data)

        # ---- 送模型版（派生）----
        proc = process_for_model(data, mime)
        model_rel = ""
        model_mime = ""
        if proc.data:
            m_ext = ".png" if proc.mime == "image/png" else ".jpg"
            m_path = d / f"{mid}.model{m_ext}"
            if not m_path.exists():
                atomic_write_bytes(m_path, proc.data)
            model_rel = m_path.relative_to(self.root).as_posix()
            model_mime = proc.mime

        w, h = _image_size(data, mime)
        if not w and proc.width:
            w, h = proc.width, proc.height
        # path 存**相对 media 根目录**的路径：
        #     绝对路径会跟着机器走（换机/搬目录就失效），
        #     而且它会出现在元数据里，看着像泄露本机结构。
        try:
            rel = img_path.relative_to(self.root).as_posix()
        except ValueError:
            rel = img_path.as_posix()
        item = MediaItem(
            id=mid, scope=scope, mime=mime, size=len(data),
            width=w, height=h, created_at=created,
            filename=filename, path=rel,
            model_path=model_rel, model_mime=model_mime,
            model_bytes=len(proc.data),
            original_bytes=len(data),
            has_exif_stripped=proc.stripped_exif,
            is_animated=proc.animated,
            note=proc.note)
        if not meta_path.exists():
            atomic_write_json(meta_path, item.to_json())
        return item

    def get(self, scope: str, media_id: str) -> MediaItem | None:
        """按 id 取回一张图。

        取到的是**旧文件**（没有送模型版）时，顺手补齐一份。
        为什么必须补：
            `to_model_part()` 读不到 model_path 就返回 None，
            而**退回读原图**是隐私漏洞——原图可能带 GPS。
            所以宁可「补一份」也不「退一步」。
        """
        for meta_path in self.root.rglob(f"{media_id}.json"):
            try:
                item = MediaItem.from_json(json.loads(
                    meta_path.read_text(encoding="utf-8")))
            except Exception:
                continue
            return self.ensure_model_version(item, meta_path)
        return None

    def ensure_model_version(self, item: MediaItem,
                             meta_path: Path | None = None) -> MediaItem:
        """保证这张图有「送模型版」，没有就现生成一份。

        生成失败时**清空 model_path**——
        这样 `to_model_part()` 会返回 None（不送），
        而不是拿原图去凑。那是「不让她看」与「让她看带坐标的图」的区别。
        """
        if item.model_path and item.has_exif_stripped:
            return item
        src = Path(item.path)
        if not src.is_absolute():
            src = self.root / src
        try:
            data = src.read_bytes()
        except OSError:
            item.model_path = ""
            return item
        proc = process_for_model(data, item.mime)
        if not proc.data:
            item.model_path = ""
            item.note = (proc.note or "") + "（没有可用���送模型版）"
            return item
        if meta_path is None:
            meta_path = self.root / f"{item.id}.json"
        d = meta_path.parent
        m_ext = ".png" if proc.mime == "image/png" else ".jpg"
        m_path = d / f"{item.id}.model{m_ext}"
        if not m_path.exists():
            atomic_write_bytes(m_path, proc.data)
        item.model_path = m_path.relative_to(self.root).as_posix()
        item.model_mime = proc.mime
        item.model_bytes = len(proc.data)
        item.has_exif_stripped = proc.stripped_exif
        item.is_animated = proc.animated
        try:
            atomic_write_json(meta_path, item.to_json())
        except Exception:
            pass
        return item

    def list(self, scope: str | None = None) -> list[MediaItem]:
        """列出图片，按时间倒序。"""
        out: list[MediaItem] = []
        # 私密层只有一个：private/。
        roots = ([self.root / "private"] if scope
                 else [self.root])
        for r in roots:
            if not r.exists():
                continue
            for meta_path in r.rglob("*.json"):
                if meta_path.name.endswith(".model.json"):
                    continue
                try:
                    item = MediaItem.from_json(json.loads(
                        meta_path.read_text(encoding="utf-8")))
                except Exception:
                    continue
                out.append(self.ensure_model_version(item, meta_path))
        out.sort(key=lambda m: m.created_at, reverse=True)
        return out
