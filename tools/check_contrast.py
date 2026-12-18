"""WCAG 2.1 AA contrast matrix verifier for LatchCrew themes.

Parses CSS custom properties directly from ``ui/style.css`` for all five themes
(``mardi_gras``, ``christmas``, ``obsidian``, ``light``, ``xp``), resolves
``var(...)`` references and alpha-composited soft chip backgrounds, and fails
with exit code 1 if any foreground/surface pair falls below WCAG 2.1 AA:

- Text & status text / primary button / soft chips / identity text & monograms: >= 4.5:1
- Non-text icons & status indicators: >= 3.0:1

Usage:
    python tools/check_contrast.py
    python tools/check_contrast.py --css ui/style.css --themes all
    python tools/check_contrast.py --json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CSS = ROOT / "ui" / "style.css"
THEMES: tuple[str, ...] = ("mardi_gras", "christmas", "obsidian", "light", "xp")

TEXT_MIN_RATIO = 4.5
ICON_MIN_RATIO = 3.0

SURFACES: tuple[str, ...] = ("--canvas", "--surface-1", "--surface-2", "--surface-3")
TEXT_FOREGROUNDS: tuple[str, ...] = (
    "--text-1",
    "--text-2",
    "--text-3",
    "--ok",
    "--warn",
    "--err",
    "--info",
    "--accent",
)
IDENTITY_TOKENS: tuple[str, ...] = (
    "--id-alder",
    "--id-sable",
    "--id-leo",
    "--id-copilot",
    "--id-grok",
    "--id-owner",
    "--id-system",
)
SOFT_CHIPS: tuple[tuple[str, str], ...] = (
    ("--ok", "--ok-bg"),
    ("--warn", "--warn-bg"),
    ("--err", "--err-bg"),
    ("--info", "--info-bg"),
    ("--accent", "--accent-bg"),
)
ICON_TOKENS: tuple[str, ...] = (
    "--ok",
    "--warn",
    "--err",
    "--info",
    "--accent",
    "--id-alder",
    "--id-sable",
    "--id-leo",
    "--id-copilot",
    "--id-grok",
    "--id-owner",
    "--id-system",
)

RGBA = tuple[int, int, int, float]
RGB = tuple[int, int, int]

_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_VAR_RE = re.compile(r"var\(\s*(--[a-zA-Z0-9_-]+)\s*(?:,\s*([^)]+))?\)")
_HEX_RE = re.compile(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_RGB_RE = re.compile(
    r"^rgba?\(\s*([0-9.]+)\s*,\s*([0-9.]+)\s*,\s*([0-9.]+)\s*(?:,\s*([0-9.]+%?)\s*)?\)$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ContrastCheck:
    theme: str
    category: str
    foreground: str
    background: str
    fg_hex: str
    bg_hex: str
    ratio: float
    threshold: float
    passed: bool


def parse_color(value: str) -> RGBA:
    """Parse hex or rgb()/rgba() into ``(r, g, b, alpha)``."""
    text = value.strip()
    m_hex = _HEX_RE.match(text)
    if m_hex:
        h = m_hex.group(1)
        if len(h) in (3, 4):
            r = int(h[0] * 2, 16)
            g = int(h[1] * 2, 16)
            b = int(h[2] * 2, 16)
            a = int(h[3] * 2, 16) / 255.0 if len(h) == 4 else 1.0
            return (r, g, b, a)
        r = int(h[0:2], 16)
        g = int(h[2:4], 16)
        b = int(h[4:6], 16)
        a = int(h[6:8], 16) / 255.0 if len(h) == 8 else 1.0
        return (r, g, b, a)

    m_rgb = _RGB_RE.match(text)
    if m_rgb:
        r = max(0, min(255, int(round(float(m_rgb.group(1))))))
        g = max(0, min(255, int(round(float(m_rgb.group(2))))))
        b = max(0, min(255, int(round(float(m_rgb.group(3))))))
        raw_a = m_rgb.group(4)
        if raw_a is None:
            a = 1.0
        elif raw_a.endswith("%"):
            a = float(raw_a[:-1]) / 100.0
        else:
            a = float(raw_a)
        a = max(0.0, min(1.0, a))
        return (r, g, b, a)

    raise ValueError(f"Unsupported CSS color value: {value!r}")


def composite_over(fg: RGBA, bg: RGB) -> RGB:
    """Alpha-composite ``fg`` over opaque ``bg``."""
    r, g, b, a = fg
    if a >= 0.9999:
        return (r, g, b)
    br, bgc, bb = bg
    return (
        int(round(r * a + br * (1.0 - a))),
        int(round(g * a + bgc * (1.0 - a))),
        int(round(b * a + bb * (1.0 - a))),
    )


def rgb_to_hex(rgb: RGB) -> str:
    return f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"


def relative_luminance(rgb: RGB) -> float:
    """Compute WCAG 2.1 relative luminance for an sRGB triple."""
    def channel(c: int) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast_ratio(fg: RGB, bg: RGB) -> float:
    """Compute WCAG 2.1 contrast ratio between two opaque sRGB colors."""
    l1 = relative_luminance(fg)
    l2 = relative_luminance(bg)
    lighter = max(l1, l2)
    darker = min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def _iter_top_level_blocks(css_text: str) -> Iterable[tuple[str, str]]:
    """Yield ``(selector, body)`` for top-level CSS rule blocks (skipping @media etc.)."""
    cleaned = _COMMENT_RE.sub("", css_text)
    i = 0
    n = len(cleaned)
    while i < n:
        brace = cleaned.find("{", i)
        if brace == -1:
            break
        selector = cleaned[i:brace].strip()
        depth = 1
        j = brace + 1
        while j < n and depth > 0:
            ch = cleaned[j]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            j += 1
        body = cleaned[brace + 1 : j - 1]
        i = j
        if selector.startswith("@"):
            continue
        yield selector, body


def _parse_custom_props(body: str) -> dict[str, str]:
    props: dict[str, str] = {}
    for decl in body.split(";"):
        if ":" not in decl:
            continue
        name, val = decl.split(":", 1)
        name = name.strip()
        val = val.strip()
        if name.startswith("--") and val:
            props[name] = val
    return props


def _selector_matches_root(sel: str) -> bool:
    return sel.strip() == ":root"


def _selector_theme_match(sel: str, theme: str) -> bool:
    norm = re.sub(r"\s+", "", sel.strip())
    return norm in (
        f'html[data-theme="{theme}"]',
        f"html[data-theme='{theme}']",
        f'[data-theme="{theme}"]',
        f"[data-theme='{theme}']",
    )


def extract_theme_tokens(css_text: str, themes: Iterable[str] = THEMES) -> dict[str, dict[str, str]]:
    """Extract resolved CSS custom property maps for each requested theme."""
    theme_list = list(themes)
    root_vars: dict[str, str] = {}
    theme_vars: dict[str, dict[str, str]] = {t: {} for t in theme_list}

    for selector_group, body in _iter_top_level_blocks(css_text):
        selectors = [s.strip() for s in selector_group.split(",") if s.strip()]
        props = _parse_custom_props(body)
        if not props:
            continue
        for sel in selectors:
            if _selector_matches_root(sel):
                root_vars.update(props)
            for theme in theme_list:
                if _selector_theme_match(sel, theme):
                    theme_vars[theme].update(props)

    resolved: dict[str, dict[str, str]] = {}
    for theme in theme_list:
        merged = dict(root_vars)
        merged.update(theme_vars[theme])
        resolved[theme] = {k: resolve_var(v, merged) for k, v in merged.items()}
    return resolved


def resolve_var(value: str, tokens: dict[str, str], _depth: int = 0) -> str:
    """Recursively expand ``var(--token)`` references."""
    if _depth > 12 or "var(" not in value:
        return value.strip()

    def repl(match: re.Match[str]) -> str:
        name = match.group(1)
        fallback = match.group(2)
        if name in tokens:
            return resolve_var(tokens[name], tokens, _depth + 1)
        if fallback is not None:
            return resolve_var(fallback.strip(), tokens, _depth + 1)
        return match.group(0)

    expanded = _VAR_RE.sub(repl, value)
    if expanded != value:
        return resolve_var(expanded, tokens, _depth + 1)
    return expanded.strip()


def _require_opaque_rgb(tokens: dict[str, str], name: str, theme: str) -> RGB:
    if name not in tokens:
        raise ValueError(f"Theme {theme!r} is missing required token {name}")
    r, g, b, a = parse_color(tokens[name])
    if a < 0.9999:
        raise ValueError(f"Theme {theme!r} token {name}={tokens[name]!r} must be opaque")
    return (r, g, b)


def audit_theme_contrast(theme: str, tokens: dict[str, str]) -> list[ContrastCheck]:
    """Evaluate the full WCAG 2.1 AA contrast matrix for one theme."""
    checks: list[ContrastCheck] = []
    surface_rgbs: dict[str, RGB] = {
        surf: _require_opaque_rgb(tokens, surf, theme) for surf in SURFACES
    }

    # 1. Text, status & theme accent foregrounds on all 4 surfaces (>= 4.5:1)
    for fg_name in TEXT_FOREGROUNDS:
        if fg_name not in tokens:
            raise ValueError(f"Theme {theme!r} is missing required token {fg_name}")
        fg_rgba = parse_color(tokens[fg_name])
        for surf_name, bg_rgb in surface_rgbs.items():
            fg_rgb = composite_over(fg_rgba, bg_rgb)
            ratio = contrast_ratio(fg_rgb, bg_rgb)
            checks.append(
                ContrastCheck(
                    theme=theme,
                    category="text",
                    foreground=fg_name,
                    background=surf_name,
                    fg_hex=rgb_to_hex(fg_rgb),
                    bg_hex=rgb_to_hex(bg_rgb),
                    ratio=ratio,
                    threshold=TEXT_MIN_RATIO,
                    passed=ratio >= TEXT_MIN_RATIO,
                )
            )

    # 2. Primary button text (--accent-on on --accent, >= 4.5:1)
    accent_rgb = _require_opaque_rgb(tokens, "--accent", theme)
    accent_on_rgb = _require_opaque_rgb(tokens, "--accent-on", theme)
    btn_ratio = contrast_ratio(accent_on_rgb, accent_rgb)
    checks.append(
        ContrastCheck(
            theme=theme,
            category="button",
            foreground="--accent-on",
            background="--accent",
            fg_hex=rgb_to_hex(accent_on_rgb),
            bg_hex=rgb_to_hex(accent_rgb),
            ratio=btn_ratio,
            threshold=TEXT_MIN_RATIO,
            passed=btn_ratio >= TEXT_MIN_RATIO,
        )
    )

    # 3. Soft chips (foreground on soft chip background over every surface, >= 4.5:1)
    for fg_name, bg_name in SOFT_CHIPS:
        if fg_name not in tokens or bg_name not in tokens:
            raise ValueError(f"Theme {theme!r} is missing soft-chip pair ({fg_name}, {bg_name})")
        fg_rgba = parse_color(tokens[fg_name])
        chip_rgba = parse_color(tokens[bg_name])
        if chip_rgba[3] >= 0.9999:
            chip_rgb = (chip_rgba[0], chip_rgba[1], chip_rgba[2])
            fg_rgb = composite_over(fg_rgba, chip_rgb)
            ratio = contrast_ratio(fg_rgb, chip_rgb)
            checks.append(
                ContrastCheck(
                    theme=theme,
                    category="soft-chip",
                    foreground=fg_name,
                    background=bg_name,
                    fg_hex=rgb_to_hex(fg_rgb),
                    bg_hex=rgb_to_hex(chip_rgb),
                    ratio=ratio,
                    threshold=TEXT_MIN_RATIO,
                    passed=ratio >= TEXT_MIN_RATIO,
                )
            )
        else:
            for surf_name, surf_rgb in surface_rgbs.items():
                chip_rgb = composite_over(chip_rgba, surf_rgb)
                fg_rgb = composite_over(fg_rgba, chip_rgb)
                ratio = contrast_ratio(fg_rgb, chip_rgb)
                checks.append(
                    ContrastCheck(
                        theme=theme,
                        category="soft-chip",
                        foreground=fg_name,
                        background=f"{bg_name}@{surf_name}",
                        fg_hex=rgb_to_hex(fg_rgb),
                        bg_hex=rgb_to_hex(chip_rgb),
                        ratio=ratio,
                        threshold=TEXT_MIN_RATIO,
                        passed=ratio >= TEXT_MIN_RATIO,
                    )
                )

    # 4. Agent identity colours: text on all surfaces & monogram text on badge (>= 4.5:1)
    monogram_on_rgb = _require_opaque_rgb(tokens, "--id-monogram-on", theme)
    for id_name in IDENTITY_TOKENS:
        id_rgb = _require_opaque_rgb(tokens, id_name, theme)
        for surf_name, bg_rgb in surface_rgbs.items():
            ratio = contrast_ratio(id_rgb, bg_rgb)
            checks.append(
                ContrastCheck(
                    theme=theme,
                    category="identity-text",
                    foreground=id_name,
                    background=surf_name,
                    fg_hex=rgb_to_hex(id_rgb),
                    bg_hex=rgb_to_hex(bg_rgb),
                    ratio=ratio,
                    threshold=TEXT_MIN_RATIO,
                    passed=ratio >= TEXT_MIN_RATIO,
                )
            )
        mono_ratio = contrast_ratio(monogram_on_rgb, id_rgb)
        checks.append(
            ContrastCheck(
                theme=theme,
                category="identity-monogram",
                foreground="--id-monogram-on",
                background=id_name,
                fg_hex=rgb_to_hex(monogram_on_rgb),
                bg_hex=rgb_to_hex(id_rgb),
                ratio=mono_ratio,
                threshold=TEXT_MIN_RATIO,
                passed=mono_ratio >= TEXT_MIN_RATIO,
            )
        )

    # 5. Non-text icons & status indicators (>= 3.0:1 on all 4 surfaces)
    for icon_name in ICON_TOKENS:
        icon_rgb = _require_opaque_rgb(tokens, icon_name, theme)
        for surf_name, bg_rgb in surface_rgbs.items():
            ratio = contrast_ratio(icon_rgb, bg_rgb)
            checks.append(
                ContrastCheck(
                    theme=theme,
                    category="icon",
                    foreground=icon_name,
                    background=surf_name,
                    fg_hex=rgb_to_hex(icon_rgb),
                    bg_hex=rgb_to_hex(bg_rgb),
                    ratio=ratio,
                    threshold=ICON_MIN_RATIO,
                    passed=ratio >= ICON_MIN_RATIO,
                )
            )

    return checks


def audit_css_text(css_text: str, themes: Iterable[str] = THEMES) -> list[ContrastCheck]:
    """Parse CSS text and return all contrast checks across the requested themes."""
    theme_tokens = extract_theme_tokens(css_text, themes=themes)
    all_checks: list[ContrastCheck] = []
    for theme in themes:
        all_checks.extend(audit_theme_contrast(theme, theme_tokens[theme]))
    return all_checks


def audit_css_file(css_path: Path = DEFAULT_CSS, themes: Iterable[str] = THEMES) -> list[ContrastCheck]:
    """Load ``css_path`` and audit all requested themes."""
    return audit_css_text(Path(css_path).read_text(encoding="utf-8"), themes=themes)


def _resolve_themes(spec: str) -> list[str]:
    parts = [p.strip() for p in spec.split(",") if p.strip()]
    if not parts or parts == ["all"]:
        return list(THEMES)
    out: list[str] = []
    for part in parts:
        if part == "all":
            return list(THEMES)
        if part not in THEMES:
            raise ValueError(f"Unknown theme {part!r}; expected one of {', '.join(THEMES)}")
        if part not in out:
            out.append(part)
    return out


def format_report(checks: list[ContrastCheck], quiet: bool = False) -> str:
    failures = [c for c in checks if not c.passed]
    lines: list[str] = []
    if not quiet:
        by_theme: dict[str, list[ContrastCheck]] = {}
        for c in checks:
            by_theme.setdefault(c.theme, []).append(c)
        for theme, items in by_theme.items():
            min_text = min((c.ratio for c in items if c.threshold >= TEXT_MIN_RATIO), default=0.0)
            min_icon = min((c.ratio for c in items if c.category == "icon"), default=0.0)
            bad = sum(1 for c in items if not c.passed)
            status = "PASS" if bad == 0 else f"FAIL ({bad})"
            lines.append(
                f"[{status}] {theme:<11} checks={len(items):3d}  min_text={min_text:5.2f}:1  min_icon={min_icon:5.2f}:1"
            )
    if failures:
        lines.append("")
        lines.append("Contrast failures:")
        for c in failures:
            lines.append(
                f"  FAIL {c.theme} [{c.category}] {c.foreground} ({c.fg_hex}) on {c.background} ({c.bg_hex}): "
                f"{c.ratio:.2f}:1 < {c.threshold:.1f}:1"
            )
    else:
        lines.append(
            f"OK: all {len(checks)} contrast checks passed "
            f"(>= {TEXT_MIN_RATIO:.1f}:1 text, >= {ICON_MIN_RATIO:.1f}:1 icons)."
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify LatchCrew WCAG 2.1 AA contrast matrix.")
    parser.add_argument("--css", type=Path, default=DEFAULT_CSS, help="Path to stylesheet (default: ui/style.css)")
    parser.add_argument("--themes", default="all", help="Comma-separated theme IDs or 'all'")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    parser.add_argument("--quiet", action="store_true", help="Print only summary and failures")
    args = parser.parse_args(argv)

    try:
        themes = _resolve_themes(args.themes)
        checks = audit_css_file(args.css, themes=themes)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    failures = [c for c in checks if not c.passed]
    if args.as_json:
        payload = {
            "ok": len(failures) == 0,
            "total": len(checks),
            "failed": len(failures),
            "checks": [asdict(c) for c in checks],
        }
        print(json.dumps(payload, indent=2))
    else:
        print(format_report(checks, quiet=args.quiet))

    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
