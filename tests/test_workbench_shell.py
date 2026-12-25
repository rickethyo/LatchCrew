"""Tests for LatchCrew 10 Phase 3 Workbench shell layout.

Verifies the five-zone shell markup (top bar, left crew rail, work column tabs,
right inspector, bottom status strip), responsive CSS breakpoints, and real
ui/app.js shell behavior in a Node VM using generic Ann/Ben/Sam fixtures.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UI_DIR = ROOT / "ui"
INDEX_HTML = UI_DIR / "index.html"
APP_JS = UI_DIR / "app.js"
STYLE_CSS = UI_DIR / "style.css"


NODE_SHELL_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");

const [htmlPath, jsPath] = process.argv.slice(-2);
const html = fs.readFileSync(htmlPath, "utf8");
const appCode = fs.readFileSync(jsPath, "utf8");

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

function makeEl(id, tag = "div", cls = "", hidden = false, extraAttrs = {}) {
  const listeners = {};
  const attrs = { ...extraAttrs };
  const styleProps = {};
  let classList = makeClassList(cls);
  const el = {
    id,
    tagName: tag.toUpperCase(),
    hidden,
    disabled: false,
    checked: false,
    value: "",
    textContent: "",
    innerHTML: "",
    title: "",
    dataset: {},
    scrollTop: 0,
    scrollHeight: 0,
    clientHeight: 0,
    style: {
      setProperty(k, v) { styleProps[k] = String(v); },
      removeProperty(k) { delete styleProps[k]; },
      getPropertyValue(k) { return styleProps[k] || ""; },
    },
    get className() { return classList.toString(); },
    set className(v) { classList = makeClassList(v); },
    get classList() { return classList; },
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return attrs[k]; },
    addEventListener(ev, fn) { (listeners[ev] = listeners[ev] || []).push(fn); },
    dispatch(ev, extra = {}) {
      const event = { target: el, preventDefault() {}, stopPropagation() {}, ...extra };
      for (const fn of (listeners[ev] || [])) fn(event);
    },
    click() {
      if (el.disabled) return;
      el.dispatch("click");
    },
    focus() {},
    select() {},
    scrollIntoView() {},
    querySelectorAll() { return []; },
    querySelector() { return null; },
    closest() { return null; },
  };
  return el;
}

const elements = new Map();
const idRe = /<([a-z0-9]+)([^>]*\bid="([^"]+)"[^>]*)>/gi;
let m;
while ((m = idRe.exec(html)) !== null) {
  const tag = m[1];
  const attrs = m[2];
  const id = m[3];
  const clsMatch = /\bclass="([^"]*)"/i.exec(attrs);
  const isHidden = /\bhidden\b/i.test(attrs);
  const el = makeEl(id, tag, clsMatch ? clsMatch[1] : "", isHidden);
  if (/\bchecked\b/i.test(attrs)) el.checked = true;
  const closeMatch = /\bdata-close="([^"]*)"/i.exec(attrs);
  if (closeMatch) el.dataset.close = closeMatch[1];
  elements.set(id, el);
}

// Create interactive tab buttons for #work-tabs and #side-tabs so click handlers bind
const workTabBtns = ["overview", "flow", "work", "runs", "releases"].map((tab) => {
  const btn = makeEl(`work-tab-${tab}`, "button", tab === "overview" ? "work-tab active" : "work-tab");
  btn.dataset.workTab = tab;
  return btn;
});
elements.get("work-tabs").querySelectorAll = (sel) => (sel.includes("work-tab") ? workTabBtns : []);

const sideTabBtns = ["asks", "lists", "tasks"].map((tab) => {
  const btn = makeEl(`side-tab-${tab}`, "button", tab === "asks" ? "seg-tab active" : "seg-tab");
  btn.dataset.tab = tab;
  return btn;
});
elements.get("side-tabs").querySelectorAll = (sel) => (sel.includes("seg-tab") ? sideTabBtns : []);

const docListeners = {};
const document = {
  hidden: false,
  documentElement: { dataset: {} },
  getElementById(id) {
    if (!elements.has(id)) elements.set(id, makeEl(id));
    return elements.get(id);
  },
  querySelector(sel) {
    if (sel === ".quick-bar") return makeEl("quick-bar");
    return null;
  },
  querySelectorAll(sel) {
    if (sel === ".modal-backdrop") {
      return ["detail-modal", "reply-modal", "approve-modal", "settings-modal", "update-modal", "usage-modal", "palette-modal"]
        .map((id) => elements.get(id)).filter(Boolean);
    }
    return [];
  },
  addEventListener(ev, fn) { (docListeners[ev] = docListeners[ev] || []).push(fn); },
};

const storage = new Map();
const localStorage = {
  getItem(k) { return storage.has(k) ? storage.get(k) : null; },
  setItem(k, v) { storage.set(k, String(v)); },
  removeItem(k) { storage.delete(k); },
};

const nowIso = new Date().toISOString();
const syncMsg1 = {
  id: "R10", frm: "Owner", letter: "R", color: "#22C55E", icon: "★", session: "",
  to: ["all"], topic: "sync", kind: "fyi", when: nowIso, timeShort: "14:01:00", dateShort: "12-18 14:01",
  re: [], closes: [], waiting: [], subject: "Started Sync All Repos; clean checkouts may move",
  body: "", isOpenAsk: false, isRevoked: false, isChatApprove: false,
  branch: "", commit: "", tests: "", purpose: "", receipts: [], taken: [], needsTake: false,
};
const syncMsg2 = { ...syncMsg1, id: "R11", timeShort: "14:15:00", dateShort: "12-18 14:15" };
const askMsg = {
  id: "R12", frm: "Owner", letter: "R", color: "#22C55E", icon: "★", session: "",
  to: ["Ben"], topic: "shell", kind: "ask", when: nowIso, timeShort: "14:20:00", dateShort: "12-18 14:20",
  re: [], closes: [], waiting: ["Ben"], subject: "Build workbench shell layout",
  body: "Keep all existing features accessible.", isOpenAsk: true, isRevoked: false, isChatApprove: false,
  branch: "", commit: "", tests: "", purpose: "", receipts: [], taken: [], needsTake: false,
};

const snap = {
  busDir: "/sample/latchcrew",
  readonly: false,
  version: "9.3.0",
  updater: {
    phase: "current",
    configured: true,
    currentVersion: "9.3.0",
    latestVersion: "9.3.0",
    updateAvailable: false,
    progress: { percent: null },
  },
  shownAgents: ["A", "S", "G"],
  parties: {
    A: { icon: "◆", color: "#F59E0B", name: "Ann" },
    S: { icon: "▲", color: "#38BDF8", name: "Ben" },
    G: { icon: "●", color: "#A78BFA", name: "Sam" },
    R: { icon: "★", color: "#22C55E", name: "Owner" },
  },
  dispatcher: { running: true, paused: false, warn: "" },
  agents: [
    {
      letter: "A", name: "Ann", role: "Claude", icon: "◆", color: "#F59E0B",
      running: false, state: "idle", stateLabel: "IDLE", session: "cli", status: "Ready",
      branchStatus: { branch: "claude/main", ahead: 0, behind: 0, result: "LEVEL", checkedAt: nowIso },
      usage: {
        status: "ok",
        primary: { id: "5h", name: "5h", label: "5h", remainingPct: 76, usedPct: 24 },
        buckets: [{ id: "5h", name: "5h", label: "5h", remainingPct: 76, usedPct: 24 }],
        runCap: { used: 2, limit: 12, timeoutMinutes: 30, reached: false },
        cooldown: { active: false },
      },
    },
    {
      letter: "S", name: "Ben", role: "Codex", icon: "▲", color: "#38BDF8",
      running: true, state: "running", stateLabel: "RUNNING", session: "cli", status: "Running shell tests",
      branchStatus: { branch: "codex/main", ahead: 2, behind: 0, result: "AHEAD", checkedAt: nowIso },
      usage: {
        status: "ok",
        primary: { id: "5h", name: "5h", label: "5h", remainingPct: 35, usedPct: 65 },
        buckets: [{ id: "5h", name: "5h", label: "5h", remainingPct: 35, usedPct: 65 }],
        runCap: { used: 3, limit: 12, timeoutMinutes: 30, reached: false },
        cooldown: { active: false },
      },
    },
    {
      letter: "G", name: "Sam", role: "Antigravity", icon: "●", color: "#A78BFA",
      running: false, state: "paused", stateLabel: "LIMITED", session: "cli",
      status: "Waiting", alert: "Limited until 10:30 PM", alertKind: "limit",
      branchStatus: { branch: "gemini/main", ahead: 1, behind: 2, result: "AHEAD", checkedAt: nowIso },
      usage: {
        status: "ok",
        primary: { id: "5h", name: "5h", label: "5h", remainingPct: 0, usedPct: 100 },
        buckets: [{ id: "5h", name: "5h", label: "5h", remainingPct: 0, usedPct: 100 }],
        runCap: { used: 12, limit: 12, timeoutMinutes: 30, reached: true },
        cooldown: { active: true, kind: "limit", untilLocal: "10:30 PM" },
      },
    },
  ],
  needs: [],
  openAsks: [],
  checklists: [],
  claims: [],
  tasks: [],
  topics: ["sync", "shell"],
  messages: [syncMsg1, syncMsg2, askMsg],
  threads: [
    { id: "R12", root: askMsg, messages: [askMsg], reply_count: 0, open_count: 1, unread_count: 0, latest_when: nowIso },
  ],
  workItems: [
    {
      id: "R15", title: "Finished shell polish", owner: "A", originAsk: "R15",
      stage: "working", state: "done", pr: null, prReported: "",
      branch: "claude/main", commit: "def5678", merged: "unknown", released: "unknown",
      messageIds: ["R15"], openAsks: [], startedAt: nowIso, updatedAt: nowIso,
    },
    {
      id: "R12", title: "Build workbench shell layout", owner: "S", originAsk: "R12",
      stage: "working", state: "running", pr: 14, prReported: "ready",
      branch: "codex/main", commit: "abc1234", merged: "unknown", released: "unknown",
      messageIds: ["R12"], openAsks: ["R12"], startedAt: nowIso, updatedAt: nowIso,
    },
  ],
  totalMessages: 3,
  runs: {
    A: [],
    S: [{ kind: "tool", text: "run_command unittest" }],
    G: [],
  },
  doctor: { running: false, ran: false, lines: [] },
};

const apiCalls = [];
const windowObj = {
  __STATIC_SNAPSHOT__: snap,
  pywebview: {
    api: {
      async run_command(cmd) {
        apiCalls.push(cmd);
        return { ok: true, output: `Ran ${cmd}` };
      },
    },
  },
  addEventListener() {},
  removeEventListener() {},
  matchMedia(query) {
    return { matches: query.includes("1280px") ? Boolean(windowObj.__NARROW_1280__) : false };
  },
  __NARROW_1280__: false,
};

const ctx = {
  window: windowObj,
  document,
  console,
  Intl,
  Date,
  Set,
  Map,
  Promise,
  Number,
  Math,
  JSON,
  String,
  Array,
  Object,
  Boolean,
  localStorage,
  setTimeout() { return 0; },
  clearTimeout() {},
  setInterval() { return 0; },
  clearInterval() {},
};
ctx.globalThis = ctx;

vm.runInNewContext(appCode, ctx, { filename: "app.js" });

function assert(cond, msg) {
  if (!cond) throw new Error("ASSERTION FAILED: " + msg);
}

// 1. The projects come first; Flow has its own details beside it; every other pane is hidden
assert(elements.get("work-pane-overview").hidden === false && elements.get("workspace").classList.contains("is-overview"), "The Projects tab must open first, without the inspector");
assert(elements.get("work-pane-flow").hidden === true && elements.get("flow-bar").hidden === true, "Flow must start hidden");
assert(elements.get("work-col-title").textContent === "All projects", "Work column title should start as All projects");
workTabBtns[1].click(); // Flow
assert(elements.get("work-pane-flow").hidden === false && elements.get("flow-bar").hidden === false && !elements.get("workspace").classList.contains("is-overview"), "The Flow tab must show the graph beside the inspector");
assert(elements.get("inspector-flow-view").hidden === false && elements.get("inspector-item-view").hidden === true, "Flow must show the selected step in the inspector");
assert(elements.get("work-col-title").textContent === "Flow", "Work column title should follow to Flow");
assert(elements.get("work-pane-work").hidden === true, "Work pane must start hidden");
assert(elements.get("work-pane-conversation").hidden === true, "Full log must start hidden");
assert(elements.get("work-pane-runs").hidden === true, "Runs pane must start hidden");
assert(elements.get("work-pane-releases").hidden === true, "Releases pane must start hidden");
workTabBtns[2].click(); // Work
assert(elements.get("work-pane-work").hidden === false && elements.get("work-pane-flow").hidden === true && elements.get("flow-bar").hidden === true, "Work tab should show only the Work pane");
assert(elements.get("inspector-flow-view").hidden === true && elements.get("inspector-item-view").hidden === false, "Work must show the selected work item in the inspector");
assert(elements.get("work-col-title").textContent === "Work", "Work column title should follow the tab");
assert(elements.get("work-col-meta").textContent === "1 active · 1 done", "Work meta should separate active and done counts: " + elements.get("work-col-meta").textContent);
assert(elements.get("work-tab-count").textContent === "1" && elements.get("work-tab-count").hidden === false, "Work tab count should show active items only");
assert(elements.get("work-stage-filters").innerHTML.includes('data-work-stage="done"'), "Work stage filters must include Done chip");
const initialWorkHtml = elements.get("work-list").innerHTML;
assert(initialWorkHtml.includes("Build workbench shell layout"), "Work list should render derived work item");
assert(initialWorkHtml.includes("work-chip is-done") && initialWorkHtml.includes("Done"), "Work list should render Done badge");
assert(initialWorkHtml.indexOf("Build workbench shell layout") < initialWorkHtml.indexOf("Finished shell polish"),
  "Done items must sort below active items in the Work list");

// 2. Topbar keeps #btn-updates hidden when up to date
assert(elements.get("btn-updates").hidden === true, "Topbar Updates pill should stay hidden when current");
assert(elements.get("stat-running").hidden === false && elements.get("stat-running-text").textContent === "1 running", "Topbar should show 1 running");

// 3. Crew rail renders SVG rings, branch ahead/behind, and footer owner/budget
const crewHtml = elements.get("agent-grid").innerHTML;
assert(crewHtml.includes("stroke=\"var(--ok)\""), "Ann >50% usage should render green ring");
assert(crewHtml.includes("stroke=\"var(--warn)\""), "Ben 20-50% usage should render amber ring");
assert(crewHtml.includes("stroke-dasharray=\"3 5\""), "Sam limited state should render dashed red ring");
assert(crewHtml.includes("Working · Running shell tests"), "Running agent should use words-first state line");
assert(crewHtml.includes("Idle · 76% left (5h)"), "Idle agent should show remaining % in words");
assert(crewHtml.includes("codex/main") && crewHtml.includes("↑2"), "Ben branch ahead status should render");
assert(crewHtml.includes("is-behind") && crewHtml.includes("↓2"), "Sam behind-main branch status should highlight in amber");
assert(elements.get("rail-owner-name").textContent === "Owner", "Crew rail footer should show owner name");
assert(elements.get("rail-run-budget").textContent === "12 runs/hour each · 17 used this hour", "Unexpected budget text: " + elements.get("rail-run-budget").textContent);

// 4. Status strip counts sync events, highlights behind/limits, and shows bus path & count
const stripEvents = elements.get("strip-events").innerHTML;
assert(stripEvents.includes("Sync All Repos") && stripEvents.includes("2× this hour"), "Status strip should count sync events: " + stripEvents);
assert(stripEvents.includes("Sam ↓2 behind main"), "Status strip should surface behind-main branch status: " + stripEvents);
assert(stripEvents.includes("Limited until 10:30 PM"), "Status strip should surface limited agent: " + stripEvents);
assert(elements.get("bus-path").textContent === "/sample/latchcrew", "Status strip #bus-path should render busDir");
assert(elements.get("strip-msg-count").textContent === "3 messages", "Status strip should show total message count");

// 5. Work column tab switching works across all four tabs and status strip link
elements.get("btn-strip-conversation").click(); // Full log, inside the Flow tab
assert(elements.get("work-pane-conversation").hidden === false && elements.get("work-pane-work").hidden === true, "The strip link should show the full log");
assert(elements.get("work-col-title").textContent === "Full log", "Full log title should update");
assert(workTabBtns[1].getAttribute("aria-selected") === "true" && elements.get("flow-bar").hidden === false, "The full log belongs to the Flow tab");
workTabBtns[1].click(); // back to the graph
assert(elements.get("work-pane-flow").hidden === false && elements.get("work-pane-conversation").hidden === true, "The Flow tab should show the graph");

workTabBtns[2].click(); // Work
assert(elements.get("work-pane-work").hidden === false && elements.get("work-pane-conversation").hidden === true, "Work tab should show work pane");
assert(elements.get("work-col-title").textContent === "Work", "Work tab title should update");
assert(elements.get("work-list").innerHTML.includes("Build workbench shell layout"), "Work list should display derived work item");

elements.get("stat-running").click(); // jumps to Runs
assert(elements.get("work-pane-runs").hidden === false && elements.get("work-pane-work").hidden === true, "Clicking running pill should open Runs tab");
assert(elements.get("work-col-title").textContent === "Live Runs", "Runs tab title should update");

workTabBtns[4].click(); // Releases
assert(elements.get("work-pane-releases").hidden === false, "Releases tab should show releases pane");

elements.get("btn-strip-conversation").click(); // Full log again
assert(elements.get("work-pane-conversation").hidden === false && elements.get("work-pane-releases").hidden === true, "Status strip link should switch to the full log");

// 6. Command Palette lists Workbench view switches & Doctor works without topbar #btn-doctor
for (const fn of (docListeners.keydown || [])) {
  fn({ ctrlKey: true, key: "p", preventDefault() {} });
}
const palList = elements.get("palette-list").innerHTML;
assert(palList.includes("Switch View: Flow") && palList.includes("Switch View: Full Log"), "Palette should list the graph and the full log");
assert(palList.includes("Switch View: Work") && palList.includes("Switch View: Live Runs") && palList.includes("Switch View: Releases"), "Palette should list Workbench view tabs");
assert(palList.includes("Run Doctor Checks"), "Palette should still include Run Doctor Checks");

// 7. Responsive Inspector controls are not HTML-hidden and toggle/close/Escape/Ctrl+T work cleanly
const inspToggle = elements.get("btn-inspector-toggle");
const inspClose = elements.get("btn-inspector-close");
const workspace = elements.get("workspace");
assert(inspToggle.hidden === false, "Inspector toggle button must not carry HTML hidden attribute");
assert(inspClose.hidden === false, "Inspector close button must not carry HTML hidden attribute");
assert(!workspace.classList.contains("is-inspector-open"), "Inspector drawer should start closed");

inspToggle.click();
assert(workspace.classList.contains("is-inspector-open"), "Clicking #btn-inspector-toggle should open Inspector drawer");
assert(inspToggle.getAttribute("aria-pressed") === "true" && inspToggle.getAttribute("aria-expanded") === "true", "Toggle ARIA state should update on open");

inspClose.click();
assert(!workspace.classList.contains("is-inspector-open"), "Clicking #btn-inspector-close should close Inspector drawer");
assert(inspToggle.getAttribute("aria-pressed") === "false" && inspToggle.getAttribute("aria-expanded") === "false", "Toggle ARIA state should reset on close");

inspToggle.click();
assert(workspace.classList.contains("is-inspector-open"), "Inspector drawer should reopen on second toggle click");
for (const fn of (docListeners.keydown || [])) {
  fn({ key: "Escape", preventDefault() {} });
}
assert(!workspace.classList.contains("is-inspector-open"), "Escape should close open Inspector drawer");

windowObj.__NARROW_1280__ = true;
for (const fn of (docListeners.keydown || [])) {
  fn({ ctrlKey: true, key: "t", preventDefault() {} });
}
assert(workspace.classList.contains("is-inspector-open"), "Ctrl+T at <=1280px should open Inspector drawer");
assert(elements.get("tab-tasks").hidden === false, "Ctrl+T should switch Inspector to Tasks tab");

console.log("WORKBENCH_SHELL_OK");
"""


class WorkbenchShellTests(unittest.TestCase):
    def test_five_zone_shell_markup_and_responsive_css(self) -> None:
        html = INDEX_HTML.read_text(encoding="utf-8")
        css = STYLE_CSS.read_text(encoding="utf-8")

        required_ids = (
            "crew-rail",
            "rail-owner-ava",
            "rail-owner-name",
            "rail-run-budget",
            "work-col",
            "work-col-title",
            "work-col-meta",
            "work-tabs",
            "flow-bar",
            "work-pane-overview",
            "work-pane-flow",
            "inspector-flow-view",
            "work-pane-conversation",
            "work-pane-work",
            "work-pane-runs",
            "work-pane-releases",
            "inspector-panel",
            "btn-inspector-toggle",
            "btn-inspector-close",
            "status-strip",
            "strip-events",
            "strip-msg-count",
            "btn-strip-conversation",
        )
        for el_id in required_ids:
            self.assertIn(f'id="{el_id}"', html, f"missing id={el_id} in ui/index.html")

        # Legacy topbar clutter buttons removed from topbar markup
        self.assertNotIn('id="btn-doctor"', html)
        self.assertNotIn('id="btn-tasks-top"', html)

        # Responsive Inspector buttons must not rely on HTML hidden attribute (CSS breakpoint controls visibility)
        import re
        toggle_tag = re.search(r'<button[^>]*id="btn-inspector-toggle"[^>]*>', html)
        close_tag = re.search(r'<button[^>]*id="btn-inspector-close"[^>]*>', html)
        self.assertIsNotNone(toggle_tag)
        self.assertIsNotNone(close_tag)
        self.assertNotRegex(toggle_tag.group(0), r"\bhidden\b")
        self.assertNotRegex(close_tag.group(0), r"\bhidden\b")
        self.assertIn('aria-controls="inspector-panel"', toggle_tag.group(0))

        # CSS must not hide responsive Inspector controls via higher-specificity [hidden] !important rules
        self.assertNotIn(".btn-inspector-toggle[hidden]", css)
        self.assertNotIn(".inspector-close-btn[hidden]", css)
        media_1280 = css.split("@media (max-width: 1280px)", 1)[1]
        self.assertIn(".topbar .btn-inspector-toggle", media_1280)
        self.assertIn(".inspector .inspector-close-btn", media_1280)
        self.assertIn("display: inline-grid;", media_1280)

        # Required responsive breakpoints & shell classes
        for rule in (
            ".workspace.workbench-grid",
            ".crew-rail",
            ".crew-ava",
            ".crew-branch",
            ".work-tabs",
            ".status-strip",
            "@media (max-width: 1280px)",
            "@media (max-width: 1000px)",
        ):
            self.assertIn(rule, css, f"missing CSS rule {rule} in ui/style.css")

    def test_workbench_shell_behavior_in_node(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        with tempfile.TemporaryDirectory(prefix="lc-shell-test-") as tmp:
            script = os.path.join(tmp, "shell_harness.js")
            with open(script, "w", encoding="utf-8") as fh:
                fh.write(textwrap.dedent(NODE_SHELL_HARNESS))
            proc = subprocess.run(
                [node, script, str(INDEX_HTML), str(APP_JS)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                stdin=subprocess.DEVNULL,
                timeout=60,
            )
        self.assertEqual(
            proc.returncode,
            0,
            f"Workbench shell harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )
        self.assertIn("WORKBENCH_SHELL_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
