"""Redraw the battle's rage tips (``assets/battle/meffect_37.swf`` "怒气↑", ``meffect_38.swf`` "怒气↓", shown when a
buffer raises or lowers a fighter's rage) with "Rage" in place of the Chinese lettering; the arrow is kept.

Reads the original bitmap (exported from the swf by ``ffdec-cli -format image:png -export image``), writes the
English one at the same 89x54 size into ``client_patches/assets/battle/meffect_3x/1.png`` (character 1), from where
``tools/patch_client.py`` puts it back into the swf.

    uv run --with pillow python tools/art/rage_tips.py <exported meffect_37 png> <exported meffect_38 png>
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[2]
FONT = Path("C:/Windows/Fonts/ariblk.ttf")
#: swf -> (gradient top, gradient bottom, outline), sampled from the original lettering.
STYLE = {
    "meffect_37": ((253, 236, 90), (236, 138, 8), (92, 24, 0)),
    "meffect_38": ((214, 236, 234), (104, 156, 158), (4, 30, 34)),
}
TEXT_BOX = (0, 6, 66, 48)  # where the Chinese lettering was (x0, y0, x1, y1)


def redraw(original: Path, swf: str) -> Image.Image:
    top, bottom, outline = STYLE[swf]
    image = Image.open(original).convert("RGBA")
    ImageDraw.Draw(image).rectangle(TEXT_BOX, fill=(0, 0, 0, 0))
    font = ImageFont.truetype(str(FONT), 20)
    x0, y0, x1, y1 = TEXT_BOX
    box = ImageDraw.Draw(image).textbbox((0, 0), "Rage", font=font, stroke_width=2)
    pos = (x0 + (x1 - x0 - (box[2] - box[0])) // 2 - box[0] + 1, y0 + (y1 - y0 - (box[3] - box[1])) // 2 - box[1])
    # glyph mask, outline mask
    glyphs = Image.new("L", image.size)
    ImageDraw.Draw(glyphs).text(pos, "Rage", font=font, fill=255)
    stroke = Image.new("L", image.size)
    ImageDraw.Draw(stroke).text(pos, "Rage", font=font, fill=255, stroke_width=2, stroke_fill=255)
    shadow = stroke.filter(ImageFilter.GaussianBlur(1.5)).point(lambda v: v * 3 // 5)
    gradient = Image.new("RGBA", image.size)
    top_y, bottom_y = pos[1] + box[1] + 2, pos[1] + box[3] - 2
    for y in range(image.size[1]):
        t = min(1.0, max(0.0, (y - top_y) / max(1, bottom_y - top_y)))
        colour = tuple(round(a + (b - a) * t) for a, b in zip(top, bottom, strict=True))
        ImageDraw.Draw(gradient).line([(0, y), (image.size[0], y)], fill=(*colour, 255))
    letters = Image.new("RGBA", image.size)
    letters.paste(Image.new("RGBA", image.size, (0, 0, 0, 255)), (1, 2), shadow)  # drop shadow
    letters.paste(Image.new("RGBA", image.size, (*outline, 255)), (0, 0), stroke)
    letters.paste(gradient, (0, 0), glyphs)
    # the text box only: keep the arrow's pixels untouched
    clip = Image.new("L", image.size)
    ImageDraw.Draw(clip).rectangle(TEXT_BOX, fill=255)
    letters.putalpha(ImageChops.multiply(letters.getchannel("A"), clip))
    return Image.alpha_composite(image, letters)


def main() -> None:
    for original, swf in zip(sys.argv[1:3], STYLE, strict=True):
        out = ROOT / "client_patches" / "assets" / "battle" / swf / "1.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        redraw(Path(original), swf).save(out)
        print(out)


if __name__ == "__main__":
    main()
