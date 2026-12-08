"""Regenerate the JobPilot logo files from packaging/logo_source.jpg. Needs Pillow.

The source is the full logo (JP monogram with a plane, "JOB PILOT" below) on a rounded
indigo-to-purple square with white corners. The corners are made transparent here.
Small icon sizes (48 px and below) use the monogram only, because the text is unreadable there.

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
SOURCE = ROOT / "packaging" / "logo_source.jpg"
CORNER = 0.22                       # corner radius as a share of the side (source: about 225 / 1024)
MONOGRAM = (210, 160, 800, 750)     # square crop around "JP" in the 1024 px source


def _rounded(img: Image.Image) -> Image.Image:
    """Copy of img with transparent rounded corners."""
    size = img.size[0]
    mask = Image.new("L", (size * 4, size * 4), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size * 4 - 1, size * 4 - 1],
                                           radius=int(size * 4 * CORNER), fill=255)
    out = img.convert("RGBA")
    out.putalpha(mask.resize((size, size), Image.LANCZOS))
    return out


def main() -> None:
    src = Image.open(SOURCE).convert("RGB")
    full = _rounded(src)
    mono = _rounded(src.crop(MONOGRAM).resize(src.size, Image.LANCZOS))

    def scaled(img: Image.Image, px: int) -> Image.Image:
        return img.resize((px, px), Image.LANCZOS)

    ico = ROOT / "packaging" / "jobpilot.ico"
    frames = [scaled(mono if n <= 48 else full, n) for n in (16, 32, 48, 64, 128, 256)]
    frames[-1].save(ico, sizes=[f.size for f in frames], append_images=frames[:-1])
    app_logo = ROOT / "jobpilot" / "assets" / "logo.png"
    app_logo.parent.mkdir(parents=True, exist_ok=True)
    scaled(mono, 256).save(app_logo)          # header shows the name next to it already
    site_logo = ROOT / "docs" / "logo.png"
    scaled(full, 512).save(site_logo)
    written = [ico, app_logo, site_logo]
    if len(sys.argv) > 1:
        preview = Path(sys.argv[1]) / "logo_preview.png"
        scaled(full, 512).save(preview)
        written.append(preview)
    for path in written:
        print(path)


if __name__ == "__main__":
    main()
