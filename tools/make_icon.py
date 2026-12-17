"""Draws assets/vinylcut.ico (and a PNG preview). Needs Pillow: pip install pillow.

Design: red rounded tile, yellow hexagon "sticker" with a dashed white cut
line around it, and a white drag-knife blade finishing the cut.
"""
import math
from pathlib import Path
from PIL import Image, ImageDraw

S = 1024                      # draw big, downsample for each icon size
RED, YELLOW, WHITE, DARK = (200, 30, 45), (255, 200, 30), (255, 255, 255), (60, 20, 25)
OUT = Path(__file__).resolve().parent.parent / "assets"


def hexagon(cx, cy, r, rot=90):
    return [(cx + r * math.cos(math.radians(rot + 60 * i)),
             cy + r * math.sin(math.radians(rot + 60 * i))) for i in range(6)]


def dashed(d, pts, width, dash, gap, fill):
    pts = pts + [pts[0]]
    carry = 0.0                               # distance into the current dash/gap
    on = True
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        seg = math.hypot(x1 - x0, y1 - y0)
        t = 0.0
        while t < seg:
            run = (dash if on else gap) - carry
            step = min(run, seg - t)
            if on:
                a, b = t / seg, (t + step) / seg
                d.line([(x0 + (x1 - x0) * a, y0 + (y1 - y0) * a),
                        (x0 + (x1 - x0) * b, y0 + (y1 - y0) * b)], fill=fill, width=width)
            t += step
            carry += step
            if carry >= (dash if on else gap) - 1e-6:
                carry, on = 0.0, not on


def draw():
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([24, 24, S - 24, S - 24], radius=200, fill=RED)

    cx, cy = 420, 590
    d.polygon(hexagon(cx, cy, 250), fill=YELLOW)
    dashed(d, hexagon(cx, cy, 330), width=34, dash=70, gap=45, fill=WHITE)

    # blade: a slim white wedge pointing at the cut line's upper-right corner
    tip = hexagon(cx, cy, 330)[5]             # vertex at upper right
    ang = math.radians(-50)                   # direction from tip up to handle
    ux, uy = math.cos(ang), math.sin(ang)
    nx, ny = -uy, ux
    L, W = 260, 72
    base = (tip[0] + ux * L, tip[1] + uy * L)
    blade = [tip, (base[0] + nx * W, base[1] + ny * W), (base[0] - nx * W, base[1] - ny * W)]
    d.polygon(blade, fill=WHITE, outline=DARK, width=10)
    hb = (base[0] + ux * 30, base[1] + uy * 30)   # holder cap
    d.line([base, hb], fill=DARK, width=150)
    d.line([base, hb], fill=WHITE, width=124)
    return im


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    big = draw()
    big.resize((256, 256), Image.LANCZOS).save(OUT / "vinylcut.png")
    big.save(OUT / "vinylcut.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    print("wrote", OUT / "vinylcut.ico")
