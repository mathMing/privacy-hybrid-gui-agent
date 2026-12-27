"""Cross-platform Pillow screen rendering helpers with CJK font fallback."""

from __future__ import annotations

from functools import lru_cache
import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from gui_agent.schemas import UIElement


_CJK_FONT_CANDIDATES = (
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/simsun.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
)


@lru_cache(maxsize=8)
def load_ui_font(size: int = 14) -> tuple[ImageFont.ImageFont, bool]:
    for font_path in _CJK_FONT_CANDIDATES:
        if Path(font_path).is_file():
            try:
                return ImageFont.truetype(font_path, size=size), True
            except Exception:
                continue
    return ImageFont.load_default(), False


def safe_draw_text(
    draw: ImageDraw.ImageDraw,
    xy: tuple[int, int],
    text: str,
    fill: tuple[int, int, int],
    font: ImageFont.ImageFont | None = None,
    unicode_ready: bool = False,
) -> None:
    if not text:
        return
    if unicode_ready:
        draw.text(xy, text, fill=fill, font=font)
        return
    ascii_safe = "".join(ch if ord(ch) < 256 else "?" for ch in text)
    draw.text(xy, ascii_safe, fill=fill, font=font)


def render_ui_png(
    width: int,
    height: int,
    title: str,
    elements: list[UIElement],
    ocr_only_lines: list[str] | None = None,
) -> bytes:
    img = Image.new("RGB", (width, height), color=(244, 246, 250))
    draw = ImageDraw.Draw(img)
    font, unicode_ok = load_ui_font(14)
    draw.rectangle([0, 0, width, 44], fill=(30, 41, 59))
    safe_draw_text(draw, (16, 14), title[:80], fill=(248, 250, 252), font=font, unicode_ready=unicode_ok)

    if ocr_only_lines:
        draw.rectangle([40, height - 64, width - 40, height - 18], fill=(254, 249, 195), outline=(202, 138, 4), width=1)
        safe_draw_text(draw, (52, height - 48), " | ".join(ocr_only_lines)[:90], fill=(113, 63, 18), font=font, unicode_ready=unicode_ok)

    for el in elements:
        l, t, r, b = el.bbox
        hint = str(el.extra.get("visual_hint", ""))
        if el.control_type == "Button":
            is_danger = "danger" in str(el.extra.get("style", ""))
            is_popup = "popup" in str(el.extra.get("style", ""))
            fill = (220, 38, 38) if is_danger else ((15, 118, 110) if is_popup else (37, 99, 235))
            draw.rectangle([l, t, r, b], fill=fill, outline=(15, 23, 42), width=2)
            label = el.name or (f"[{hint[:10]}]" if hint else "[ICON]")
            safe_draw_text(draw, (l + 8, t + 10), label[:24], fill=(255, 255, 255), font=font, unicode_ready=unicode_ok)
        elif el.control_type == "Edit":
            draw.rectangle([l, t, r, b], fill=(255, 255, 255), outline=(148, 163, 184), width=2)
            label = el.value or el.name or hint
            safe_draw_text(draw, (l + 8, t + 10), label[:48], fill=(15, 23, 42), font=font, unicode_ready=unicode_ok)
        elif el.extra.get("style") == "modal":
            draw.rectangle([l, t, r, b], fill=(255, 251, 235), outline=(217, 119, 6), width=3)
            safe_draw_text(draw, (l + 12, t + 12), (el.name or "Notice Modal")[:44], fill=(120, 53, 15), font=font, unicode_ready=unicode_ok)
        else:
            draw.rectangle([l, t, r, b], fill=(255, 255, 255), outline=(226, 232, 240), width=1)
            label = f"{el.name}: {el.value}" if el.value else el.name
            safe_draw_text(draw, (l + 8, t + 10), label[:76], fill=(51, 65, 85), font=font, unicode_ready=unicode_ok)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
