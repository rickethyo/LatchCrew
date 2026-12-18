"""The programs LatchCrew needs: find them, install them with winget, and help with first sign-in.
Installs and sign-ins run in a visible window so the owner sees them and accepts any terms. LatchCrew never
handles a password or key."""
import os
import platform
from pathlib import Path
import shutil
import subprocess
import sys
import time

TOOLS = {   # key (program name) -> label, winget package id, command that starts a sign-in
    "claude": ("Claude Code", "Anthropic.ClaudeCode", ["claude"]),
    "codex": ("Codex CLI", "OpenAI.Codex", ["codex", "login"]),
    "agy": ("Antigravity CLI", "Google.AntigravityCLI", ["agy"]),
    "python": ("Python 3 (agents use it to send messages)", "Python.Python.3.12", None),
    "git": ("Git (Codex needs it)", "Git.Git", None),
    "gh": ("GitHub CLI (agents use it for pull requests)", "GitHub.cli", ["gh", "auth", "login"]),
    # Experimental agents: off until the owner sets them up.
    "copilot": ("GitHub Copilot CLI (experimental)", "GitHub.Copilot", ["copilot", "login"]),
    "grok": ("Grok Build CLI (experimental)", None, ["grok", "login"]),
}
EXPERIMENTAL = ("copilot", "grok")
# Programs not on winget: the publisher's own installer, run in a visible window.
INSTALLERS = {
    "grok": ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
             "irm https://x.ai/cli/unified/install.ps1 | iex"],
}
AGENT_TOOL = {"A": "claude", "S": "codex", "G": "agy", "P": "copilot", "X": "grok"}


_STORE_DIR = "\\microsoft\\windowsapps"   # where Windows keeps its "python" placeholder that only opens the Store
_jobs = {}   # key -> {"process": Popen} for an install started from setup
_sign_ins = {}   # key -> Popen of a sign-in window that is still open
_signed_in = {}   # key -> (time checked, True/False/None); None means LatchCrew can't tell
SIGN_IN_CACHE_SECONDS = 60


def _key(entry): return entry.strip().strip('"').rstrip("\\").casefold()


def _insert(entries):
    """Put new PATH entries ahead of the Store placeholder folder, the order a fresh terminal sees, so a newly
    installed Python wins over the placeholder. Entries already on PATH stay where they are."""
    current = [p for p in os.environ.get("PATH", "").split(";") if p]
    have = {_key(p) for p in current}
    added = []
    for entry in entries:
        if entry and _key(entry) not in have: have.add(_key(entry)); added.append(entry)
    if not added: return
    store = next((i for i, p in enumerate(current) if _key(p).endswith(_STORE_DIR)), len(current))
    os.environ["PATH"] = ";".join(current[:store] + added + current[store:])


def _registry_path():
    import winreg
    entries = []
    for hive, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, "Environment")):
        try:
            with winreg.OpenKey(hive, key) as handle: value = winreg.QueryValueEx(handle, "Path")[0]
        except OSError: continue
        entries += [e for e in winreg.ExpandEnvironmentStrings(value).split(";") if e.strip()]
    return entries


def _registered_pythons():
    """Folders of Pythons registered with Windows (PEP 514), newest first; found even when the installer
    did not add Python to PATH."""
    import winreg
    found = []
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try: root = winreg.OpenKey(hive, r"SOFTWARE\Python\PythonCore")
        except OSError: continue
        with root:
            index = 0
            while True:
                try: version = winreg.EnumKey(root, index)
                except OSError: break
                index += 1
                try:
                    with winreg.OpenKey(root, version + r"\InstallPath") as handle: folder = winreg.QueryValueEx(handle, "")[0]
                except OSError: continue
                parts = version.split("-")[0].split(".")
                if parts[0] == "3" and (Path(folder) / "python.exe").is_file():
                    found.append(((3, int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0), folder))
    return [folder for _, folder in sorted(found, key=lambda item: item[0], reverse=True)]


def refresh_path():
    """Add PATH entries written since this process started, so a fresh install is found without a restart."""
    if sys.platform != "win32": return
    _insert(_registry_path())
    if not shutil.which("gh"):
        gh = _github_cli_folder()
        if gh: _insert([str(gh)])
    if not installed("python"):
        for folder in _registered_pythons()[:1]: _insert([folder, str(Path(folder) / "Scripts")])


def _placeholder(found):
    if _STORE_DIR + "\\" not in str(found).casefold(): return False
    try: return Path(found).stat().st_size == 0
    except OSError: return True


def _github_cli_folder():
    root = os.environ.get("ProgramFiles")
    if sys.platform == "win32" and root:
        folder = Path(root) / "GitHub CLI"
        if (folder / "gh.exe").is_file():
            return folder
    return None


def executable(key):
    found = shutil.which(key)
    if found or sys.platform != "win32" or key.lower() not in ("codex", "codex.exe"):
        return found
    # WinGet can install the portable payload but fail to create its codex.exe
    # alias on a standard Windows account. Use the shipped executable directly.
    folders = [Path(p.strip('"')) for p in os.environ.get("PATH", "").split(";") if p]
    for variable in ("LOCALAPPDATA", "ProgramFiles"):
        root = os.environ.get(variable)
        if root:
            packages = Path(root) / "Microsoft" / "WinGet" / "Packages" if variable == "LOCALAPPDATA" else Path(root) / "WinGet" / "Packages"
            folders.extend(sorted(packages.glob("OpenAI.Codex_*")))
    arch = "aarch64" if platform.machine().lower() in ("arm64", "aarch64") else "x86_64"
    for folder in folders:
        candidate = folder / f"codex-{arch}-pc-windows-msvc.exe"
        if candidate.is_file(): return str(candidate.resolve())
    return None


def resolve_command(command):
    """Keep working commands; resolve a missing Codex alias for saved launches."""
    result = list(command)
    if result and isinstance(result[0], str) and result[0].lower() in ("codex", "codex.exe") and not shutil.which(result[0]):
        found = executable(result[0])
        if found: result[0] = found
    return result


def installed(key):
    found = executable(key)
    if not found: return False
    # Windows ships a "python" placeholder that only opens the Store.
    return not (key == "python" and _placeholder(found))


def _job_state(key):
    """'installing' while the install window is open; else None, after reporting how a finished one went."""
    job = _jobs.get(key)
    if not job: return None, None
    code = job["process"].poll()
    if code is None: return "installing", None
    _jobs.pop(key, None)
    refresh_path()
    label = TOOLS[key][0]
    if installed(key): return None, {"ok": True, "message": f"{label} is installed."}
    if code == 0:
        return None, {"ok": False, "message": f"{'The installer' if key in INSTALLERS else 'winget'} finished, but LatchCrew can't find {label}. Press Check again; "
                                               "if it still shows Not installed, close setup and open it again."}
    if code & 0xFFFFFFFF in (1602, 0x800704C7):
        return None, {"ok": False, "message": f"The {label} install was cancelled. Retry when you're ready."}
    if code & 0xFFFFFFFF in (5, 0x80070005, 0x800702E4):
        return None, {"ok": False, "message": f"Windows blocked the {label} install. Accept the administrator prompt or ask your administrator."}
    if key in INSTALLERS:
        return None, {"ok": False, "message": f"{label} did not install (installer exit code {code}). Press Install to try again and read the window."}
    return None, {"ok": False, "message": f"{label} did not install (winget error 0x{code & 0xFFFFFFFF:08X}). "
                                          "Press Install to try again; accept the terms and any Windows permission prompt."}


def _groups(found):
    """Python, Git and the GitHub CLI are required. Every agent is too until one is installed; after that the
    other agents are optional. Experimental agents are always optional."""
    agents = [key for key in dict.fromkeys(AGENT_TOOL.values()) if key not in EXPERIMENTAL]
    any_agent = any(found.get(key) for key in agents)
    return {key: "optional" if key in EXPERIMENTAL or key in agents and any_agent and not found.get(key) else "required"
            for key in TOOLS}


def _exits_zero(key, args):
    exe = executable(key)
    if not exe: return False
    try:
        return subprocess.run([exe, *args], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode == 0
    except (OSError, subprocess.SubprocessError): return None


def _any_env(*names): return any(os.environ.get(name, "").strip() for name in names)


def _windows_credential(target):
    """True when Windows Credential Manager lists an entry whose name contains target. Reads names only."""
    if sys.platform != "win32": return False
    try:
        listed = subprocess.run(["cmdkey", "/list"], capture_output=True, text=True, timeout=10,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError): return False
    return isinstance(listed, str) and target.casefold() in listed.casefold()


def _check_signed_in(key):
    """Whether a program is signed in, without opening a window or reading any secret: the program's own status
    command where it has one, else whether its saved sign-in or key exists. None when LatchCrew can't tell."""
    home = Path.home()
    if key == "codex": return _exits_zero(key, ["login", "status"])
    if key == "agy": return _exits_zero(key, ["login", "--status"])
    if key == "gh": return _exits_zero(key, ["auth", "status"])
    if key == "claude":
        folder = Path(os.environ["CLAUDE_CONFIG_DIR"]) if os.environ.get("CLAUDE_CONFIG_DIR") else home / ".claude"
        return (folder / ".credentials.json").is_file() or _any_env("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN")
    if key == "copilot":
        return _any_env("COPILOT_GITHUB_TOKEN", "GH_TOKEN", "GITHUB_TOKEN") or _windows_credential("copilot-cli") or None
    if key == "grok": return (home / ".grok" / "auth.json").is_file() or _any_env("XAI_API_KEY")
    return None


def signed_in(keys, force=False):
    """Sign-in state for programs, checked side by side and kept for a minute; force checks again now."""
    from concurrent.futures import ThreadPoolExecutor
    now = time.monotonic()
    due = [k for k in keys if force or k not in _signed_in or now - _signed_in[k][0] > SIGN_IN_CACHE_SECONDS]
    if due:
        with ThreadPoolExecutor(max_workers=len(due)) as pool:
            for key, value in zip(due, pool.map(_check_signed_in, due)): _signed_in[key] = (now, value)
    return {k: _signed_in[k][1] for k in keys}


def _signing_in(key):
    process = _sign_ins.get(key)
    if not process: return False
    if process.poll() is None: return True
    _sign_ins.pop(key, None); _signed_in.pop(key, None)   # window closed: check the sign-in again
    return False


def status(force=False):
    refresh_path()
    tools = []
    for key, (label, _, sign_in) in TOOLS.items():
        state, notice = _job_state(key)
        tools.append({"key": key, "label": label, "installed": installed(key), "installing": state == "installing",
                      "signingIn": _signing_in(key), "notice": notice, "canSignIn": bool(sign_in),
                      "experimental": key in EXPERIMENTAL})
    groups = _groups({t["key"]: t["installed"] for t in tools})
    states = signed_in([t["key"] for t in tools if t["installed"] and t["canSignIn"] and not t["signingIn"]], force)
    for tool in tools:
        tool["group"] = groups[tool["key"]]
        tool["signedIn"] = states.get(tool["key"])
    return tools


def _in_window(command):
    # cmd /k leaves the window open so the result can be read.
    return subprocess.Popen(["cmd", "/k", *command], cwd=str(Path.home()),
                            creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))


def _install_window(command):
    # winget in its own window so the owner reads and accepts any terms; the window closes when winget is done,
    # and setup reports the result from its exit code.
    return subprocess.Popen(command, cwd=str(Path.home()), creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))


def install(key):
    if key not in TOOLS: return {"ok": False, "message": "Unknown program."}
    refresh_path()
    if _job_state(key)[0] == "installing": return {"ok": True, "message": f"{TOOLS[key][0]} is still installing in its window."}
    if key in INSTALLERS:
        command, program = INSTALLERS[key], "the installer"
    elif not shutil.which("winget"):
        return {"ok": False, "message": "Windows Package Manager (winget) was not found. Install 'App Installer' from the Microsoft Store, then try again."}
    else:
        command, program = ["winget", "install", "--id", TOOLS[key][1], "--exact", "--source", "winget"], "winget"
    try: process = _install_window(command)
    except OSError as error: return {"ok": False, "message": f"Could not start {program}: {error}"}
    _jobs[key] = {"process": process}
    return {"ok": True, "message": f"Installing {TOOLS[key][0]} in a new window. Setup checks it when the window closes."}


def sign_in(key):
    if key not in TOOLS or not TOOLS[key][2]: return {"ok": False, "message": "Nothing to sign in to."}
    refresh_path()
    if not installed(key): return {"ok": False, "message": f"Install {TOOLS[key][0]} first."}
    if _signing_in(key): return {"ok": True, "message": f"{TOOLS[key][0]} sign-in is still open in its window."}
    _sign_ins[key] = _in_window(resolve_command(TOOLS[key][2]))
    return {"ok": True, "message": f"Sign in to {TOOLS[key][0]} in the new window, then close it. Setup checks the sign-in when the window closes."}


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
