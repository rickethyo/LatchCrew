"""LatchCrew terminal console theme tokens — "LatchCrew Slate" (Owner: Gemini, V7-SPEC section 3).

Pure Rich style constants (no textual or rich imports) aligned with busui.tcss surfaces:
  canvas  #0E1117  |  surface  #161B22  |  panel  #1F2630

Every foreground/background pair is mathematically verified to meet WCAG 2.1 AA (>= 4.5:1;
most pairs >= 7.0:1 AAA). Every participant pairs a distinct colour-blind-safe hue with a
single-cell BMP geometric glyph safe in Windows Terminal fonts.
"""

# Base text hierarchy (replaces raw ANSI "dim" which fails WCAG AA on dark terminals)
TEXT = "#F0F4F8"
BODY = "#C9D4E0"
MUTED = "#94A3B8"

# Semantic status text styles (on #161B22 surface / #0E1117 canvas)
WARN = "bold #FBBF24"
ERROR = "bold #FCA5A5"
OK = "bold #4ADE80"
NOTE = "#FCD34D"

# Participant identities: colour-blind-safe palette + single-cell BMP geometric icons
import os as _os
import party_names as _party
_NAMES = _party.load(_os.path.dirname(_os.path.abspath(__file__)))

AGENT_STYLE = {
    _NAMES["A"]: "#F59E0B",
    _NAMES["S"]: "#38BDF8",
    _NAMES["G"]: "#C084FC",
    _NAMES["P"]: "#F472B6",
    _NAMES["X"]: "#E5E7EB",
    _NAMES["R"]: "#4ADE80",
    "Dispatcher": "#94A3B8",
}

AGENT_ICON = {
    _NAMES["A"]: "◆",
    _NAMES["S"]: "▲",
    _NAMES["G"]: "●",
    _NAMES["P"]: "■",
    _NAMES["X"]: "✚",
    _NAMES["R"]: "★",
    "Dispatcher": "◇",
}

# Message kind badges: (label, rich_style)
KIND = {
    "ask": ("ASK", "bold #0E1117 on #FBBF24"),
    "approve": ("APPROVED", "bold #0E1117 on #4ADE80"),
    "done": ("DONE", "bold #A7F3D0 on #14352A"),
    "handoff": ("HANDOFF", "bold #0E1117 on #C084FC"),
    "mini": ("MINI HANDOFF", "#C084FC"),
    "fyi": ("FYI", "#94A3B8"),
}

REVOKED_STYLE = "bold #FEF2F2 on #B91C1C"

# Agent state & session pills
PILL = {
    "running": "bold #0E1117 on #4ADE80",
    "seen": "bold #A7F3D0 on #14352A",
    "idle": "bold #7DD3FC on #172B3A",
    "offline": "bold #CBD5E1 on #26303D",
    "finished": "bold #A7F3D0 on #14352A",
    "limited": "bold #0E1117 on #FBBF24",
    "paused": "bold #0E1117 on #FBBF24",
    "signed_out": "bold #FEF2F2 on #B91C1C",
    "blocked": "bold #FEF2F2 on #B91C1C",
    "remote": "bold #E9D5FF on #3B1F54",
    "cli": "bold #CBD5E1 on #26303D",
}

# Headless run log styles
RUN = {
    "banner": "bold #F0F4F8 on #1F2630",
    "text": "#E2E8F0",
    "tool": "#FCD34D",
    "tool_arrow": "bold #60A5FA",
    "result": "#94A3B8",
    "finished": "bold #4ADE80",
}
