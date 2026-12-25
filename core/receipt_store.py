"""Append-only v8 read/take receipts, with a one-time legacy .read snapshot."""
import json
import uuid
from pathlib import Path
import time


def _patiently(action):
    """Windows refuses to open or replace a file for the instant another process is doing the same: try again."""
    for _ in range(100):
        try: return action()
        except PermissionError: time.sleep(0.02)
    return action()


class ReceiptStore:
    def __init__(self, state, lock):
        self.state, self.lock = Path(state), lock

    def legacy(self):
        marker = self.state / "receipt-legacy.json"
        if marker.exists(): return json.loads(_patiently(lambda: marker.read_text(encoding="utf-8")))
        return {letter: list(dict.fromkeys(self._read_ids(self.state / (letter + ".read")))) for letter in "ASGRD"}

    @staticmethod
    def _read_ids(path):
        return _patiently(lambda: path.read_text(encoding="utf-8")).split() if path.exists() else []

    def _rows(self, name):
        path = self.state / name
        if not path.exists(): return []
        rows = []
        lines = _patiently(lambda: path.read_text(encoding="utf-8")).splitlines()
        for index, line in enumerate(lines):
            try: rows.append(json.loads(line))
            except ValueError:
                if index != len(lines) - 1: raise  # tolerate an interrupted final append only
        return rows

    def reads(self, letter=None, ids=None):
        rows = [{"id": mid, "letter": who, "session_id": "legacy", "session_kind": "legacy",
                 "time": None, "how": "legacy"} for who, mids in self.legacy().items() for mid in mids]
        rows += self._rows("read-receipts.jsonl")
        wanted = set(ids) if ids is not None else None
        return [r for r in rows if (letter is None or r["letter"] == letter) and (wanted is None or r["id"] in wanted)]

    def taken(self, letter):
        return set(self.legacy().get(letter, [])) | {r["id"] for r in self._rows("taken-receipts.jsonl") if r["letter"] == letter}

    def takes(self, letter):
        return [r for r in self._rows("taken-receipts.jsonl") if r["letter"] == letter]

    def append(self, kind, rows):
        if not rows: return
        name = "read-receipts.jsonl" if kind == "read" else "taken-receipts.jsonl"
        with self.lock("receipts"):
            self.state.mkdir(parents=True, exist_ok=True)
            marker = self.state / "receipt-legacy.json"
            if not marker.exists():
                temporary = self.state / "receipt-legacy.tmp"
                temporary.write_text(json.dumps(self.legacy()), encoding="utf-8")
                _patiently(lambda: temporary.replace(marker))
            previous = self._rows(name)
            keys = {(r["id"], r["letter"], r["session_id"]) for r in previous}
            fresh = []
            for row in rows:
                key = row["id"], row["letter"], row["session_id"]
                if key not in keys: fresh.append(row); keys.add(key)
            if not fresh: return
            path = self.state / name
            # End an interrupted last line before appending a new valid record.
            if path.exists():
                with path.open("rb+") as raw:
                    content = raw.read()
                    if content and not content.endswith(b"\n"):
                        tail = content.rfind(b"\n") + 1
                        try:
                            json.loads(content[tail:])
                        except ValueError:
                            (self.state / (name + ".interrupted-" + uuid.uuid4().hex)).write_bytes(content[tail:])
                            raw.seek(tail); raw.truncate()
                        else:
                            raw.write(b"\n")
            with path.open("a", encoding="utf-8") as out:
                for row in fresh: out.write(json.dumps(row, ensure_ascii=False) + "\n")
                out.flush()
