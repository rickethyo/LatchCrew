/* The Flow tab: the active project's work as connected boxes, one lane for each pull request.
 *
 * flow_graph.py decides what the runs, lanes, boxes and rounds are; this file draws them. Its data is a request of its
 * own (get_flow), made only while the tab is open and only when something changed, because the regular refresh is large.
 */
(function () {
  "use strict";
  const BOX_H = 98, ROW_GAP = 20, COL_GAP = 32, PAD = 12, LANE_HEAD = 27, LANE_GAP = 8, LANE_FOOT = 10;
  const MIN_W = 184, MAX_W = 290;
  const LIST_BELOW = 560;       // narrower than this, the boxes are a plain list
  const MAX_LANES = 6;          // finished lanes beyond this many fold into one line
  const RECENT_RUNS = 5;
  const RECHECK_MS = 20000;     // work goes quiet and marks change without a new message
  const ICON = { done: "✓", quiet: "–", stale: "!", you: "!", changes: "↺", moved: "→" };
  const KIND = { fyi: "note", ask: "question", handoff: "handoff", mini: "result", done: "result", approve: "approval" };

  let ctx = null, data = null, snap = null, visible = false;
  let runId = "", boxKey = "", picked = false, wantMessage = "", shownRun = null, reveal = false;
  let busy = false, again = false, lastKey = "", lastLoad = 0, lastSig = "", width = 0, places = {};
  const roundOpen = new Map(), drafts = new Map(), kinds = new Map(), unfolded = new Set();
  let reader = null, shownFilter = "";

  const $ = (id) => document.getElementById(id);
  const esc = (s) => ctx.esc(s);
  const nameOf = (letter) => letter === "all" ? "Everyone" : ctx.party(letter).name;
  const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
  const boxes = () => data && data.run ? data.run.lanes.flatMap((lane) => lane.boxes) : [];
  const boxOf = (key) => boxes().find((b) => b.key === key) || null;
  const laneOf = (key) => data.run.lanes.find((lane) => lane.boxes.some((b) => b.key === key));
  const author = (lane) => { const b = lane.boxes.find((x) => x.role === "work" && x.state !== "moved"); return b ? b.who : ""; };
  const ms = (iso) => Date.parse(iso) || 0;

  function took(from, to) {
    const s = Math.max(0, Math.round((to - from) / 1000));
    if (s < 60) return `${s} s`;
    const m = Math.round(s / 60);
    if (m < 90) return `${m} min`;
    const h = Math.round(m / 60);
    return h < 48 ? `${h} h` : `${Math.round(h / 24)} days`;
  }

  function avatar(letter) {
    const text = letter === "all" ? "∗" : (nameOf(letter)[0] || "?").toUpperCase();
    return `<span class="id-monogram flow-ava" style="background:${ctx.color(letter)}" aria-hidden="true">${esc(text)}</span>`;
  }

  const icon = (state) => `<span class="flow-icon is-${state}" aria-hidden="true">${ICON[state] || ""}</span>`;

  // ---- data ----
  const seenKey = () => `latchcrew.flowSeen.${(snap && snap.activeProject && snap.activeProject.id) || "none"}`;
  const seen = () => ctx.getPref(seenKey()) || "";

  /** What the graph depends on, from the regular refresh: when this is unchanged there is nothing new to ask for. */
  function changeKey(s) {
    return [
      ctx.fingerprint(s), (s.agents || []).map((a) => `${a.letter}${a.running ? 1 : 0}`).join(""),
      (s.claims || []).map((c) => c.slug).join(), (s.messages || []).reduce((n, m) => n + (m.taken || []).length, 0),
      (s.workItems || []).filter((i) => i.merged === "verified").length,
    ].join("|");
  }

  async function load() {
    if (busy) { again = true; return; }
    busy = true; lastLoad = Date.now();
    const asked = runId;
    try {
      const res = await ctx.fetchFlow(asked, seen());
      if (asked !== runId) again = true;
      else if (res) apply(res);
    } catch (err) {
      console.error("flow error:", err);
      if (!data) $("flow-view").innerHTML = `<div class="flow-empty"><b>The graph could not be read.</b><p>The full log still shows every message.</p></div>`;
    } finally {
      busy = false;
      if (again) { again = false; load(); }
    }
  }

  function apply(res) {
    if (data && data.project && res.project && data.project.id !== res.project.id) { boxKey = ""; picked = false; }
    data = res;
    if (runId !== "notes") {
      const id = res.run ? res.run.id : "";
      if (id !== runId && !wantMessage) { boxKey = ""; picked = false; }
      runId = id;
    }
    if (wantMessage) {
      const hit = res.run && res.run.messages.find((m) => m.id === wantMessage);
      if (hit) { boxKey = hit.box; picked = reveal = true; const lane = laneOf(boxKey); if (lane && finished(lane)) unfolded.add(res.run.id); }
      wantMessage = "";
    }
    if (!boxOf(boxKey)) picked = false;
    if (!picked) boxKey = firstBox();
    if (runId !== shownRun) { shownRun = runId; reveal = true; }
    if (!seen() && res.latest) ctx.setPref(seenKey(), res.latest);
    const sig = JSON.stringify([res, boxKey]);
    if (sig === lastSig && !reveal) { tick(); return; }
    lastSig = sig;
    render();
  }

  /** What to open first: a step that needs the owner, else live work, else the newest step. */
  function firstBox() {
    const all = boxes();
    const newest = (list) => list.slice().sort((a, b) => ms(lastStart(b)) - ms(lastStart(a)))[0];
    const hit = all.find((b) => b.state === "you") || newest(all.filter((b) => b.state === "live"))
      || newest(all.filter((b) => b.role !== "merge")) || all[0];
    return hit ? hit.key : "";
  }
  const lastStart = (b) => b.rounds.length ? b.rounds[b.rounds.length - 1].start : "";

  // ---- drawing ----
  function render() {
    if (!visible || !data) return;
    renderRuns(); renderSince(); renderGraph(); renderDetails(); tick();
  }

  /** The runs as a row of buttons. Those that don't fit move to the list of older runs. */
  function renderRuns() {
    const current = data.runs.find((r) => r.id === runId), row = $("flow-runs");
    const list = data.runs.filter((r) => r.state !== "done").concat(data.runs.filter((r) => r.state === "done"));
    let shown = list.slice(0, RECENT_RUNS);
    if (current && !shown.includes(current)) shown = [current].concat(shown.slice(0, RECENT_RUNS - 1));
    let notes = data.looseCount > 0;
    drawRuns(shown, notes);
    while (row.scrollWidth > row.clientWidth + 1 && (shown.length > 1 || notes)) {
      if (shown.length > 1) shown.splice(shown[shown.length - 1] === current ? shown.length - 2 : shown.length - 1, 1);
      else notes = false;
      drawRuns(shown, notes);
    }
  }

  function drawRuns(shown, notes) {
    const older = data.runs.filter((r) => !shown.includes(r));
    const word = { you: "needs you", live: "working", open: "open", done: "finished" };
    $("flow-runs").innerHTML = shown.map((r) => `
      <button type="button" class="flow-run is-${r.state}${r.id === runId ? " active" : ""}" data-run="${esc(r.id)}" aria-pressed="${r.id === runId}" title="${esc(r.title)}">
        <span class="flow-run-title"><i class="flow-dot is-${r.state}" aria-hidden="true"></i><span>${esc(r.title)}</span></span>
        <span class="flow-run-sub">${esc([word[r.state], plural(r.steps, "step"), ctx.age(r.updatedAt)].filter(Boolean).join(" · "))}${r.new ? ` <b class="flow-new-inline">${r.new} new</b>` : ""}</span>
      </button>`).join("") + (notes ? `
      <button type="button" class="flow-run${runId === "notes" ? " active" : ""}" data-run="notes" aria-pressed="${runId === "notes"}">
        <span class="flow-run-title">Loose notes</span><span class="flow-run-sub">${esc(plural(data.looseCount, "message"))} not tied to a step</span>
      </button>` : "");
    const select = $("flow-older");
    const hiddenNotes = data.looseCount && !notes;
    select.hidden = !older.length && !hiddenNotes;
    select.innerHTML = `<option value="">Older runs (${older.length})</option>${hiddenNotes ? `<option value="notes">Loose notes (${data.looseCount})</option>` : ""}` + older.map((r) =>
      `<option value="${esc(r.id)}">${esc(r.title.slice(0, 70))} · ${esc(ctx.age(r.updatedAt))}</option>`).join("");
  }

  function renderSince() {
    const need = boxes().filter((b) => b.state === "you");
    const elsewhere = data.runs.filter((r) => r.state === "you" && r.id !== runId);
    const fresh = data.runs.reduce((n, r) => n + r.new, 0);
    const text = (b) => b.asks.length ? `${nameOf(replyTo(b, null, "answer"))} asks you something.` : `${b.title} is ready for you.`;
    const parts = need.length
      ? [`<b class="flow-needs">${esc(text(need[0]))}</b><button type="button" class="mini-btn flow-look" data-look="${esc(need[0].key)}">Look at it</button>`,
        need.length > 1 ? `<span>${need.length - 1} more in this run.</span>` : ""]
      : elsewhere.length
        ? [`<b class="flow-needs">${esc(elsewhere[0].title)} needs you.</b><button type="button" class="mini-btn flow-look" data-run="${esc(elsewhere[0].id)}">Open that run</button>`]
        : ["<b>No step here needs you right now.</b>"];
    parts.push(fresh
      ? `<span>${esc(plural(fresh, "new message"))} since ${esc(ctx.time(seen()))}.</span><button type="button" class="mini-btn" data-seen>Mark as seen</button>`
      : `<span>You are up to date.</span>`);
    const html = parts.join("");
    const el = $("flow-since");
    if (el.dataset.html !== html) { el.dataset.html = html; el.innerHTML = html; }
  }

  const finished = (lane) => lane.boxes.every((b) => b.state === "done" || b.state === "moved");

  function shownLanes(run) {
    const extra = run.lanes.length - MAX_LANES;
    if (extra <= 0) return [run.lanes, []];
    const fold = unfolded.has(run.id) ? [] : run.lanes.filter(finished).slice(0, extra);
    return [run.lanes.filter((lane) => !fold.includes(lane)), fold];
  }

  function boxHtml(b, style, before) {
    const filter = ctx.filterAgent();
    const n = b.rounds.filter((r) => r.id).length;
    const live = b.state === "live" && b.rounds.length;
    const label = b.waitingOn.length && b.state !== "you" ? `Waiting on ${b.waitingOn.map(nameOf).join(", ")}` : b.label;
    const from = before.length ? ` After ${before.join(" and ")}.` : "";
    const aria = `${b.title.replace(/[.:;,]+$/, "")}. ${nameOf(faceOf(b))}: ${label}.${n > 1 ? ` Round ${n}.` : ""}${b.new ? ` ${plural(b.new, "new message")}.` : ""}${from}`;
    const cls = [`flow-box is-${b.state}`, b.key === boxKey ? "active" : "", b.rounds.length > 1 ? "is-stacked" : "",
      filter && filter !== nameOf(faceOf(b)) ? "is-dim" : ""].join(" ");
    return `<button type="button" class="${cls}" data-box="${esc(b.key)}" tabindex="${b.key === boxKey ? 0 : -1}" aria-pressed="${b.key === boxKey}" aria-label="${esc(aria)}"${style}>
      <span class="flow-box-head">${icon(b.state)}<b title="${esc(b.title)}">${esc(b.title)}</b></span>
      <span class="flow-box-who">${avatar(faceOf(b))}<span>${esc(nameOf(faceOf(b)))}</span><span class="flow-state is-${b.state}">${esc(label)}${live ? ` <span data-since="${esc(lastStart(b))}"></span>` : ""}</span>${n > 1 ? `<span class="flow-rounds">round ${n}</span>` : ""}</span>
      <span class="flow-box-line">${esc(b.line)}</span>${before.length ? `<span class="flow-after">After ${esc(before.join(", "))}</span>` : ""}
      ${b.new ? `<span class="flow-new">${b.new} new</span>` : ""}
    </button>`;
  }

  function laneTitle(lane) {
    return `<b>${lane.pr ? `PR ${lane.pr}` : "No pull request"}</b>${lane.branch ? `<span class="mono">${esc(lane.branch)}</span>` : ""}`;
  }

  function renderGraph() {
    const view = $("flow-view");
    shownFilter = ctx.filterAgent();
    if (runId === "notes") { places = {}; view.innerHTML = looseHtml(); ctx.wire(view); if (reveal) view.scrollTop = 0; reveal = false; return; }
    const run = data.run;
    if (!run) {
      places = {}; reveal = false;
      view.innerHTML = `<div class="flow-empty"><b>No work in this project yet.</b><p>Handoffs and questions between agents show up here as connected steps.</p></div>`;
      return;
    }
    const focused = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.box : "";
    const top = view.scrollTop, left = view.scrollLeft;
    if (reveal && shownLanes(run)[1].includes(laneOf(boxKey))) unfolded.add(run.id);
    const [lanes, folded] = shownLanes(run);
    width = view.clientWidth || 900;
    const list = width < LIST_BELOW;
    const titles = Object.fromEntries(boxes().map((b) => [b.key, b.title.replace(/[.:;,]+$/, "")]));
    const before = (key) => [...new Set(run.edges.filter((e) => e[1] === key).map((e) => titles[e[0]]))];
    const cols = [...new Set(lanes.flatMap((lane) => lane.boxes.map((b) => b.col)))].sort((a, b) => a - b);
    const w = Math.max(MIN_W, Math.min(MAX_W, Math.floor((width - 2 * PAD - 18 - (cols.length - 1) * COL_GAP) / cols.length)));
    places = {};
    let y = 0;
    const body = lanes.map((lane) => {
      const h = LANE_HEAD + lane.height * BOX_H + (lane.height - 1) * ROW_GAP + LANE_FOOT, laneTop = y;
      y += h + LANE_GAP;
      const cells = lane.boxes.map((b) => {
        const x = PAD + cols.indexOf(b.col) * (w + COL_GAP), by = laneTop + LANE_HEAD + b.row * (BOX_H + ROW_GAP);
        places[b.key] = { x, y: by };
        return boxHtml(b, list ? "" : ` style="left:${x}px;top:${by}px;width:${w}px"`, before(b.key));
      }).join("");
      const style = list ? "" : ` style="top:${laneTop}px;height:${h}px"`;
      return `<section class="flow-lane" aria-label="${esc(lane.pr ? `Pull request ${lane.pr}` : "No pull request")}"><div class="flow-lane-band"${style}><span class="flow-lane-title">${laneTitle(lane)}</span></div>${cells}</section>`;
    }).join("");
    const full = PAD * 2 + cols.length * w + (cols.length - 1) * COL_GAP;
    const fold = folded.length
      ? `<button type="button" class="flow-fold" data-unfold aria-expanded="false">${esc(plural(folded.length, "finished lane"))}: ${esc(folded.map((l) => l.pr ? `PR ${l.pr}` : l.boxes[0].title.slice(0, 40)).join(", "))}<b>Show</b></button>`
      : unfolded.has(run.id) && run.lanes.length > MAX_LANES ? `<button type="button" class="flow-fold" data-refold aria-expanded="true">All ${run.lanes.length} lanes are shown<b>Fold finished ones</b></button>` : "";
    const notes = run.notes.map((id) => data.messages[id]).filter(Boolean);
    const extra = notes.length ? `<details class="flow-extra"><summary>${esc(plural(notes.length, "note"))} about this run, not tied to a step</summary>${notes.map((m) => messageHtml(m)).join("")}</details>` : "";
    view.innerHTML = `${fold}<div class="flow-graph${list ? " is-list" : ""}" role="group" aria-label="${esc(`${run.title}, ${plural(run.steps, "step")}`)}"${list ? "" : ` style="width:${full}px;height:${y - LANE_GAP}px"`}>${list ? "" : `<svg class="flow-lines" aria-hidden="true" width="${full}" height="${y}">${linesHtml(run, w)}</svg>`}${body}</div>${extra}`;
    ctx.wire(view);
    // A run opens at its selected step; after that the view stays where the reader left it.
    view.scrollTop = reveal ? 0 : top; view.scrollLeft = reveal ? 0 : left;
    if (reveal) { const el = boxEl(boxKey); if (el) el.scrollIntoView({ block: "nearest", inline: "nearest" }); }
    reveal = false;
    if (focused) focusBox(focused);
  }

  /** Elbow lines from each box to the ones it leads to. A line that passes a column runs between the rows. */
  function linesHtml(run, w) {
    const states = Object.fromEntries(boxes().map((b) => [b.key, b.state]));
    const rank = { "": 0, "is-done": 1, "is-live": 2, "is-you": 3 };
    return run.edges.filter(([a, b]) => places[a] && places[b]).map(([a, b]) => {
      const x1 = places[a].x + w, y1 = places[a].y + BOX_H / 2, x2 = places[b].x, y2 = places[b].y + BOX_H / 2;
      const out = x1 + COL_GAP / 2, into = x2 - COL_GAP / 2;
      let d;
      if (x2 - x1 > COL_GAP + 1) {
        const channel = places[b].y - 9;
        d = `M${x1} ${y1}H${out}V${channel}H${into}V${y2}H${x2}`;
      } else d = y1 === y2 ? `M${x1} ${y1}H${x2}` : `M${x1} ${y1}H${out}V${y2}H${x2}`;
      const cls = states[b] === "live" ? "is-live" : states[b] === "you" ? "is-you"
        : states[b] !== "wait" && states[b] !== "moved" && states[a] === "done" ? "is-done" : "";
      return [cls, `<path class="${cls}" d="${d}"/>`];
    }).sort((p, q) => rank[p[0]] - rank[q[0]]).map((p) => p[1]).join("");
  }

  function messageHtml(m, opts = {}) {
    const kind = m.kind === "handoff" && m.purpose === "review" ? "review request" : KIND[m.kind] || m.kind;
    const facts = [m.commit && `Commit ${m.commit.slice(0, 10)}`, m.tests && `Tests: ${m.tests}`].filter(Boolean).join(" · ");
    const more = m.body ? `<details class="flow-more"${opts.open ? " open" : ""}><summary>Full message</summary><div class="msg-body is-rich">${ctx.formatBody(m.body)}</div></details>` : "";
    return `<article class="flow-msg${m.isOpenAsk ? " is-open-ask" : ""}" data-msg-id="${esc(m.id)}">
      <div class="flow-msg-head">${avatar(m.letter)}<b>${esc(m.frm)}</b><span>to ${esc((m.to || []).join(", "))}</span><span class="flow-kind">${esc(kind)}</span>
        <button type="button" class="flow-id mono" data-detail="${esc(m.id)}" title="Open the whole thread">${esc(m.id)}</button><time title="${esc(ctx.dateTime(m.when))}">${esc(ctx.time(m.when))}</time></div>
      ${m.subject === opts.title ? "" : `<p>${esc(m.subject)}</p>`}${facts ? `<div class="flow-facts">${esc(facts)}</div>` : ""}${opts.guess ? `<div class="flow-facts">It names no work. Placed here from its text or timing.</div>` : ""}${more}</article>`;
  }

  function looseHtml() {
    const rows = data.looseNotes.map((id) => data.messages[id]).filter(Boolean).reverse();
    const cut = data.looseCount > rows.length ? ` These are the newest ${rows.length}; the full log has the rest.` : "";
    return `<div class="flow-notes"><p>These messages name no work, and nothing in them says which step they belong to.${esc(cut)}</p>${rows.map((m) => messageHtml(m)).join("")}</div>`;
  }

  // ---- details of one box ----
  function renderDetails() {
    const head = $("flow-head"), body = $("flow-body"), form = $("flow-form");
    const b = boxOf(boxKey);
    if (!b) {
      head.innerHTML = `<div class="insp-title">No step selected</div>`;
      body.innerHTML = `<p class="flow-quiet">Pick a step to see its rounds and messages.</p>`;
      form.hidden = true;
      return;
    }
    const lane = laneOf(b.key), scroll = body.dataset.box === b.key ? body.scrollTop : 0;
    const chips = [lane.pr && copyPill(`PR ${lane.pr}`), b.commit && copyPill(b.commit.slice(0, 7), b.commit),
      b.role !== "merge" && lane.branch && copyPill(lane.branch),
      b.claims.length && `<span class="insp-meta-pill" title="${esc(b.claims.join(", "))}">${esc(plural(b.claims.length, "claim"))}</span>`].filter(Boolean).join("");
    head.innerHTML = `<div class="insp-title">${esc(b.title)}</div>
      <div class="flow-box-who">${avatar(faceOf(b))}<span>${esc(nameOf(faceOf(b)))}</span>${icon(b.state)}<span class="flow-state is-${b.state}">${esc(b.label)}</span></div>
      ${chips ? `<div class="insp-chips">${chips}</div>` : ""}`;
    body.dataset.box = b.key;
    body.innerHTML = b.role === "merge" ? mergeHtml(b, lane) : roundsHtml(b);
    body.scrollTop = scroll;
    ctx.wire(head); ctx.wire(body);
    watchReads(body);
    syncForm(b, lane);
  }

  const copyPill = (text, value = text) =>
    `<button type="button" class="insp-meta-pill mono" data-copy-raw="${esc(value)}" data-copy-label="Copied ${esc(text)}" title="Copy">${esc(text)}</button>`;

  function mergeHtml(b, lane) {
    const notes = messagesOf(b.key);
    const who = author(lane);
    const action = b.state === "you"
      ? `<div class="flow-act"><button type="button" class="btn btn-primary" data-approve="${esc(who)}" data-pr="${b.pr}">Approve merge…</button><span>You choose who merges it on the next screen.</span></div>` : "";
    return `<p>${esc(b.why || (b.label === "Merged" ? "This pull request is merged." : `${b.label}.`))}</p>${action}
      ${notes.length ? `<h3>Reports about it</h3>${notes.map((n) => messageHtml(n.m, n)).join("")}` : ""}`;
  }

  /** The box's messages in time order, each with its round and whether its place was inferred. */
  function messagesOf(key) {
    return data.run.messages.filter((x) => x.box === key && data.messages[x.id])
      .map((x) => ({ m: data.messages[x.id], round: x.round, guess: x.guess })).sort((p, q) => ms(p.m.when) - ms(q.m.when));
  }

  function roundsHtml(b) {
    const all = messagesOf(b.key);
    const asks = b.asks.map((id) => data.messages[id]).filter(Boolean);
    const count = b.rounds.length;
    const rows = b.rounds.map((r, i) => {
      const mine = all.filter((x) => x.round === r.id && !b.asks.includes(x.m.id));
      // The message that ended a round can live in another box, such as the fixes a reviewer asked for.
      if (r.result && data.messages[r.result] && !mine.some((x) => x.m.id === r.result)) mine.push({ m: data.messages[r.result], guess: false });
      const main = mine.filter((x) => x.m.kind !== "fyi" || x.m.letter === "R" || x.m.id === r.result);
      const notes = mine.filter((x) => !main.includes(x));
      const key = `${b.key}|${r.id}`;
      const open = roundOpen.has(key) ? roundOpen.get(key) : i === count - 1;
      const time = r.end ? (ms(r.end) > ms(r.start) ? `took ${took(ms(r.start), ms(r.end))}` : "")
        : r.state === "live" ? `<span data-since="${esc(r.start)}" data-before="for "></span>` : "";
      const state = r.state === "moved" && r.movedTo ? `Moved to ${nameOf(r.movedTo)}` : r.label;
      return `<details class="flow-round" data-round="${esc(key)}"${open ? " open" : ""}>
        <summary>${icon(r.state)}<span><b>${count > 1 ? `Round ${i + 1}: ` : ""}${esc(r.title)}</b><small>${esc(ctx.time(r.start))} · ${esc(state)}${time ? ` · ${time}` : ""}${r.from && r.from !== b.who ? ` · from ${esc(nameOf(r.from))}` : ""}</small></span></summary>
        ${main.map((x) => messageHtml(x.m, { guess: x.guess, title: r.title })).join("")}
        ${notes.length ? `<details class="flow-round flow-progress" data-round="${esc(key)}|notes"${roundOpen.get(`${key}|notes`) ? " open" : ""}><summary><span>${esc(plural(notes.length, "progress note"))}</span></summary>${notes.slice().reverse().map((x) => messageHtml(x.m, x)).join("")}</details>` : ""}
        ${mine.length ? "" : `<p class="flow-quiet">No messages in this round yet.</p>`}
      </details>`;
    }).reverse().join("");
    return `${asks.length ? `<h3>Waiting for your answer</h3>${asks.map((m) => messageHtml(m, { open: true })).join("")}` : ""}
      ${count > 1 ? `<h3>${count} rounds, newest first</h3>` : ""}${rows}`;
  }

  /** A message counts as read once it was on screen, as in the full log. */
  function watchReads(root) {
    if (reader) reader.disconnect();
    if (typeof IntersectionObserver === "undefined") return;
    reader = new IntersectionObserver((entries) => {
      if (document.hidden) return;
      entries.forEach((e) => { if (e.isIntersecting) ctx.markRead(e.target.dataset.msgId); });
    }, { root, threshold: 0.6 });
    root.querySelectorAll("[data-msg-id]").forEach((el) => reader.observe(el));
  }

  // ---- replies ----
  /** Who a reply goes to. Never the owner: a question asked outside a handoff sits in the owner's own box. */
  function replyTo(b, lane, kind) {
    const agent = (x) => x && x !== "R" ? x : "";
    const ask = data.messages[b.asks[b.asks.length - 1]];
    const asker = agent(ask && ask.letter);
    if (kind === "answer" && asker) return asker;
    if (b.role === "merge") return author(lane);
    const round = b.rounds.slice().reverse().find((r) => agent(r.from));
    return agent(b.who) || asker || (round ? round.from : "");
  }

  /** Who a step shows: the agent asking, when the question sits in the owner's own box. */
  const faceOf = (b) => b.who === "R" && b.asks.length ? replyTo(b, null, "answer") || b.who : b.who;

  function syncForm(b, lane) {
    const form = $("flow-form"), input = $("flow-input");
    const options = b.asks.length ? ["answer", "ask", "fyi"] : ["ask", "fyi"];
    let kind = kinds.get(b.key);
    if (!options.includes(kind)) kind = options[0];
    const to = replyTo(b, lane, kind);
    form.hidden = !to;
    if (!to) return;
    const words = { answer: "Answer", ask: "Ask", fyi: "Note" };
    $("flow-kinds").innerHTML = options.map((k) =>
      `<button type="button" class="insp-seg-btn${k === kind ? " active" : ""}" data-kind="${k}" aria-pressed="${k === kind}">${words[k]}</button>`).join("");
    const last = b.asks[b.asks.length - 1];
    $("flow-to").textContent = kind === "answer" ? `Answers ${last} and closes it` : kind === "ask" ? `Wakes ${nameOf(to)}` : `${nameOf(to)} reads it later`;
    if (form.dataset.box !== b.key) { form.dataset.box = b.key; input.value = drafts.get(b.key) || ""; ctx.autoSize(input); }
    form.dataset.kind = kind; form.dataset.to = to;
    input.placeholder = kind === "answer" ? `Answer ${nameOf(to)}…` : `${kind === "ask" ? "Ask" : "Tell"} ${nameOf(to)} about this step…`;
    const off = ctx.readonly();
    input.disabled = off; $("flow-send").disabled = off;
  }

  /** The message a reply answers, so that it lands in this box. */
  function rootOf(b) {
    const own = b.role === "merge" ? laneOf(b.key).boxes.find((x) => x.role === "work") || b : b;
    const round = own.rounds.slice().reverse().find((r) => r.id);
    if (round) return round.id;
    const last = messagesOf(own.key).pop() || messagesOf(b.key).pop();
    return last ? last.m.id : (own.rounds[0] && own.rounds[0].result) || "";
  }

  async function send() {
    const form = $("flow-form"), input = $("flow-input"), b = boxOf(form.dataset.box);
    const text = input.value.trim(), kind = form.dataset.kind, to = form.dataset.to;
    if (!b || !text || form.dataset.sending) { input.focus(); return; }
    const ask = kind === "answer" ? b.asks[b.asks.length - 1] : "";
    const root = ask || rootOf(b);
    if (!root) { ctx.toast("There is no message to answer here yet.", true); return; }
    form.dataset.sending = "1";
    try {
      const args = [root, to, kind === "ask" ? "ask" : "fyi", text, ask ? [ask] : []];
      if (kind === "ask" && to === "all") args.push("shared");
      const res = await ctx.reply(...args);
      ctx.toast(res && res.output || (res && res.ok ? "Sent." : "It was not sent."), !(res && res.ok));
      if (res && res.ok) {
        drafts.delete(b.key); kinds.delete(b.key);
        if (form.dataset.box === b.key) { input.value = ""; ctx.autoSize(input); }
        ctx.refresh(); load();
      }
    } catch (err) {
      ctx.toast(`It was not sent: ${err && err.message || err}`, true);
    } finally { delete form.dataset.sending; }
  }

  // ---- moving around ----
  function select(key, opts = {}) {
    if (!boxOf(key)) return;
    boxKey = key; picked = true;
    document.querySelectorAll("#flow-view .flow-box").forEach((el) => {
      const on = el.dataset.box === key;
      el.classList.toggle("active", on); el.setAttribute("aria-pressed", String(on)); el.tabIndex = on ? 0 : -1;
    });
    renderDetails(); tick();
    if (opts.focus) focusBox(key);
    if (opts.show) ctx.showDetails();
  }

  const boxEl = (key) => [...document.querySelectorAll("#flow-view .flow-box")].find((x) => x.dataset.box === key);

  function focusBox(key) {
    const el = boxEl(key);
    if (el) el.focus({ preventScroll: false });
  }

  function choose(id) {
    if (!id || id === runId) return;
    runId = id; boxKey = ""; picked = false;
    load();
  }

  /** The nearest box in an arrow key's direction; in the list, simply the next or previous one. */
  function neighbor(key, arrow) {
    const order = [...document.querySelectorAll("#flow-view .flow-box")].map((el) => el.dataset.box);
    const forward = arrow === "ArrowRight" || arrow === "ArrowDown";
    if (width < LIST_BELOW) return order[order.indexOf(key) + (forward ? 1 : -1)];
    const from = places[key], sideways = arrow === "ArrowRight" || arrow === "ArrowLeft";
    let best = "", score = Infinity;
    for (const k of order) {
      if (k === key || !places[k] || !from) continue;
      const dx = places[k].x - from.x, dy = places[k].y - from.y;
      const ahead = (sideways ? dx : dy) * (forward ? 1 : -1);
      if (ahead <= 0) continue;
      const s = ahead + 3 * Math.abs(sideways ? dy : dx);
      if (s < score) { score = s; best = k; }
    }
    return best;
  }

  /** Running times count up without drawing anything again. */
  function tick() {
    document.querySelectorAll("#work-pane-flow [data-since], #inspector-flow-view [data-since]").forEach((el) => {
      const text = (el.dataset.before || "") + took(ms(el.dataset.since), Date.now());
      if (el.textContent !== text) el.textContent = text;
    });
  }

  function init(context) {
    ctx = context;
    const view = $("flow-view"), form = $("flow-form"), input = $("flow-input");
    if (!view || !form || !input) return;
    $("flow-runs").addEventListener("click", (e) => { const el = e.target.closest("[data-run]"); if (el) choose(el.dataset.run); });
    $("flow-older").addEventListener("change", (e) => choose(e.target.value));
    $("flow-since").addEventListener("click", (e) => {
      const el = e.target.closest("button");
      if (!el) return;
      if (el.dataset.look) {
        if (!places[el.dataset.look]) { unfolded.add(runId); renderGraph(); }
        select(el.dataset.look, { focus: true, show: true });
      } else if (el.dataset.run) choose(el.dataset.run);
      else if ("seen" in el.dataset && data) { ctx.setPref(seenKey(), data.latest); load(); }
    });
    view.addEventListener("click", (e) => {
      const box = e.target.closest(".flow-box");
      if (box) select(box.dataset.box, { show: true });
      else if (e.target.closest("[data-unfold]")) { unfolded.add(runId); renderGraph(); tick(); }
      else if (e.target.closest("[data-refold]")) { unfolded.delete(runId); renderGraph(); tick(); }
    });
    view.addEventListener("keydown", (e) => {
      const box = e.target.closest && e.target.closest(".flow-box");
      if (!box || e.ctrlKey || e.altKey || e.metaKey || !/^Arrow/.test(e.key)) return;
      e.preventDefault();
      const next = neighbor(box.dataset.box, e.key);
      if (next) select(next, { focus: true });
    });
    const details = $("inspector-flow-view");
    [view, details].forEach((root) => root.addEventListener("click", (e) => {
      const el = e.target.closest("[data-detail]");
      if (el) ctx.openDetail(`msg:${el.dataset.detail}`);
    }));
    details.addEventListener("click", (e) => {
      const go = e.target.closest("[data-approve]");
      if (go) ctx.approve(go.dataset.approve, "merge", `PR ${go.dataset.pr}`);
      const kind = e.target.closest("[data-kind]");
      if (kind) { kinds.set(boxKey, kind.dataset.kind); syncForm(boxOf(boxKey), laneOf(boxKey)); input.focus(); }
    });
    // "toggle" does not bubble, so it is caught on the way down.
    details.addEventListener("toggle", (e) => { if (e.target.dataset && e.target.dataset.round) roundOpen.set(e.target.dataset.round, e.target.open); }, true);
    input.addEventListener("input", () => { drafts.set(form.dataset.box, input.value); ctx.autoSize(input); });
    input.addEventListener("keydown", (e) => { if (window.LatchComposer ? window.LatchComposer.shouldSend(e, (window.LatchPrefs ? window.LatchPrefs.get("latchcrew.composerEnter") : localStorage.getItem("latchcrew.composerEnter")) || "newline") : (e.key === "Enter" && e.ctrlKey && !e.isComposing)) { e.preventDefault(); send(); } });
    form.addEventListener("submit", (e) => { e.preventDefault(); send(); });
    if (typeof ResizeObserver !== "undefined") {
      new ResizeObserver(() => { if (visible && data && Math.abs((view.clientWidth || 0) - width) > 1) { renderRuns(); renderGraph(); tick(); } }).observe(view);
    }
  }

  window.LatchFlow = {
    init,
    /** Called on every refresh of the app. Asks for the graph only when the tab is open and something changed. */
    update(next, force) {
      if (!ctx || !next) return;
      const project = snap && next.activeProject && snap.activeProject && snap.activeProject.id !== next.activeProject.id;
      snap = next;
      if (project) { runId = ""; boxKey = ""; picked = false; lastKey = ""; }
      if (!visible) return;
      const key = changeKey(next);
      if (force || key !== lastKey || (data && data.checking) || Date.now() - lastLoad > RECHECK_MS) { lastKey = key; load(); }
      else tick();
    },
    setVisible(on) {
      if (!ctx || visible === on) return;
      visible = on;
      if (!on) return;
      lastSig = "";
      if (data) render();
      if (snap) { lastKey = changeKey(snap); load(); }
    },
    /** Open the run and step a message belongs to. */
    open(id) { runId = id; wantMessage = id; if (visible) load(); },
    /** The crew list dims every step but the chosen agent's. */
    filterChanged() { if (visible && data && ctx.filterAgent() !== shownFilter) { renderGraph(); tick(); } },
  };
})();
