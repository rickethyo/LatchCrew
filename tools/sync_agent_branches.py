#!/usr/bin/env python3
"""Preserve active work while fast-forwarding idle permanent agent branches."""
import json
import os
from pathlib import Path
import subprocess

# Explicit allowlist, never a prefix match such as codex/*.
BRANCHES = ("claude/main", "codex/main", "gemini/main", "copilot/main",
            "grok/main", "local/main")


def api(path, method="GET", payload=None):
    command = ["gh", "api", "--method", method, path]
    if payload is not None:
        command += ["--input", "-"]
    result = subprocess.run(command, input=json.dumps(payload) if payload else None,
                            text=True, capture_output=True)
    if result.returncode:
        raise RuntimeError(result.stderr.strip())
    return json.loads(result.stdout)


def synchronize(repo, request=api):
    root = f"repos/{repo}"
    main = request(f"{root}/git/ref/heads/main")["object"]["sha"]
    rows = []
    for branch in BRANCHES:
        try:
            tip = request(f"{root}/git/ref/heads/{branch}")["object"]["sha"]
        except RuntimeError as error:
            if "HTTP 404" not in str(error):
                raise
            # Never recreate: a missing branch may have been removed on purpose.
            rows.append((branch, "Missing; owner must decide whether to restore it."))
            continue
        status = request(f"{root}/compare/{tip}...{main}")["status"]
        if status == "ahead":  # main is ahead of this branch
            try:
                request(f"{root}/git/refs/heads/{branch}", "PATCH",
                        {"sha": main, "force": False})
                message = f"Fast-forwarded to {main[:12]}."
            except RuntimeError as error:
                if "HTTP 422" not in str(error) and "HTTP 409" not in str(error):
                    raise
                # A concurrent push made this non-fast-forward: report, never force or retry.
                message = "Update refused; inspect current refs and merge origin/main if needed."
        elif status == "identical":
            message = "Already synchronized."
        elif status == "behind":
            message = "Contains this main snapshot; active work preserved."
        elif status == "diverged":
            message = "Diverged; branch owner must merge origin/main before the next slice."
        else:
            raise RuntimeError(f"Unexpected comparison status: {status}")
        rows.append((branch, message))
    return main, rows


def main():
    snapshot, rows = synchronize(os.environ["GH_REPO"])
    summary = f"## Permanent agent branches\n\nMain snapshot: `{snapshot}`\n\n"
    summary += "| Branch | Result / next action |\n| --- | --- |\n"
    for branch, message in rows:
        summary += f"| `{branch}` | {message} |\n"
    print(summary)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a") as output:
            output.write(summary)


if __name__ == "__main__":
    main()
