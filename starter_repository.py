"""Prepare the first working checkout from an explicit Setup action."""
import os
from pathlib import Path
import subprocess

import agent_tools
import github_access


def _run(*args, timeout=20):
    return subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=timeout,
                          env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GH_PROMPT_DISABLED": "1",
                               "GH_HOST": "github.com"},
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def prepare(mode, folder, repo=""):
    if mode not in ("open", "clone", "create") or not isinstance(folder, str) or not folder.strip():
        return {"ok": False, "message": "Choose a repository action and a folder."}
    target = Path(folder.strip())
    if not target.is_absolute():
        return {"ok": False, "message": "Choose a full path for the working folder."}
    agent_tools.refresh_path()
    git = agent_tools.executable("git")
    if not git:
        return {"ok": False, "message": "Install Git before preparing a repository."}
    try:
        if mode != "open":
            if target.exists() and (not target.is_dir() or any(target.iterdir())):
                return {"ok": False, "message": "Choose an empty or new folder."}
            if mode == "create":
                result = _run(git, "init", "--initial-branch=main", "--", str(target))
                if result.returncode:
                    return {"ok": False, "message": "Git could not initialize the folder. Check that the path is writable."}
            else:
                gh = agent_tools.executable("gh")
                name = github_access.repository(repo)
                if not gh or not name:
                    return {"ok": False, "message": "Install GitHub CLI and enter a GitHub repository to clone."}
                access = github_access.check(name)
                if not access["readable"]:
                    return {"ok": False, "message": access["message"]}
                result = _run(gh, "repo", "clone", name, str(target), timeout=120)
                if result.returncode:
                    return {"ok": False, "message": "Clone failed. Check GitHub CLI sign-in, the destination and your connection."}
        elif not target.is_dir():
            return {"ok": False, "message": "That working folder could not be found."}
        top = _run(git, "-C", str(target), "rev-parse", "--show-toplevel")
        if top.returncode:
            return {"ok": False, "message": "Choose an existing Git checkout, or create a local repository."}
        checkout = str(Path(top.stdout.strip()))
        head = _run(git, "-C", checkout, "rev-parse", "--verify", "--quiet", "HEAD")
        origin = _run(git, "-C", checkout, "config", "--get", "remote.origin.url")
        return {"ok": True, "path": checkout, "repo": github_access.repository(origin.stdout.strip()),
                "hasCommit": head.returncode == 0,
                "message": ("Working folder is ready." if head.returncode == 0 else
                            "Local repository is ready. Add the first commit before creating agent worktrees.")}
    except subprocess.TimeoutExpired:
        return {"ok": False, "message": "Git timed out. Check the folder and your connection before retrying."}
    except OSError:
        return {"ok": False, "message": "Could not prepare the folder. Check the path and permissions."}
