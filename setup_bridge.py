"""Small installation API. Never starts agents or the dispatcher."""
from pathlib import Path
import os
import subprocess
import sys
import copy
import agent_models
import agent_permissions
import agent_setup
import agent_tools
import party_names


class SetupBridge:
    def __init__(self, bus_dir):
        self._bus_dir = Path(bus_dir).resolve()
        self._versions = {}
        self._configs = {}
        self._window = None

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
                "existingConfig": config["config"], "names": party_names.load(root),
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
        # Removed agent IDs remain removed; retained agents keep unedited advanced keys.
        if isinstance(data.get("agents"), dict):
            previous = self._configs.get(str(Path(bus_dir).resolve()), {}).get("agents", {})
            if not isinstance(previous, dict): previous = {}
            result["agents"] = {key: {**previous.get(key, {}), **value} if isinstance(value, dict) else value
                               for key, value in data["agents"].items()}
        return result

    def _warnings(self, data):
        if not isinstance(data.get("agents"), dict): return []
        return [f"Agent {key} has permission-skipping options; review before reusing this command."
                for key, agent in data.get("agents", {}).items() if isinstance(agent, dict)
                and any("dangerously" in str(arg).lower() or "bypasspermissions" in str(arg).lower()
                        or "skip-permission" in str(arg).lower() for arg in agent.get("cmd", []))]

    # ---- programs, folders and permissions ----
    def get_tools(self):
        return {"ok": True, "tools": agent_tools.status()}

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

    def validate_config(self, bus_dir, data):
        try:
            data = self._merge(bus_dir, data)
            errors = agent_setup.validate_config(data, self._configs.get(str(Path(bus_dir).resolve())))
            if not (Path(bus_dir) / "bus.py").is_file(): errors.append("Selected folder has no installed bus core.")
            return {"ok": not errors, "errors": errors, "warnings": self._warnings(data) if isinstance(data, dict) else [], "normalized": data}
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            return {"ok": False, "errors": [str(error)], "warnings": []}

    def save_config(self, bus_dir, data, replace=False):
        key = str(Path(bus_dir).resolve())
        try:
            data = self._merge(bus_dir, data)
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
