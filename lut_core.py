"""3D LUT (.cube) parsing and photo application.

Only Pillow and numpy are required. The LUT data order in a .cube file is
red varying fastest, then green, then blue.
"""
from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image, ImageOps

try:  # optional HEIC support; harmless if pillow-heif is not installed
    from pillow_heif import register_heif_opener

    register_heif_opener()
except Exception:
    pass


class LutError(ValueError):
    """A .cube file could not be understood."""


@dataclass
class CubeLUT:
    title: Optional[str]
    size: int
    table: np.ndarray  # shape (R, G, B, 3), float32
    domain_min: np.ndarray  # shape (3,), float32
    domain_max: np.ndarray  # shape (3,), float32
    path: Optional[str] = None

    def evaluate_chunk(self, c: np.ndarray) -> np.ndarray:
        """Apply the LUT to an (N, 3) float chunk, without strength blending."""
        c = np.asarray(c, dtype=np.float32)
        n = float(self.size - 1)
        scale = 1.0 / (self.domain_max - self.domain_min)
        table = self.table

        x = np.clip((c - self.domain_min) * scale, 0.0, 1.0) * n
        i0 = np.floor(x).astype(np.int32)
        np.clip(i0, 0, self.size - 1, out=i0)
        i1 = np.minimum(i0 + 1, self.size - 1)
        f = x - i0.astype(np.float32)

        r0, g0, b0 = i0[:, 0], i0[:, 1], i0[:, 2]
        r1, g1, b1 = i1[:, 0], i1[:, 1], i1[:, 2]
        fr, fg, fb = f[:, 0:1], f[:, 1:2], f[:, 2:3]

        c000 = table[r0, g0, b0]
        c100 = table[r1, g0, b0]
        c010 = table[r0, g1, b0]
        c110 = table[r1, g1, b0]
        c001 = table[r0, g0, b1]
        c101 = table[r1, g0, b1]
        c011 = table[r0, g1, b1]
        c111 = table[r1, g1, b1]

        c00 = c000 + (c100 - c000) * fr
        c10 = c010 + (c110 - c010) * fr
        c01 = c001 + (c101 - c001) * fr
        c11 = c011 + (c111 - c011) * fr
        c0 = c00 + (c10 - c00) * fg
        c1 = c01 + (c11 - c01) * fg
        return np.clip(c0 + (c1 - c0) * fb, 0.0, 1.0)

    def apply(self, rgb: np.ndarray, strength: float = 1.0) -> np.ndarray:
        """Apply the LUT to an (H, W, 3) float array in [0, 1]."""
        rgb = np.asarray(rgb, dtype=np.float32)
        if rgb.ndim != 3 or rgb.shape[2] != 3:
            raise ValueError("图片数组形状应为 (H, W, 3)")

        strength = float(min(1.0, max(0.0, strength)))
        h, w, _ = rgb.shape
        src = rgb.reshape(-1, 3)
        out = np.empty_like(src)
        chunk = 700_000  # keeps peak memory reasonable on large photos
        for start in range(0, len(src), chunk):
            c = src[start : start + chunk]
            v = self.evaluate_chunk(c)
            out[start : start + chunk] = c + (v - c) * strength
        return np.clip(out.reshape(h, w, 3), 0.0, 1.0)


# ---------------------------------------------------------------- selective color
_XYZ_FROM_LINEAR_RGB = np.array(
    [
        [0.4124564, 0.3575761, 0.1804375],
        [0.2126729, 0.7151522, 0.0721750],
        [0.0193339, 0.1191920, 0.9503041],
    ],
    dtype=np.float32,
)
_D65_WHITE = np.array([0.95047, 1.0, 1.08883], dtype=np.float32)


def srgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    """Convert sRGB (0..1, any leading shape with last axis 3) to CIELAB (D65)."""
    rgb = np.asarray(rgb, dtype=np.float32)
    lin = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    xyz = (lin @ _XYZ_FROM_LINEAR_RGB.T) / _D65_WHITE
    eps = 216.0 / 24389.0
    kappa = 24389.0 / 27.0
    f = np.where(xyz > eps, np.cbrt(xyz), (kappa * xyz + 16.0) / 116.0)
    L = 116.0 * f[..., 1] - 16.0
    a = 500.0 * (f[..., 0] - f[..., 1])
    b = 200.0 * (f[..., 1] - f[..., 2])
    return np.stack([L, a, b], axis=-1)


def apply_selective(
    lut: CubeLUT,
    rgb: np.ndarray,
    global_strength: float = 1.0,
    adjustments: list[dict] | None = None,
    lightness_weight: float = 0.35,
) -> np.ndarray:
    """Apply a LUT with per-color-range strength.

    adjustments: list of {"rgb": (r,g,b) 0..1, "strength": 0..1, "tolerance": ΔE}
    Pixels near a target color use that row's strength; other pixels use
    global_strength.  Color distance is CIELAB with lightness weighted by
    `lightness_weight`; the mask softens smoothly toward the tolerance edge.
    Later rows win where their masks overlap.
    """
    rgb = np.asarray(rgb, dtype=np.float32)
    if rgb.ndim != 3 or rgb.shape[2] != 3:
        raise ValueError("图片数组形状应为 (H, W, 3)")
    global_strength = float(min(1.0, max(0.0, global_strength)))
    rows = []
    for a in adjustments or []:
        target = np.asarray(a.get("rgb", (0.5, 0.5, 0.5)), dtype=np.float32)
        target_lab = srgb_to_lab(target.reshape(1, 3))[0]
        rows.append(
            (
                target_lab,
                float(min(1.0, max(0.0, float(a.get("strength", global_strength))))),
                max(1e-3, float(a.get("tolerance", 24.0))),
            )
        )
    if not rows:
        return lut.apply(rgb, global_strength)

    h, w, _ = rgb.shape
    src = rgb.reshape(-1, 3)
    out = np.empty_like(src)
    chunk = 700_000
    for start in range(0, len(src), chunk):
        c = src[start : start + chunk]
        v = lut.evaluate_chunk(c)
        s = np.full((len(c), 1), global_strength, dtype=np.float32)
        labs = srgb_to_lab(c)
        for target_lab, strength, tolerance in rows:
            dL = labs[:, 0] - target_lab[0]
            da = labs[:, 1] - target_lab[1]
            db = labs[:, 2] - target_lab[2]
            d = np.sqrt((lightness_weight * dL) ** 2 + da * da + db * db)
            t = np.clip(1.0 - d / tolerance, 0.0, 1.0)
            mask = (t * t * (3.0 - 2.0 * t))[:, None]
            s = s * (1.0 - mask) + strength * mask
        out[start : start + chunk] = c + (v - c) * s
    return np.clip(out.reshape(h, w, 3), 0.0, 1.0)


def load_cube(path: str | Path) -> CubeLUT:
    """Parse a 3D .cube LUT. Raises LutError with a readable message."""
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise LutError(f"读不到文件：{exc}") from exc

    size = None
    dmin = None
    dmax = None
    title = None
    data: list[tuple[float, float, float]] = []

    for raw in text.splitlines():
        line = raw.strip().lstrip("\ufeff")
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        key = parts[0].upper()
        if key == "TITLE":
            title = " ".join(parts[1:]).strip().strip('"')
            continue
        if key == "LUT_3D_SIZE":
            if len(parts) < 2:
                raise LutError("LUT_3D_SIZE 缺少数值")
            try:
                size = int(parts[1])
            except ValueError as exc:
                raise LutError("LUT_3D_SIZE 不是整数") from exc
            if not 2 <= size <= 256:
                raise LutError(f"LUT_3D_SIZE={size} 超出支持范围 (2-256)")
            continue
        if key == "LUT_1D_SIZE":
            raise LutError("这是 1D LUT，暂时不支持；只支持 3D .cube")
        if key == "DOMAIN_MIN":
            if len(parts) >= 4:
                dmin = np.array([float(x) for x in parts[1:4]], dtype=np.float32)
            else:
                raise LutError("DOMAIN_MIN 需要 3 个数")
            continue
        if key == "DOMAIN_MAX":
            if len(parts) >= 4:
                dmax = np.array([float(x) for x in parts[1:4]], dtype=np.float32)
            else:
                raise LutError("DOMAIN_MAX 需要 3 个数")
            continue
        if key == "LUT_3D_INPUT_RANGE":
            if len(parts) >= 3:
                lo, hi = float(parts[1]), float(parts[2])
                dmin = np.full(3, lo, dtype=np.float32)
                dmax = np.full(3, hi, dtype=np.float32)
            continue
        if key.startswith("LUT_"):
            # Other metadata keywords (e.g. LUT_3D_OUTPUT_RANGE) are ignored.
            continue

        try:
            if len(parts) >= 3:
                r, g, b = float(parts[0]), float(parts[1]), float(parts[2])
            else:
                raise ValueError
        except ValueError:
            # Unknown/decorative line: skip rather than failing the file.
            continue
        data.append((r, g, b))

    if size is None:
        raise LutError("缺少 LUT_3D_SIZE")
    expected = size ** 3
    if len(data) != expected:
        raise LutError(f"数据行数 {len(data)}，应为 {size}^3 = {expected}")

    raw = np.asarray(data, dtype=np.float32)
    # raw order: red fastest, then green, then blue -> axes (B, G, R)
    table = raw.reshape((size, size, size, 3)).transpose(2, 1, 0, 3)
    table = np.ascontiguousarray(table, dtype=np.float32)

    if dmin is None:
        dmin = np.zeros(3, dtype=np.float32)
    if dmax is None:
        dmax = np.ones(3, dtype=np.float32)
    if np.any(dmax <= dmin):
        raise LutError("DOMAIN_MAX 必须大于 DOMAIN_MIN")

    return CubeLUT(title=title, size=size, table=table, domain_min=dmin, domain_max=dmax, path=str(p))


def load_image(path: str | Path, max_size: Optional[int] = None) -> Image.Image:
    """Open a photo, honour EXIF orientation, return RGB (optionally resized)."""
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im)
        if max_size:
            im.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
        return im.convert("RGB")


def image_size(path: str | Path) -> tuple[int, int]:
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im)
        return im.size


def to_image(arr: np.ndarray) -> Image.Image:
    arr = np.clip(np.asarray(arr, dtype=np.float32), 0.0, 1.0)
    return Image.fromarray((arr * 255.0 + 0.5).astype(np.uint8), "RGB")


def pil_to_jpeg_bytes(im: Image.Image, quality: int = 88) -> bytes:
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=int(quality), optimize=True)
    return buf.getvalue()


def arr_to_jpeg_bytes(arr: np.ndarray, quality: int = 88) -> bytes:
    return pil_to_jpeg_bytes(to_image(arr), quality=quality)
