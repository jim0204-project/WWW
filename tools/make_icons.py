"""產生「時地人 WWW」圖示（SVG / PNG / ICO）。

幾何數值量測自設計稿（256 單位座標）：
  外圈半徑 101.8、內緣為偏心圓（偏移 25.25、半徑 96.98），三段弧各相差 120 度。
執行： .venv\\Scripts\\python.exe tools\\make_icons.py
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "web" / "icons"

NAVY = "#121C3F"
BLUE = "#1E88F2"    # When  時
ORANGE = "#FF8B2A"  # Who   人
GREEN = "#24B54B"   # Where 地
WHITE = "#FFFFFF"

U = 256.0           # 設計座標
C = 128.0
R_OUT = 101.8
IN_D = 25.25
IN_PHI = math.radians(-24.5)
IN_RHO = 96.98
THICK_END = 167.5   # 藍色弧粗端角度（數學座標，y 向上）
CORNER = 56.0

W_POLY = [
    (80, 95), (100, 95), (114, 147.5), (127.75, 108.5), (141.5, 147.5),
    (155.5, 95), (175.5, 95), (156, 166), (136, 166), (127.75, 138),
    (119.5, 166), (99.5, 166),
]


def r_inner(theta: float, rot: float) -> float:
    """內緣半徑；theta 為數學角度(弧度)，rot 為該弧相對藍色弧的旋轉量。"""
    a = theta - (IN_PHI + rot)
    return IN_D * math.cos(a) + math.sqrt(max(IN_RHO ** 2 - (IN_D * math.sin(a)) ** 2, 0.0))


def tip_angle() -> float:
    """藍色弧尖端角度（內緣與外圈相交處）。"""
    lo, hi = math.radians(20), math.radians(THICK_END)
    for _ in range(60):
        mid = (lo + hi) / 2
        if r_inner(mid, 0.0) >= R_OUT:
            lo = mid
        else:
            hi = mid
    return math.degrees(hi)


TIP = tip_angle() + 3.0   # 尖端略為截短，與下一段弧之間留一道細縫


def pt(r: float, deg: float) -> tuple[float, float]:
    t = math.radians(deg)
    return (C + r * math.cos(t), C - r * math.sin(t))


def arc_polygon(rot_deg: float, steps: int = 160) -> list[tuple[float, float]]:
    rot = math.radians(rot_deg)
    a0, a1 = THICK_END + rot_deg, TIP + rot_deg
    outer = [pt(R_OUT, a0 + (a1 - a0) * i / steps) for i in range(steps + 1)]
    inner = []
    for i in range(steps + 1):
        deg = a1 + (a0 - a1) * i / steps
        inner.append(pt(min(r_inner(math.radians(deg), rot), R_OUT), deg))
    return outer + inner


ARCS = [(BLUE, 0.0), (ORANGE, -120.0), (GREEN, -240.0)]


def render(size: int, rounded: bool = True, content_scale: float = 1.0) -> Image.Image:
    ss = 4 if size >= 256 else 8
    n = size * ss
    k = n / U
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if rounded:
        d.rounded_rectangle([0, 0, n - 1, n - 1], radius=CORNER * k, fill=NAVY)
    else:
        d.rectangle([0, 0, n, n], fill=NAVY)

    def tr(p):
        x, y = p
        return ((C + (x - C) * content_scale) * k, (C + (y - C) * content_scale) * k)

    for color, rot in ARCS:
        d.polygon([tr(p) for p in arc_polygon(rot)], fill=color)
    d.polygon([tr(p) for p in W_POLY], fill=WHITE)
    return img.resize((size, size), Image.LANCZOS)


def svg(rounded: bool = True) -> str:
    def f(v: float) -> str:
        return f"{v:.2f}".rstrip("0").rstrip(".")

    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256">']
    if rounded:
        parts.append(f'<rect width="256" height="256" rx="{f(CORNER)}" fill="{NAVY}"/>')
    else:
        parts.append(f'<rect width="256" height="256" fill="{NAVY}"/>')
    for color, rot in ARCS:
        a0, a1 = THICK_END + rot, TIP + rot
        o0, o1 = pt(R_OUT, a0), pt(R_OUT, a1)
        i0 = pt(r_inner(math.radians(a0), math.radians(rot)), a0)
        i1 = pt(r_inner(math.radians(a1), math.radians(rot)), a1)
        dpath = (
            f"M{f(o0[0])} {f(o0[1])}"
            f"A{f(R_OUT)} {f(R_OUT)} 0 0 1 {f(o1[0])} {f(o1[1])}"
            f"L{f(i1[0])} {f(i1[1])}"
            f"A{f(IN_RHO)} {f(IN_RHO)} 0 0 0 {f(i0[0])} {f(i0[1])}Z"
        )
        parts.append(f'<path d="{dpath}" fill="{color}"/>')
    pts = " ".join(f"{f(x)},{f(y)}" for x, y in W_POLY)
    parts.append(f'<polygon points="{pts}" fill="{WHITE}"/>')
    parts.append("</svg>")
    return "".join(parts)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "icon.svg").write_text(svg(True), encoding="utf-8")
    (OUT / "icon-square.svg").write_text(svg(False), encoding="utf-8")

    for s in (512, 192, 64, 32):
        render(s).save(OUT / f"icon-{s}.png")
    # 手機主畫面：滿版方形（系統會自行套圓角）
    render(180, rounded=False).convert("RGB").save(OUT / "apple-touch-icon.png")
    render(512, rounded=False, content_scale=0.86).convert("RGB").save(OUT / "icon-maskable-512.png")
    render(192, rounded=False, content_scale=0.86).convert("RGB").save(OUT / "icon-maskable-192.png")

    sizes = [16, 24, 32, 48, 64, 128, 256]
    frames = [render(s) for s in sizes]
    frames[-1].save(OUT / "app.ico", format="ICO", append_images=frames[:-1],
                    sizes=[(s, s) for s in sizes])
    fav = [render(s) for s in (16, 32, 48)]
    fav[-1].save(OUT / "favicon.ico", format="ICO", append_images=fav[:-1],
                 sizes=[(16, 16), (32, 32), (48, 48)])
    print("icons written to", OUT, "| tip angle = %.1f" % TIP)


if __name__ == "__main__":
    main()
