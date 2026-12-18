#!/usr/bin/env python3
"""Tests for LatchCrew Setup left-to-right layout, polish, and responsive breakpoints."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SETUP_HTML = ROOT / "ui" / "setup.html"
SETUP_CSS = ROOT / "ui" / "setup.css"


class SetupLayoutUITests(unittest.TestCase):
    def test_summary_and_checklist_precede_main_step_in_dom(self):
        html = SETUP_HTML.read_text(encoding="utf-8")
        workspace_start = html.index('<main class="setup-workspace">')
        workspace_end = html.index("</main>", workspace_start)
        workspace = html[workspace_start:workspace_end]

        side_idx = workspace.index('<aside class="setup-side"')
        main_idx = workspace.index('<section class="setup-main"')
        self.assertLess(
            side_idx,
            main_idx,
            "Setup overview rail (.setup-side) must precede step content (.setup-main) for left-to-right order",
        )

        aside_html = workspace[side_idx:main_idx]
        self.assertIn("Setup Summary", aside_html)
        self.assertIn('id="sum-bus-dir"', aside_html)
        self.assertIn('id="sum-agents"', aside_html)
        self.assertIn("Preflight Checklist", aside_html)
        self.assertIn('id="preflight-list"', aside_html)

    def test_left_rail_grid_hidden_guard_and_responsive_rules(self):
        css = SETUP_CSS.read_text(encoding="utf-8")

        # Hidden guard keeps wizard footer buttons and step panels properly hidden
        self.assertRegex(
            css,
            r"\.setup-shell\s+\[hidden\][\s\S]*?display:\s*none\s*!important;",
            "setup.css must enforce display: none on [hidden] elements inside .setup-shell",
        )

        # Desktop workspace places fixed overview rail on the left and fluid step pane on the right
        self.assertRegex(
            css,
            r"\.setup-workspace\s*\{[^}]*grid-template-columns:\s*\d+px\s+minmax\(0,\s*1fr\);",
            "Desktop .setup-workspace must place the overview rail on the left",
        )

        # Neutral metadata color in Setup (overrides console error-colored .section-meta)
        self.assertRegex(
            css,
            r"\.setup-shell\s+\.section-meta\s*\{[^}]*color:\s*var\(--text-muted\);",
        )

        # Step panels space stacked cards cleanly
        self.assertRegex(
            css,
            r"\.step-panel\s*\{[^}]*display:\s*flex;[^}]*flex-direction:\s*column;[^}]*gap:\s*\d+px;",
        )

        # Compact desktop and narrow responsive breakpoints
        self.assertIn("@media (max-width: 1120px)", css)
        self.assertIn("@media (max-width: 900px)", css)
        self.assertIn("@media (max-width: 640px)", css)

        narrow_match = re.search(r"@media\s*\(max-width:\s*900px\)\s*\{([\s\S]*?)@media\s*\(max-width:\s*640px\)", css)
        self.assertIsNotNone(narrow_match, "Expected narrow layout block between 900px and 640px")
        narrow_block = narrow_match.group(1)
        self.assertIn("flex-direction: column;", narrow_block)
        self.assertIn("flex: 0 0 auto;", narrow_block)

        # Theme polish hooks preserved across themes
        for sel in (
            'html[data-theme="xp"] .stepper',
            'html[data-theme="light"] .stepper',
            'html[data-theme="mardi_gras"] .stepper',
            'html[data-theme="christmas"] .stepper',
            'html[data-theme="mardi_gras"] .setup-workspace',
            'html[data-theme="christmas"] .setup-workspace',
        ):
            self.assertIn(sel, css, f"missing theme polish selector: {sel}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
