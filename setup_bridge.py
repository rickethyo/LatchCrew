"""Small installation API. Never starts agents or the dispatcher."""
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import os
import subprocess
import sys
import copy
import threading
import agent_models
import agent_permissions
import agent_setup
import agent_tools
import github_access
import starter_repository
import party_names
import projects
import ui_prefs
from app_version import VERSION
from core import updater as release_updater

RELEASES_URL = "https://github.com/rickethyo/LatchCrew/releases"


class SetupBridge:
    def __init__(self, bus_dir):
        self._bus_dir = Path(bus_dir).resolve()
        self._versions = {}
        self._configs = {}
        self._window = None
        self._update_lock = threading.Lock()
        self._update_info = None
        self._update_file = None
        self._update = {"current_version": VERSION, "latest_version": None, "update_available": False, "phase": "idle",
                        "progress": 0, "error": "", "notes": "", "release_url": RELEASES_URL}

    def get_initial_state(self):
        state = self.inspect_bus_dir(str(self._bus_dir))
        return {**state, "defaults": {"poll_seconds": 15, "debounce_seconds": 45, "live_minutes": 5,
            "align_minutes": 10, "retry_seconds": 600, "approval_hours": 24, "agents": {}}}

    def inspect_bus_dir(self, bus_dir):
        root = Path(bus_dir).resolve()
        try:
            config = agent_setup.read_config(root)
            self._versions[str(root)] = config["sha256"]
            self._configs[str(root)] = config["config"]
            self._bus_dir = root
            return {"ok": True, "busDir": str(root), "exists": root.is_dir(), "hasExistingConfig": config["exists"],
                "existingConfig": config["config"], "names": party_names.load(root), "letters": party_names.prefixes(root),
                "namesLocked": party_names.has_messages(root), "warnings": self._warnings(config["config"]) + ([] if (root / "bus.py").exists() else ["Install the bus core in this folder before saving configuration."])}
        except (ValueError, OSError) as error:
            return {"ok": False, "busDir": str(root), "hasExistingConfig": (root / "agents.json").exists(),
                    "errors": [str(error)], "warnings": ["Existing configuration was preserved."]}

    def pick_folder(self, initial_dir=""):
        import webview
        result = self._window.create_file_dialog(webview.FileDialog.FOLDER, directory=initial_dir or str(self._bus_dir))
        return {"ok": bool(result), "path": str(result[0]) if result else ""}

    def _merge(self, bus_dir, data):
        if not isinstance(data, dict): return data
        result = copy.deepcopy(self._configs.get(str(Path(bus_dir).resolve()), {}))
        result.update(data)
        # Setup sends a full form. Omitting github is the explicit local-only choice.
        if "github" not in data:
            result.pop("github", None)
        # Removed agent IDs remain removed; retained agents keep unedited advanced keys.
        if isinstance(data.get("agents"), dict):
            previous = self._configs.get(str(Path(bus_dir).resolve()), {}).get("agents", {})
            if not isinstance(previous, dict): previous = {}
            result["agents"] = {key: {**previous.get(key, {}), **value} if isinstance(value, dict) else value
                               for key, value in data["agents"].items()}
        return agent_setup.resolve_commands(result)

    def _warnings(self, data):
        if not isinstance(data.get("agents"), dict): return []
        return [f"Agent {key} has permission-skipping options; review before reusing this command."
                for key, agent in data.get("agents", {}).items() if isinstance(agent, dict)
                and any("dangerously" in str(arg).lower() or "bypasspermissions" in str(arg).lower()
                        or "skip-permission" in str(arg).lower() for arg in agent.get("cmd", []))]

    # ---- programs, folders and permissions ----
    def get_tools(self, force=False):
        return {"ok": True, "tools": agent_tools.status(bool(force))}

    def get_github_access(self):
        return github_access.access()

    def check_github_repo(self, repo):
        return github_access.check(repo)

    def prepare_starting_repository(self, mode, folder, repo=""):
        return starter_repository.prepare(mode, folder, repo)

    def install_tool(self, key):
        return agent_tools.install(key)

    def sign_in_tool(self, key):
        return agent_tools.sign_in(key)

    def describe_folder(self, path):
        folder = Path(str(path or "").strip())
        exists = folder.is_absolute() and folder.is_dir()
        return {"exists": exists, "git": exists and agent_tools.in_git_repo(folder)}

    def prepare_folder(self, path, name="", git_repo=False):
        path = str(path or "").strip() or str(Path.home() / "LatchCrew" / (str(name).strip() or "agent"))
        return agent_tools.prepare_folder(path, bool(git_repo))

    def permission_choices(self):
        return [{"level": v, "label": agent_permissions.LABELS[v], "note": agent_permissions.NOTES[v]}
                for v in agent_permissions.LEVELS]

    def describe_permission(self, cmd):
        level = agent_permissions.level_of(cmd)
        return {"level": level, "note": agent_permissions.note(level, agent_permissions.provider(cmd))}

    def set_permission(self, bus_dir, cmd, level):
        try:
            changed = agent_permissions.set_level(cmd, level)
            return {"ok": True, "cmd": agent_permissions.bus_access(changed, Path(bus_dir).resolve())}
        except (ValueError, TypeError, IndexError) as error:
            return {"ok": False, "message": str(error)}

    def describe_model(self, cmd):
        return agent_models.describe(cmd)

    def set_model(self, cmd, model, effort):
        try: return {"ok": True, "cmd": agent_models.apply(cmd, model, effort)}
        except (ValueError, TypeError, IndexError) as error: return {"ok": False, "message": str(error)}

    @staticmethod
    def _folder_on_branch(cwd, branch):
        """cwd itself when it is on branch, else the repository's worktree that is, else None."""
        ok, current = projects._git(cwd, "branch", "--show-current")
        if ok and current.strip() == branch: return cwd
        # A worktree folder deleted by hand stays listed until pruned; skip it.
        return next((t["path"] for t in projects.worktrees(cwd) if t["branch"] == branch and Path(t["path"]).is_dir()), None)

    def _place(self, data):
        """Point each enabled agent with a Git branch at the worktree on that branch when its folder isn't on it,
        e.g. an agent re-added in setup whose folder is still the main checkout. {letter: new folder}."""
        moved = {}
        agents = data.get("agents") if isinstance(data, dict) else None
        if not isinstance(agents, dict): return moved
        for letter, agent in agents.items():
            if not isinstance(agent, dict) or not agent.get("enabled", True): continue
            cwd, branch = agent.get("cwd"), str(agent.get("branch") or "").strip()
            if not branch or not isinstance(cwd, str) or not Path(cwd).is_dir(): continue
            found = self._folder_on_branch(cwd, branch)
            if found and os.path.normcase(os.path.realpath(found)) != os.path.normcase(os.path.realpath(cwd)):
                agent["cwd"] = moved[letter] = found
        return moved

    def make_agent_worktree(self, cwd, branch, name=""):
        """Create a worktree on branch next to cwd's repository, the way the project picker does. {ok, cwd, message}."""
        branch = str(branch or "").strip()
        info = projects.describe(str(cwd or ""))
        if not branch: return {"ok": False, "message": "Type a Git branch first."}
        if not info.get("git"): return {"ok": False, "message": "The working folder is not in a Git repository."}
        existing = self._folder_on_branch(info["top"], branch)
        if existing: return {"ok": True, "cwd": existing, "message": f"Using the worktree on {branch}: {existing}"}
        top = Path(info["top"])
        trees = projects.worktrees(top)
        folder = projects.worktree_folder(top, str(name).strip() or branch.split('/')[0], trees)
        primary = trees[0]["path"] if trees else str(top)
        projects._git(str(top), "worktree", "prune")   # forget worktrees whose folders were deleted, so the branch is free
        project = {"path": primary, "allowedBranches": [branch],
                   "baseBranch": projects.describe(primary).get("defaultBranch") or "main"}
        problem = projects.make_worktree(project, folder, branch)
        if problem: return {"ok": False, "message": f"Could not make the worktree: {problem}"}
        return {"ok": True, "cwd": folder, "message": f"Made {folder} on {branch}."}

    def validate_config(self, bus_dir, data):
        try:
            data = self._merge(bus_dir, data)
            moved = self._place(data)
            errors = agent_setup.validate_config(data, self._configs.get(str(Path(bus_dir).resolve())))
            if not (Path(bus_dir) / "bus.py").is_file(): errors.append("Selected folder has no installed bus core.")
            warnings = [f"{x}: working folder set to {f}, the worktree on its Git branch." for x, f in moved.items()]
            return {"ok": not errors, "errors": errors, "placed": moved,
                    "warnings": warnings + (self._warnings(data) if isinstance(data, dict) else []), "normalized": data}
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            return {"ok": False, "errors": [str(error)], "warnings": []}

    def save_config(self, bus_dir, data, replace=False):
        key = str(Path(bus_dir).resolve())
        try:
            data = self._merge(bus_dir, data)
            self._place(data)
            result = agent_setup.save_config(key, data, replace, self._versions.get(key))
            if result["ok"]:
                self._bus_dir = Path(key)
                self._versions[key] = result["sha256"]
                self._configs[key] = data
            return {**result, "errors": result.get("problems", []), "path": str(Path(key) / "agents.json"),
                    "backupPath": result.get("backup"), "message": "Configuration saved." if result["ok"] else "Configuration was not saved."}
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            return {"ok": False, "errors": [str(error)]}

    def finish_setup(self, launch_console=True):
        if not launch_console:
            if self._window: self._window.destroy()
            return {"ok": True, "message": "Setup closed without launching the console."}
        try:
            state = agent_setup.read_config(self._bus_dir)
            if not state["exists"]: return {"ok": False, "message": "Complete agent configuration first."}
            errors = agent_setup.validate_config(state["config"], self._configs.get(str(self._bus_dir)))
            if errors: return {"ok": False, "errors": errors, "message": "Complete agent configuration first."}
            if launch_console:
                command = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, str(Path(__file__).with_name("app.py"))]
                env = {k: v for k, v in os.environ.items() if k not in ("LATCHCREW_AGENT", "LATCHCREW_SESSION", "AGENTBUS_AGENT", "AGENTBUS_SESSION", "CLAUDECODE") and not k.startswith("CLAUDE_CODE_")}
                env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
                subprocess.Popen(command + ["--bus-dir", str(self._bus_dir)], cwd=self._bus_dir, env=env,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if self._window: self._window.destroy()
            return {"ok": True, "message": "Setup complete."}
        except (OSError, ValueError) as error:
            return {"ok": False, "message": str(error)}

    # ---- look and feel (theme): the same bus-folder file the console uses, so updates keep it ----
    def get_ui_prefs(self):
        return {"ok": True, "prefs": ui_prefs.read(self._bus_dir)}

    def save_ui_prefs(self, changes):
        try: return ui_prefs.save(self._bus_dir, changes)
        except OSError as error: return {"ok": False, "output": f"Could not save preferences: {error}"}

    # ---- release updates: setup offers a newer LatchCrew before the user configures an old one ----
    def get_update_status(self):
        with self._update_lock: return dict(self._update)

    def _update_worker(self, phase, action):
        with self._update_lock:
            if self._update["phase"] in ("checking", "downloading", "installing"):
                return {"ok": False, "message": "An update operation is already running."}
            self._update.update(phase=phase, error="", progress=0)
        def run():
            try: action()
            except Exception as error:
                with self._update_lock: self._update.update(phase="error", error=str(error))
        threading.Thread(target=run, daemon=True).start()
        return {"ok": True, "phase": phase}

    def check_updates(self):
        def check():
            info = release_updater.check_for_update(VERSION)
            with self._update_lock:
                self._update_info, self._update_file = info, None
                self._update.update(phase="available" if info else "up_to_date", update_available=bool(info),
                    latest_version=info.version if info else VERSION, notes=info.notes if info else "",
                    release_url=(info.page_url or RELEASES_URL) if info else RELEASES_URL,
                    can_install=bool(info and info.sha256), checked_at=datetime.now(timezone.utc).isoformat())
        return self._update_worker("checking", check)

    def download_update(self):
        with self._update_lock: info = self._update_info
        if info is None: return {"ok": False, "message": "Check for an available update first."}
        def download():
            def progress(done, total):
                with self._update_lock: self._update["progress"] = round(done * 100 / total, 1) if total > 0 else 0
            path = release_updater.download_verified(info, self._bus_dir / "state" / "updates", progress=progress)
            with self._update_lock:
                self._update_file = path
                self._update.update(phase="downloaded", progress=100)
        return self._update_worker("downloading", download)

    def install_update(self, confirmed=False):
        """Run the verified installer and close setup so it can replace files; the new installer reopens setup."""
        if confirmed is not True: return {"ok": False, "message": "Install requires your explicit confirmation."}
        with self._update_lock: path, info = self._update_file, self._update_info
        if not path or not info: return {"ok": False, "message": "Download and verify the installer first."}
        def install():
            # Recheck at the point of execution; do not trust an earlier download receipt.
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != info.sha256:
                raise release_updater.UpdateError("Installer changed after download; download it again.")
            release_updater.install_update(path, confirmed=True)
            with self._update_lock: self._update.update(phase="installer_started")
            if self._window: self._window.destroy()
        return self._update_worker("installing", install)

    # ---- setup assistant: one installed agent program, picked by the owner, answers look-only ----
    def _assistant(self):
        if getattr(self, "_helper", None) is None:
            import setup_assistant
            # The bus folder's state folder once the bus core is there; until then a temporary folder.
            self._helper = setup_assistant.Assistant(
                lambda: self._bus_dir / "state" if (self._bus_dir / "bus.py").is_file() else None)
        return self._helper

    def assistant_choices(self):
        import setup_assistant
        return {"ok": True, "choices": setup_assistant.choices()}

    def ask_assistant(self, key, question, screen=None):
        return self._assistant().ask(key, question, screen)

    def assistant_status(self):
        return self._assistant().status()

    def cancel_assistant(self):
        return self._assistant().cancel()

    def reset_assistant(self):
        return self._assistant().reset()
