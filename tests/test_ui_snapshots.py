"""Unit tests for the Phase 1 visual QA screenshot harness (tools/ui_snapshots.py)."""
from __future__ import annotations

import io
import json
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import ui_snapshots


class SnapshotFixtureTests(unittest.TestCase):
    def test_fixture_snapshot_structure_and_privacy(self):
        snap = ui_snapshots.build_fixture_snapshot(version="9.2.4")
        required = {
            "busDir",
            "readonly",
            "updater",
            "dispatcher",
            "agents",
            "shownAgents",
            "parties",
            "needs",
            "openAsks",
            "checklists",
            "claims",
            "tasks",
            "topics",
            "messages",
            "threads",
            "totalMessages",
            "runs",
            "doctor",
        }
        self.assertTrue(required.issubset(snap.keys()))
        self.assertEqual(snap["totalMessages"], len(snap["messages"]))

        names = {a["name"] for a in snap["agents"]}
        self.assertEqual(names, {"Ann", "Ben", "Sam"})
        states = {a["state"] for a in snap["agents"]}
        self.assertEqual(states, {"idle", "running", "paused"})
        self.assertTrue(any(n["badge"] == "APPROVAL" for n in snap["needs"]))
        self.assertTrue(any(m["kind"] == "handoff" and m["branch"] for m in snap["messages"]))
        self.assertTrue(any(m["kind"] == "mini" for m in snap["messages"]))

        serialized = json.dumps(snap)
        self.assertNotRegex(serialized, r"[A-Za-z]:\\Users\\")
        self.assertNotIn("D:\\", serialized)

    def test_fixture_renders_in_node_vm_for_every_theme(self):
        if shutil.which("node") is None:
            self.skipTest("node is not installed")

        snap = ui_snapshots.build_fixture_snapshot(version="9.2.4")
        node_script = r"""
const fs = require("fs");
const vm = require("vm");
const [htmlPath, jsPath, snapPath, theme] = process.argv.slice(-4);
const html = fs.readFileSync(htmlPath, "utf8");
const appCode = fs.readFileSync(jsPath, "utf8");
const snap = JSON.parse(fs.readFileSync(snapPath, "utf8"));

function makeClassList(initial = "") {
  const set = new Set(String(initial).split(/\s+/).filter(Boolean));
  return {
    add(...cls) { cls.filter(Boolean).forEach((c) => set.add(c)); },
    remove(...cls) { cls.filter(Boolean).forEach((c) => set.delete(c)); },
    toggle(c, force) {
      if (force === undefined) {
        if (set.has(c)) { set.delete(c); return false; }
        set.add(c); return true;
      }
      if (force) set.add(c); else set.delete(c);
      return Boolean(force);
    },
    contains(c) { return set.has(c); },
    toString() { return Array.from(set).join(" "); },
  };
}
function makeEl(id, tag = "div", cls = "", hidden = false) {
  let classList = makeClassList(cls);
  const styleProps = {};
  return {
    id, tagName: tag.toUpperCase(), hidden, disabled: false, checked: false,
    value: "", textContent: "", innerHTML: "", title: "", dataset: {},
    scrollTop: 0, scrollHeight: 0, clientHeight: 0,
    style: {
      setProperty(k, v) { styleProps[k] = String(v); },
      removeProperty(k) { delete styleProps[k]; },
      getPropertyValue(k) { return styleProps[k] || ""; },
    },
    get className() { return classList.toString(); },
    set className(v) { classList = makeClassList(v); },
    get classList() { return classList; },
    setAttribute() {}, getAttribute() { return ""; },
    addEventListener() {}, focus() {}, select() {}, scrollIntoView() {},
    querySelectorAll() { return []; }, querySelector() { return null; }, closest() { return null; },
  };
}
const elements = new Map();
const idRe = /<([a-z0-9]+)([^>]*\bid="([^"]+)"[^>]*)>/gi;
let m;
while ((m = idRe.exec(html)) !== null) {
  const clsMatch = /\bclass="([^"]*)"/i.exec(m[2]);
  elements.set(m[3], makeEl(m[3], m[1], clsMatch ? clsMatch[1] : "", /\bhidden\b/i.test(m[2])));
}
const document = {
  hidden: false,
  documentElement: { dataset: {} },
  getElementById(id) {
    if (!elements.has(id)) elements.set(id, makeEl(id));
    return elements.get(id);
  },
  querySelector() { return makeEl("q"); },
  querySelectorAll() { return []; },
  addEventListener() {},
};
const storage = new Map();
const localStorage = {
  getItem(k) { return storage.has(k) ? storage.get(k) : null; },
  setItem(k, v) { storage.set(k, String(v)); },
  removeItem(k) { storage.delete(k); },
};
const windowObj = {
  __STATIC_THEME__: theme,
  __STATIC_SNAPSHOT__: snap,
  addEventListener() {},
  removeEventListener() {},
};
const ctx = {
  window: windowObj, document, console, Intl, Date, Set, Map, Promise,
  Number, Math, JSON, String, Array, Object, Boolean, localStorage,
  setTimeout() { return 0; }, clearTimeout() {}, setInterval() { return 0; }, clearInterval() {},
};
ctx.globalThis = ctx;
vm.runInNewContext(appCode, ctx, { filename: "app.js" });

if (document.documentElement.dataset.theme !== theme) {
  throw new Error("theme mismatch: " + document.documentElement.dataset.theme);
}
const feedHtml = elements.get("message-feed").innerHTML;
const agentsHtml = elements.get("agent-grid").innerHTML;
const needsHtml = elements.get("needs-list").innerHTML;
if (!feedHtml.includes("five-theme headless snapshot harness")) throw new Error("missing feed item");
if (!agentsHtml.includes("Ann") || !agentsHtml.includes("Ben") || !agentsHtml.includes("Sam")) {
  throw new Error("missing agents");
}
if (!needsHtml.includes("Approve merge of PR #14")) throw new Error("missing needs item");
"""
        with tempfile.TemporaryDirectory() as tmp:
            script_path = Path(tmp) / "verify.js"
            snap_path = Path(tmp) / "snap.json"
            script_path.write_text(node_script, encoding="utf-8")
            snap_path.write_text(json.dumps(snap), encoding="utf-8")
            for theme in ui_snapshots.THEMES:
                proc = subprocess.run(
                    [
                        "node",
                        str(script_path),
                        str(ROOT / "ui" / "index.html"),
                        str(ROOT / "ui" / "app.js"),
                        str(snap_path),
                        theme,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=20,
                    check=False,
                )
                self.assertEqual(
                    proc.returncode,
                    0,
                    f"Node VM render failed for {theme}: {proc.stderr or proc.stdout}",
                )


class SnapshotHelpersTests(unittest.TestCase):
    def test_parse_viewport(self):
        self.assertEqual(ui_snapshots.parse_viewport("1600x960"), (1600, 960))
        self.assertEqual(ui_snapshots.parse_viewport(" 1280X800 "), (1280, 800))
        with self.assertRaises(ValueError):
            ui_snapshots.parse_viewport("wide")
        with self.assertRaises(ValueError):
            ui_snapshots.parse_viewport("100x100")

    def test_resolve_themes(self):
        self.assertEqual(ui_snapshots.resolve_themes("all"), list(ui_snapshots.THEMES))
        self.assertEqual(ui_snapshots.resolve_themes("light,xp,light"), ["light", "xp"])
        with self.assertRaises(ValueError):
            ui_snapshots.resolve_themes("light,not_a_theme")

    def test_inject_static_snapshot_escapes_script_close(self):
        html = '<html><body><script src="turnhub-ambient.js"></script><script src="app.js"></script></body></html>'
        snap = {"note": "</script><img src=x onerror=alert(1)>"}
        out = ui_snapshots.inject_static_snapshot(html, snap, theme="obsidian", project_name="SampleApp")
        self.assertIn('window.__STATIC_THEME__ = "obsidian";', out)
        self.assertIn("window.__STATIC_SNAPSHOT__ =", out)
        self.assertNotIn("</script><img", out)
        self.assertIn("<\\/script><img", out)
        self.assertLess(out.index("__STATIC_SNAPSHOT__"), out.index('src="turnhub-ambient.js"'))

        with self.assertRaises(ValueError):
            ui_snapshots.inject_static_snapshot(html, snap, theme="unknown")

    def test_read_png_dimensions(self):
        with tempfile.TemporaryDirectory() as tmp:
            png = Path(tmp) / "sample.png"
            ihdr = struct.pack(">I4sII", 13, b"IHDR", 1600, 960) + b"\x08\x06\x00\x00\x00" + b"\x00\x00\x00\x00"
            png.write_bytes(ui_snapshots.PNG_SIGNATURE + ihdr)
            self.assertEqual(ui_snapshots.read_png_dimensions(png), (1600, 960))

            bad = Path(tmp) / "bad.png"
            bad.write_bytes(b"not a png")
            with self.assertRaises(ValueError):
                ui_snapshots.read_png_dimensions(bad)

    def test_find_browser_explicit_and_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "chromium.exe"
            fake.write_bytes(b"")
            self.assertEqual(ui_snapshots.find_browser(explicit=str(fake)), fake)
            self.assertIsNone(ui_snapshots.find_browser(explicit=str(Path(tmp) / "missing.exe")))
            self.assertEqual(
                ui_snapshots.find_browser(env={"LATCHCREW_SNAPSHOT_BROWSER": str(fake)}),
                fake,
            )

    def test_snapshot_server_injects_theme_and_rejects_bad_theme(self):
        snap = ui_snapshots.build_fixture_snapshot(version="9.2.4")
        server, port = ui_snapshots._start_snapshot_server(ROOT / "ui", snap, "SampleApp")
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/index.html?theme=light", timeout=5) as resp:
                body = resp.read().decode("utf-8")
                self.assertEqual(resp.status, 200)
                self.assertIn('window.__STATIC_THEME__ = "light";', body)
                self.assertIn("SampleApp", body)

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/style.css", timeout=5) as resp:
                css = resp.read().decode("utf-8")
                self.assertEqual(resp.status, 200)
                self.assertIn(":root", css)

            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/index.html?theme=bogus", timeout=5)
            self.assertEqual(ctx.exception.code, 400)
        finally:
            server.shutdown()
            server.server_close()

    def test_cli_list_themes_and_missing_browser_error(self):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = ui_snapshots.main(["--list-themes"])
        self.assertEqual(rc, 0)
        self.assertEqual(out.getvalue().strip().splitlines(), list(ui_snapshots.THEMES))

        err = io.StringIO()
        with mock.patch.object(ui_snapshots, "find_browser", return_value=None), redirect_stderr(err):
            rc = ui_snapshots.main(["--themes", "light"])
        self.assertEqual(rc, 1)
        self.assertIn("No Chromium-based browser found", err.getvalue())


if __name__ == "__main__":
    unittest.main()
