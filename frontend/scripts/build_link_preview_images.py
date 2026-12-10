"""Rebuild versioned link-preview images. Does not write home-screen icons.

Washpro uses the verified square mark, cropped to the artwork and placed on
white at its original proportions. VeeWash uses the source logo the same way.
Both files are opaque RGB so messaging apps do not paint transparency black.
"""

from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
ICONS = ROOT / "public" / "icons"
CANVAS = 1200
MARGIN = 0.16
MAX_SIDE = int(CANVAS * (1 - 2 * MARGIN))


def fit_on_white(image):
    if image.mode == "RGBA":
        background = Image.new("RGBA", image.size, (255, 255, 255, 255))
        flat = Image.alpha_composite(background, image).convert("RGB")
    else:
        flat = image.convert("RGB")
    width, height = flat.size
    scale = min(MAX_SIDE / width, MAX_SIDE / height)
    fitted = flat.resize(
        (max(1, round(width * scale)), max(1, round(height * scale))),
        Image.Resampling.LANCZOS,
    )
    canvas = Image.new("RGB", (CANVAS, CANVAS), (255, 255, 255))
    canvas.paste(
        fitted,
        ((CANVAS - fitted.size[0]) // 2, (CANVAS - fitted.size[1]) // 2),
    )
    return canvas


def main():
    washpro = Image.open(ICONS / "washpro-icon-512-v3.png").convert("RGB").crop((82, 82, 430, 430))
    veewash = Image.open(ROOT / "public" / "assets" / "veewash-logo.png")
    veewash = veewash.crop(veewash.getchannel("A").getbbox())
    outputs = {
        "link-preview-washpro-v1.png": fit_on_white(washpro),
        "link-preview-veewash-v1.png": fit_on_white(veewash),
    }
    for name, image in outputs.items():
        path = ICONS / name
        image.save(path, "PNG", optimize=True)
        corners = [
            image.getpixel((0, 0)),
            image.getpixel((CANVAS - 1, 0)),
            image.getpixel((0, CANVAS - 1)),
            image.getpixel((CANVAS - 1, CANVAS - 1)),
        ]
        if image.mode != "RGB" or any(pixel != (255, 255, 255) for pixel in corners):
            raise SystemExit(f"{name} is not an opaque white-corner preview")
        print(name, image.size, path.stat().st_size)


if __name__ == "__main__":
    main()
