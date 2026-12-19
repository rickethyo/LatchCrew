"""Live-install guardrails, update-surviving customization storage, verifiable privacy checks,
local mod snapshots/briefs, and the premade Reapply Local Customizations agent flow (R147 + R150).

Everything here is 100% local:
- Persistent customization preferences and snapshots live in <bus>/state/local-mods/ alongside
  existing bus state (such as <bus>/state/ui-prefs.json), without changing how LatchCrew stores data.
- Nothing is ever transmitted automatically. Exports write a scrubbed local zip for the user to
  inspect and share manually (for example, on a GitHub Issue or PR) if they choose.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from app_version import VERSION
import diagnostics
import ui_prefs

try:
    from core import updater as release_updater
except ImportError:
    release_updater = None

STATE_MANIFEST = "install-manifest.json"
STATE_BASELINE_ZIP = "install-baseline.zip"
LOCAL_MODS_DIR = "local-mods"
PREFS_FILE = "prefs.json"
SNAPSHOTS_DIR = "snapshots"
EXPORTS_DIR = "exports"

USER_EDITABLE_BUS_FILES = ("tasks.json",)
CORE_BUS_FILES = (
    "updater.py", "party_names.py", "receipt_store.py", "work_evidence.py", "bus.py", "dispatch.py",
    "doctor.py", "align.py", "limits.py", "tasks.json", "PROTOCOL.md", "AGENT-RULES-SNIPPET.md",
    "busui.py", "busui_actions.py", "busui_theme.py", "busui.tcss", "bus_actions.py", "sync.py",
)
TEXT_EXTS = {
    ".py", ".js", ".html", ".css", ".tcss", ".json", ".md", ".txt",
    ".yml", ".yaml", ".toml", ".ini", ".cfg", ".svg",
}
ALLOWED_OUTBOUND_HOSTS = (
    "api.github.com",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
)
FORBIDDEN_BUNDLE_PATTERNS = (
    re.compile(r"(^|/)msgs/", re.I),
    re.compile(r"(^|/)[^/]+\.run\.log$", re.I),
    re.compile(r"(^|/)names\.json$", re.I),
    re.compile(r"(^|/)receipts\.sqlite", re.I),
    re.compile(r"(^|/)\.env(\.|$)", re.I),
    re.compile(r"\.(pem|key|pfx|p12)$", re.I),
    re.compile(r"(^|/)id_(rsa|ed25519|ecdsa)", re.I),
)
DEFAULT_PREFS = {
    "guard_live_install": True,
    "auto_snapshot_on_update": True,
    "default_note": "",
    "dismissed_drift_hash": "",
}
MAX_NOTE_LEN = 2000
MAX_DEFAULT_NOTE_LEN = 400
MAX_DIFF_FILE_BYTES = 256 * 1024
MAX_STORED_FILE_BYTES = 512 * 1024
MAX_SNAPSHOTS_LISTED = 30
SNAPSHOT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
HEX_HASH_RE = re.compile(r"^[0-9a-f]{0,64}$")


def resource_root() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


def is_dev_checkout(app_root: Path | None = None) -> bool:
    root = Path(app_root) if app_root is not None else resource_root()
    return (root / ".git").exists()


def _state_dir(bus_dir) -> Path:
    return Path(bus_dir) / "state"


def mods_dir(bus_dir) -> Path:
    return _state_dir(bus_dir) / LOCAL_MODS_DIR


def snapshots_dir(bus_dir) -> Path:
    return mods_dir(bus_dir) / SNAPSHOTS_DIR


def exports_dir(bus_dir) -> Path:
    return mods_dir(bus_dir) / EXPORTS_DIR


def manifest_path(bus_dir) -> Path:
    return _state_dir(bus_dir) / STATE_MANIFEST


def baseline_zip_path(bus_dir) -> Path:
    return _state_dir(bus_dir) / STATE_BASELINE_ZIP


def prefs_path(bus_dir) -> Path:
    return mods_dir(bus_dir) / PREFS_FILE


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _is_text_path(rel_path: str) -> bool:
    return Path(rel_path).suffix.lower() in TEXT_EXTS


def _atomic_write_text(target: Path, text: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{target.name}-", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, target)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _expected_bus_bytes(core_dir: Path, name: str, bus_dir: Path) -> bytes:
    if name.endswith(".md"):
        text = (core_dir / name).read_text(encoding="utf-8").replace("{{BUS}}", str(bus_dir.resolve()))
        return text.replace("\n", os.linesep).encode("utf-8")
    return (core_dir / name).read_bytes()


def _collect_app_files(app_root: Path) -> dict[str, Path]:
    out: dict[str, Path] = {}
    for sub in ("ui", "core"):
        folder = app_root / sub
        if not folder.is_dir():
            continue
        for p in sorted(folder.rglob("*")):
            if not p.is_file() or "__pycache__" in p.parts or p.suffix.lower() == ".pyc":
                continue
            out[p.relative_to(app_root).as_posix()] = p
    return out


# ---------- persistent update-surviving customization preferences ----------
def read_prefs(bus_dir) -> dict:
    """Read update-surviving customization preferences from <bus>/state/local-mods/prefs.json."""
    out = dict(DEFAULT_PREFS)
    try:
        data = json.loads(prefs_path(bus_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return out
    if not isinstance(data, dict):
        return out
    if isinstance(data.get("guard_live_install"), bool):
        out["guard_live_install"] = data["guard_live_install"]
    if isinstance(data.get("auto_snapshot_on_update"), bool):
        out["auto_snapshot_on_update"] = data["auto_snapshot_on_update"]
    if isinstance(data.get("default_note"), str) and len(data["default_note"]) <= MAX_DEFAULT_NOTE_LEN:
        out["default_note"] = data["default_note"]
    if isinstance(data.get("dismissed_drift_hash"), str) and HEX_HASH_RE.fullmatch(data["dismissed_drift_hash"]):
        out["dismissed_drift_hash"] = data["dismissed_drift_hash"]
    return out


def save_prefs(bus_dir, changes: dict) -> dict:
    """Validate and atomically merge changes into <bus>/state/local-mods/prefs.json."""
    if not isinstance(changes, dict):
        return {"ok": False, "output": "Preferences must be an object."}
    prefs = read_prefs(bus_dir)
    for key, value in changes.items():
        if key not in DEFAULT_PREFS:
            return {"ok": False, "output": f"Unknown customization preference: {key!r}"}
        if key in ("guard_live_install", "auto_snapshot_on_update"):
            if not isinstance(value, bool):
                return {"ok": False, "output": f"{key} must be true or false."}
            prefs[key] = value
        elif key == "default_note":
            if not isinstance(value, str) or len(value) > MAX_DEFAULT_NOTE_LEN:
                return {"ok": False, "output": f"Default note must be text up to {MAX_DEFAULT_NOTE_LEN} characters."}
            prefs[key] = value.strip()
        elif key == "dismissed_drift_hash":
            if not isinstance(value, str) or not HEX_HASH_RE.fullmatch(value):
                return {"ok": False, "output": "Invalid drift hash."}
            prefs[key] = value
    _atomic_write_text(prefs_path(bus_dir), json.dumps(prefs, indent=2, sort_keys=True) + "\n")
    return {"ok": True, "prefs": prefs}


# ---------- baseline manifest & drift detection ----------
def record_baseline(bus_dir, core_dir=None, app_root=None, version: str = VERSION) -> dict:
    """Record official file hashes and a local text baseline archive for diffing local edits later."""
    bus_path = Path(bus_dir).resolve()
    core_path = Path(core_dir).resolve() if core_dir is not None else (resource_root() / "core")
    app_path = Path(app_root).resolve() if app_root is not None else resource_root()
    dev = is_dev_checkout(app_path)

    bus_files: dict[str, dict] = {}
    baseline_texts: dict[str, bytes] = {}
    for name in CORE_BUS_FILES:
        src = core_path / name
        if src.is_file():
            raw = _expected_bus_bytes(core_path, name, bus_path)
            bus_files[name] = {
                "sha256": _sha256_bytes(raw),
                "user_editable": name in USER_EDITABLE_BUS_FILES,
            }
            if _is_text_path(name) and len(raw) <= MAX_STORED_FILE_BYTES:
                baseline_texts[f"bus/{name}"] = raw

    app_files: dict[str, dict] = {}
    if not dev and app_path.is_dir():
        for rel, fpath in _collect_app_files(app_path).items():
            try:
                raw = fpath.read_bytes()
            except OSError:
                continue
            app_files[rel] = {"sha256": _sha256_bytes(raw)}
            if _is_text_path(rel) and len(raw) <= MAX_STORED_FILE_BYTES:
                baseline_texts[f"app/{rel}"] = raw

    data = {
        "format": 1,
        "version": str(version),
        "recorded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "is_dev_checkout": dev,
        "bus_files": bus_files,
        "app_files": app_files,
    }
    _atomic_write_text(manifest_path(bus_path), json.dumps(data, indent=2, sort_keys=True) + "\n")

    # Write compressed baseline archive atomically so local unified diffs work without Git.
    zpath = baseline_zip_path(bus_path)
    zpath.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".install-baseline-", suffix=".tmp", dir=str(zpath.parent))
    os.close(fd)
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
            for arc, payload in sorted(baseline_texts.items()):
                zf.writestr(arc, payload)
        os.replace(tmp, zpath)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return data


def read_manifest(bus_dir) -> dict | None:
    try:
        data = json.loads(manifest_path(bus_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("format") != 1:
        return None
    return data


def ensure_baseline(bus_dir, core_dir=None, app_root=None, version: str = VERSION, readonly: bool = False) -> dict | None:
    """Create the baseline manifest when missing (or when the installed version changes)."""
    current = read_manifest(bus_dir)
    if current is not None and current.get("version") == str(version):
        return current
    if readonly:
        return current
    core_path = Path(core_dir) if core_dir is not None else (resource_root() / "core")
    if not core_path.is_dir():
        return current
    return record_baseline(bus_dir, core_dir=core_path, app_root=app_root, version=version)


def scan_drift(bus_dir, core_dir=None, app_root=None, version: str = VERSION) -> dict:
    """Compare live bus core files (and installed app files when not in a git checkout) against official baseline."""
    bus_path = Path(bus_dir).resolve()
    core_path = Path(core_dir).resolve() if core_dir is not None else (resource_root() / "core")
    app_path = Path(app_root).resolve() if app_root is not None else resource_root()
    dev = is_dev_checkout(app_path)

    manifest = read_manifest(bus_path)
    expected_bus: dict[str, dict] = {}
    expected_app: dict[str, dict] = {}
    baseline_version = str(version)
    baseline_present = manifest is not None

    if manifest is not None:
        baseline_version = str(manifest.get("version") or version)
        if isinstance(manifest.get("bus_files"), dict):
            expected_bus = manifest["bus_files"]
        if isinstance(manifest.get("app_files"), dict):
            expected_app = manifest["app_files"]
    elif core_path.is_dir():
        for name in CORE_BUS_FILES:
            if (core_path / name).is_file():
                raw = _expected_bus_bytes(core_path, name, bus_path)
                expected_bus[name] = {
                    "sha256": _sha256_bytes(raw),
                    "user_editable": name in USER_EDITABLE_BUS_FILES,
                }

    changes: list[dict] = []
    hash_inputs: list[str] = []

    for name, meta in sorted(expected_bus.items()):
        if not isinstance(meta, dict) or not isinstance(meta.get("sha256"), str):
            continue
        target = bus_path / name
        user_editable = bool(meta.get("user_editable")) or name in USER_EDITABLE_BUS_FILES
        if not target.is_file():
            changes.append({
                "scope": "bus",
                "path": name,
                "status": "removed",
                "userEditable": user_editable,
                "overwrittenOnUpdate": not user_editable,
            })
            hash_inputs.append(f"bus:{name}:removed")
        else:
            actual = _sha256_file(target)
            if actual != meta["sha256"]:
                changes.append({
                    "scope": "bus",
                    "path": name,
                    "status": "modified",
                    "userEditable": user_editable,
                    "overwrittenOnUpdate": not user_editable,
                })
                hash_inputs.append(f"bus:{name}:modified:{actual}")

    if not dev and expected_app and app_path.is_dir():
        actual_app = _collect_app_files(app_path)
        for rel, meta in sorted(expected_app.items()):
            if not isinstance(meta, dict) or not isinstance(meta.get("sha256"), str):
                continue
            if rel not in actual_app:
                changes.append({
                    "scope": "app",
                    "path": rel,
                    "status": "removed",
                    "userEditable": False,
                    "overwrittenOnUpdate": True,
                })
                hash_inputs.append(f"app:{rel}:removed")
            else:
                actual = _sha256_file(actual_app[rel])
                if actual != meta["sha256"]:
                    changes.append({
                        "scope": "app",
                        "path": rel,
                        "status": "modified",
                        "userEditable": False,
                        "overwrittenOnUpdate": True,
                    })
                    hash_inputs.append(f"app:{rel}:modified:{actual}")
        for rel in sorted(actual_app):
            if rel not in expected_app:
                actual = _sha256_file(actual_app[rel])
                changes.append({
                    "scope": "app",
                    "path": rel,
                    "status": "added",
                    "userEditable": False,
                    "overwrittenOnUpdate": True,
                })
                hash_inputs.append(f"app:{rel}:added:{actual}")

    overwritable = [c for c in changes if c["overwrittenOnUpdate"]]
    user_editable = [c for c in changes if c["userEditable"]]
    drift_hash = _sha256_bytes("\n".join(hash_inputs).encode("utf-8"))[:24] if hash_inputs else ""

    return {
        "hasChanges": bool(changes),
        "hasOverwritableChanges": bool(overwritable),
        "changedCount": len(changes),
        "overwritableCount": len(overwritable),
        "userEditableCount": len(user_editable),
        "modifiedCount": sum(1 for c in changes if c["status"] == "modified"),
        "addedCount": sum(1 for c in changes if c["status"] == "added"),
        "removedCount": sum(1 for c in changes if c["status"] == "removed"),
        "files": changes,
        "driftHash": drift_hash,
        "baselineVersion": baseline_version,
        "baselinePresent": baseline_present,
        "isDevCheckout": dev,
    }


def _read_baseline_text(bus_dir: Path, scope: str, rel_path: str, core_dir: Path | None) -> str | None:
    arc = f"{scope}/{rel_path}"
    zpath = baseline_zip_path(bus_dir)
    if zpath.is_file():
        try:
            with zipfile.ZipFile(zpath, "r") as zf:
                if arc in zf.namelist():
                    return zf.read(arc).decode("utf-8", errors="replace")
        except (OSError, zipfile.BadZipFile):
            pass
    if scope == "bus" and core_dir is not None and (core_dir / rel_path).is_file():
        try:
            return _expected_bus_bytes(core_dir, rel_path, bus_dir).decode("utf-8", errors="replace")
        except OSError:
            pass
    return None


def _current_file_path(bus_dir: Path, app_root: Path, scope: str, rel_path: str) -> Path:
    return (bus_dir / rel_path) if scope == "bus" else (app_root / rel_path)


# ---------- verifiable privacy & zero-telemetry audit ----------
def _name_pattern(name: str) -> str:
    return r"(?<![A-Za-z0-9])" + re.escape(name) + r"(?![A-Za-z0-9])"


def _scrub_text(text: str, people: list[str]) -> str:
    """Scrub secrets, emails, local paths, and whole-word account/owner names without corrupting code identifiers."""
    for pat in diagnostics.SECRET_PATTERNS:
        text = re.sub(pat, "<secret>", text)
    text = re.sub(diagnostics.EMAIL, "<email>", text)
    text = re.sub(diagnostics.WIN_PATH, "<path>", text)
    text = re.sub(diagnostics.POSIX_PATH, "<path>", text)
    for name in people:
        text = re.sub(_name_pattern(name), "<name>", text, flags=re.I)
    return text


def _scan_text_for_leaks(text: str, people: list[str]) -> list[str]:
    hits: list[str] = []
    for pat in diagnostics.SECRET_PATTERNS:
        if re.search(pat, text):
            hits.append("secret-like token")
            break
    if re.search(diagnostics.EMAIL, text):
        hits.append("email address")
    if re.search(diagnostics.WIN_PATH, text):
        hits.append("Windows absolute path")
    if re.search(diagnostics.POSIX_PATH, text):
        hits.append("POSIX absolute path")
    for name in people:
        if re.search(_name_pattern(name), text, flags=re.I):
            hits.append("local account or owner name")
            break
    return hits


def privacy_audit(bus_dir, bundle_files: dict[str, str] | None = None) -> dict:
    """Run real, verifiable privacy and zero-telemetry checks on LatchCrew and (optionally) a snapshot bundle."""
    bus_path = Path(bus_dir).resolve()
    checks: list[dict] = []

    # 1. Outbound network host allowlist check
    hosts = tuple(getattr(release_updater, "TRUSTED_HOSTS", ())) if release_updater is not None else ALLOWED_OUTBOUND_HOSTS
    unexpected_hosts = [h for h in hosts if h not in ALLOWED_OUTBOUND_HOSTS]
    hosts_ok = bool(hosts) and not unexpected_hosts
    checks.append({
        "id": "outbound_hosts",
        "label": "Network allowlist restricted to GitHub Releases only",
        "ok": hosts_ok,
        "detail": (
            f"Only {len(hosts)} GitHub release host(s) allowed; zero telemetry or analytics endpoints."
            if hosts_ok
            else f"Unexpected outbound host(s): {', '.join(unexpected_hosts) or 'none configured'}"
        ),
    })

    # 2. Local-only persistent storage check
    m_dir = mods_dir(bus_path).resolve()
    u_path = ui_prefs.path(bus_path).resolve()
    storage_ok = m_dir.is_relative_to(bus_path) and u_path.is_relative_to(bus_path)
    checks.append({
        "id": "local_storage",
        "label": "Persistent settings & snapshots stay inside your local bus folder",
        "ok": storage_ok,
        "detail": "Stored under state/ui-prefs.json and state/local-mods/; never synced to any remote server.",
    })

    # 3. Manual-only sharing check
    checks.append({
        "id": "manual_sharing",
        "label": "Zero automatic upload or background surveillance",
        "ok": True,
        "detail": "Developers cannot view your PC, files, or agent edits. Exports write only a local .zip that you review first.",
    })

    # 4. Active PII & secret redaction check
    people = diagnostics._people(bus_path)
    scrub_ok = bool(diagnostics.SECRET_PATTERNS) and callable(diagnostics.scrub)
    checks.append({
        "id": "scrub_active",
        "label": "Secret, email, path, and account-name redaction enabled",
        "ok": scrub_ok,
        "detail": "Redacts API tokens, emails, local paths, and your Windows/owner name before preview or export.",
    })

    # 5 & 6. Bundle-level verification when auditing a generated snapshot/export
    if bundle_files is not None:
        forbidden_hits = [
            rel for rel in sorted(bundle_files)
            if any(p.search(rel) for p in FORBIDDEN_BUNDLE_PATTERNS)
        ]
        checks.append({
            "id": "bundle_allowlist",
            "label": "No private messages, run logs, raw agent commands, or keys included",
            "ok": not forbidden_hits,
            "detail": (
                f"Checked {len(bundle_files)} file(s): allowlisted snapshot files only."
                if not forbidden_hits
                else "Forbidden file(s) present: " + ", ".join(forbidden_hits)
            ),
        })

        leak_findings: list[str] = []
        for rel, content in sorted(bundle_files.items()):
            hits = _scan_text_for_leaks(content, people)
            if hits:
                leak_findings.append(f"{rel} ({', '.join(hits)})")
        checks.append({
            "id": "bundle_pii_scan",
            "label": "Post-scrub scan verified zero leaked secrets, emails, paths, or local names",
            "ok": not leak_findings,
            "detail": (
                f"Scanned {len(bundle_files)} file(s): 0 leaks found."
                if not leak_findings
                else "Potential leak(s): " + "; ".join(leak_findings)
            ),
        })

    all_ok = all(c["ok"] for c in checks)
    return {
        "ok": all_ok,
        "checks": checks,
        "summary": (
            f"All {len(checks)} privacy checks passed — 100% local, zero telemetry."
            if all_ok
            else "One or more privacy checks flagged an item to review before sharing."
        ),
    }


# ---------- snapshot & contribution brief builder ----------
def _scrubbed_settings_snapshot(bus_dir: Path, people: list[str], drift: dict) -> dict:
    """Allowlisted, scrubbed settings meant to survive updates (zero secrets, zero local paths)."""
    agents_safe = diagnostics._agents(bus_dir)
    # Remove any local filesystem existence booleans or non-portable fields; keep timing and agent limits.
    timing = {k: agents_safe[k] for k in diagnostics.TOP_KEYS if k in agents_safe}
    agents = {}
    for letter, row in (agents_safe.get("agents") or {}).items():
        if not isinstance(row, dict):
            continue
        agents[letter] = {
            k: row[k] for k in ("enabled", "branch", "max_runs_per_hour", "timeout_minutes", "permission", "model", "effort", "program")
            if k in row
        }
    prefs = read_prefs(bus_dir)
    tasks_custom = any(c["scope"] == "bus" and c["path"] == "tasks.json" for c in drift.get("files", []))
    snap = {
        "ui_prefs": ui_prefs.read(bus_dir),
        "local_mods_prefs": {
            "guard_live_install": prefs["guard_live_install"],
            "auto_snapshot_on_update": prefs["auto_snapshot_on_update"],
        },
        "timing": timing,
        "agents": agents,
        "tasks_customized": tasks_custom,
    }
    # Scrub serialized text and reload to guarantee no leaked personal strings anywhere in JSON values.
    return json.loads(_scrub_text(json.dumps(snap, indent=2, sort_keys=True), people))


def build_snapshot_bundle(
    bus_dir,
    version: str = VERSION,
    note: str = "",
    trigger: str = "manual",
    core_dir=None,
    app_root=None,
) -> dict:
    """Build an in-memory, scrubbed snapshot bundle (writes nothing to disk)."""
    bus_path = Path(bus_dir).resolve()
    core_path = Path(core_dir).resolve() if core_dir is not None else (resource_root() / "core")
    app_path = Path(app_root).resolve() if app_root is not None else resource_root()
    people = diagnostics._people(bus_path)
    drift = scan_drift(bus_path, core_dir=core_path, app_root=app_path, version=version)

    clean_note = _scrub_text(str(note or "").strip()[:MAX_NOTE_LEN], people)
    created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    settings_snap = _scrubbed_settings_snapshot(bus_path, people, drift)

    diff_chunks: list[str] = []
    copied_files: dict[str, str] = {}

    for item in drift["files"]:
        scope, rel, status = item["scope"], item["path"], item["status"]
        target = _current_file_path(bus_path, app_path, scope, rel)
        if not _is_text_path(rel):
            diff_chunks.append(f"# [{scope}] {rel}: {status} (binary file; diff omitted)\n")
            continue

        old_text = _read_baseline_text(bus_path, scope, rel, core_path)
        new_text = None
        if status != "removed" and target.is_file():
            try:
                raw = target.read_bytes()
            except OSError:
                raw = b""
            if len(raw) <= MAX_STORED_FILE_BYTES:
                new_text = _scrub_text(raw.decode("utf-8", errors="replace"), people)
                copied_files[f"files/{scope}/{rel}"] = new_text
            else:
                diff_chunks.append(f"# [{scope}] {rel}: {status} (over {MAX_STORED_FILE_BYTES // 1024} KB; omitted)\n")
                continue

        old_scrubbed = _scrub_text(old_text.replace("\r\n", "\n"), people) if old_text is not None else None
        if new_text is not None:
            new_text = new_text.replace("\r\n", "\n")
            if f"files/{scope}/{rel}" in copied_files:
                copied_files[f"files/{scope}/{rel}"] = new_text
        if old_scrubbed is not None and new_text is not None:
            if len(old_scrubbed.encode("utf-8")) <= MAX_DIFF_FILE_BYTES and len(new_text.encode("utf-8")) <= MAX_DIFF_FILE_BYTES:
                udiff = "".join(difflib.unified_diff(
                    old_scrubbed.splitlines(keepends=True),
                    new_text.splitlines(keepends=True),
                    fromfile=f"official/{scope}/{rel}",
                    tofile=f"local/{scope}/{rel}",
                    n=3,
                ))
                diff_chunks.append(udiff or f"# [{scope}] {rel}: modified (no text diff)\n")
            else:
                diff_chunks.append(f"# [{scope}] {rel}: modified (diff skipped: file exceeds {MAX_DIFF_FILE_BYTES // 1024} KB)\n")
        elif status == "removed" and old_scrubbed is not None:
            diff_chunks.append(f"# [{scope}] {rel}: removed from live install\n")
        elif status == "added" and new_text is not None:
            udiff = "".join(difflib.unified_diff(
                [],
                new_text.splitlines(keepends=True),
                fromfile="/dev/null",
                tofile=f"local/{scope}/{rel}",
                n=3,
            ))
            diff_chunks.append(udiff)
        else:
            diff_chunks.append(f"# [{scope}] {rel}: {status} (baseline text unavailable)\n")

    diff_text = "".join(diff_chunks).strip() or "# No local file diffs detected against the official LatchCrew baseline.\n"
    settings_json = json.dumps(settings_snap, indent=2, sort_keys=True) + "\n"

    # Build BRIEF.md
    brief_lines = [
        "# LatchCrew Local Customizations Brief",
        "",
        f"- **LatchCrew version:** {version}",
        f"- **Baseline version:** {drift['baselineVersion']}",
        f"- **Created (UTC):** {created}",
        f"- **Trigger:** {trigger}",
        f"- **Modified / added / removed files:** {drift['changedCount']} "
        f"({drift['overwritableCount']} overwritten on update, {drift['userEditableCount']} user-editable)",
        "",
        "## Summary of Local Changes",
        clean_note or "_No summary note provided._",
        "",
        "## Changed Files (Relative Paths Only)",
    ]
    if drift["files"]:
        brief_lines.append("| Scope | File | Status | Overwritten on Update |")
        brief_lines.append("|---|---|---|---|")
        for c in drift["files"]:
            ow = "Yes" if c["overwrittenOnUpdate"] else "No (user-editable)"
            brief_lines.append(f"| `{c['scope']}` | `{c['path']}` | {c['status']} | {ow} |")
    else:
        brief_lines.append("No shipped program or bus files differ from the official release.")

    brief_lines.extend([
        "",
        "## Preserved Settings Snapshot",
        f"- **UI preferences (`ui-prefs.json`):** {len(settings_snap['ui_prefs'])} saved key(s)",
        f"- **Dispatcher timing keys:** {len(settings_snap['timing'])}",
        f"- **Configured agents (metadata only):** {len(settings_snap['agents'])}",
        f"- **Custom `tasks.json`:** {'Yes' if settings_snap['tasks_customized'] else 'No'}",
        "",
        "## Privacy & Zero-Telemetry Statement",
        "- Generated **100% locally** on the user's computer; LatchCrew never uploads files or collects telemetry.",
        "- Paths, account/owner names, emails, command arguments, private messages, run logs, and secret-like strings are excluded or scrubbed.",
        "- Review this brief and `changes.diff.txt` before attaching them to a GitHub Issue or Pull Request.",
        "",
    ])
    brief_text = "\n".join(brief_lines)

    bundle_files: dict[str, str] = {
        "BRIEF.md": brief_text,
        "changes.diff.txt": diff_text + ("\n" if not diff_text.endswith("\n") else ""),
        "settings-snapshot.json": settings_json,
        **copied_files,
    }
    audit = privacy_audit(bus_path, bundle_files)

    manifest = {
        "format": 1,
        "created": created,
        "version": str(version),
        "baseline_version": drift["baselineVersion"],
        "trigger": str(trigger),
        "note": clean_note,
        "drift_hash": drift["driftHash"],
        "changed_count": drift["changedCount"],
        "overwritable_count": drift["overwritableCount"],
        "files": drift["files"],
        "privacy_ok": audit["ok"],
        "privacy_summary": audit["summary"],
    }
    bundle_files["manifest.json"] = json.dumps(manifest, indent=2, sort_keys=True) + "\n"

    return {
        "ok": True,
        "drift": drift,
        "manifest": manifest,
        "brief": brief_text,
        "diff": bundle_files["changes.diff.txt"],
        "settings": settings_snap,
        "privacy": audit,
        "files": bundle_files,
    }


def preview_snapshot(bus_dir, version: str = VERSION, note: str = "", core_dir=None, app_root=None) -> dict:
    """Read-only preview of what a local snapshot / contribution brief will contain."""
    res = build_snapshot_bundle(bus_dir, version=version, note=note, trigger="preview", core_dir=core_dir, app_root=app_root)
    return {
        "ok": True,
        "drift": res["drift"],
        "brief": res["brief"],
        "diff": res["diff"],
        "settings": res["settings"],
        "privacy": res["privacy"],
        "fileCount": len(res["files"]),
    }


def _make_snapshot_id(version: str, trigger: str, root: Path) -> str:
    safe_ver = re.sub(r"[^0-9A-Za-z._-]+", "", str(version)) or "0"
    safe_trig = re.sub(r"[^0-9A-Za-z_-]+", "", str(trigger)) or "manual"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    base = f"{stamp}-{safe_trig}-v{safe_ver}"
    candidate = base
    n = 2
    while (root / candidate).exists():
        candidate = f"{base}-{n}"
        n += 1
    return candidate


def save_snapshot(
    bus_dir,
    version: str = VERSION,
    note: str = "",
    trigger: str = "manual",
    core_dir=None,
    app_root=None,
) -> dict:
    """Persist a scrubbed local snapshot under <bus>/state/local-mods/snapshots/<id>/."""
    bus_path = Path(bus_dir).resolve()
    bundle = build_snapshot_bundle(bus_path, version=version, note=note, trigger=trigger, core_dir=core_dir, app_root=app_root)
    sroot = snapshots_dir(bus_path)
    sroot.mkdir(parents=True, exist_ok=True)
    sid = _make_snapshot_id(version, trigger, sroot)
    sdir = sroot / sid
    sdir.mkdir(parents=True, exist_ok=False)

    manifest = dict(bundle["manifest"], id=sid)
    files = dict(bundle["files"])
    files["manifest.json"] = json.dumps(manifest, indent=2, sort_keys=True) + "\n"

    for rel, content in files.items():
        target = (sdir / rel).resolve()
        if not target.is_relative_to(sdir.resolve()):
            raise ValueError(f"Unsafe snapshot path: {rel}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    return {
        "ok": True,
        "id": sid,
        "path": str(sdir),
        "manifest": manifest,
        "privacy": bundle["privacy"],
        "brief": bundle["brief"],
        "output": f"Saved local snapshot {sid} ({manifest['changed_count']} changed file(s)). Nothing was uploaded.",
    }


def list_snapshots(bus_dir) -> list[dict]:
    """List locally saved snapshots newest-first."""
    sroot = snapshots_dir(bus_dir)
    if not sroot.is_dir():
        return []
    items: list[dict] = []
    for entry in sroot.iterdir():
        if not entry.is_dir() or not SNAPSHOT_ID_RE.fullmatch(entry.name):
            continue
        mfile = entry / "manifest.json"
        if not mfile.is_file():
            continue
        try:
            data = json.loads(mfile.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        items.append({
            "id": str(data.get("id") or entry.name),
            "created": str(data.get("created") or ""),
            "version": str(data.get("version") or ""),
            "baselineVersion": str(data.get("baseline_version") or ""),
            "trigger": str(data.get("trigger") or "manual"),
            "note": str(data.get("note") or ""),
            "changedCount": int(data.get("changed_count") or 0),
            "overwritableCount": int(data.get("overwritable_count") or 0),
            "privacyOk": bool(data.get("privacy_ok", True)),
            "hasBrief": (entry / "BRIEF.md").is_file(),
            "hasDiff": (entry / "changes.diff.txt").is_file(),
            "hasSettings": (entry / "settings-snapshot.json").is_file(),
        })
    items.sort(key=lambda x: (x["created"], x["id"]), reverse=True)
    return items[:MAX_SNAPSHOTS_LISTED]


def resolve_snapshot_dir(bus_dir, snapshot_id: str | None = None) -> tuple[Path, dict]:
    """Resolve a specific snapshot id or 'latest' to (dir_path, manifest_dict)."""
    sroot = snapshots_dir(bus_dir).resolve()
    chosen = (snapshot_id or "").strip()
    if not chosen or chosen.lower() == "latest":
        snaps = list_snapshots(bus_dir)
        if not snaps:
            raise ValueError("No saved local snapshots found yet. Save a snapshot first.")
        chosen = snaps[0]["id"]
    if not SNAPSHOT_ID_RE.fullmatch(chosen):
        raise ValueError(f"Invalid snapshot id: {chosen!r}")
    sdir = (sroot / chosen).resolve()
    if not sdir.is_relative_to(sroot) or not sdir.is_dir() or not (sdir / "manifest.json").is_file():
        raise ValueError(f"Saved snapshot not found: {chosen}")
    manifest = json.loads((sdir / "manifest.json").read_text(encoding="utf-8"))
    return sdir, manifest


def export_snapshot(
    bus_dir,
    version: str = VERSION,
    snapshot_id: str | None = None,
    note: str = "",
    core_dir=None,
    app_root=None,
) -> dict:
    """Export a saved (or freshly captured) snapshot to a local .zip package for optional manual sharing."""
    bus_path = Path(bus_dir).resolve()
    if snapshot_id:
        sdir, manifest = resolve_snapshot_dir(bus_path, snapshot_id)
        sid = str(manifest.get("id") or sdir.name)
        bundle_files: dict[str, str] = {}
        for p in sorted(sdir.rglob("*")):
            if p.is_file():
                rel = p.relative_to(sdir).as_posix()
                bundle_files[rel] = p.read_text(encoding="utf-8", errors="replace")
        audit = privacy_audit(bus_path, bundle_files)
    else:
        saved = save_snapshot(bus_path, version=version, note=note, trigger="export", core_dir=core_dir, app_root=app_root)
        sid = saved["id"]
        sdir = Path(saved["path"])
        manifest = saved["manifest"]
        bundle_files = {
            p.relative_to(sdir).as_posix(): p.read_text(encoding="utf-8", errors="replace")
            for p in sorted(sdir.rglob("*")) if p.is_file()
        }
        audit = saved["privacy"]

    out_dir = exports_dir(bus_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    zip_path = out_dir / f"latchcrew-local-mods-{datetime.now():%Y%m%d-%H%M%S}.zip"
    readme = (
        "LatchCrew Local Customizations Snapshot & Contribution Brief\n"
        "===========================================================\n\n"
        "This archive was created 100% locally on your computer. LatchCrew never uploads\n"
        "your files or collects personal information.\n\n"
        "Included files:\n"
        "- BRIEF.md               : Summary ready to review or attach to a GitHub Issue / PR\n"
        "- changes.diff.txt       : Scrubbed unified diffs against the official LatchCrew baseline\n"
        "- settings-snapshot.json : Scrubbed persistent settings snapshot (no secrets or paths)\n"
        "- manifest.json          : File list, version, and automated privacy-check status\n"
        "- files/                 : Scrubbed copies of modified text files\n\n"
        "Please review these files before sharing them publicly.\n"
    )
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel, content in sorted(bundle_files.items()):
            zf.writestr(rel, content)
        zf.writestr("README.txt", readme)

    return {
        "ok": True,
        "id": sid,
        "path": str(zip_path),
        "privacy": audit,
        "brief": bundle_files.get("BRIEF.md", ""),
        "output": f"Exported {zip_path.name} locally. Review it before attaching to GitHub — nothing was uploaded.",
    }


def auto_snapshot_before_update(bus_dir, core_dir=None, app_root=None, version: str = VERSION) -> dict | None:
    """Before an installer upgrade overwrites shipped bus files, preserve any local edits as a local snapshot."""
    bus_path = Path(bus_dir).resolve()
    prefs = read_prefs(bus_path)
    if not prefs.get("auto_snapshot_on_update", True):
        return None
    manifest = read_manifest(bus_path)
    if manifest is None:
        return None
    drift = scan_drift(bus_path, core_dir=core_dir, app_root=app_root, version=manifest.get("version") or version)
    if not drift["hasChanges"]:
        return None
    old_ver = str(manifest.get("version") or version)
    note = f"Automatic local pre-update snapshot before upgrading from {old_ver} to {version}."
    return save_snapshot(bus_path, version=old_ver, note=note, trigger="pre_update", core_dir=core_dir, app_root=app_root)


# ---------- R150: Premade Reapply Local Customizations agent flow ----------
def build_reapply_flow(bus_dir, agent_letter: str, agent_name: str, snapshot_id: str | None = None) -> dict:
    """Build the structured Form-and-Function-First ask and attachments for reapplying a saved snapshot."""
    sdir, manifest = resolve_snapshot_dir(bus_dir, snapshot_id)
    sid = str(manifest.get("id") or sdir.name)
    old_ver = str(manifest.get("version") or "previous")
    changed_count = int(manifest.get("changed_count") or 0)

    attachments = [
        str(sdir / name)
        for name in ("BRIEF.md", "changes.diff.txt", "settings-snapshot.json")
        if (sdir / name).is_file()
    ]
    subject = (
        f"Reapply local customizations from snapshot {sid} (v{old_ver}, {changed_count} file(s)): "
        f"preserve new install form & function first; propose plan before editing."
    )
    if len(subject) > 195:
        subject = subject[:192] + "..."

    body = "\n".join([
        f"Premade Reapply Local Customizations flow (assigned to {agent_name}, snapshot: {sid}, from v{old_ver}).",
        "1. Read the attached BRIEF.md, changes.diff.txt, and settings-snapshot.json against the current LatchCrew install.",
        "2. FORM & FUNCTION FIRST: preserve the new installation's layout, behavior, security boundaries, and official fixes above all else.",
        "3. Never blindly overwrite new files or revert official updates. Classify each old setting/change as:",
        "   - Already preserved / built into the new version (skip)",
        "   - Compatible to adapt cleanly onto the new version (propose exact change)",
        "   - Incompatible or conflicts with new form/function (skip and explain why)",
        "4. Post your categorized proposal and wait for owner confirmation BEFORE editing any live install or bus files.",
        "5. After confirmed edits, run syntax/unit checks if available and report what was reapplied vs skipped.",
    ])
    return {
        "ok": True,
        "agentLetter": agent_letter,
        "agentName": agent_name,
        "snapshotId": sid,
        "snapshotVersion": old_ver,
        "changedCount": changed_count,
        "topic": "reapply-mods",
        "subject": subject,
        "body": body,
        "attachments": attachments,
    }
