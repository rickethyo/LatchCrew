#!/usr/bin/env python3
"""LatchCrew Desktop (.exe) — native Windows application.

Uses Windows 11's native Edge WebView2 (via pywebview) backed directly by the bus's
Python core (bus.py, dispatch.py, doctor.py, limits.py, busui_actions.py).
"""
from __future__ import annotations

import argparse
import ctypes
import os
import sys
import json
import threading
import time
import uuid

STARTED = time.perf_counter()
from pathlib import Path

# The installer extracts the onefile build to a temporary directory. Its
# preflight must run without opening a window or initializing any bus/app data.
if __name__ == "__main__" and "--installer-preflight" in sys.argv:
    from installer_preflight import main as preflight_main
    raise SystemExit(preflight_main(sys.argv[1:]))

import agent_tools
from bridge import BusBridge, resolve_bus_dir
from lifecycle import SingleInstance, configure_logging, hide_child_consoles, run_dispatcher


def resource_root() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


def apply_windows_dark_titlebar(window_title: str) -> None:
    """Apply Windows 11 immersive dark mode title bar so the chrome matches the obsidian theme."""
    if sys.platform != "win32":
        return
    try:
        user32 = ctypes.windll.user32
        dwmapi = ctypes.windll.dwmapi
        hwnd = user32.FindWindowW(None, window_title)
        if not hwnd:
            return
        value = ctypes.c_int(1)
        # DWMWA_USE_IMMERSIVE_DARK_MODE (20 on Win11 / Win10 2004+, 19 on older Win10)
        for attr in (20, 19):
            dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value), ctypes.sizeof(value))
        # DWMWA_CAPTION_COLOR (35 on Win11) -> #0B1020 (COLORREF = 0x00BBGGRR)
        caption_color = ctypes.c_int(0x0020100B)
        dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption_color), ctypes.sizeof(caption_color))
    except Exception:
        pass


def flash_windows_taskbar(window_title: str) -> None:
    """Flash the taskbar button until the window is focused, so a new update is noticed in the background."""
    if sys.platform != "win32":
        return
    try:
        from ctypes import wintypes

        class FLASHWINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND), ("dwFlags", wintypes.DWORD),
                        ("uCount", wintypes.UINT), ("dwTimeout", wintypes.DWORD)]

        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, window_title)
        if not hwnd or user32.GetForegroundWindow() == hwnd:
            return
        info = FLASHWINFO(ctypes.sizeof(FLASHWINFO), hwnd, 0x2 | 0xC, 0, 0)   # FLASHW_TRAY | FLASHW_TIMERNOFG
        user32.FlashWindowEx(ctypes.byref(info))
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LatchCrew Desktop")
    parser.add_argument("--bus-dir", help="Path to the bus folder")
    parser.add_argument("--readonly", action="store_true", help="Open in read-only inspection mode")
    parser.add_argument("--debug", action="store_true", help="Enable WebView2 developer tools")
    parser.add_argument("--dispatcher", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--startup-report", help=argparse.SUPPRESS)
    parser.add_argument("--smoke-launch", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--lifecycle-probe", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--initialize-bus", action="store_true", help="Initialize an empty bus folder for setup")
    parser.add_argument("--owner-name", help=argparse.SUPPRESS)
    parser.add_argument("--setup", action="store_true", help="Configure agents before using a fresh installation")
    args = parser.parse_args(argv)
    hide_child_consoles()
    agent_tools.refresh_path()   # agents installed after this process's parent started
    if args.setup and args.readonly: parser.error("setup cannot be read-only")
    if args.smoke_launch: args.readonly = True

    if args.initialize_bus:
        if not args.bus_dir: parser.error("--initialize-bus requires --bus-dir")
        from install_v8 import initialize_bus
        try: initialize_bus(args.bus_dir, resource_root() / "core", args.owner_name)
        except (OSError, ValueError) as error:
            # The installer waits on this process, so fail with a code, never a dialog.
            if sys.stderr: print(error, file=sys.stderr)
            return 2
        return 0
    os.environ["LATCHCREW_RUN_ID"] = uuid.uuid4().hex
    if getattr(sys, "frozen", False):
        os.environ["LATCHCREW_APP_DIR"] = str(Path(sys.executable).resolve().parent)
    bus_dir = resolve_bus_dir(args.bus_dir)
    logger = configure_logging(bus_dir, readonly=args.readonly)
    if args.lifecycle_probe:
        if not args.startup_report: parser.error("--lifecycle-probe needs --startup-report")
        from lifecycle import DispatcherController
        state = DispatcherController(bus_dir).start()
        Path(args.startup_report).write_text(json.dumps({**state, "parent_runtime": str(getattr(sys, "_MEIPASS", ""))}), encoding="utf-8")
        return 0 if state["ok"] else 1
    if args.dispatcher:
        if args.readonly: parser.error("--dispatcher cannot be read-only")
        run_dispatcher(bus_dir)
        return 0
    instance = SingleInstance(bus_dir, args.readonly, setup=args.setup)
    try:
        if not instance.acquire(): return 0
        return run_window(args, bus_dir, instance, logger)
    except Exception:
        logger.exception("desktop startup failed")
        raise
    finally:
        instance.close()


def start_services(bridge, bus_dir, logger):
    """Opening the console starts the dispatcher, then checks health, so the check sees it running."""
    if (Path(bus_dir) / "agents.json").is_file():   # nothing to dispatch before agents are set up
        result = bridge.launch_dispatcher()
        if not result.get("ok"): logger.warning("dispatcher not started: %s", result.get("output"))
    if hasattr(bridge, "ensure_local_mods_baseline"):
        bridge.ensure_local_mods_baseline()
    bridge.start_doctor()
    if hasattr(bridge, "start_doctor_schedule"):
        bridge.start_doctor_schedule()
    bridge.check_updates()
    if hasattr(bridge, "start_update_schedule"):
        bridge.start_update_schedule()   # then once an hour while the console stays open
    if hasattr(bridge, "start_usage"):
        bridge.start_usage()


def run_window(args, bus_dir, instance, logger):
    import webview
    if args.setup:
        from setup_bridge import SetupBridge
        bridge = SetupBridge(bus_dir)
        bridge.check_updates()   # an old installer must not lead a new user through an old setup
    else:
        bridge = BusBridge(bus_dir, readonly=args.readonly)
        if args.readonly: bridge.start_doctor()
        else: threading.Thread(target=start_services, args=(bridge, bus_dir, logger), daemon=True).start()

    ui_index = resource_root() / "ui" / ("setup.html" if args.setup else "index.html")
    icon_path = resource_root() / "assets" / "latchcrew.ico"
    title = instance.title

    win = webview.create_window(
        title=title,
        url=ui_index.as_uri(),
        js_api=bridge,
        width=1480,
        height=920,
        min_size=(1020, 680),
        background_color="#0A0D16",
        text_select=True,
    )

    bridge._window = win
    if hasattr(bridge, "_on_update_found"):
        bridge._on_update_found = lambda _version: flash_windows_taskbar(title)

    def _on_shown():
        logger.info("window shown: %s", title)
        apply_windows_dark_titlebar(title)

    win.events.shown += _on_shown

    def _on_loaded():
        if args.startup_report:
            Path(args.startup_report).write_text(json.dumps({"loaded_seconds": time.perf_counter() - STARTED, "loaded_clock": time.perf_counter(), "pid": os.getpid()}), encoding="utf-8")
        if args.smoke_launch:
            threading.Timer(0.2, win.destroy).start()

    win.events.loaded += _on_loaded

    start_kwargs = {"gui": "edgechromium", "debug": args.debug}
    if icon_path.is_file():
        start_kwargs["icon"] = str(icon_path)
    try:
        webview.start(**start_kwargs)
    finally:
        if hasattr(bridge, "stop_doctor_schedule"):
            bridge.stop_doctor_schedule()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
