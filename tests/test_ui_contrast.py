"""Tests for LatchCrew 10 Phase 2 content tokens, WCAG AA contrast audit,
identity colours, G80 fixes, and default-off ambient particles.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UI_DIR = ROOT / "ui"
STYLE_CSS = UI_DIR / "style.css"
INDEX_HTML = UI_DIR / "index.html"
APP_JS = UI_DIR / "app.js"
AMBIENT_JS = UI_DIR / "turnhub-ambient.js"
CONTRAST_SCRIPT = ROOT / "tools" / "check_contrast.py"

sys.path.insert(0, str(ROOT / "tools"))
import check_contrast  # noqa: E402


class ContrastMatrixTests(unittest.TestCase):
    def test_all_five_themes_pass_wcag_aa_contrast_matrix(self) -> None:
        checks = check_contrast.audit_css_file(STYLE_CSS)
        self.assertGreater(len(checks), 200)
        failures = [c for c in checks if not c.passed]
        if failures:
            details = "\n".join(
                f"{c.theme} [{c.category}] {c.foreground} ({c.fg_hex}) on {c.background} ({c.bg_hex}) "
                f"= {c.ratio:.2f}:1 < {c.threshold:.1f}:1"
                for c in failures
            )
            self.fail(f"WCAG AA contrast matrix failures:\n{details}")

    def test_shared_dark_and_light_content_surfaces_match_design(self) -> None:
        tokens = check_contrast.extract_theme_tokens(STYLE_CSS.read_text(encoding="utf-8"))
        for dark_theme in ("mardi_gras", "christmas", "obsidian"):
            t = tokens[dark_theme]
            self.assertEqual(t["--surface-1"].upper(), "#18131F")
            self.assertEqual(t["--surface-2"].upper(), "#1F1928")
            self.assertEqual(t["--surface-3"].upper(), "#282132")
            self.assertEqual(t["--text-1"].upper(), "#F1EDF6")
            self.assertEqual(t["--text-2"].upper(), "#C3BCCF")
            self.assertEqual(t["--text-3"].upper(), "#9A93A8")
            self.assertEqual(t["--ok"].upper(), "#4CD68C")
            self.assertEqual(t["--warn"].upper(), "#FFB454")
            self.assertEqual(t["--err"].upper(), "#FF6B66")
            self.assertEqual(t["--info"].upper(), "#8CBBFF")
            self.assertEqual(t["--id-alder"].upper(), "#FF8A65")
            self.assertEqual(t["--id-owner"].upper(), "#E9E4F0")

        for light_theme in ("light",):
            t = tokens[light_theme]
            self.assertEqual(t["--canvas"].upper(), "#F4F2F7")
            self.assertEqual(t["--surface-1"].upper(), "#FFFFFF")
            self.assertEqual(t["--surface-2"].upper(), "#FBFAFD")
            self.assertEqual(t["--surface-3"].upper(), "#EFECF4")
            self.assertEqual(t["--text-1"].upper(), "#1C1724")
            self.assertEqual(t["--text-2"].upper(), "#4A4356")
            self.assertEqual(t["--text-3"].upper(), "#6B6478")
            self.assertEqual(t["--ok"].upper(), "#0F6E3C")
            self.assertEqual(t["--warn"].upper(), "#8F4E00")
            self.assertEqual(t["--err"].upper(), "#C8302B")
            self.assertEqual(t["--info"].upper(), "#2A62C9")
            # G80 light monogram fix: white text on identity badges
            self.assertEqual(t["--id-monogram-on"].upper(), "#FFFFFF")

        # XP is a Luna dialog theme, not Mica Light with a blue header.
        xp = tokens["xp"]
        self.assertEqual(xp["--canvas"].upper(), "#ECE9D8")
        self.assertEqual(xp["--surface-1"].upper(), "#FFFFFF")
        self.assertEqual(xp["--surface-3"].upper(), "#E4E1D0")
        self.assertIn("Tahoma", xp["--sans"])
        self.assertEqual(xp["--r-md"], "3px")

    def test_identity_colours_are_distinct_from_status_colours(self) -> None:
        tokens = check_contrast.extract_theme_tokens(STYLE_CSS.read_text(encoding="utf-8"))
        for theme in check_contrast.THEMES:
            t = tokens[theme]
            status_hexes = {t[k].upper() for k in ("--ok", "--warn", "--err")}
            for id_tok in ("--id-alder", "--id-sable", "--id-leo", "--id-copilot", "--id-grok", "--id-owner"):
                self.assertNotIn(
                    t[id_tok].upper(),
                    status_hexes,
                    f"{theme}: identity token {id_tok} ({t[id_tok]}) must not match a status colour",
                )

    def test_contrast_script_cli_succeeds_on_real_stylesheet(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(CONTRAST_SCRIPT), "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(data["failed"], 0)
        self.assertGreater(data["total"], 200)

    def test_contrast_script_fails_on_low_contrast_css(self) -> None:
        bad_css = STYLE_CSS.read_text(encoding="utf-8").replace("--text-3: #9A93A8;", "--text-3: #44404C;")
        with tempfile.TemporaryDirectory() as tmp:
            bad_path = Path(tmp) / "bad.css"
            bad_path.write_text(bad_css, encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(CONTRAST_SCRIPT), "--css", str(bad_path), "--themes", "mardi_gras"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 1, "Expected contrast failure to return non-zero exit code")
            self.assertIn("FAIL mardi_gras", proc.stdout)
            self.assertIn("--text-3", proc.stdout)

    def test_alpha_compositing_and_icon_threshold_behavior(self) -> None:
        # 50% white over black is ~#808080
        blended = check_contrast.composite_over((255, 255, 255, 0.5), (0, 0, 0))
        self.assertEqual(blended, (128, 128, 128))
        # Black on white is 21:1
        self.assertAlmostEqual(check_contrast.contrast_ratio((0, 0, 0), (255, 255, 255)), 21.0, places=2)


class Phase2VisualRulesTests(unittest.TestCase):
    def test_ticks_sheen_and_nested_borders_removed_and_g80_rules_present(self) -> None:
        css = STYLE_CSS.read_text(encoding="utf-8")
        # Type scale starts with Segoe UI Variable Text
        self.assertIn('--sans: "Segoe UI Variable Text"', css)
        # Corner ticks, sheen, and eyebrow rules are suppressed on content surfaces
        self.assertIn("html[data-theme] .panel-block::after", css)
        self.assertIn("background-image: none;", css)
        # G80 fixes: monogram text token + min-width: 0 on seat/rail containers
        self.assertIn("color: var(--id-monogram-on);", css)
        self.assertIn(".seat > div,", css)
        self.assertIn("min-width: 0;", css)
        # 2 px ambient topbar rule exists
        self.assertIn("background: var(--amb-rule);", css)

    def test_ambient_particles_toggle_defaults_off_in_markup_and_scripts(self) -> None:
        html = INDEX_HTML.read_text(encoding="utf-8")
        self.assertIn('id="ambient-particles-toggle"', html)
        # Checkbox must NOT be checked by default
        toggle_line = next(line for line in html.splitlines() if 'id="ambient-particles-toggle"' in line)
        self.assertNotIn("checked", toggle_line)

        ambient_js = AMBIENT_JS.read_text(encoding="utf-8")
        self.assertIn("let particlesEnabled = false;", ambient_js)
        self.assertIn("setParticles", ambient_js)
        self.assertIn("getParticles", ambient_js)
        # Graphite Dark (obsidian) has no ambient backdrop
        self.assertIn('theme === "obsidian"', ambient_js)

    def test_ambient_particles_and_identity_tokens_in_node_vm(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not available")
        script = r"""
const fs = require("fs");
const vm = require("vm");
const [ambientPath, appPath, htmlPath] = process.argv.slice(-3);
const ambientCode = fs.readFileSync(ambientPath, "utf8");
const appCode = fs.readFileSync(appPath, "utf8");
const html = fs.readFileSync(htmlPath, "utf8");

// 1. Verify turnhub-ambient.js defaults particles OFF and supports setParticles()
const canvases = new Map();
const ambDoc = {
  hidden: false,
  getElementById(id) {
    if (!canvases.has(id)) {
      canvases.set(id, {
        id,
        hidden: false,
        width: 0,
        height: 0,
        getBoundingClientRect() { return { width: 1200, height: 22 }; },
        getContext() {
          return {
            setTransform() {}, clearRect() {}, fillRect() {}, beginPath() {},
            arc() {}, moveTo() {}, lineTo() {}, quadraticCurveTo() {}, bezierCurveTo() {},
            closePath() {}, fill() {}, stroke() {}, save() {}, restore() {},
            translate() {}, rotate() {}, rect() {}, roundRect() {},
            createRadialGradient() { return { addColorStop() {} }; },
            createLinearGradient() { return { addColorStop() {} }; },
          };
        },
      });
    }
    return canvases.get(id);
  },
  addEventListener() {},
};
const ambWin = {
  innerWidth: 1600,
  innerHeight: 960,
  devicePixelRatio: 1,
  performance: { now: () => 1000 },
  matchMedia: () => ({ matches: false }),
  addEventListener() {},
  requestAnimationFrame: () => 1,
  cancelAnimationFrame() {},
};
vm.runInNewContext(ambientCode, { window: ambWin, document: ambDoc, Math, Date });
if (ambWin.TurnHubAmbient.getParticles() !== false) {
  throw new Error("Expected TurnHubAmbient.getParticles() to default to false");
}
ambWin.TurnHubAmbient.setTheme("obsidian");
if (canvases.get("turnhub-ambient-canvas").hidden !== true) {
  throw new Error("Expected Graphite Dark (obsidian) to hide ambient backdrop canvas");
}
ambWin.TurnHubAmbient.setTheme("mardi_gras");
ambWin.TurnHubAmbient.setParticles(true);
if (ambWin.TurnHubAmbient.getParticles() !== true) {
  throw new Error("Expected setParticles(true) to enable particles");
}

// 2. Verify app.js maps known letters to CSS identity tokens var(--id-*)
if (!appCode.includes('A: "var(--id-alder)"') || !appCode.includes('R: "var(--id-owner)"')) {
  throw new Error("Expected PARTY_COLOR_TOKEN to map A..R to var(--id-*) tokens");
}
if (!html.includes('id="ambient-particles-toggle"')) {
  throw new Error("Missing #ambient-particles-toggle in index.html");
}
console.log("OK");
"""
        proc = subprocess.run(
            [node, "-e", script, str(AMBIENT_JS), str(APP_JS), str(INDEX_HTML)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
