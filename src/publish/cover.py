from __future__ import annotations

import logging
import shutil
from pathlib import Path

logger = logging.getLogger(__name__)


def ensure_cover_art(assets_dir: Path, public_dir: Path, title: str = "TLDR DAILY") -> Path | None:
    """Ensure a 1400x1400 square podcast cover exists in assets/ and is copied to public/cover.jpg."""
    assets_dir.mkdir(parents=True, exist_ok=True)
    public_dir.mkdir(parents=True, exist_ok=True)

    asset_cover = assets_dir / "cover.jpg"
    public_cover = public_dir / "cover.jpg"

    if not asset_cover.exists():
        try:
            _generate_minimal_cover(asset_cover, title=title)
            logger.info("Generated default 1400x1400 podcast cover at %s", asset_cover)
        except Exception as exc:
            logger.warning("Could not auto-generate cover art (%s); continuing without cover.", exc)
            return None

    shutil.copy2(asset_cover, public_cover)
    return public_cover


def _generate_minimal_cover(output_path: Path, title: str = "TLDR DAILY") -> None:
    from PIL import Image, ImageDraw, ImageFont

    size = 1400
    img = Image.new("RGB", (size, size), color=(15, 23, 42))  # Deep slate navy
    draw = ImageDraw.Draw(img)

    # Subtle geometric accent bars (editorial podcast aesthetic)
    draw.rectangle([120, 120, 1280, 1280], outline=(56, 189, 248), width=8)
    draw.rectangle([160, 260, 420, 280], fill=(56, 189, 248))

    # Waveform motif along the lower third
    bar_heights = [60, 140, 220, 120, 290, 180, 340, 240, 160, 280, 190, 110, 70]
    start_x = 200
    bar_w = 46
    gap = 34
    base_y = 1040
    for idx, h in enumerate(bar_heights):
        x0 = start_x + idx * (bar_w + gap)
        color = (56, 189, 248) if idx % 2 == 0 else (129, 140, 248)
        draw.rounded_rectangle([x0, base_y - h, x0 + bar_w, base_y], radius=18, fill=color)

    # Try system sans-serif font, gracefully falling back to default bitmap font
    font_large = None
    font_sub = None
    for font_candidate in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "C:/Windows/Fonts/segoeuib.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
    ):
        if Path(font_candidate).exists():
            font_large = ImageFont.truetype(font_candidate, 136)
            font_sub = ImageFont.truetype(font_candidate, 54)
            break

    if font_large is None:
        font_large = ImageFont.load_default()
        font_sub = ImageFont.load_default()

    draw.text((160, 340), "TLDR", fill=(248, 250, 252), font=font_large)
    draw.text((160, 500), "DAILY PODCAST", fill=(56, 189, 248), font=font_sub)
    draw.text((160, 585), "PERSONAL TECH BRIEFING", fill=(148, 163, 184), font=font_sub)

    img.save(output_path, format="JPEG", quality=92)
