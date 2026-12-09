"""PS4 icon0.png (512x512) and pic1.png (1920x1080) from a cover image."""
from __future__ import annotations

from PIL import Image, ImageDraw, ImageFilter, ImageFont


def _font(size: int):
    for name in ("segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _cover_fit(img: Image.Image, w: int, h: int) -> Image.Image:
    """Scale to fill w x h and center-crop."""
    s = max(w / img.width, h / img.height)
    r = img.resize((max(1, round(img.width * s)), max(1, round(img.height * s))), Image.LANCZOS)
    x, y = (r.width - w) // 2, (r.height - h) // 2
    return r.crop((x, y, x + w, y + h))


def _contain(img: Image.Image, w: int, h: int) -> Image.Image:
    s = min(w / img.width, h / img.height)
    return img.resize((max(1, round(img.width * s)), max(1, round(img.height * s))), Image.LANCZOS)


def placeholder(title: str, w: int, h: int) -> Image.Image:
    img = Image.new("RGB", (w, h), (24, 28, 40))
    d = ImageDraw.Draw(img)
    d.rectangle((0, h - h // 6, w, h), fill=(0, 112, 204))
    d.text((w // 2, h - h // 12), "PS1 CLASSIC", font=_font(max(12, h // 16)), fill="white", anchor="mm")
    words, lines, cur = title.split(), [], ""
    f = _font(max(14, h // 11))
    for word in words:
        test = (cur + " " + word).strip()
        if d.textlength(test, font=f) > w * 0.85 and cur:
            lines.append(cur)
            cur = word
        else:
            cur = test
    lines.append(cur)
    y = (h - h // 6) // 2 - (len(lines) - 1) * f.size // 2
    for ln in lines[:5]:
        d.text((w // 2, y), ln, font=f, fill="white", anchor="mm")
        y += int(f.size * 1.15)
    return img


def make_icon(cover: str | None, title: str, out_path: str) -> None:
    if cover:
        img = Image.open(cover).convert("RGB")
        ratio = img.width / img.height
        if 0.87 < ratio < 1.15:
            _cover_fit(img, 512, 512).save(out_path, "PNG")
        else:  # wide title screen / tall box art: fit it over a blurred fill
            bg = _cover_fit(img, 512, 512).filter(ImageFilter.GaussianBlur(18))
            bg = Image.blend(bg, Image.new("RGB", bg.size, (0, 0, 0)), 0.35)
            fg = _contain(img, 512, 512)
            bg.paste(fg, ((512 - fg.width) // 2, (512 - fg.height) // 2))
            bg.save(out_path, "PNG")
    else:
        placeholder(title, 512, 512).save(out_path, "PNG")


def reduce_colors(path: str, colors: int) -> None:
    """Re-save a PNG with a limited palette (same size): makes the file much smaller."""
    img = Image.open(path).convert("RGB")
    img.quantize(colors=colors, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.FLOYDSTEINBERG) \
       .save(path, "PNG", optimize=True)


def make_background(cover: str | None, title: str, out_path: str) -> None:
    if not cover:
        placeholder(title, 1920, 1080).save(out_path, "PNG")
        return
    img = Image.open(cover).convert("RGB")
    bg = _cover_fit(img, 1920, 1080).filter(ImageFilter.GaussianBlur(28))
    bg = Image.blend(bg, Image.new("RGB", bg.size, (0, 0, 0)), 0.45)
    fg = _contain(img, 1700, 960)
    bg.paste(fg, ((1920 - fg.width) // 2, (1080 - fg.height) // 2))
    bg.save(out_path, "PNG")
