/* LatchCrew Setup helper drawer. The user picks ONE installed agent program; it answers look-only.
 * Bridge calls: assistant_choices() / ask_assistant(key, question, screen) / assistant_status()
 *               cancel_assistant() / reset_assistant() / install_tool(key) / sign_in_tool(key)
 * Fixes run only when the user presses a button here or in setup; nothing runs from the answer by itself.
 */
(() => {
  // Look-and-feel preferences persist in the bus folder via prefs.js (WebView2 forgets localStorage).
  const savePref = (k, v) => { if (window.LatchPrefs) window.LatchPrefs.set(k, v); else localStorage.setItem(k, v); };
  const $ = (id) => document.getElementById(id);
  const api = () => (window.pywebview && window.pywebview.api) || null;
  const STORE = "latchcrew.setupHelper";
  const turns = [];          // {question, answer, actions, error}
  let pollTimer = null;
  let choices = [];
  let shown = 0;             // start time of the last answer already in the log

  function esc(str) {
    return String(str ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  // Plain text with ``` code blocks (each gets a Copy button) and `inline code`. Everything is escaped first.
  function renderAnswer(text) {
    const parts = String(text || "").split(/```[^\n]*\n?/);
    return parts.map((part, i) => {
      if (i % 2) {
        const code = part.replace(/\n$/, "");
        return `<div class="assist-code"><pre>${esc(code)}</pre><button type="button" class="btn btn-ghost btn-xs assist-copy" data-copy="${esc(code)}">Copy</button></div>`;
      }
      return `<div class="assist-text">${esc(part).replace(/`([^`\n]+)`/g, "<code>$1</code>").replace(/\n/g, "<br>")}</div>`;
    }).join("");
  }

  function screenSnapshot() {
    // What the setup window shows now, read from the page so setup.js needs no changes.
    const text = (sel) => Array.from(document.querySelectorAll(sel)).map((el) => (el.innerText || "").trim()).filter(Boolean).join("\n").slice(0, 2500);
    const step = document.querySelector(".step-pill.active .step-label");
    return {
      "Current step": step ? step.innerText : "",
      "Programs on this PC": text("#tools-list"),
      "Preflight checklist": text("#preflight-list"),
      "Bus folder": text("#bus-dir-input") || ($("bus-dir-input") ? $("bus-dir-input").value : ""),
      "Bus folder status": text("#detect-banner"),
      "GitHub access": text("#gh-access-banner") + "\n" + text("#gh-repo-result"),
      "Validation": text("#validation-box"),
      "Agent card errors": text("#agents-editor-list .field-error-text"),
      "Last notice": ($("toast") && !$("toast").hidden) ? $("toast").innerText : "",
    };
  }

  function renderLog(current) {
    const log = $("assist-log");
    const all = current ? turns.concat([current]) : turns;
    if (!all.length) {
      log.innerHTML = `<div class="assist-empty">Ask about any step: what it does, why an install failed, or whether your settings look right.</div>`;
      return;
    }
    log.innerHTML = all.map((t) => {
      let body = "";
      if (t.running) body = `<div class="assist-wait">Thinking… ${t.elapsed ? t.elapsed + "s" : ""}</div>`;
      else if (t.error) body = `<div class="assist-error">${esc(t.error)}</div>` + (t.answer ? `<details class="assist-shared"><summary>Program output</summary><pre class="assist-raw">${esc(t.answer)}</pre></details>` : "");
      else body = renderAnswer(t.answer);
      const actions = (t.actions || []).map((a) => `<button type="button" class="btn btn-primary btn-xs assist-action" data-kind="${esc(a.kind)}" data-key="${esc(a.key)}">${esc(a.label)}</button>`).join("");
      return `<div class="assist-turn"><div class="assist-q">${esc(t.question)}</div><div class="assist-a">${body}${actions ? `<div class="assist-actions">${actions}</div>` : ""}</div></div>`;
    }).join("");
    log.scrollTop = log.scrollHeight;
  }

  function setRunning(running) {
    $("btn-assist-ask").disabled = running;
    $("assist-agent").disabled = running;
    $("btn-assist-new").disabled = running;
    $("btn-assist-stop").hidden = !running;
  }

  async function loadChoices() {
    if (!api() || !api().assistant_choices) return;
    const res = await api().assistant_choices();
    choices = (res && res.choices) || [];
    const select = $("assist-agent");
    const saved = localStorage.getItem(STORE) || "";
    const current = select.value || saved;
    select.innerHTML = choices.map((c) => `<option value="${esc(c.key)}" ${c.ready ? "" : "disabled"}>${esc(c.label)}${c.experimental ? " (experimental)" : ""}${c.ready ? "" : " (not installed)"}</option>`).join("");
    const ready = choices.filter((c) => c.ready);
    const pick = ready.find((c) => c.key === current) || ready[0];
    if (pick) select.value = pick.key;
    updateNote();
  }

  function updateNote() {
    const c = choices.find((x) => x.key === $("assist-agent").value);
    const ready = choices.some((x) => x.ready);
    $("assist-agent-note").textContent = !ready
      ? "Install and sign in to one agent program in Programs on This PC first; then it can help with the rest."
      : (c && c.experimental ? "Experimental program: its look-only mode is less tested." : "Only this one program answers. Switching starts a new conversation.");
    $("btn-assist-ask").disabled = !ready;
  }

  async function poll() {
    clearTimeout(pollTimer);
    const s = await api().assistant_status();
    const question = s.question || "";
    if (s.phase === "running") {
      setRunning(true);
      renderLog({ question, running: true, elapsed: s.elapsed });
      pollTimer = setTimeout(poll, 1500);
      return;
    }
    setRunning(false);
    if (s.phase === "idle" || s.started === shown) { renderLog(); return; }
    shown = s.started;
    const actions = (s.actions || []).slice();
    if (s.signInKey && !actions.some((a) => a.kind === "sign-in")) {
      const c = choices.find((x) => x.key === s.signInKey);
      actions.push({ kind: "sign-in", key: s.signInKey, label: `Sign in to ${c ? c.label : s.signInKey}` });
    }
    turns.push({ question, answer: s.answer, error: s.phase === "done" ? "" : s.error, actions });
    renderLog();
  }

  async function ask() {
    const q = $("assist-question").value.trim();
    const key = $("assist-agent").value;
    if (!q || !key || !api()) return;
    const res = await api().ask_assistant(key, q, screenSnapshot());
    if (!res || !res.ok) { turns.push({ question: q, error: (res && res.message) || "Could not ask." }); renderLog(); return; }
    $("assist-question").value = "";
    poll();
  }

  async function runAction(kind, key) {
    const check = $("btn-check-tools");
    if (kind === "check") { if (check) check.click(); await loadChoices(); return; }
    const out = kind === "install" ? await api().install_tool(key) : await api().sign_in_tool(key);
    turns.push({ question: kind === "install" ? `Install ${key}` : `Sign in to ${key}`, answer: (out && out.message) || "", error: out && !out.ok ? out.message : "" });
    renderLog();
    if (check) check.click();
  }

  function open() {
    $("assist-drawer").hidden = false;
    document.body.classList.add("assist-open");
    loadChoices().then(() => api() && api().assistant_status && poll());
    $("assist-question").focus();
  }

  function close() {
    $("assist-drawer").hidden = true;
    document.body.classList.remove("assist-open");
  }

  function boot() {
    if (!$("assist-drawer")) return;
    const left = document.querySelector(".setup-footer .footer-left");
    if (left && !$("btn-assist-open")) {
      const btn = document.createElement("button");
      btn.type = "button"; btn.className = "btn btn-ghost"; btn.id = "btn-assist-open";
      btn.textContent = "✦ Ask an agent for help";
      btn.title = "Let one installed agent explain steps and diagnose problems. It only looks; you press any fix.";
      btn.addEventListener("click", () => ($("assist-drawer").hidden ? open() : close()));
      left.appendChild(btn);
    }
    $("btn-assist-close").addEventListener("click", close);
    $("btn-assist-ask").addEventListener("click", ask);
    $("btn-assist-stop").addEventListener("click", async () => { await api().cancel_assistant(); poll(); });
    $("btn-assist-new").addEventListener("click", async () => {
      const res = await api().reset_assistant();
      if (res && res.ok) { turns.length = 0; renderLog(); }
    });
    $("assist-agent").addEventListener("change", async () => {
      savePref(STORE, $("assist-agent").value);
      if (api()) await api().reset_assistant();
      turns.length = 0; renderLog(); updateNote();
    });
    $("assist-question").addEventListener("keydown", (e) => {
      if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); ask(); }
    });
    $("assist-log").addEventListener("click", (e) => {
      const copy = e.target.closest(".assist-copy");
      if (copy) {
        navigator.clipboard && navigator.clipboard.writeText(copy.dataset.copy);
        copy.textContent = "Copied"; setTimeout(() => { copy.textContent = "Copy"; }, 1500);
        return;
      }
      const action = e.target.closest(".assist-action");
      if (action && api()) runAction(action.dataset.kind, action.dataset.key);
    });
    renderLog();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot); else boot();
})();
