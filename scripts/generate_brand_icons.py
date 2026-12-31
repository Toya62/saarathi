#!/usr/bin/env python3
"""Generate crisp, anti-aliased warm-ledger Saarathi PNG/ICO brand icons.

Uses Playwright Chromium to rasterize exact SVG geometry with transparent outer
corners and Pillow to package multi-size favicon.ico.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent

BG = "#9A3D29"
FG = "#FFFCF5"


def make_svg(size: int, stroke: float) -> str:
    rx = round(size * 0.24, 2)
    pad = size * 0.14
    scale = (size - 2 * pad) / 24.0
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 {size} {size}" fill="none">
  <rect width="{size}" height="{size}" rx="{rx}" fill="{BG}"/>
  <g transform="translate({pad:.3f}, {pad:.3f}) scale({scale:.5f})" stroke="{FG}" stroke-width="{stroke}" stroke-linecap="round" stroke-linejoin="round">
    <path d="M 3.5 7 h 5 c 3 0 4.5 5 7.5 5 h 4.5"/>
    <path d="M 3.5 17 h 5 c 3 0 4.5 -5 7.5 -5"/>
    <path d="M 17 8.5 L 20.5 12 L 17 15.5"/>
  </g>
</svg>"""


def render_png(browser, size: int, stroke: float, out_path: Path) -> Image.Image:
    svg = make_svg(size, stroke)
    html = (
        "<!doctype html><html><head><style>"
        "html,body{margin:0;padding:0;background:transparent;overflow:hidden;}"
        "svg{display:block;}"
        f"</style></head><body>{svg}</body></html>"
    )
    page = browser.new_page(viewport={"width": size, "height": size}, device_scale_factor=1)
    page.set_content(html, wait_until="load")
    png_bytes = page.screenshot(omit_background=True, clip={"x": 0, "y": 0, "width": size, "height": size})
    page.close()

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(png_bytes)
    img = Image.open(BytesIO(png_bytes)).convert("RGBA")
    assert img.size == (size, size), f"{out_path}: expected {(size, size)}, got {img.size}"
    assert img.getpixel((0, 0))[3] == 0, f"{out_path}: top-left corner is not transparent"
    return img


def main() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        icon16 = render_png(browser, 16, 2.8, ROOT / "extension/icons/icon16.png")
        render_png(browser, 48, 2.4, ROOT / "extension/icons/icon48.png")
        render_png(browser, 128, 2.4, ROOT / "extension/icons/icon128.png")

        fav16 = render_png(browser, 16, 2.8, ROOT / "frontend/public/favicon-16x16.png")
        fav32 = render_png(browser, 32, 2.4, ROOT / "frontend/public/favicon-32x32.png")
        render_png(browser, 180, 2.4, ROOT / "frontend/public/apple-touch-icon.png")
        browser.close()

    ico_path = ROOT / "frontend/public/favicon.ico"
    fav32.save(ico_path, format="ICO", sizes=[(16, 16), (32, 32)], append_images=[fav16])
    print("Generated icons successfully:", icon16.size, ico_path)


if __name__ == "__main__":
    main()
