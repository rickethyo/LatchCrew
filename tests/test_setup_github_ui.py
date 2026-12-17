#!/usr/bin/env python3
"""Tests for LatchCrew Setup UI GitHub Access & Starting Working Folder (Track 2).

Verifies markup/CSS/docs integrity and executes the real ui/setup.js in Node
against a minimal DOM + mock pywebview bridge matching the S161 API contract.
"""
from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI_DIR = ROOT / "ui"
SETUP_HTML = UI_DIR / "setup.html"
SETUP_JS = UI_DIR / "setup.js"
SETUP_CSS = UI_DIR / "setup.css"
INSTALL_MD = ROOT / "INSTALL-V8.md"
README_MD = ROOT / "README.md"


NODE_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");

const [setupJsPath, htmlPath] = process.argv.slice(-2);
const html = fs.readFileSync(htmlPath, "utf8");
const setupCode = fs.readFileSync(setupJsPath, "utf8");

function assert(cond, msg) {
  if (!cond) throw new Error("ASSERTION FAILED: " + msg);
}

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

function runScenario(name, config) {
  return new Promise(async (resolve, reject) => {
    try {
      const elements = new Map();
      const dynamicChildren = new Map(); // parentId -> Map(selectorOrId -> el[])

      function makeEl(id = "", tag = "div", initClass = "", hidden = false) {
        const attrs = {};
        const listeners = {};
        let _innerHTML = "";
        let classList = makeClassList(initClass);
        const el = {
          id,
          tagName: tag.toUpperCase(),
          hidden: Boolean(hidden),
          disabled: false,
          checked: false,
          open: false,
          textContent: "",
          value: "",
          title: "",
          placeholder: "",
          dataset: {},
          style: {},
          get classList() { return classList; },
          set classList(v) { classList = v; },
          get className() { return classList.toString(); },
          set className(v) { classList = makeClassList(v); },
          get innerHTML() { return _innerHTML; },
          set innerHTML(v) {
            _innerHTML = String(v ?? "");
            // Register any freshly rendered buttons/inputs with id="..." in elements
            const idRe = /<([a-z0-9]+)([^>]*\bid="([^"]+)"[^>]*)>/gi;
            let m;
            while ((m = idRe.exec(_innerHTML)) !== null) {
              const child = makeEl(m[3], m[1], "", /\bhidden\b/i.test(m[2]));
              if (/\bdisabled\b/i.test(m[2])) child.disabled = true;
              elements.set(m[3], child);
            }
            // Track data-install / data-sign-in / data-add buttons for querySelectorAll
            const btns = [];
            const btnRe = /<button([^>]*)>/gi;
            while ((m = btnRe.exec(_innerHTML)) !== null) {
              const a = m[1];
              const b = makeEl("", "button");
              const inst = /\bdata-install="([^"]+)"/i.exec(a);
              const si = /\bdata-sign-in="([^"]+)"/i.exec(a);
              const add = /\bdata-add="([^"]+)"/i.exec(a);
              const jump = /\bdata-jump="([^"]+)"/i.exec(a);
              if (inst) b.dataset.install = inst[1];
              if (si) b.dataset.signIn = si[1];
              if (add) b.dataset.add = add[1];
              if (jump) b.dataset.jump = jump[1];
              btns.push(b);
            }
            dynamicChildren.set(id, btns);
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
          querySelectorAll(sel) {
            const btns = dynamicChildren.get(id) || [];
            if (sel.includes("[data-install]") || sel.includes("[data-sign-in]")) {
              return btns.filter((b) => b.dataset.install || b.dataset.signIn);
            }
            if (sel === ".ag-add-btn") return btns.filter((b) => b.dataset.add);
            if (sel === "[data-jump]") return btns.filter((b) => b.dataset.jump);
            return [];
          },
          querySelector() { return null; },
        };
        return el;
      }

      // Parse all element IDs from ui/setup.html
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

      const winListeners = {};
      const document = {
        documentElement: { dataset: {} },
        getElementById(id) {
          if (!elements.has(id)) elements.set(id, makeEl(id));
          return elements.get(id);
        },
        querySelector() { return null; },
        querySelectorAll() { return []; },
      };

      const windowObj = {
        pywebview: { api: config.api },
        addEventListener(ev, fn) { (winListeners[ev] = winListeners[ev] || []).push(fn); },
        dispatch(ev) { for (const fn of (winListeners[ev] || [])) fn({}); },
      };

      const ctx = {
        window: windowObj,
        document,
        console,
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
        parseInt,
        localStorage: { getItem() { return null; }, setItem() {} },
        setTimeout() { return 0; },
        clearTimeout() {},
        setInterval() { return 0; },
        clearInterval() {},
      };
      ctx.globalThis = ctx;

      vm.runInNewContext(setupCode, ctx, { filename: "setup.js" });

      const tick = () => new Promise((r) => setImmediate(r));
      await tick();
      await tick();
      await tick();

      await config.verify({ document, windowObj, elements, dynamicChildren, tick });
      resolve();
    } catch (err) {
      reject(new Error(`[${name}] ${err && err.stack ? err.stack : String(err)}`));
    }
  });
}

(async () => {
  // Scenario 1: Fresh PC — missing gh & git, gh default, install & sign-in, focus refresh, repo checks, connector unverified, local-only non-blocking
  const calls = [];
  let ghAccessState = { installed: false, ok: false, login: "", message: "gh not found on PATH." };
  let toolsState = [
    { key: "claude", label: "Claude Code", installed: true, installing: false, canSignIn: true, notice: null },
    { key: "git", label: "Git", installed: false, installing: false, canSignIn: false, notice: null },
    { key: "gh", label: "GitHub CLI", installed: false, installing: false, canSignIn: true, notice: null },
  ];
  let repoCheckResult = { ok: true, repo: "ann/demo", readable: true, writable: true, message: "Read and push permission reported." };
  let savedPayloads = [];

  await runScenario("fresh-pc-full-flow", {
    api: {
      async get_initial_state() {
        return {
          ok: true,
          busDir: "C:\\LatchCrew\\bus",
          exists: true,
          hasExistingConfig: false,
          existingConfig: null,
          names: { A: "Ann", S: "Ben", G: "Sam", R: "" },
          namesLocked: false,
          warnings: [],
          defaults: { poll_seconds: 15, debounce_seconds: 45, live_minutes: 5, align_minutes: 10, retry_seconds: 600, approval_hours: 24, agents: {} },
        };
      },
      async get_tools() {
        calls.push(["get_tools"]);
        return { ok: true, tools: toolsState };
      },
      async install_tool(key) {
        calls.push(["install_tool", key]);
        return { ok: true, message: `Installing ${key}` };
      },
      async sign_in_tool(key) {
        calls.push(["sign_in_tool", key]);
        return { ok: true, message: `Signing in ${key}` };
      },
      async get_github_access() {
        calls.push(["get_github_access"]);
        return ghAccessState;
      },
      async check_github_repo(repo) {
        calls.push(["check_github_repo", repo]);
        return repoCheckResult;
      },
      async pick_folder() {
        calls.push(["pick_folder"]);
        return { ok: true, path: "C:\\Projects\\starter" };
      },
      async prepare_starting_repository(mode, folder, repo) {
        calls.push(["prepare_starting_repository", mode, folder, repo]);
        if (mode === "create") {
          return {
            ok: true,
            path: folder,
            repo: "",
            hasCommit: false,
            message: "Local repository is ready. Add the first commit before creating agent worktrees.",
          };
        }
        if (mode === "clone") {
          return {
            ok: true,
            path: folder,
            repo: repo || "ann/cloned",
            hasCommit: true,
            message: "Working folder is ready.",
          };
        }
        return {
          ok: true,
          path: folder,
          repo: "ann/opened",
          hasCommit: true,
          message: "Working folder is ready.",
        };
      },
      async prepare_folder(path, name, gitRepo) {
        calls.push(["prepare_folder", path, name, gitRepo]);
        return { ok: true, path: path || "C:\\Users\\Ann\\LatchCrew\\workspace", message: "Folder ready as a Git repository." };
      },
      async describe_folder(path) {
        calls.push(["describe_folder", path]);
        return { exists: true, git: true };
      },
      async permission_choices() {
        return [{ level: "edit", label: "Edit files", note: "Can edit files." }];
      },
      async describe_permission() {
        return { level: "edit", note: "Can edit files." };
      },
      async describe_model() {
        return { supported: false };
      },
      async validate_config(busDir, data) {
        calls.push(["validate_config", busDir, JSON.parse(JSON.stringify(data))]);
        return { ok: true, errors: [], warnings: [], normalized: data };
      },
      async save_config(busDir, data, replace) {
        savedPayloads.push(JSON.parse(JSON.stringify(data)));
        calls.push(["save_config", busDir, replace]);
        return { ok: true, path: busDir + "\\agents.json", message: "Configuration saved." };
      },
      async get_update_status() {
        return { phase: "up_to_date", current_version: "9.0.1", latest_version: "9.0.1", update_available: false };
      },
    },
    async verify({ document, windowObj, dynamicChildren, tick }) {
      // Go to Step 2
      document.getElementById("btn-next").click();
      await tick();

      // Default mode on fresh PC is gh, not installed, git notice shown
      assert(document.getElementById("gh-mode-gh").checked === true, "fresh PC must default to gh");
      assert(document.getElementById("gh-panel").hidden === false, "gh panel must be visible by default");
      assert(document.getElementById("gh-local-panel").hidden === true, "local panel hidden in gh mode");
      assert(document.getElementById("gh-status-pill").textContent === "gh not installed", "status pill must reflect missing gh");
      assert(document.getElementById("gh-git-notice").hidden === false, "missing git notice must show when git is not installed");
      assert(document.getElementById("gh-access-banner").innerHTML.includes("cli.github.com"), "missing gh banner should include manual fallback");
      assert(document.getElementById("sum-github").textContent.includes("not installed"), "summary must report gh not installed");

      // Existing tools-list Install button for gh still works
      const toolBtns = dynamicChildren.get("tools-list") || [];
      const ghToolInstall = toolBtns.find((b) => b.dataset.install === "gh");
      assert(Boolean(ghToolInstall), "Programs on This PC must keep gh Install action");

      // Clicking Install GitHub CLI in card calls install_tool("gh")
      document.getElementById("btn-gh-install").click();
      await tick();
      assert(calls.some((c) => c[0] === "install_tool" && c[1] === "gh"), "Install GitHub CLI button must call install_tool('gh')");

      // Clicking Install Git notice button calls install_tool("git")
      document.getElementById("btn-gh-install-git").click();
      await tick();
      assert(calls.some((c) => c[0] === "install_tool" && c[1] === "git"), "Install Git button must call install_tool('git')");

      // Simulate gh installed but not signed in -> window focus refreshes
      ghAccessState = { installed: true, ok: false, login: "", message: "Not logged in to github.com." };
      toolsState = toolsState.map((t) => (t.key === "gh" || t.key === "git") ? { ...t, installed: true } : t);
      windowObj.dispatch("focus");
      await tick();
      await tick();
      assert(document.getElementById("gh-status-pill").textContent === "Not signed in", "status pill must show Not signed in");
      assert(document.getElementById("gh-git-notice").hidden === true, "git notice hides once git is installed");

      // Clicking Sign in calls sign_in_tool("gh")
      document.getElementById("btn-gh-signin").click();
      await tick();
      assert(calls.some((c) => c[0] === "sign_in_tool" && c[1] === "gh"), "Sign in button must call sign_in_tool('gh')");

      // Simulate signed in as @ann -> refresh
      ghAccessState = { installed: true, ok: true, login: "ann", message: "Signed in to github.com." };
      document.getElementById("btn-gh-refresh").click();
      await tick();
      await tick();
      assert(document.getElementById("gh-status-pill").textContent === "✓ @ann", "status pill must show signed-in login");
      assert(document.getElementById("sum-github").textContent === "GitHub CLI (@ann)", "summary must show @ann");
      assert(document.getElementById("preflight-list").innerHTML.includes("GitHub CLI signed in (@ann)"), "preflight must show signed in");

      // Empty repo check must NOT call backend check_github_repo
      const repoCallsBefore = calls.filter((c) => c[0] === "check_github_repo").length;
      document.getElementById("btn-gh-check-repo").click();
      await tick();
      assert(calls.filter((c) => c[0] === "check_github_repo").length === repoCallsBefore, "empty repo must not call check_github_repo");
      assert(document.getElementById("gh-repo-result").hidden === false, "empty repo shows helpful guidance");

      // Repo check success (readable + writable)
      const repoInput = document.getElementById("gh-repo-input");
      repoInput.value = "ann/demo";
      repoInput.dispatch("input");
      document.getElementById("btn-gh-check-repo").click();
      await tick();
      assert(calls.some((c) => c[0] === "check_github_repo" && c[1] === "ann/demo"), "check_github_repo must be called with repo");
      const resHtml = document.getElementById("gh-repo-result").innerHTML;
      assert(resHtml.includes("✓ Read access") && resHtml.includes("✓ Write reported"), "repo result must show read and write pills");
      assert(document.getElementById("preflight-list").innerHTML.includes("write verified"), "preflight reflects verified write");

      // Repo check read-only failure -> offers explicit recovery actions
      repoCheckResult = { ok: false, repo: "ann/readonly", readable: true, writable: false, message: "No push permission on ann/readonly." };
      repoInput.value = "ann/readonly";
      repoInput.dispatch("input");
      document.getElementById("btn-gh-check-repo").click();
      await tick();
      const failHtml = document.getElementById("gh-repo-result").innerHTML;
      assert(failHtml.includes("✕ Read-only (no write)"), "read-only repo must clearly report no write");
      assert(failHtml.includes("btn-gh-repo-use-connector") && failHtml.includes("btn-gh-repo-local"), "failed repo check must offer explicit switch actions");

      // Switch to Advanced Connector -> explicitly Unverified, NEVER green ok in preflight
      document.getElementById("btn-gh-use-connector").click();
      await tick();
      assert(document.getElementById("gh-status-pill").textContent.includes("Unverified"), "connector status pill must say Unverified");
      assert(document.getElementById("gh-connector-active").hidden === false, "connector active panel must be visible");
      assert(document.getElementById("gh-connector-drawer").open === true, "connector drawer must open");
      assert(document.getElementById("sum-github").textContent.includes("Unverified"), "summary must label connector Unverified");
      const pfConn = document.getElementById("preflight-list").innerHTML;
      assert(pfConn.includes("chk-dot warn") && pfConn.includes("unverified in Setup"), "connector preflight must be amber warn, never green ok");
      assert(!pfConn.includes('chk-dot ok">✓</span>\n        <span>GitHub connector'), "connector must never get green ok dot");

      // Switch back to gh from connector
      document.getElementById("btn-gh-switch-to-gh").click();
      await tick();
      assert(document.getElementById("gh-mode-gh").checked === true, "Switch back to gh must restore gh mode");
      assert(document.getElementById("gh-connector-drawer").open === false, "drawer collapses when switching back to gh");

      // Starting Repository helper: create local repo (hasCommit=false) -> stays usable, fills newly added agent
      const rCreate = document.getElementById("starter-mode-create");
      rCreate.checked = true;
      rCreate.dispatch("change");
      const starterIn = document.getElementById("starter-folder-input");
      starterIn.value = "C:\\Users\\Ann\\LatchCrew\\workspace";
      starterIn.dispatch("input");
      document.getElementById("btn-starter-run").click();
      await tick();
      await tick();
      assert(calls.some((c) => c[0] === "prepare_starting_repository" && c[1] === "create" && c[2] === "C:\\Users\\Ann\\LatchCrew\\workspace"), "Create repository must call prepare_starting_repository('create', folder, '')");
      assert(document.getElementById("starter-repo-result").innerHTML.includes("No commits yet"), "hasCommit=false must show unborn-branch guidance");
      assert(document.getElementById("starter-repo-result").innerHTML.includes("first commit before creating linked agent worktrees"), "hasCommit=false must warn to commit before linked worktrees");

      // Starting Repository helper: clone mode calls prepare_starting_repository('clone', folder, repo) only on button click
      const rClone = document.getElementById("starter-mode-clone");
      rClone.checked = true;
      rClone.dispatch("change");
      assert(document.getElementById("starter-repo-field").hidden === false, "clone mode must reveal repo field");
      const cloneCallsBefore = calls.filter((c) => c[0] === "prepare_starting_repository" && c[1] === "clone").length;
      const starterRepoIn = document.getElementById("starter-repo-input");
      starterRepoIn.value = "ann/cloned";
      starterRepoIn.dispatch("input");
      assert(calls.filter((c) => c[0] === "prepare_starting_repository" && c[1] === "clone").length === cloneCallsBefore, "typing clone repo must NOT auto-run clone");
      document.getElementById("btn-starter-run").click();
      await tick();
      await tick();
      assert(calls.some((c) => c[0] === "prepare_starting_repository" && c[1] === "clone" && c[3] === "ann/cloned"), "Clone button must call prepare_starting_repository('clone', folder, repo)");

      // Starting Repository helper: open mode auto-fills blank github.repo
      repoInput.value = "";
      repoInput.dispatch("input");
      const rOpen = document.getElementById("starter-mode-open");
      rOpen.checked = true;
      rOpen.dispatch("change");
      document.getElementById("btn-starter-run").click();
      await tick();
      await tick();
      assert(calls.some((c) => c[0] === "prepare_starting_repository" && c[1] === "open"), "Open button must call prepare_starting_repository('open', folder, '')");
      assert(document.getElementById("gh-repo-input").value === "ann/opened", "detected repo from open checkout must auto-fill blank github.repo");

      // Add agent A -> inherits starter folder
      const addBtnA = (dynamicChildren.get("add-agent-actions") || []).find((b) => b.dataset.add === "A");
      assert(Boolean(addBtnA), "Add agent A button must exist");
      addBtnA.click();
      await tick();

      // Set owner name and switch to Local-only -> verify github is omitted and save succeeds non-blocking
      const ownerIn = document.getElementById("cfg-owner");
      ownerIn.value = "Mia";
      ownerIn.dispatch("input");
      document.getElementById("btn-gh-skip-missing"); // may not exist while signed in
      const rNone = document.getElementById("gh-mode-none");
      rNone.checked = true;
      rNone.dispatch("change");
      await tick();
      assert(document.getElementById("gh-local-panel").hidden === false, "Local-only panel must be visible");
      assert(document.getElementById("sum-github").textContent === "Local-only (no GitHub)", "summary must show Local-only");

      // Step 3 validate & save in Local-only mode -> github key must be omitted
      document.getElementById("btn-next").click();
      await tick();
      await tick();
      assert(document.getElementById("safety-github-text").innerHTML.includes("Local-only"), "Step 3 safety note must reflect Local-only");
      document.getElementById("btn-save").click();
      await tick();
      await tick();
      assert(savedPayloads.length === 1, "save_config should succeed in Local-only mode");
      assert(savedPayloads[0].github === undefined, "Local-only mode must omit github from saved agents.json");
      assert(savedPayloads[0].agents.A.cwd === "C:\\Users\\Ann\\LatchCrew\\workspace", "starter folder must populate agent cwd");
    },
  });

  // Scenario 2: Missing gh does NOT block saving in Step 3, and saves github.method = "gh"
  let savedWithMissingGh = null;
  await runScenario("non-blocking-missing-gh", {
    api: {
      async get_initial_state() {
        return {
          ok: true,
          busDir: "C:\\LatchCrew\\bus",
          exists: true,
          hasExistingConfig: false,
          existingConfig: null,
          names: { A: "Ann", S: "Ben", G: "Sam", R: "Mia" },
          namesLocked: false,
          warnings: [],
        };
      },
      async get_tools() { return { ok: true, tools: [{ key: "gh", label: "GitHub CLI", installed: false, installing: false, canSignIn: true }] }; },
      async get_github_access() { return { installed: false, ok: false, login: "", message: "gh not installed." }; },
      async describe_folder() { return { exists: true, git: true }; },
      async permission_choices() { return [{ level: "edit", label: "Edit files", note: "" }]; },
      async describe_permission() { return { level: "edit", note: "" }; },
      async describe_model() { return { supported: false }; },
      async validate_config(busDir, data) { return { ok: true, errors: [], warnings: [], normalized: data }; },
      async save_config(busDir, data) { savedWithMissingGh = JSON.parse(JSON.stringify(data)); return { ok: true, path: busDir + "\\agents.json" }; },
      async get_update_status() { return { phase: "up_to_date" }; },
    },
    async verify({ document, dynamicChildren, tick }) {
      document.getElementById("btn-next").click();
      await tick();
      const addBtnA = (dynamicChildren.get("add-agent-actions") || []).find((b) => b.dataset.add === "A");
      addBtnA.click();
      await tick();
      document.getElementById("btn-next").click();
      await tick();
      await tick();
      assert(document.getElementById("btn-save").disabled === false, "missing gh must NEVER block saving");
      assert(document.getElementById("safety-github-text").innerHTML.includes("non-blocking"), "Step 3 must explain missing gh is non-blocking");
      document.getElementById("btn-save").click();
      await tick();
      await tick();
      assert(savedWithMissingGh && savedWithMissingGh.github && savedWithMissingGh.github.method === "gh", "default fresh save should preserve github.method='gh'");
    },
  });

  // Scenario 3: Existing config with no github key stays untouched; existing connector hydrates cleanly; graceful fallback when API methods missing
  await runScenario("existing-config-and-fallback", {
    api: {
      async get_initial_state() {
        return {
          ok: true,
          busDir: "C:\\LatchCrew\\bus",
          exists: true,
          hasExistingConfig: true,
          existingConfig: {
            github: { method: "connector", repo: "org/app" },
            agents: { A: { enabled: true, cwd: "C:\\work", cmd: ["claude", "-p", "{prompt}"] } },
          },
          names: { A: "Ann", S: "Ben", G: "Sam", R: "Mia" },
          namesLocked: true,
          warnings: [],
        };
      },
      async get_tools() {
        return { ok: true, tools: [{ key: "gh", label: "GitHub CLI", installed: true, installing: false, canSignIn: true }] };
      },
      // Deliberately omit get_github_access and check_github_repo to test graceful degradation!
      async describe_folder() { return { exists: true, git: true }; },
      async permission_choices() { return [{ level: "edit", label: "Edit files", note: "" }]; },
      async describe_permission() { return { level: "edit", note: "" }; },
      async describe_model() { return { supported: false }; },
      async get_update_status() { return { phase: "up_to_date" }; },
    },
    async verify({ document, tick }) {
      document.getElementById("btn-next").click();
      await tick();
      assert(document.getElementById("gh-connector-drawer").open === true, "existing connector config must open connector drawer");
      assert(document.getElementById("gh-connector-active").hidden === false, "existing connector must show active unverified banner");
      assert(document.getElementById("gh-connector-repo-input").value === "org/app", "existing connector repo must hydrate");
      assert(document.getElementById("gh-status-pill").textContent.includes("Unverified"), "existing connector must still be labeled Unverified");

      // Switch to gh and try check_github_repo without backend -> graceful message, no crash
      document.getElementById("btn-gh-switch-to-gh").click();
      await tick();
      document.getElementById("btn-gh-check-repo").click();
      await tick();
      assert(document.getElementById("gh-repo-result").innerHTML.includes("not available"), "missing check_github_repo must degrade gracefully");
    },
  });

  // Scenario 4: Existing config WITHOUT github key does not inject github on load
  let inspectedSaved = null;
  await runScenario("existing-without-github-preserved", {
    api: {
      async get_initial_state() {
        return {
          ok: true,
          busDir: "C:\\LatchCrew\\bus",
          exists: true,
          hasExistingConfig: true,
          existingConfig: {
            agents: { A: { enabled: true, cwd: "C:\\work", cmd: ["claude", "-p", "{prompt}"] } },
          },
          names: { A: "Ann", S: "Ben", G: "Sam", R: "Mia" },
          namesLocked: false,
          warnings: [],
        };
      },
      async get_tools() { return { ok: true, tools: [] }; },
      async get_github_access() { return { installed: false, ok: false, login: "", message: "" }; },
      async describe_folder() { return { exists: true, git: true }; },
      async permission_choices() { return [{ level: "edit", label: "Edit files", note: "" }]; },
      async describe_permission() { return { level: "edit", note: "" }; },
      async describe_model() { return { supported: false }; },
      async validate_config(busDir, data) { return { ok: true, errors: [], warnings: [], normalized: data }; },
      async save_config(busDir, data) { inspectedSaved = JSON.parse(JSON.stringify(data)); return { ok: true, path: busDir + "\\agents.json" }; },
      async get_update_status() { return { phase: "up_to_date" }; },
    },
    async verify({ document, tick }) {
      document.getElementById("btn-next").click();
      await tick();
      assert(document.getElementById("gh-mode-none").checked === true, "existing config without github key must default to local-only without injecting github");
      document.getElementById("btn-next").click();
      await tick();
      await tick();
      document.getElementById("btn-save").click();
      await tick();
      await tick();
      assert(inspectedSaved && inspectedSaved.github === undefined, "reconfiguring existing config without github must not inject github");
    },
  });

  console.log("ALL_SETUP_GITHUB_UI_ASSERTIONS_PASSED");
})().catch((err) => {
  console.error(err && err.stack ? err.stack : String(err));
  process.exit(1);
});
"""


class SetupGitHubUITests(unittest.TestCase):
    def test_markup_css_and_docs_integrity(self):
        html = SETUP_HTML.read_text(encoding="utf-8")
        css = SETUP_CSS.read_text(encoding="utf-8")
        js = SETUP_JS.read_text(encoding="utf-8")
        install_md = INSTALL_MD.read_text(encoding="utf-8")
        readme_md = README_MD.read_text(encoding="utf-8")

        required_ids = (
            "github-access-card",
            "gh-status-pill",
            "btn-gh-refresh",
            "gh-mode-gh",
            "gh-mode-none",
            "gh-panel",
            "gh-access-banner",
            "gh-git-notice",
            "btn-gh-install-git",
            "gh-repo-input",
            "btn-gh-check-repo",
            "gh-repo-result",
            "gh-local-panel",
            "btn-gh-enable-from-local",
            "gh-connector-drawer",
            "gh-connector-warning",
            "btn-gh-use-connector",
            "gh-connector-active",
            "gh-connector-repo-input",
            "btn-gh-switch-to-gh",
            "btn-gh-switch-to-local",
            "starter-folder-card",
            "starter-mode-open",
            "starter-mode-clone",
            "starter-mode-create",
            "starter-repo-input",
            "starter-folder-input",
            "btn-starter-browse",
            "btn-starter-run",
            "btn-starter-apply-blank",
            "btn-starter-apply-all",
            "starter-repo-result",
            "sum-github",
            "safety-github-text",
        )
        for el_id in required_ids:
            self.assertIn(f'id="{el_id}"', html, f"missing #{el_id} in ui/setup.html")

        # Starting Repository must stay separate from GitHub Access card
        gh_idx = html.index('id="github-access-card"')
        starter_idx = html.index('id="starter-folder-card"')
        self.assertLess(gh_idx, starter_idx)
        self.assertNotIn("ls-remote", js)

        # S161 + S164 API methods wired
        self.assertIn("get_github_access", js)
        self.assertIn("check_github_repo", js)
        self.assertIn("prepare_starting_repository", js)
        self.assertIn("install_tool", js)
        self.assertIn("sign_in_tool", js)

        # Theme overrides for all themes
        for sel in (
            'html[data-theme="light"] .github-advanced-drawer',
            'html[data-theme="light"] .starter-mode-pill',
            'html[data-theme="light"] .chk-dot.warn',
            'html[data-theme="xp"] .github-advanced-drawer',
            'html[data-theme="xp"] .starter-mode-pill',
            'html[data-theme="xp"] .chk-dot.warn',
            'html[data-theme="mardi_gras"] .github-advanced-drawer',
            'html[data-theme="christmas"] .github-advanced-drawer',
        ):
            self.assertIn(sel, css, f"missing CSS theme override: {sel}")

        # Docs updated (including S164 live names & prefixes note)
        self.assertIn("GitHub Access", install_md)
        self.assertIn("Unverified in Setup", install_md)
        self.assertIn("Local-only", install_md)
        self.assertIn("Starting Repository", install_md)
        self.assertIn("message-prefixes.json", install_md)
        self.assertNotIn("Names can't change after the first message", install_md)
        self.assertIn("GitHub Access", readme_md)
        self.assertIn("Unverified in Setup", readme_md)
        self.assertIn("message-prefixes.json", readme_md)

    def test_setup_js_syntax_and_github_ui_behavior(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        syn = subprocess.run([node, "--check", str(SETUP_JS)], capture_output=True, text=True)
        self.assertEqual(syn.returncode, 0, f"setup.js syntax error: {syn.stderr}")

        res = subprocess.run(
            [node, "-e", NODE_HARNESS, str(SETUP_JS), str(SETUP_HTML)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        self.assertIn("ALL_SETUP_GITHUB_UI_ASSERTIONS_PASSED", res.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
