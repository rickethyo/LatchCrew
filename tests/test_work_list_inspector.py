"""Tests for LatchCrew 10 Phase 4: Work list, Inspector, and R138/R139 learnings.

Verifies the Work home view, 6-step stage tracks (including blocked and
merged/not-released), 24h shipped fold, J/K/Enter keyboard navigation,
Work Item Inspector (header, separate checkout/PR-base/allowed branches,
active claims & concurrent runs, 2x3 typed Evidence grid, Timeline, scoped
composer with single-owner broadcast warning), main composer broadcast warning,
and Conversation Show-system toggle in a Node VM with generic Ann/Ben/Sam data.
"""
from __future__ import annotations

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
PROJECTS_JS = UI_DIR / "projects.js"

sys.path.insert(0, str(ROOT / "tools"))
import ui_snapshots  # noqa: E402


NODE_PHASE4_HARNESS = r"""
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
    placeholder: "",
    title: "",
    dataset: {},
    scrollTop: 0,
    scrollHeight: 0,
    clientHeight: 0,
    focused: false,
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
    focus() { el.focused = true; },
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
  elements.set(id, el);
}

const workTabBtns = ["work", "conversation", "runs", "releases"].map((tab) => {
  const btn = makeEl(`work-tab-${tab}`, "button", tab === "work" ? "work-tab active" : "work-tab");
  btn.dataset.workTab = tab;
  return btn;
});
elements.get("work-tabs").querySelectorAll = (sel) => (sel.includes("work-tab") ? workTabBtns : []);

const workViewBtns = ["overview", "graph", "matrix", "list"].map((mode) => {
  const btn = makeEl(`work-view-${mode}`, "button", mode === "overview" ? "work-view-btn active" : "work-view-btn");
  btn.dataset.workViewBtn = mode;
  return btn;
});
elements.get("work-view-switcher").querySelectorAll = (sel) => (sel.includes("work-view-btn") ? workViewBtns : []);

const inspModeBtns = ["item", "triage"].map((mode) => {
  const btn = makeEl(`insp-mode-${mode}`, "button", mode === "item" ? "inspector-mode-tab active" : "inspector-mode-tab");
  btn.dataset.inspectorMode = mode;
  return btn;
});
elements.get("inspector-mode-tabs").querySelectorAll = (sel) => (sel.includes("inspector-mode-tab") ? inspModeBtns : []);

const inspKindBtns = ["ask", "fyi", "approve", "handoff"].map((kind) => {
  const btn = makeEl(`insp-kind-${kind}`, "button", kind === "ask" ? "insp-seg-btn active" : "insp-seg-btn");
  btn.dataset.inspKind = kind;
  return btn;
});
elements.get("insp-composer-kinds").querySelectorAll = (sel) => (sel.includes("insp-seg-btn") ? inspKindBtns : []);

let inspPurposeBtn = null;
const inspWarnEl = elements.get("insp-broadcast-warn");
const origInspWarnDesc = Object.getOwnPropertyDescriptor(inspWarnEl, "innerHTML");
let inspWarnHtml = "";
Object.defineProperty(inspWarnEl, "innerHTML", {
  get() { return inspWarnHtml; },
  set(v) {
    inspWarnHtml = String(v);
    const pm = /data-insp-set-purpose="([^"]+)"/.exec(inspWarnHtml);
    if (pm) {
      inspPurposeBtn = makeEl("insp-purpose-btn", "button");
      inspPurposeBtn.dataset.inspSetPurpose = pm[1];
    } else {
      inspPurposeBtn = null;
    }
  },
});
inspWarnEl.querySelector = (sel) => (sel === "[data-insp-set-purpose]" ? inspPurposeBtn : null);

const sideTabBtns = ["asks", "lists", "tasks"].map((tab) => {
  const btn = makeEl(`side-tab-${tab}`, "button", tab === "asks" ? "seg-tab active" : "seg-tab");
  btn.dataset.tab = tab;
  return btn;
});
elements.get("side-tabs").querySelectorAll = (sel) => (sel.includes("seg-tab") ? sideTabBtns : []);

let ribbonBtns = [];
const ribbonEl = elements.get("work-stage-ribbon");
let ribbonHtml = "";
Object.defineProperty(ribbonEl, "innerHTML", {
  get() { return ribbonHtml; },
  set(v) {
    ribbonHtml = String(v);
    ribbonBtns = [];
    const re = /data-ribbon-stage="([^"]+)"/g;
    let rm;
    while ((rm = re.exec(ribbonHtml)) !== null) {
      const btn = makeEl(`ribbon-${rm[1]}`, "button", "stage-ribbon-pill");
      btn.dataset.ribbonStage = rm[1];
      ribbonBtns.push(btn);
    }
  },
});
ribbonEl.querySelectorAll = (sel) => (sel.includes("data-ribbon-stage") ? ribbonBtns : []);

let wamWorkBtns = [];
const wamEl = elements.get("work-action-matrix");
let wamHtml = "";
Object.defineProperty(wamEl, "innerHTML", {
  get() { return wamHtml; },
  set(v) {
    wamHtml = String(v);
    wamWorkBtns = [];
    const re = /<button[^>]*data-wam-work="([^"]+)"[^>]*>([^<]*)<\/button>/g;
    let bm;
    while ((bm = re.exec(wamHtml)) !== null) {
      const btn = makeEl(`wam-${bm[1]}-${wamWorkBtns.length}`, "button", "wam-pill");
      btn.dataset.wamWork = bm[1];
      btn.textContent = bm[2];
      wamWorkBtns.push(btn);
    }
  },
});
wamEl.querySelectorAll = (sel) => (sel === "[data-wam-work]" ? wamWorkBtns : []);

let claimCardBtns = [];
const claimCardsEl = elements.get("work-claims-cards");
let claimCardsHtmlStr = "";
Object.defineProperty(claimCardsEl, "innerHTML", {
  get() { return claimCardsHtmlStr; },
  set(v) {
    claimCardsHtmlStr = String(v);
    claimCardBtns = [];
    const re = /<button[^>]*class="work-claim-card"[^>]*data-claim-owner="([^"]*)"[^>]*data-claim-work="([^"]*)"[^>]*>/g;
    let cm;
    while ((cm = re.exec(claimCardsHtmlStr)) !== null) {
      const btn = makeEl(`claim-card-${claimCardBtns.length}`, "button", "work-claim-card");
      btn.dataset.claimOwner = cm[1];
      btn.dataset.claimWork = cm[2];
      claimCardBtns.push(btn);
    }
  },
});
claimCardsEl.querySelectorAll = (sel) => (sel === ".work-claim-card" ? claimCardBtns : []);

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

const now = Date.now();
const isoAgo = (ms) => new Date(now - ms).toISOString();
const fullSha = "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2";
const oldSha = "9999999999999999999999999999999999999999";

const msgR1 = {
  id: "R1", frm: "Owner", letter: "R", color: "#22C55E", icon: "★", session: "",
  to: ["Ben"], topic: "ui-qa", kind: "ask", when: isoAgo(3600_000), timeShort: "14:10:00", dateShort: "12-18 14:10",
  re: [], closes: [], waiting: ["Ben"], waitingLetters: ["S"], subject: "Add five-theme visual harness",
  body: "", isOpenAsk: true, isRevoked: false, isChatApprove: false,
  branch: "", commit: "", tests: "", purpose: "", receipts: [], taken: [], needsTake: false,
};
const msgSync = {
  id: "R2", frm: "Owner", letter: "R", color: "#22C55E", icon: "★", session: "",
  to: ["all"], topic: "sync", kind: "fyi", when: isoAgo(1800_000), timeShort: "14:25:00", dateShort: "12-18 14:25",
  re: ["R1"], closes: [], waiting: [], subject: "Started Sync All Repos; clean checkouts may move",
  body: "", isOpenAsk: false, isRevoked: false, isChatApprove: false,
  branch: "", commit: "", tests: "", purpose: "", receipts: [], taken: [], needsTake: false,
};
const msgS1 = {
  id: "S1", frm: "Ben", letter: "S", color: "#38BDF8", icon: "▲", session: "cli",
  to: ["Ann"], topic: "ui-qa", kind: "handoff", when: isoAgo(1200_000), timeShort: "14:30:00", dateShort: "12-18 14:30",
  re: ["R1"], closes: [], waiting: [], subject: "Review PR #14: five-theme snapshot harness",
  body: "", isOpenAsk: false, isRevoked: false, isChatApprove: false,
  branch: "codex/main", commit: fullSha, tests: "311 unittest ok", purpose: "review",
  receipts: [], taken: [], needsTake: false,
};
const msgR6 = {
  id: "R6", frm: "Owner", letter: "R", color: "#22C55E", icon: "★", session: "",
  to: ["all"], topic: "overlap", kind: "ask", when: isoAgo(600_000), timeShort: "14:40:00", dateShort: "12-18 14:40",
  re: [], closes: [], waiting: ["Ann", "Ben"], waitingLetters: ["A", "S"], subject: "Audit onboarding diagnostics",
  body: "", isOpenAsk: true, isRevoked: false, isChatApprove: false,
  branch: "", commit: "", tests: "", purpose: "", receipts: [], taken: [], needsTake: false,
};
const msgLegacy = {
  id: "A9", frm: "Ann", letter: "A", color: "#F59E0B", icon: "◆", session: "cli",
  to: ["Owner"], topic: "legacy", kind: "handoff", when: isoAgo(900_000), timeShort: "14:35:00", dateShort: "12-18 14:35",
  re: [], closes: [], waiting: [], subject: "Legacy handoff with free-text tests only",
  body: "", isOpenAsk: false, isRevoked: false, isChatApprove: false,
  branch: "claude/main", commit: fullSha, tests: "120 tests passed", purpose: "review",
  receipts: [], taken: [], needsTake: false,
};

const snap = {
  busDir: "/sample/latchcrew",
  readonly: false,
  version: "10.0.0",
  updater: { phase: "current", configured: true, currentVersion: "10.0.0", latestVersion: "10.0.0", updateAvailable: false },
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
      running: true, state: "running", stateLabel: "RUNNING", session: "cli", status: "started by dispatcher for R6",
      branchStatus: { branch: "claude/main", ahead: 0, behind: 0, result: "LEVEL", checkedAt: isoAgo(120_000) },
      usage: { status: "ok", primary: { id: "5h", label: "5h", remainingPct: 80 }, runCap: { used: 1, limit: 12 }, cooldown: { active: false } },
    },
    {
      letter: "S", name: "Ben", role: "Codex", icon: "▲", color: "#38BDF8",
      running: true, state: "running", stateLabel: "RUNNING", session: "cli", status: "started by dispatcher for R6",
      branchStatus: { branch: "codex/main", ahead: 2, behind: 0, result: "AHEAD", checkedAt: isoAgo(120_000) },
      usage: { status: "ok", primary: { id: "5h", label: "5h", remainingPct: 45 }, runCap: { used: 3, limit: 12 }, cooldown: { active: false } },
    },
    {
      letter: "G", name: "Sam", role: "Antigravity", icon: "●", color: "#A78BFA",
      running: false, state: "paused", stateLabel: "LIMITED", session: "cli", status: "Paused",
      alert: "Limited until 10:30 PM", alertKind: "limit",
      branchStatus: { branch: "gemini/main", ahead: 1, behind: 2, result: "AHEAD", checkedAt: isoAgo(120_000) },
      usage: { status: "ok", primary: { id: "5h", label: "5h", remainingPct: 0 }, runCap: { used: 12, limit: 12, reached: true }, cooldown: { active: true, kind: "limit", untilLocal: "10:30 PM" } },
    },
  ],
  needs: [
    { key: "msg:R1", severity: "warn", badge: "APPROVAL", id: "R1", frm: "Ben", icon: "▲", color: "#38BDF8", text: "Approve merge PR #14", hint: "/approve @ben merge PR 14" },
  ],
  openAsks: [],
  checklists: [],
  claims: [
    { slug: "ui-qa", owner: "Ben", ownerLetter: "S", repo: "SampleApp", paths: ["tools/ui_snapshots.py", "ui/app.js"], since: isoAgo(1800_000) },
    { slug: "other-work", owner: "Ann", ownerLetter: "A", repo: "SampleApp", paths: ["bridge.py"], since: isoAgo(900_000) },
  ],
  activeProjectId: "proj-1",
  projects: [
    {
      id: "proj-1", name: "SampleApp", path: "/sample/SampleApp", active: true,
      baseBranch: "main",
      branches: { A: "claude/main", S: "codex/main", G: "gemini/main" },
      allowedBranches: ["main", "claude/main", "codex/main", "gemini/main"],
    },
  ],
  tasks: [],
  topics: ["ui-qa", "sync", "overlap"],
  messages: [msgR1, msgSync, msgS1, msgLegacy, msgR6],
  threads: [
    { id: "R1", root: msgR1, messages: [msgR1, msgSync, msgS1], reply_count: 2, open_count: 1, unread_count: 0, latest_when: msgS1.when },
    { id: "R2", root: msgSync, messages: [msgSync], reply_count: 0, open_count: 0, unread_count: 0, latest_when: msgSync.when },
    { id: "R6", root: msgR6, messages: [msgR6], reply_count: 0, open_count: 1, unread_count: 0, latest_when: msgR6.when },
  ],
  workItems: [
    {
      id: "R1", title: "Add five-theme visual harness", owner: "S", originAsk: "R1",
      stage: "review", state: "waiting_on_you", pr: 14, prReported: "ready",
      branch: "codex/main", commit: fullSha, project: "proj-1",
      merged: "unknown", released: "unknown",
      stageVerification: { merged: "unknown", released: "unknown", checkedAt: isoAgo(300_000), source: "online", release: null },
      evidence: {
        tests: { status: "pass", commit: fullSha, messageId: "S1" },
        ci: { status: "pass", commit: fullSha, messageId: "S1", run: "Windows Source #412" },
        screenshots: { status: "stale", reportedStatus: "pass", commit: oldSha, messageId: "A1" },
        frozen: { status: "not-run" },
        webview2: { status: "fail", commit: fullSha, messageId: "S1" },
        "fresh-pc": { status: "not-run" },
      },
      messageIds: ["R1", "R2", "S1"], openAsks: ["R1"],
      waitingOn: ["R", "S"],
      participants: ["R", "S", "A"],
      reviewPending: ["A"],
      reviewedBy: [],
      handoffs: [{ id: "S1", from: "S", to: ["A"], purpose: "review" }],
      startedAt: isoAgo(3600_000), updatedAt: isoAgo(1200_000),
    },
    {
      id: "R4", title: "Doctor skips removed agents", owner: "A", originAsk: "R4",
      stage: "merged", state: "active", pr: 12, prReported: "merged",
      branch: "claude/main", commit: fullSha, project: "proj-1",
      merged: "verified", released: "not_released",
      stageVerification: { merged: "verified", released: "not_released", checkedAt: isoAgo(600_000), source: "online", release: null },
      evidence: { tests: { status: "unknown" }, ci: { status: "unknown" }, screenshots: { status: "unknown" }, frozen: { status: "unknown" }, webview2: { status: "unknown" }, "fresh-pc": { status: "unknown" } },
      messageIds: ["A9"], openAsks: [],
      startedAt: isoAgo(7200_000), updatedAt: isoAgo(3600_000),
    },
    {
      id: "R5", title: "Sam blocked on usage limit", owner: "G", originAsk: "R5",
      stage: "working", state: "blocked", pr: null, prReported: "",
      branch: "gemini/main", commit: "", project: "proj-1",
      merged: "unknown", released: "unknown",
      stageVerification: { merged: "unknown", released: "unknown", checkedAt: "", source: "cache", release: null },
      evidence: {},
      messageIds: [], openAsks: [],
      startedAt: isoAgo(1800_000), updatedAt: isoAgo(900_000),
    },
    {
      id: "R6", title: "Audit onboarding diagnostics", owner: "", originAsk: "R6",
      stage: "asked", state: "waiting", pr: null, prReported: "",
      branch: "", commit: "", project: "proj-1",
      merged: "unknown", released: "unknown",
      stageVerification: { merged: "unknown", released: "unknown", checkedAt: "", source: "cache", release: null },
      evidence: {},
      messageIds: ["R6"], openAsks: ["R6"],
      startedAt: isoAgo(600_000), updatedAt: isoAgo(600_000),
    },
    {
      id: "R0", title: "Old shipped token baseline", owner: "A", originAsk: "R0",
      stage: "released", state: "active", pr: 9, prReported: "merged",
      branch: "claude/main", commit: fullSha, project: "proj-1",
      merged: "verified", released: "verified",
      stageVerification: { merged: "verified", released: "verified", checkedAt: isoAgo(200_000_000), source: "cache", release: { version: "9.3.0", tag: "v9.3.0", publishedAt: isoAgo(200_000_000) } },
      evidence: {},
      messageIds: [], openAsks: [],
      startedAt: isoAgo(250_000_000), updatedAt: isoAgo(200_000_000),
    },
  ],
  totalMessages: 5,
  runs: { A: [], S: [], G: [] },
  doctor: { running: false, ran: false, lines: [] },
};

const replyCalls = [];
const cmdCalls = [];
let approveCtxCalls = 0;

const windowObj = {
  __STATIC_SNAPSHOT__: snap,
  pywebview: {
    api: {
      async get_detail(key) {
        if (key === "msg:R1") {
          return {
            key, title: "R1 · Owner → Ben", subtitle: "ASK",
            history: [msgR1, msgS1], who: "Owner", why: "Review PR #14", buttons: [], dispatchLog: [],
          };
        }
        if (key === "msg:A4") {
          return {
            key, title: "A4 · Ann → Ben", subtitle: "FYI",
            history: [{
              id: "A4", frm: "Ann", letter: "A", color: "#F59E0B", icon: "◆", session: "cli",
              to: ["Ben"], topic: "", kind: "fyi", when: isoAgo(1000_000), timeShort: "14:32:00", dateShort: "12-18 14:32",
              re: [], closes: [], waiting: [], subject: "R1 older soft-linked follow-up from history",
              body: "", isOpenAsk: false, isRevoked: false, isChatApprove: false,
              branch: "", commit: "", tests: "", purpose: "", receipts: [], taken: [], needsTake: false,
            }],
            who: "nobody", why: "", buttons: [], dispatchLog: [],
          };
        }
        return { key, title: key, subtitle: "", history: [], who: "nobody", why: "", buttons: [], dispatchLog: [] };
      },
      async reply_in_thread(rootId, letter, kind, text, closeIds, purpose) {
        replyCalls.push({ rootId, letter, kind, text, closeIds, purpose });
        return { ok: true, id: "R99", output: "Reply sent." };
      },
      async run_command(cmd) {
        cmdCalls.push(cmd);
        return { ok: true, output: `Ran ${cmd}` };
      },
      async approval_context(letter) {
        approveCtxCalls += 1;
        return {
          agents: [
            { letter: "A", name: "Ann", icon: "◆" },
            { letter: "S", name: "Ben", icon: "▲" },
            { letter: "G", name: "Sam", icon: "●" },
          ],
          actions: ["merge", "install", "push"],
          expiry: [{ label: "24h", hours: 24 }],
          matchingAsk: {},
          defaultAgent: letter || "",
        };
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
  Intl, Date, Set, Map, Promise, Number, Math, JSON, String, Array, Object, Boolean,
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

// 1. Work is the home view and renders stages including blocked & merged/not-released
assert(elements.get("work-pane-work").hidden === false, "Work pane must be default home view");
const workHtml = elements.get("work-list").innerHTML;
assert(workHtml.includes("Waiting on you"), "R1 should show Waiting on you chip");
assert(workHtml.includes("Not released"), "R4 merged item must show Not released chip");
assert(workHtml.includes("Usage limit"), "R5 limited owner blocked item must show Usage limit chip");
assert(workHtml.includes("Blocked"), "R5 blocked track label must read Blocked");
assert(workHtml.includes("2 running") && workHtml.includes("2 concurrent runs"), "R6 broadcast with Ann+Ben running must flag concurrent runs overlap");
assert(workHtml.includes("No single owner"), "R6 unassigned broadcast item must show No single owner warning");
assert(workHtml.includes("1 claim"), "R1 active claim badge must appear on work row");

// 2. Older shipped item (>24h) folds away and expands on click
assert(!workHtml.includes("Old shipped token baseline"), "Shipped item >24h old must fold out of primary Work list");
assert(elements.get("work-shipped-fold").hidden === false, "Shipped fold bar must be visible when >24h shipped items exist");
elements.get("btn-work-show-shipped").click();
assert(elements.get("work-shipped-list").hidden === false, "Clicking shipped fold should expand older shipped items");
assert(elements.get("work-shipped-list").innerHTML.includes("Old shipped token baseline"), "Expanded fold should render older shipped item");

// 3. Inspector shows Header, 3 separate branch values, Claims, 2x3 Evidence, and Timeline for R1
assert(elements.get("insp-title").textContent === "Add five-theme visual harness", "Inspector should default to first work item R1");
const branchHtml = elements.get("insp-branches").innerHTML;
assert(branchHtml.includes("Checkout branch") && branchHtml.includes("codex/main"), "Inspector must show Checkout branch separately");
assert(branchHtml.includes("PR base") && branchHtml.includes("main"), "Inspector must show PR base separately");
assert(branchHtml.includes("Allowed branches") && branchHtml.includes("claude/main"), "Inspector must show Allowed branches separately");

const overlapHtml = elements.get("insp-overlap-box").innerHTML;
assert(overlapHtml.includes("tools/ui_snapshots.py"), "Inspector must list active claim paths for selected item");
assert(overlapHtml.includes("Other active repo claim") && overlapHtml.includes("Ann"), "Inspector must surface competing active claims on same repo");

const evHtml = elements.get("insp-evidence-grid").innerHTML;
assert(evHtml.includes("Unit tests") && evHtml.includes("pass ✓"), "Evidence grid should render pass ✓ for tests");
assert(evHtml.includes("GitHub CI") && evHtml.includes("pass ✓"), "Evidence grid should render pass ✓ for CI");
assert(evHtml.includes("Theme screenshots") && evHtml.includes("stale (9999999)"), "Evidence grid should show stale with covered SHA");
assert(evHtml.includes("WebView2 visual") && evHtml.includes("fail ✕"), "Evidence grid should render fail ✕");
assert(evHtml.includes("Fresh-PC") && evHtml.includes("not run"), "Evidence grid should render not run for Fresh-PC");
assert(elements.get("insp-verify-meta").textContent.includes("Stage unknown"), "Unknown stage verification must display checked age/status");

const tlHtml = elements.get("insp-timeline").innerHTML;
assert(tlHtml.includes("R1") && tlHtml.includes("S1"), "Timeline must list item messages");
assert(tlHtml.includes("is-quiet") && tlHtml.includes("R2"), "System sync message in timeline must be dimmed (.is-quiet)");

// 4. J / K keyboard navigation moves through Work items, and R4 shows legacy tests text as unverified (never green)
for (const fn of (docListeners.keydown || [])) {
  fn({ key: "j", target: { tagName: "BODY" }, preventDefault() {} });
}
assert(elements.get("insp-title").textContent === "Doctor skips removed agents", "Pressing J should move selection to R4");
assert(elements.get("insp-legacy-tests").hidden === false && elements.get("insp-legacy-tests").textContent.includes("Unverified report text"), "Legacy tests: line must render only as dimmed unverified text when typed evidence is unknown");
assert(!elements.get("insp-evidence-grid").innerHTML.includes("pass ✓"), "Legacy tests: string must never produce a green pass check");

// Move to R5 then R6 (unassigned broadcast with 2 concurrent runs)
for (const fn of (docListeners.keydown || [])) {
  fn({ key: "j", target: { tagName: "BODY" }, preventDefault() {} });
  fn({ key: "j", target: { tagName: "BODY" }, preventDefault() {} });
}
assert(elements.get("insp-title").textContent === "Audit onboarding diagnostics", "Pressing J twice should reach R6");
assert(elements.get("insp-overlap-box").innerHTML.includes("Overlap risk: 2 concurrent runs"), "R6 Inspector must alert on 2 concurrent runs");
assert(elements.get("insp-broadcast-warn").hidden === false, "Scoped composer must warn when unassigned broadcast ask has no single owner");
assert(elements.get("insp-broadcast-warn").innerHTML.includes("Broadcast ask has no single owner"), "Scoped composer warning text should explain overlap risk");

// Switch kind to FYI -> broadcast warning clears; switch to Hand off -> warning returns
inspKindBtns[1].click(); // FYI
assert(elements.get("insp-broadcast-warn").hidden === true, "Broadcast FYI wakes nobody so warning should hide");
inspKindBtns[3].click(); // Hand off
assert(elements.get("insp-broadcast-warn").hidden === false && elements.get("insp-broadcast-warn").innerHTML.includes("Broadcast handoff"), "Broadcast handoff must trigger single-owner warning");

// Pressing K returns to previous item; return all the way back to R1
for (const fn of (docListeners.keydown || [])) {
  fn({ key: "k", target: { tagName: "BODY" }, preventDefault() {} });
  fn({ key: "k", target: { tagName: "BODY" }, preventDefault() {} });
  fn({ key: "k", target: { tagName: "BODY" }, preventDefault() {} });
}
assert(elements.get("insp-title").textContent === "Add five-theme visual harness", "Pressing K three times should return to R1");

// 5. Scoped composer sends single-agent Ask via reply_in_thread and Approve pre-fills PR target
inspKindBtns[0].click(); // Ask
elements.get("insp-composer-to").value = "S";
elements.get("insp-composer-input").value = "Please rebase before merge";
elements.get("insp-composer-form").dispatch("submit");

Promise.resolve().then(async () => {
  assert(replyCalls.length === 1 && replyCalls[0].rootId === "R1" && replyCalls[0].letter === "S" && replyCalls[0].kind === "ask",
    "Scoped composer Ask to Ben should call reply_in_thread linked to R1: " + JSON.stringify(replyCalls));

  // Single-agent Handoff routes through reply_in_thread with kind=handoff, purpose=work (never run_command)
  inspKindBtns[3].click(); // Hand off
  elements.get("insp-composer-to").value = "S";
  elements.get("insp-composer-to").dispatch("change", { target: elements.get("insp-composer-to") });
  elements.get("insp-composer-input").value = "Take over inspector routing";
  elements.get("insp-composer-form").dispatch("submit");
  await new Promise((r) => setImmediate(r));
  assert(replyCalls.length === 2 && replyCalls[1].rootId === "R1" && replyCalls[1].letter === "S"
    && replyCalls[1].kind === "handoff" && replyCalls[1].purpose === "work" && replyCalls[1].text === "Take over inspector routing",
    "Scoped composer Handoff to Ben must call reply_in_thread with handoff/work: " + JSON.stringify(replyCalls));

  // Broadcast FYI routes through reply_in_thread linked to R1 without literal (re R1) text
  inspKindBtns[1].click(); // FYI
  elements.get("insp-composer-to").value = "all";
  elements.get("insp-composer-to").dispatch("change", { target: elements.get("insp-composer-to") });
  elements.get("insp-composer-input").value = "Holding merge until CI is green";
  elements.get("insp-composer-form").dispatch("submit");
  await new Promise((r) => setImmediate(r));
  assert(replyCalls.length === 3 && replyCalls[2].rootId === "R1" && replyCalls[2].letter === "all"
    && replyCalls[2].kind === "fyi" && replyCalls[2].text === "Holding merge until CI is green",
    "Scoped composer broadcast FYI must call reply_in_thread linked to R1: " + JSON.stringify(replyCalls));

  // Broadcast Ask: choosing Group question (all) clears warning and sends purpose=shared
  inspKindBtns[0].click(); // Ask (target stays all)
  assert(elements.get("insp-broadcast-warn").hidden === false && inspPurposeBtn && inspPurposeBtn.dataset.inspSetPurpose === "shared",
    "Broadcast Ask warning must offer Group question (all) button");
  inspPurposeBtn.click();
  assert(elements.get("insp-broadcast-warn").hidden === true, "Choosing Group question (all) should clear broadcast warning");
  elements.get("insp-composer-input").value = "What did each of you observe?";
  elements.get("insp-composer-form").dispatch("submit");
  await new Promise((r) => setImmediate(r));
  assert(replyCalls.length === 4 && replyCalls[3].rootId === "R1" && replyCalls[3].letter === "all"
    && replyCalls[3].kind === "ask" && replyCalls[3].purpose === "shared",
    "Scoped composer Group question must call reply_in_thread with purpose=shared: " + JSON.stringify(replyCalls));

  // Broadcast Handoff: choosing Review handoff (all) clears warning and sends purpose=review
  inspKindBtns[3].click(); // Hand off (target stays all)
  assert(elements.get("insp-broadcast-warn").hidden === false && inspPurposeBtn && inspPurposeBtn.dataset.inspSetPurpose === "review",
    "Broadcast Handoff warning must offer Review handoff (all) button");
  inspPurposeBtn.click();
  assert(elements.get("insp-broadcast-warn").hidden === true, "Choosing Review handoff (all) should clear broadcast warning");
  elements.get("insp-composer-input").value = "Please review PR #14";
  elements.get("insp-composer-form").dispatch("submit");
  await new Promise((r) => setImmediate(r));
  assert(replyCalls.length === 5 && replyCalls[4].rootId === "R1" && replyCalls[4].letter === "all"
    && replyCalls[4].kind === "handoff" && replyCalls[4].purpose === "review",
    "Scoped composer Review handoff must call reply_in_thread with purpose=review: " + JSON.stringify(replyCalls));

  assert(cmdCalls.length === 0, "Inspector composer must never fall back to run_command pseudo-syntax: " + JSON.stringify(cmdCalls));

  // Approve kind opens approval modal pre-filled with PR 14
  elements.get("insp-composer-to").value = "S";
  elements.get("insp-composer-to").dispatch("change", { target: elements.get("insp-composer-to") });
  inspKindBtns[2].click(); // Approve
  elements.get("insp-composer-form").dispatch("submit");
  await new Promise((r) => setImmediate(r));
  assert(approveCtxCalls === 1, "Approve in scoped composer should call approval_context");
  assert(elements.get("ap-target").value === "PR 14", "Approve modal target should pre-fill PR 14, got: " + elements.get("ap-target").value);

  // 6. Main composer warns on broadcast Ask (@all or plain unaddressed) and clears on named @ben or !fyi
  const cmdInp = elements.get("cmd-input");
  cmdInp.value = "@all implement phase 5";
  cmdInp.dispatch("input");
  assert(elements.get("composer-broadcast-warn").hidden === false, "Main composer must warn on @all ask");
  cmdInp.value = "build the next feature";
  cmdInp.dispatch("input");
  assert(elements.get("composer-broadcast-warn").hidden === false, "Main composer must warn on unaddressed broadcast ask");
  cmdInp.value = "@ben build the next feature";
  cmdInp.dispatch("input");
  assert(elements.get("composer-broadcast-warn").hidden === true, "Main composer warning must clear when a single owner is named");
  cmdInp.value = "!fyi @all status update";
  cmdInp.dispatch("input");
  assert(elements.get("composer-broadcast-warn").hidden === true, "Main composer warning must not fire on !fyi");
  cmdInp.value = "/ask-all status check across repos";
  cmdInp.dispatch("input");
  assert(elements.get("composer-broadcast-warn").hidden === true, "Main composer warning must not fire on explicit /ask-all group question");
  assert(elements.get("composer-mode-pill").textContent === "ASK · Group", "Composer mode pill should show ASK · Group for /ask-all");

  // 7. Conversation tab hides system sync posts by default and shows them when Show system is toggled
  workTabBtns[1].click(); // Conversation
  assert(!elements.get("message-feed").innerHTML.includes("Started Sync All Repos"), "Conversation should hide system sync posts by default");
  assert(elements.get("btn-show-system").textContent.includes("Show system (1)"), "Show system button should report hidden system count: " + elements.get("btn-show-system").textContent);
  elements.get("btn-show-system").click();
  assert(elements.get("message-feed").innerHTML.includes("Started Sync All Repos"), "Toggling Show system should reveal hidden sync posts");

  // 8. Inspector mode switcher toggles between Item and Triage
  inspModeBtns[1].click(); // Triage
  assert(elements.get("inspector-triage-view").hidden === false && elements.get("inspector-item-view").hidden === true, "Triage tab should show Needs You & utility tabs");
  inspModeBtns[0].click(); // Item
  assert(elements.get("inspector-item-view").hidden === false && elements.get("inspector-triage-view").hidden === true, "Inspector tab should return to Work Item view");

  // 9. Active Claims visibility across header pill, Crew Rail badges, and Work Claims strip (R146)
  workTabBtns[0].click(); // Back to Work tab
  const statClaimsEl = elements.get("stat-claims");
  assert(statClaimsEl.textContent.includes("2 Claims"), "Header claims pill should report active claim count: " + statClaimsEl.textContent);
  const agentsHtml = elements.get("agent-grid").innerHTML;
  assert(agentsHtml.includes("crew-claim-badge") && agentsHtml.includes("ui-qa") && agentsHtml.includes("other-work"),
    "Crew Rail should display active claim badges directly on owning agents");
  const claimsCardsHtml = elements.get("work-claims-cards").innerHTML;
  assert(claimsCardsHtml.includes("ui-qa") && claimsCardsHtml.includes("other-work") && claimsCardsHtml.includes("tools/ui_snapshots.py"),
    "Work Active Claims strip should display claim cards with paths");

  // 10. Graphical Branch & Work Flow SVG, Who Needs to Do What Matrix, Pipeline Matrix, and View Switcher
  const graphHtml = elements.get("work-branch-graph").innerHTML;
  assert(graphHtml.includes("<svg") && graphHtml.includes("wbg-trunk-line") && graphHtml.includes("codex/main") && graphHtml.includes("claude/main"),
    "Branch graph SVG should render main trunk and crew branches");
  assert(graphHtml.includes("wbg-node") && graphHtml.includes("wbg-merge-arc") && graphHtml.includes("wbg-handoff-arc"),
    "Branch graph SVG should render work nodes, merge-back arcs, and review handoff arrows");

  const actionHtml = elements.get("work-action-matrix").innerHTML;
  assert(actionHtml.includes("Owner") && actionHtml.includes("Ann") && actionHtml.includes("Ben") && actionHtml.includes("Unassigned"),
    "Action matrix should render Owner, crew agents, and Unassigned rows");
  assert(actionHtml.includes("Approve merge PR #14") || actionHtml.includes("PR #14"),
    "Action matrix should surface pending approval / review actions");

  const stageRibbonHtml = elements.get("work-stage-ribbon").innerHTML;
  const stageMatrixHtml = elements.get("work-stage-matrix").innerHTML;
  assert(stageRibbonHtml.includes("Asked") && stageRibbonHtml.includes("Review") && stageRibbonHtml.includes("Released"),
    "Stage pipeline ribbon should render all lifecycle stages");
  assert(stageMatrixHtml.includes("wsm-table") && stageMatrixHtml.includes("Ann") && stageMatrixHtml.includes("Ben"),
    "Stage matrix should render Crew x Stage grid");

  // 10b. Clicking ribbon stage filters by exact stage (not broad 'active') and toggles/clears cleanly
  const reviewRibbonBtn = ribbonBtns.find((b) => b.dataset.ribbonStage === "review");
  assert(reviewRibbonBtn, "Review ribbon button should be present");
  reviewRibbonBtn.click();
  const reviewFilteredHtml = elements.get("work-list").innerHTML;
  assert(reviewFilteredHtml.includes("Add five-theme visual harness"), "Review ribbon filter must include Review item R1");
  assert(!reviewFilteredHtml.includes("Doctor skips removed agents") && !reviewFilteredHtml.includes("Sam blocked on usage limit") && !reviewFilteredHtml.includes("Audit onboarding diagnostics"),
    "Review ribbon filter must exclude non-Review active/merged items");
  assert(elements.get("work-stage-pill").hidden === false && elements.get("work-stage-pill").innerHTML.includes("Review"),
    "Exact stage filter pill must show active Review stage");
  assert(elements.get("work-stage-ribbon").innerHTML.includes('data-ribbon-stage="review" aria-pressed="true"'),
    "Active ribbon pill must mark aria-pressed=true");

  const workingRibbonBtn = ribbonBtns.find((b) => b.dataset.ribbonStage === "working");
  assert(workingRibbonBtn, "Working ribbon button should be present");
  workingRibbonBtn.click();
  const workingFilteredHtml = elements.get("work-list").innerHTML;
  assert(workingFilteredHtml.includes("Sam blocked on usage limit") && !workingFilteredHtml.includes("Add five-theme visual harness"),
    "Working ribbon filter must show only Working item R5");

  // Clicking the stage filter pill clears exact stage filtering and restores all non-folded items
  elements.get("work-stage-pill").click();
  assert(elements.get("work-stage-pill").hidden === true, "Clearing stage filter pill should hide it");
  const restoredWorkHtml = elements.get("work-list").innerHTML;
  assert(restoredWorkHtml.includes("Add five-theme visual harness") && restoredWorkHtml.includes("Sam blocked on usage limit") && restoredWorkHtml.includes("Audit onboarding diagnostics"),
    "Clearing stage filter should restore all non-folded items");

  const claimsMatrixHtml = elements.get("work-claims-matrix").innerHTML;
  assert(claimsMatrixHtml.includes("ui-qa") && claimsMatrixHtml.includes("bridge.py"),
    "Claims ownership matrix should list all active claims and paths");

  // View switcher toggles modes and persists latchcrew.workView
  workViewBtns[1].click(); // graph
  assert(elements.get("work-pane-work").dataset.workView === "graph" && localStorage.getItem("latchcrew.workView") === "graph",
    "Switching to Branches view should update data-work-view and persist preference");
  assert(elements.get("work-branch-graph").innerHTML.includes("wbg-node-sub"),
    "Expanded Branches view should render node subtitle labels");
  workViewBtns[2].click(); // matrix
  assert(elements.get("work-pane-work").dataset.workView === "matrix", "Matrix view button should activate matrix mode");
  workViewBtns[3].click(); // list
  assert(elements.get("work-pane-work").dataset.workView === "list", "List view button should activate list mode");
  workViewBtns[0].click(); // overview
  assert(elements.get("work-pane-work").dataset.workView === "overview", "Overview view button should return to overview mode");

  // 10c. Review-all actions use latest-round reviewedBy to omit only agents who responded to the latest round
  const r1Item = snap.workItems.find((w) => w.id === "R1");
  const origPending = r1Item.reviewPending;
  const origReviewed = r1Item.reviewedBy;
  r1Item.reviewPending = ["all"];
  r1Item.reviewedBy = ["G"];
  elements.get("work-stage-pill").click(); // triggers renderWorkList
  const matrixRound1 = elements.get("work-action-matrix").innerHTML;
  const annRow1 = matrixRound1.slice(matrixRound1.indexOf("Ann"), matrixRound1.indexOf("Ben"));
  const samRow1 = matrixRound1.slice(matrixRound1.indexOf("Sam"));
  assert(annRow1.includes("Review PR #14"), "Ann should see Review PR #14 when reviewPending=['all'] and reviewedBy=['G']");
  assert(!samRow1.includes("Review PR #14"), "Sam should be omitted when Sam is in latest-round reviewedBy");

  r1Item.reviewedBy = [];
  elements.get("work-stage-pill").click();
  const matrixRound2 = elements.get("work-action-matrix").innerHTML;
  const annRow2 = matrixRound2.slice(matrixRound2.indexOf("Ann"), matrixRound2.indexOf("Ben"));
  const samRow2 = matrixRound2.slice(matrixRound2.indexOf("Sam"));
  assert(annRow2.includes("Review PR #14") && samRow2.includes("Review PR #14"),
    "Both Ann and Sam must see Review PR #14 when a new review-all round clears reviewedBy");
  r1Item.reviewPending = origPending;
  r1Item.reviewedBy = origReviewed;

  // 10d. Open ask inside a thread resolves Reply action to its Work thread root without duplicating older originAsk (S248)
  const g1Item = {
    id: "G1", title: "Follow-up thread work item", owner: "G", originAsk: "R10",
    stage: "working", state: "waiting", pr: null, prReported: "",
    branch: "gemini/main", commit: "", project: "proj-1",
    merged: "unknown", released: "unknown",
    stageVerification: { merged: "unknown", released: "unknown", checkedAt: "", source: "cache", release: null },
    evidence: {},
    messageIds: ["G1", "R10", "R998"], openAsks: ["R998"],
    waitingOn: ["A"], participants: ["R", "G", "A"],
    reviewPending: [], reviewedBy: [], handoffs: [],
    startedAt: isoAgo(1500_000), updatedAt: isoAgo(300_000),
  };
  snap.workItems.push(g1Item);
  snap.openAsks.push({
    key: "msg:R998", id: "R998", frm: "Owner", icon: "★", color: "#22C55E",
    waiting: ["Ann"], text: "Follow-up question inside G1", when: isoAgo(200_000),
  });
  elements.get("work-stage-pill").click();
  const wamWithFollowup = elements.get("work-action-matrix").innerHTML;
  const annSection = wamWithFollowup.slice(wamWithFollowup.indexOf("Ann"), wamWithFollowup.indexOf("Ben"));
  assert(annSection.includes("Reply R998"), "Ann row must show Reply R998 for follow-up ask inside G1");
  assert(!annSection.includes("Reply R10"), "Ann row must not emit a duplicate action labeled with older originAsk R10");
  const replyR998Btn = wamWorkBtns.find((b) => b.textContent.trim() === "Reply R998");
  assert(replyR998Btn && replyR998Btn.dataset.wamWork === "G1",
    "Reply R998 button must target Work thread root G1, got: " + (replyR998Btn ? replyR998Btn.dataset.wamWork : "missing"));
  replyR998Btn.click();
  assert(elements.get("insp-title").textContent === "Follow-up thread work item",
    "Clicking Reply R998 must open G1, not unrelated R1; got: " + elements.get("insp-title").textContent);
  snap.workItems.pop();
  snap.openAsks.pop();

  // 10e. Claims only link to verified work items in the same repo; cross-repo claims fall back to owner filter (S249)
  snap.claims.push({
    slug: "release-scripts", owner: "Ben", ownerLetter: "S", repo: "SampleTools",
    paths: ["scripts/release.py"], since: isoAgo(300_000),
  });
  elements.get("work-stage-pill").click();
  const uiQaCard = claimCardBtns[0];
  const otherRepoCard = claimCardBtns[claimCardBtns.length - 1];
  assert(uiQaCard && uiQaCard.dataset.claimWork === "R1",
    "Verified same-repo ui-qa claim should link to R1, got: " + (uiQaCard ? uiQaCard.dataset.claimWork : "missing"));
  assert(otherRepoCard && otherRepoCard.dataset.claimWork === "",
    "Cross-repo release-scripts claim in SampleTools must NOT link to SampleApp item R1, got: " + (otherRepoCard ? otherRepoCard.dataset.claimWork : "missing"));
  assert(elements.get("work-claims-matrix").innerHTML.includes("release-scripts"),
    "Claims matrix should render cross-repo claim row");
  otherRepoCard.click();
  assert(elements.get("work-agent-pill").hidden === false && elements.get("work-agent-pill").innerHTML.includes("Ben"),
    "Clicking an unlinked cross-repo claim card should fall back to filtering by owner Ben");
  otherRepoCard.click(); // toggle owner filter back off
  assert(elements.get("work-agent-pill").hidden === true, "Toggling owner filter off should hide work-agent-pill");
  snap.claims.pop();

  // 11. Composer wrapping textarea: Shift+Enter does not submit; Enter submits (R147)
  assert(elements.get("cmd-input").tagName === "TEXTAREA", "Main composer #cmd-input must be a wrapping <textarea>");
  assert(elements.get("insp-composer-input").tagName === "TEXTAREA", "Inspector composer #insp-composer-input must be a wrapping <textarea>");
  cmdInp.value = "First line";
  cmdInp.dispatch("keydown", { key: "Enter", shiftKey: true });
  assert(cmdInp.value === "First line", "Shift+Enter in #cmd-input must NOT clear/submit the draft");

  // Owner dispositions leave normal views, remain inspectable under Resolved, and restore cleanly.
  const dispositionItem = snap.workItems.find((i) => i.id === "R1");
  function filterWork(key) {
    elements.get("work-stage-filters").dispatch("click", { target: {
      closest() { return { dataset: { workStage: key } }; }
    }});
  }
  for (const [outcome, label] of [["released", "Released"], ["not_pursuing", "Not pursuing"], ["informational", "Informational"]]) {
    dispositionItem.resolution = { outcome, label };
    filterWork("");
    assert(!elements.get("work-list").innerHTML.includes(dispositionItem.title), "Resolved cards must leave normal Work views");
    filterWork("resolved");
    const resolvedHtml = elements.get("work-list").innerHTML;
    assert(resolvedHtml.includes(dispositionItem.title), "Resolved filter must retain the card");
    assert(resolvedHtml.includes(label), "Resolved card must display its disposition");
    assert(!resolvedHtml.includes("Doctor skips removed agents"), "Resolved filter must exclude active cards");
  }
  dispositionItem.resolution = {};
  filterWork("");
  assert(elements.get("work-list").innerHTML.includes(dispositionItem.title), "Reopened cards return to normal Work views");
  assert(elements.has("work-leader") && elements.has("btn-work-assign"), "Inspector needs team leader assignment controls");

  // 12. 'done' state: filter chip, Done badge (even when owner is rate-limited), and sort below active
  assert(elements.get("work-stage-filters").innerHTML.includes('data-work-stage="done"'), "Work stage filters must render Done chip");
  const doneItem = {
    id: "G8", title: "Finished CSS polish", owner: "G", originAsk: "G8",
    stage: "working", state: "done", pr: null, prReported: "",
    branch: "gemini/main", commit: fullSha, project: "proj-1",
    merged: "unknown", released: "unknown",
    stageVerification: { merged: "unknown", released: "unknown", checkedAt: "", source: "cache", release: null },
    evidence: {},
    messageIds: ["G8"], openAsks: [],
    startedAt: isoAgo(300_000), updatedAt: isoAgo(10_000),
  };
  snap.workItems.unshift(doneItem);
  filterWork("");
  const allWithDoneHtml = elements.get("work-list").innerHTML;
  assert(allWithDoneHtml.includes("work-row is-done") && allWithDoneHtml.includes("work-chip is-done") && allWithDoneHtml.includes("Done"),
    "Done work item must render .is-done row and Done badge");
  assert(allWithDoneHtml.indexOf("Add five-theme visual harness") < allWithDoneHtml.indexOf("Finished CSS polish")
    && allWithDoneHtml.indexOf("Audit onboarding diagnostics") < allWithDoneHtml.indexOf("Finished CSS polish"),
    "Done work item must sort below active items even with newer updatedAt");
  filterWork("active");
  assert(!elements.get("work-list").innerHTML.includes("Finished CSS polish"), "Active filter must exclude done work items");
  filterWork("done");
  const doneOnlyHtml = elements.get("work-list").innerHTML;
  assert(doneOnlyHtml.includes("Finished CSS polish") && !doneOnlyHtml.includes("Add five-theme visual harness"),
    "Done filter must show only done work items");
  assert(elements.get("insp-chips").innerHTML.includes("work-chip is-done"),
    "Inspector header must display Done badge for done work item");
  snap.workItems.shift();
  filterWork("");

  // 13. Soft-linked follow-ups render in Inspector timeline and Full thread modal (without polluting multi-ID notes)
  const softFollowup = {
    id: "A2", frm: "Ann", letter: "A", color: "#F59E0B", icon: "◆", session: "cli",
    to: ["Ben"], topic: "", kind: "fyi", when: isoAgo(950_000), timeShort: "14:33:00", dateShort: "12-18 14:33",
    re: [], closes: [], waiting: [], subject: "R1 received, starting review",
    body: "", isOpenAsk: false, isRevoked: false, isChatApprove: false,
    branch: "", commit: "", tests: "", purpose: "", receipts: [], taken: [], needsTake: false,
  };
  const multiIdNote = {
    id: "A3", frm: "Ann", letter: "A", color: "#F59E0B", icon: "◆", session: "cli",
    to: ["Ben"], topic: "", kind: "fyi", when: isoAgo(940_000), timeShort: "14:34:00", dateShort: "12-18 14:34",
    re: [], closes: [], waiting: [], subject: "Status note covering R1 and R6",
    body: "", isOpenAsk: false, isRevoked: false, isChatApprove: false,
    branch: "", commit: "", tests: "", purpose: "", receipts: [], taken: [], needsTake: false,
  };
  // Cites R1 and an older message this window hasn't loaded: the bus left it out of R1, so the window must too.
  const unseenIdNote = { ...multiIdNote, id: "A5", subject: "Status note covering R1 and G77" };
  snap.messages.push(softFollowup, multiIdNote, unseenIdNote);
  const r1ForSoft = snap.workItems.find((w) => w.id === "R1");
  r1ForSoft.messageIds = ["R1", "R2", "S1", "A4", "A2"];
  filterWork("");
  const softTlHtml = elements.get("insp-timeline").innerHTML;
  assert(softTlHtml.includes('data-tl-msg="A2"') && softTlHtml.includes('is-soft-linked') && softTlHtml.includes("insp-tl-soft"),
    "Inspector timeline must render soft-linked follow-up A2 with follow-up indicator");
  assert(!softTlHtml.includes('data-tl-msg="A3"'),
    "Multi-ID note A3 must not be pulled into R1 timeline");
  assert(!softTlHtml.includes('data-tl-msg="A5"'),
    "A note the bus did not link to R1 must not be pulled into its timeline");
  assert(!softTlHtml.includes('is-soft-linked" data-tl-msg="S1"'),
    "Hard-linked reply S1 must not be marked soft-linked");

  // Full thread modal merges soft-linked follow-ups (both in snapshot and older via get_detail)
  elements.get("btn-insp-open-thread").click();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  const fullThreadHtml = elements.get("detail-history").innerHTML;
  assert(fullThreadHtml.includes("received, starting review") && fullThreadHtml.includes("older soft-linked follow-up from history"),
    "Full thread modal must include soft-linked follow-ups from snapshot and detail fetch");
  assert(fullThreadHtml.includes("msg-card is-soft-linked") && fullThreadHtml.includes("insp-tl-soft"),
    "Full thread modal must mark soft-linked follow-ups clearly");

  console.log("PHASE4_WORK_INSPECTOR_OK");
}).catch((err) => {
  console.error(err);
  process.exit(1);
});
"""


class WorkListInspectorTests(unittest.TestCase):
    def test_phase4_markup_and_projects_hook(self) -> None:
        html = INDEX_HTML.read_text(encoding="utf-8")
        css = STYLE_CSS.read_text(encoding="utf-8")
        proj_js = PROJECTS_JS.read_text(encoding="utf-8")

        for el_id in (
            "stat-claims",
            "work-view-switcher",
            "work-claims-bar",
            "work-overview-grid",
            "work-branch-graph",
            "work-action-matrix",
            "work-stage-ribbon",
            "work-stage-matrix",
            "work-claims-matrix",
            "work-list",
            "work-toolbar",
            "work-stage-filters",
            "work-stage-pill",
            "work-shipped-fold",
            "btn-show-system",
            "composer-broadcast-warn",
            "inspector-mode-bar",
            "inspector-item-view",
            "inspector-triage-view",
            "insp-branches",
            "insp-overlap-box",
            "insp-evidence-grid",
            "insp-timeline",
            "insp-composer",
            "insp-broadcast-warn",
        ):
            self.assertIn(f'id="{el_id}"', html, f"missing id={el_id} in ui/index.html")

        self.assertIn('<textarea', html)
        self.assertRegex(html, r'<textarea[^>]*id="cmd-input"')
        self.assertRegex(html, r'<textarea[^>]*id="insp-composer-input"')

        for rule in (
            ".work-row",
            ".work-row.is-done",
            ".work-track",
            ".work-step.is-blk",
            ".work-chip.is-warn",
            ".work-chip.is-done",
            ".work-claims-bar",
            ".work-branch-graph",
            ".work-matrix-table",
            ".stage-ribbon-pill.active",
            ".wsm-table",
            ".crew-claim-badge",
            ".insp-branches",
            ".insp-evidence-grid",
            ".insp-timeline",
            ".insp-tl-row.is-soft-linked",
            ".insp-tl-soft",
            ".msg-card.is-soft-linked",
            ".insp-broadcast-warn",
            ".composer-broadcast-warn",
        ):
            self.assertIn(rule, css, f"missing CSS rule {rule} in ui/style.css")

        self.assertIn("__LC_PROJECTS__", proj_js)
        self.assertIn("latchcrew:projects", proj_js)

    def test_snapshot_fixture_covers_all_phase4_stages_and_privacy(self) -> None:
        snap = ui_snapshots.build_fixture_snapshot()
        stages = {w["stage"] for w in snap["workItems"]}
        self.assertTrue({"asked", "working", "review", "merged", "released"}.issubset(stages))
        self.assertTrue(any(w["state"] == "blocked" for w in snap["workItems"]))
        self.assertTrue(any(w["stage"] == "merged" and w.get("released") != "verified" for w in snap["workItems"]))
        self.assertTrue(any(w["owner"] == "" for w in snap["workItems"]))
        self.assertTrue(snap.get("projects") and snap["projects"][0].get("baseBranch"))
        self.assertTrue(snap["projects"][0].get("allowedBranches"))

    def test_phase4_work_list_and_inspector_in_node(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        with tempfile.TemporaryDirectory(prefix="lc-phase4-test-") as tmp:
            script = os.path.join(tmp, "phase4_harness.js")
            with open(script, "w", encoding="utf-8") as fh:
                fh.write(textwrap.dedent(NODE_PHASE4_HARNESS))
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
            f"Phase 4 harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )
        self.assertIn("PHASE4_WORK_INSPECTOR_OK", proc.stdout)

    def test_live_work_tab_refreshes_on_message_arrival_in_node(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        harness = r"""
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
    id, tagName: tag.toUpperCase(), hidden, disabled: false, checked: false,
    value: "", textContent: "", innerHTML: "", placeholder: "", title: "", dataset: {},
    scrollTop: 0, scrollHeight: 0, clientHeight: 0,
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
    click() { if (!el.disabled) el.dispatch("click"); },
    focus() {}, select() {}, scrollIntoView() {},
    querySelectorAll() { return []; }, querySelector() { return null; }, closest() { return null; },
  };
  return el;
}

const elements = new Map();
const idRe = /<([a-z0-9]+)([^>]*\bid="([^"]+)"[^>]*)>/gi;
let m;
while ((m = idRe.exec(html)) !== null) {
  const [, tag, attrs, id] = m;
  const clsMatch = /\bclass="([^"]*)"/i.exec(attrs);
  const el = makeEl(id, tag, clsMatch ? clsMatch[1] : "", /\bhidden\b/i.test(attrs));
  if (/\bchecked\b/i.test(attrs)) el.checked = true;
  elements.set(id, el);
}

const document = {
  hidden: false,
  documentElement: { dataset: {}, classList: makeClassList("") },
  getElementById(id) {
    if (!elements.has(id)) elements.set(id, makeEl(id));
    return elements.get(id);
  },
  querySelector(sel) { return sel === ".quick-bar" ? makeEl("quick-bar") : null; },
  querySelectorAll() { return []; },
  addEventListener() {},
};
const storage = new Map();
const localStorage = {
  getItem(k) { return storage.has(k) ? storage.get(k) : null; },
  setItem(k, v) { storage.set(k, String(v)); },
  removeItem(k) { storage.delete(k); },
};

const t0 = "2026-12-23T09:00:00Z";
const t1 = "2026-12-23T09:01:00Z";
const msgR1 = {
  id: "R1", frm: "Owner", letter: "R", color: "#22C55E", icon: "★", session: "",
  to: ["Ben"], topic: "work-ui", kind: "ask", when: t0, timeShort: "09:00:00", dateShort: "12-23 09:00",
  re: [], closes: [], waiting: ["Ben"], waitingLetters: ["S"], subject: "Refresh Work tab on new messages",
  body: "", isOpenAsk: true, isRevoked: false, isChatApprove: false,
  branch: "", commit: "", tests: "", purpose: "", receipts: [], taken: [], needsTake: false,
};
const msgA2 = {
  id: "A2", frm: "Ann", letter: "A", color: "#F59E0B", icon: "◆", session: "cli",
  to: ["Ben"], topic: "", kind: "fyi", when: t0, timeShort: "09:00:00", dateShort: "12-23 09:00",
  re: [], closes: [], waiting: [], subject: "R1 received, checking styles",
  body: "", isOpenAsk: false, isRevoked: false, isChatApprove: false,
  branch: "", commit: "", tests: "", purpose: "", receipts: [], taken: [], needsTake: false,
};
const msgR9 = {
  id: "R9", frm: "Owner", letter: "R", color: "#22C55E", icon: "★", session: "",
  to: ["Sam"], topic: "docs", kind: "ask", when: t1, timeShort: "09:01:00", dateShort: "12-23 09:01",
  re: [], closes: [], waiting: ["Sam"], waitingLetters: ["G"], subject: "Update install notes",
  body: "", isOpenAsk: true, isRevoked: false, isChatApprove: false,
  branch: "", commit: "", tests: "", purpose: "", receipts: [], taken: [], needsTake: false,
};
const msgA4Older = {
  id: "A4", frm: "Ann", letter: "A", color: "#F59E0B", icon: "◆", session: "cli",
  to: ["Ben"], topic: "", kind: "fyi", when: t0, timeShort: "09:00:30", dateShort: "12-23 09:00",
  re: [], closes: [], waiting: [], subject: "R1 archived follow-up loaded via detail",
  body: "", isOpenAsk: false, isRevoked: false, isChatApprove: false,
  branch: "", commit: "", tests: "", purpose: "", receipts: [], taken: [], needsTake: false,
};

function makeSnap(messages, workItems) {
  return {
    busDir: "/sample/latchcrew",
    readonly: false,
    version: "10.0.0",
    updater: { phase: "current", configured: true, currentVersion: "10.0.0", latestVersion: "10.0.0", updateAvailable: false },
    shownAgents: ["A", "S", "G"],
    parties: {
      A: { icon: "◆", color: "#F59E0B", name: "Ann" },
      S: { icon: "▲", color: "#38BDF8", name: "Ben" },
      G: { icon: "●", color: "#A78BFA", name: "Sam" },
      R: { icon: "★", color: "#22C55E", name: "Owner" },
    },
    dispatcher: { running: true, paused: false, warn: "" },
    agents: [
      { letter: "A", name: "Ann", role: "Claude", icon: "◆", color: "#F59E0B", running: false, state: "idle", status: "Ready" },
      { letter: "S", name: "Ben", role: "Codex", icon: "▲", color: "#38BDF8", running: false, state: "idle", status: "Ready" },
      { letter: "G", name: "Sam", role: "Antigravity", icon: "●", color: "#A78BFA", running: false, state: "idle", status: "Ready" },
    ],
    needs: [], openAsks: [], checklists: [], claims: [], tasks: [], topics: ["work-ui"],
    messages,
    threads: [{ id: "R1", root: msgR1, messages: [msgR1], reply_count: 0, open_count: 1, unread_count: 0, latest_when: t0 }],
    workItems,
    totalMessages: messages.length,
    runs: { A: [], S: [], G: [] },
    doctor: { running: false, ran: false, lines: [] },
  };
}

let currentSnap = makeSnap([msgR1], [
  {
    id: "R1", title: "Refresh Work tab on new messages", owner: "S", originAsk: "R1",
    stage: "working", state: "waiting_on_you", pr: null, prReported: "",
    branch: "codex/main", commit: "", project: "", merged: "unknown", released: "unknown",
    stageVerification: { merged: "unknown", released: "unknown", checkedAt: "", source: "cache", release: null },
    evidence: {}, messageIds: ["R1"], openAsks: ["R1"], startedAt: t0, updatedAt: t0,
  },
]);

const detailCalls = [];
let pollFn = null;
const windowObj = {
  pywebview: {
    api: {
      async get_snapshot() { return currentSnap; },
      async get_detail(key) {
        detailCalls.push(key);
        if (key === "msg:A4") return { key, history: [msgA4Older] };
        return { key, history: [msgR1] };
      },
      async get_whats_new() { return { show: false, items: [] }; },
    },
  },
  addEventListener() {},
  removeEventListener() {},
  matchMedia() { return { matches: false }; },
};

const ctx = {
  window: windowObj, document, console,
  Intl, Date, Set, Map, Promise, Number, Math, JSON, String, Array, Object, Boolean,
  localStorage,
  setTimeout() { return 0; },
  clearTimeout() {},
  setInterval(fn) { pollFn = fn; return 1; },
  clearInterval() {},
};
ctx.globalThis = ctx;

vm.runInNewContext(appCode, ctx, { filename: "app.js" });

function assert(cond, msg) {
  if (!cond) throw new Error("ASSERTION FAILED: " + msg);
}

async function flush() {
  for (let i = 0; i < 6; i++) await new Promise((r) => setImmediate(r));
}

(async () => {
  await flush();
  assert(typeof pollFn === "function", "Live mode must schedule polling interval");
  assert(elements.get("work-list").innerHTML.includes("Refresh Work tab on new messages"), "Initial Work list must render R1");
  assert(!elements.get("insp-timeline").innerHTML.includes("A2"), "Initial timeline should not contain A2 yet");

  // Message arrives: soft-linked follow-up A2 on R1 (with identical updatedAt!) + new item R9
  currentSnap = makeSnap([msgR1, msgA2, msgR9], [
    {
      id: "R9", title: "Update install notes", owner: "G", originAsk: "R9",
      stage: "asked", state: "waiting", pr: null, prReported: "",
      branch: "gemini/main", commit: "", project: "", merged: "unknown", released: "unknown",
      stageVerification: { merged: "unknown", released: "unknown", checkedAt: "", source: "cache", release: null },
      evidence: {}, messageIds: ["R9"], openAsks: ["R9"], startedAt: t1, updatedAt: t1,
    },
    {
      id: "R1", title: "Refresh Work tab on new messages", owner: "S", originAsk: "R1",
      stage: "working", state: "waiting_on_you", pr: null, prReported: "",
      branch: "codex/main", commit: "", project: "", merged: "unknown", released: "unknown",
      stageVerification: { merged: "unknown", released: "unknown", checkedAt: "", source: "cache", release: null },
      evidence: {}, messageIds: ["R1", "A2"], openAsks: ["R1"], startedAt: t0, updatedAt: t0,
    },
  ]);
  pollFn();
  await flush();

  assert(elements.get("work-list").innerHTML.includes("Update install notes"),
    "Work list must refresh when new item R9 arrives");
  assert(elements.get("insp-timeline").innerHTML.includes('data-tl-msg="A2"') && elements.get("insp-timeline").innerHTML.includes("is-soft-linked"),
    "Inspector timeline must refresh immediately when soft-linked follow-up A2 arrives");
  assert(elements.get("work-col-meta").textContent === "2 active",
    "Work tab meta should reflect 2 active items, got: " + elements.get("work-col-meta").textContent);

  // Another message arrives: R1 becomes 'done' (newest updatedAt) + references older soft-linked A4 outside snap.messages
  currentSnap = makeSnap([msgR1, msgA2, msgR9], [
    {
      id: "R1", title: "Refresh Work tab on new messages", owner: "S", originAsk: "R1",
      stage: "working", state: "done", pr: null, prReported: "",
      branch: "codex/main", commit: "", project: "", merged: "unknown", released: "unknown",
      stageVerification: { merged: "unknown", released: "unknown", checkedAt: "", source: "cache", release: null },
      evidence: {}, messageIds: ["R1", "A4", "A2"], openAsks: [], startedAt: t0, updatedAt: "2026-12-23T09:05:00Z",
    },
    {
      id: "R9", title: "Update install notes", owner: "G", originAsk: "R9",
      stage: "asked", state: "waiting", pr: null, prReported: "",
      branch: "gemini/main", commit: "", project: "", merged: "unknown", released: "unknown",
      stageVerification: { merged: "unknown", released: "unknown", checkedAt: "", source: "cache", release: null },
      evidence: {}, messageIds: ["R9"], openAsks: ["R9"], startedAt: t1, updatedAt: t1,
    },
  ]);
  // Ensure totalMessages increments to simulate newly arrived closing message
  currentSnap.totalMessages = 4;
  pollFn();
  await flush();

  const updatedListHtml = elements.get("work-list").innerHTML;
  assert(updatedListHtml.includes("work-chip is-done") && updatedListHtml.includes("Done"),
    "Work list must update R1 to Done badge when closing message arrives");
  assert(updatedListHtml.indexOf("Update install notes") < updatedListHtml.indexOf("Refresh Work tab on new messages"),
    "Newly-done R1 must sort below active R9");
  assert(elements.get("work-col-meta").textContent === "1 active · 1 done",
    "Work meta should update to 1 active · 1 done, got: " + elements.get("work-col-meta").textContent);
  assert(detailCalls.includes("msg:A4"),
    "Inspector must fetch missing soft-linked follow-up A4 via get_detail: " + JSON.stringify(detailCalls));
  assert(elements.get("insp-timeline").innerHTML.includes("R1 archived follow-up loaded via detail"),
    "Inspector timeline must render fetched older soft-linked follow-up A4");

  console.log("LIVE_WORK_REFRESH_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
        with tempfile.TemporaryDirectory(prefix="lc-work-refresh-test-") as tmp:
            script = os.path.join(tmp, "live_refresh_harness.js")
            with open(script, "w", encoding="utf-8") as fh:
                fh.write(textwrap.dedent(harness))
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
            f"Live work refresh harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )
        self.assertIn("LIVE_WORK_REFRESH_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
