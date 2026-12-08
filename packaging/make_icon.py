"""Regenerate the JobPilot logo: a white "JP" monogram on a lilac rounded square. Needs Pillow.

J and P are one continuous letter shape: the J's stem is the P's stem. The P bowl leaves the
top of the stem to the right, the J hook leaves the bottom of the same stem to the left.

Writes:
  packaging/jobpilot.ico        16/32/48/64/128/256 px (installer and shortcuts)
  jobpilot/assets/logo.png      256 px (Streamlit page icon and app header)
  docs/logo.png                 512 px (landing page favicon and hero)
Optional: pass a folder to also get logo_preview.png (512 px) there.

Run:  python packaging/make_icon.py [preview_folder]
"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
MASTER = 1024                       # drawn large, then scaled down for smooth edges
TOP, BOTTOM = (0x9B, 0x7B, 0xD4), (0x6E, 0x4B, 0xB8)    # gradient, top to bottom


def _glyph_mask() -> Image.Image:
    """The monogram as an 'L' mask: 255 inside the letter."""
    scale = 2                       # extra supersampling for the mask
    size = MASTER * scale
    mask = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(mask)

    def s(*values: float) -> list[float]:
        return [v * scale for v in values]

    w = 104                         # stroke width
    sx = 462                        # centre line of the shared stem
    top = 205                       # top of the letter
    bowl_h, bowl_w = 404, 300       # P bowl: height, and how far it reaches right of the stem
    hook_r = 152                    # J hook: outer radius
    hook_cy = 645                   # where the stem ends and the hook starts to curve

    # shared stem, from the top of the P down to where the J hook begins
    d.rectangle(s(sx - w / 2, top, sx + w / 2, hook_cy), fill=255)

    # P bowl: a "D" ring leaving the stem at the top. Outer D minus inner D.
    r_out = bowl_h / 2
    x0, x1 = sx - w / 2, sx + w / 2 + bowl_w
    d.rectangle(s(x0, top, x1 - r_out, top + bowl_h), fill=255)
    d.pieslice(s(x1 - 2 * r_out, top, x1, top + bowl_h), 270, 90, fill=255)
    r_in = r_out - w
    ix0, ix1 = sx + w / 2, x1 - w
    d.rectangle(s(ix0, top + w, ix1 - r_in, top + bowl_h - w), fill=0)
    d.pieslice(s(ix1 - 2 * r_in, top + w, ix1, top + bowl_h - w), 270, 90, fill=0)

    # J hook: lower half of a ring whose right edge is the stem's right edge, leaving to the left
    cx = sx + w / 2 - hook_r
    d.pieslice(s(cx - hook_r, hook_cy - hook_r, cx + hook_r, hook_cy + hook_r), 0, 180, fill=255)
    inner = hook_r - w
    d.pieslice(s(cx - inner, hook_cy - inner, cx + inner, hook_cy + inner), 0, 180, fill=0)
    # a short upturn at the free end of the hook, like the tail of a J
    d.rectangle(s(cx - hook_r, hook_cy - 90, cx - hook_r + w, hook_cy), fill=255)
    d.pieslice(s(cx - hook_r, hook_cy - 90 - w / 2, cx - hook_r + w, hook_cy - 90 + w / 2), 180, 360, fill=255)

    return mask.resize((MASTER, MASTER), Image.LANCZOS)


def draw() -> Image.Image:
    """The full logo at MASTER x MASTER pixels (RGBA, transparent corners)."""
    grad = Image.new("RGB", (MASTER, MASTER))
    gd = ImageDraw.Draw(grad)
    for y in range(MASTER):
        t = y / (MASTER - 1)
        gd.line([(0, y), (MASTER, y)], fill=tuple(round(a + (b - a) * t) for a, b in zip(TOP, BOTTOM)))
    shape = Image.new("L", (MASTER, MASTER), 0)
    ImageDraw.Draw(shape).rounded_rectangle([0, 0, MASTER - 1, MASTER - 1], radius=int(MASTER * 0.22), fill=255)
    img = Image.new("RGBA", (MASTER, MASTER), (0, 0, 0, 0))
    img.paste(grad, (0, 0), shape)
    img.paste((255, 255, 255, 255), (0, 0), _glyph_mask())
    return img


def main() -> None:
    master = draw()

    def scaled(px: int) -> Image.Image:
        return master.resize((px, px), Image.LANCZOS)

    ico = ROOT / "packaging" / "jobpilot.ico"
    scaled(256).save(ico, sizes=[(n, n) for n in (16, 32, 48, 64, 128, 256)])
    app_logo = ROOT / "jobpilot" / "assets" / "logo.png"
    app_logo.parent.mkdir(parents=True, exist_ok=True)
    scaled(256).save(app_logo)
    site_logo = ROOT / "docs" / "logo.png"
    scaled(512).save(site_logo)
    written = [ico, app_logo, site_logo]
    if len(sys.argv) > 1:
        preview = Path(sys.argv[1]) / "logo_preview.png"
        scaled(512).save(preview)
        written.append(preview)
    for path in written:
        print(path)


if __name__ == "__main__":
    main()
