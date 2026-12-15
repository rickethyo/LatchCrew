"""The programs LatchCrew needs: find them, install them with winget, and help with first sign-in.
Installs and sign-ins run in a visible window so the owner sees them and accepts any terms. LatchCrew never
handles a password or key."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

TOOLS = {   # key (program name) -> label, winget package id, command that starts a sign-in
    "claude": ("Claude Code", "Anthropic.ClaudeCode", ["claude"]),
    "codex": ("Codex CLI", "OpenAI.Codex", ["codex", "login"]),
    "agy": ("Antigravity CLI", "Google.AntigravityCLI", ["agy"]),
    "python": ("Python 3 (agents use it to send messages)", "Python.Python.3.12", None),
    "git": ("Git (Codex needs it)", "Git.Git", None),
}
AGENT_TOOL = {"A": "claude", "S": "codex", "G": "agy"}


def refresh_path():
    """Add PATH entries written since this process started, so a fresh install is found without a restart."""
    if sys.platform != "win32": return
    import winreg
    current = os.environ.get("PATH", "")
    have = {p.rstrip("\\").casefold() for p in current.split(";") if p}
    added = []
    for hive, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, "Environment")):
        try:
            with winreg.OpenKey(hive, key) as handle: value = winreg.QueryValueEx(handle, "Path")[0]
        except OSError: continue
        for entry in os.path.expandvars(value).split(";"):
            if entry and entry.rstrip("\\").casefold() not in have:
                have.add(entry.rstrip("\\").casefold()); added.append(entry)
    if added: os.environ["PATH"] = ";".join([current.rstrip(";"), *added])


def installed(key):
    found = shutil.which(key)
    if not found: return False
    # Windows ships a "python" placeholder that only opens the Store.
    return not (key == "python" and "\\windowsapps\\" in found.casefold() and Path(found).stat().st_size == 0)


def status():
    refresh_path()
    return [{"key": key, "label": label, "installed": installed(key), "canSignIn": bool(sign_in)}
            for key, (label, _, sign_in) in TOOLS.items()]


def _in_window(command):
    # cmd /k leaves the window open so the result can be read.
    subprocess.Popen(["cmd", "/k", *command], cwd=str(Path.home()),
                     creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))


def install(key):
    if key not in TOOLS: return {"ok": False, "message": "Unknown program."}
    refresh_path()
    if not shutil.which("winget"):
        return {"ok": False, "message": "Windows Package Manager (winget) was not found. Install 'App Installer' from the Microsoft Store, then try again."}
    _in_window(["winget", "install", "--id", TOOLS[key][1], "--exact", "--source", "winget"])
    return {"ok": True, "message": f"Installing {TOOLS[key][0]} in a new window. Press Check again when it finishes."}


def sign_in(key):
    if key not in TOOLS or not TOOLS[key][2]: return {"ok": False, "message": "Nothing to sign in to."}
    refresh_path()
    if not installed(key): return {"ok": False, "message": f"Install {TOOLS[key][0]} first."}
    _in_window(TOOLS[key][2])
    return {"ok": True, "message": f"Sign in to {TOOLS[key][0]} in the new window, then close it."}


def in_git_repo(folder):
    path = Path(folder)
    return any((p / ".git").exists() for p in (path, *path.parents))


def prepare_folder(folder, git_repo=False):
    """Create an agent's working folder and, when asked, make it a Git repository. Existing files stay."""
    path = Path(str(folder).strip())
    if not path.is_absolute(): return {"ok": False, "message": "Type a full folder path, such as C:\\Projects\\app."}
    try: path.mkdir(parents=True, exist_ok=True)
    except OSError as error: return {"ok": False, "message": f"Could not create the folder: {error}"}
    if git_repo and not in_git_repo(path):
        refresh_path()
        if not shutil.which("git"): return {"ok": False, "message": "The folder exists, but Git is not installed. Install Git above, then try again."}
        result = subprocess.run(["git", "init", "-q", str(path)], capture_output=True, text=True, timeout=30,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode: return {"ok": False, "message": "Git could not set up the folder: " + result.stderr.strip()[:200]}
        return {"ok": True, "path": str(path), "message": "Folder ready as a Git repository."}
    return {"ok": True, "path": str(path), "message": "Folder ready."}
