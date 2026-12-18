"""Desktop lifecycle, independent of WebView2. Shared dispatcher outlives UI windows."""
from __future__ import annotations

import contextlib
import ctypes
from ctypes import wintypes
import hashlib
import importlib
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import subprocess
import sys
import threading
import time


def hide_child_consoles():
    """A windowed app has no console, so Windows gives every console program it starts (git, the agents' tools)
    a new window of its own. Start them without one, unless the caller asks for a window."""
    if sys.platform != "win32" or getattr(subprocess.Popen, "_hides_consoles", False): return

    class QuietPopen(subprocess.Popen):
        _hides_consoles = True

        def __init__(self, *args, **kwargs):
            flags = kwargs.get("creationflags", 0)
            if not flags & (subprocess.CREATE_NEW_CONSOLE | subprocess.DETACHED_PROCESS):
                kwargs["creationflags"] = flags | subprocess.CREATE_NO_WINDOW
            super().__init__(*args, **kwargs)

    subprocess.Popen = QuietPopen   # subprocess.run and check_output go through this name


def load_core(bus_dir):
    root = str(Path(bus_dir).resolve())
    if root not in sys.path: sys.path.insert(0, root)
    bus = importlib.import_module("bus")
    if Path(bus.ROOT).resolve() != Path(root):
        raise RuntimeError("a different bus core is already loaded in this process")
    return bus, importlib.import_module("dispatch")


def log_path(bus_dir, name):
    """<bus>/Logs/<name>, moving a pre-8.8 copy (and its rotated .1-.3 files) over from state once."""
    logs, state = Path(bus_dir) / "Logs", Path(bus_dir) / "state"
    logs.mkdir(parents=True, exist_ok=True)
    for old in [state / name, *state.glob(name + ".[0-9]")]:
        if old.exists() and not (logs / old.name).exists():
            with contextlib.suppress(OSError): os.replace(old, logs / old.name)
    return logs / name


def configure_logging(bus_dir, readonly=False):
    # Read-only previews never create files in the inspected bus.
    preview = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "LatchCrew" / "preview"
    if readonly: preview.mkdir(parents=True, exist_ok=True)
    path = preview / "desktop.log" if readonly else log_path(bus_dir, "desktop.log")
    logger = logging.getLogger("latchcrew.desktop")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = RotatingFileHandler(path, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
    sys.excepthook = lambda kind, value, tb: logger.critical("unhandled exception", exc_info=(kind, value, tb))
    threading.excepthook = lambda args: logger.error("thread exception", exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
    return logger


class SingleInstance:
    """Per-bus, per-mode Windows kernel mutex; process death releases ownership."""
    def __init__(self, bus_dir, readonly=False, setup=False):
        identity = str(Path(bus_dir).resolve()).casefold() + f"|readonly={readonly}|setup={setup}"
        token = hashlib.sha256(identity.encode()).hexdigest()[:20]
        self.name = "Local\\LatchCrewDesktop-" + token
        self.title = "LatchCrew" + (" Setup" if setup else "") + (" (Read-Only)" if readonly else "") + " · " + token[:6]
        self.handle = None

    def acquire(self):
        if sys.platform != "win32": raise RuntimeError("LatchCrew desktop requires Windows")
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
        kernel.CreateMutexW.restype = wintypes.HANDLE
        self.handle = kernel.CreateMutexW(None, False, self.name)
        if not self.handle: raise ctypes.WinError(ctypes.get_last_error())
        first = ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS
        if not first:
            user = ctypes.WinDLL("user32", use_last_error=True)
            user.FindWindowW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR)
            user.FindWindowW.restype = wintypes.HWND
            user.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
            user.SetForegroundWindow.argtypes = (wintypes.HWND,)
            # The first process may still be creating its WebView window.
            for _ in range(40):
                window = user.FindWindowW(None, self.title)
                if window:
                    user.ShowWindow(window, 9)
                    user.SetForegroundWindow(window)
                    break
                time.sleep(0.1)
        return first

    def close(self):
        if self.handle:
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
            kernel.CloseHandle(self.handle)
            self.handle = None


class DispatcherController:
    def __init__(self, bus_dir, readonly=False):
        self.bus_dir, self.readonly = Path(bus_dir).resolve(), readonly

    def status(self):
        bus, dispatch = load_core(self.bus_dir)
        raw = bus.rd(str(self.bus_dir / "state" / "dispatch.lock")).split()
        pid = int(raw[0]) if raw and raw[0].isdigit() else None
        return {"running": bool(dispatch.lock_pid(str(self.bus_dir / "state" / "dispatch.lock"))), "pid": pid,
                "paused": (self.bus_dir / "state" / "dispatch.paused").exists()}

    def command(self):
        executable = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, str(Path(__file__).with_name("app.py"))]
        return executable + ["--dispatcher", "--bus-dir", str(self.bus_dir)]

    def start(self):
        if self.readonly: return {"ok": False, "output": "Read-only preview mode."}
        bus, _ = load_core(self.bus_dir)
        # Serializes spawn + lock publication between multiple desktop callers.
        with bus.file_lock("desktop-dispatch-start"):
            if self.status()["running"]: return {"ok": True, "output": "Dispatcher is already running.", **self.status()}
            env = {k: v for k, v in os.environ.items() if k not in ("LATCHCREW_AGENT", "LATCHCREW_SESSION", "AGENTBUS_AGENT", "AGENTBUS_SESSION", "CLAUDECODE") and not k.startswith("CLAUDE_CODE_")}
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
            with log_path(self.bus_dir, "desktop-dispatch.log").open("a", encoding="utf-8") as output:
                process = subprocess.Popen(self.command(), cwd=self.bus_dir, env=env, stdin=subprocess.DEVNULL,
                    stdout=output, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            # Retain/reap the child handle while this UI is alive; the shared service
            # deliberately continues when this process exits.
            threading.Thread(target=process.wait, daemon=True).start()
            for _ in range(100):
                if process.poll() is not None:
                    # A concurrent TUI start can legitimately win the core lock.
                    state = self.status()
                    return {"ok": state["running"], "output": "Dispatcher launch exited; see desktop-dispatch.log.", **state}
                if self.status()["running"]: return {"ok": True, "output": "Dispatcher started in background.", **self.status()}
                time.sleep(0.05)
            return {"ok": False, "output": "Dispatcher is still starting; see desktop-dispatch.log.", **self.status()}

    def toggle_pause(self):
        if self.readonly: return {"ok": False, "output": "Read-only preview mode."}
        bus, _ = load_core(self.bus_dir)
        with bus.file_lock("desktop-dispatch-start"):
            path = self.bus_dir / "state" / "dispatch.paused"
            if path.exists(): path.unlink()
            else: bus.wr(str(path), "paused from LatchCrew Desktop\n")
            return {"ok": True, "output": "Dispatcher paused." if path.exists() else "Dispatcher resumed.", **self.status()}


def run_dispatcher(bus_dir):
    bus, dispatch = load_core(bus_dir)
    import json
    (Path(bus_dir) / "state" / "desktop-dispatch-runtime.json").write_text(
        json.dumps({"pid": os.getpid(), "runtime": str(getattr(sys, "_MEIPASS", ""))}), encoding="utf-8")
    # The frozen --windowed runtime may have None standard streams.
    with log_path(bus_dir, "desktop-dispatch.log").open("a", encoding="utf-8", buffering=1) as output:
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            dispatch.take_lock()
            try: dispatch.main()
            except KeyboardInterrupt: pass
            finally:
                for process, *_ in dispatch.RUNNING.values():
                    if process.poll() is None: dispatch.kill_tree(process)
                if dispatch.own_lock(): os.remove(dispatch.LOCK)
