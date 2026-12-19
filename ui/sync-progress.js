/* Compact sync feedback shared by Work, Conversation and keyboard commands. */
(function () {
  "use strict";
  let panel, heading, meter, current, details, results, last = "";
  function mount() {
    const host = document.getElementById("work-col");
    if (!host) return false;
    panel = document.createElement("section");
    panel.className = "sync-progress-panel";
    panel.setAttribute("aria-label", "Repository sync");
    heading = document.createElement("div");
    heading.setAttribute("role", "status");
    heading.setAttribute("aria-live", "polite");
    meter = document.createElement("progress");
    meter.setAttribute("aria-label", "Repositories checked");
    current = document.createElement("div");
    current.className = "sync-current";
    details = document.createElement("details");
    const summary = document.createElement("summary");
    summary.textContent = "Repository results";
    results = document.createElement("ul");
    details.append(summary, results);
    panel.append(heading, meter, current, details);
    host.prepend(panel);
    return true;
  }
  function render(snapshot) {
    const data = snapshot && snapshot.sync;
    if (!data || !data.phase) return;
    if (!panel && !mount()) return;
    const signature = JSON.stringify(data);
    if (signature === last) return;
    last = signature;
    const running = data.phase === "running";
    const completed = Number(data.completed) || 0;
    const total = Number(data.total) || 0;
    heading.textContent = running
      ? `Syncing repositories${total ? ` · ${completed} of ${total} checked` : " · discovering checkouts…"}`
      : data.summary || (data.phase === "failed" ? "Sync failed" : "Sync complete");
    meter.hidden = !running;
    if (total) { meter.max = total; meter.value = completed; }
    else { meter.removeAttribute("value"); }
    current.textContent = data.error || (running ? data.current || "Finding repositories" : "");
    panel.dataset.phase = data.phase;
    results.replaceChildren();
    for (const row of data.rows || []) {
      const li = document.createElement("li");
      li.textContent = `${row.status}: ${row.repo} [${row.branch}] ${row.result}`;
      results.append(li);
    }
    details.hidden = !(data.rows || []).length;
  }
  window.LatchSync = { render };
})();
