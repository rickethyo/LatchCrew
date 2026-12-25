/* The Projects tab: one row for each project, and what needs the owner in any of them.
   The bridge works the rows out (get_overview); this file draws them, keeps the owner's notes and resumes a project. */
(function () {
  "use strict";
  const RECHECK_MS = 20000;         // open tab: states change without a message, and a GitHub check may have finished
  const BADGE_MS = 300000;          // closed tab: often enough for the count on the tab
  const KIND = { decision: "Decision", approval: "Approval", deployment: "Deployment" };
  const MARK = { merged: "Merged", released: "Released", reviewed: "Reviewed" };

  let ctx = null, data = null, visible = false, busy = false, again = false, force = false, failed = "";
  let lastLoad = 0, lastKey = "", lastSig = "", editing = null, answer = null, resuming = "", refused = null;

  const $ = (id) => document.getElementById(id);
  const esc = (s) => ctx.esc(s);
  const nameOf = (letter) => ctx.party(letter).name;
  const rowOf = (pid) => data && data.rows.find((r) => r.id === pid);
  const button = (cls, attrs, text) => `<button type="button" class="mini-btn ${cls}" ${attrs}>${text}</button>`;

  function avatar(letter) {
    return `<span class="id-monogram flow-ava" style="background:${ctx.color(letter)}" aria-hidden="true">${esc((nameOf(letter)[0] || "?").toUpperCase())}</span>`;
  }

  function ago(iso) {
    const age = iso ? ctx.age(iso) : "";
    return !age || age === "just now" ? age : `${age} ago`;
  }

  /** Only web addresses from the bridge become links. */
  const isHttps = (url) => /^https:\/\//.test(url || "");
  function link(url, text) {
    return isHttps(url) ? `<a class="md-link" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${text}</a>` : text;
  }

  // ---- data ----
  async function load() {
    if (busy) { again = true; return; }
    busy = true; lastLoad = Date.now();
    const forced = force;
    force = false;
    try {
      const res = await ctx.fetchOverview(forced);
      failed = res && res.ok === false ? res.output || "The project list could not be read." : "";
      if (res && res.ok !== false) data = res;
    } catch (err) {
      console.error("overview error:", err);
      failed = "The projects could not be read.";
    } finally {
      busy = false;
      render();
      if (again) { again = false; load(); }
    }
  }

  // ---- drawing ----
  function render() {
    const badge = $("ov-tab-count"), n = data ? data.needs.length : 0;
    badge.hidden = !n; badge.textContent = String(n);
    if (!visible) return;
    $("ov-check").disabled = Boolean(data && data.checking);
    $("ov-check").textContent = data && data.checking ? "Checking…" : "Check now";
    if (editing) return;            // never under the cursor of an edit
    const sig = JSON.stringify([data, failed, resuming, refused, [..."ASGPXLR"].map(nameOf), Math.floor(Date.now() / 60000)]);
    if (sig === lastSig) return;
    lastSig = sig;
    const pane = $("work-pane-overview"), focus = focusKey(document.activeElement), open = openLists();
    $("ov-needs").innerHTML = needsHtml();
    $("ov-rows").innerHTML = rowsHtml(open);
    ctx.wire(pane);
    if (focus) { const el = [...pane.querySelectorAll("[data-ov]")].find((x) => focusKey(x) === focus); if (el) el.focus({ preventScroll: true }); }
  }

  const focusKey = (el) => el && el.dataset && el.dataset.ov ? [el.dataset.ov, el.dataset.pid, el.dataset.field, el.dataset.n].join("|") : "";
  const openLists = () => new Set([...document.querySelectorAll("#ov-rows details[open]")].map((d) => d.dataset.pid));

  const KIND_ICON = { decision: "?", approval: "✓", deployment: "↑" };
  const STEP_ICON = { ok: "✓", past: "✓", warn: "!", bad: "✕", live: "◌", idle: "○" };
  const TEST_ICON = { pass: "✓", reported: "✓", fail: "✕", none: "!", before: "!", running: "◌", unknown: "○" };
  const RUN_ICON = { current: "✓", behind: "!", unreleased: "!", diverged: "!", unknown: "○" };

  /** How far the newest work got. A step is only green when nothing after it is missing. */
  function trackSteps(r) {
    const m = r.milestone || {}, t = r.tests || {}, places = r.running || [];
    const states = places.map((p) => p.state);
    const hasBehind = states.some((s) => s === "behind" || s === "diverged");
    const hasUnreleased = states.some((s) => s === "unreleased");
    const allCurrent = states.length > 0 && states.every((s) => s === "current");
    const rel = r.release || {};
    const stopped = hasBehind || hasUnreleased || t.state === "fail" || t.state === "none" || t.state === "before" || !allCurrent;
    const done = stopped ? "past" : "ok";

    const merged = m.kind === "merged" || m.kind === "released"
      ? { state: done, title: m.text || "Merged" }
      : m.kind === "reviewed"
        ? { state: "live", title: m.text || "Passed review, not merged yet" }
        : { state: "idle", title: "Nothing merged yet" };

    const tested = t.state === "pass" || t.state === "reported"
      ? { state: done, title: t.text || "Tests passed" }
      : t.state === "fail"
        ? { state: "bad", title: t.text || "Checks failed" }
        : t.state === "running"
          ? { state: "live", title: t.text || "Checks running" }
          : t.state === "none" || t.state === "before"
            ? { state: "warn", title: t.text || "No test result on main" }
            : { state: "idle", title: "Tests not checked yet" };

    const released = hasUnreleased
      ? { state: "warn", title: "Merged work is not in a release yet" }
      : rel.tag && !rel.old
        ? { state: done, title: `${rel.tag} is the latest release` }
        : { state: "idle", title: rel.tag ? `${rel.tag} is older than the newest merge` : "No release yet" };

    const badPlace = places.find((p) => p.state === "behind" || p.state === "diverged" || p.state === "unreleased");
    const running = badPlace
      ? { state: "warn", title: `${badPlace.where || "Running"}: ${badPlace.text}` }
      : allCurrent
        ? { state: t.state === "fail" ? "past" : "ok", title: "Running version is up to date" }
        : { state: "idle", title: places.length ? "Not every place could be compared" : "Running version not recorded" };

    return [
      { label: "Merged", ...merged },
      { label: "Tested", ...tested },
      { label: "Released", ...released },
      { label: "Running", ...running },
    ];
  }

  function trackHtml(r) {
    const steps = trackSteps(r);
    const summary = steps.map((s) => `${s.label}: ${s.title}`).join(". ");
    return `<ol class="ov-track" aria-label="${esc(`Delivery progress. ${summary}`)}">${steps.map((s) =>
      `<li class="ov-step is-${s.state}" title="${esc(`${s.label}: ${s.title}`)}"><span class="ov-step-mark" aria-hidden="true">${STEP_ICON[s.state]}</span><span class="ov-step-name">${s.label}</span></li>`
    ).join("")}</ol>`;
  }

  function needsHtml() {
    if (!data) return `<p class="ov-calm${failed ? " is-warn" : ""}"><span class="ov-calm-mark" aria-hidden="true">${failed ? "!" : "◌"}</span><span>${esc(failed || "Reading your projects…")}</span></p>`;
    if (!data.needs.length) return `<p class="ov-calm is-ok"><span class="ov-calm-mark" aria-hidden="true">✓</span><span><b>Nothing needs you right now.</b> ${data.checking ? "Still checking GitHub." : ""}</span></p>`;
    return `<ul class="ov-need-list">${data.needs.map((n, i) => `
      <li class="ov-need is-${esc(n.kind)}">
        <span class="ov-kind"><span class="ov-mark" aria-hidden="true">${KIND_ICON[n.kind] || "•"}</span>${KIND[n.kind] || "Note"}</span>
        <span class="ov-need-text"><b>${esc(n.projectName)}</b> ${esc(n.text)}${n.detail ? `<span class="ov-sub">${esc(n.detail)}</span>` : ""}</span>
        <span class="ov-need-actions">
          ${ago(n.at) ? `<span class="ov-need-when">${esc(ago(n.at))}</span>` : ""}
          ${isHttps(n.url) ? `<a class="mini-btn ov-pr-link" href="${esc(n.url)}" target="_blank" rel="noopener noreferrer">${n.pr ? `Open PR ${esc(n.pr)}` : "Open link"}</a>` : ""}
          ${button("ov-go", `data-ov="need" data-n="${i}"`, n.kind === "decision" && !n.pr ? "Answer" : "Resume")}
        </span>
      </li>`).join("")}</ul>`;
  }

  function rowsHtml(open) {
    if (!data) return "";
    if (!data.rows.length) return `<div class="flow-empty ov-empty"><b>No projects yet.</b><p>Open a repository folder to add your first one.</p>${button("ov-empty-btn", 'data-ov="projects"', "Open Projects")}</div>`;
    const head = ["Current goal", "Latest milestone", "Next action", "Running version"];
    return `<div class="ov-projects-head"><h3>Projects <span class="ov-count">${data.rows.length}</span></h3></div>
      <table class="ov-table" role="table"><thead role="rowgroup"><tr role="row">${head.map((h) => `<th scope="col" role="columnheader">${h}</th>`).join("")}</tr></thead>
      ${data.rows.map((r) => `<tbody role="rowgroup" class="ov-row${r.active ? " is-active" : ""}${r.needs && r.needs.length ? " has-needs" : ""}">
        <tr role="row" class="ov-card-head"><th scope="rowgroup" role="rowheader" colspan="4" class="ov-name">${nameHtml(r)}</th></tr>
        <tr role="row" class="ov-card-body">
          ${[goalHtml(r), milestoneHtml(r), nextHtml(r, open.has(r.id)), runningHtml(r)].map((html, i) => `<td role="cell"><span class="ov-label" aria-hidden="true">${head[i]}</span>${html}</td>`).join("")}
        </tr>
        <tr role="row" class="ov-note"><td role="cell" colspan="4">${noteHtml(r)}</td></tr>
      </tbody>`).join("")}</table>`;
  }

  function nameHtml(r) {
    const when = r.checkedAt ? `Checked ${ago(r.checkedAt)}` : data.checking ? "Checking…" : "Not checked yet";
    const activity = r.live.length ? `${r.live.map(nameOf).join(" and ")} working` : r.lastMessage ? `Last message ${ago(r.lastMessage)}` : "";
    return `<div class="ov-head-bar">
      <div class="ov-id">
        <span class="ov-title-row">
          <span class="ov-title">${esc(r.name)}</span>
          ${r.active ? `<span class="ov-chip is-on"><span class="ov-dot" aria-hidden="true"></span>Agents are here</span>` : ""}
          ${r.found ? "" : `<span class="ov-chip is-warn"><span class="ov-mark" aria-hidden="true">!</span>Its folder was not found.</span>`}
        </span>
        <span class="ov-meta-row">
          ${activity ? `<span class="ov-meta">${esc(activity)}</span>` : ""}
          <span class="ov-meta">${esc(when)}</span>
          ${r.problem ? `<span class="ov-meta is-warn"><span class="ov-mark" aria-hidden="true">!</span>${esc(r.problem)}</span>` : ""}
        </span>
      </div>
      ${trackHtml(r)}
    </div>`;
  }

  function goalHtml(r) {
    const g = r.goal, edit = data.readonly ? "" : button("ov-edit", `data-ov="edit" data-field="goal" data-pid="${esc(r.id)}" aria-label="${g.source === "you" ? "Edit" : "Set"} the goal of ${esc(r.name)}"`, g.source === "you" ? "Edit" : "Set goal");
    if (!g.text) return `<span class="ov-none">No goal known.</span> ${edit}`;
    return `<span class="ov-text ov-clamp" title="${esc(g.text)}">${esc(g.text)}</span><span class="ov-sub">${g.source === "you" ? `Set by you ${esc(ago(g.at))}` : "Guessed from messages"} ${edit}</span>`;
  }

  function milestoneHtml(r) {
    const m = r.milestone, t = r.tests;
    const main = m.text ? `<span class="ov-text">${link(m.url, esc(m.text))}</span><span class="ov-sub">${MARK[m.kind] || ""} ${esc(ago(m.at))}${m.by ? ` by ${esc(nameOf(m.by))}` : ""}</span>`
      : `<span class="ov-none">Nothing recorded yet.</span>`;
    const tone = { pass: "ok", reported: "ok", fail: "bad", none: "warn", before: "warn", running: "live" }[t.state] || "";
    const mark = TEST_ICON[t.state] ? `<span class="ov-mark" aria-hidden="true">${TEST_ICON[t.state]}</span>` : "";
    return main + (t.text ? `<span class="ov-sub ov-tests ov-clamp${tone ? ` is-${tone}` : ""}" title="${esc(t.text)}">${mark}${esc(t.text)}${t.by ? ` (${esc(nameOf(t.by))})` : ""}</span>` : "");
  }

  function actionHtml(a) {
    const who = a.who ? `${avatar(a.who)}<span class="ov-who${a.who === "R" ? " is-you" : ""}">${a.who === "R" ? "You" : esc(nameOf(a.who))}</span>` : "";
    return `<span class="ov-action">${who}<span class="ov-text">${link(a.url, esc(a.text))}</span></span>${a.detail ? `<span class="ov-sub">${esc(a.detail)}</span>` : ""}`;
  }

  function nextHtml(r, open) {
    if (!r.next) return `<span class="ov-none">${r.checkedAt || !r.github ? "Nothing is waiting." : "Not known until GitHub is checked."}</span>`;
    const hidden = r.more - r.later.length;
    return actionHtml(r.next) + (r.more ? `<details class="ov-later" data-pid="${esc(r.id)}"${open ? " open" : ""}><summary>${r.more} more</summary>
      <ul>${r.later.map((a) => `<li>${actionHtml(a)}</li>`).join("")}${hidden > 0 ? `<li class="ov-sub">and ${hidden} more in Work</li>` : ""}</ul></details>` : "");
  }

  function runningHtml(r) {
    const tone = { current: "ok", behind: "warn", unreleased: "warn", diverged: "warn" };
    const places = r.running.map((p) => {
      if (p.source === "report") {
        const later = p.pulls.length ? ` ${p.pulls.length === 1 ? `PR ${esc(p.pulls[0])} merged` : `${p.pulls.length} pull requests merged`} after that.` : "";
        return `<li><span class="ov-text ov-clamp" title="${esc(p.text)}">${esc(p.text)}</span><span class="ov-sub">Last install report, ${esc(ago(p.at))} by ${esc(nameOf(p.by))}.${later}</span></li>`;
      }
      const build = p.commit ? p.commit.slice(0, 7) : p.version;
      return `<li><span class="ov-text">${esc(p.where)} <code class="ov-build">${esc(build)}</code></span><span class="ov-chip${tone[p.state] ? ` is-${tone[p.state]}` : ""}"><span class="ov-mark" aria-hidden="true">${RUN_ICON[p.state] || "○"}</span>${esc(p.text)}</span>
        ${p.at ? `<span class="ov-sub">Recorded ${esc(ago(p.at))} by ${p.by === "R" ? "you" : esc(nameOf(p.by))}</span>` : ""}</li>`;
    }).join("");
    const add = data.readonly ? "" : button("ov-edit", `data-ov="edit" data-field="running" data-pid="${esc(r.id)}" aria-label="Record what runs where for ${esc(r.name)}"`, "Record");
    return (places ? `<ul class="ov-places">${places}</ul>` : `<span class="ov-none">Not recorded.</span> `) + add;
  }

  /** The note, and Resume beside it: read where you were, then go there. */
  function noteHtml(r) {
    const n = r.note, edit = data.readonly ? "" : button("ov-edit", `data-ov="edit" data-field="note" data-pid="${esc(r.id)}" aria-label="${n.text ? "Edit" : "Add"} the note for ${esc(r.name)}"`, n.text ? "Edit" : "Add a note");
    return `<div class="ov-note-bar">
        <span class="ov-note-copy"><span class="ov-left">Where you left off</span> ${n.text ? `<span class="ov-text">${esc(n.text)}</span> <span class="ov-sub">${esc(ago(n.at))}</span>` : `<span class="ov-none">No note yet.</span>`} ${edit}</span>
        ${r.found ? button("ov-resume", `data-ov="resume" data-pid="${esc(r.id)}"${resuming ? " disabled" : ""} aria-label="Resume ${esc(r.name)}"`, resuming === r.id ? "Switching…" : "Resume") : ""}
      </div>
      ${refused && refused.pid === r.id ? `<p class="ov-refused" role="status"><span class="ov-mark" aria-hidden="true">!</span>${esc(refused.text)}${refused.url ? ` ${link(refused.url, `Open PR ${esc(refused.pr)}`)}` : ""}</p>` : ""}`;
  }

  // ---- editing in place ----
  function startEdit(btn) {
    const r = rowOf(btn.dataset.pid), field = btn.dataset.field, cell = btn.closest("td");
    if (!r || !cell) return;
    editing = { pid: r.id, field };
    const input = (name, label, value, max) => `<label class="ov-field"><span>${label}</span><input type="text" class="form-control" name="${name}" maxlength="${max}" value="${esc(value)}" autocomplete="off" /></label>`;
    const fields = field === "running"
      ? input("where", "Where it runs", (r.running.find((p) => p.source === "record") || {}).where || "", 60) + input("build", "Commit or version (empty if nothing runs there now)", "", 60)
      : input("text", field === "goal" ? "What you are trying to accomplish (empty to go back to the guess)" : "Where you left off", field === "goal" ? (r.goal.source === "you" ? r.goal.text : "") : r.note.text, 200);
    cell.innerHTML = `<form class="ov-form">${fields}<span class="ov-form-row"><button type="submit" class="btn btn-primary btn-xs">Save</button><button type="button" class="btn btn-ghost btn-xs" data-ov="cancel">Cancel</button><span class="ov-sub is-warn" role="alert"></span></span></form>`;
    const first = cell.querySelector("input");
    if (first) { first.focus(); first.select(); }
  }

  function endEdit() {
    const was = editing;
    editing = null; lastSig = "";
    render();
    const btn = was && document.querySelector(`#ov-rows [data-ov="edit"][data-field="${was.field}"][data-pid="${was.pid}"]`);
    if (btn) btn.focus({ preventScroll: true });
  }

  async function saveEdit(form) {
    const { pid, field } = editing, value = (name) => form.elements[name].value.trim();
    const res = await (field === "running" ? ctx.recordRunning(pid, value("where"), value("build")) : ctx.saveNote(pid, field, value("text")));
    if (!res || !res.ok) { form.querySelector('[role="alert"]').textContent = (res && res.output) || "Not saved."; return; }
    await load();
    endEdit();
  }

  // ---- resume ----
  /** Switch to the project if the agents are elsewhere, then open what is next there. */
  async function resume(pid, target) {
    const r = rowOf(pid);
    if (!r || resuming) return;
    if (!r.active) {
      resuming = pid; lastSig = ""; render();
      let res = null;
      try { res = await ctx.switchProject(pid); }
      finally { resuming = ""; lastSig = ""; render(); }
      if (!res || !res.ok) {   // stays in the row, with the pull request to read meanwhile
        const pr = target && target.pr ? target : r.next || {};
        refused = res && res.cancelled ? null : { pid, text: (res && res.output) || "The project was not switched.", pr: pr.pr, url: pr.url };
        lastSig = ""; render();
        return;
      }
      refused = null;
      await ctx.refresh();
    }
    ctx.openTarget(target || r.next || (r.goal.id ? { id: r.goal.id } : null));
  }

  /** Asked before every switch: a line on where the current project was left. Resolves to false when cancelled. */
  function leaving(from, to) {
    if (!ctx || !$("leave-modal")) return Promise.resolve(true);
    const old = rowOf(from.id), next = rowOf(to.id);
    $("leave-title").textContent = `Switch from ${from.name} to ${to.name}`;
    $("leave-label").textContent = `Where are you leaving ${from.name}?`;
    $("leave-note").value = old ? old.note.text : "";
    $("leave-next").innerHTML = next && (next.note.text || next.next)
      ? `<b>${esc(to.name)}</b> ${esc(next.note.text ? `You wrote: ${next.note.text}` : `Next there: ${next.next.text}`)}` : "";
    $("leave-error").textContent = "";
    $("leave-modal").hidden = false;
    $("leave-note").focus(); $("leave-note").select();
    return new Promise((resolve) => {
      if (answer) answer(false);
      answer = (go) => { answer = null; $("leave-modal").hidden = true; resolve(go); };
      answer.from = from.id; answer.was = old ? old.note.text : "";
    });
  }

  async function leave() {
    const done = answer, text = $("leave-note").value.trim();
    if (!done) return;
    if (text !== done.was) {
      const res = await ctx.saveNote(done.from, "note", text);
      if (!res || !res.ok) { $("leave-error").textContent = (res && res.output) || "The note was not saved."; return; }
    }
    done(true);
    load();
  }

  function init(context) {
    ctx = context;
    const pane = $("work-pane-overview");
    if (!pane) return;
    pane.addEventListener("click", (e) => {
      const el = e.target.closest("[data-ov]");
      if (!el) return;
      const what = el.dataset.ov;
      if (what === "resume") resume(el.dataset.pid);
      else if (what === "need") { const n = data.needs[Number(el.dataset.n)]; if (n) resume(n.project, n); }
      else if (what === "edit" && !editing) startEdit(el);
      else if (what === "cancel") endEdit();
      else if (what === "projects") ctx.openProjects();
      else if (what === "check") { force = true; load(); }
    });
    pane.addEventListener("submit", (e) => { e.preventDefault(); if (editing) saveEdit(e.target); });
    pane.addEventListener("keydown", (e) => { if (e.key === "Escape" && editing) { e.preventDefault(); e.stopPropagation(); endEdit(); } });
    $("leave-form").addEventListener("submit", (e) => { e.preventDefault(); leave(); });
    // Every way out of the dialog that isn't "Switch" cancels: its buttons, Esc, or a click beside it.
    $("leave-modal").addEventListener("click", (e) => { if (answer && (e.target.id === "leave-modal" || e.target.closest("[data-leave-cancel]"))) answer(false); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && answer) { e.preventDefault(); e.stopPropagation(); answer(false); } }, true);
  }

  window.LatchOverview = {
    init, leaving,
    /** Called on every refresh of the app. */
    update(snap, forced) {
      if (!ctx || !snap) return;
      const key = [snap.busMessageCount, snap.activeProject && snap.activeProject.id, (snap.agents || []).map((a) => Number(Boolean(a.running))).join("")].join("|");
      const wait = visible ? RECHECK_MS : BADGE_MS;
      if (!data || (visible && (forced || key !== lastKey)) || (data.checking && Date.now() - lastLoad > 3000) || Date.now() - lastLoad > wait) { lastKey = key; load(); }
      else render();
    },
    setVisible(on) {
      if (!ctx || visible === on) return;
      visible = on;
      if (!on) { editing = null; return; }
      lastSig = "";
      render(); load();
    },
    count: () => (data ? data.rows.length : 0),
  };
})();
