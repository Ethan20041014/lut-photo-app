"""Smoke test: uploads sample.jpg, previews and applies a demo LUT, checks outputs.

Usage: python tools/smoke_test.py [base_url]
"""
from __future__ import annotations

import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765").rstrip("/")


def request(path, method="GET", body=None, headers=None):
    req = urllib.request.Request(BASE + path, data=body, method=method, headers=headers or {})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return resp.status, resp.headers.get("Content-Type", ""), resp.read()


def jget(path, method="GET", obj=None):
    body = None
    headers = {}
    if obj is not None:
        body = json.dumps(obj).encode("utf-8")
        headers["Content-Type"] = "application/json"
    status, ctype, data = request(path, method=method, body=body, headers=headers)
    return status, json.loads(data)


def main():
    status, ctype, raw = request("/api/health")
    print("health", status, raw.decode())
    assert status == 200

    status, luts = jget("/api/luts")
    names = [l["name"] for l in luts["luts"]]
    print("luts", len(names), names[:6], "errors", len(luts.get("errors", [])))
    if not luts["luts"]:
        raise SystemExit("no luts found (run tools/make_demo_luts.py first)")
    lut = luts["luts"][0]

    photo_bytes = (ROOT / "sample.jpg").read_bytes()
    status, _, data = request(
        "/api/photos",
        method="POST",
        body=photo_bytes,
        headers={"Content-Type": "image/jpeg", "X-Filename": urllib.parse.quote("sample.jpg")},
    )
    photo = json.loads(data)["photo"]
    print("photo", status, photo)

    status, ctype, raw = request(
        "/api/preview?photo=" + photo["id"] + "&lut=" + urllib.parse.quote(lut["id"]) +
        "&strength=0.8&size=600"
    )
    print("preview", status, ctype, len(raw), "jpeg" if raw[:2] == b"\xff\xd8" else "NOT-JPEG")
    assert raw[:2] == b"\xff\xd8"

    status, ctype, raw = request(
        "/api/thumb?photo=" + photo["id"] + "&lut=" + urllib.parse.quote(lut["id"]) + "&size=180"
    )
    print("thumb", status, ctype, len(raw))
    assert raw[:2] == b"\xff\xd8"

    # color picker + selective color strength
    status, sample = jget(
        "/api/sample", "POST", {"photo": photo["id"], "u": 0.093, "v": 0.815}
    )
    print("sample", status, sample)
    adj = [{"rgb": sample["rgb"], "strength": 0.0, "tolerance": 24}]
    status, ctype, raw = request(
        "/api/preview?photo=" + photo["id"] + "&lut=" + urllib.parse.quote(lut["id"]) +
        "&strength=0.8&size=600&adj=" + urllib.parse.quote(json.dumps(adj))
    )
    print("selective preview", status, ctype, len(raw))
    assert raw[:2] == b"\xff\xd8"

    status, apply = jget(
        "/api/apply",
        "POST",
        {"photos": [photo["id"]], "lut": lut["id"], "strength": 0.8, "adjustments": adj},
    )
    print("apply", status, apply["results"][0]["name"], "zip", apply.get("zip_url"))
    assert apply["results"]

    status, ctype, raw = request(apply["results"][0]["url"])
    print("download", status, ctype, len(raw), "jpeg" if raw[:2] == b"\xff\xd8" else "NOT-JPEG")
    assert raw[:2] == b"\xff\xd8"

    status, photos = jget("/api/photos")
    print("photos now", len(photos["photos"]))
    print("SMOKE OK")


if __name__ == "__main__":
    main()
