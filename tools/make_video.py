"""Vertical 1080x1920 deal clips: PIL frames + ffmpeg, no external services."""

from __future__ import annotations

import math
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H, FPS, DUR = 1080, 1920, 30, 12.0
FONT = "/tmp/fonts/MontserratVar.ttf"
BG_TOP, BG_BOTTOM = (11, 18, 32), (16, 28, 48)
MINT, WHITE, MUTED = (52, 211, 153), (248, 250, 252), (148, 163, 184)
OUT = Path("/tmp/vid")

TOTAL = int(FPS * DUR)


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(FONT, size)
    try:
        f.set_variation_by_name("Bold" if bold else "Regular")
    except Exception:
        pass
    if bold:
        try:
            f.set_variation_by_axes([700])
        except Exception:
            pass
    return f


def ease_out(t: float) -> float:
    return 1 - (1 - min(max(t, 0.0), 1.0)) ** 3


def ease_in_out(t: float) -> float:
    t = min(max(t, 0.0), 1.0)
    return 3 * t * t - 2 * t * t * t


def background() -> Image.Image:
    base = Image.new("RGB", (W, H), BG_TOP)
    d = ImageDraw.Draw(base)
    for y in range(H):
        k = y / H
        d.line([(0, y), (W, y)], fill=tuple(int(a + (b - a) * k) for a, b in zip(BG_TOP, BG_BOTTOM)))
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([-380, -520, 900, 620], fill=(52, 211, 153, 26))
    gd.ellipse([420, 1250, 1500, 2150], fill=(59, 130, 246, 20))
    base = Image.alpha_composite(base.convert("RGBA"), glow).convert("RGB")
    return base


def fit(draw: ImageDraw.ImageDraw, text: str, size: int, max_width: int, bold: bool = True):
    f = font(size, bold)
    while draw.textlength(text, font=f) > max_width and size > 24:
        size -= 6
        f = font(size, bold)
    return f


def center(draw, text, y, size, color, max_width=900, bold=True, alpha=255):
    f = fit(draw, text, size, max_width, bold)
    w = draw.textlength(text, font=f)
    draw.text(((W - w) / 2, y), text, font=f, fill=color + (alpha,) if len(color) == 3 else color)


@dataclass
class Deal:
    city: str
    price: str
    when: str
    route: tuple[str, str]
    kind: str  # "ida y vuelta" / "solo ida"
    slug: str


def frame_at(t: float, deal: Deal, base: Image.Image) -> Image.Image:
    img = base.convert("RGBA")
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)

    # --- scene 1: city (0 - 2.6 s)
    a1 = ease_out(t / 0.5)
    if t < 3.0:
        slide = int((1 - a1) * 60)
        center(d, "CHOLLO DE VUELO", 380 + slide, 44, MINT, max_width=760, alpha=int(a1 * 255))
        center(d, deal.city.upper(), 470 + slide, 150, WHITE, max_width=940, alpha=int(a1 * 255))

    # --- scene 2: price + dates (2.4 - 7.4 s)
    if 2.4 <= t < 7.6:
        k = ease_in_out((t - 2.4) / 0.6)
        y = 760 + int((1 - k) * 40)
        center(d, "DESDE", y - 10, 38, MUTED, max_width=420, alpha=int(k * 255))
        # counting price
        target = float(deal.price.replace(",", ".").replace(" €", "").replace("€", "").strip())
        shown = target * ease_out((t - 2.6) / 0.9)
        text = f"{shown:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") + " €"
        scale = 1.0
        if 3.5 <= t < 3.8:
            scale = 1.0 + 0.06 * math.sin((t - 3.5) / 0.3 * math.pi)
        size = int(210 * scale)
        f = font(size, True)
        w = d.textlength(text, font=f)
        d.text(((W - w) / 2, y + 70), text, font=f, fill=MINT + (int(k * 255),))
        center(d, deal.when, y + 330, 54, WHITE, max_width=880, alpha=int(k * 255))
        center(d, deal.kind.upper(), y + 410, 40, MINT, max_width=620, alpha=int(k * 255))

    # --- scene 3: route (6.6 - 9.8 s)
    if 6.6 <= t < 10.0:
        k = ease_out((t - 6.6) / 0.5)
        alpha = int(k * 255)
        y = 880
        from_code, to_code = deal.route
        f_code = font(104, True)
        w_code = d.textlength("MAD", font=f_code)
        gap = 190
        total = w_code * 2 + gap
        left = (W - total) / 2
        d.text((left, y), from_code, font=f_code, fill=WHITE + (alpha,))
        d.text((left + w_code + gap, y), to_code, font=f_code, fill=WHITE + (alpha,))
        # plane between the codes, drawn (the font has no ✈)
        cx, cy = left + w_code + gap / 2, y + 62
        size = 38 * ease_out((t - 6.7) / 0.4)
        d.polygon(
            [(cx + size, cy), (cx - size * 0.30, cy - size * 0.55), (cx - size * 0.02, cy),
             (cx - size * 0.30, cy + size * 0.55)],
            fill=MINT + (alpha,),
        )
        d.line([(cx - size * 0.75, cy), (cx - size * 0.35, cy)], fill=MINT + (alpha,), width=8)

    # --- scene 4: CTA (9.4 - 12 s)
    if t >= 9.4:
        k = ease_out((t - 9.4) / 0.55)
        center(d, "Cada día en el canal", 1180, 56, WHITE, max_width=860, alpha=int(k * 255))
        center(d, "@alabaja", 1270, 96, MINT, max_width=820, alpha=int(k * 255))
        center(d, "t.me/alabaja", 1410, 74, (203, 213, 225), max_width=780, alpha=int(k * 255))
        center(d, "precios vistos hoy · sujetos a disponibilidad", 1690, 34, (148, 163, 184),
               max_width=940, alpha=int(k * 230))

    out = Image.alpha_composite(img, layer).convert("RGB")
    # bottom gradient for safe area + subtle vignette
    shade = Image.new("L", (W, H), 0)
    sd = ImageDraw.Draw(shade)
    sd.rectangle([0, H - 420, W, H], fill=70)
    out = Image.composite(Image.new("RGB", (W, H), (6, 10, 18)), out, shade.filter(__import__("PIL.ImageFilter", fromlist=["GaussianBlur"]).GaussianBlur(90)))
    return out


def render(deal: Deal) -> Path:
    base = background()
    frames = OUT / f"frames-{deal.slug}"
    frames.mkdir(exist_ok=True)
    for i in range(TOTAL):
        t = i / FPS
        frame_at(t, deal, base).save(frames / f"{i:04d}.png", optimize=False, compress_level=1)
    out = OUT / f"alabaja-{deal.slug}.mp4"
    subprocess.run(
        [
            "/tmp/ff/ffmpeg", "-y", "-loglevel", "error",
            "-framerate", str(FPS), "-i", str(frames / "%04d.png"),
            "-c:v", "libx264", "-preset", "medium", "-crf", "20",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out),
        ],
        check=True,
    )
    for png in frames.glob("*.png"):
        png.unlink()
    frames.rmdir()
    print(f"{out}  {out.stat().st_size // 1024} KB")
    return out


if __name__ == "__main__":
    deals = [
        Deal("Marrakech", "29,98 €", "10 – 17 dic · 7 noches", ("MAD", "RAK"), "ida y vuelta", "marrakech"),
        Deal("Tánger", "29,98 €", "23 – 29 nov · 6 noches", ("AGP", "TNG"), "ida y vuelta", "tanger"),
        Deal("Rabat", "14,99 €", "1 dic · solo ida", ("MAD", "RBA"), "solo ida", "rabat"),
    ]
    for deal in deals:
        render(deal)
