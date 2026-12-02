"""Draws the social preview image of the project website (1280 x 640 PNG).

This is the picture a link to the site shows when it is shared (og:image), so
it repeats the landing page's own look: the dark panel, the amber MIL lamp and
a CAN frame in monospace.

    python generate_social_preview.py

Writes social-preview.png into the Website folder next to the landing page,
<repo>/../Website and GitHub/Website, or into OBD2_WEB_DIR/Website when that
variable is set. Needs Pillow and the Windows fonts Bahnschrift and Consolas.
"""

import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 1280, 640
BG = (11, 15, 20)
PANEL = (17, 24, 35)
LINE = (30, 41, 54)
INK = (232, 238, 244)
DIM = (143, 160, 176)
AMBER = (255, 176, 0)
OK = (55, 201, 120)

FONTS = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"


def font(name, size):
    return ImageFont.truetype(str(FONTS / name), size)


def engine_lamp(d, x, y, s, colour):
    """The check-engine outline from the site's favicon, scaled to s px."""
    k = s / 24.0
    p = lambda px, py: (x + px * k, y + py * k)
    body = [p(7, 4), p(17, 4), p(19, 7), p(22, 7), p(22, 9), p(20, 9), p(20, 16),
            p(18, 18), p(6, 18), p(4, 16), p(4, 11), p(2, 11), p(2, 9), p(4, 9)]
    d.polygon(body, fill=colour)
    d.rectangle([p(6, 11), p(18, 16)], fill=PANEL)
    d.polygon([p(8.2, 6), p(15.8, 6), p(17.5, 9), p(6.5, 9)], fill=PANEL)
    for cx in (8, 16):
        d.ellipse([p(cx - 2, 16.5), p(cx + 2, 20.5)], fill=colour)


def main():
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)

    d.rounded_rectangle([48, 48, W - 48, H - 48], radius=18, fill=PANEL, outline=LINE, width=2)

    engine_lamp(d, 100, 98, 120, AMBER)

    d.text((100, 250), "OBD-II SIMULATOR", font=font("bahnschrift.ttf", 104), fill=INK)
    d.text((104, 372), "Open-source ECU simulator board", font=font("bahnschrift.ttf", 46), fill=DIM)
    d.text((104, 432), "ESP32-S3  \u00b7  CAN 500 kbit/s  \u00b7  SAE J1979  \u00b7  ISO 15031-5",
           font=font("bahnschrift.ttf", 32), fill=DIM)

    mono = font("consola.ttf", 30)
    d.text((104, 512), "0x7DF  [02 01 0C]", font=mono, fill=DIM)
    d.text((440, 512), "\u2192", font=mono, fill=AMBER)
    d.text((490, 512), "0x7E8  [04 41 0C 0C 80]", font=mono, fill=OK)

    d.text((W - 100, 120), "MIT licence", font=font("bahnschrift.ttf", 30), fill=AMBER, anchor="ra")

    web = os.environ.get("OBD2_WEB_DIR")
    root = Path(web) if web else Path(__file__).resolve().parents[3] / ".." / "Website and GitHub"
    out = root.resolve() / "Website" / "social-preview.png"
    img.save(out, optimize=True)
    print(out)


if __name__ == "__main__":
    main()
