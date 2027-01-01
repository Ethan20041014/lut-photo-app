"""Regression checks for per-color strength (color picker) math."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from lut_core import apply_selective, load_cube, load_image, srgb_to_lab  # noqa: E402

lut = load_cube(ROOT / "luts" / "demo-warm.cube")
im = load_image(ROOT / "sample.jpg")  # 1200 x 800
arr = np.asarray(im, dtype=np.float32) / 255.0

# Lab sanity checks
white = srgb_to_lab(np.array([[[1.0, 1.0, 1.0]]], dtype=np.float32))[0, 0]
black = srgb_to_lab(np.array([[[0.0, 0.0, 0.0]]], dtype=np.float32))[0, 0]
red = srgb_to_lab(np.array([[[1.0, 0.0, 0.0]]], dtype=np.float32))[0, 0]
print("Lab white", np.round(white, 2), "black", np.round(black, 2), "red", np.round(red, 2))
assert abs(white[0] - 100) < 0.1 and abs(white[1]) < 0.1 and abs(white[2]) < 0.1
assert abs(black[0]) < 0.1
assert 50 < red[0] < 56 and 70 < red[1] < 90 and 55 < red[2] < 80

# red patch / blue patch centers from make_demo_luts.py
red_center = arr[652, 112]
blue_center = arr[652, 652]
print("red target", np.round(red_center * 255).astype(int), "blue", np.round(blue_center * 255).astype(int))

global_out = lut.apply(arr, 1.0)
sel = apply_selective(
    lut,
    arr,
    global_strength=1.0,
    adjustments=[{"rgb": red_center, "strength": 0.0, "tolerance": 24.0}],
)

# Red patch should be left ~unchanged (strength 0), blue patch should still get the LUT.
rng = slice(600, 700)
red_sel = np.abs(sel[640:665, 90:135] - arr[640:665, 90:135]).mean()
red_glob = np.abs(global_out[640:665, 90:135] - arr[640:665, 90:135]).mean()
blue_sel = np.abs(sel[640:665, 630:675] - global_out[640:665, 630:675]).mean()
blue_glob = np.abs(global_out[640:665, 630:675] - arr[640:665, 630:675]).mean()
print("red patch: sel-vs-orig", round(float(red_sel), 4), "global-vs-orig", round(float(red_glob), 4))
print("blue patch: sel-vs-global", round(float(blue_sel), 5), "global-vs-orig", round(float(blue_glob), 4))
assert red_sel < red_glob * 0.25, "red range should be much less affected"
assert blue_sel < 0.005, "unrelated colors should equal the global LUT result"

# Strength 0 for the picked color -> exactly original at the picked pixel center.
sel2 = apply_selective(
    lut,
    arr,
    global_strength=0.8,
    adjustments=[{"rgb": red_center, "strength": 0.0, "tolerance": 30.0}],
)
print("picked center diff from original", float(np.abs(sel2[652, 112] - arr[652, 112]).max()))
assert np.abs(sel2[652, 112] - arr[652, 112]).max() < 1e-4

# Higher strength for picked color than global should increase effect there.
sel3 = apply_selective(
    lut,
    arr,
    global_strength=0.2,
    adjustments=[{"rgb": red_center, "strength": 1.0, "tolerance": 30.0}],
)
red_high = np.abs(sel3[640:665, 90:135] - arr[640:665, 90:135]).mean()
blue_low = np.abs(sel3[640:665, 630:675] - arr[640:665, 630:675]).mean()
print("red high", round(float(red_high), 4), "blue low", round(float(blue_low), 4))
assert red_high > blue_low * 2

print("SELECTIVE OK")
