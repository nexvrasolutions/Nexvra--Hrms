#!/usr/bin/env python3
"""Generate the PWA icon set from the official brand logo.

The brand logo is the single source of truth (brand/nexvra-logo.svg, copied to
public/brand by scripts/sync-brand.mjs). This script rasterises it, trims the black
margin around the mark, and composes square icons:

  public/icons/icon-192.png            "any" purpose, mark fills ~76% of the canvas
  public/icons/icon-512.png            "any" purpose, mark fills ~76% of the canvas
  public/icons/maskable-192.png        "maskable": mark inside the 80% safe zone
  public/icons/maskable-512.png        "maskable": mark inside the 80% safe zone
  public/icons/apple-touch-icon.png    180x180, opaque (iOS ignores transparency)

Requires Pillow and rsvg-convert:
    sudo apt-get install librsvg2-bin
    backend/.venv/bin/python frontend/scripts/build-pwa-icons.py

The generated PNGs are committed, so a frontend-only build never needs this script.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from PIL import Image

FRONTEND = Path(__file__).resolve().parent.parent
REPO = FRONTEND.parent
BRAND_SVG = REPO / "brand" / "nexvra-logo.svg"
BRAND_SVG_COPY = FRONTEND / "public" / "brand" / "nexvra-logo.svg"
OUT_DIR = FRONTEND / "public" / "icons"

# The official logo carries its own black plate; a black canvas keeps the mark seamless
# (the manifest background_color is used only for the splash screen).
BACKGROUND = (0, 0, 0)
RENDER_WIDTH = 2048
MARK_THRESHOLD = 24  # max channel value above which a pixel is considered part of the mark


def source_svg() -> Path:
    if BRAND_SVG.exists():
        return BRAND_SVG
    if BRAND_SVG_COPY.exists():
        return BRAND_SVG_COPY
    raise SystemExit("build-pwa-icons: no brand SVG found")


def render(svg: Path) -> Image.Image:
    """Rasterise the SVG to a temporary PNG (rsvg-convert keeps the vector quality)."""
    tmp = Path("/tmp/nexvra-logo-render.png")
    try:
        subprocess.run(
            ["rsvg-convert", "-w", str(RENDER_WIDTH), str(svg), "-o", str(tmp)],
            check=True,
            capture_output=True,
        )
        return Image.open(tmp).convert("RGB")
    except FileNotFoundError:
        raise SystemExit("build-pwa-icons: rsvg-convert is required (apt-get install librsvg-bin)") from None
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"build-pwa-icons: rsvg-convert failed: {exc.stderr.decode()[:400]}") from None


def mark_bbox(image: Image.Image) -> tuple[int, int, int, int]:
    """Bounding box of the non-black mark, so the icon is centred on the artwork itself."""
    mask = image.convert("L").point(lambda value: 255 if value > MARK_THRESHOLD else 0)
    box = mask.getbbox()
    if box is None:
        raise SystemExit("build-pwa-icons: the logo rendered as a blank image")
    return box


def compose(mark: Image.Image, size: int, coverage: float) -> Image.Image:
    """Square icon: black canvas, mark centred and scaled to `coverage` of the side."""
    canvas = Image.new("RGB", (size, size), BACKGROUND)
    target = int(size * coverage)
    width, height = mark.size
    scale = target / max(width, height)
    resized = mark.resize((max(1, round(width * scale)), max(1, round(height * scale))), Image.LANCZOS)
    canvas.paste(resized, ((size - resized.width) // 2, (size - resized.height) // 2))
    return canvas


def main() -> int:
    rendered = render(source_svg())
    mark = rendered.crop(mark_bbox(rendered))
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    targets = [
        ("icon-192.png", 192, 0.76),
        ("icon-512.png", 512, 0.76),
        # Maskable icons are cropped by the launcher; the mark stays inside the 80% safe zone.
        ("maskable-192.png", 192, 0.56),
        ("maskable-512.png", 512, 0.56),
        ("apple-touch-icon.png", 180, 0.72),
    ]
    for name, size, coverage in targets:
        compose(mark, size, coverage).save(OUT_DIR / name, "PNG", optimize=True)
        print(f"wrote {OUT_DIR / name} ({size}x{size})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
