"""Console look-and-feel preferences (theme, density, layout), kept in the bus folder so they survive updates.

The window runs WebView2 in private mode, so its localStorage is empty every time the app starts and
after every reinstall. The UI keeps using localStorage as a fast cache, but this file is the copy that lasts:
<bus>/state/ui-prefs.json. Only short `latchcrew.*` string values are accepted; nothing personal belongs here.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

FILE_NAME = "ui-prefs.json"
KEY = re.compile(r"^latchcrew\.[A-Za-z][A-Za-z0-9_.-]{0,47}$")
MAX_KEYS = 64
MAX_VALUE = 256


def path(bus_dir) -> Path:
    return Path(bus_dir) / "state" / FILE_NAME


def read(bus_dir) -> dict:
    """Saved preferences, or {} when there are none or the file is unreadable."""
    try:
        data = json.loads(path(bus_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if isinstance(k, str) and KEY.match(k) and isinstance(v, str) and len(v) <= MAX_VALUE}


def save(bus_dir, changes: dict) -> dict:
    """Merge changes into the saved preferences. A value of None removes that key."""
    if not isinstance(changes, dict):
        return {"ok": False, "output": "Preferences must be an object."}
    prefs = read(bus_dir)
    for key, value in changes.items():
        if not isinstance(key, str) or not KEY.match(key):
            return {"ok": False, "output": f"Unknown preference key: {key!r}"}
        if value is None:
            prefs.pop(key, None)
        elif isinstance(value, (str, int, float, bool)) and len(str(value)) <= MAX_VALUE:
            prefs[key] = value if isinstance(value, str) else json.dumps(value)
        else:
            return {"ok": False, "output": f"Preference {key} is too long or not text."}
    if len(prefs) > MAX_KEYS:
        return {"ok": False, "output": "Too many preferences."}
    target = path(bus_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".ui-prefs-", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(prefs, fh, indent=2, sort_keys=True)
        os.replace(tmp, target)
    except OSError:
        try: os.unlink(tmp)
        except OSError: pass
        raise
    return {"ok": True, "prefs": prefs}
