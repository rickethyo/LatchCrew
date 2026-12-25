"""The Projects tab's page code, run in Node on what the real overview rules return for made-up projects."""
import copy
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tools import ui_snapshots

HARNESS = r"""
const fs = require("fs"), vm = require("vm");
const baseOverview = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const hostileOverview = JSON.parse(fs.readFileSync(process.argv[4], "utf8"));
const badLinksOverview = JSON.parse(fs.readFileSync(process.argv[5], "utf8"));

const calls = { fetch: [], saveNote: [], recordRunning: [], switchProject: [], openProjects: 0, refresh: 0, openTarget: [], wire: 0 };
const els = {};
const docListeners = {};
const focused = [];

function makeEl(id) {
  const on = {};
  const el = {
    id, dataset: {}, innerHTML: "", textContent: "", value: "", hidden: false, disabled: false, on,
    addEventListener(type, fn) { (on[type] = on[type] || []).push(fn); },
    fire(type, event) {
      for (const fn of on[type] || []) {
        fn(Object.assign({ target: el, preventDefault() {}, stopPropagation() {} }, event));
      }
    },
    focus() { document.activeElement = el; focused.push(el.id || el.dataset.ov || "el"); },
    select() {},
    querySelectorAll() { return []; },
    querySelector() { return null; },
  };
  return el;
}

const document = {
  hidden: false,
  activeElement: null,
  getElementById: (id) => els[id] || (els[id] = makeEl(id)),
  querySelectorAll: () => [],
  querySelector: () => null,
  addEventListener(type, fn) { (docListeners[type] = docListeners[type] || []).push(fn); },
  fire(type, event) {
    for (const fn of docListeners[type] || []) {
      fn(Object.assign({ preventDefault() {}, stopPropagation() {} }, event));
    }
  },
};

let now = Date.parse("2026-12-18T14:20:00Z");
class FakeDate extends Date { static now() { return now; } }
const windowObj = {};
vm.runInNewContext(fs.readFileSync(process.argv[2], "utf8"), {
  window: windowObj, document, console, Date: FakeDate, Map, Set, Promise, JSON, Math, Object, Number, Boolean, String, Array,
});

const names = { A: "Ann", S: "Ben", G: "Sam", R: "Owner" };
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

let currentOverview = JSON.parse(JSON.stringify(baseOverview));
let nextSaveResult = { ok: true, output: "Saved." };
let nextRecordResult = { ok: true, output: "Recorded." };
let switchImpl = async (pid) => ({ ok: true, pid });

windowObj.LatchOverview.init({
  esc,
  party: (l) => ({ name: names[l] || l }),
  color: (l) => `var(--id-${l})`,
  age: (iso) => (iso ? "5m" : ""),
  wire() { calls.wire += 1; },
  fetchOverview(forced) {
    calls.fetch.push(Boolean(forced));
    return Promise.resolve(JSON.parse(JSON.stringify(currentOverview)));
  },
  saveNote(pid, field, text) {
    calls.saveNote.push([pid, field, text]);
    return Promise.resolve(nextSaveResult);
  },
  recordRunning(pid, where, build) {
    calls.recordRunning.push([pid, where, build]);
    return Promise.resolve(nextRecordResult);
  },
  switchProject(pid) {
    calls.switchProject.push(pid);
    return switchImpl(pid);
  },
  openProjects() { calls.openProjects += 1; },
  refresh() { calls.refresh += 1; return Promise.resolve(); },
  openTarget(target) { calls.openTarget.push(target); },
});

const LO = windowObj.LatchOverview;
const settle = async () => { for (let i = 0; i < 10; i++) await new Promise((r) => setImmediate(r)); };
const assert = (ok, msg) => { if (!ok) throw new Error("ASSERTION FAILED: " + msg); };

function clickOv(dataset, cell) {
  const btn = {
    dataset,
    closest(sel) {
      if (sel === "[data-ov]") return btn;
      if (sel === "td") return cell || null;
      return null;
    },
  };
  els["work-pane-overview"].fire("click", { target: btn });
}

function makeEditCell() {
  const alertEl = { textContent: "" };
  const firstInput = {
    focused: false, selected: false,
    focus() { this.focused = true; },
    select() { this.selected = true; },
  };
  return {
    innerHTML: "ORIGINAL_CELL",
    alertEl,
    firstInput,
    querySelector(sel) {
      if (sel === "input") return firstInput;
      if (sel === '[role="alert"]') return alertEl;
      return null;
    },
  };
}

function makeForm(values, alertEl) {
  const elements = {};
  for (const [k, v] of Object.entries(values)) elements[k] = { value: v };
  return {
    elements,
    querySelector(sel) { return sel === '[role="alert"]' ? alertEl : null; },
  };
}

(async () => {
  const snap = { busMessageCount: 7, activeProject: { id: "sample1" }, agents: [{ running: false }] };

  // 1. Nothing is asked while the tab is closed except the initial count and the slow count refresh (>5 min).
  LO.update(snap); await settle();
  assert(calls.fetch.length === 1 && calls.fetch[0] === false, "initial closed fetch gets badge count: " + JSON.stringify(calls.fetch));
  assert(els["ov-tab-count"].textContent === String(baseOverview.needs.length) && els["ov-tab-count"].hidden === false, "tab count shows needs count");
  assert(!els["ov-rows"] && !els["ov-needs"], "closed tab does not draw pane markup");

  now += 60000;
  LO.update({ ...snap, busMessageCount: 99, activeProject: { id: "sample2" } }, true); await settle();
  assert(calls.fetch.length === 1, "closed tab ignores forced updates and message changes before slow refresh");

  now += 250000; // total 310s > 300s (BADGE_MS)
  LO.update(snap); await settle();
  assert(calls.fetch.length === 2 && calls.fetch[1] === false, "slow count refresh asks once after 5 minutes while closed");

  // 2. Opening the tab renders rows, Needs you, and the delivery track.
  LO.setVisible(true); await settle();
  assert(calls.fetch.length === 3 && calls.fetch[2] === false, "opening tab asks once");
  assert(LO.count() === 4, "count() reports four fixture projects");

  const needsHtml = els["ov-needs"].innerHTML;
  const rowsHtml = els["ov-rows"].innerHTML;
  assert(needsHtml.includes("SampleApp") && needsHtml.includes("Merge PR 21") && needsHtml.includes("Open PR 21"), "Needs you shows approval + PR link");
  assert(needsHtml.includes("SampleSim") && needsHtml.includes("Update Test VM"), "Needs you shows deployment");
  assert(needsHtml.includes("SampleGame") && needsHtml.includes(">Answer<"), "Needs you shows decision without PR as Answer");
  for (const name of ["SampleApp", "SampleSim", "SampleGame", "SampleBoard"]) {
    assert(rowsHtml.includes(name), "rows include " + name);
  }
  assert(rowsHtml.includes("Agents are here") && rowsHtml.includes("is-active"), "active project is highlighted");
  // Delivery track: SampleApp is all ok, while SampleSim/SampleGame/SampleBoard never look finished.
  const simSlice = rowsHtml.slice(rowsHtml.indexOf("SampleSim"), rowsHtml.indexOf("SampleGame"));
  assert(simSlice.includes('ov-step is-past" title="Merged') && simSlice.includes('ov-step is-warn" title="Tested') && simSlice.includes('ov-step is-warn" title="Running'),
    "behind/untested project must not show Merged as finished green: " + simSlice.slice(0, 800));
  const gameSlice = rowsHtml.slice(rowsHtml.indexOf("SampleGame"), rowsHtml.indexOf("SampleBoard"));
  assert(gameSlice.includes('ov-step is-bad" title="Tested'), "failed checks show red Tested step");

  // Unreleased work: Merged must not look finished green while a release is due.
  const unreleasedOv = JSON.parse(JSON.stringify(baseOverview));
  unreleasedOv.rows[0].milestone.kind = "merged";
  unreleasedOv.rows[0].running[0].state = "unreleased";
  unreleasedOv.rows[0].running[0].text = "Latest release, without PR 22";
  currentOverview = unreleasedOv;
  LO.update({ ...snap, busMessageCount: 98 }); await settle();
  const unrelSlice = els["ov-rows"].innerHTML.slice(0, els["ov-rows"].innerHTML.indexOf("SampleSim"));
  assert(unrelSlice.includes('ov-step is-past" title="Merged') && unrelSlice.includes('ov-step is-warn" title="Released') && unrelSlice.includes('ov-step is-warn" title="Running'),
    "unreleased work stops at Released and Running: " + unrelSlice.slice(0, 800));

  // Without a passed test nothing is green, whatever else is finished.
  for (const [n, state] of ["running", "unknown", "none", "before", "fail"].entries()) {
    const pendingOv = JSON.parse(JSON.stringify(baseOverview));
    pendingOv.rows[0].tests = { ...pendingOv.rows[0].tests, state, text: "Tests: " + state };
    currentOverview = pendingOv;
    LO.update({ ...snap, busMessageCount: 200 + n }); await settle();
    const slice = els["ov-rows"].innerHTML.split("SampleSim")[0];
    assert(slice.includes("Tests: " + state) && !slice.includes("ov-step is-ok"), "no green step while tests are " + state + ": " + slice.slice(0, 900));
  }

  // One place that could not be compared keeps the whole track from looking finished, and an old release is named as old.
  const mixedOv = JSON.parse(JSON.stringify(baseOverview));
  mixedOv.rows[0].running.push({ ...mixedOv.rows[0].running[0], where: "Tablet", state: "unknown", text: "Not compared yet" });
  mixedOv.rows[1].release = { tag: "v1.0.0", old: true };
  currentOverview = mixedOv;
  LO.update({ ...snap, busMessageCount: 100 }); await settle();
  const [mixedSlice, oldSlice] = els["ov-rows"].innerHTML.split("SampleGame")[0].split("SampleSim");
  assert(mixedSlice.includes('ov-step is-idle" title="Running: Not every place could be compared') && !mixedSlice.includes("ov-step is-ok"),
    "an uncompared place must not look finished: " + mixedSlice.slice(0, 900));
  assert(oldSlice.includes('ov-step is-idle" title="Released: v1.0.0 is older than the newest merge'), "an old release is named: " + oldSlice.slice(0, 900));
  currentOverview = JSON.parse(JSON.stringify(baseOverview));
  LO.update({ ...snap, busMessageCount: 99 }); await settle();

  // 3. Check now asks with force=true; checking=true disables the button.
  clickOv({ ov: "check" }); await settle();
  assert(calls.fetch[calls.fetch.length - 1] === true, "Check now asks with force=true");
  currentOverview = { ...JSON.parse(JSON.stringify(baseOverview)), checking: true };
  now += 25000;
  LO.update(snap); await settle();
  assert(els["ov-check"].disabled === true && els["ov-check"].textContent === "Checking…", "checking state updates button");
  currentOverview = JSON.parse(JSON.stringify(baseOverview));
  now += 25000;
  LO.update(snap); await settle();
  assert(els["ov-check"].disabled === false && els["ov-check"].textContent === "Check now", "done checking restores button");

  // 4. Text from messages, titles and notes never becomes markup.
  currentOverview = JSON.parse(JSON.stringify(hostileOverview));
  LO.update({ ...snap, busMessageCount: 100 }); await settle();
  const hostilePage = els["ov-needs"].innerHTML + "\n" + els["ov-rows"].innerHTML;
  assert(!hostilePage.includes("<img") && !hostilePage.includes("<script"), "hostile markup must never enter DOM");
  assert(hostilePage.includes("&#60;img"), "hostile text is escaped and shown as text");

  // 5. Only https links become anchors (including in Needs you, milestone, next, later, and refused resume).
  currentOverview = JSON.parse(JSON.stringify(badLinksOverview));
  LO.update({ ...snap, busMessageCount: 101 }); await settle();
  const linkPage = els["ov-needs"].innerHTML + "\n" + els["ov-rows"].innerHTML;
  assert(!/href="(?:javascript:|http:|file:|data:)/i.test(linkPage), "non-https URLs must never become hrefs: " + linkPage);
  assert(!els["ov-needs"].innerHTML.includes("<a "), "non-https Needs you URL must not render an <a> link: " + els["ov-needs"].innerHTML);
  assert(linkPage.includes('href="https://example.com/safe/1"'), "valid https link still renders");

  // Restore standard overview for edit & resume tests.
  currentOverview = JSON.parse(JSON.stringify(baseOverview));
  LO.update({ ...snap, busMessageCount: 102 }); await settle();

  // 6. Edit, save, refused save, cancel, and refresh-never-replaces-open-edit for goal, note, and running version.
  const restoreBtn = { id: "restored-edit-btn", focus() { focused.push("restored-edit-btn"); } };
  document.querySelector = (sel) => (sel.includes('[data-ov="edit"]') ? restoreBtn : null);

  // 6a. Goal: open edit, refresh during edit does not replace it, refused save shows alert, valid save saves & closes.
  const goalCell = makeEditCell();
  clickOv({ ov: "edit", field: "goal", pid: "sample1" }, goalCell);
  assert(goalCell.innerHTML.includes('<form class="ov-form"') && goalCell.innerHTML.includes("Let people pick a theme") && goalCell.firstInput.focused,
    "goal edit opens with current goal focused");
  const rowsBeforeRefresh = els["ov-rows"].innerHTML;
  const fetchesBefore = calls.fetch.length;
  now += 25000;
  LO.update({ ...snap, busMessageCount: 103 }, true); await settle();
  assert(calls.fetch.length === fetchesBefore + 1, "refresh still fetches in background while editing");
  assert(els["ov-rows"].innerHTML === rowsBeforeRefresh && goalCell.innerHTML.includes('<form class="ov-form"'),
    "refresh must never replace an open edit");

  nextSaveResult = { ok: false, output: "Goal is too long." };
  els["work-pane-overview"].fire("submit", { target: makeForm({ text: "Too long goal" }, goalCell.alertEl) });
  await settle();
  assert(calls.saveNote[calls.saveNote.length - 1].join("|") === "sample1|goal|Too long goal", "saveNote called for goal");
  assert(goalCell.alertEl.textContent === "Goal is too long.", "refused goal save shows alert");
  assert(els["ov-rows"].innerHTML === rowsBeforeRefresh, "refused goal save keeps edit open");

  nextSaveResult = { ok: true, output: "Saved." };
  els["work-pane-overview"].fire("submit", { target: makeForm({ text: "  Ship themes  " }, goalCell.alertEl) });
  await settle();
  assert(calls.saveNote[calls.saveNote.length - 1].join("|") === "sample1|goal|Ship themes", "trimmed goal saved");
  assert(focused[focused.length - 1] === "restored-edit-btn", "focus returns to edit button after save");

  // Goal cancel via Escape key
  const goalCancelCell = makeEditCell();
  clickOv({ ov: "edit", field: "goal", pid: "sample1" }, goalCancelCell);
  const savesBeforeEsc = calls.saveNote.length;
  els["work-pane-overview"].fire("keydown", { key: "Escape" });
  assert(calls.saveNote.length === savesBeforeEsc, "Escape cancels without saving");

  // 6b. Note: refused save, valid save, and Cancel button.
  const noteCell = makeEditCell();
  clickOv({ ov: "edit", field: "note", pid: "sample2" }, noteCell);
  assert(noteCell.innerHTML.includes("Update the test VM, then record run 3"), "note edit prefills existing note");
  nextSaveResult = { ok: false, output: "Read-only file." };
  els["work-pane-overview"].fire("submit", { target: makeForm({ text: "New note" }, noteCell.alertEl) });
  await settle();
  assert(noteCell.alertEl.textContent === "Read-only file.", "refused note save shows alert");
  nextSaveResult = { ok: true, output: "Saved." };
  els["work-pane-overview"].fire("submit", { target: makeForm({ text: "Ready for run 4" }, noteCell.alertEl) });
  await settle();
  assert(calls.saveNote[calls.saveNote.length - 1].join("|") === "sample2|note|Ready for run 4", "note saved");

  const noteCancelCell = makeEditCell();
  clickOv({ ov: "edit", field: "note", pid: "sample2" }, noteCancelCell);
  const savesBeforeCancel = calls.saveNote.length;
  clickOv({ ov: "cancel" });
  assert(calls.saveNote.length === savesBeforeCancel, "Cancel button closes note edit without saving");

  // 6c. Running version: prefills where, refused save, valid save, and cancel.
  const runCell = makeEditCell();
  clickOv({ ov: "edit", field: "running", pid: "sample2" }, runCell);
  assert(runCell.innerHTML.includes('name="where"') && runCell.innerHTML.includes('value="Test VM"') && runCell.innerHTML.includes('name="build"'),
    "running edit prefills recorded place and shows build input");
  nextRecordResult = { ok: false, output: "Commit must be one word." };
  els["work-pane-overview"].fire("submit", { target: makeForm({ where: "Test VM", build: "bad build" }, runCell.alertEl) });
  await settle();
  assert(runCell.alertEl.textContent === "Commit must be one word.", "refused running save shows alert");
  nextRecordResult = { ok: true, output: "Recorded." };
  els["work-pane-overview"].fire("submit", { target: makeForm({ where: "Test VM", build: "2b3c4d5" }, runCell.alertEl) });
  await settle();
  assert(calls.recordRunning[calls.recordRunning.length - 1].join("|") === "sample2|Test VM|2b3c4d5", "running version saved");

  const runCancelCell = makeEditCell();
  clickOv({ ov: "edit", field: "running", pid: "sample2" }, runCancelCell);
  const recBeforeCancel = calls.recordRunning.length;
  clickOv({ ov: "cancel" });
  assert(calls.recordRunning.length === recBeforeCancel, "Cancel closes running edit without recording");

  // 7. Resume on active project (from row and from Needs you) opens target directly without switching or leave-note modal.
  clickOv({ ov: "resume", pid: "sample1" }); await settle();
  assert(calls.switchProject.length === 0, "resuming active project must not switch projects");
  assert(calls.openTarget.length === 1 && calls.openTarget[0].pr === 21, "resuming active project opens its next action");
  const activeNeedIdx = baseOverview.needs.findIndex((n) => n.project === "sample1");
  clickOv({ ov: "need", n: String(activeNeedIdx) }); await settle();
  assert(calls.switchProject.length === 0 && calls.openTarget.length === 2 && calls.openTarget[1].pr === 21,
    "clicking a Needs you button for the active project opens that need directly");

  // 8. Resume on another project asks for leave note first, saves note, switches, refreshes, opens target.
  els["leave-modal"].hidden = true;
  switchImpl = async (pid) => {
    const go = await LO.leaving({ id: "sample1", name: "SampleApp" }, { id: pid, name: "SampleSim" });
    if (!go) return { ok: false, cancelled: true };
    return { ok: true };
  };
  const resumePromise = (clickOv({ ov: "resume", pid: "sample2" }), settle());
  await settle();
  assert(els["leave-modal"].hidden === false, "resuming another project opens leave-note modal");
  assert(els["leave-title"].textContent === "Switch from SampleApp to SampleSim", "leave modal title names both projects");
  assert(els["leave-next"].innerHTML.includes("SampleSim") && els["leave-next"].innerHTML.includes("Update the test VM"), "leave modal previews destination note");

  // Refused save inside leave modal keeps modal open and shows error.
  nextSaveResult = { ok: false, output: "Could not save note." };
  els["leave-note"].value = "Finished PR 21 review";
  els["leave-form"].fire("submit", {}); await settle();
  assert(els["leave-error"].textContent === "Could not save note." && els["leave-modal"].hidden === false, "refused leave note keeps modal open");

  // Successful save closes modal, switches, refreshes, opens target.
  nextSaveResult = { ok: true, output: "Saved." };
  els["leave-form"].fire("submit", {}); await settle();
  await resumePromise;
  assert(els["leave-modal"].hidden === true, "leave modal closes after save");
  assert(calls.saveNote[calls.saveNote.length - 1].join("|") === "sample1|note|Finished PR 21 review", "leave note saved for departing project");
  assert(calls.refresh === 1 && calls.openTarget.length === 3 && calls.openTarget[2].text === "Update Test VM",
    "successful switch refreshes and opens next target");

  // 9. Resume on another project, cancelled (via Cancel button and Escape) leaves no refused error and does not refresh/open.
  const openBeforeCancel = calls.openTarget.length, refreshBeforeCancel = calls.refresh;
  clickOv({ ov: "resume", pid: "sample2" }); await settle();
  assert(els["leave-modal"].hidden === false, "leave modal opens again");
  els["leave-modal"].fire("click", { target: { id: "", closest: (sel) => (sel === "[data-leave-cancel]" ? {} : null) } });
  await settle();
  assert(els["leave-modal"].hidden === true, "Cancel closes leave modal");
  assert(calls.openTarget.length === openBeforeCancel && calls.refresh === refreshBeforeCancel, "cancelled switch does not open target or refresh");
  assert(!els["ov-rows"].innerHTML.includes("ov-refused"), "cancelled switch shows no refused banner");

  // Also test cancelling via Escape key
  clickOv({ ov: "resume", pid: "sample2" }); await settle();
  assert(els["leave-modal"].hidden === false, "leave modal opens for Escape test");
  document.fire("keydown", { key: "Escape" }); await settle();
  assert(els["leave-modal"].hidden === true && !els["ov-rows"].innerHTML.includes("ov-refused"), "Escape cancels switch cleanly");

  // 10. Resume refused: reason and https PR link stay in the row (and non-https refused URL never becomes a link).
  currentOverview = JSON.parse(JSON.stringify(baseOverview));
  currentOverview.rows[1].next = {
    who: "R", kind: "approval", text: "Merge PR 88", detail: "Ready", at: "2026-12-18T14:00:00Z",
    id: "S1", pr: 88, url: "https://example.com/pull/88",
  };
  LO.update({ ...snap, busMessageCount: 104 }); await settle();
  switchImpl = async () => ({ ok: false, output: "Ann is still working on SampleApp." });
  clickOv({ ov: "resume", pid: "sample2" }); await settle();
  const afterRefused = els["ov-rows"].innerHTML;
  assert(afterRefused.includes("ov-refused") && afterRefused.includes("Ann is still working on SampleApp."), "refused reason stays in row");
  assert(afterRefused.includes('href="https://example.com/pull/88"') && afterRefused.includes("Open PR 88"), "refused row includes PR link");
  // Survives a subsequent refresh.
  now += 25000;
  LO.update({ ...snap, busMessageCount: 105 }); await settle();
  assert(els["ov-rows"].innerHTML.includes("Ann is still working on SampleApp.") && els["ov-rows"].innerHTML.includes("Open PR 88"),
    "refused reason and PR link stay in row across refreshes");

  // Refused with non-https URL must not create an <a> tag.
  currentOverview.rows[1].next.url = "javascript:alert(1)";
  LO.update({ ...snap, busMessageCount: 106 }); await settle();
  clickOv({ ov: "resume", pid: "sample2" }); await settle();
  assert(!els["ov-rows"].innerHTML.includes('href="javascript:'), "non-https refused URL must not become an anchor");

  // 11. Empty project list & Open Projects button.
  currentOverview = { ok: true, rows: [], needs: [], checking: false, active: "", readonly: false };
  LO.update({ ...snap, busMessageCount: 107 }); await settle();
  assert(els["ov-needs"].innerHTML.includes("Nothing needs you right now."), "empty needs banner");
  assert(els["ov-rows"].innerHTML.includes("No projects yet."), "empty projects state");
  clickOv({ ov: "projects" });
  assert(calls.openProjects === 1, "Open Projects button opens picker");

  // 12. Closing the tab stops rapid requests again.
  LO.setVisible(false);
  const fetchesOnClose = calls.fetch.length;
  LO.update({ ...snap, busMessageCount: 200 }, true); await settle();
  assert(calls.fetch.length === fetchesOnClose, "closed tab stays quiet on forced refresh");
  now += 305000;
  LO.update({ ...snap, busMessageCount: 200 }); await settle();
  assert(calls.fetch.length === fetchesOnClose + 1, "closed tab still does slow count refresh after 5 minutes");

  console.log("OVERVIEW_UI_OK");
})().catch((err) => { console.error(err); process.exitCode = 1; });
"""


class OverviewUiTests(unittest.TestCase):
    def test_overview_tab_in_node(self):
        if not shutil.which("node"):
            self.skipTest("node is not installed")
        overview = ui_snapshots.build_fixture_overview()

        # Hostile markup in every text field
        hostile = copy.deepcopy(overview)
        bad = '<img src=x onerror="alert(1)"><script>bad()</script>'
        for item in hostile["needs"]:
            item.update(projectName=bad, text=bad, detail=bad, kind=bad)
        for row in hostile["rows"]:
            row.update(name=bad, problem=bad)
            row["goal"]["text"] = bad
            row["milestone"]["text"] = bad
            row["tests"]["text"] = bad
            if row["next"]:
                row["next"].update(text=bad, detail=bad)
            row["later"] = [{"who": "A", "kind": "", "text": bad, "detail": bad, "at": "", "id": "", "pr": None, "url": ""}]
            row["more"] = 1
            for place in row["running"]:
                place.update(where=bad, text=bad, commit=bad)
            row["note"]["text"] = bad

        # Non-https URLs must never become links; valid https links still work
        bad_links = copy.deepcopy(overview)
        bad_links["needs"][0]["url"] = "javascript:alert(1)"
        bad_links["needs"][0]["pr"] = 21
        bad_links["needs"][1]["url"] = "http://insecure.example/pull/8"
        bad_links["needs"][1]["pr"] = 8
        bad_links["needs"][2]["url"] = "file:///C:/Windows/win.ini"
        bad_links["needs"][2]["pr"] = 375
        bad_links["rows"][0]["milestone"]["url"] = "javascript:alert(2)"
        bad_links["rows"][0]["next"]["url"] = "http://insecure.example/pull/21"
        bad_links["rows"][1]["milestone"]["url"] = "https://example.com/safe/1"
        bad_links["rows"][1]["later"] = [
            {"who": "S", "kind": "", "text": "Bad later link", "detail": "", "at": "", "id": "", "pr": 9, "url": "data:text/html,hi"}
        ]
        bad_links["rows"][1]["more"] = 1

        with tempfile.TemporaryDirectory(prefix="overview-ui-") as tmp:
            files = []
            for name, payload in (
                ("harness.js", HARNESS),
                ("overview.json", overview),
                ("hostile.json", hostile),
                ("bad_links.json", bad_links),
            ):
                p = Path(tmp) / name
                p.write_text(payload if isinstance(payload, str) else json.dumps(payload), encoding="utf-8")
                files.append(p)
            result = subprocess.run(
                ["node", str(files[0]), str(ROOT / "ui" / "overview.js"), *map(str, files[1:])],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=60,
            )
        self.assertEqual(result.returncode, 0, f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}")
        self.assertIn("OVERVIEW_UI_OK", result.stdout)

    def test_the_page_has_every_part_overview_js_uses(self):
        html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
        script = (ROOT / "ui" / "overview.js").read_text(encoding="utf-8")
        for part in sorted(set(re.findall(r'\$\("([\w-]+)"\)', script))):
            self.assertIn(f'id="{part}"', html, f"missing id={part} in ui/index.html")
        self.assertLess(html.index('src="overview.js"'), html.index('src="app.js"'))
        self.assertIn('href="overview.css"', html)

    def test_overview_colors_come_from_the_themes(self):
        css = (ROOT / "ui" / "overview.css").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"#[0-9a-fA-F]{3,8}\b(?![-\w])|rgba?\(", css), [])
        known = set(re.findall(r"(--[\w-]+)\s*:", (ROOT / "ui" / "style.css").read_text(encoding="utf-8")))
        self.assertEqual(set(re.findall(r"var\((--[\w-]+)", css)) - known, set())

    def test_overview_css_supports_focus_responsive_and_reduced_motion(self):
        css = (ROOT / "ui" / "overview.css").read_text(encoding="utf-8")
        self.assertIn(":focus-visible", css)
        self.assertIn("@container overview", css)
        self.assertIn("prefers-reduced-motion: reduce", css)

    def test_the_fixture_covers_all_needs_and_running_states(self):
        overview = ui_snapshots.build_fixture_overview()
        self.assertEqual(len(overview["rows"]), 4)
        self.assertEqual({n["kind"] for n in overview["needs"]}, {"decision", "approval", "deployment"})
        self.assertEqual({r["tests"]["state"] for r in overview["rows"]}, {"pass", "fail", "none"})
        run_states = {p["state"] for r in overview["rows"] for p in r["running"]}
        self.assertLessEqual({"current", "behind"}, run_states)
        self.assertTrue(any(not r["running"] for r in overview["rows"]))


if __name__ == "__main__":
    unittest.main()
