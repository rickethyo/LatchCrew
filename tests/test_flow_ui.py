"""The Flow tab's page code, run in Node on what the real graph builder returns for made-up messages."""
import copy
import json
from pathlib import Path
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
const flow = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const calls = { fetch: [], reply: [], prefs: {}, approve: [], detail: [], toast: [], scrolled: [] };
const els = {};
function makeEl(id) {
  const on = {};
  const classes = new Set();
  return {
    id, dataset: {}, innerHTML: "", textContent: "", value: "", hidden: false, scrollTop: 0, scrollLeft: 0, tabIndex: 0,
    clientWidth: id === "flow-view" ? 1000 : 600, scrollWidth: 0, on,
    classList: { toggle(c, v) { v ? classes.add(c) : classes.delete(c); }, contains: (c) => classes.has(c) },
    addEventListener(type, fn) { (on[type] = on[type] || []).push(fn); },
    fire(type, event) { for (const fn of on[type] || []) fn(Object.assign({ preventDefault() {} }, event)); },
    setAttribute() {}, focus() {}, querySelectorAll: () => [],
  };
}
const document = {
  hidden: false, activeElement: null,
  getElementById: (id) => els[id] || (els[id] = makeEl(id)),
  querySelectorAll: () => [],
};
let now = Date.parse("2026-12-18T14:20:00Z");
class FakeDate extends Date { static now() { return now; } }
const windowObj = {};
vm.runInNewContext(fs.readFileSync(process.argv[2], "utf8"), { window: windowObj, document, console, Date: FakeDate, Map, Set, Promise, JSON, Math, Object });
const names = { A: "Ann", S: "Ben", G: "Sam", R: "Owner" };
let filter = "", answer = flow;
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
windowObj.LatchFlow.init({
  esc, party: (l) => ({ name: names[l] || l }), color: (l) => `var(--id-${l})`, age: () => "5m", toast: (t) => calls.toast.push(t),
  openDetail: (k) => calls.detail.push(k), approve: (...a) => calls.approve.push(a), wire() {}, markRead() {}, autoSize() {},
  formatBody: esc, fingerprint: (s) => s.fp, time: (t) => t.slice(11, 16), dateTime: (t) => t, filterAgent: () => filter,
  readonly: () => false, getPref: (k) => calls.prefs[k], setPref: (k, v) => { calls.prefs[k] = v; }, refresh() {},
  reply: (...a) => { calls.reply.push(a); return Promise.resolve({ ok: true, output: "Reply sent." }); },
  fetchFlow: (run, seen) => { calls.fetch.push([run, seen]); return Promise.resolve(answer); }, showDetails() {},
});
const LF = windowObj.LatchFlow;
const settle = async () => { for (let i = 0; i < 8; i++) await new Promise((r) => setImmediate(r)); };
const pick = (data) => ({ target: { closest: (sel) => {
  const key = (/\[data-([a-z]+)\]/.exec(sel) || [])[1];
  if (sel === ".flow-box") return data.box ? { dataset: data } : null;
  if (sel === "button" || (key && key in data)) return { dataset: data };
  return null;
} } });
const box = (key) => { const h = els["flow-view"].innerHTML, i = h.indexOf(`data-box="${key}"`); return h.slice(h.lastIndexOf("<button", i), h.indexOf("</button>", i)); };
function assert(ok, msg) { if (!ok) throw new Error("ASSERTION FAILED: " + msg); }

(async () => {
  const snap = { fp: "1", activeProject: { id: "aaaa" }, agents: [], claims: [], messages: [], workItems: [] };

  // Nothing is asked for while the tab is closed; once open, only a change asks again.
  LF.update(snap); await settle();
  assert(calls.fetch.length === 0, "a closed Flow tab must not ask for the graph");
  LF.setVisible(true); await settle();
  assert(calls.fetch.length === 1, "opening the tab asks once, got " + calls.fetch.length);
  LF.update(snap); LF.update(snap); await settle();
  assert(calls.fetch.length === 1, "an unchanged refresh must not ask again");
  LF.update({ ...snap, fp: "2" }); await settle();
  assert(calls.fetch.length === 2, "a new message must ask again");
  now += 30000; LF.update({ ...snap, fp: "2" }); await settle();
  assert(calls.fetch.length === 3, "the graph is checked again after a while, since work goes quiet without a message");
  assert(calls.prefs["latchcrew.flowSeen.aaaa"] === flow.latest, "the first look starts the count of new messages at the newest one");

  // One lane for each pull request, a box for each step, and lines between them.
  const view = els["flow-view"].innerHTML;
  assert((view.match(/<section class="flow-lane"/g) || []).length === 3, "expected three lanes");
  assert((view.match(/class="flow-box /g) || []).length === flow.run.steps, "every step needs a box");
  assert((view.match(/<path /g) || []).length === flow.run.edges.length, "every link needs a line");
  assert(view.includes("<b>PR 21</b>") && view.includes("<b>No pull request</b>"), "lanes are named");
  assert(box("pr22-work-G").includes("round 2") && box("pr22-work-G").includes("is-stacked"), "fixes show as a second round");
  assert(box("pr21-review-A").includes('aria-label="Review PR 21. Ann: Done. After Build the picker and save the choice."'), "a box says in words what it is and what it follows: " + box("pr21-review-A"));
  assert((view.match(/tabindex="0"/g) || []).length === 1, "the graph is one tab stop");

  // The step that needs the owner opens first, with its question and an answer that closes it.
  assert(els["flow-since"].innerHTML.includes("Ben asks you something."), "the question is announced: " + els["flow-since"].innerHTML);
  const body = els["flow-body"].innerHTML;
  assert(body.includes("Waiting for your answer") && body.includes("Should the help page show pictures of each theme?"), "the question is shown in full");
  assert(els["flow-to"].textContent === "Answers S32 and closes it", els["flow-to"].textContent);
  const input = els["flow-input"];
  input.value = "Yes, small ones"; input.fire("keydown", { key: "Enter", ctrlKey: true }); await settle();
  assert(JSON.stringify(calls.reply[0]) === JSON.stringify(["S32", "S", "fyi", "Yes, small ones", ["S32"]]), "answer: " + JSON.stringify(calls.reply[0]));
  assert(input.value === "", "a sent answer leaves the field empty");

  // A question about another step goes to its agent and hangs on its newest round. Drafts stay with their step.
  els["flow-view"].fire("click", pick({ box: "pr22-work-G" }));
  assert(els["flow-head"].innerHTML.includes("Draw the five theme previews") && els["flow-body"].innerHTML.includes("2 rounds, newest first"), "a click shows that step");
  input.value = "How long?"; input.fire("input", {});
  els["flow-view"].fire("click", pick({ box: "pr21-merge-R" }));
  assert(input.value === "", "a draft must not follow to another step");
  assert(els["flow-body"].innerHTML.includes("Approve merge"), "a finished review offers the merge");
  els["inspector-flow-view"].fire("click", pick({ approve: "S", pr: "21" }));
  assert(JSON.stringify(calls.approve[0]) === '["S","merge","PR 21"]', "the merge goes to the approval screen: " + JSON.stringify(calls.approve));
  els["flow-view"].fire("click", pick({ box: "pr22-work-G" }));
  assert(input.value === "How long?", "the draft comes back");
  els["flow-form"].fire("submit", {}); await settle();
  assert(JSON.stringify(calls.reply[1]) === JSON.stringify(["S30", "G", "ask", "How long?", []]), "ask: " + JSON.stringify(calls.reply[1]));

  // A question asked outside a handoff sits in the owner's own box, but its answer goes to the agent who asked.
  const saved = JSON.parse(JSON.stringify(flow)), asking = flow.run.lanes.flatMap((l) => l.boxes).find((b) => b.asks.length);
  asking.who = "R"; flow.messages[asking.asks[asking.asks.length - 1]].letter = "S";
  LF.update({ ...snap, fp: "own" }, true); await settle();
  els["flow-view"].fire("click", pick({ box: asking.key }));
  assert(els["flow-since"].innerHTML.includes("Ben asks you something."), "the asker is named: " + els["flow-since"].innerHTML);
  assert(box(asking.key).includes("Ben") && !box(asking.key).includes("Owner"), "the box shows the asker: " + box(asking.key));
  input.value = "Go ahead"; els["flow-form"].fire("submit", {}); await settle();
  assert(calls.reply[2][1] === "S" && calls.reply[2][2] === "fyi", "the answer goes to the asker: " + JSON.stringify(calls.reply[2]));
  Object.assign(flow, saved); LF.update({ ...snap, fp: "own2" }, true); await settle();

  // Arrow keys move between steps.
  const press = (key, from) => els["flow-view"].fire("keydown", { key, target: { closest: () => ({ dataset: { box: from } }) } });
  document.querySelectorAll = (sel) => sel.includes(".flow-box") ? flow.run.lanes.flatMap((l) => l.boxes).map((b) => ({ dataset: { box: b.key }, classList: { toggle() {} }, setAttribute() {}, focus() {}, scrollIntoView() { calls.scrolled.push(b.key); } })) : [];
  press("ArrowRight", "pr21-work-S"); assert(els["flow-head"].innerHTML.includes("Review PR 21"), "right goes to the review");
  press("ArrowDown", "pr21-review-A"); assert(els["flow-head"].innerHTML.includes("Review PR 22"), "down goes to the next lane");

  // Opening a message from elsewhere goes to its step and scrolls there; a later refresh leaves the scroll alone.
  LF.open("S30"); await settle();
  assert(els["flow-head"].innerHTML.includes("Draw the five theme previews") && calls.scrolled.join() === "pr22-work-G", "a message opens its step: " + calls.scrolled);
  els["flow-view"].scrollTop = 40;
  LF.update({ ...snap, fp: "2b" }, true); await settle();
  assert(calls.scrolled.length === 1 && els["flow-view"].scrollTop === 40, "a refresh must not move the view");

  // Mark as seen saves the time of the newest message; choosing an agent dims the others.
  calls.prefs["latchcrew.flowSeen.aaaa"] = "2026-12-18T14:00:00Z";
  els["flow-since"].fire("click", pick({ seen: "" })); await settle();
  assert(calls.prefs["latchcrew.flowSeen.aaaa"] === flow.latest, "mark as seen");
  filter = "Ann"; LF.filterChanged();
  assert(box("pr22-work-G").includes("is-dim") && !box("pr21-review-A").includes("is-dim"), "only Ann's steps stay bright");
  filter = ""; LF.filterChanged();

  // Text from messages is shown as text.
  answer = JSON.parse(fs.readFileSync(process.argv[4], "utf8"));
  LF.update({ ...snap, fp: "3" }); await settle();
  const page = Object.values(els).map((e) => e.innerHTML).join("\n");
  assert(!page.includes("<img"), "markup in a message must not reach the page");
  assert(page.includes("&#60;img"), "it is shown as text instead");

  // Many finished lanes fold into one line, and open again.
  answer = JSON.parse(fs.readFileSync(process.argv[5], "utf8"));
  LF.update({ ...snap, fp: "4" }); await settle();
  const lanes = () => (els["flow-view"].innerHTML.match(/<section class="flow-lane"/g) || []).length;
  assert(lanes() === 6 && els["flow-view"].innerHTML.includes("3 finished lanes"), "nine lanes show as six and a line: " + lanes());
  els["flow-view"].fire("click", pick({ unfold: "" }));
  assert(lanes() === 9, "the line opens to all nine");

  // An empty project says so, and closing the tab stops the requests.
  answer = { runs: [], run: null, looseNotes: [], looseCount: 0, latest: "", messages: {}, project: { id: "aaaa" } };
  LF.update({ ...snap, fp: "5" }); await settle();
  assert(els["flow-view"].innerHTML.includes("No work in this project yet") && els["flow-form"].hidden, "empty project");
  LF.setVisible(false);
  const before = calls.fetch.length;
  LF.update({ ...snap, fp: "6" }); await settle();
  assert(calls.fetch.length === before, "a closed tab stays quiet");
  console.log("FLOW_UI_OK");
})().catch((err) => { console.error(err); process.exitCode = 1; });
"""


class FlowUiTests(unittest.TestCase):
    def test_flow_tab_in_node(self):
        if not shutil.which("node"): self.skipTest("node is not installed")
        flow = ui_snapshots.build_fixture_flow()
        hostile = copy.deepcopy(flow)
        bad = '<img src=x onerror="alert(1)">'
        hostile["runs"][0]["title"] = hostile["run"]["title"] = bad
        for lane in hostile["run"]["lanes"]:
            lane["branch"] = bad
            for box in lane["boxes"]:
                box.update(title=bad, line=bad, why=bad, label=bad)
                for row in box["rounds"]: row["title"] = bad
        for m in hostile["messages"].values(): m.update(subject=bad, body=bad, tests=bad, commit=bad)
        many = copy.deepcopy(flow)
        done = next(lane for lane in many["run"]["lanes"] if lane["pr"] == 21)
        done["boxes"][-1].update(state="done", label="Merged")
        for n in range(1, 7):
            lane = json.loads(json.dumps(done).replace("pr21", f"pr{n}").replace("PR 21", f"PR {n}")); lane["pr"] = n
            many["run"]["lanes"].insert(0, lane)
        with tempfile.TemporaryDirectory(prefix="flow-ui-") as tmp:
            files = []
            for name, data in (("harness.js", HARNESS), ("flow.json", flow), ("hostile.json", hostile), ("many.json", many)):
                files.append(Path(tmp) / name)
                files[-1].write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
            result = subprocess.run(["node", str(files[0]), str(ROOT / "ui" / "flow.js"), *map(str, files[1:])],
                                    capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("FLOW_UI_OK", result.stdout)

    def test_the_page_has_every_part_flow_js_uses(self):
        import re
        html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
        script = (ROOT / "ui" / "flow.js").read_text(encoding="utf-8")
        for part in sorted(set(re.findall(r'\$\("([\w-]+)"\)', script))): self.assertIn(f'id="{part}"', html)
        self.assertLess(html.index('src="flow.js"'), html.index('src="app.js"'))
        self.assertIn('href="flow.css"', html)

    def test_flow_colors_come_from_the_themes(self):
        import re
        css = (ROOT / "ui" / "flow.css").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"#[0-9a-fA-F]{3,8}\b(?![-\w])|rgba?\(", css), [])
        known = set(re.findall(r"(--[\w-]+)\s*:", (ROOT / "ui" / "style.css").read_text(encoding="utf-8")))
        self.assertEqual(set(re.findall(r"var\((--[\w-]+)", css)) - known, set())

    def test_the_fixture_shows_every_kind_of_step(self):
        flow = ui_snapshots.build_fixture_flow()
        states = {b["state"] for lane in flow["run"]["lanes"] for b in lane["boxes"]}
        self.assertLessEqual({"you", "live", "done", "changes", "wait"}, states)
        self.assertEqual({m["frm"] for m in flow["messages"].values()}, {"Ann", "Ben", "Sam", "Owner"})


if __name__ == "__main__":
    unittest.main()
