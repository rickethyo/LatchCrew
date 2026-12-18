"""Installer-only release checks using the same verified updater as the app."""
import argparse
import configparser
import ctypes
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile

from app_version import VERSION
from core import updater


def write_result(path, status, **values):
    result = configparser.ConfigParser(interpolation=None)
    result["preflight"] = {"status": status, **{key: str(value).replace("\r", " ").replace("\n", " ") for key, value in values.items()}}
    path = Path(path)
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-16") as output:
        result.write(output)
    os.replace(temporary, path)


def check(current_version=VERSION, download=False):
    info = updater.check_for_update(current_version)
    if info is None: return {"status": "current"}
    if not info.sha256:
        raise updater.UpdateError("The latest release has no SHA-256 checksum. Download it from its release page instead.")
    result = {"status": "available", "version": info.version}
    if download:
        # This directory outlives Inno Setup's automatically removed {tmp}.
        directory = tempfile.mkdtemp(prefix="LatchCrew-update-")
        try:
            installer = updater.download_verified(info, directory)
        except Exception:
            import shutil
            shutil.rmtree(directory, ignore_errors=True)
            raise
        result.update(status="downloaded", installer=str(installer), sha256=info.sha256)
    return result


def wait_for_parent(pid, ready):
    if os.name != "nt" or pid <= 0:
        raise updater.UpdateError("Invalid installer process.")
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE only
    if not handle: raise ctypes.WinError(ctypes.get_last_error())
    try:
        ready()
        if kernel.WaitForSingleObject(handle, 90000) != 0:
            raise updater.UpdateError("The previous installer did not close. Run the downloaded installer again.")
    finally:
        kernel.CloseHandle(handle)


def handoff(installer, sha256, parent_pid, ready, wait=wait_for_parent, run=subprocess.Popen):
    path = Path(installer)
    if not path.is_file() or path.suffix.lower() != ".exe" or not re.fullmatch(r"[0-9a-fA-F]{64}", sha256):
        raise updater.UpdateError("Invalid downloaded installer.")
    def verify():
        if hashlib.sha256(path.read_bytes()).hexdigest() != sha256.lower():
            raise updater.UpdateError("The downloaded installer changed. Download it again.")
    verify()
    wait(parent_pid, ready)
    approval = path.with_suffix(".approved")
    if not approval.is_file() or approval.read_text(encoding="ascii") != "approved":
        raise updater.UpdateError("The previous installer did not approve the handoff.")
    verify()
    # Do not let the onefile helper's extraction runtime leak into the next
    # installer and its own temporary helper.
    environment = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    updater.install_update(path, confirmed=True, run=lambda command, **kwargs: run(command, env=environment, **kwargs))


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--installer-preflight", choices=("check", "download", "handoff"), required=True)
    parser.add_argument("--result", required=True)
    parser.add_argument("--current-version", default=VERSION)
    parser.add_argument("--installer", default="")
    parser.add_argument("--sha256", default="")
    parser.add_argument("--parent-pid", type=int, default=0)
    args = parser.parse_args(argv)
    try:
        if args.installer_preflight == "handoff":
            handoff(args.installer, args.sha256, args.parent_pid,
                    lambda: write_result(args.result, "ready"))
        else:
            updater.parse_version(args.current_version)
            result = check(args.current_version, download=args.installer_preflight == "download")
            write_result(args.result, **result)
        return 0
    except Exception as error:
        # During handoff Inno may already have removed its result directory.
        try: write_result(args.result, "error", message=str(error))
        except OSError: pass
        return 1
