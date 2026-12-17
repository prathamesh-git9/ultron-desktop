"""Ultron's mark: an original angular steel faceplate with two glowing red eyes.

One set of shapes (on a 100 x 100 grid) feeds every place the logo appears, so the
taskbar capsule, the tray icon, the desktop shortcut and the app's page all match:
  render(size, glow, dim)  -> Pillow RGBA image (drawn 4x larger, then scaled down)
  svg(cls)                 -> inline SVG markup for the page
  write_icon(path)         -> multi-size .ico for the tray and shortcuts
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

HEAD = [(34, 6), (66, 6), (80, 14), (86, 30), (84, 52), (73, 72), (59, 89), (50, 95),
        (41, 89), (27, 72), (16, 52), (14, 30), (20, 14)]
SOCKET_L = [(15, 32), (48, 41), (47.5, 55), (21, 50)]   # deep-set eyes under a hard brow
SOCKET_R = [(100 - x, y) for x, y in SOCKET_L]
EYE_L = [(19, 38), (46, 46.5), (45, 51.5), (23, 45)]
EYE_R = [(100 - x, y) for x, y in EYE_L]
MOUTH = [(35, 72), (65, 72), (62, 75.5), (38, 75.5)]
JAW = [(27, 72), (73, 72), (59, 89), (50, 95), (41, 89)]
CHEEK_L = [(21, 50), (31, 72)]
CHEEK_R = [(79, 50), (69, 72)]
RIDGE = [(50, 7), (50, 40)]

LIGHT = ((206, 211, 219), (120, 126, 136))   # left half: lit, top -> bottom
SHADE = ((146, 152, 162), (74, 79, 89))      # right half: in shadow
EDGE = (16, 17, 21)
RED = (255, 38, 38)
HOT = (255, 214, 200)


def _pts(poly, s):
    return [(x * s / 100, y * s / 100) for x, y in poly]


def _gradient(size: int, top, bottom) -> Image.Image:
    col = Image.new("RGB", (1, size))
    for y in range(size):
        t = y / max(1, size - 1)
        col.putpixel((0, y), tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)))
    return col.resize((size, size))


def render(size: int, glow: float = 1.0, dim: bool = False, ss: int = 4) -> Image.Image:
    """The mark at `size` px. glow 0..1 sets how hot the eyes burn; dim = paused/off."""
    S = size * ss
    detail = size >= 40
    head = Image.new("L", (S, S), 0)
    ImageDraw.Draw(head).polygon(_pts(HEAD, S), fill=255)
    left = Image.new("L", (S, S), 0)
    ImageDraw.Draw(left).rectangle((0, 0, S // 2, S), fill=255)
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    lit = _gradient(S, *LIGHT).convert("RGBA")
    shade = _gradient(S, *SHADE).convert("RGBA")
    img.paste(shade, (0, 0), head)
    img.paste(lit, (0, 0), Image.composite(head, Image.new("L", (S, S), 0), left))
    # a soft specular highlight on the forehead, and a darker jaw
    spec = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(spec).ellipse(_pts([(22, 6), (52, 26)], S), fill=(255, 255, 255, 110))
    spec = spec.filter(ImageFilter.GaussianBlur(S * 0.05))
    spec.putalpha(Image.composite(spec.getchannel("A"), Image.new("L", (S, S), 0), head))
    img = Image.alpha_composite(img, spec)
    jaw = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(jaw).polygon(_pts(JAW, S), fill=(10, 12, 16, 70))
    img = Image.alpha_composite(img, jaw)
    d = ImageDraw.Draw(img)
    for poly in (SOCKET_L, SOCKET_R):
        d.polygon(_pts(poly, S), fill=(30, 32, 38, 255))
    w = max(1, int(S * 0.012))
    if detail:
        for a, b in (CHEEK_L, CHEEK_R):
            d.line(_pts([a, b], S), fill=(52, 56, 64, 210), width=w)
        d.line(_pts(RIDGE, S), fill=(240, 242, 246, 110), width=w)
    d.polygon(_pts(MOUTH, S), fill=(22, 10, 12, 255) if detail else (34, 30, 34, 255))
    d.line(_pts(HEAD + [HEAD[0]], S), fill=EDGE + (255,), width=max(ss, int(S * 0.028)),
           joint="curve")

    eye = (128, 128, 136) if dim else RED
    if not dim and glow > 0:
        halo = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        hd = ImageDraw.Draw(halo)
        for poly in (EYE_L, EYE_R):
            hd.polygon(_pts(poly, S), fill=RED + (int(255 * min(1.0, glow)),))
        if detail:
            hd.polygon(_pts(MOUTH, S), fill=RED + (int(110 * glow),))
        halo = halo.filter(ImageFilter.GaussianBlur(S * 0.035))
        img = Image.alpha_composite(img, halo)
        img = Image.alpha_composite(img, halo) if glow > 0.6 else img
        d = ImageDraw.Draw(img)
    for poly in (EYE_L, EYE_R):
        d.polygon(_pts(poly, S), fill=eye + (255,))
    if not dim:  # white-hot core along each eye
        for (x1, y1), (x2, y2), (x3, y3), (x4, y4) in (EYE_L, EYE_R):
            a = ((x1 + x4) / 2 * 0.65 + (x2 + x3) / 2 * 0.35, (y1 + y4) / 2 * 0.65 + (y2 + y3) / 2 * 0.35)
            b = ((x2 + x3) / 2, (y2 + y3) / 2)
            core = tuple(int(r + (h - r) * min(1.0, glow)) for r, h in zip(RED, HOT))
            d.line(_pts([a, b], S), fill=core + (255,), width=max(1, int(S * (0.022 if detail else 0.03))))
    return img.resize((size, size), Image.LANCZOS)


def badge(size: int, glow: float = 1.0, dim: bool = False) -> Image.Image:
    """The mark on a dark round badge: for the tray and the desktop shortcut."""
    ss = 4
    S = size * ss
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((0, 0, S - 1, S - 1), fill=(16, 16, 20, 255))
    ring = max(ss, int(S * 0.045))
    d.ellipse((ring // 2, ring // 2, S - 1 - ring // 2, S - 1 - ring // 2),
              outline=(90, 14, 14, 255) if not dim else (70, 70, 76, 255), width=ring)
    img = img.resize((size, size), Image.LANCZOS)
    inner = int(size * 0.78)
    mark = render(inner, glow, dim)
    img.alpha_composite(mark, ((size - inner) // 2, int((size - inner) * 0.55)))
    return img


ICO_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def write_icon(path: Path) -> None:
    imgs = [render(n) for n in ICO_SIZES]  # the bare faceplate reads best at tray size
    imgs[-1].save(path, format="ICO", sizes=[(n, n) for n in ICO_SIZES], append_images=imgs[:-1])


def svg(cls: str = "logo") -> str:
    """Inline SVG of the mark. Its eyes are a group with class 'eyes' for the page to animate."""
    def pts(poly):
        return " ".join(f"{x:g},{y:g}" for x, y in poly)

    def line(a, b):
        return f'x1="{a[0]:g}" y1="{a[1]:g}" x2="{b[0]:g}" y2="{b[1]:g}"'

    rgb = lambda c: "#%02x%02x%02x" % c  # noqa: E731
    return (
        f'<svg class="{cls}" viewBox="0 0 100 100" aria-label="Ultron">'
        '<defs>'
        f'<linearGradient id="ul-lit" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{rgb(LIGHT[0])}"/>'
        f'<stop offset="1" stop-color="{rgb(LIGHT[1])}"/></linearGradient>'
        f'<linearGradient id="ul-shade" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{rgb(SHADE[0])}"/>'
        f'<stop offset="1" stop-color="{rgb(SHADE[1])}"/></linearGradient>'
        '<clipPath id="ul-left"><rect x="0" y="0" width="50" height="100"/></clipPath>'
        '<filter id="ul-glow" x="-50%" y="-50%" width="200%" height="200%">'
        '<feGaussianBlur stdDeviation="3.2"/></filter>'
        '</defs>'
        f'<polygon points="{pts(HEAD)}" fill="url(#ul-shade)"/>'
        f'<polygon points="{pts(HEAD)}" fill="url(#ul-lit)" clip-path="url(#ul-left)"/>'
        '<radialGradient id="ul-spec" cx=".5" cy=".5" r=".5"><stop offset="0" stop-color="#fff" stop-opacity=".42"/>'
        '<stop offset="1" stop-color="#fff" stop-opacity="0"/></radialGradient>'
        f'<ellipse cx="37" cy="16" rx="17" ry="11" fill="url(#ul-spec)"/>'
        f'<polygon points="{pts(JAW)}" fill="#0a0c10" fill-opacity=".27"/>'
        f'<polygon points="{pts(SOCKET_L)}" fill="#1e2026"/><polygon points="{pts(SOCKET_R)}" fill="#1e2026"/>'
        f'<line {line(*CHEEK_L)} stroke="#343840" stroke-width="1.2" stroke-opacity=".82"/>'
        f'<line {line(*CHEEK_R)} stroke="#343840" stroke-width="1.2" stroke-opacity=".82"/>'
        f'<line {line(*RIDGE)} stroke="#f0f2f6" stroke-width="1.2" stroke-opacity=".43"/>'
        f'<polygon points="{pts(MOUTH)}" fill="#160a0c"/>'
        f'<polygon points="{pts(HEAD)}" fill="none" stroke="{rgb(EDGE)}" stroke-width="2.8" stroke-linejoin="round"/>'
        '<g class="eyes">'
        f'<g filter="url(#ul-glow)" class="halo"><polygon points="{pts(EYE_L)}" fill="{rgb(RED)}"/>'
        f'<polygon points="{pts(EYE_R)}" fill="{rgb(RED)}"/><polygon points="{pts(MOUTH)}" fill="{rgb(RED)}" fill-opacity=".45"/></g>'
        f'<polygon points="{pts(EYE_L)}" fill="{rgb(RED)}"/><polygon points="{pts(EYE_R)}" fill="{rgb(RED)}"/>'
        '</g></svg>'
    )


def inline_into(page: Path) -> None:
    """Refresh the logo between <!--LOGO--> and <!--/LOGO--> in one of the app's pages."""
    html = page.read_text(encoding="utf-8")
    a, b = html.index("<!--LOGO-->") + len("<!--LOGO-->"), html.index("<!--/LOGO-->")
    page.write_text(html[:a] + svg() + html[b:], encoding="utf-8")


if __name__ == "__main__":
    here = Path(__file__).resolve().parent
    write_icon(here / "ultron.ico")
    render(256).save(here / "ultron_logo.png")
    inline_into(here / "ultron_app.html")
    print("wrote ultron.ico, ultron_logo.png and the logo in the taskbar")
