#!/usr/bin/env python3
"""Recognise a provider's usage-limit or sign-in failure in what a headless run printed.
Runs print plenty of other people's text (source code, CI logs), so only lines that look like the CLI's own error count:
an error event in a JSON stream, an ERROR line at the end of a plain log, or, if the run failed, its last few lines."""
import json, re, time
from datetime import datetime, timedelta, timezone

LIMIT = re.compile(r"usage limit|rate.?limit|quota|hit your limit|limit reached|try again (at|in) |resource.?exhausted|too many requests", re.I)
AUTH = re.compile(r"\bsign(ed)? ?(in|out)\b|unauthori[sz]ed|\blog(ged)? ?in\b|/login\b|authenticat|invalid api key|token (has )?expired", re.I)
ERROR_LINE = re.compile(r"^\W*(error|fatal|api error|stream error)\b", re.I)
FALLBACK, LONGEST, MARGIN = 3600, 8 * 86400, 60   # unparseable reset: 1 h; longer than any real window: not believed

def events(text):
    """(strict, loose) candidate lines. strict ones are clearly the CLI reporting its own failure."""
    strict, plain = [], []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("===== "): continue
        ev = None
        if line.startswith("{"):
            try: ev = json.loads(line)
            except ValueError: pass
        if not isinstance(ev, dict): plain.append(line); continue
        info = ev.get("rate_limit_info")
        if ev.get("type") == "rate_limit_event" and isinstance(info, dict) and info.get("status") == "rejected":
            strict.append(f"usage limit reached|{info.get('resetsAt') or ''}")
        res = ev.get("result")
        if ev.get("type") == "result" and (ev.get("is_error") or str(ev.get("subtype", "success")) != "success"):
            strict.append(str(res or ev.get("errors") or ev.get("error") or ""))
        elif ev.get("type") in ("error", "turn.failed"):
            strict.append(json.dumps(ev.get("error") or ev.get("message") or "", ensure_ascii=False))
        elif ev.get("event") == "error": strict.append(json.dumps(ev, ensure_ascii=False))
        elif ev.get("event") == "result" and isinstance(res, dict) and str(res.get("status", "SUCCESS")).upper() not in ("SUCCESS", "DONE", "OK", "COMPLETED"):
            strict.append(json.dumps(res, ensure_ascii=False))
    strict += [l for l in plain[-25:] if ERROR_LINE.match(l)]
    return strict, plain[-10:]

def find(text, code, now=None):
    """(kind, until, line) if the run was refused: kind limit (until = epoch seconds) or auth (until None); else None."""
    now = now or time.time()
    strict, tail = events(text)
    lines = strict + (tail if code else [])
    limited = [l for l in lines if LIMIT.search(l)]
    if limited:
        known = [(l, r) for l, r in ((l, reset_time(l, now)) for l in limited) if r]
        line, until = known[0] if known else (limited[0], now + FALLBACK)
        return "limit", until, line
    for l in lines:
        if AUTH.search(l): return "auth", None, l
    return None

MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
CLOCK = r"(?P<h>\d{1,2})(?::(?P<m>\d\d)(?::\d\d)?)?\s*(?P<ap>[ap]\.?m\.?)?"
DATE = r"(?:(?P<mon>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? (?P<d>\d{1,2})(?:st|nd|rd|th)?(?:,? (?P<y>20\d\d))?,?\s*(?:at )?)?"
AT = re.compile(r"(?:try again(?: at)?|resets?(?: at| on)?|resets? time:?|until)\s+(?:at )?" + DATE + CLOCK, re.I)
IN = re.compile(r"(?:try again|resets?)\s+(?:in|after)\s+((?:\d+(?:\.\d+)?\s*(?:days?|d|hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)[\s,]*(?:and )?)+)", re.I)
UNIT = {"d": 86400, "h": 3600, "m": 60, "s": 1}

def reset_time(line, now=None):
    """When the line says the limit ends, as epoch seconds (plus a small margin), or None."""
    now = now or time.time()
    t = _reset(line, now)
    return t + MARGIN if t and now < t <= now + LONGEST else None

def _reset(line, now):
    m = re.search(r"(?:\||resetsAt\D{0,4})(\d{10})(?!\d)", line)
    if m: return int(m.group(1))
    m = re.search(r"\b(20\d\d-\d\d-\d\d)[T ](\d\d:\d\d(?::\d\d)?)(?:\.\d+)?\s*(Z|[+-]\d\d:\d\d)?", line)
    if m:
        z = "+00:00" if m.group(3) == "Z" else m.group(3) or ""
        try: return datetime.fromisoformat(f"{m.group(1)}T{m.group(2)}{z}").timestamp()
        except ValueError: return None
    m = IN.search(line)
    if m: return now + sum(float(n) * UNIT[u[0].lower()] for n, u in re.findall(r"(\d+(?:\.\d+)?)\s*([a-z]+)", m.group(1), re.I) if u[0].lower() in UNIT)
    m = AT.search(line)
    if not m: return None
    g = m.groupdict()
    if not (g["m"] or g["ap"]): return None   # a bare number isn't a time
    h, mi = int(g["h"]), int(g["m"] or 0)
    if g["ap"]: h = h % 12 + (12 if g["ap"][0].lower() == "p" else 0)
    tz = timezone.utc if re.match(r"\s*\(?(UTC|GMT|Z)\b", line[m.end():], re.I) else None
    n = datetime.fromtimestamp(now, tz)
    try:
        if g["mon"]:
            t = n.replace(year=int(g["y"] or n.year), month=MONTHS[g["mon"].lower()], day=int(g["d"]), hour=h, minute=mi, second=0, microsecond=0)
            if not g["y"] and t < n - timedelta(days=60): t = t.replace(year=t.year + 1)   # "Jan 2" seen in December
        else:
            t = n.replace(hour=h, minute=mi, second=0, microsecond=0)
            if t <= n: t += timedelta(days=1)
    except ValueError: return None
    return t.timestamp()

def local(until):
    """Local clock time for people: 1:23 AM, with the date if it isn't today."""
    if not until: return "?"
    t = datetime.fromtimestamp(until)
    s = t.strftime("%I:%M %p").lstrip("0")
    return s if t.date() == datetime.now().date() else t.strftime("%b ") + f"{t.day}, {s}"
