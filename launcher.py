#!/usr/bin/env python3
"""LUT 套片 desktop launcher.

Normal mode opens the editor in a native WebView2 window (pywebview).
`--headless` runs only the local server (testing / automation).
`--check` verifies the WebView backend can be imported.
`--smoke` opens the window, checks that the UI loaded, and exits.
"""
from __future__ import annotations

import os
import sys
import threading
from typing import Any

# PyInstaller --windowed sets std streams to None. stdout/stderr prints in
# server.py must not crash on that.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

import server  # noqa: E402


APP_TITLE = "LUT 套片"
WINDOW_WIDTH = 1440
WINDOW_HEIGHT = 900
MIN_WINDOW_SIZE = (1000, 680)


def _launch_port() -> int:
    try:
        return int(os.environ.get("LUT_APP_PORT") or "8765")
    except ValueError:
        return 8765


def _show_error(message: str) -> None:
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, message, APP_TITLE, 0x10)
            return
        except Exception:
            pass
    print(f"{APP_TITLE}: {message}", file=sys.stderr)


def run_headless() -> int:
    httpd, _port, _url = server.start_service(port=_launch_port(), open_browser=False)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.shutdown()
        httpd.server_close()
    return 0


def check_webview() -> int:
    try:
        import webview  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        print(f"pywebview unavailable: {exc}", file=sys.stderr)
        return 1
    return 0


def _shutdown(httpd: Any) -> None:
    try:
        httpd.shutdown()
        httpd.server_close()
    except Exception:
        pass


def run_gui(smoke: bool = False) -> int:
    httpd = None
    smoke_result: dict[str, Any] = {"ok": False, "error": ""}
    try:
        httpd, _port, url = server.start_service(port=_launch_port(), open_browser=False)

        try:
            import webview
        except Exception as exc:  # noqa: BLE001
            _show_error(
                "缺少 pywebview，无法创建应用窗口。\n\n"
                "请先运行：pip install -r requirements.txt\n"
                f"（{exc}）"
            )
            return 1

        storage_dir = server.APP_DIR / "webview"
        storage_dir.mkdir(parents=True, exist_ok=True)

        icon_path = server.RESOURCE_DIR / "assets" / "icon.ico"
        window = webview.create_window(
            APP_TITLE,
            url,
            width=WINDOW_WIDTH,
            height=WINDOW_HEIGHT,
            min_size=MIN_WINDOW_SIZE,
            resizable=True,
            background_color="#0f1115",
            text_select=True,
            hidden=smoke,
        )

        if smoke:
            done = threading.Event()

            def on_loaded(window: Any) -> None:
                try:
                    title = window.evaluate_js("document.title")
                    has_photo_list = window.evaluate_js("!!document.getElementById('photoList')")
                    has_lut_list = window.evaluate_js("!!document.getElementById('lutList')")
                    smoke_result["title"] = title
                    smoke_result["ok"] = bool(
                        title == APP_TITLE and has_photo_list and has_lut_list
                    )
                except Exception as exc:  # noqa: BLE001
                    smoke_result["error"] = str(exc)
                finally:
                    done.set()
                    try:
                        window.destroy()
                    except Exception:
                        pass

            window.events.loaded += on_loaded

            def timeout() -> None:
                if not done.wait(20):
                    smoke_result["error"] = smoke_result["error"] or "UI load timed out"
                    try:
                        window.destroy()
                    except Exception:
                        pass

            threading.Thread(target=timeout, daemon=True).start()

        webview.start(
            gui="edgechromium",
            private_mode=False,
            storage_path=str(storage_dir),
            icon=str(icon_path) if icon_path.is_file() else None,
        )
        if smoke:
            print(f"smoke: {smoke_result}", file=sys.stderr)
        return 0 if (not smoke or smoke_result["ok"]) else 1
    except Exception as exc:  # noqa: BLE001
        _show_error(
            "启动应用窗口失败。\n\n"
            "如果系统没有 Microsoft Edge WebView2 Runtime，请先安装：\n"
            "https://developer.microsoft.com/microsoft-edge/webview2/\n\n"
            f"错误：{exc}"
        )
        if smoke:
            smoke_result["error"] = smoke_result["error"] or str(exc)
        return 1
    finally:
        if httpd is not None:
            _shutdown(httpd)


def main() -> int:
    args = set(sys.argv[1:])
    if "--headless" in args:
        return run_headless()
    if "--check" in args:
        return check_webview()
    if "--smoke" in args:
        return run_gui(smoke=True)
    return run_gui()


if __name__ == "__main__":
    raise SystemExit(main())
