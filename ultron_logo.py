"""Ultron's illuminated waveform. Shared by Windows icons and the taskbar WebView."""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ICO_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
CYAN = (83, 242, 240)
BLUE = (87, 161, 255)
IRIS = (179, 127, 255)


def _contour(phase):
    # Three tilted, rippled loops share a centre and separate along their edges.
    for i in range(121):
        a = i * math.pi / 60
        r = 34 + 6.8 * math.sin(3 * a + phase)
        yield 50 + r * math.cos(a), 50 + r * math.sin(a)


def _color(t):
    left, right = (CYAN, BLUE) if t < .5 else (BLUE, IRIS)
    f = min(1, max(0, 2 * t if t < .5 else 2 * t - 1))
    return tuple(round(a + (b - a) * f) for a, b in zip(left, right))


def render(size, glow=1., dim=False, ss=4):
    n = size * ss
    scale = n / 100
    lines = Image.new("RGBA", (n, n))
    draw = ImageDraw.Draw(lines)
    for k in range(3):
        points = list(_contour(2 * math.pi * k / 3))
        width = max(ss, round(scale * (4.6 if k == 2 else 3.2)))
        for (x, y), (a, b) in zip(points, points[1:]):
            color = (136, 148, 166) if dim else _color((x + y - 40) / 120)
            draw.line((round(x * scale), round(y * scale), round(a * scale), round(b * scale)),
                      fill=color + (255,), width=width)
    for x, height in ((39, 13), (50, 29), (61, 18)):
        w = max(3.4 * scale, ss * .48)
        top = (50 - height / 2) * scale
        draw.rounded_rectangle((x * scale - w, top, x * scale + w, n - top),
                               radius=w, fill=(142, 154, 174) if dim else (217, 255, 255))
    if not dim:
        halo = lines.filter(ImageFilter.GaussianBlur(5 * scale))
        halo.putalpha(halo.getchannel("A").point(lambda v: min(255, int(v * glow * 1.8))))
        lines = Image.alpha_composite(halo, lines)
    return lines.resize((size, size), Image.Resampling.LANCZOS)


def badge(size, glow=1., dim=False):
    base = Image.new("RGBA", (size, size))
    ImageDraw.Draw(base).ellipse((0, 0, size - 1, size - 1), fill=(9, 18, 38))
    return Image.alpha_composite(base, render(size, glow, dim))


def write_icon(path):
    images = [badge(n) for n in ICO_SIZES]
    images[-1].save(path, format="ICO", sizes=[(n, n) for n in ICO_SIZES], append_images=images[:-1])


def svg(cls="logo"):
    paths = []
    for k in range(3):
        loop = list(_contour(k * math.pi * 2 / 3))
        points = " ".join(f"{x:.1f},{y:.1f}" for x, y in loop[::3])
        paths.append(f'<polygon points="{points}" stroke-width="{4.6 if k == 2 else 3.2}"/>')
    return (f'<svg class="{cls}" viewBox="0 0 100 100" role="img" aria-label="Ultron">'
            '<defs><linearGradient id="aurora" x2="1" y2="1">'
            '<stop stop-color="#53f2f0"/><stop offset=".5" stop-color="#57a1ff"/>'
            '<stop offset="1" stop-color="#b37fff"/></linearGradient></defs>'
            '<g class="orbit" stroke="url(#aurora)" fill="none" stroke-linejoin="round">'
            + "".join(paths) + '</g><path stroke="#d9ffff" stroke-width="6.8" stroke-linecap="round" '
            'd="M39 47v6 M50 39v22 M61 45v11"/></svg>')


def inline_into(page):
    html = page.read_text(encoding="utf-8")
    a, b = html.index("<!--LOGO-->") + len("<!--LOGO-->"), html.index("<!--/LOGO-->")
    page.write_text(html[:a] + svg() + html[b:], encoding="utf-8")


if __name__ == "__main__":
    here = Path(__file__).resolve().parent
    write_icon(here / "ultron.ico")
    render(256).save(here / "ultron_logo.png")
    inline_into(here / "ultron_app.html")
