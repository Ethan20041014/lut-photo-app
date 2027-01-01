#!/usr/bin/env python3
"""LUT 套片 — a tiny local web app for applying 3D LUTs to photos.

Run with any Python that has Pillow + numpy installed:
    python server.py
Then open http://127.0.0.1:8765/
"""
from __future__ import annotations

import argparse
import io
import json
import math
import os
import secrets
import shutil
import sys
import threading
import time
import traceback
import urllib.parse
import webbrowser
import zipfile
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from lut_core import (
    CubeLUT,
    apply_selective,
    arr_to_jpeg_bytes,
    image_size,
    load_cube,
    load_image,
    pil_to_jpeg_bytes,
    to_image,
)

_FROZEN = bool(getattr(sys, "frozen", False))
if _FROZEN:
    RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    _local = os.environ.get("LOCALAPPDATA")
    _default_app_dir = (Path(_local) if _local else (Path.home() / ".local" / "share")) / "LutPhotoApp"
else:
    RESOURCE_DIR = Path(__file__).resolve().parent
    _default_app_dir = RESOURCE_DIR

APP_DIR = Path(os.environ.get("LUT_APP_DATA") or _default_app_dir).expanduser().resolve()
LUT_DIR = APP_DIR / "luts"
DATA_DIR = APP_DIR / "_data"
PHOTO_DIR = DATA_DIR / "photos"
OUT_DIR = DATA_DIR / "out"
PHOTO_META = DATA_DIR / "photos.json"
LUT_NAMES = DATA_DIR / "lut_names.json"
INDEX_HTML = RESOURCE_DIR / "index.html"
DEMO_LUT_DIR = RESOURCE_DIR / "luts"

MAX_PHOTO_BYTES = 200 * 1024 * 1024
MAX_LUT_BYTES = 60 * 1024 * 1024
MAX_JSON_BYTES = 2 * 1024 * 1024
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif"}


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


# ---------------------------------------------------------------- state
_photos: dict[str, dict[str, Any]] = {}
_photos_lock = threading.Lock()
_photos_meta_lock = threading.Lock()

_lut_lock = threading.Lock()
_lut_names: dict[str, str] = {}
_lut_names_lock = threading.Lock()
_lut_cache: dict[str, tuple[float, CubeLUT]] = {}
_lut_entries: list[dict[str, Any]] = []
_lut_errors: list[dict[str, str]] = []
_luts_snapshot: dict[str, CubeLUT] = {}
_lut_signature: tuple = ()

_preview_cache: "OrderedDict[tuple, bytes]" = OrderedDict()
_preview_lock = threading.Lock()
_PREVIEW_CACHE_LIMIT = 240


# ---------------------------------------------------------------- helpers
def ensure_dirs() -> None:
    for d in (LUT_DIR, PHOTO_DIR, OUT_DIR):
        d.mkdir(parents=True, exist_ok=True)


def _seed_demo_luts() -> None:
    """Copy bundled demo LUTs into a fresh user LUT folder (installed builds only)."""
    try:
        if DEMO_LUT_DIR.resolve() == LUT_DIR.resolve():
            return
        if LUT_DIR.exists() and any(LUT_DIR.rglob("*.cube")):
            return
        LUT_DIR.mkdir(parents=True, exist_ok=True)
        for p in sorted(DEMO_LUT_DIR.glob("demo-*.cube")):
            dest = LUT_DIR / p.name
            if not dest.exists():
                shutil.copyfile(p, dest)
    except OSError as exc:
        print(f"警告：初始化演示 LUT 失败：{exc}", file=sys.stderr)


def _save_photos_meta() -> None:
    """Persist the photo list (id -> name/file/dimensions) so a restart keeps it."""
    with _photos_meta_lock:
        with _photos_lock:
            payload = {
                pid: {
                    "name": meta["name"],
                    "file": Path(meta["path"]).name,
                    "width": meta["width"],
                    "height": meta["height"],
                }
                for pid, meta in _photos.items()
            }
        try:
            PHOTO_META.parent.mkdir(parents=True, exist_ok=True)
            tmp = PHOTO_META.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(PHOTO_META)
        except OSError as exc:
            print(f"警告：保存照片列表失败：{exc}", file=sys.stderr)


def _load_photos_meta() -> None:
    if not PHOTO_META.is_file():
        return
    try:
        raw = json.loads(PHOTO_META.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        print(f"警告：读取照片列表失败：{exc}", file=sys.stderr)
        return
    if not isinstance(raw, dict):
        return
    loaded: dict[str, dict[str, Any]] = {}
    for pid, item in raw.items():
        if not isinstance(item, dict):
            continue
        fname = Path(str(item.get("file") or "")).name
        if not fname:
            continue
        path = PHOTO_DIR / fname
        if not path.is_file():
            continue
        try:
            width, height = image_size(path)
        except Exception:  # noqa: BLE001
            continue
        loaded[str(pid)] = {
            "id": str(pid),
            "name": str(item.get("name") or fname),
            "path": str(path),
            "width": width,
            "height": height,
        }
    with _photos_lock:
        _photos.update(loaded)
    if loaded:
        print(f"已恢复 {len(loaded)} 张照片")


def _load_lut_names() -> None:
    if not LUT_NAMES.is_file():
        return
    try:
        raw = json.loads(LUT_NAMES.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        print(f"警告：读取 LUT 重命名失败：{exc}", file=sys.stderr)
        return
    if not isinstance(raw, dict):
        return
    with _lut_names_lock:
        _lut_names.clear()
        for lid, name in raw.items():
            if isinstance(name, str) and name.strip():
                _lut_names[str(lid)] = name.strip()


def _save_lut_names() -> None:
    with _lut_names_lock:
        payload = dict(_lut_names)
    try:
        LUT_NAMES.parent.mkdir(parents=True, exist_ok=True)
        tmp = LUT_NAMES.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(LUT_NAMES)
    except OSError as exc:
        print(f"警告：保存 LUT 重命名失败：{exc}", file=sys.stderr)


def _safe_stem(name: str, fallback: str = "file") -> str:
    s = Path(str(name)).name
    s = urllib.parse.unquote(s)
    s = "".join(ch if (ch.isalnum() or ch in "-_. ()[]") else "_" for ch in s).strip(" .")
    return (s or fallback)[:120]


def _unique_path(directory: Path, stem: str, suffix: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    cand = directory / f"{stem}{suffix}"
    i = 2
    while cand.exists():
        cand = directory / f"{stem}-{i}{suffix}"
        i += 1
    return cand


# ---------------------------------------------------------------- LUTs
def delete_luts(lut_ids: list[str]) -> list[str]:
    clean = list(dict.fromkeys(str(i) for i in lut_ids if str(i)))
    if not clean:
        raise ApiError(400, "没有要删除的 LUT")
    base = LUT_DIR.resolve()
    targets: list[tuple[str, Path]] = []
    for lid in clean:
        path = (LUT_DIR / Path(lid)).resolve()
        try:
            path.relative_to(base)
        except ValueError as exc:
            raise ApiError(400, f"非法 LUT 路径：{lid}") from exc
        if path.suffix.lower() != ".cube":
            raise ApiError(400, f"只能删除 .cube 文件：{lid}")
        if not path.is_file():
            raise ApiError(404, f"LUT 不存在（可能已被删除）：{lid}")
        targets.append((lid, path))
    for _, path in targets:
        path.unlink(missing_ok=True)
    with _lut_names_lock:
        for lid, _ in targets:
            _lut_names.pop(lid, None)
    _save_lut_names()
    scan_luts()
    return [lid for lid, _ in targets]


def rename_lut(lut_id: str, new_name: str) -> str:
    name = " ".join(str(new_name or "").split())
    if not name:
        raise ApiError(400, "名字不能为空")
    if len(name) > 80:
        raise ApiError(400, "名字最多 80 个字符")
    entries, _errors = scan_luts()
    if not any(e["id"] == lut_id for e in entries):
        raise ApiError(404, f"LUT 不存在：{lut_id}")
    with _lut_names_lock:
        _lut_names[str(lut_id)] = name
    _save_lut_names()
    scan_luts()
    return name


def scan_luts() -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    global _lut_signature
    with _lut_lock:
        new_cache: dict[str, tuple[float, CubeLUT]] = {}
        entries: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []
        with _lut_names_lock:
            names = dict(_lut_names)

        if LUT_DIR.exists():
            for p in sorted(LUT_DIR.rglob("*.cube"), key=lambda x: str(x).lower()):
                try:
                    rel = p.relative_to(LUT_DIR).as_posix()
                    mtime = p.stat().st_mtime
                except OSError as exc:
                    errors.append({"file": str(p), "error": str(exc)})
                    continue
                old = _lut_cache.get(rel)
                if old and old[0] == mtime:
                    lut = old[1]
                else:
                    try:
                        lut = load_cube(p)
                    except Exception as exc:  # noqa: BLE001
                        errors.append({"file": rel, "error": str(exc)})
                        continue
                new_cache[rel] = (mtime, lut)
                entries.append(
                    {
                        "id": rel,
                        "name": names.get(rel) or lut.title or p.stem,
                        "file": rel,
                        "size": lut.size,
                        "mtime": int(mtime),
                    }
                )

        entries.sort(key=lambda e: (e["name"].lower(), e["id"]))
        signature = tuple((e["id"], e["mtime"]) for e in entries) + tuple(
            (e["file"], e["error"]) for e in errors
        )
        if signature != _lut_signature:
            _lut_signature = signature
            with _preview_lock:
                _preview_cache.clear()

        _lut_cache.clear()
        _lut_cache.update(new_cache)
        _lut_entries[:] = entries
        _lut_errors[:] = errors
        _luts_snapshot.clear()
        _luts_snapshot.update({e["id"]: new_cache[e["id"]][1] for e in entries})
        return list(entries), list(errors)


def get_lut(lut_id: str) -> CubeLUT:
    scan_luts()
    with _lut_lock:
        lut = _luts_snapshot.get(lut_id)
    if lut is None:
        raise ApiError(404, f"LUT 不存在：{lut_id}")
    return lut


def _save_cube(filename: str, data: bytes) -> dict[str, str]:
    if not data:
        raise ApiError(400, "LUT 文件为空")
    if len(data) > MAX_LUT_BYTES:
        raise ApiError(400, "LUT 文件太大（上限 60MB）")
    name = Path(urllib.parse.unquote(filename or "lut.cube")).name
    if not name.lower().endswith(".cube"):
        raise ApiError(400, "只支持 .cube 文件")
    base = _safe_stem(Path(name).stem, fallback="lut")
    dest = _unique_path(LUT_DIR, base, ".cube")
    dest.write_bytes(data)
    try:
        lut = load_cube(dest)
    except Exception as exc:  # noqa: BLE001
        dest.unlink(missing_ok=True)
        raise ApiError(400, f"{name}：{exc}") from exc
    return {"id": dest.name, "name": lut.title or dest.stem}


def add_luts_blob(filename: str, data: bytes) -> tuple[list[dict[str, str]], list[str]]:
    added: list[dict[str, str]] = []
    errors: list[str] = []
    if not data:
        raise ApiError(400, "空文件")
    name = Path(urllib.parse.unquote(filename or "lut.cube")).name
    is_zip = name.lower().endswith(".zip") or data[:2] == b"PK"
    if is_zip:
        try:
            zf = zipfile.ZipFile(io.BytesIO(data))
        except Exception as exc:  # noqa: BLE001
            raise ApiError(400, f"不是有效的 zip：{exc}") from exc
        with zf:
            infos = [
                i
                for i in zf.infolist()
                if not i.is_dir() and i.filename.lower().endswith(".cube")
            ]
            if not infos:
                raise ApiError(400, "zip 里没有 .cube 文件")
            for info in infos[:500]:
                if info.file_size > MAX_LUT_BYTES:
                    errors.append(f"{info.filename}：文件太大，已跳过")
                    continue
                try:
                    raw = zf.read(info)
                    added.append(_save_cube(Path(info.filename).name, raw))
                except ApiError as exc:
                    errors.append(f"{info.filename}：{exc.message}")
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{info.filename}：{exc}")
            if len(infos) > 500:
                errors.append("zip 里 LUT 超过 500 个，只处理了前 500 个")
    else:
        if not name.lower().endswith(".cube"):
            raise ApiError(400, "只支持 .cube 或 .zip")
        added.append(_save_cube(name, data))
    scan_luts()
    return added, errors


# ---------------------------------------------------------------- photos
def _photo_public(meta: dict[str, Any]) -> dict[str, Any]:
    return {k: meta[k] for k in ("id", "name", "width", "height")}


def _parse_adjustments(raw: Any) -> list[dict[str, Any]]:
    """Validate per-color strength rows.

    Each row: {"rgb": [r,g,b] in 0..255, "strength": 0..1, "tolerance": ΔE}.
    Invalid rows are skipped; malformed JSON/structure is a 400.
    """
    if raw is None or raw == "":
        return []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception as exc:  # noqa: BLE001
            raise ApiError(400, f"颜色微调参数无效：{exc}") from exc
    if not isinstance(raw, list):
        raise ApiError(400, "颜色微调参数格式不对")
    out: list[dict[str, Any]] = []
    for item in raw[:12]:
        if not isinstance(item, dict):
            continue
        rgb = item.get("rgb")
        if not isinstance(rgb, (list, tuple)) or len(rgb) != 3:
            continue
        try:
            r, g, b = [max(0.0, min(255.0, float(x))) / 255.0 for x in rgb]
            strength = float(item.get("strength", 1.0))
            tolerance = float(item.get("tolerance", 24.0))
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(strength) and math.isfinite(tolerance)):
            continue
        out.append(
            {
                "rgb": (r, g, b),
                "strength": max(0.0, min(1.0, strength)),
                "tolerance": max(2.0, min(80.0, tolerance)),
            }
        )
    return out


def _adj_cache_key(adjustments: list[dict[str, Any]] | None) -> tuple:
    return tuple(
        (
            round(float(a["rgb"][0]), 4),
            round(float(a["rgb"][1]), 4),
            round(float(a["rgb"][2]), 4),
            round(float(a["strength"]), 3),
            round(float(a["tolerance"]), 2),
        )
        for a in (adjustments or [])
    )


def sample_color(photo_id: str, u: float, v: float) -> tuple[int, int, int]:
    """Average a 5x5 window of the original photo at normalized coords (u, v)."""
    meta = _get_photo(photo_id)
    if not (math.isfinite(u) and math.isfinite(v)):
        raise ApiError(400, "坐标无效")
    u = min(1.0, max(0.0, u))
    v = min(1.0, max(0.0, v))
    im = load_image(meta["path"], max_size=1000)
    arr = np.asarray(im, dtype=np.float32) / 255.0
    h, w, _ = arr.shape
    x = min(max(int(round(u * (w - 1))), 0), w - 1)
    y = min(max(int(round(v * (h - 1))), 0), h - 1)
    x0, x1 = max(0, x - 2), min(w, x + 3)
    y0, y1 = max(0, y - 2), min(h, y + 3)
    patch = arr[y0:y1, x0:x1].reshape(-1, 3).mean(axis=0)
    rgb = [int(round(float(c) * 255.0)) for c in patch]
    return int(rgb[0]), int(rgb[1]), int(rgb[2])


def _get_photo(pid: str) -> dict[str, Any]:
    with _photos_lock:
        meta = _photos.get(pid)
    if meta is None:
        raise ApiError(404, "照片不存在（可能已重启应用）")
    return meta


def add_photo(filename: str, data: bytes) -> dict[str, Any]:
    name = urllib.parse.unquote(filename or "photo.jpg")
    ext = Path(name).suffix.lower()
    if ext not in IMAGE_EXTS:
        raise ApiError(400, f"不支持的文件类型 {ext or '(无后缀)'}；支持 JPG / PNG / WebP / BMP / TIFF")
    if not data:
        raise ApiError(400, "照片文件为空")
    pid = secrets.token_hex(8)
    dest = PHOTO_DIR / (pid + ext)
    dest.write_bytes(data)
    try:
        width, height = image_size(dest)
    except Exception as exc:  # noqa: BLE001
        dest.unlink(missing_ok=True)
        raise ApiError(400, f"读不出图片（格式可能不支持）：{exc}") from exc
    meta = {
        "id": pid,
        "name": Path(name).name,
        "path": str(dest),
        "width": width,
        "height": height,
    }
    with _photos_lock:
        _photos[pid] = meta
    _save_photos_meta()
    return meta


def _drop_preview_cache(photo_ids: set[str]) -> None:
    with _preview_lock:
        for key in [k for k in _preview_cache if k and k[0] in photo_ids]:
            _preview_cache.pop(key, None)


def delete_photos(ids: list[str]) -> list[str]:
    clean = list(dict.fromkeys(str(i) for i in ids if str(i)))
    if not clean:
        raise ApiError(400, "没有要删除的照片")
    deleted: list[str] = []
    for pid in clean:
        with _photos_lock:
            meta = _photos.get(pid)
        if meta is None:
            continue
        path = Path(meta["path"])
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            raise ApiError(500, f"删除照片文件失败：{exc}") from exc
        with _photos_lock:
            _photos.pop(pid, None)
        deleted.append(pid)
    if not deleted:
        raise ApiError(404, "照片不存在（可能已被删除）")
    _save_photos_meta()
    _drop_preview_cache(set(deleted))
    return deleted


def _render_photo(
    photo_id: str,
    lut_id: str | None,
    strength: float,
    size: int,
    quality: int,
    adjustments: list[dict[str, Any]] | None = None,
) -> bytes:
    adjustments = adjustments or []
    key = (
        photo_id,
        lut_id or "",
        round(float(strength), 3),
        int(size),
        int(quality),
        _adj_cache_key(adjustments),
    )
    with _preview_lock:
        data = _preview_cache.get(key)
        if data is not None:
            _preview_cache.move_to_end(key)
            return data

    meta = _get_photo(photo_id)
    size = max(32, min(int(size), 4096))
    quality = max(50, min(int(quality), 95))
    im = load_image(meta["path"], max_size=size)
    if lut_id:
        lut = get_lut(lut_id)
        arr = np.asarray(im, dtype=np.float32) / 255.0
        if adjustments:
            out = apply_selective(lut, arr, float(strength), adjustments)
        else:
            out = lut.apply(arr, float(strength))
        data = arr_to_jpeg_bytes(out, quality=quality)
    else:
        data = pil_to_jpeg_bytes(im, quality=quality)

    with _preview_lock:
        _preview_cache[key] = data
        _preview_cache.move_to_end(key)
        while len(_preview_cache) > _PREVIEW_CACHE_LIMIT:
            _preview_cache.popitem(last=False)
    return data


def apply_to_photos(
    photo_ids: list[str],
    lut_id: str,
    strength: float,
    adjustments: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    adjustments = adjustments or []
    lut = get_lut(lut_id)
    strength = min(1.0, max(0.0, float(strength)))
    lut_stem = _safe_stem(lut.title or Path(lut.path or "").stem or "lut", fallback="lut")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    results: list[dict[str, str]] = []

    for pid in photo_ids:
        meta = _get_photo(pid)
        im = load_image(meta["path"])
        arr = np.asarray(im, dtype=np.float32) / 255.0
        if adjustments:
            out = apply_selective(lut, arr, strength, adjustments)
        else:
            out = lut.apply(arr, strength)
        base = _safe_stem(Path(meta["name"]).stem, fallback=pid)
        stem = f"{base}__{lut_stem}__{int(round(strength * 100))}"
        dest = _unique_path(OUT_DIR, stem[:140], ".jpg")
        to_image(out).save(dest, "JPEG", quality=93, subsampling=0, optimize=True)
        results.append(
            {
                "photo_id": pid,
                "name": dest.name,
                "url": "/api/download/" + urllib.parse.quote(dest.name),
            }
        )

    zip_url = None
    if len(results) > 1:
        zname = f"LUT-export-{stamp}-{secrets.token_hex(2)}.zip"
        zpath = OUT_DIR / zname
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as zf:
            for res in results:
                zf.write(OUT_DIR / res["name"], arcname=res["name"])
        zip_url = "/api/download/" + urllib.parse.quote(zname)

    return {"results": results, "zip_url": zip_url}


# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "LUTApp/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        # Keep the console quiet; errors are still printed by the handlers.
        pass

    # -- low-level senders
    def _send(
        self,
        status: int,
        body: bytes = b"",
        ctype: str = "application/octet-stream",
        headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if headers:
            for k, v in headers.items():
                self.send_header(k, v)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _json(self, obj: Any, status: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8", {"Cache-Control": "no-store"})

    def _error(self, status: int, message: str) -> None:
        self._json({"error": message}, status)

    def _read_body(self, max_bytes: int) -> bytes:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise ApiError(400, "Content-Length 无效") from exc
        if length < 0:
            raise ApiError(400, "Content-Length 无效")
        if length > max_bytes:
            raise ApiError(413, "请求体太大")
        return self.rfile.read(length) if length else b""

    def _json_body(self) -> dict[str, Any]:
        raw = self._read_body(MAX_JSON_BYTES)
        try:
            obj = json.loads(raw.decode("utf-8") or "{}")
        except Exception as exc:  # noqa: BLE001
            raise ApiError(400, f"JSON 解析失败：{exc}") from exc
        if not isinstance(obj, dict):
            raise ApiError(400, "请求体应为 JSON 对象")
        return obj

    # -- GET
    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        def q(name: str, default: str = "") -> str:
            vals = qs.get(name)
            return vals[0] if vals else default

        try:
            if path in ("/", "/index.html"):
                if not INDEX_HTML.is_file():
                    raise ApiError(500, "缺少 index.html")
                return self._send(
                    200, INDEX_HTML.read_bytes(), "text/html; charset=utf-8", {"Cache-Control": "no-store"}
                )
            if path == "/favicon.ico":
                return self._send(204)
            if path == "/api/health":
                return self._json({"ok": True, "app": "lut-app"})
            if path == "/api/luts":
                entries, errors = scan_luts()
                return self._json({"luts": entries, "errors": errors})
            if path == "/api/photos":
                with _photos_lock:
                    photos = [_photo_public(m) for m in _photos.values()]
                return self._json({"photos": photos})
            if path == "/api/original":
                pid = q("photo")
                if not pid:
                    raise ApiError(400, "缺少 photo")
                size = int(float(q("size", "1000")))
                data = _render_photo(pid, None, 1.0, size, 88)
                return self._send(200, data, "image/jpeg", {"Cache-Control": "no-store"})
            if path in ("/api/preview", "/api/thumb"):
                pid = q("photo")
                lut_id = q("lut")
                if not pid:
                    raise ApiError(400, "缺少 photo")
                if not lut_id:
                    raise ApiError(400, "缺少 lut")
                strength = float(q("strength", "1"))
                if not math.isfinite(strength):
                    raise ApiError(400, "strength 无效")
                default_size = "1000" if path == "/api/preview" else "180"
                size = int(float(q("size", default_size)))
                quality = 86 if path == "/api/preview" else 82
                adjustments = _parse_adjustments(q("adj", "")) if path == "/api/preview" else []
                data = _render_photo(pid, lut_id, strength, size, quality, adjustments)
                return self._send(200, data, "image/jpeg", {"Cache-Control": "no-store"})
            if path.startswith("/api/download/"):
                name = urllib.parse.unquote(path[len("/api/download/") :])
                if (
                    not name
                    or "/" in name
                    or "\\" in name
                    or name in (".", "..")
                    or name.startswith(".")
                    or "\x00" in name
                ):
                    raise ApiError(400, "非法文件名")
                f = OUT_DIR / name
                if not f.is_file():
                    raise ApiError(404, "文件不存在或已清理")
                headers = {
                    "Content-Disposition": "attachment; filename*=UTF-8''" + urllib.parse.quote(name),
                    "Cache-Control": "no-store",
                }
                return self._send(200, f.read_bytes(), "application/octet-stream", headers)
            raise ApiError(404, "Not found")
        except ApiError as exc:
            return self._error(exc.status, exc.message)
        except (ValueError, TypeError) as exc:
            return self._error(400, f"参数错误：{exc}")
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            return self._error(500, f"服务器错误：{exc}")

    # -- POST
    def do_POST(self) -> None:  # noqa: N802
        path = urllib.parse.urlsplit(self.path).path
        try:
            if path == "/api/photos":
                data = self._read_body(MAX_PHOTO_BYTES)
                fname = urllib.parse.unquote(self.headers.get("X-Filename") or "photo.jpg")
                meta = add_photo(fname, data)
                return self._json({"photo": _photo_public(meta)})
            if path == "/api/luts":
                data = self._read_body(MAX_LUT_BYTES)
                fname = urllib.parse.unquote(self.headers.get("X-Filename") or "lut.cube")
                added, errors = add_luts_blob(fname, data)
                return self._json({"added": added, "errors": errors})
            if path == "/api/luts/rename":
                body = self._json_body()
                lid = str(body.get("id") or "")
                name = str(body.get("name") or "")
                if not lid:
                    raise ApiError(400, "缺少 LUT id")
                saved = rename_lut(lid, name)
                return self._json({"ok": True, "id": lid, "name": saved})
            if path == "/api/photos/delete":
                body = self._json_body()
                ids = body.get("ids")
                if ids is None and body.get("id") is not None:
                    ids = [body.get("id")]
                if not isinstance(ids, list) or not ids:
                    raise ApiError(400, "缺少要删除的照片")
                if len(ids) > 500:
                    raise ApiError(400, "一次最多删除 500 张照片")
                deleted = delete_photos([str(x) for x in ids])
                return self._json({"ok": True, "deleted": deleted})
            if path == "/api/luts/delete":
                body = self._json_body()
                ids = body.get("ids")
                if ids is None and body.get("id") is not None:
                    ids = [body.get("id")]
                if not isinstance(ids, list) or not ids:
                    raise ApiError(400, "缺少要删除的 LUT")
                if len(ids) > 500:
                    raise ApiError(400, "一次最多删除 500 个 LUT")
                deleted = delete_luts([str(x) for x in ids])
                return self._json({"ok": True, "deleted": deleted})
            if path == "/api/sample":
                body = self._json_body()
                pid = str(body.get("photo") or "")
                if not pid:
                    raise ApiError(400, "缺少 photo")
                try:
                    u = float(body.get("u"))
                    v = float(body.get("v"))
                except (TypeError, ValueError) as exc:
                    raise ApiError(400, "坐标无效") from exc
                rgb = sample_color(pid, u, v)
                return self._json(
                    {"rgb": list(rgb), "hex": "#%02x%02x%02x" % rgb}
                )
            if path == "/api/apply":
                body = self._json_body()
                ids = body.get("photos") or []
                if not isinstance(ids, list) or not ids:
                    raise ApiError(400, "至少选一张照片")
                lut_id = str(body.get("lut") or "")
                if not lut_id:
                    raise ApiError(400, "先选一个 LUT")
                strength = float(body.get("strength", 1.0))
                if not math.isfinite(strength):
                    raise ApiError(400, "strength 无效")
                adjustments = _parse_adjustments(body.get("adjustments") or [])
                seen: set[str] = set()
                clean: list[str] = []
                for pid in ids:
                    s = str(pid)
                    if s not in seen:
                        seen.add(s)
                        clean.append(s)
                if len(clean) > 200:
                    raise ApiError(400, "一次最多套用 200 张")
                result = apply_to_photos(clean, lut_id, strength, adjustments)
                return self._json(result)
            raise ApiError(404, "Not found")
        except ApiError as exc:
            return self._error(exc.status, exc.message)
        except (ValueError, TypeError) as exc:
            return self._error(400, f"参数错误：{exc}")
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            return self._error(500, f"服务器错误：{exc}")


def start_service(
    host: str = "127.0.0.1",
    port: int = 8765,
    tries: int = 20,
    open_browser: bool = True,
) -> tuple[ThreadingHTTPServer, int, str]:
    """Start the HTTP server in a daemon thread and return (httpd, port, url)."""
    ensure_dirs()
    _load_photos_meta()
    _load_lut_names()
    _seed_demo_luts()
    scan_luts()

    httpd: ThreadingHTTPServer | None = None
    actual_port = port
    for _ in range(tries):
        try:
            httpd = ThreadingHTTPServer((host, actual_port), Handler)
            break
        except OSError:
            actual_port += 1
    if httpd is None:
        raise RuntimeError(f"没有可用端口（{port}-{port + tries - 1} 都被占用）")
    httpd.daemon_threads = True
    url = f"http://{host}:{actual_port}/"
    threading.Thread(target=httpd.serve_forever, name="lut-http", daemon=True).start()
    print(f"LUT 套片已启动: {url}", flush=True)
    print(f"照片与输出目录: {DATA_DIR}", flush=True)
    print(f"LUT 目录: {LUT_DIR}", flush=True)
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    return httpd, actual_port, url


def main() -> None:
    parser = argparse.ArgumentParser(description="LUT 套片 — local photo LUT app")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    try:
        httpd, _port, _url = start_service(
            args.host, args.port, open_browser=not args.no_browser
        )
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)
    print("Ctrl+C 停止。")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        httpd.shutdown()
        httpd.server_close()


if __name__ == "__main__":
    main()
