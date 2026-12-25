/* Project picker: choose the repository the agents work in (recent list, open folder) and switch to it. */
(() => {
  const $ = (id) => document.getElementById(id);
  const api = () => window.pywebview && window.pywebview.api;
  const st = { data: null, selected: "", filter: "", welcomed: false, busy: false, notice: null };

  function esc(s) {
    return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }
  function toast(msg, isError = false) {
    const el = $("toast");
    if (!el || !msg) return;
    el.textContent = msg;
    el.className = "toast" + (isError ? " error" : "");
    el.hidden = false;
    clearTimeout(st.toastTimer);
    st.toastTimer = setTimeout(() => { el.hidden = true; }, 5200);
  }
  function monogramHue(name) {
    let h = 0;
    for (const c of String(name)) h = (h * 31 + c.charCodeAt(0)) % 360;
    return h;
  }
  function initials(name) {
    const parts = String(name).split(/[-_. ]+/).filter(Boolean);
    const first = (parts[0] || "?")[0];
    const last = parts.length > 1 ? parts[parts.length - 1][0] : "";
    return (first + last).toUpperCase();
  }
  function project(id) { return (st.data?.projects || []).find((p) => p.id === id); }
  function activeProject() { return project(st.data?.active); }

  async function load(force = false) {
    if (!api() || !api().list_projects) return;
    const res = await api().list_projects();
    if (!res || !res.ok) { toast(res?.output || "Could not read the project list.", true); return; }
    st.data = res;
    window.__LC_PROJECTS__ = res;
    try { window.dispatchEvent(new CustomEvent("latchcrew:projects", { detail: res })); } catch (_) {}
    if (st.selected && !project(st.selected)) st.selected = "";
    renderChip();
    if (!$("project-modal").hidden && (force || !$("project-detail").contains(document.activeElement))) render();   // never under the cursor of an edit
    if (!st.welcomed && !res.active && !res.readonly) { st.welcomed = true; open(true); }
  }

  function renderChip() {
    const p = activeProject();
    $("project-chip-name").textContent = p ? p.name : "None";
    $("project-chip").title = p ? `${p.path}${p.remote ? " · " + p.remote : ""} (Ctrl+O to change)` : "Choose the repository the agents work in (Ctrl+O)";
  }

  function open(welcome = false) {
    const modal = $("project-modal");
    modal.classList.toggle("welcome", !!welcome);
    $("project-modal-title").textContent = welcome ? "Welcome to LatchCrew" : "Projects";
    modal.hidden = false;
    render();
    setTimeout(() => $("project-filter").focus(), 30);
  }

  function rowHtml(p) {
    const hue = monogramHue(p.name);
    const branch = p.layout === "shared" ? "shared folder" : (p.baseBranch || "");
    const badges = [p.active ? '<span class="project-badge active"><span class="project-dot"></span>Active</span>' : "",
                    p.pinned ? '<span class="project-badge">Pinned</span>' : "",
                    !p.found ? '<span class="project-badge missing">Missing</span>' : ""].join("");
    return `<div class="project-row${p.id === st.selected ? " selected" : ""}${p.found ? "" : " missing"}" data-id="${esc(p.id)}" tabindex="0" role="button">
      <span class="project-mono" style="--mono-hue:${hue}">${esc(initials(p.name))}</span>
      <span class="project-text">
        <span class="project-line1"><span class="project-name">${esc(p.name)}</span><span class="project-branch">${esc(branch)}</span>${badges}</span>
        <span class="project-line2">${esc(p.path)}${p.remote ? " · " + esc(p.remote) : ""}</span>
      </span>
      <span class="project-row-actions">
        ${p.found ? "" : `<button type="button" class="mini-btn" data-act="locate" title="Open the folder where it lives now">Locate…</button>`}
        <button type="button" class="mini-btn" data-act="pin" title="${p.pinned ? "Unpin" : "Pin to the top"}">${p.pinned ? "Unpin" : "Pin"}</button>
        <button type="button" class="mini-btn" data-act="forget" title="Remove from the list (files stay)">Remove</button>
      </span>
    </div>`;
  }

  function render() {
    const list = $("project-list");
    const q = st.filter.trim().toLowerCase();
    const items = (st.data?.projects || []).filter((p) => !q || `${p.name} ${p.path} ${p.remote}`.toLowerCase().includes(q));
    list.innerHTML = items.length ? items.map(rowHtml).join("")
      : `<div class="project-empty">${q ? "No recent project matches." : "No recent projects yet. Open a folder to start."}</div>`;
    list.querySelectorAll(".project-row").forEach((row) => {
      row.addEventListener("click", (e) => {
        const act = e.target.closest("[data-act]")?.dataset.act;
        if (act) { e.stopPropagation(); rowAction(row.dataset.id, act); return; }
        st.selected = row.dataset.id; render();
      });
      row.addEventListener("keydown", (e) => { if (e.key === "Enter") { st.selected = row.dataset.id; render(); } });
    });
    renderDetail();
  }

  function renderDetail() {
    const box = $("project-detail");
    const p = project(st.selected);
    if (!p) { box.hidden = true; box.innerHTML = ""; return; }
    const agents = (st.data.agents || []).filter((a) => a.enabled);
    const allowed = p.allowedBranches || [];
    const plan = p.plan || {};
    const ro = st.data.readonly ? "disabled" : "";
    const rows = agents.map((a) => {
      const step = plan[a.letter] || {};
      const current = (p.branches || {})[a.letter] || "";
      const options = (allowed.includes(current) ? "" : `<option value="" selected disabled>Choose branch</option>`) +
        allowed.map((b) => `<option value="${esc(b)}" ${b === current ? "selected" : ""}>${esc(b)}</option>`).join("");
      const branchCell = p.layout === "worktrees"
        ? `<select class="select-compact project-branch-select" data-letter="${esc(a.letter)}" ${ro}>${options}</select>` : "<span class=\"project-muted\">main checkout</span>";
      return `<tr><td>${esc(a.name)}</td><td>${branchCell}</td><td class="project-path">${esc(step.cwd || "")}</td><td class="project-muted">${esc(step.note || "")}</td></tr>`;
    }).join("");
    box.innerHTML = `
      <div class="project-detail-head"><strong>${esc(p.name)}</strong>${p.active ? ' <span class="project-badge active"><span class="project-dot"></span>Active</span>' : ""}</div>
      <label class="project-field">Agents work in
        <select id="project-layout" class="select-compact" ${ro}>
          <option value="worktrees" ${p.layout === "worktrees" ? "selected" : ""}>Their own worktree each (recommended)</option>
          <option value="shared" ${p.layout === "shared" ? "selected" : ""}>One shared folder</option>
        </select>
      </label>
      <label class="project-field">Allowed branches (agents use only these; comma-separated)
        <input id="project-allowed" class="form-control mono-input" value="${esc(allowed.join(", "))}" ${ro} />
      </label>
      <table class="project-plan"><thead><tr><th>Agent</th><th>Branch</th><th>Folder</th><th></th></tr></thead><tbody>${rows}</tbody></table>
      <div class="project-switch-row">
        <span class="project-muted" id="project-switch-note">${st.notice && st.notice.id === p.id
          ? `${esc(st.notice.text)} <button type="button" class="mini-btn" id="btn-project-retry">Retry</button>`
          : "Switching is refused while any agent is working."}</span>
        <button type="button" class="btn btn-success" id="btn-project-switch" ${ro || !p.found ? "disabled" : ""}>${p.active ? "Re-apply" : "Switch agents to " + esc(p.name)}</button>
      </div>`;
    box.hidden = false;
    $("project-layout").addEventListener("change", (e) => save(p.id, { layout: e.target.value }));
    $("project-allowed").addEventListener("change", (e) => {
      const list = [...new Set(e.target.value.split(",").map((b) => b.trim()).filter(Boolean))];
      const branches = Object.fromEntries(Object.entries(p.branches || {}).filter(([, b]) => list.includes(b)));
      save(p.id, { allowedBranches: list, branches });
    });
    box.querySelectorAll(".project-branch-select").forEach((sel) => sel.addEventListener("change", () =>
      save(p.id, { branches: { ...(p.branches || {}), [sel.dataset.letter]: sel.value } })));
    $("btn-project-switch").addEventListener("click", () => switchTo(p.id));
    $("btn-project-retry")?.addEventListener("click", () => switchTo(p.id));
  }

  async function save(id, changes) {
    const res = await api().update_project(id, changes);
    if (!res.ok) toast(res.output, true);
    await load(true);   // the edit control may still have focus; redraw anyway
  }

  async function rowAction(id, act) {
    const p = project(id);
    if (!p) return;
    if (act === "pin") await save(id, { pinned: !p.pinned });
    else if (act === "forget") { const r = await api().forget_project(id); toast(r.output, !r.ok); if (r.ok && st.selected === id) st.selected = ""; await load(); }
    else if (act === "locate") {   // same entry, new place: settings and scoped messages stay with it
      const r = await api().locate_project(id);
      if (r.cancelled) return;
      toast(r.output, !r.ok);
      await load();
    }
  }

  async function openFolder() {
    if (!api() || !api().pick_project_folder) return "";
    const res = await api().pick_project_folder();
    if (res.cancelled) return "";
    toast(res.output, !res.ok);
    if (res.ok) st.selected = res.project.id;
    await load();
    return res.ok ? res.project.id : "";
  }

  /** Every switch goes through here. The dashboard first asks for a line on where the current project was left. */
  async function switchTo(id) {
    if (st.busy) return { ok: false };
    const from = activeProject(), to = project(id);
    if (from && to && from.id !== id && window.LatchOverview && !(await window.LatchOverview.leaving(from, to))) return { ok: false, cancelled: true };
    st.busy = true;
    let res = { ok: false };
    const btn = $("btn-project-switch");
    if (btn) { btn.disabled = true; btn.textContent = "Switching…"; }
    const retry = $("btn-project-retry");
    if (retry) retry.disabled = true;
    try {
      res = await api().switch_project(id);
      st.notice = res.retry ? { id, text: res.output } : null;   // kept in state, so a redraw doesn't drop Retry
      if (res.ok) {
        toast(res.output);
        $("project-modal").hidden = true;
      } else if (!res.retry || $("project-modal").hidden) toast(res.output, true);
    } finally {
      st.busy = false;
      await load(true);   // Retry holds focus inside the detail pane, which would skip the redraw
    }
    return res;
  }

  window.LatchProjects = { switchTo, open: () => open(false) };

  function wire() {
    $("project-chip").addEventListener("click", () => open(false));
    $("btn-project-open").addEventListener("click", openFolder);
    $("project-filter").addEventListener("input", (e) => { st.filter = e.target.value; render(); });
    document.addEventListener("keydown", (e) => {
      if (e.ctrlKey && !e.shiftKey && e.key.toLowerCase() === "o") { e.preventDefault(); open(false); }
    });
    load();
    setInterval(() => { if (document.visibilityState === "visible") load(); }, 15000);
  }

  if (window.pywebview && window.pywebview.api) wire();
  else window.addEventListener("pywebviewready", wire);
})();
