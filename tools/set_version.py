#!/usr/bin/env python3
"""Set the release version in one step: app_version.py, installer/latchcrew.iss and a What's new entry.

Only the release owner runs this, once per release. Feature pull requests never change the version.

    python tools/set_version.py 9.2.0 --note "Short line for the person using the app" [--note ...]
"""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def parse(v):
    if not re.fullmatch(r"\d+\.\d+\.\d+", v): raise ValueError(f"{v!r} isn't a version like 9.2.0")
    return tuple(int(x) for x in v.split("."))


def current(root=ROOT):
    return re.search(r'VERSION = "([^"]+)"', (root / "app_version.py").read_text(encoding="utf-8")).group(1)


def set_version(version, notes, root=ROOT):
    """Write the new version everywhere it lives. Refuses a version that doesn't rise or has no notes."""
    old = current(root)
    if parse(version) <= parse(old): raise ValueError(f"{version} must be higher than the current {old}")
    notes = [n.strip() for n in notes if n and n.strip()]
    if not notes: raise ValueError("give at least one --note for What's new")
    app = root / "app_version.py"
    app.write_text(re.sub(r'VERSION = "[^"]+"', f'VERSION = "{version}"', app.read_text(encoding="utf-8")), encoding="utf-8")
    iss = root / "installer" / "latchcrew.iss"
    text = iss.read_text(encoding="utf-8")
    new = re.sub(r'#define AppVersion "[^"]+"', f'#define AppVersion "{version}"', text, count=1)
    if new == text: raise ValueError("could not find #define AppVersion in installer/latchcrew.iss")
    iss.write_text(new, encoding="utf-8")
    wn = root / "whats_new.py"
    text = wn.read_text(encoding="utf-8")
    lines = "".join(f"        {n!r},\n" for n in notes)
    entry = f'CHANGES = (\n    ("{version}", (\n{lines}    )),\n'
    if "CHANGES = (\n" not in text: raise ValueError("could not find CHANGES in whats_new.py")
    wn.write_text(text.replace("CHANGES = (\n", entry, 1), encoding="utf-8")
    return old


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("version"); p.add_argument("--note", action="append", default=[])
    a = p.parse_args(argv)
    try: old = set_version(a.version, a.note)
    except ValueError as e: sys.exit(str(e))
    print(f"{old} -> {a.version}: app_version.py, installer/latchcrew.iss and whats_new.py updated")


if __name__ == "__main__":
    main()
