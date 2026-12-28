"""Tests for LatchCrew console visual & developer-AI workspace upgrade (R119).

Verifies bridge dev-metadata serialization, markup & multi-theme CSS parity,
and real ui/app.js behavior in a Node VM (rich markdown + XSS safety, handoff
telemetry, command palette, live run terminal filters, composer mode &
autocomplete, layout density, zen feed, and theme swatches).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UI_DIR = ROOT / "ui"
INDEX_HTML = UI_DIR / "index.html"
APP_JS = UI_DIR / "app.js"
STYLE_CSS = UI_DIR / "style.css"

sys.path.insert(0, str(ROOT))

from bridge import BusBridge


NODE_UPGRADE_HARNESS = r"""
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

function makeEl(id, tag = "div", cls = "", hidden = false) {
  const listeners = {};
  const attrs = {};
  const styleProps = {};
  let classList = makeClassList(cls);
  const el = {
    id,
    tagName: tag.toUpperCase(),
    hidden,
    disabled: false,
    checked: tag.toLowerCase() === "input" && /checked/i.test(cls),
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

const sampleMsg1 = {
  id: "S1",
  frm: "Ben",
  letter: "S",
  color: "#38BDF8",
  icon: "▲",
  session: "cli",
  to: ["Ann"],
  topic: "ui",
  kind: "handoff",
  when: "2026-12-18T06:20:00Z",
  timeShort: "06:20:00",
  dateShort: "12-18 06:20",
  re: [],
  closes: [],
  waiting: [],
  subject: "Review PR #45 for R1",
  body: "### Summary\n- Checked `bridge.py` with **zero** issues\n- Safe link: https://example.com/docs\n- Unsafe: <script>alert(1)</script>\n\n```python\ndef ok():\n    return True\n```",
  isOpenAsk: false,
  isRevoked: false,
  isChatApprove: false,
  branch: "codex/main",
  commit: "a1b2c3d4e5f6",
  tests: "305 unittest ok",
  purpose: "review",
  receipts: [],
  taken: [],
  needsTake: false,
};

const sampleMsg2 = {
  id: "R1",
  frm: "Sam",
  letter: "R",
  color: "#22C55E",
  icon: "★",
  session: "",
  to: ["Ben"],
  topic: "ui",
  kind: "ask",
  when: "2026-12-18T06:15:00Z",
  timeShort: "06:15:00",
  dateShort: "12-18 06:15",
  re: [],
  closes: [],
  waiting: ["Ben"],
  subject: "Upgrade console visuals",
  body: "Focus on polish and tests.",
  isOpenAsk: true,
  isRevoked: false,
  isChatApprove: false,
  branch: "",
  commit: "",
  tests: "",
  purpose: "",
  receipts: [],
  taken: [],
  needsTake: false,
};

const currentSnap = {
  busDir: "/tmp/sample-bus",
  readonly: false,
  shownAgents: ["A", "S"],
  parties: {
    A: { icon: "◆", color: "#F59E0B", name: "Ann" },
    S: { icon: "▲", color: "#38BDF8", name: "Ben" },
    R: { icon: "★", color: "#22C55E", name: "Sam" },
  },
  dispatcher: { running: true, paused: false, warn: "" },
  agents: [
    {
      letter: "A", name: "Ann", icon: "◆", color: "#F59E0B", role: "Claude",
      state: "idle", stateLabel: "IDLE", running: false, status: "ready",
      usage: {
        status: "ok",
        selectedGroup: "Chat",
        primary: { id: "chat", name: "Chat", label: "chat", remainingPct: 82, usedPct: 18 },
        groups: [
          { name: "Chat", buckets: [{ id: "chat", name: "Chat", label: "chat", remainingPct: 82, usedPct: 18 }] },
          { name: "Completions", buckets: [{ id: "comp", name: "Completions", label: "comp", remainingPct: 95, usedPct: 5 }] },
        ],
        runCap: { used: 3, limit: 12, timeoutMinutes: 30, reached: false },
        cooldown: { active: false },
      },
    },
    {
      letter: "S", name: "Ben", icon: "▲", color: "#38BDF8", role: "Codex",
      state: "running", stateLabel: "RUNNING", running: true, status: "running tests",
      usage: {
        status: "ok",
        primary: { id: "5h", name: "5h", label: "5h", remainingPct: 45, usedPct: 55 },
        buckets: [{ id: "5h", name: "5h", label: "5h", remainingPct: 45, usedPct: 55 }],
        runCap: { used: 2, limit: 12, timeoutMinutes: 30, reached: false },
        cooldown: { active: false },
      },
    },
  ],
  needs: [],
  openAsks: [],
  checklists: [],
  claims: [],
  tasks: [],
  topics: ["ui"],
  messages: [sampleMsg2, sampleMsg1],
  threads: [
    { id: "R1", root: sampleMsg2, messages: [sampleMsg2, sampleMsg1], reply_count: 1, open_count: 1, unread_count: 0, latest_when: sampleMsg1.when },
  ],
  totalMessages: 2,
  runs: {
    A: [
      { kind: "banner", text: "=== 2026-12-18T06:20:00Z started ===" },
      { kind: "tool", text: "run_command unittest" },
      { kind: "result", text: "305 tests ok" },
      { kind: "text", text: "Finished review." },
      { kind: "finished", text: "exited 0" },
    ],
    S: [
      { kind: "tool", text: "edit_file ui/app.js" },
      { kind: "text", text: "Applied polish." },
    ],
  },
  doctor: { running: false, ran: false, lines: [] },
};

const windowListeners = new Map();
const windowObj = {
  __STATIC_SNAPSHOT__: currentSnap,
  addEventListener(name, handler) { windowListeners.set(name, handler); },
  removeEventListener() {},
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
  setTimeout(fn) { return 0; },
  clearTimeout() {},
  setInterval() { return 0; },
  clearInterval() {},
};
ctx.globalThis = ctx;

vm.runInNewContext(appCode, ctx, { filename: "app.js" });

function assert(cond, msg) {
  if (!cond) throw new Error("ASSERTION FAILED: " + msg);
}

process.stderr.write("harness step 1\n");
// 1. Rich developer formatting + XSS safety + Handoff Dev Telemetry Bar
const feedHtml = elements.get("message-feed").innerHTML;
assert(feedHtml.includes("dev-meta-bar"), "expected dev-meta-bar on handoff card");
assert(feedHtml.includes("REVIEW"), "expected REVIEW purpose pill");
assert(feedHtml.includes("⎇ codex/main"), "expected branch pill");
assert(feedHtml.includes("◉ a1b2c3d"), "expected short commit SHA pill");
assert(feedHtml.includes("305 unittest ok"), "expected tests pill");
assert(feedHtml.includes("dev-pill-tests is-ok"), "expected ok test styling");
const testsVerdict = vm.runInNewContext("(" + /function testsVerdict\(text\) \{[\s\S]*?\n  \}/.exec(appCode)[0] + ")");
const verdicts = {
  "is-ok": ["305 unittest ok", "VM: 295 run, 4 skipped, 0 failed at dacf7f0", "294 run, 0 fail, 4 skipped", "285 discovered, 0 failures",
    "No errors", "no tests failed", "failures=0, errors=0", "Failed: 0", "Edge 6 failure cases passed"],
  "is-fail": ["295 run, 3 failed", "10 failed", "1,000 failed", "20 errors", "292 passed, 3 failures", "294 passed, 1 failure", "0 failed, 2 errors",
    "0 skipped, 3 failed", "failures=3", "Failed: 10", "Unit: 0 failed. Edge: 1 failed", "build broken"],
  "": ["305 run", "Not run; handoff reports 152 run, 0 failed", "No local rerun; handoff reports 0 failures"],
};
for (const [want, texts] of Object.entries(verdicts)) {
  for (const text of texts) assert(testsVerdict(text) === want, `"${text}" is colored "${testsVerdict(text)}", not "${want}"`);
}
assert(feedHtml.includes("md-codeblock") && feedHtml.includes("md-code-lang\">python"), "expected fenced python code block");
assert(feedHtml.includes("md-inline-code\">bridge.py"), "expected inline code pill");
assert(feedHtml.includes("<strong>zero</strong>"), "expected bold formatting");
assert(feedHtml.includes("dev-pr-pill\">PR #45"), "expected PR badge");
assert(feedHtml.includes('data-jump-msg="R1"'), "expected clickable message ID link for R1");
assert(!feedHtml.includes("<script>alert(1)</script>"), "raw script tag must be escaped");
assert(feedHtml.includes("&lt;script&gt;alert(1)&lt;/script&gt;"), "escaped script tag should remain visible as safe text");
assert(feedHtml.includes('href="https://example.com/docs"'), "safe https link should render");

// Toggle rich formatting OFF -> raw escaped body
const richChk = elements.get("rich-format-toggle");
richChk.checked = false;
richChk.dispatch("change");
assert(!elements.get("message-feed").innerHTML.includes("md-codeblock"), "turning rich formatting off should disable markdown blocks");
richChk.checked = true;
richChk.dispatch("change");
assert(elements.get("message-feed").innerHTML.includes("md-codeblock"), "turning rich formatting back on should re-enable markdown blocks");

process.stderr.write("harness step 2\n");
// 2. Composer live mode pill & autocomplete popover
const cmd = elements.get("cmd-input");
const modePill = elements.get("composer-mode-pill");
const suggest = elements.get("composer-suggest");

cmd.value = "@ann check layout";
cmd.dispatch("input");
assert(modePill.textContent === "ASK · @ann", "expected ASK · @ann mode, got: " + modePill.textContent);
for (const chained of ["@ann @ben check layout", "@ann,ben check layout", "@ben:ann check layout"]) {
  cmd.value = chained;
  cmd.dispatch("input");
  assert(/^ASK · @(ann @ben|ben @ann)$/.test(modePill.textContent), "expected a two-agent ask for " + chained + ", got: " + modePill.textContent);
}
cmd.value = "@ann: ben is out";
cmd.dispatch("input");
assert(modePill.textContent === "ASK · @ann", "a colon and a space ends the mention list, got: " + modePill.textContent);

cmd.value = "!fyi @ben done";
cmd.dispatch("input");
assert(modePill.textContent === "FYI · @ben", "expected FYI · @ben mode, got: " + modePill.textContent);

cmd.value = "/approve @ben merge 45";
cmd.dispatch("input");
assert(modePill.textContent === "APPROVE", "expected APPROVE mode, got: " + modePill.textContent);

cmd.value = "/t 6 ben";
cmd.dispatch("input");
assert(modePill.textContent === "TASK", "expected TASK mode, got: " + modePill.textContent);

cmd.value = "/us";
cmd.dispatch("input");
assert(!suggest.hidden && suggest.innerHTML.includes("/usage"), "expected /usage autocomplete suggestion");

cmd.value = "@a";
cmd.dispatch("input");
assert(!suggest.hidden && suggest.innerHTML.includes("@ann") && suggest.innerHTML.includes("@all"), "expected @ann and @all mention suggestions");

process.stderr.write("harness step 3\n");
// 3. Command Palette (Ctrl+P)
for (const fn of (docListeners.keydown || [])) {
  fn({ ctrlKey: true, key: "p", preventDefault() {} });
}
const palModal = elements.get("palette-modal");
const palInput = elements.get("palette-input");
const palList = elements.get("palette-list");
assert(!palModal.hidden, "Ctrl+P should open command palette");
assert(palList.innerHTML.includes("Issue Structured Approval"), "palette should list quick actions");
assert(palList.innerHTML.includes("R1 · Upgrade console visuals"), "palette should list recent threads");

palInput.value = "compact";
palInput.dispatch("input");
assert(palList.innerHTML.includes("Switch to Compact Density"), "palette filter should match compact density");

palInput.dispatch("keydown", { key: "Enter" });
assert(palModal.hidden, "Enter should close palette after running command");
assert(document.documentElement.dataset.density === "compact", "palette should toggle compact density");

process.stderr.write("harness step 4\n");
// 4. Live Run Terminal filters & stats
const runLog = elements.get("run-log");
const runStats = elements.get("run-stats");
const runFilter = elements.get("run-filter-input");
assert(runLog.innerHTML.includes("run-tag-tool"), "run log should show semantic TOOL gutter tag");
assert(runStats.textContent.includes("5 lines") && runStats.textContent.includes("1 tool call"), "run stats mismatch: " + runStats.textContent);

runFilter.value = "unittest";
runFilter.dispatch("input");
assert(runLog.innerHTML.includes("run_command unittest") && !runLog.innerHTML.includes("Finished review."), "run filter should isolate matching lines");
assert(runStats.textContent.includes("Showing 1 of 5 lines"), "filtered run stats mismatch: " + runStats.textContent);
runFilter.value = "";
runFilter.dispatch("input");

elements.get("btn-run-clear").click();
assert(runLog.innerHTML.includes("No headless run log"), "clearing run view should empty displayed lines");

process.stderr.write("harness step 5\n");
// 5. Focus Feed (Zen Mode), Active Filters, Theme Swatches & Usage Fleet Strip
elements.get("btn-zen-feed").click();
assert(elements.get("workspace").classList.contains("is-zen"), "Focus button should toggle .is-zen");
elements.get("btn-zen-feed").click();
assert(!elements.get("workspace").classList.contains("is-zen"), "Second click should restore split workspace");

elements.get("stat-asks").click();
const activeFilters = elements.get("feed-active-filters");
assert(!activeFilters.hidden && activeFilters.innerHTML.includes("Open Asks"), "clicking Open Asks pill should activate filter chip");
elements.get("stat-asks").click();
assert(activeFilters.hidden, "clicking Open Asks pill again should clear filter");

const swatches = elements.get("theme-swatch-grid").innerHTML;
assert(swatches.includes("Mardi Gras") && swatches.includes("Mica Light") && swatches.includes("XP Luna"), "theme swatches should include all themes");

elements.get("btn-usage-open").click();
const usageBody = elements.get("usage-modal-body").innerHTML;
assert(usageBody.includes("usage-fleet-strip") && usageBody.includes("45%"), "usage modal should render fleet summary strip with lowest headroom");
assert(usageBody.includes("Primary quota"), "multi-group quota without configured model should label Primary quota");

async function checkConversationSwitch() {
  const projectFilter = elements.get("conversation-project-filter");
  projectFilter.options = [{ textContent: "" }, { textContent: "All projects" }];
  const projectsEvent = windowListeners.get("latchcrew:projects");
  let project = {id: "alpha", name: "Alpha"};
  const requests = [];
  windowObj.pywebview = {api: {get_snapshot: async (_limit, allProjectsFor) => {
    requests.push(allProjectsFor);
    const all = allProjectsFor === project.id;
    const empty = project.id === "beta" && !all;
    return {...currentSnap, activeProject: project, conversationAllProjects: all,
      messages: empty ? [] : currentSnap.messages, threads: empty ? [] : currentSnap.threads,
      totalMessages: empty ? 0 : currentSnap.totalMessages};
  }}};
  const settle = () => new Promise(resolve => setImmediate(resolve));
  projectsEvent({detail: {active: "alpha", projects: []}});
  await settle();
  assert(projectFilter.options[0].textContent === "Alpha", "active scope should use the project name");

  projectFilter.value = "all";
  projectFilter.dispatch("change");
  await settle();
  assert(requests.at(-1) === "alpha", "All projects applies to the current project selection");

  project = {id: "beta", name: "Beta"};
  projectsEvent({detail: {active: "beta", projects: []}});
  await settle();
  assert(projectFilter.value === "current", "switching projects restores the active-project scope");
  assert(elements.get("message-feed").innerHTML.includes("No messages in Beta yet."), "the previous conversation should clear on switch");

  project = {id: "alpha", name: "Alpha"};
  projectsEvent({detail: {active: "alpha", projects: []}});
  await settle();
  assert(requests.at(-1) === null, "returning to a project should restore its own history");
  assert(elements.get("message-feed").innerHTML.includes("Upgrade console visuals"), "returning should restore the prior feed");
  console.log("CONSOLE_UI_UPGRADE_OK");
}
checkConversationSwitch().catch(error => { console.error(error); process.exitCode = 1; });
"""


class ConsoleUiUpgradeTest(unittest.TestCase):
    CORE = ROOT / "core"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lc-ui-upgrade-"))
        for f in ("bus.py", "dispatch.py", "doctor.py", "align.py", "limits.py", "receipt_store.py", "party_names.py", "tasks.json"):
            src = self.CORE / f
            if src.is_file():
                shutil.copy2(src, self.tmp / f)
        (self.tmp / "agents.json").write_text('{"agents": {}}', encoding="utf-8")
        (self.tmp / "names.json").write_text('{"A": "Ann", "S": "Ben", "G": "Gemini", "R": "Sam"}', encoding="utf-8")
        for d in ("msgs", "claims", "state", "tasks"):
            (self.tmp / d).mkdir()
        for mod in list(sys.modules):
            if mod in ("bus", "bus_actions", "receipt_store", "party_names", "dispatch", "doctor", "align", "limits"):
                del sys.modules[mod]
        self.bridge = BusBridge(self.tmp, readonly=False)

    def tearDown(self):
        if str(self.tmp) in sys.path:
            sys.path.remove(str(self.tmp))
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_bridge_exposes_dev_metadata_and_strips_mini_prefix(self):
        os.environ["LATCHCREW_AGENT"] = "A"
        try:
            self.bridge._bus.post(
                "A",
                "Ben",
                "handoff",
                "Review PR #45",
                topic="ui",
                body="Looks ready for review.",
                extra={
                    "branch": "claude/main",
                    "commit": "abc1234",
                    "tests": "305 unittest ok",
                    "purpose": "review",
                    "project": "05663ae1b111",
                },
            )
            os.environ["LATCHCREW_AGENT"] = "S"
            self.bridge._bus.post(
                "S",
                "Ann",
                "mini",
                "Looks good",
                re_="A1",
                extra={
                    "branch": "claude/main",
                    "commit": "abc1234",
                    "tests": "305 ok",
                    "project": "05663ae1b111",
                },
            )
        finally:
            os.environ.pop("LATCHCREW_AGENT", None)
        snap = self.bridge.get_snapshot()
        by_id = {m["id"]: m for m in snap["messages"]}

        h = by_id["A1"]
        self.assertEqual(h["subject"], "Review PR #45")
        self.assertEqual(h["branch"], "claude/main")
        self.assertEqual(h["commit"], "abc1234")
        self.assertEqual(h["tests"], "305 unittest ok")
        self.assertEqual(h["purpose"], "review")
        self.assertNotIn("purpose:", h["body"])
        self.assertNotIn("project:", h["body"])
        self.assertIn("Looks ready for review.", h["body"])

        mini = by_id["S1"]
        self.assertEqual(mini["subject"], "Looks good")
        self.assertEqual(mini["branch"], "claude/main")
        self.assertEqual(mini["commit"], "abc1234")
        self.assertEqual(mini["tests"], "305 ok")
        self.assertNotIn("project:", mini["body"])

    def test_markup_and_theme_css_parity(self):
        html = INDEX_HTML.read_text(encoding="utf-8")
        css = STYLE_CSS.read_text(encoding="utf-8")

        required_ids = [
            "workspace",
            "workspace-splitter",
            "btn-palette",
            "btn-palette-chip",
            "palette-modal",
            "palette-input",
            "palette-list",
            "palette-count",
            "feed-active-filters",
            "btn-toggle-threads",
            "btn-zen-feed",
            "btn-jump-latest",
            "run-toolbar",
            "run-filter-input",
            "run-kind-filters",
            "run-stats",
            "btn-run-follow",
            "btn-run-copy",
            "btn-run-clear",
            "btn-run-bottom",
            "composer-suggest",
            "composer-mode-pill",
            "theme-swatch-grid",
            "density-select",
            "rich-format-toggle",
        ]
        for el_id in required_ids:
            self.assertIn(f'id="{el_id}"', html, f"missing id={el_id} in ui/index.html")

        required_css = [
            ".workspace.is-zen",
            ".workspace-splitter",
            ".dev-meta-bar",
            ".md-codeblock",
            ".palette-surface",
            ".composer-suggest",
            ".composer-mode-pill",
            ".theme-swatch-grid",
            ".usage-fleet-strip",
            'html[data-density="compact"]',
            'html[data-theme="light"] .composer-input-wrap #cmd-input',
            'html[data-theme="xp"] .composer-input-wrap #cmd-input',
            'html[data-theme="light"] .md-codeblock',
            'html[data-theme="xp"] .md-codeblock',
            'html[data-theme="light"] .theme-swatch-card',
            'html[data-theme="xp"] .theme-swatch-card',
        ]
        for sel in required_css:
            self.assertIn(sel, css, f"missing CSS rule {sel} in ui/style.css")

    def test_frontend_upgrade_behavior_in_node(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        # Run the harness from a file: a long script on the Windows command line is fragile.
        with tempfile.TemporaryDirectory(prefix="latch-ui-harness-") as tmp:
            script = os.path.join(tmp, "harness.js")
            with open(script, "w", encoding="utf-8") as fh:
                fh.write(textwrap.dedent(NODE_UPGRADE_HARNESS))
            try:
                proc = subprocess.run(
                    [node, script, str(INDEX_HTML), str(APP_JS)],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    stdin=subprocess.DEVNULL,
                    timeout=60,
                )
            except subprocess.TimeoutExpired as exc:
                def text(b): return b.decode("utf-8", "replace") if isinstance(b, bytes) else (b or "")
                self.fail(f"Node UI upgrade harness timed out.\nSTDOUT:\n{text(exc.stdout)}\nSTDERR:\n{text(exc.stderr)}")
        self.assertEqual(
            proc.returncode,
            0,
            f"Node UI upgrade harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )
        self.assertIn("CONSOLE_UI_UPGRADE_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
