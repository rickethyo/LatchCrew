"""Unit tests for the Phase 1 visual QA screenshot harness (tools/ui_snapshots.py)."""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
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
            self.assertIsNone(
                ui_snapshots.find_browser(explicit="", env={"LATCHCREW_SNAPSHOT_BROWSER": str(fake)})
            )
            self.assertIsNone(
                ui_snapshots.find_browser(explicit=tmp, env={"LATCHCREW_SNAPSHOT_BROWSER": str(fake)})
            )
            self.assertEqual(
                ui_snapshots.find_browser(env={"LATCHCREW_SNAPSHOT_BROWSER": str(fake)}),
                fake,
            )

    def test_snapshot_server_injects_theme_and_rejects_bad_theme(self):
        snap = ui_snapshots.build_fixture_snapshot(version="9.2.4")
        server, port = ui_snapshots._start_snapshot_server(ROOT / "ui", snap, "SampleApp")
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/index.html?theme=light&token=tok1", timeout=5) as resp:
                body = resp.read().decode("utf-8")
                self.assertEqual(resp.status, 200)
                self.assertIn('window.__STATIC_THEME__ = "light";', body)
                self.assertIn("window.__SNAPSHOT_ERRORS__", body)
                self.assertIn("/__snapshot_status?token=tok1", body)
                self.assertIn("SampleApp", body)

            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/__snapshot_status?token=tok1",
                data=json.dumps({"ok": True, "theme": "light", "errors": []}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 204)
            self.assertEqual(
                ui_snapshots._get_render_report(server, "tok1"),
                {"ok": True, "theme": "light", "errors": []},
            )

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

    def test_validate_snapshot_rejects_empty_and_malformed_fixtures(self):
        valid = ui_snapshots.build_fixture_snapshot(version="9.2.4")
        self.assertIs(ui_snapshots.validate_snapshot(valid), valid)

        empty_bus = {
            "busDir": "/sample/empty",
            "readonly": False,
            "dispatcher": {"running": False, "paused": False, "warn": ""},
            "agents": [],
            "needs": [],
            "openAsks": [],
            "checklists": [],
            "claims": [],
            "tasks": [],
            "topics": [],
            "messages": [],
            "threads": [],
            "totalMessages": 0,
            "runs": {},
        }
        self.assertIs(ui_snapshots.validate_snapshot(empty_bus), empty_bus)

        with self.assertRaisesRegex(ValueError, "missing required keys"):
            ui_snapshots.validate_snapshot({})

        with self.assertRaisesRegex(ValueError, "expected a JSON object"):
            ui_snapshots.validate_snapshot([])

        bad_types = dict(empty_bus, agents="not-a-list", totalMessages=True)
        with self.assertRaisesRegex(ValueError, "invalid field types"):
            ui_snapshots.validate_snapshot(bad_types)

        bad_open_ask = dict(empty_bus, openAsks=[{"id": "A1"}])
        with self.assertRaisesRegex(ValueError, "openAsks\\[0\\]"):
            ui_snapshots.validate_snapshot(bad_open_ask)

        bad_checklist = dict(empty_bus, checklists=[{"slug": "x"}])
        with self.assertRaisesRegex(ValueError, "checklists\\[0\\]"):
            ui_snapshots.validate_snapshot(bad_checklist)

        bad_claim = dict(empty_bus, claims=[{"slug": "x"}])
        with self.assertRaisesRegex(ValueError, "claims\\[0\\]"):
            ui_snapshots.validate_snapshot(bad_claim)

        bad_thread = dict(empty_bus, threads=[{"id": "R1"}])
        with self.assertRaisesRegex(ValueError, "threads\\[0\\]"):
            ui_snapshots.validate_snapshot(bad_thread)

        bad_runs = dict(empty_bus, runs={"A": ["not-an-object"]})
        with self.assertRaisesRegex(ValueError, "runs\\['A'\\]"):
            ui_snapshots.validate_snapshot(bad_runs)

    @staticmethod
    def _sample_png_bytes(width: int = 1600, height: int = 960) -> bytes:
        ihdr = struct.pack(">I4sII", 13, b"IHDR", width, height) + b"\x08\x06\x00\x00\x00" + b"\x00\x00\x00\x00"
        return ui_snapshots.PNG_SIGNATURE + ihdr

    def test_capture_theme_resolves_relative_out_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_browser = tmp_path / "msedge.exe"
            fake_browser.write_bytes(b"")
            orig_cwd = Path.cwd()
            seen_cmds: list[list[str]] = []

            def fake_run(cmd, **kwargs):
                seen_cmds.append(list(cmd))
                shot_arg = next(a for a in cmd if a.startswith("--screenshot="))
                shot_path = Path(shot_arg.split("=", 1)[1])
                self.assertTrue(shot_path.is_absolute(), f"Expected absolute screenshot path, got {shot_path}")
                shot_path.write_bytes(self._sample_png_bytes())
                return subprocess.CompletedProcess(cmd, 0, "", "")

            try:
                os.chdir(tmp_path)
                rel_out = Path("dist") / "rel-out" / "light.png"
                with mock.patch.object(ui_snapshots.subprocess, "run", side_effect=fake_run):
                    dims = ui_snapshots.capture_theme(
                        fake_browser,
                        url="http://127.0.0.1:12345/index.html?theme=light",
                        out_path=rel_out,
                    )
                self.assertEqual(dims, (1600, 960))
                self.assertEqual(len(seen_cmds), 1)
                self.assertTrue((tmp_path / rel_out).is_file())
            finally:
                os.chdir(orig_cwd)

    def test_cli_relative_out_resolves_absolute_path_and_verifies_render(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_browser = tmp_path / "msedge.exe"
            fake_browser.write_bytes(b"")
            orig_cwd = Path.cwd()
            seen_screenshots: list[Path] = []

            def fake_run(cmd, **kwargs):
                shot_arg = next(a for a in cmd if a.startswith("--screenshot="))
                shot_path = Path(shot_arg.split("=", 1)[1])
                seen_screenshots.append(shot_path)
                url = cmd[-1]
                parsed = urllib.parse.urlsplit(url)
                token = urllib.parse.parse_qs(parsed.query)["token"][0]
                status_url = f"{parsed.scheme}://{parsed.netloc}/__snapshot_status?token={urllib.parse.quote(token)}"
                req = urllib.request.Request(
                    status_url,
                    data=json.dumps({"ok": True, "theme": "light", "errors": []}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    self.assertEqual(resp.status, 204)
                shot_path.write_bytes(self._sample_png_bytes())
                return subprocess.CompletedProcess(cmd, 0, "", "")

            out = io.StringIO()
            err = io.StringIO()
            try:
                os.chdir(tmp_path)
                with (
                    mock.patch.object(ui_snapshots.subprocess, "run", side_effect=fake_run),
                    redirect_stdout(out),
                    redirect_stderr(err),
                ):
                    rc = ui_snapshots.main(
                        ["--out", "dist/g81-relative", "--themes", "light", "--browser", str(fake_browser)]
                    )
            finally:
                os.chdir(orig_cwd)

            self.assertEqual(rc, 0, err.getvalue())
            self.assertEqual(len(seen_screenshots), 1)
            self.assertTrue(seen_screenshots[0].is_absolute())
            expected = (tmp_path / "dist" / "g81-relative" / "light.png").resolve()
            self.assertEqual(seen_screenshots[0], expected)
            self.assertTrue(expected.is_file())
            self.assertIn(str(expected), out.getvalue())

    def test_capture_theme_and_capture_all_fail_when_render_check_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_browser = tmp_path / "msedge.exe"
            fake_browser.write_bytes(b"")

            def fake_write_png(cmd, **kwargs):
                shot_arg = next(a for a in cmd if a.startswith("--screenshot="))
                Path(shot_arg.split("=", 1)[1]).write_bytes(self._sample_png_bytes())
                return subprocess.CompletedProcess(cmd, 0, "", "")

            out_png = tmp_path / "failed.png"
            with mock.patch.object(ui_snapshots.subprocess, "run", side_effect=fake_write_png):
                with self.assertRaisesRegex(RuntimeError, "Loading messages"):
                    ui_snapshots.capture_theme(
                        fake_browser,
                        url="http://127.0.0.1:12345/index.html?theme=light",
                        out_path=out_png,
                        render_check=lambda: {"ok": False, "errors": ["Feed did not finish rendering (Loading messages…)"]},
                    )
            self.assertFalse(out_png.exists())

            out_missing = tmp_path / "missing_report.png"
            with mock.patch.object(ui_snapshots.subprocess, "run", side_effect=fake_write_png):
                with self.assertRaisesRegex(RuntimeError, "did not report"):
                    ui_snapshots.capture_theme(
                        fake_browser,
                        url="http://127.0.0.1:12345/index.html?theme=light",
                        out_path=out_missing,
                        render_check=lambda: None,
                    )
            self.assertFalse(out_missing.exists())

            def fake_run_with_js_error(cmd, **kwargs):
                shot_arg = next(a for a in cmd if a.startswith("--screenshot="))
                Path(shot_arg.split("=", 1)[1]).write_bytes(self._sample_png_bytes())
                url = cmd[-1]
                parsed = urllib.parse.urlsplit(url)
                token = urllib.parse.parse_qs(parsed.query)["token"][0]
                status_url = f"{parsed.scheme}://{parsed.netloc}/__snapshot_status?token={urllib.parse.quote(token)}"
                req = urllib.request.Request(
                    status_url,
                    data=json.dumps({"ok": False, "theme": "", "errors": ["Uncaught ReferenceError: boom"]}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5):
                    pass
                return subprocess.CompletedProcess(cmd, 0, "", "")

            out_dir = tmp_path / "out_err"
            with mock.patch.object(ui_snapshots.subprocess, "run", side_effect=fake_run_with_js_error):
                with self.assertRaisesRegex(RuntimeError, "Uncaught ReferenceError: boom"):
                    ui_snapshots.capture_all(out_dir=out_dir, themes=["light"], browser=fake_browser)
            self.assertFalse((out_dir / "light.png").exists())

    @staticmethod
    def _extract_inline_scripts(html: str) -> list[str]:
        return [
            m.group(1)
            for m in re.finditer(r"<script>\s*(.*?)\s*</script>", html, flags=re.DOTALL | re.IGNORECASE)
        ]

    def _run_injected_probe_in_node(
        self,
        rendered_html: str,
        scenario: dict,
        runner=None,
    ) -> dict:
        scripts = self._extract_inline_scripts(rendered_html)
        self.assertGreaterEqual(len(scripts), 2, "Expected bootstrap and probe inline scripts")
        bootstrap_js, probe_js = scripts[0], scripts[-1]

        runner_js = r"""
const fs = require("fs");
const vm = require("vm");
const [bootPath, probePath, scenPath] = process.argv.slice(-3);
const bootCode = fs.readFileSync(bootPath, "utf8");
const probeCode = fs.readFileSync(probePath, "utf8");
const scen = JSON.parse(fs.readFileSync(scenPath, "utf8"));

const listeners = { error: [], load: [], DOMContentLoaded: [], unhandledrejection: [] };
const sentPayloads = [];

const rootEl = { dataset: { theme: scen.actualTheme } };
const shellEl = { id: "", className: "app-shell" };
const ambientEl = { id: "turnhub-ambient-canvas", hidden: Boolean(scen.ambientHidden) };
const byId = {
  "project-chip-name": { textContent: "" },
  "feed-count": { textContent: scen.feedCountText ?? "5 messages" },
  "bus-path": { textContent: scen.busPathText ?? "/sample/latchcrew" },
  "disp-label": { textContent: scen.dispText ?? "Dispatcher running" },
  "agent-grid": { children: [{}, {}, {}] },
  "message-feed": { children: [{}] },
  "turnhub-ambient-canvas": ambientEl,
};

const styleLinks = (scen.styleLinks || []).map((item) => ({
  tagName: "LINK",
  href: item.href || "",
  sheet: item.sheet === undefined ? null : item.sheet,
  getAttribute(name) {
    return name === "href" ? (item.href || "") : "";
  },
}));

const document = {
  readyState: "complete",
  documentElement: rootEl,
  getElementById(id) {
    return Object.prototype.hasOwnProperty.call(byId, id) ? byId[id] : null;
  },
  querySelector(sel) {
    if (sel === ".app-shell") return scen.hasShell === false ? null : shellEl;
    return null;
  },
  querySelectorAll(sel) {
    if (sel === 'link[rel~="stylesheet"]') return styleLinks;
    return [];
  },
};

class FakeXHR {
  open(method, url) { this._url = url; }
  setRequestHeader() {}
  send(body) { sentPayloads.push(JSON.parse(body)); }
}

const windowObj = {
  addEventListener(type, fn, capture) {
    if (!listeners[type]) listeners[type] = [];
    listeners[type].push({ fn, capture: Boolean(capture) });
  },
  getComputedStyle(el) {
    if (el === rootEl) {
      return {
        getPropertyValue(prop) {
          return prop === "--canvas" ? (scen.canvasVar ?? "") : "";
        },
      };
    }
    if (el === shellEl) return { display: scen.shellDisplay ?? "block" };
    if (el === ambientEl) return { position: scen.ambientPosition ?? "static" };
    return { getPropertyValue() { return ""; } };
  },
};

const ctx = {
  window: windowObj,
  document,
  localStorage: { clear() {} },
  XMLHttpRequest: FakeXHR,
  Array,
  String,
  JSON,
  Boolean,
  Object,
  RegExp,
  setTimeout(fn) { fn(); return 0; },
};
ctx.globalThis = ctx;

vm.runInNewContext(bootCode, ctx, { filename: "bootstrap.js" });

if (scen.resourceError) {
  const errTarget = {
    tagName: scen.resourceError.tagName,
    href: scen.resourceError.href || "",
    src: scen.resourceError.src || "",
    getAttribute(name) {
      if (name === "href") return scen.resourceError.href || "";
      if (name === "src") return scen.resourceError.src || "";
      return "";
    },
  };
  for (const entry of listeners.error) {
    if (entry.capture) {
      entry.fn({ target: errTarget });
    }
  }
}

vm.runInNewContext(probeCode, ctx, { filename: "probe.js" });
if (sentPayloads.length !== 1) {
  throw new Error("Expected exactly 1 probe report, got " + sentPayloads.length);
}
process.stdout.write(JSON.stringify(sentPayloads[0]));
"""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            runner_path = tmp_path / "runner.js"
            boot_path = tmp_path / "bootstrap.js"
            probe_path = tmp_path / "probe.js"
            scen_path = tmp_path / "scenario.json"
            runner_path.write_text(runner_js, encoding="utf-8")
            boot_path.write_text(bootstrap_js, encoding="utf-8")
            probe_path.write_text(probe_js, encoding="utf-8")
            scen_path.write_text(json.dumps(scenario), encoding="utf-8")
            run_fn = subprocess.run if runner is None else runner
            proc = run_fn(
                ["node", str(runner_path), str(boot_path), str(probe_path), str(scen_path)],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"Node probe runner failed: {proc.stderr or proc.stdout}")
            return json.loads(proc.stdout)

    def test_render_probe_checks_stylesheet_and_computed_styles_in_node_vm(self):
        if shutil.which("node") is None:
            self.skipTest("node is not installed")

        html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
        snap = ui_snapshots.build_fixture_snapshot(version="9.2.4")
        rendered = ui_snapshots.inject_static_snapshot(
            html,
            snap,
            theme="light",
            project_name="SampleApp",
            status_url="/__snapshot_status?token=tok-css",
        )

        healthy = self._run_injected_probe_in_node(
            rendered,
            {
                "actualTheme": "light",
                "styleLinks": [{"href": "style.css", "sheet": {"cssRules": [{}]}}],
                "canvasVar": "#F3F3F3",
                "shellDisplay": "flex",
                "ambientPosition": "fixed",
            },
        )
        self.assertTrue(healthy["ok"], healthy)
        self.assertTrue(healthy["mainStylesheetLoaded"])
        self.assertEqual(healthy["errors"], [])

        missing_sheet = self._run_injected_probe_in_node(
            rendered,
            {
                "actualTheme": "light",
                "styleLinks": [{"href": "style.css", "sheet": None}],
                "canvasVar": "",
                "shellDisplay": "block",
                "ambientPosition": "static",
            },
        )
        self.assertFalse(missing_sheet["ok"])
        self.assertFalse(missing_sheet["mainStylesheetLoaded"])
        self.assertTrue(any("Stylesheet failed to load (style.css)" in e for e in missing_sheet["errors"]))
        self.assertTrue(any("--canvas" in e for e in missing_sheet["errors"]))
        self.assertTrue(any(".app-shell" in e for e in missing_sheet["errors"]))
        self.assertTrue(any("#turnhub-ambient-canvas" in e for e in missing_sheet["errors"]))

        empty_sheet = self._run_injected_probe_in_node(
            rendered,
            {
                "actualTheme": "light",
                "styleLinks": [{"href": "style.css", "sheet": {"cssRules": []}}],
                "canvasVar": "",
                "shellDisplay": "block",
                "ambientPosition": "static",
            },
        )
        self.assertFalse(empty_sheet["ok"])
        self.assertTrue(any("Stylesheet failed to load (style.css)" in e for e in empty_sheet["errors"]))

        unapplied_styles = self._run_injected_probe_in_node(
            rendered,
            {
                "actualTheme": "light",
                "styleLinks": [{"href": "style.css", "sheet": {"cssRules": [{}]}}],
                "canvasVar": "",
                "shellDisplay": "block",
                "ambientPosition": "static",
            },
        )
        self.assertFalse(unapplied_styles["ok"])
        self.assertTrue(any("--canvas" in e for e in unapplied_styles["errors"]))

        missing_link = self._run_injected_probe_in_node(
            rendered,
            {
                "actualTheme": "light",
                "styleLinks": [],
                "canvasVar": "#F3F3F3",
                "shellDisplay": "flex",
                "ambientPosition": "fixed",
            },
        )
        self.assertFalse(missing_link["ok"])
        self.assertTrue(any("Main stylesheet link (style.css) is missing" in e for e in missing_link["errors"]))

        resource_err = self._run_injected_probe_in_node(
            rendered,
            {
                "actualTheme": "light",
                "styleLinks": [{"href": "style.css", "sheet": {"cssRules": [{}]}}],
                "canvasVar": "#F3F3F3",
                "shellDisplay": "flex",
                "ambientPosition": "fixed",
                "resourceError": {"tagName": "LINK", "href": "style.css"},
            },
        )
        self.assertFalse(resource_err["ok"])
        self.assertTrue(any("Failed to load <link> resource (style.css)" in e for e in resource_err["errors"]))

    def test_capture_all_missing_stylesheet_fails_and_cleans_up_png(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            scratch_ui = tmp_path / "ui"
            shutil.copytree(ROOT / "ui", scratch_ui)
            (scratch_ui / "style.css").unlink()

            out_dir = tmp_path / "out"
            out_dir.mkdir(parents=True, exist_ok=True)
            stale_png = out_dir / "light.png"
            stale_png.write_bytes(self._sample_png_bytes())

            fake_browser = tmp_path / "msedge.exe"
            fake_browser.write_bytes(b"")
            seen_css_status: list[int] = []
            real_subprocess_run = subprocess.run

            def fake_browser_run(cmd, **kwargs):
                shot_arg = next(a for a in cmd if a.startswith("--screenshot="))
                shot_path = Path(shot_arg.split("=", 1)[1])
                url = cmd[-1]
                parsed = urllib.parse.urlsplit(url)
                token = urllib.parse.parse_qs(parsed.query)["token"][0]
                origin = f"{parsed.scheme}://{parsed.netloc}"

                with urllib.request.urlopen(url, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    rendered_html = resp.read().decode("utf-8")
                self.assertIn("style\\.css", rendered_html)
                self.assertIn("--canvas", rendered_html)

                try:
                    urllib.request.urlopen(f"{origin}/style.css", timeout=5)
                    seen_css_status.append(200)
                except urllib.error.HTTPError as exc:
                    seen_css_status.append(exc.code)

                if shutil.which("node") is not None:
                    report = self._run_injected_probe_in_node(
                        rendered_html,
                        {
                            "actualTheme": "light",
                            "styleLinks": [{"href": "style.css", "sheet": None}],
                            "canvasVar": "",
                            "shellDisplay": "block",
                            "ambientPosition": "static",
                            "resourceError": {"tagName": "LINK", "href": "style.css"},
                        },
                        runner=real_subprocess_run,
                    )
                else:
                    report = {
                        "ok": False,
                        "theme": "light",
                        "mainStylesheetLoaded": False,
                        "errors": ["Stylesheet failed to load (style.css)"],
                    }

                status_url = f"{origin}/__snapshot_status?token={urllib.parse.quote(token)}"
                req = urllib.request.Request(
                    status_url,
                    data=json.dumps(report).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    self.assertEqual(resp.status, 204)

                shot_path.write_bytes(self._sample_png_bytes())
                return subprocess.CompletedProcess(cmd, 0, "", "")

            with mock.patch.object(ui_snapshots.subprocess, "run", side_effect=fake_browser_run):
                with self.assertRaisesRegex(RuntimeError, r"Stylesheet failed to load \(style\.css\)"):
                    ui_snapshots.capture_all(
                        out_dir=out_dir,
                        themes=["light"],
                        ui_dir=scratch_ui,
                        browser=fake_browser,
                    )

            self.assertEqual(seen_css_status, [404])
            self.assertFalse(stale_png.exists(), "Failed snapshot PNG must be cleaned up")

    def test_cli_rejects_empty_and_invalid_fixture(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            empty_fixture = tmp_path / "empty.json"
            empty_fixture.write_text("{}", encoding="utf-8")

            err = io.StringIO()
            with mock.patch.object(ui_snapshots, "capture_all") as mock_capture, redirect_stderr(err):
                rc = ui_snapshots.main(["--themes", "light", "--fixture", str(empty_fixture)])
            self.assertEqual(rc, 1)
            self.assertIn("Invalid snapshot fixture", err.getvalue())
            mock_capture.assert_not_called()

            bad_json = tmp_path / "broken.json"
            bad_json.write_text("{not json", encoding="utf-8")
            err = io.StringIO()
            with mock.patch.object(ui_snapshots, "capture_all") as mock_capture, redirect_stderr(err):
                rc = ui_snapshots.main(["--themes", "light", "--fixture", str(bad_json)])
            self.assertEqual(rc, 1)
            self.assertIn("Invalid JSON", err.getvalue())
            mock_capture.assert_not_called()

            err = io.StringIO()
            with mock.patch.object(ui_snapshots, "capture_all") as mock_capture, redirect_stderr(err):
                rc = ui_snapshots.main(["--themes", "light", "--fixture", str(tmp_path / "missing.json")])
            self.assertEqual(rc, 1)
            self.assertIn("Fixture file not found", err.getvalue())
            mock_capture.assert_not_called()

    def test_cli_rejects_invalid_explicit_browser_even_with_autodiscovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            autodiscovered = tmp_path / "msedge.exe"
            autodiscovered.write_bytes(b"")
            missing_browser = tmp_path / "does-not-exist.exe"

            with mock.patch.dict(os.environ, {"LATCHCREW_SNAPSHOT_BROWSER": str(autodiscovered)}):
                self.assertEqual(ui_snapshots.find_browser(), autodiscovered)

                for bad_value in (str(missing_browser), "", tmp):
                    err = io.StringIO()
                    with mock.patch.object(ui_snapshots, "capture_all") as mock_capture, redirect_stderr(err):
                        rc = ui_snapshots.main(["--themes", "light", "--browser", bad_value])
                    self.assertEqual(rc, 1, f"Expected exit 1 for --browser {bad_value!r}")
                    self.assertIn("Explicit --browser path", err.getvalue())
                    mock_capture.assert_not_called()

                with self.assertRaisesRegex(FileNotFoundError, "Specified browser path"):
                    ui_snapshots.capture_all(out_dir=tmp_path / "out", themes=["light"], browser=missing_browser)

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

    def test_relative_one_component_browser_override_launches_exact_validated_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            exe_name = Path(sys.executable).name
            scratch_exe = tmp_path / exe_name
            scratch_exe.write_bytes(b"")
            expected_abs = Path(os.path.abspath(scratch_exe))
            orig_cwd = Path.cwd()
            seen_cmds: list[list[str]] = []

            def fake_run(cmd, **kwargs):
                seen_cmds.append(list(cmd))
                shot_arg = next(a for a in cmd if a.startswith("--screenshot="))
                shot_path = Path(shot_arg.split("=", 1)[1])
                url = cmd[-1]
                parsed = urllib.parse.urlsplit(url)
                qs = urllib.parse.parse_qs(parsed.query)
                if "token" in qs:
                    token = qs["token"][0]
                    status_url = f"{parsed.scheme}://{parsed.netloc}/__snapshot_status?token={urllib.parse.quote(token)}"
                    req = urllib.request.Request(
                        status_url,
                        data=json.dumps({"ok": True, "theme": "light", "errors": []}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        self.assertEqual(resp.status, 204)
                shot_path.write_bytes(self._sample_png_bytes())
                return subprocess.CompletedProcess(cmd, 0, "", "")

            try:
                os.chdir(tmp_path)
                for override in (f"./{exe_name}", exe_name):
                    found = ui_snapshots.find_browser(explicit=override)
                    self.assertEqual(found, expected_abs)
                    self.assertTrue(found is not None and found.is_absolute())

                env_found = ui_snapshots.find_browser(
                    env={"LATCHCREW_SNAPSHOT_BROWSER": f"./{exe_name}"}
                )
                self.assertEqual(env_found, expected_abs)
                self.assertTrue(env_found is not None and env_found.is_absolute())

                # Verify OS process launch targets the validated scratch file instead of the parent Python binary.
                with self.assertRaises(OSError):
                    subprocess.run([str(found), "--version"], capture_output=True, text=True, timeout=5, check=False)

                with mock.patch.object(ui_snapshots.subprocess, "run", side_effect=fake_run):
                    ui_snapshots.capture_theme(
                        Path(f"./{exe_name}"),
                        url="http://127.0.0.1:12345/index.html?theme=light",
                        out_path=Path("direct") / "light.png",
                    )
                self.assertEqual(seen_cmds[-1][0], str(expected_abs))

                out = io.StringIO()
                err = io.StringIO()
                with (
                    mock.patch.object(ui_snapshots.subprocess, "run", side_effect=fake_run),
                    redirect_stdout(out),
                    redirect_stderr(err),
                ):
                    rc = ui_snapshots.main(
                        ["--out", "cli-out", "--themes", "light", "--browser", f"./{exe_name}"]
                    )
                self.assertEqual(rc, 0, err.getvalue())
                self.assertEqual(seen_cmds[-1][0], str(expected_abs))
            finally:
                os.chdir(orig_cwd)

    def test_capture_theme_resolves_parent_only_and_handles_symlink_and_dir_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_browser = tmp_path / "msedge.exe"
            fake_browser.write_bytes(b"")
            out_dir = tmp_path / "out"
            out_dir.mkdir(parents=True, exist_ok=True)
            resolved_dir = out_dir.resolve()
            expected_shot = resolved_dir / "light.png"

            with self.assertRaisesRegex(ValueError, "must name a file"):
                ui_snapshots._resolve_output_path(Path("."))
            with self.assertRaisesRegex(ValueError, "must name a file"):
                ui_snapshots._resolve_output_path(out_dir / "..")

            existing_dir_out = out_dir / "as_dir"
            existing_dir_out.mkdir()
            with self.assertRaises(IsADirectoryError):
                ui_snapshots.capture_theme(
                    fake_browser,
                    url="http://127.0.0.1:12345/index.html?theme=light",
                    out_path=existing_dir_out,
                )

            # Even where OS symlinks are denied, verify capture_theme keeps the final filename literal
            # and unlinks a dangling symlink (is_symlink() True, exists() False) before launching the browser.
            unlinked: list[Path] = []
            seen_shots: list[Path] = []
            orig_is_symlink = Path.is_symlink
            orig_unlink = Path.unlink
            orig_resolve = Path.resolve
            symlink_present = {"active": True}

            def fake_resolve(path_self, *args, **kwargs):
                if path_self == out_dir / "light.png" or path_self == expected_shot:
                    raise AssertionError("capture_theme must not resolve the final screenshot filename")
                return orig_resolve(path_self, *args, **kwargs)

            def fake_is_symlink(path_self):
                if path_self == expected_shot and symlink_present["active"]:
                    return True
                return orig_is_symlink(path_self)

            def fake_unlink(path_self, *args, **kwargs):
                if path_self == expected_shot and symlink_present["active"]:
                    symlink_present["active"] = False
                    unlinked.append(path_self)
                    return
                return orig_unlink(path_self, *args, **kwargs)

            def fake_run(cmd, **kwargs):
                shot_arg = next(a for a in cmd if a.startswith("--screenshot="))
                shot_path = Path(shot_arg.split("=", 1)[1])
                seen_shots.append(shot_path)
                shot_path.write_bytes(self._sample_png_bytes())
                return subprocess.CompletedProcess(cmd, 0, "", "")

            with (
                mock.patch.object(Path, "resolve", autospec=True, side_effect=fake_resolve),
                mock.patch.object(Path, "is_symlink", autospec=True, side_effect=fake_is_symlink),
                mock.patch.object(Path, "unlink", autospec=True, side_effect=fake_unlink),
                mock.patch.object(ui_snapshots.subprocess, "run", side_effect=fake_run),
            ):
                dims = ui_snapshots.capture_theme(
                    fake_browser,
                    url="http://127.0.0.1:12345/index.html?theme=light",
                    out_path=out_dir / "light.png",
                )

            self.assertEqual(dims, (1600, 960))
            self.assertEqual(unlinked, [expected_shot])
            self.assertEqual(seen_shots, [expected_shot])
            self.assertTrue(expected_shot.is_file())

    def test_capture_theme_preserves_target_of_existing_screenshot_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            outside_dir = tmp_path / "outside"
            outside_dir.mkdir(parents=True, exist_ok=True)
            out_dir = tmp_path / "out"
            out_dir.mkdir(parents=True, exist_ok=True)

            target = outside_dir / "keep.png"
            sentinel = b"KEEP_OUTSIDE_TARGET_INTACT"
            target.write_bytes(sentinel)
            link_path = out_dir / "light.png"
            try:
                os.symlink(target, link_path)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"file symlinks are not supported in this environment: {exc}")

            dangling_target = outside_dir / "never_created.png"
            dangling_link = out_dir / "dark.png"
            os.symlink(dangling_target, dangling_link)

            fake_browser = tmp_path / "msedge.exe"
            fake_browser.write_bytes(b"")
            seen_shots: list[Path] = []

            def fake_run(cmd, **kwargs):
                shot_arg = next(a for a in cmd if a.startswith("--screenshot="))
                shot_path = Path(shot_arg.split("=", 1)[1])
                seen_shots.append(shot_path)
                shot_path.write_bytes(self._sample_png_bytes())
                return subprocess.CompletedProcess(cmd, 0, "", "")

            with mock.patch.object(ui_snapshots.subprocess, "run", side_effect=fake_run):
                dims_light = ui_snapshots.capture_theme(
                    fake_browser,
                    url="http://127.0.0.1:12345/index.html?theme=light",
                    out_path=link_path,
                )
                dims_dark = ui_snapshots.capture_theme(
                    fake_browser,
                    url="http://127.0.0.1:12345/index.html?theme=dark",
                    out_path=dangling_link,
                )

            self.assertEqual(dims_light, (1600, 960))
            self.assertEqual(dims_dark, (1600, 960))
            self.assertEqual(seen_shots, [out_dir.resolve() / "light.png", out_dir.resolve() / "dark.png"])
            self.assertTrue(target.exists())
            self.assertEqual(target.read_bytes(), sentinel)
            self.assertFalse(link_path.is_symlink())
            self.assertTrue(link_path.is_file())
            self.assertFalse(dangling_target.exists())
            self.assertFalse(dangling_link.is_symlink())
            self.assertTrue(dangling_link.is_file())

            # Also verify a failed render check after replacing a symlink does not touch the original target.
            link_path.unlink()
            os.symlink(target, link_path)
            with mock.patch.object(ui_snapshots.subprocess, "run", side_effect=fake_run):
                with self.assertRaisesRegex(RuntimeError, "boom"):
                    ui_snapshots.capture_theme(
                        fake_browser,
                        url="http://127.0.0.1:12345/index.html?theme=light",
                        out_path=link_path,
                        render_check=lambda: {"ok": False, "errors": ["boom"]},
                    )
            self.assertTrue(target.exists())
            self.assertEqual(target.read_bytes(), sentinel)
            self.assertFalse(link_path.exists())
            self.assertFalse(link_path.is_symlink())


if __name__ == "__main__":
    unittest.main()
