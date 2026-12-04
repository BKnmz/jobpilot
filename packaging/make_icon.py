"""Regenerate packaging/jobpilot.ico (dark-blue rounded square with "JP"). Needs Pillow."""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

SIZE = 256


def draw() -> Image.Image:
    img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # vertical gradient #0f172a -> #1e40af, clipped to a rounded square
    grad = Image.new("RGBA", (SIZE, SIZE))
    gd = ImageDraw.Draw(grad)
    for y in range(SIZE):
        t = y / (SIZE - 1)
        gd.line([(0, y), (SIZE, y)], fill=(int(15 + 15 * t), int(23 + 41 * t), int(42 + 133 * t), 255))
    mask = Image.new("L", (SIZE, SIZE), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, SIZE - 1, SIZE - 1], radius=56, fill=255)
    img.paste(grad, (0, 0), mask)
    try:
        font = ImageFont.truetype("arialbd.ttf", 128)
    except OSError:
        font = ImageFont.load_default(size=128)
    d.text((SIZE / 2, SIZE / 2), "JP", font=font, fill="white", anchor="mm")
    return img


if __name__ == "__main__":
    out = Path(__file__).with_name("jobpilot.ico")
    draw().save(out, sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print(out)
