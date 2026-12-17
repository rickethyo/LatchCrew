#!/usr/bin/env python3
"""Tests for LatchCrew in-app updater UI (ui/index.html, ui/app.js, ui/style.css).

Verifies static markup/theme integrity and executes the real ui/app.js in Node
against a minimal DOM + mock pywebview bridge (no network, no real installer).
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI_DIR = ROOT / "ui"
INDEX_HTML = UI_DIR / "index.html"
APP_JS = UI_DIR / "app.js"
STYLE_CSS = UI_DIR / "style.css"
SETUP_HTML = UI_DIR / "setup.html"
SETUP_JS = UI_DIR / "setup.js"
SETUP_CSS = UI_DIR / "setup.css"
AMBIENT_JS = UI_DIR / "turnhub-ambient.js"


NODE_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");

const [appJsPath, htmlPath] = process.argv.slice(-2);
const html = fs.readFileSync(htmlPath, "utf8");
const appCode = fs.readFileSync(appJsPath, "utf8");

function makeClassList(initial = "") {
  const set = new Set(String(initial || "").split(/\s+/).filter(Boolean));
  return {
    add(...cls) { cls.forEach((c) => { if (c) set.add(c); }); },
    remove(...cls) { cls.forEach((c) => set.delete(c)); },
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

function makeEl(id = "", tag = "div", initClass = "", hidden = false) {
  const attrs = {};
  const listeners = {};
  const classList = makeClassList(initClass);
  const el = {
    id,
    tagName: tag.toUpperCase(),
    hidden: Boolean(hidden),
    disabled: false,
    textContent: "",
    innerHTML: "",
    value: "",
    title: "",
    placeholder: "",
    dataset: {},
    style: {},
    scrollHeight: 0,
    scrollTop: 0,
    clientHeight: 0,
    classList,
    get className() { return classList.toString(); },
    set className(v) {
      const next = makeClassList(v);
      el.classList = next;
      // keep reference synced for helper
      classListRef.current = next;
    },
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
  const classListRef = { current: classList };
  return el;
}

// Parse all element IDs from ui/index.html so every real ID exists in mock DOM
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
      return ["detail-modal", "reply-modal", "approve-modal", "settings-modal", "update-modal"]
        .map((id) => elements.get(id)).filter(Boolean);
    }
    return [];
  },
  addEventListener(ev, fn) { (docListeners[ev] = docListeners[ev] || []).push(fn); },
};

const calls = [];
let currentSnap = {
  busDir: "/tmp/latchcrew-bus",
  readonly: false,
  dispatcher: { running: true, paused: false, warn: "" },
  agents: [],
  parties: {},
  needs: [],
  openAsks: [],
  checklists: [],
  claims: [],
  tasks: [],
  topics: [],
  messages: [],
  totalMessages: 0,
  runs: { A: [], S: [], G: [] },
  doctor: { running: false, ran: false, lines: [] },
};

const mockApi = {
  async get_snapshot() { return JSON.parse(JSON.stringify(currentSnap)); },
  async check_updates() {
    calls.push(["check_updates"]);
    return { ok: true, phase: "checking" };
  },
  async download_update() {
    calls.push(["download_update"]);
    return { ok: true, phase: "downloading" };
  },
  async install_update(...args) {
    calls.push(["install_update", ...args]);
    return { ok: true, phase: "installing" };
  },
  async reply_in_thread(...args) {
    calls.push(["reply_in_thread", ...args]);
    return { ok: true, id: "R99", output: "Reply sent in conversation." };
  },
};

const windowObj = {
  pywebview: { api: mockApi },
  addEventListener() {},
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
  localStorage: { getItem() { return null; }, setItem() {} },
  setTimeout(fn) { return 0; },
  clearTimeout() {},
  setInterval() { return 0; },
  clearInterval() {},
};
ctx.globalThis = ctx;

vm.runInNewContext(appCode, ctx, { filename: "app.js" });

function tick() {
  return new Promise((r) => setImmediate(r));
}

async function applySnap(updater, extra = {}) {
  currentSnap = { ...currentSnap, readonly: false, ...extra, updater };
  // Trigger visibilitychange refresh which calls refresh(false) in app.js
  for (const fn of (docListeners.visibilitychange || [])) fn();
  await tick();
  await tick();
}

function assert(cond, msg) {
  if (!cond) throw new Error("ASSERTION FAILED: " + msg);
}

(async () => {
  await tick();
  await tick();

  // 1. Unconfigured / missing snap.updater -> disabled explanatory state, banner hidden
  const banner = document.getElementById("update-banner");
  assert(banner.hidden === true, "banner must stay hidden when unconfigured");
  assert(document.getElementById("upd-disabled-banner").hidden === false, "disabled banner must explain unconfigured state");
  assert(document.getElementById("upd-status-pill").textContent === "Unconfigured", "status pill must be Unconfigured");
  assert(document.getElementById("btn-upd-check").disabled === true, "check button must be disabled when unconfigured");
  assert(document.getElementById("btn-upd-download").hidden === true, "download button must be hidden when unconfigured");
  assert(document.getElementById("btn-upd-install").hidden === true, "install button must be hidden when unconfigured");

  // 2. Configured & up to date (exact S14/S16 bridge.py schema: current_version, phase="current", no repo key)
  await applySnap({
    configured: true,
    current_version: "8.1.1",
    latest_version: "8.1.1",
    update_available: false,
    phase: "current",
    progress: 0,
    error: "",
    release_url: "https://github.com/rickethyo/LatchCrew/releases",
    notes: "",
  });
  assert(document.getElementById("mode-chip").textContent === "v8.1.1 · Live", "mode-chip should show current version 8.1.1");
  assert(banner.hidden === true, "banner must stay hidden when up to date");
  assert(document.getElementById("upd-disabled-banner").hidden === true, "disabled banner hidden when configured");
  assert(document.getElementById("upd-status-pill").textContent === "✓ Up to Date", "phase=current must show Up to Date");
  assert(document.getElementById("upd-modal-sub").textContent.includes("rickethyo/LatchCrew"), "repo should be derived from release_url");
  assert(document.getElementById("btn-upd-check").disabled === false, "check button enabled when configured");
  document.getElementById("btn-upd-check").click();
  await tick();
  assert(calls.length === 1 && calls[0][0] === "check_updates", "clicking check must call check_updates");

  // 3. Update available (exact S14/S16 bridge.py schema: top-level notes & release_url, no nested release)
  await applySnap({
    configured: true,
    current_version: "8.1.1",
    latest_version: "8.2.0",
    update_available: true,
    phase: "available",
    progress: 0,
    error: "",
    release_url: "https://github.com/rickethyo/LatchCrew/releases/tag/v8.2.0",
    notes: "Adds multi-user updater support.",
  });
  assert(banner.hidden === false, "banner must appear when newer version is available");
  assert(document.getElementById("upd-banner-pill").textContent === "UPDATE AVAILABLE", "banner pill should say UPDATE AVAILABLE");
  assert(document.getElementById("upd-banner-text").textContent.includes("v8.2.0"), "banner should include latest version");
  assert(document.getElementById("upd-banner-text").textContent.includes("v8.1.1"), "banner should include current version");
  assert(document.getElementById("btn-updates").textContent === "↑ v8.2.0", "topbar button should show available version");
  assert(document.getElementById("btn-upd-download").hidden === false && document.getElementById("btn-upd-download").disabled === false, "download button should be enabled on S14/S16 schema");
  assert(document.getElementById("btn-upd-install").hidden === true, "install button must stay hidden before download");
  assert(document.getElementById("upd-notes").textContent.includes("multi-user updater"), "top-level release notes should render");
  assert(document.getElementById("upd-release-link").hidden === false && document.getElementById("upd-release-link").textContent.includes("v8.2.0"), "release_url should display");
  document.getElementById("btn-upd-download").click();
  await tick();
  assert(calls[calls.length - 1][0] === "download_update", "clicking download must invoke download_update");

  // Dismiss banner hides it for v8.2.0
  document.getElementById("btn-upd-banner-dismiss").click();
  assert(banner.hidden === true, "dismissing banner hides it");

  // 4. Update available with explicit missing SHA-256 -> download blocked for safety
  const sha = "a".repeat(64);
  await applySnap({
    configured: true,
    repo: "rickethyo/LatchCrew",
    currentVersion: "8.1.1",
    latestVersion: "8.3.0",
    updateAvailable: true,
    phase: "available",
    release: {
      version: "8.3.0",
      tag: "v8.3.0",
      notes: "Missing checksum test",
      asset_name: "LatchCrew-Setup.exe",
      size: 1024,
      sha256: null,
    },
  });
  assert(banner.hidden === false, "new version 8.3.0 should re-show banner");
  assert(document.getElementById("btn-upd-download").disabled === true, "download must be disabled when sha256 is explicitly missing");
  assert(document.getElementById("btn-upd-banner-action").disabled === true, "banner download must be disabled when sha256 is missing");
  assert(document.getElementById("upd-sha-pill").textContent.includes("No SHA-256"), "missing checksum badge must be shown");

  // 5. Downloading progress state (exact S16 numeric progress 0..100)
  await applySnap({
    configured: true,
    current_version: "8.1.1",
    latest_version: "8.2.0",
    update_available: true,
    phase: "downloading",
    progress: 45.4,
    error: "",
    release_url: "https://github.com/rickethyo/LatchCrew/releases/tag/v8.2.0",
    notes: "Adds multi-user updater support.",
  });
  assert(banner.hidden === false, "banner visible during download");
  assert(document.getElementById("upd-progress-box").hidden === false, "modal progress box visible during download");
  assert(document.getElementById("upd-progress-track").getAttribute("aria-valuenow") === "45", "progress bar should report 45%");
  assert(document.getElementById("btn-updates").textContent === "↓ 45%", "topbar button should show 45% during download");
  assert(document.getElementById("btn-upd-check").disabled === true, "check disabled while downloading");
  assert(document.getElementById("btn-upd-download").disabled === true, "download disabled while downloading");

  // 6. Ready to install (exact S16 phase="ready") -> explicit confirmation required; NO silent install!
  await applySnap({
    configured: true,
    current_version: "8.1.1",
    latest_version: "8.2.0",
    update_available: true,
    phase: "ready",
    progress: 100,
    error: "",
    release_url: "https://github.com/rickethyo/LatchCrew/releases/tag/v8.2.0",
    notes: "Adds multi-user updater support.",
  });
  const callsBeforeInstall = calls.length;
  assert(banner.hidden === false, "banner visible when phase=ready");
  assert(document.getElementById("upd-banner-pill").textContent === "READY TO INSTALL", "banner pill should say READY TO INSTALL");
  assert(document.getElementById("btn-upd-install").hidden === false && document.getElementById("btn-upd-install").disabled === false, "install button enabled when phase=ready");

  // Clicking banner action opens modal confirmation without launching installer
  document.getElementById("btn-upd-banner-action").click();
  await tick();
  assert(document.getElementById("update-modal").hidden === false, "banner install opens modal");
  assert(document.getElementById("upd-install-confirm").hidden === false, "banner install opens explicit confirm panel");
  assert(calls.length === callsBeforeInstall, "install_update must NOT be called before explicit confirmation");

  // Cancel confirmation does not install
  document.getElementById("btn-upd-confirm-cancel").click();
  assert(document.getElementById("upd-install-confirm").hidden === true, "cancel hides confirmation panel");
  assert(calls.length === callsBeforeInstall, "cancel must not call install_update");

  // Clicking Install button in modal footer opens confirmation, still no install call
  document.getElementById("btn-upd-install").click();
  assert(document.getElementById("upd-install-confirm").hidden === false, "footer install button opens confirmation");
  assert(calls.length === callsBeforeInstall, "footer install button alone must not call install_update");

  // Explicit Confirm button invokes install_update(true) (never silent!)
  document.getElementById("btn-upd-confirm-yes").click();
  await tick();
  assert(calls.length === callsBeforeInstall + 1, "confirming must call install_update once");
  assert(JSON.stringify(calls[calls.length - 1]) === JSON.stringify(["install_update", true]), "install_update must receive confirmed=true only");

  // 6b. Installer started state (exact S16 phase="installer_started")
  await applySnap({
    configured: true,
    current_version: "8.1.1",
    latest_version: "8.2.0",
    update_available: true,
    phase: "installer_started",
    progress: 100,
    error: "",
    release_url: "https://github.com/rickethyo/LatchCrew/releases/tag/v8.2.0",
    notes: "Adds multi-user updater support.",
  });
  assert(document.getElementById("upd-status-pill").textContent === "✓ Installer Launched", "phase=installer_started should show Installer Launched");
  assert(document.getElementById("upd-banner-pill").textContent === "INSTALLER LAUNCHED", "banner should show INSTALLER LAUNCHED");
  assert(document.getElementById("btn-upd-install").hidden === true, "install button hidden once installer launched");

  // 7. Error state
  await applySnap({
    configured: true,
    current_version: "8.1.1",
    latest_version: null,
    update_available: false,
    phase: "error",
    progress: 0,
    error: "Downloaded installer failed its SHA-256 check and was deleted.",
    release_url: "https://github.com/rickethyo/LatchCrew/releases",
    notes: "",
  });
  assert(document.getElementById("upd-error-banner").hidden === false, "error banner shown in modal");
  assert(document.getElementById("upd-error-text").textContent.includes("SHA-256"), "error message shown cleanly");
  assert(banner.hidden === false && document.getElementById("upd-banner-pill").textContent === "UPDATE ERROR", "error banner shown in main shell");

  // 8. Read-only mode disables all update actions
  await applySnap({
    configured: true,
    current_version: "8.1.1",
    latest_version: "8.2.0",
    update_available: true,
    phase: "ready",
    progress: 100,
    error: "",
    release_url: "https://github.com/rickethyo/LatchCrew/releases/tag/v8.2.0",
    notes: "",
  }, { readonly: true });
  assert(document.getElementById("upd-disabled-banner").hidden === false, "read-only banner must be shown");
  assert(document.getElementById("btn-upd-check").disabled === true, "check disabled in readonly mode");
  assert(document.getElementById("btn-upd-install").disabled === true, "install disabled in readonly mode");

  // 9. S17 Slack-style threaded conversations in live feed
  const mkMsg = (overrides) => ({
    id: "R5", frm: "Pat", letter: "R", color: "#22C55E", icon: "★", session: "",
    to: ["Ben"], topic: "", kind: "ask", when: "2026-12-15T04:31:59Z", timeShort: "04:31:59",
    dateShort: "12-15 04:31", re: [], closes: [], waiting: ["Ben"], waitingLetters: ["S"],
    subject: "Updater support", body: "", isOpenAsk: true, isRevoked: false, isChatApprove: false,
    action: "", target: "", expires: "",
    receipts: [{ letter: "S", name: "Ben", session_kind: "remote", time: "2026-12-15T04:32:00Z", how: "show" }],
    taken: [{ letter: "S", name: "Ben" }],
    needsTake: false,
    thread_id: "R5",
    ...overrides,
  });
  const rootOpen = mkMsg({ id: "R5", subject: "Updater support", isOpenAsk: true });
  const replyOpen = mkMsg({
    id: "S12", frm: "Ben", letter: "S", color: "#38BDF8", icon: "▲",
    to: ["Sam"], re: ["R5"], subject: "Resume updater UI", isOpenAsk: true,
    receipts: [{ letter: "G", name: "Sam", session_kind: "cli", time: "2026-12-15T04:43:00Z", how: "show" }],
    taken: [], needsTake: true, thread_id: "R5",
  });
  const rootResolved = mkMsg({
    id: "R1", subject: "Old check", isOpenAsk: false, waiting: [], waitingLetters: [], thread_id: "R1",
  });
  const replyResolved = mkMsg({
    id: "A1", frm: "Ann", letter: "A", color: "#F59E0B", icon: "◆",
    to: ["Pat"], kind: "fyi", re: ["R1"], closes: ["R1"], subject: "Done", isOpenAsk: false,
    waiting: [], waitingLetters: [], thread_id: "R1",
  });

  await applySnap({
    configured: true,
    repo: "rickethyo/LatchCrew",
    current_version: "8.1.1",
    latest_version: "8.1.1",
    update_available: false,
    phase: "up_to_date",
    progress: 0,
    error: "",
    release_url: "https://github.com/rickethyo/LatchCrew/releases",
    notes: "",
  }, {
    readonly: false,
    parties: {
      A: { name: "Ann", icon: "◆", color: "#F59E0B" },
      S: { name: "Ben", icon: "▲", color: "#38BDF8" },
      G: { name: "Sam", icon: "●", color: "#A855F7" },
      R: { name: "Pat", icon: "★", color: "#22C55E" },
    },
    totalMessages: 4,
    messages: [rootResolved, replyResolved, rootOpen, replyOpen],
    threads: [
      { id: "R1", root: rootResolved, messages: [rootResolved, replyResolved], reply_count: 1, open_count: 0, latest_when: replyResolved.when },
      { id: "R5", root: rootOpen, messages: [rootOpen, replyOpen], reply_count: 1, open_count: 2, latest_when: replyOpen.when },
    ],
  });

  const feedHtml = document.getElementById("message-feed").innerHTML;
  assert(document.getElementById("feed-count").textContent.includes("2 conversations"), "feed-count should report conversation count");
  assert(feedHtml.includes('data-thread-id="R5"') && feedHtml.includes('data-thread-id="R1"'), "both thread groups should render");
  assert(feedHtml.includes('data-replies-for="R5"') && !feedHtml.includes('data-replies-for="R5" hidden'), "open-work thread R5 must default to expanded");
  assert(feedHtml.includes('data-replies-for="R1" hidden'), "resolved thread R1 must default to collapsed");
  assert(feedHtml.includes("2 open"), "open count pill must display on thread R5");
  assert(feedHtml.includes("1 reply"), "reply count must display on thread bar");
  assert(feedHtml.includes("Taken: ▲ Ben"), "root receipts/taken badges preserved");
  assert(feedHtml.includes("Not taken yet"), "reply receipts/pending-take badges preserved");
  assert(feedHtml.includes('data-thread-reply="R5"'), "inline Reply in thread button must be present");

  // 10. Theme switcher supports TurnHub Mardi Gras (default), Christmas, Graphite Dark, Mica Light, and XP Luna
  assert(document.documentElement.dataset.theme === "mardi_gras", "fresh session should default to TurnHub Mardi Gras theme");
  const themeSel = document.getElementById("theme-select");
  themeSel.value = "christmas";
  themeSel.dispatch("change");
  assert(document.documentElement.dataset.theme === "christmas", "theme-select must apply TurnHub Christmas theme");
  themeSel.value = "light";
  themeSel.dispatch("change");
  assert(document.documentElement.dataset.theme === "light", "theme-select must apply Mica Light theme");
  themeSel.value = "xp";
  themeSel.dispatch("change");
  assert(document.documentElement.dataset.theme === "xp", "theme-select must apply XP Luna theme");
  themeSel.value = "obsidian";
  themeSel.dispatch("change");
  assert(document.documentElement.dataset.theme === "obsidian", "theme-select must apply Graphite Dark theme");
  themeSel.value = "mardi_gras";
  themeSel.dispatch("change");
  assert(document.documentElement.dataset.theme === "mardi_gras", "theme-select must restore TurnHub Mardi Gras theme");

  console.log("ALL_UPDATER_UI_ASSERTIONS_PASSED");
})().catch((err) => {
  console.error(err && err.stack ? err.stack : String(err));
  process.exit(1);
});
"""


class UpdaterUITests(unittest.TestCase):
    def test_markup_and_theme_preservation(self):
        html = INDEX_HTML.read_text(encoding="utf-8")
        css = STYLE_CSS.read_text(encoding="utf-8")
        js = APP_JS.read_text(encoding="utf-8")

        required_ids = (
            "btn-updates",
            "update-banner",
            "upd-banner-pill",
            "upd-banner-text",
            "btn-upd-banner-details",
            "btn-upd-banner-action",
            "btn-upd-banner-dismiss",
            "update-modal",
            "upd-disabled-banner",
            "upd-current-ver",
            "upd-latest-ver",
            "upd-status-pill",
            "upd-progress-box",
            "upd-error-banner",
            "upd-release-box",
            "upd-install-confirm",
            "btn-upd-check",
            "btn-upd-download",
            "btn-upd-install",
            "btn-upd-confirm-yes",
            "btn-upd-confirm-cancel",
            "theme-select",
        )
        for el_id in required_ids:
            self.assertIn(f'id="{el_id}"', html, f"missing #{el_id} in index.html")

        # TurnHub Mardi Gras + Christmas + Graphite Dark + Mica Light + XP Luna theme options and overrides
        setup_html = SETUP_HTML.read_text(encoding="utf-8")
        setup_css = SETUP_CSS.read_text(encoding="utf-8")
        for doc in (html, setup_html):
            self.assertIn('value="mardi_gras"', doc)
            self.assertIn('value="christmas"', doc)
            self.assertIn('value="obsidian"', doc)
            self.assertIn('value="light"', doc)
            self.assertIn('value="xp"', doc)
            self.assertIn('src="turnhub-ambient.js"', doc)
            for canvas_id in (
                "turnhub-ambient-canvas",
                "turnhub-strand-canvas",
                "turnhub-header-emblem",
                "turnhub-brand-crest",
            ):
                self.assertIn(f'id="{canvas_id}"', doc)
        for sel in (
            'html[data-theme="mardi_gras"] .topbar',
            'html[data-theme="mardi_gras"] .brand-name',
            'html[data-theme="mardi_gras"] .msg-card.is-open-ask',
            'html[data-theme="mardi_gras"] .modal-surface',
            'html[data-theme="mardi_gras"] .update-banner',
            'html[data-theme="christmas"] .topbar',
            'html[data-theme="christmas"] .brand-name',
            'html[data-theme="christmas"] .msg-card.is-open-ask',
            'html[data-theme="christmas"] .modal-surface',
            'html[data-theme="christmas"] .update-banner',
            'html[data-theme="xp"] .update-banner',
            'html[data-theme="xp"] .btn-updates.has-update',
            'html[data-theme="xp"] .upd-disabled-banner',
            'html[data-theme="xp"] .upd-confirm-banner',
            'html[data-theme="xp"] .thread-toggle-btn',
            'html[data-theme="xp"] .thread-reply-box',
            'html[data-theme="light"] .topbar',
            'html[data-theme="light"] .msg-card',
            'html[data-theme="light"] .modal-surface',
            'html[data-theme="light"] .update-banner',
            'html[data-theme="light"] .thread-reply-box',
            'html[data-theme="light"] .perm-agent-card',
        ):
            self.assertIn(sel, css, f"missing theme override in style.css: {sel}")
        for sel in (
            'html[data-theme="mardi_gras"] .step-pill.active',
            'html[data-theme="mardi_gras"] .setup-footer',
            'html[data-theme="christmas"] .step-pill.active',
            'html[data-theme="christmas"] .setup-footer',
            'html[data-theme="light"] .step-pill.active',
            'html[data-theme="light"] .agent-setup-card',
            'html[data-theme="light"] .setup-footer',
            'html[data-theme="xp"] .agent-setup-card',
        ):
            self.assertIn(sel, setup_css, f"missing theme override in setup.css: {sel}")

        # Never request silent install from frontend, and never pre-tick thread close checkboxes
        self.assertNotRegex(js, r"silent\s*:\s*true")
        self.assertNotIn("/VERYSILENT", js)
        self.assertIn("caps.install(true)", js)
        self.assertIn("reply_in_thread", js)

    def test_app_js_syntax_and_behavior(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        for script in (AMBIENT_JS, APP_JS, SETUP_JS):
            syn = subprocess.run([node, "--check", str(script)], capture_output=True, text=True)
            self.assertEqual(syn.returncode, 0, f"{script.name}: {syn.stderr}")

        res = subprocess.run(
            [node, "-e", NODE_HARNESS, str(APP_JS), str(INDEX_HTML)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        self.assertIn("ALL_UPDATER_UI_ASSERTIONS_PASSED", res.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
