"""Fresh v8 bus initialization and controlled local archive/rollback deployment.

Default is read-only. Existing bus replacement needs --install --approved-by ID.
The old directory is renamed intact to an archive; it is never recursively deleted.
Public setup may initialize an EMPTY new folder without an existing approval bus.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import sys
import uuid

CORE_FILES = ("updater.py", "party_names.py", "receipt_store.py", "work_evidence.py", "bus.py", "dispatch.py",
              "doctor.py", "align.py", "limits.py", "tasks.json",
              "PROTOCOL.md", "AGENT-RULES-SNIPPET.md", "busui.py", "busui_actions.py", "busui_theme.py", "busui.tcss", "bus_actions.py", "sync.py", "local_agent.py")


# Shipped files a person may edit; an upgrade leaves their copy alone.
USER_FILES = ("tasks.json",)


def is_latchcrew_bus(folder):
    return all((Path(folder) / f).is_file() for f in ("bus.py", "receipt_store.py"))


def copy_core(core, destination):
    core, destination = Path(core), Path(destination).resolve()
    for name in CORE_FILES:
        target = destination / name
        if name in USER_FILES and target.is_file(): continue
        if name.endswith(".md"):   # agents are given the real folder, not a placeholder
            target.write_text((core / name).read_text(encoding="utf-8").replace("{{BUS}}", str(destination)), encoding="utf-8")
        else: shutil.copy2(core / name, target)


def initialize_bus(destination, core, owner_name=None):
    """Create a bus in an empty folder, or update the program files of an existing LatchCrew bus."""
    destination, core = Path(destination).resolve(), Path(core).resolve()
    missing = [f for f in CORE_FILES if not (core / f).is_file()]
    if missing: raise ValueError("incomplete bus core: " + ", ".join(missing))
    existing = destination.exists() and is_latchcrew_bus(destination)
    if destination.exists() and any(destination.iterdir()) and not existing:
        raise ValueError("choose an empty folder or an existing LatchCrew bus")
    destination.mkdir(parents=True, exist_ok=True)
    for name in ("msgs", "claims", "state", "tasks", "Logs"): (destination / name).mkdir(exist_ok=True)
    if existing:
        try:
            import local_mods
            local_mods.auto_snapshot_before_update(destination, core_dir=core)
        except Exception:
            pass
    copy_core(core, destination)
    try:
        import local_mods
        local_mods.record_baseline(destination, core_dir=core)
    except Exception:
        pass
    if owner_name:
        import party_names
        found = party_names.save(destination, {"R": owner_name})
        if found: raise ValueError("; ".join(found))
    # No agents.json: installation onboarding must configure agents explicitly.


def inventory(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(Path(root).rglob("*")) if p.is_file()}


def archive_and_replace(bus_dir, core):
    """Caller must stop live processes and reserve approval before entering here."""
    bus_dir = Path(bus_dir).resolve()
    if not bus_dir.is_dir() or not (bus_dir / "bus.py").is_file(): raise ValueError("expected existing bus folder")
    tag = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    prepared = bus_dir.with_name(bus_dir.name + ".new-" + tag)
    archive = bus_dir.with_name(bus_dir.name + "-archive-" + tag)
    initialize_bus(prepared, core)  # Validate/copy completely before moving the live directory.
    before = inventory(bus_dir)
    bus_dir.rename(archive)
    try:
        if inventory(archive) != before: raise ValueError("archive verification failed")
        prepared.rename(bus_dir)
        receipt = {"archive": str(archive), "bus_dir": str(bus_dir), "archived_files": before}
        (bus_dir / "state" / "v8-install.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
        return receipt
    except BaseException:
        # Keep any failed new tree for inspection; never discard runtime data.
        if bus_dir.exists(): bus_dir.rename(bus_dir.with_name(bus_dir.name + ".failed-" + tag))
        archive.rename(bus_dir)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bus-dir", type=Path, required=True)
    parser.add_argument("--core", type=Path, default=Path(__file__).with_name("core"))
    parser.add_argument("--install", action="store_true")
    parser.add_argument("--approved-by")
    args = parser.parse_args()
    bus_dir = args.bus_dir.resolve()
    if not args.install:
        print("Plan only: archive", bus_dir, "and initialize a clean v8 bus from", args.core)
        print("Existing agents, messages, claims and state remain in the archive; onboarding configures the fresh bus.")
        return
    if not args.approved_by: parser.error("existing bus replacement requires --approved-by")
    from lifecycle import load_core
    bus, dispatch = load_core(bus_dir)
    import align
    if dispatch.lock_pid(str(bus_dir / "state" / "dispatch.lock")): parser.error("stop dispatcher before replacing the bus")
    if align.headless_running(): parser.error("an agent session is still running")
    # v8 target must be explicitly approved in the v7 bus; no v6 bootstrap needed.
    bus.consume_approval(args.approved_by, "install", "LatchCrew v8", "S")
    receipt = archive_and_replace(bus_dir, args.core)
    print("Fresh v8 bus initialized. Archive:", receipt["archive"])
    print("Next: install the verified desktop payload and run LatchCrew.exe --setup --bus-dir", bus_dir)


if __name__ == "__main__": main()
