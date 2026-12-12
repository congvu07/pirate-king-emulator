"""Draw the "Đá Biển" (sea stone) item icon, ``dabienredline.png``, used by items 76205-76208 ("2000 / 1000 / 500 /
100 Đá Biển"). The repack's ``itemconfig.xml`` names that picture, but the client has no such file, so the bag showed
a blank yellow square.

The picture is invented: a sea-blue rock crossed by a glowing red vein (the item belongs to the "Red Line" feature),
with a pebble and a sparkle, shaded like the client's other stones (``haimoshi*.png``). It is drawn at four times its
size and scaled down for smooth edges. Writes the 48x48 ``itemSmall`` and 96x96 ``itemBig`` pictures into
``src/pirate_king_server/content/art/``, which the web server serves for files the client lacks.

    uv run --with pillow python tools/art/sea_stone.py
"""

from __future__ import annotations

import math
import random
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "src" / "pirate_king_server" / "content" / "art"
NAME = "dabienredline.png"
SIZE = 384  # drawing size; the itemBig picture is a quarter of it

OUTLINE = (10, 22, 48, 255)
DEEP = (18, 52, 110)
SEA = (40, 128, 190)
FOAM = (150, 230, 245)
VEIN = (235, 40, 30)
VEIN_CORE = (255, 210, 120)


def _rock(cx: float, cy: float, rx: float, ry: float, wobble: list[float]) -> list[tuple[float, float]]:
    points = []
    for i, w in enumerate(wobble):
        a = 2 * math.pi * i / len(wobble)
        points.append((cx + rx * w * math.cos(a), cy + ry * w * math.sin(a)))
    return points


def _gradient(size: int, light: tuple[float, float], inner: tuple[int, int, int], outer: tuple[int, int, int],
              reach: float) -> Image.Image:
    """A radial gradient from ``inner`` at ``light`` to ``outer`` at ``reach`` pixels and beyond."""
    image = Image.new("RGBA", (size, size))
    pixels = image.load()
    assert pixels is not None
    lx, ly = light
    for y in range(size):
        for x in range(size):
            t = min(1.0, math.hypot(x - lx, y - ly) / reach) ** 1.3
            pixels[x, y] = (*(round(i + (o - i) * t) for i, o in zip(inner, outer, strict=True)), 255)
    return image


def _tint(colour: tuple[int, int, int], alpha: Image.Image) -> Image.Image:
    """A layer of ``colour`` seen through ``alpha``."""
    return Image.merge("RGBA", (*Image.new("RGB", alpha.size, colour).split(), alpha))


def _stone(points: list[tuple[float, float]], light: tuple[float, float], reach: float) -> Image.Image:
    mask = Image.new("L", (SIZE, SIZE))
    ImageDraw.Draw(mask).polygon(points, fill=255)
    body = _gradient(SIZE, light, SEA, DEEP, reach)
    # rock grain: blurred noise darkening and lightening the surface
    rng = random.Random(7)
    noise = Image.new("L", (SIZE // 8, SIZE // 8))
    noise.putdata([rng.randrange(256) for _ in range((SIZE // 8) ** 2)])
    noise = noise.resize((SIZE, SIZE), Image.BICUBIC).filter(ImageFilter.GaussianBlur(3))
    dark = noise.point(lambda v: max(0, 128 - v) * 2 // 3)
    light_grain = noise.point(lambda v: max(0, v - 150))
    body.alpha_composite(_tint((0, 10, 40), dark))
    body.alpha_composite(_tint(FOAM, light_grain))
    # shade the lower right, away from the light
    under = Image.new("L", (SIZE, SIZE))
    ImageDraw.Draw(under).polygon([(x - 26, y - 30) for x, y in points], fill=255)
    under = ImageChops.subtract(mask, under).filter(ImageFilter.GaussianBlur(10))
    body.alpha_composite(_tint((4, 14, 40), under.point(lambda v: v * 3 // 4)))
    body.putalpha(mask)
    # a soft rim light on the upper-left edge
    rim = Image.new("L", (SIZE, SIZE))
    ImageDraw.Draw(rim).polygon([(x - 10, y - 12) for x, y in points], fill=255)
    rim = ImageChops.subtract(mask, rim).filter(ImageFilter.GaussianBlur(6))
    body.alpha_composite(_tint(FOAM, ImageChops.multiply(rim, mask)))
    line = Image.new("RGBA", (SIZE, SIZE))
    ImageDraw.Draw(line).polygon(points, outline=OUTLINE, width=7)
    body.alpha_composite(line)
    return body


def draw() -> Image.Image:
    image = Image.new("RGBA", (SIZE, SIZE))
    pebble = _rock(322, 330, 44, 32, [1.0, 0.92, 1.05, 0.95, 1.0, 1.08, 0.9, 1.0])
    image.alpha_composite(_stone(pebble, (305, 312), 80))
    main = _rock(186, 180, 172, 150, [1.0, 0.9, 1.04, 0.95, 1.0, 1.06, 0.92, 1.03, 0.97, 1.08, 0.94, 1.0])
    stone = _stone(main, (120, 100), 300)
    mask = stone.getchannel("A")

    # cracks
    cracks = ImageDraw.Draw(stone)
    for path in ([(120, 95), (150, 140), (138, 175)], [(250, 120), (230, 150), (255, 185)],
                 [(95, 230), (130, 250), (125, 285)]):
        cracks.line(path, fill=(8, 30, 70, 230), width=6, joint="curve")
        cracks.line([(x + 4, y + 3) for x, y in path], fill=(110, 200, 230, 150), width=3, joint="curve")

    # the red vein across the stone, with a glow kept inside it
    vein_path = [(10, 262), (85, 212), (150, 224), (210, 166), (275, 156), (362, 92)]
    glow = Image.new("L", (SIZE, SIZE))
    ImageDraw.Draw(glow).line(vein_path, fill=255, width=46, joint="curve")
    glow = ImageChops.multiply(glow.filter(ImageFilter.GaussianBlur(14)), mask)
    stone.alpha_composite(_tint(VEIN, glow))
    vein = Image.new("RGBA", (SIZE, SIZE))
    vd = ImageDraw.Draw(vein)
    vd.line(vein_path, fill=(120, 10, 10, 255), width=26, joint="curve")
    vd.line(vein_path, fill=(*VEIN, 255), width=18, joint="curve")
    vd.line(vein_path, fill=(*VEIN_CORE, 255), width=6, joint="curve")
    vein.putalpha(ImageChops.multiply(vein.getchannel("A"), mask))
    stone.alpha_composite(vein)
    image.alpha_composite(stone)

    # sparkle
    sparkle = Image.new("RGBA", (SIZE, SIZE))
    sd = ImageDraw.Draw(sparkle)
    cx, cy, r = 84, 70, 38
    sd.polygon([(cx, cy - r), (cx + 6, cy - 6), (cx + r, cy), (cx + 6, cy + 6), (cx, cy + r), (cx - 6, cy + 6),
                (cx - r, cy), (cx - 6, cy - 6)], fill=(255, 255, 255, 240))
    image.alpha_composite(sparkle.filter(ImageFilter.GaussianBlur(1.5)))
    return image


def main() -> None:
    image = draw()
    for folder, size in (("itemBig", 96), ("itemSmall", 48)):
        path = OUT / folder / NAME
        path.parent.mkdir(parents=True, exist_ok=True)
        image.resize((size, size), Image.LANCZOS).save(path, optimize=True)
        print(path.relative_to(ROOT))


if __name__ == "__main__":
    main()
