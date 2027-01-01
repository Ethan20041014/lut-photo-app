"""Generate the three demo LUTs and a sample photo for LUT 套片.

Run once with the app's Python:
    python tools/make_demo_luts.py
"""
from pathlib import Path
import math

import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
LUT_DIR = ROOT / "luts"
LUT_DIR.mkdir(exist_ok=True)


def write_cube(name: str, title: str, fn, size: int = 33) -> None:
    lines = [
        f'TITLE "{title}"',
        f"LUT_3D_SIZE {size}",
        "DOMAIN_MIN 0.0 0.0 0.0",
        "DOMAIN_MAX 1.0 1.0 1.0",
    ]
    # .cube order: red varies fastest, then green, then blue
    for b_i in range(size):
        for g_i in range(size):
            for r_i in range(size):
                r = r_i / (size - 1)
                g = g_i / (size - 1)
                b = b_i / (size - 1)
                out = fn(r, g, b)
                lines.append(f"{out[0]:.6f} {out[1]:.6f} {out[2]:.6f}")
    (LUT_DIR / name).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("wrote", LUT_DIR / name)


def contrast(x: float, k: float = 0.12) -> float:
    return float(np.clip((x - 0.5) * (1.0 + k) + 0.5, 0.0, 1.0))


def warm(r, g, b):
    return (
        contrast(np.clip(r * 1.04 + 0.015, 0, 1), 0.10),
        contrast(np.clip(g * 1.00 + 0.005, 0, 1), 0.08),
        contrast(np.clip(b * 0.93 - 0.005, 0, 1), 0.06),
    )


def cool(r, g, b):
    return (
        contrast(np.clip(r * 0.94 - 0.005, 0, 1), 0.08),
        contrast(np.clip(g * 1.00 + 0.005, 0, 1), 0.08),
        contrast(np.clip(b * 1.06 + 0.015, 0, 1), 0.10),
    )


def bw(r, g, b):
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    y = contrast(np.clip((y - 0.02) * 1.05, 0, 1), 0.22)
    return (y, y, y)


write_cube("demo-warm.cube", "Demo · 暖调", warm)
write_cube("demo-cool.cube", "Demo · 冷青", cool)
write_cube("demo-bw.cube", "Demo · 黑白", bw)


# ---------------------------------------------------------------- sample photo
W, H = 1200, 800
yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
u = xx / (W - 1)
v = yy / (H - 1)
r = np.clip(0.15 + 0.75 * u + 0.12 * np.sin(v * math.pi * 2), 0, 1)
g = np.clip(0.18 + 0.62 * (1 - v) + 0.10 * np.sin(u * math.pi * 2), 0, 1)
b = np.clip(0.35 + 0.42 * np.sin(u * math.pi) + 0.10 * (1 - u), 0, 1)
img = Image.fromarray((np.dstack([r, g, b]) * 255).astype(np.uint8), "RGB")
draw = ImageDraw.Draw(img)

patches = [
    ("#d94b4b", "红"), ("#e08a3c", "橙"), ("#e3c84a", "黄"), ("#5fb36a", "绿"),
    ("#3f8fc4", "蓝"), ("#6a5bc2", "紫"), ("#e19aae", "粉"), ("#5b8f8c", "青"),
]
for i, (hexc, label) in enumerate(patches):
    x0 = 60 + i * 135
    y0 = 600
    draw.rounded_rectangle([x0, y0, x0 + 105, y0 + 105], radius=12, fill=hexc, outline="#ffffff", width=2)
    draw.text((x0 + 36, y0 + 118), label, fill="#ffffff")

# grey ramp at the top
for i in range(16):
    val = int(255 * i / 15)
    draw.rectangle([40 + i * 70, 40, 40 + i * 70 + 66, 100], fill=(val, val, val))

draw.text((60, 130), "LUT sample · color patches + gradient", fill="#ffffff")
img.save(ROOT / "sample.jpg", quality=92)
print("wrote", ROOT / "sample.jpg")
