"""Read-only GitHub access checks for Setup. Credentials stay in GitHub CLI."""
import json
import os
import re
import subprocess

import agent_tools


_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}")


def repository(value):
    """Accept a GitHub repository name or an HTTPS/SSH clone URL."""
    if not isinstance(value, str):
        return ""
    text = value.strip()
    for prefix in ("https://github.com/", "git@github.com:", "ssh://git@github.com/"):
        if text.lower().startswith(prefix):
            text = text[len(prefix):].removesuffix("/").removesuffix(".git")
            break
    if not _REPO.fullmatch(text) or text.split("/")[1] in (".", ".."):
        return ""
    return text


def _api(endpoint):
    agent_tools.refresh_path()
    executable = agent_tools.executable("gh")
    if not executable:
        return None, "Install GitHub CLI to check access."
    try:
        result = subprocess.run(
            [executable, "api", "--hostname", "github.com", endpoint],
            env={**os.environ, "GH_PROMPT_DISABLED": "1", "GIT_TERMINAL_PROMPT": "0"},
            stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=12, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None, "GitHub CLI did not respond. Check your connection and try again."
    if result.returncode:
        status = re.search(r"\bHTTP (401|403|404|429)\b", result.stderr)
        messages = {
            "401": "Sign in to GitHub CLI again.",
            "403": "GitHub denied access. Check the account and organization permissions.",
            "404": "GitHub could not find the repository or this account cannot read it.",
            "429": "GitHub is limiting requests. Try again in a moment.",
        }
        return None, messages.get(status[1] if status else "", "GitHub access check failed. Check your sign-in and connection.")
    try:
        data = json.loads(result.stdout)
        if isinstance(data, dict):
            return data, ""
    except ValueError:
        pass
    return None, "GitHub CLI returned an unreadable response."


def access():
    data, message = _api("user")
    login = (data or {}).get("login")
    if isinstance(login, str) and re.fullmatch(r"[A-Za-z0-9-]{1,39}", login):
        return {"installed": True, "ok": True, "login": login, "message": f"Signed in as @{login}."}
    return {"installed": agent_tools.installed("gh"), "ok": False, "login": "",
            "message": message or "Could not determine the signed-in GitHub account."}


def check(value):
    name = repository(value)
    result = {"ok": False, "repo": name, "readable": False, "writable": None}
    if not name:
        return {**result, "message": "Enter a GitHub repository as owner/repo or a GitHub clone URL."}
    data, message = _api(f"repos/{name}")
    if data is None:
        return {**result, "message": message}
    if data.get("archived") or data.get("disabled"):
        writable = False
    else:
        permissions = data.get("permissions")
        writable = permissions.get("push") if isinstance(permissions, dict) else None
        if not isinstance(writable, bool):
            writable = None
    messages = {True: "Repository readable. GitHub reports write access.",
                False: "Repository readable. GitHub does not report write access.",
                None: "Repository readable. GitHub did not report write permission."}
    return {**result, "ok": True, "readable": True, "writable": writable, "message": messages[writable]}
