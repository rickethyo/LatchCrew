"""Setup assistant: one agent program the owner picks answers questions about finishing setup.

It always runs look-only. It can read files and run a short list of checking commands (where, --version,
winget list, gh auth status ...), but it cannot install, edit or delete anything. It answers in text; a fix
reaches the PC only when the owner presses one of setup's own buttons that the answer offers, or runs a
command they copied. Runs happen in a scratch folder that is not a Git repository, so every program is started
with whatever flag lets it work outside one. Nothing here starts the dispatcher or posts on the bus."""
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

import agent_tools
from app_version import VERSION

TIMEOUT_SECONDS = 300
MAX_ANSWER = 20000
MAX_HISTORY = 6
CONTEXT_FILE = "SETUP-HELP.md"
PROMPT = ("You are helping someone finish LatchCrew Setup on their Windows PC. Read the file SETUP-HELP.md in "
          "your current working folder; it holds the rules, what setup sees on this PC, and the question to answer.")

# Commands the assistant may run without asking: each only reports, none changes anything.
CHECKS = ("where", "winget list", "winget --version", "winget --info", "python --version", "py --list", "py -0p",
          "git --version", "gh --version", "gh auth status", "claude --version", "codex --version",
          "codex login status", "agy --version", "copilot --version", "grok --version", "node --version",
          "ver", "systeminfo")
POWERSHELL_CHECKS = ("Get-Command", "Test-Path", "Get-ItemProperty",
                     "$PSVersionTable", "$env:Path", "[Environment]::GetEnvironmentVariable")


def _claude(prompt, out_file):
    rules = ["Read", "Glob", "Grep"]
    rules += [f"Bash({c}:*)" for c in CHECKS] + [f"PowerShell({c}:*)" for c in CHECKS + POWERSHELL_CHECKS]
    # dontAsk: anything not listed is refused instead of waiting for an approval nobody can give.
    return ["claude", "-p", prompt, "--permission-mode", "dontAsk", "--output-format", "text", "--allowedTools", *rules]


def _codex(prompt, out_file):
    # A read-only sandbox may still run commands that only look. --skip-git-repo-check lifts the Git-folder rule.
    return ["codex", "exec", "--sandbox", "read-only", "--skip-git-repo-check", "--output-last-message", str(out_file),
            prompt]


def _agy(prompt, out_file):
    words = "|".join(re.escape(c) for c in CHECKS)
    rule = rf"command(regex:(?:{words})(?: [^&|;<>`$\r\n]*)?)"
    return ["agy", "-p", prompt, "--mode", "plan", "--settings", json.dumps({"permissions": {"allow": [rule]}})]


def _copilot(prompt, out_file):   # experimental: refuses unapproved shell commands when headless
    return ["copilot", "-p", prompt, "--no-ask-user", "--deny-tool=write", "-s"]


def _grok(prompt, out_file):      # experimental: dontAsk runs only read-only tools
    return ["grok", "-p", prompt, "--permission-mode", "dontAsk", "--output-format", "plain", "--no-auto-update"]


# program key (as in agent_tools.TOOLS) -> how to start it look-only. A key that agent_tools does not know yet
# is simply not offered.
PROVIDERS = {"claude": _claude, "codex": _codex, "agy": _agy, "copilot": _copilot, "grok": _grok}
EXPERIMENTAL = ("copilot", "grok")
SIGN_IN_WORDS = ("not logged in", "please log in", "login required", "run `codex login`", "not authenticated",
                 "unauthorized", "authentication", "invalid api key", "sign in", "/login")
ACTION_RE = re.compile(r"^\s*ACTION:\s*(install|sign-in|check)\s*([\w.-]*)\s*$", re.I | re.M)
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


def choices():
    """Every agent program setup knows, with whether it can help now."""
    agent_tools.refresh_path()
    rows = []
    for key, build in PROVIDERS.items():
        if key not in agent_tools.TOOLS: continue
        ready = agent_tools.installed(key)
        rows.append({"key": key, "label": agent_tools.TOOLS[key][0], "ready": ready,
                     "experimental": key in EXPERIMENTAL,
                     "note": "" if ready else f"Install {agent_tools.TOOLS[key][0]} first."})
    return rows


def command_for(key, prompt, out_file):
    if key not in PROVIDERS: raise ValueError("That program can't help with setup.")
    return agent_tools.resolve_command(PROVIDERS[key](prompt, out_file))


# ---- what the assistant sees ----
def _quick(cmd, timeout=8):
    exe = agent_tools.executable(cmd[0])
    if not exe: return "not found"
    try:
        result = subprocess.run([exe, *cmd[1:]], capture_output=True, text=True, timeout=timeout,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return ((result.stdout or "") + (result.stderr or "")).strip()[:600] or f"exit code {result.returncode}"
    except (OSError, subprocess.SubprocessError) as error:
        return f"could not run: {error}"


def _winget_log_tail(lines=60):
    """The end of the newest winget log: the usual place a failed install says why."""
    root = os.environ.get("LOCALAPPDATA")
    if not root: return ""
    folder = Path(root) / "Packages" / "Microsoft.DesktopAppInstaller_8wekyb3d8bbwe" / "LocalState" / "DiagOutputDir"
    try:
        newest = max(folder.glob("*.log"), key=lambda p: p.stat().st_mtime)
        return "\n".join(newest.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except (OSError, ValueError):
        return ""


def gather():
    """Facts about this PC that setup can collect without changing anything. No keys or tokens."""
    agent_tools.refresh_path()
    tools = []
    for key, (label, package, _) in agent_tools.TOOLS.items():
        found = agent_tools.executable(key)
        tools.append(f"- {key} ({label}; winget id {package or 'none'}): "
                     + (f"found at {found}" if agent_tools.installed(key) else
                        f"Windows Store placeholder at {found}" if found else "not found"))
    versions = {"winget --version": _quick(["winget", "--version"]), "python --version": _quick(["python", "--version"]),
                "git --version": _quick(["git", "--version"]), "gh auth status": _quick(["gh", "auth", "status"])}
    path = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    return {"os": platform.platform(), "latchcrew": VERSION, "tools": tools, "versions": versions,
            "path": path[:60], "wingetLog": _winget_log_tail()}


def _clip(value, limit):
    text = str(value or "")
    return text if len(text) <= limit else text[:limit] + " ..."


def context_text(question, facts, screen=None, history=()):
    screen = screen if isinstance(screen, dict) else {}
    keys = ", ".join(k for k in agent_tools.TOOLS)
    parts = [
        "# LatchCrew Setup help",
        "",
        "## Rules",
        "- You are a helper inside LatchCrew Setup. LatchCrew coordinates headless CLI agents (Claude Code, Codex, "
        "Antigravity and others) through a shared message folder. Setup installs programs with winget in a visible "
        "window, signs agents in, and saves agents.json.",
        "- You are running look-only. You may read files and run checking commands, but do not try to install, "
        "change or delete anything; such attempts are refused. Never post on the LatchCrew bus.",
        "- Answer plainly for a non-expert in under 250 words: what is wrong, then numbered steps to fix it.",
        "- Put any command the person should run in its own code block so they can copy it. Prefer setup's buttons.",
        f"- To offer one of setup's own buttons, add a line by itself: `ACTION: install <key>`, `ACTION: sign-in <key>` "
        f"or `ACTION: check`. Keys: {keys}. The person decides whether to press it.",
        "- Never ask for or repeat a password, token or API key.",
        "",
        "## This PC",
        f"- Windows: {facts.get('os')}",
        f"- LatchCrew version: {facts.get('latchcrew')}",
        "",
        "### Programs setup looks for",
        *facts.get("tools", []),
        "",
        "### Quick checks",
        *[f"- `{k}`: {_clip(v, 600)}" for k, v in facts.get("versions", {}).items()],
        "",
        "### PATH (in order)",
        *[f"- {p}" for p in facts.get("path", [])],
    ]
    if facts.get("wingetLog"):
        parts += ["", "### End of the newest winget log", "```", _clip(facts["wingetLog"], 6000), "```"]
    if screen:
        parts += ["", "## What the setup window shows now"]
        for key, value in screen.items():
            if isinstance(value, str) and value.strip():
                parts += [f"### {_clip(key, 60)}", _clip(value.strip(), 2500)]
    turns = [t for t in history if isinstance(t, dict)][-MAX_HISTORY:]
    if turns:
        parts += ["", "## Earlier in this conversation"]
        for turn in turns:
            parts += [f"**Person:** {_clip(turn.get('question'), 1500)}", f"**You:** {_clip(turn.get('answer'), 3000)}", ""]
    parts += ["", "## Question", _clip(question, 4000), ""]
    return "\n".join(parts)


def parse_answer(text, key=""):
    """(answer without ACTION lines, [actions setup can offer as buttons])."""
    actions, seen = [], set()
    for verb, target in ACTION_RE.findall(text or ""):
        verb, target = verb.lower(), target.lower()
        if verb != "check" and target not in agent_tools.TOOLS: continue
        if verb == "sign-in" and not agent_tools.TOOLS[target][2]: continue
        item = (verb, "" if verb == "check" else target)
        if item in seen: continue
        seen.add(item)
        label = ("Check programs again" if verb == "check" else
                 f"{'Install' if verb == 'install' else 'Sign in to'} {agent_tools.TOOLS[target][0]}")
        actions.append({"kind": verb, "key": item[1], "label": label})
    clean = ACTION_RE.sub("", text or "").strip()
    return re.sub(r"\n{3,}", "\n\n", clean), actions


def _signed_out(text):
    low = (text or "").lower()
    return any(word in low for word in SIGN_IN_WORDS)


def _environment():
    """Like a fresh terminal: no LatchCrew agent identity, so the helper can't be mistaken for a bus agent."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("LATCHCREW_", "AGENTBUS_", "CLAUDE_CODE_")) and k != "CLAUDECODE"}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


class Assistant:
    """One helper at a time; a new question waits until the last one ends or is cancelled."""

    def __init__(self, work_root):
        self._root = work_root   # a folder, or a function giving the current one
        self._lock = threading.Lock()
        self._process = None
        self._history = []
        self._state = {"phase": "idle", "key": "", "question": "", "answer": "", "actions": [], "error": "",
                       "started": 0, "elapsed": 0, "signInKey": ""}

    def status(self):
        with self._lock:
            state = dict(self._state)
            if state["phase"] == "running": state["elapsed"] = int(time.time() - state["started"])
            return state

    def _folder(self):
        root = self._root() if callable(self._root) else self._root
        for root in ([Path(root)] if root else []) + [Path(tempfile.gettempdir()) / "LatchCrew"]:
            folder = root / "setup-assistant"
            try:
                folder.mkdir(parents=True, exist_ok=True)
                return folder
            except OSError:
                continue
        raise OSError("No folder is writable for the setup assistant.")

    def ask(self, key, question, screen=None):
        question = str(question or "").strip()
        if not question: return {"ok": False, "message": "Type a question first."}
        if key not in PROVIDERS or key not in agent_tools.TOOLS:
            return {"ok": False, "message": "Pick an agent program to help."}
        agent_tools.refresh_path()
        if not agent_tools.installed(key):
            return {"ok": False, "message": f"Install {agent_tools.TOOLS[key][0]} first."}
        with self._lock:
            if self._state["phase"] == "running": return {"ok": False, "message": "The helper is still answering."}
            if self._state["key"] and self._state["key"] != key: self._history = []   # a new helper starts fresh
            history = list(self._history)
            self._state = {"phase": "running", "key": key, "question": question, "answer": "", "actions": [],
                           "error": "", "started": time.time(), "elapsed": 0, "signInKey": ""}
        threading.Thread(target=self._run, args=(key, question, screen, history), daemon=True).start()
        return {"ok": True}

    def _finish(self, **changes):
        with self._lock:
            self._process = None
            self._state.update(changes, elapsed=int(time.time() - self._state["started"]))
            if changes.get("phase") == "done":
                self._history.append({"question": self._state["question"], "answer": self._state["answer"]})
                self._history = self._history[-MAX_HISTORY:]

    def _run(self, key, question, screen, history):
        try:
            folder = self._folder()
            out_file = folder / "answer.txt"
            if out_file.exists(): out_file.unlink()
            (folder / CONTEXT_FILE).write_text(context_text(question, gather(), screen, history), encoding="utf-8")
            command = command_for(key, PROMPT, out_file)
            exe = shutil.which(command[0]) or command[0]
            process = subprocess.Popen([exe, *command[1:]], cwd=str(folder), env=_environment(),
                                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       text=True, encoding="utf-8", errors="replace",
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            with self._lock:
                if self._state["phase"] != "running":   # cancelled while starting
                    _stop(process); return
                self._process = process
            try: output, _ = process.communicate(timeout=TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                _stop(process)
                return self._finish(phase="error", error=f"The helper took longer than {TIMEOUT_SECONDS // 60} minutes and was stopped.")
            with self._lock:
                if self._state["phase"] != "running": return   # cancelled
            answer = ""
            if out_file.is_file(): answer = out_file.read_text(encoding="utf-8", errors="replace").strip()
            output = ANSI_RE.sub("", output or "").strip()
            answer = (answer or output)[:MAX_ANSWER]
            if process.returncode or not answer:
                signed_out = _signed_out(output)
                message = (f"{agent_tools.TOOLS[key][0]} isn't signed in. Sign in, then ask again." if signed_out else
                           f"{agent_tools.TOOLS[key][0]} stopped (exit code {process.returncode}).")
                return self._finish(phase="error", error=message, answer=output[-4000:],
                                    signInKey=key if signed_out and agent_tools.TOOLS[key][2] else "")
            text, actions = parse_answer(answer, key)
            self._finish(phase="done", answer=text, actions=actions)
        except Exception as error:   # report any failure in the drawer rather than leave it spinning
            self._finish(phase="error", error=f"Could not start the helper: {error}")

    def cancel(self):
        with self._lock:
            process, running = self._process, self._state["phase"] == "running"
            if running: self._state.update(phase="cancelled", error="Stopped.")
            self._process = None
        if process: _stop(process)
        return {"ok": True, "message": "Stopped." if running else "Nothing was running."}

    def reset(self):
        with self._lock:
            if self._state["phase"] == "running": return {"ok": False, "message": "Stop the helper first."}
            self._history = []
            self._state.update(phase="idle", question="", answer="", actions=[], error="", signInKey="")
        return {"ok": True}


def _stop(process):
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            process.kill()
    except OSError:
        pass
