"""Compose an annotated showcase GIF and 2x2 inspection contact sheet from Edge E2E frames.

Uses Pillow only (zero extra dependencies). Strictly uses 100% synthetic sandbox frames.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


_HEADER_TITLE = "100% Synthetic Sandbox (@example.invalid)  |  Privacy-Preserving Hybrid GUI Agent v1.0"

_FRAME_SPECS = [
    (
        "frame_01_raw_synthetic.png",
        "STEP 1/4  Raw Edge DOM (Unredacted Local View)",
        "Contains email, phone, API key, unprefixed CN name, popup blocker & stripped-ARIA export icon.",
        (185, 28, 28),
    ),
    (
        "frame_02_sanitized_popup.png",
        "STEP 2/4  LocalPrivacyProxy (composite_cn) — Sent to VLM",
        "Typed reversible placeholders mask ALL PII (incl. CN name); modal popup stays unoccluded (Z-order fix).",
        (3, 105, 161),
    ),
    (
        "frame_03_after_dismiss_sanitized.png",
        "STEP 3/4  Popup Dismissed + Clean Sanitized State",
        "Blocking notice closed via real click; 0 raw PII leaked to planner prompt or screenshot.",
        (15, 118, 110),
    ),
    (
        "step_004_final_sanitized.png",
        "STEP 4/4  Local Resolve + SafetyGuard Block + Visual Export",
        "Same tokens copied & resolved locally into DOM; Delete blocked; stripped-ARIA icon clicked; 0-leak audit.",
        (21, 128, 61),
    ),
]


def _load_font(size: int) -> ImageFont.ImageFont:
    candidates = [
        "C:/Windows/Fonts/segoeui.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for path in candidates:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _annotate_frame(
    img_path: Path,
    step_title: str,
    subtitle: str,
    accent: tuple[int, int, int],
    target_width: int = 880,
) -> Image.Image:
    with Image.open(img_path) as raw:
        rgb = raw.convert("RGB")
        scale = target_width / rgb.width
        resized = rgb.resize((target_width, int(round(rgb.height * scale))), Image.Resampling.LANCZOS)

    banner_h = 74
    canvas = Image.new("RGB", (resized.width, resized.height + banner_h), (15, 23, 42))
    draw = ImageDraw.Draw(canvas)
    draw.rectangle([0, 0, canvas.width, 24], fill=(30, 41, 59))
    draw.rectangle([0, 24, canvas.width, banner_h], fill=accent)

    f_small = _load_font(12)
    f_title = _load_font(16)
    f_sub = _load_font(13)
    draw.text((14, 5), _HEADER_TITLE, fill=(203, 213, 225), font=f_small)
    draw.text((14, 28), step_title, fill=(255, 255, 255), font=f_title)
    draw.text((14, 50), subtitle, fill=(241, 245, 249), font=f_sub)
    canvas.paste(resized, (0, banner_h))
    return canvas


def build_demo_gif(
    session_dir: str | Path = "runs/playwright_e2e_v1/e2e_crm",
    out_gif: str | Path = "docs/figures/demo_privacy_proxy.gif",
    contact_sheet: str | Path = "runs/demo_gif_contact_sheet.png",
    duration_ms: int = 2100,
) -> tuple[Path, Path]:
    sdir = Path(session_dir)
    frames: list[Image.Image] = []
    for fname, title, sub, color in _FRAME_SPECS:
        p = sdir / fname
        if not p.is_file():
            raise FileNotFoundError(f"Missing demo frame: {p}")
        frames.append(_annotate_frame(p, title, sub, color, target_width=880))

    gif_path = Path(out_gif)
    gif_path.parent.mkdir(parents=True, exist_ok=True)
    pal_frames = [f.convert("P", palette=Image.Palette.ADAPTIVE, colors=128) for f in frames]
    pal_frames[0].save(
        gif_path,
        save_all=True,
        append_images=pal_frames[1:],
        duration=duration_ms,
        loop=0,
        optimize=True,
    )

    # Save 2x2 contact sheet for fast visual audit
    fw, fh = frames[0].size
    tw, th = fw // 2, fh // 2
    sheet = Image.new("RGB", (tw * 2 + 18, th * 2 + 18), (15, 23, 42))
    coords = [(6, 6), (tw + 12, 6), (6, th + 12), (tw + 12, th + 12)]
    for frame, (x, y) in zip(frames, coords):
        sheet.paste(frame.resize((tw, th), Image.Resampling.LANCZOS), (x, y))
    sheet_path = Path(contact_sheet)
    sheet_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(sheet_path, format="PNG")
    return gif_path, sheet_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Build annotated privacy-proxy demo GIF")
    parser.add_argument("--session-dir", default="runs/playwright_e2e_v1/e2e_crm")
    parser.add_argument("--out-gif", default="docs/figures/demo_privacy_proxy.gif")
    parser.add_argument("--contact-sheet", default="runs/demo_gif_contact_sheet.png")
    parser.add_argument("--duration-ms", type=int, default=2100)
    args = parser.parse_args()
    gif_p, sheet_p = build_demo_gif(args.session_dir, args.out_gif, args.contact_sheet, args.duration_ms)
    print(f"Saved GIF: {gif_p} ({gif_p.stat().st_size / 1024:.1f} KB)")
    print(f"Saved contact sheet: {sheet_p}")


if __name__ == "__main__":
    main()
