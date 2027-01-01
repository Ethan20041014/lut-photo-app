#!/usr/bin/env python3
"""LUT 套片 desktop launcher.

The normal mode opens a small control window and starts the local web server.
`--headless` runs only the server (useful for testing / automation).
"""
from __future__ import annotations

import os
import sys
import threading
import webbrowser
from typing import Any

# PyInstaller --windowed sets std streams to None. stdout/stderr prints in
# server.py must not crash on that.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

import server  # noqa: E402


APP_TITLE = "LUT 套片"


def _launch_port() -> int:
    try:
        return int(os.environ.get("LUT_APP_PORT") or "8765")
    except ValueError:
        return 8765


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


def check_tk() -> int:
    import tkinter as tk

    root = tk.Tk()
    root.withdraw()
    root.update_idletasks()
    root.destroy()
    return 0


def run_gui() -> int:
    import tkinter as tk
    from tkinter import messagebox

    root = tk.Tk()
    root.title(APP_TITLE)
    root.geometry("480x330")
    root.resizable(False, False)
    try:
        icon_path = server.RESOURCE_DIR / "assets" / "icon.ico"
        if icon_path.is_file():
            root.iconbitmap(str(icon_path))
    except Exception:
        pass

    state: dict[str, Any] = {"httpd": None, "url": ""}

    title = tk.Label(root, text=APP_TITLE, font=("Microsoft YaHei UI", 20, "bold"))
    title.pack(pady=(22, 2))
    subtitle = tk.Label(root, text="本地照片 LUT 工具", fg="#666666")
    subtitle.pack()

    status = tk.Label(root, text="正在启动…", fg="#8a6d3b")
    status.pack(pady=(18, 4))

    url_var = tk.StringVar(value="")
    url_label = tk.Label(root, textvariable=url_var, fg="#333333")
    url_label.pack()

    data_var = tk.StringVar(value="")
    data_label = tk.Label(
        root,
        textvariable=data_var,
        fg="#777777",
        font=("Microsoft YaHei UI", 8),
        wraplength=430,
        justify="left",
    )
    data_label.pack(pady=(10, 0))

    def open_browser() -> None:
        if state["url"]:
            webbrowser.open(state["url"])

    def open_data() -> None:
        try:
            os.startfile(str(server.APP_DIR))  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"打不开数据文件夹：\n{exc}", parent=root)

    def quit_app() -> None:
        httpd = state["httpd"]
        if httpd is not None:
            try:
                httpd.shutdown()
                httpd.server_close()
            except Exception:
                pass
        root.destroy()

    buttons = tk.Frame(root)
    buttons.pack(pady=(20, 0))
    tk.Button(buttons, text="打开界面", width=12, command=open_browser).pack(side="left", padx=5)
    tk.Button(buttons, text="打开数据文件夹", width=14, command=open_data).pack(side="left", padx=5)
    tk.Button(buttons, text="退出", width=8, command=quit_app).pack(side="left", padx=5)

    def start() -> None:
        try:
            httpd, _port, url = server.start_service(port=_launch_port(), open_browser=False)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"启动失败：\n{exc}", parent=root)
            root.destroy()
            return
        state["httpd"] = httpd
        state["url"] = url
        status.config(text="服务运行中", fg="#2e7d32")
        url_var.set(f"界面：{url}")
        data_var.set(f"数据目录：{server.APP_DIR}")
        root.after(200, open_browser)

    root.protocol("WM_DELETE_WINDOW", quit_app)
    root.after(50, start)
    root.mainloop()
    return 0


def main() -> int:
    args = set(sys.argv[1:])
    if "--headless" in args:
        return run_headless()
    if "--check" in args:
        return check_tk()
    return run_gui()


if __name__ == "__main__":
    raise SystemExit(main())
