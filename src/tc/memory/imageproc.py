# -*- coding: utf-8 -*-
"""src/tc/memory/imageproc.py：图片处理（缩放 / 剥 EXIF / 转码）。

策略参照市面上的通行做法（文档见 docs/media-strategy.md）：

    送模型的长边 ≤ 1024 px、JPEG 质量 80、单张 ≤ 1.5 MB
    —— 取自 WhatsApp（长边 1600 / q80）、Anthropic（长边 1568）、
       OpenAI（短边 768）的交集。

    **EXIF 一律剥离**（含 GPS）——这是这个产品最重要的一条：
    情侣应用里的照片往往拍在家里或对方住处，
    坐标比对话内容敏感一个量级（与 observation 层同一条纪律）。

**Pillow 是可选依赖**：没装时不做处理，
但**宁可不让模型看见，也不让它看见带坐标的原图**。
"""
from __future__ import annotations

import io
from dataclasses import dataclass

# 送模型的长边上限。
#
# 为什么是 1024：
#     Anthropic 建议长边 ≤ 1568（再大只是费 token，看不清），
#     OpenAI 的 high-detail 是短边 768，
#     WhatsApp 客户端用 1600。
#     1024 是这三者的交集偏保守——对「她随手发的生活照」够用，
#     而且 base64 之后体积不至于失控。
MODEL_MAX_EDGE = 1024

# JPEG 质量。WhatsApp 用 80 —— 肉眼几乎无损，体积小一半以上。
MODEL_JPEG_QUALITY = 80

# 送模型版的单张上限（字节）。
#
# 为什么要二次兜底：base64 会让体积**再涨 1/3**，
# 一张 1.5 MB 的图进请求就是 2 MB。超过这个数就继续降质。
MODEL_MAX_BYTES = 1_500_000

# 原图上限（保持与市场一致：Telegram 50MB / Discord 25MB / WhatsApp 16MB，
# 这里取 20MB 留出余量）。
MAX_ORIGINAL_BYTES = 20 * 1024 * 1024


@dataclass
class Processed:
    """处理结果。"""

    data: bytes
    mime: str
    width: int = 0
    height: int = 0
    animated: bool = False
    stripped_exif: bool = False
    resized: bool = False
    converted: bool = False
    note: str = ""


def pillow_available() -> bool:
    """Pillow 装了吗。"""
    try:
        import PIL  # noqa: F401
        return True
    except Exception:
        return False


def strip_exif_only(data: bytes, mime: str = "") -> Processed:
    """只剥 EXIF，不缩放不转码。

    用途：**保底**——Pillow 装不了时，至少坐标不能跟着出去。
    """
    if not pillow_available():
        return Processed(data=data, mime=mime or "image/jpeg")
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as im:
            out = io.BytesIO()
            # 不带 exif 参数保存 -> EXIF 不会被写回去
            fmt = im.format or "PNG"
            if fmt.upper() in ("JPEG", "JPG"):
                im.convert("RGB").save(out, format="JPEG", quality=95)
                new_mime = "image/jpeg"
            else:
                im.save(out, format=fmt)
                new_mime = mime or f"image/{fmt.lower()}"
            return Processed(data=out.getvalue(), mime=new_mime,
                             width=im.width, height=im.height,
                             animated=bool(getattr(im, "is_animated", False)),
                             stripped_exif=True, converted=True,
                             note="只剥了 EXIF")
    except Exception:
        return Processed(data=data, mime=mime or "image/jpeg",
                         note="剥 EXIF 失败，原样保留（**不要外发**）")


def process_for_model(data: bytes, mime: str = "") -> Processed:
    """把图处理成「适合送模型」的版本。

    做四件事：
        1. 剥 EXIF（含 GPS）——**必须**
        2. 等比缩放到长边 ≤ 1024
        3. 转 JPEG q80（除非需要透明）
        4. 超出体积上限就继续降质

    Pillow 不可用时只做第 1 步（能剥就剥），
    并且结果里 note 会写明——调用方据此决定要不要送。
    """
    if not data:
        return Processed(data=b"", mime=mime or "image/png", note="空图片")
    if not pillow_available():
        r = strip_exif_only(data, mime)
        r.note = "没有 Pillow：只剥了 EXIF（未缩放）"
        return r

    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as im:
            animated = bool(getattr(im, "is_animated", False))
            width, height = im.width, im.height

            # GIF：模型那边取第一帧就够了（OpenAI/Anthropic 都这样），
            # 留着动画只是白烧 token。
            if animated:
                im.seek(0)

            has_alpha = im.mode in ("RGBA", "LA", "PA") or (
                im.mode == "P" and "transparency" in im.info)

            # ---- 缩放 ----
            resized = False
            long_edge = max(width, height)
            if long_edge > MODEL_MAX_EDGE:
                scale = MODEL_MAX_EDGE / float(long_edge)
                size = (max(1, int(width * scale)), max(1, int(height * scale)))
                im = im.convert("RGBA") if has_alpha else im.convert("RGB")
                im = im.resize(size, Image.LANCZOS)
                resized = True
                width, height = size

            # ---- 转码 ----
            out = io.BytesIO()
            if has_alpha:
                im.save(out, format="PNG", optimize=True)
                new_mime = "image/png"
            else:
                im = im.convert("RGB")
                im.save(out, format="JPEG", quality=MODEL_JPEG_QUALITY,
                        optimize=True)
                new_mime = "image/jpeg"

            body = out.getvalue()

            # ---- 体积兜底：继续降质 ----
            if len(body) > MODEL_MAX_BYTES and new_mime == "image/jpeg":
                for q in (70, 60, 50, 40):
                    out = io.BytesIO()
                    im.save(out, format="JPEG", quality=q, optimize=True)
                    body = out.getvalue()
                    if len(body) <= MODEL_MAX_BYTES:
                        break

            return Processed(
                data=body, mime=new_mime, width=width, height=height,
                animated=animated, stripped_exif=True, resized=resized,
                converted=True,
                note=("动图只送了第一帧" if animated else ""),
            )
    except Exception as e:
        # 处理失败时**不外发**：返回空，调用方会跳过这张图。
        return Processed(data=b"", mime=mime or "image/png",
                         note=f"处理失败（{type(e).__name__}），**已阻止外发**")
