"""Collection poster generator (Pillow). Every poster is 1000x1500 (2:3)."""
from __future__ import annotations

import colorsys
import re
import hashlib
import io
import random
from functools import lru_cache
from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

W, H = 1000, 1500
FONT_DIR = Path(__file__).parent / "fonts"

STYLES = {
    "none": "Leave Plex's poster alone",
    "mosaic": "Mosaic of posters",
    "spotlight": "Spotlight (blurred backdrop)",
    "title": "Title card",
    "tmdb": "Official TMDB artwork (franchise collections)",
    "mediux": "MediUX set (franchises)",
    "upload": "My own image or a link",
}
FONTS = {
    "bold": ("Anton-Regular.ttf", None, "Bold"),
    "modern": ("Montserrat.ttf", 800, "Modern"),
    "classic": ("PlayfairDisplay.ttf", 700, "Classic"),
}
PALETTE = {
    "auto": None,
    "amber": "#f2a93b", "crimson": "#c8323c", "ember": "#e4572e", "rose": "#d9577c",
    "violet": "#7b5cd6", "indigo": "#3f51b5", "ocean": "#1f7fbf", "teal": "#159a8c",
    "emerald": "#2f9e5b", "olive": "#7d8a2c", "slate": "#55606e", "noir": "#26282d",
}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def hex_rgb(h: str) -> tuple:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def resolve_color(name: Optional[str], images: list, seed: str) -> tuple:
    if name and name.startswith("#") and len(name) == 7:
        return hex_rgb(name)
    if name in PALETTE and PALETTE[name]:
        return hex_rgb(PALETTE[name])
    if images:
        return dominant_color(images[0])
    # stable colour per collection name
    choices = [v for v in PALETTE.values() if v]
    return hex_rgb(choices[int(hashlib.md5(seed.encode()).hexdigest(), 16) % len(choices)])


def dominant_color(img: Image.Image) -> tuple:
    """A vivid colour from the image, nudged so it works as a poster tint."""
    small = img.convert("RGB").resize((48, 72))
    pal = small.quantize(colors=6, method=Image.Quantize.MEDIANCUT)
    colors = sorted(pal.getcolors(), reverse=True)
    palette = pal.getpalette()
    best, best_score = (90, 90, 110), -1
    for count, idx in colors:
        r, g, b = palette[idx * 3: idx * 3 + 3]
        h, l, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
        score = count * (0.25 + s) * (1 - abs(l - 0.5))
        if score > best_score:
            best, best_score = (r, g, b), score
    h, l, s = colorsys.rgb_to_hls(*(c / 255 for c in best))
    r, g, b = colorsys.hls_to_rgb(h, min(max(l, 0.38), 0.55), min(max(s, 0.45), 0.85))
    return int(r * 255), int(g * 255), int(b * 255)


def shade(rgb: tuple, f: float) -> tuple:
    """f<1 darkens, f>1 lightens toward white."""
    if f <= 1:
        return tuple(int(c * f) for c in rgb)
    return tuple(int(c + (255 - c) * (f - 1)) for c in rgb)


@lru_cache(maxsize=64)
def font(key: str, size: int) -> ImageFont.FreeTypeFont:
    fname, weight, _ = FONTS.get(key, FONTS["bold"])
    f = ImageFont.truetype(str(FONT_DIR / fname), size)
    if weight:
        try:
            f.set_variation_by_axes([weight])
        except Exception:
            pass
    return f


def cover(img: Image.Image, w: int, h: int) -> Image.Image:
    return ImageOps.fit(img.convert("RGB"), (w, h), Image.Resampling.LANCZOS, centering=(0.5, 0.4))


def gradient(w: int, h: int, top: tuple, bottom: tuple) -> Image.Image:
    g = Image.linear_gradient("L").resize((w, h))
    return Image.composite(Image.new("RGB", (w, h), bottom), Image.new("RGB", (w, h), top), g)


def bottom_fade(w: int, h: int, start: float, strength: int = 245) -> Image.Image:
    """Alpha mask: transparent above `start` (0-1), dark at the bottom."""
    mask = Image.new("L", (1, h), 0)
    px = mask.load()
    s = int(h * start)
    for y in range(s, h):
        t = (y - s) / max(1, h - s)
        px[0, y] = int(strength * min(1, t * 1.35) ** 1.2)
    return mask.resize((w, h))


def wrap_fit(text: str, font_key: str, max_w: int, max_h: int, max_lines: int,
             start: int, minimum: int, upper: bool) -> tuple:
    if upper:  # keep things like "80s" and "2000s" as they are
        text = " ".join(w if re.fullmatch(r"\d+'?s", w, re.I) else w.upper() for w in text.split())
    words = text.split() or [" "]
    size = start
    while size >= minimum:
        f = font(font_key, size)
        lines, cur = [], ""
        for w in words:
            trial = f"{cur} {w}".strip()
            if f.getlength(trial) <= max_w or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = w
        lines.append(cur)
        line_h = int(size * (1.08 if font_key == "bold" else 1.12))
        if len(lines) <= max_lines and all(f.getlength(l) <= max_w for l in lines) \
                and line_h * len(lines) <= max_h:
            return f, lines, line_h
        size -= 6
    f = font(font_key, minimum)
    return f, [text], int(minimum * 1.1)


def draw_title(img: Image.Image, title: str, subtitle: str, font_key: str, accent: tuple,
               box: tuple, align: str = "center", shadow: bool = True):
    """Draw title (+ optional subtitle and accent bar) inside box=(x0, y0, x1, y1), bottom-anchored."""
    x0, y0, x1, y1 = box
    upper = font_key != "classic"
    f, lines, lh = wrap_fit(title, font_key, x1 - x0, y1 - y0 - (150 if subtitle else 80), 3,
                            start=230 if font_key == "bold" else 160, minimum=56, upper=upper)
    d = ImageDraw.Draw(img)
    sub_f = font("modern", 34)
    sub = subtitle.upper() if subtitle else ""
    block_h = lh * len(lines) + (70 if sub else 0) + 34
    y = y1 - block_h
    cx = (x0 + x1) // 2
    # accent bar
    bar_w = 110
    bx = cx - bar_w // 2 if align == "center" else x0
    d.rounded_rectangle([bx, y, bx + bar_w, y + 12], radius=6, fill=accent)
    y += 34
    for line in lines:
        w = f.getlength(line)
        x = cx - w / 2 if align == "center" else x0
        if shadow:
            sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
            ImageDraw.Draw(sh).text((x + 4, y + 6), line, font=f, fill=(0, 0, 0, 170))
            sh = sh.filter(ImageFilter.GaussianBlur(10))
            img.alpha_composite(sh) if img.mode == "RGBA" else img.paste(sh, (0, 0), sh)
            d = ImageDraw.Draw(img)
        d.text((x, y), line, font=f, fill=(255, 255, 255))
        y += lh
    if sub:
        y += 18
        w = sub_f.getlength(sub)
        x = cx - w / 2 if align == "center" else x0
        d.text((x, y), sub, font=sub_f, fill=(255, 255, 255, 215) if img.mode == "RGBA" else (225, 225, 225))


def grain(img: Image.Image, amount: int = 10, seed: str = "") -> Image.Image:
    rnd = random.Random(seed)  # same input, same bytes: avoids needless re-uploads
    noise = Image.frombytes("L", (W // 4, H // 4), rnd.randbytes((W // 4) * (H // 4)))
    noise = noise.resize((W, H), Image.Resampling.BILINEAR)
    noise = ImageEnhance.Contrast(noise).enhance(0.5)
    return Image.blend(img, Image.merge("RGB", (noise, noise, noise)), amount / 255)


# ---------------------------------------------------------------------------
# styles
# ---------------------------------------------------------------------------
def style_mosaic(images, title, subtitle, font_key, color, seed):
    n = len(images)
    cols, rows = (3, 3) if n >= 9 else (2, 3) if n >= 6 else (2, 2) if n >= 4 else (1, 1)
    gap = 8
    canvas = Image.new("RGB", (W, H), shade(color, 0.18))
    cw = (W - gap * (cols + 1)) // cols
    ch = (H - gap * (rows + 1)) // rows
    for i in range(cols * rows):
        src = images[i % n]
        r, c = divmod(i, cols)
        canvas.paste(cover(src, cw, ch), (gap + c * (cw + gap), gap + r * (ch + gap)))
    canvas = canvas.convert("RGBA")
    shadow = Image.new("RGBA", (W, H), shade(color, 0.12) + (0,))
    shadow.putalpha(bottom_fade(W, H, 0.38, 250))
    canvas.alpha_composite(shadow)
    draw_title(canvas, title, subtitle, font_key, color, (70, int(H * 0.6), W - 70, H - 80))
    return canvas.convert("RGB")


def style_spotlight(images, title, subtitle, font_key, color, seed):
    bg = Image.new("RGB", (W, H))
    tiles = images[:6] or [Image.new("RGB", (10, 15), color)]
    tw = W // 2
    th = H // 3
    for i in range(6):
        r, c = divmod(i, 2)
        bg.paste(cover(tiles[i % len(tiles)], tw, th), (c * tw, r * th))
    bg = bg.resize((W // 4, H // 4)).filter(ImageFilter.GaussianBlur(9)).resize((W, H), Image.Resampling.BICUBIC)
    bg = ImageEnhance.Brightness(bg).enhance(0.55)
    tint = Image.new("RGB", (W, H), shade(color, 0.55))
    bg = Image.blend(bg, tint, 0.35).convert("RGBA")
    # fanned stack of up to three sharp posters
    stack = images[:3]
    pw, ph = 430, 645
    positions = [(-14, -150, 0.88), (14, 150, 0.88), (0, 0, 1.0)] if len(stack) >= 3 else \
        [(-8, -95, 0.94), (6, 95, 0.94)][:len(stack)] if len(stack) == 2 else [(0, 0, 1.0)]
    order = stack[1:] + stack[:1] if len(stack) >= 2 else stack
    cy = 470
    for img, (angle, dx, scale) in zip(order, positions):
        w, h = int(pw * scale), int(ph * scale)
        p = cover(img, w, h).convert("RGBA")
        frame = Image.new("RGBA", (w + 60, h + 60), (0, 0, 0, 0))
        sh = Image.new("RGBA", frame.size, (0, 0, 0, 0))
        ImageDraw.Draw(sh).rounded_rectangle([30, 40, w + 30, h + 40], radius=18, fill=(0, 0, 0, 160))
        frame.alpha_composite(sh.filter(ImageFilter.GaussianBlur(16)))
        mask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=14, fill=255)
        frame.paste(p, (30, 30), mask)
        frame = frame.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
        bg.alpha_composite(frame, (W // 2 + dx - frame.width // 2, cy - frame.height // 2 + (0 if scale == 1 else 30)))
    if not images:
        bg = gradient(W, H, shade(color, 0.8), shade(color, 0.15)).convert("RGBA")
    fade = Image.new("RGBA", (W, H), (8, 8, 10, 0))
    fade.putalpha(bottom_fade(W, H, 0.5, 240))
    bg.alpha_composite(fade)
    draw_title(bg, title, subtitle, font_key, color, (70, 880, W - 70, H - 80))
    return bg.convert("RGB")


def style_title(images, title, subtitle, font_key, color, seed):
    top, bottom = shade(color, 1.0), shade(color, 0.22)
    bg = gradient(W, H, top, bottom)
    bg = grain(bg, 14, seed).convert("RGBA")
    d = ImageDraw.Draw(bg)
    # soft geometric light
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    rnd = random.Random(seed)
    for _ in range(3):
        r = rnd.randint(260, 520)
        x, y = rnd.randint(-100, W + 100), rnd.randint(-100, int(H * 0.6))
        gd.ellipse([x - r, y - r, x + r, y + r], fill=shade(color, 1.45) + (45,))
    bg.alpha_composite(glow.filter(ImageFilter.GaussianBlur(70)))
    # thin frame
    d = ImageDraw.Draw(bg)
    d.rectangle([40, 40, W - 41, H - 41], outline=(255, 255, 255, 70), width=3)
    upper = font_key != "classic"
    f, lines, lh = wrap_fit(title, font_key, W - 200, 900, 5,
                            start=300 if font_key == "bold" else 190, minimum=70, upper=upper)
    total = lh * len(lines)
    y = (H - total) // 2 - 40
    for line in lines:
        w = f.getlength(line)
        sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(sh).text(((W - w) / 2 + 3, y + 8), line, font=f, fill=(0, 0, 0, 120))
        bg.alpha_composite(sh.filter(ImageFilter.GaussianBlur(12)))
        ImageDraw.Draw(bg).text(((W - w) / 2, y), line, font=f, fill=(255, 255, 255))
        last_bottom = y + f.getbbox(line)[3]
        y += lh
    y = last_bottom + 40
    d = ImageDraw.Draw(bg)
    d.rounded_rectangle([W // 2 - 55, y, W // 2 + 55, y + 12], radius=6, fill=(255, 255, 255))
    label = (subtitle or "Collection").upper()
    lf = font("modern", 36)
    d.text(((W - lf.getlength(label)) / 2, y + 40), label, font=lf, fill=(255, 255, 255, 220))
    return bg.convert("RGB")


def style_image(image: Image.Image, title, subtitle, font_key, color, seed, overlay_title: bool):
    canvas = cover(image, W, H).convert("RGBA")
    if overlay_title:
        fade = Image.new("RGBA", (W, H), (8, 8, 10, 0))
        fade.putalpha(bottom_fade(W, H, 0.55, 225))
        canvas.alpha_composite(fade)
        draw_title(canvas, title, subtitle, font_key, color, (70, int(H * 0.62), W - 70, H - 80))
    return canvas.convert("RGB")


def generate(style: str, title: str, images: list, opts: Optional[dict] = None,
             base_image: Optional[Image.Image] = None) -> bytes:
    """Make a poster. images: PIL images from the collection, in collection order."""
    opts = opts or {}
    text = (opts.get("text") or title).strip() or title
    subtitle = (opts.get("subtitle") or "").strip()
    font_key = opts.get("font") if opts.get("font") in FONTS else "bold"
    color = resolve_color(opts.get("color"), images, title)
    seed = title
    if style in ("tmdb", "upload") and base_image is not None:
        img = style_image(base_image, text, subtitle, font_key, color, seed, bool(opts.get("show_title")))
    elif style == "mosaic" and images:
        img = style_mosaic(images, text, subtitle, font_key, color, seed)
    elif style == "spotlight" and images:
        img = style_spotlight(images, text, subtitle, font_key, color, seed)
    else:
        img = style_title(images, text, subtitle, font_key, color, seed)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90, optimize=False, progressive=True)
    return buf.getvalue()


def open_image(data: bytes) -> Optional[Image.Image]:
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
        return im.convert("RGB")
    except Exception:
        return None


def images_needed(style: str) -> int:
    return {"mosaic": 9, "spotlight": 6, "title": 1}.get(style, 1)
