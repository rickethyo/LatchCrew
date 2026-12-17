/* LatchCrew v8 Setup & Onboarding UI Controller
 * Communicates with SetupBridge via pywebview.api:
 *   get_initial_state()
 *   pick_folder(initial_dir)
 *   inspect_bus_dir(bus_dir)
 *   validate_config(bus_dir, data)
 *   save_config(bus_dir, data, replace)
 *   finish_setup(launch_console)
 *   get_update_status() / check_updates() / download_update() / install_update(confirmed)
 */
(() => {
  const AGENT_META = {
    A: {
      defaultName: "Claude",
      role: "Claude Code",
      icon: "◆",
      color: "#F59E0B",
      preset: {
        name: "Claude",
        enabled: true,
        cwd: "",
        branch: "",
        cmd: ["claude", "-p", "{prompt}", "--output-format", "stream-json", "--verbose"],
        max_runs_per_hour: 12,
        timeout_minutes: 30,
      },
    },
    S: {
      defaultName: "Codex",
      role: "Codex",
      icon: "▲",
      color: "#38BDF8",
      preset: {
        name: "Codex",
        enabled: true,
        cwd: "",
        branch: "",
        cmd: ["codex", "exec", "{prompt}"],
        max_runs_per_hour: 12,
        timeout_minutes: 30,
      },
    },
    G: {
      defaultName: "Gemini",
      role: "Antigravity",
      icon: "●",
      color: "#A855F7",
      preset: {
        name: "Gemini",
        enabled: true,
        cwd: "",
        branch: "",
        cmd: ["agy", "-p", "{prompt}", "--output-format", "stream-json"],
        max_runs_per_hour: 12,
        timeout_minutes: 30,
      },
    },
  };
  const AGENT_ORDER = ["A", "S", "G"];
  const NAME_RE = /^[A-Za-z][A-Za-z0-9_-]{1,19}$/;
  const RESERVED_NAMES = new Set(["all", "none", "last", "dispatcher"]);
  const NAME_RULE = "one word of 2 to 20 letters, digits, - or _, starting with a letter";

  const DEFAULT_BASE = {
    poll_seconds: 15,
    debounce_seconds: 45,
    live_minutes: 5,
    align_minutes: 10,
    retry_seconds: 600,
    approval_hours: 24,
    owner: "",
    agents: {},
  };

  const state = {
    step: 1,
    busDir: "",
    busExists: false,
    hasExistingConfig: false,
    existingConfig: null,
    names: { A: "Claude", S: "Codex", G: "Gemini", R: "" },
    namesLocked: false,
    mode: "fresh", // "fresh" | "reuse" | "replace"
    config: clone(DEFAULT_BASE),
    inspectErrors: [],
    inspectWarnings: [],
    validation: null,
    saved: false,
    saveReceipt: null,
    toastTimer: null,
  };

  const $ = (id) => document.getElementById(id);
  const api = () => (window.pywebview && window.pywebview.api) || null;

  function clone(obj) {
    return JSON.parse(JSON.stringify(obj));
  }

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function showToast(msg, isError = false) {
    const t = $("toast");
    if (!msg) return;
    t.textContent = msg;
    t.className = "toast" + (isError ? " error" : "");
    t.hidden = false;
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => { t.hidden = true; }, 4500);
  }

  const VALID_THEMES = new Set(["mardi_gras", "christmas", "obsidian", "light", "xp"]);
  const THEME_LABELS = {
    mardi_gras: "TurnHub Mardi Gras",
    christmas: "TurnHub Christmas",
    obsidian: "TurnHub Graphite Dark",
    light: "Mica Light",
    xp: "Windows XP Luna",
  };

  function applyTheme(theme, notify) {
    const valid = VALID_THEMES.has(theme) ? theme : "mardi_gras";
    document.documentElement.dataset.theme = valid;
    const sel = $("theme-select");
    if (sel && sel.value !== valid) sel.value = valid;
    try { localStorage.setItem("latchcrew.theme", valid); } catch (_) {}
    if (window.TurnHubAmbient && typeof window.TurnHubAmbient.setTheme === "function") {
      window.TurnHubAmbient.setTheme(valid);
    }
    if (notify) {
      const label = THEME_LABELS[valid] || valid;
      showToast(`Theme: ${label}`, false);
    }
  }

  function initTheme() {
    let saved = "mardi_gras";
    if (window.__STATIC_THEME__) {
      saved = window.__STATIC_THEME__;
    } else {
      try { saved = localStorage.getItem("latchcrew.theme") || localStorage.getItem("agentbus.theme") || "mardi_gras"; } catch (_) {}
    }
    applyTheme(saved, false);
  }

  function applyInitialNames(payload) {
    state.namesLocked = Boolean(payload && payload.namesLocked);
    const inc = (payload && payload.names && typeof payload.names === "object") ? payload.names : {};
    const rawR = typeof inc.R === "string" ? inc.R.trim() : "";
    const hasCustomOrExistingOwner = Boolean(
      rawR && (state.namesLocked || state.hasExistingConfig || rawR !== "Owner")
    );
    state.names = {
      A: (typeof inc.A === "string" && inc.A.trim()) || AGENT_META.A.defaultName,
      S: (typeof inc.S === "string" && inc.S.trim()) || AGENT_META.S.defaultName,
      G: (typeof inc.G === "string" && inc.G.trim()) || AGENT_META.G.defaultName,
      R: hasCustomOrExistingOwner ? rawR : (state.namesLocked ? (rawR || "Owner") : ""),
    };
  }

  function agentDisplayName(letter) {
    const cfg = state.config.agents && state.config.agents[letter];
    const fromCfg = cfg && typeof cfg.name === "string" && cfg.name.trim();
    return fromCfg || (state.names && state.names[letter]) || AGENT_META[letter].defaultName;
  }

  function mergeConfig(base, incoming) {
    const out = clone(base || DEFAULT_BASE);
    if (incoming && typeof incoming === "object") {
      for (const k of ["poll_seconds", "debounce_seconds", "live_minutes", "align_minutes", "retry_seconds", "approval_hours"]) {
        if (incoming[k] !== undefined && incoming[k] !== null) out[k] = Number(incoming[k]);
      }
      if (typeof incoming.owner === "string" && incoming.owner.trim()) {
        out.owner = incoming.owner.trim();
      } else {
        out.owner = state.names.R || "";
      }
      out.agents = {};
      const incAgents = incoming.agents || {};
      for (const letter of AGENT_ORDER) {
        const srcA = incAgents[letter];
        if (!srcA || typeof srcA !== "object") continue;
        const preset = AGENT_META[letter].preset;
        out.agents[letter] = {
          name: (typeof srcA.name === "string" && srcA.name.trim()) || state.names[letter] || AGENT_META[letter].defaultName,
          enabled: srcA.enabled !== false,
          cwd: String(srcA.cwd || ""),
          branch: String(srcA.branch || ""),
          cmd: Array.isArray(srcA.cmd) ? srcA.cmd.map(String) : preset.cmd.slice(),
          max_runs_per_hour: Number(srcA.max_runs_per_hour ?? preset.max_runs_per_hour),
          timeout_minutes: Number(srcA.timeout_minutes ?? preset.timeout_minutes),
        };
      }
    } else {
      out.owner = state.names.R || "";
    }
    return out;
  }

  function configuredLetters() {
    return AGENT_ORDER.filter((l) => Boolean(state.config.agents && state.config.agents[l]));
  }

  function validatePartyNames(data) {
    if (state.namesLocked) return [];
    const errors = [];
    const seen = new Map();
    const agents = (data && data.agents) || {};

    const owner = String((data && data.owner) || "").trim();
    if (!owner || !NAME_RE.test(owner) || RESERVED_NAMES.has(owner.toLowerCase())) {
      errors.push(`your name must be ${NAME_RULE}`);
    } else {
      seen.set(owner.toLowerCase(), "your name");
    }

    for (const letter of AGENT_ORDER) {
      const cfg = agents[letter];
      const who = `agent ${letter}'s name`;
      const raw = cfg ? String(cfg.name || "").trim() : (state.names[letter] || AGENT_META[letter].defaultName);
      if (cfg && (!raw || !NAME_RE.test(raw) || RESERVED_NAMES.has(raw.toLowerCase()))) {
        errors.push(`${who} must be ${NAME_RULE}`);
      } else if (raw) {
        const low = raw.toLowerCase();
        if (seen.has(low)) {
          errors.push(`${who} is the same as ${seen.get(low)}`);
        } else {
          seen.set(low, who);
        }
      }
    }
    return errors;
  }

  function normalizeErrors(errors) {
    if (!Array.isArray(errors)) return [];
    return errors.map((e) => {
      if (typeof e === "string") {
        const low = e.toLowerCase();
        if (low.startsWith("your name") || low.startsWith("names can't change")) {
          return { field: "owner", letter: "R", message: e };
        }
        const nm = e.match(/^agent\s+([ASG])'s\s+name\b/i);
        if (nm) {
          const letter = nm[1].toUpperCase();
          return { field: `agents.${letter}.name`, letter, message: e };
        }
        const m = e.match(/^([ASG]):\s*(.*)$/);
        const letter = m ? m[1] : "";
        let field = "";
        if (letter) {
          const msgLow = m[2].toLowerCase();
          if (msgLow.includes("folder") || msgLow.includes("cwd")) field = `agents.${letter}.cwd`;
          else if (msgLow.includes("branch")) field = `agents.${letter}.branch`;
          else if (msgLow.includes("command") || msgLow.includes("executable") || msgLow.includes("prompt")) field = `agents.${letter}.cmd`;
          else field = `agents.${letter}`;
        } else if (low.includes("bus core") || low.includes("folder")) {
          field = "busDir";
        }
        return { field, letter, message: e };
      }
      return {
        field: String(e.field || ""),
        letter: String(e.letter || ""),
        message: String(e.message || JSON.stringify(e)),
      };
    });
  }

  function localFallbackValidate(busDir, data) {
    const errors = [];
    const warnings = [];
    if (!busDir || !busDir.trim()) {
      errors.push("Selected folder path is required.");
    }
    errors.push(...validatePartyNames(data));
    const agents = (data && data.agents) || {};
    const letters = Object.keys(agents);
    if (!letters.length) {
      errors.push("Configure at least one agent.");
    }
    let enabled = 0;
    for (const letter of letters) {
      const a = agents[letter];
      if (!a) continue;
      if (a.enabled !== false) enabled += 1;
      if (!a.cwd || !a.cwd.trim()) errors.push(`${letter}: choose an existing absolute working folder`);
      if (!Array.isArray(a.cmd) || !a.cmd.length) errors.push(`${letter}: command must be a nonempty argv array`);
      else if (!a.cmd.some((t) => t.includes("{prompt}"))) errors.push(`${letter}: command must contain {prompt}`);
    }
    if (letters.length && !enabled) errors.push("Enable at least one agent.");
    return { ok: errors.length === 0, errors, warnings };
  }

  // ---- Renderers ----
  function renderStep1() {
    $("bus-dir-input").value = state.busDir;
    const chip = $("bus-status-chip");
    const banner = $("detect-banner");
    const choices = $("mode-choices");

    if (!state.busDir.trim()) {
      chip.textContent = "Not selected";
      banner.className = "detect-banner warn";
      banner.innerHTML = "Choose a folder for your LatchCrew runtime to continue.";
      choices.hidden = true;
      return;
    }

    if (state.inspectErrors.length) {
      chip.textContent = "Config error";
      banner.className = "detect-banner err";
      banner.innerHTML = `
        <strong>Existing configuration could not be read (preserved untouched):</strong>
        <div style="margin-top:6px">${state.inspectErrors.map((e) => `• ${esc(e)}`).join("<br/>")}</div>
        ${state.inspectWarnings.length ? `<div style="margin-top:6px;opacity:0.9">${state.inspectWarnings.map((w) => `• ${esc(w)}`).join("<br/>")}</div>` : ""}
      `;
      choices.hidden = true;
      return;
    }

    if (state.hasExistingConfig) {
      chip.textContent = "Existing agents.json found";
      banner.className = "detect-banner warn";
      banner.innerHTML = `<strong>Existing configuration detected</strong> in <code>${esc(state.busDir)}</code>. Choose whether to reuse it as-is or reconfigure with an automatic backup.`;
      choices.hidden = false;
      $("mode-reuse").checked = state.mode === "reuse";
      $("mode-replace").checked = state.mode !== "reuse";
      $("mode-card-reuse").classList.toggle("selected", state.mode === "reuse");
      $("mode-card-replace").classList.toggle("selected", state.mode !== "reuse");
    } else if (state.busExists) {
      chip.textContent = "Fresh bus folder";
      banner.className = "detect-banner ok";
      banner.innerHTML = `<strong>Clean bus directory ready.</strong> No <code>agents.json</code> found yet — add and configure your agents in Step 2.`;
      choices.hidden = true;
    } else {
      chip.textContent = "New folder";
      banner.className = "detect-banner";
      banner.innerHTML = `Folder <code>${esc(state.busDir)}</code> does not exist yet. Install the bus core into this folder before saving.`;
      choices.hidden = true;
    }

    if (state.inspectWarnings.length) {
      banner.innerHTML += `<div style="margin-top:6px;opacity:0.92">${state.inspectWarnings.map((w) => `⚠ ${esc(w)}`).join("<br/>")}</div>`;
    }
  }

  function renderStep2() {
    const isReuse = state.mode === "reuse";
    const namesReadOnly = isReuse || state.namesLocked;
    const configured = configuredLetters();
    const missing = AGENT_ORDER.filter((l) => !configured.includes(l));

    const errs = normalizeErrors(state.validation && state.validation.errors);
    const errByField = {};
    for (const e of errs) {
      if (e.field && !errByField[e.field]) errByField[e.field] = e.message;
    }

    // Owner display name card
    const ownerInput = $("cfg-owner");
    const ownerCard = $("owner-name-card");
    const ownerErr = $("owner-name-error");
    const lockChip = $("names-lock-chip");
    const ownerHint = $("owner-name-hint");
    if (ownerInput) {
      ownerInput.value = state.config.owner || "";
      ownerInput.disabled = namesReadOnly;
    }
    if (lockChip) {
      if (state.namesLocked) {
        lockChip.innerHTML = `<span class="lock-pill">🔒 Locked (bus has messages)</span>`;
      } else if (isReuse) {
        lockChip.textContent = "Read-only (Reuse mode)";
      } else {
        lockChip.textContent = "Required · shown on your messages";
      }
    }
    if (ownerHint) {
      ownerHint.innerHTML = state.namesLocked
        ? "Names can't change after the first message because earlier messages are filed under the existing names."
        : "One word, 2–20 chars (letters, digits, <code>-</code> or <code>_</code>), starting with a letter. Unique across all crew members. Your messages are numbered with a letter from your name (Mia: M1, M2).";
    }
    if (ownerErr && ownerCard) {
      const msg = errByField.owner || "";
      ownerErr.textContent = msg;
      ownerErr.hidden = !msg;
      ownerCard.classList.toggle("has-error", Boolean(msg));
    }

    // Render "+ Add Agent" chips for any unconfigured agent
    const addBar = $("add-agent-actions");
    if (isReuse) {
      addBar.innerHTML = `<span class="section-meta">Read-only (Reuse mode — switch to Reconfigure in Step 1 to edit)</span>`;
    } else if (missing.length) {
      addBar.innerHTML = missing.map((l) => {
        const m = AGENT_META[l];
        const label = state.names[l] || m.defaultName;
        return `<button type="button" class="btn btn-ghost btn-sm ag-add-btn" data-add="${l}"><span style="color:${m.color}">${m.icon}</span> + Add ${esc(label)} (${l})</button>`;
      }).join("");
      addBar.querySelectorAll(".ag-add-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
          const l = btn.dataset.add;
          const preset = clone(AGENT_META[l].preset);
          preset.name = state.names[l] || AGENT_META[l].defaultName;
          state.config.agents[l] = preset;
          state.saved = false;
          state.validation = null;
          renderStep2();
          renderSummary();
        });
      });
    } else {
      addBar.innerHTML = `<span class="token-pill ok">✓ All 3 agents in roster</span>`;
    }

    const container = $("agents-editor-list");
    if (!configured.length) {
      container.innerHTML = `
        <div class="empty-agents-card">
          No agents added yet. Use the <strong>+ Add</strong> buttons above to configure at least one agent.
        </div>
      `;
    } else {
      container.innerHTML = configured.map((letter) => {
        const meta = AGENT_META[letter];
        const cfg = state.config.agents[letter];
        const dispName = (cfg.name && cfg.name.trim()) || state.names[letter] || meta.defaultName;
        const hasPrompt = Array.isArray(cfg.cmd) && cfg.cmd.some((t) => t.includes("{prompt}"));
        const cardErr = errByField[`agents.${letter}.name`] || errByField[`agents.${letter}.cwd`] || errByField[`agents.${letter}.branch`] || errByField[`agents.${letter}.cmd`] || errByField[`agents.${letter}`];
        const disabledAttr = isReuse ? "disabled" : "";
        const nameDisabledAttr = namesReadOnly ? "disabled" : "";

        return `
          <article class="agent-setup-card${cfg.enabled ? "" : " disabled"}${cardErr ? " has-error" : ""}" style="--agent-accent:${meta.color}" data-agent="${letter}">
            <div class="agent-setup-head">
              <div class="agent-id-group">
                <span class="agent-badge-dot" style="color:${meta.color}">${meta.icon}</span>
                <div>
                  <div class="agent-title-text"><span id="agent-title-${letter}">${esc(dispName)}</span> <span style="color:var(--text-muted);font-family:var(--font-mono);font-size:12px">(${letter})</span></div>
                  <div class="agent-role-sub">${esc(meta.role)}</div>
                </div>
              </div>
              <div class="agent-head-controls">
                <label class="toggle-wrap">
                  <input type="checkbox" class="ag-enabled" data-agent="${letter}" ${cfg.enabled ? "checked" : ""} ${disabledAttr} />
                  <span>${cfg.enabled ? "Enabled" : "Disabled"}</span>
                </label>
                ${isReuse ? "" : `<button type="button" class="btn-danger-ghost ag-remove" data-agent="${letter}" title="Remove ${esc(dispName)} from agents.json">✕ Remove</button>`}
              </div>
            </div>

            <div class="agent-fields">
              <div class="form-grid-2">
                <div class="field">
                  <label class="form-label" for="name-${letter}">Agent Display Name <span class="req-star" aria-hidden="true">*</span></label>
                  <input type="text" id="name-${letter}" class="form-control mono-input ag-name" data-agent="${letter}" value="${esc(cfg.name || "")}" placeholder="${esc(meta.defaultName)}" ${nameDisabledAttr} />
                  ${state.namesLocked ? `<span class="field-hint">Locked (bus already has messages)</span>` : ""}
                  ${errByField[`agents.${letter}.name`] ? `<span class="field-error-text">${esc(errByField[`agents.${letter}.name`])}</span>` : ""}
                </div>
                <div class="field">
                  <label class="form-label" for="branch-${letter}">Git Branch (optional)</label>
                  <input type="text" id="branch-${letter}" class="form-control mono-input ag-branch" data-agent="${letter}" value="${esc(cfg.branch)}" placeholder="Leave blank (optional)" ${disabledAttr} />
                  ${errByField[`agents.${letter}.branch`] ? `<span class="field-error-text">${esc(errByField[`agents.${letter}.branch`])}</span>` : ""}
                </div>
              </div>

              <div class="field">
                <label class="form-label" for="cwd-${letter}">Working Folder (<code>cwd</code>)</label>
                <div class="path-row">
                  <input type="text" id="cwd-${letter}" class="form-control mono-input ag-cwd" data-agent="${letter}" value="${esc(cfg.cwd)}" placeholder="C:\\path\\to\\your-project" ${disabledAttr} />
                  <button type="button" class="btn btn-ghost btn-sm ag-browse-cwd" data-agent="${letter}" ${disabledAttr}>Browse…</button>
                </div>
                ${errByField[`agents.${letter}.cwd`] ? `<span class="field-error-text">${esc(errByField[`agents.${letter}.cwd`])}</span>` : ""}
                ${isReuse ? "" : folderHelp(letter, cfg)}
              </div>

              <div class="field">
                <label class="form-label" for="perm-${letter}">Permissions <span class="req-star" aria-hidden="true">*</span></label>
                <select id="perm-${letter}" class="form-control ag-perm" data-agent="${letter}" ${disabledAttr}></select>
                <span class="field-hint" id="perm-note-${letter}"></span>
                ${errByField[`agents.${letter}`] ? `<span class="field-error-text">${esc(errByField[`agents.${letter}`])}</span>` : ""}
              </div>

              <div class="form-grid-2" id="model-row-${letter}">
                <div class="field">
                  <label class="form-label" for="model-${letter}">Model</label>
                  <input type="text" id="model-${letter}" class="form-control mono-input ag-model" data-agent="${letter}" list="models-${letter}" placeholder="Default" ${disabledAttr} />
                  <datalist id="models-${letter}"></datalist>
                </div>
                <div class="field">
                  <label class="form-label" for="effort-${letter}">Effort</label>
                  <select id="effort-${letter}" class="form-control ag-effort" data-agent="${letter}" ${disabledAttr}></select>
                </div>
              </div>

              <div class="field">
                <div class="cmd-meta-row">
                  <label class="form-label" for="cmd-${letter}">Headless Command <code>argv</code> (one argument per line)</label>
                  <span class="token-pill ${hasPrompt ? "ok" : "warn"}" id="prompt-pill-${letter}">
                    ${hasPrompt ? "✓ {prompt} present" : "⚠ add {prompt}"}
                  </span>
                </div>
                <textarea id="cmd-${letter}" class="form-control mono-input cmd-textarea ag-cmd" data-agent="${letter}" ${disabledAttr}>${esc((cfg.cmd || []).join("\n"))}</textarea>
                ${errByField[`agents.${letter}.cmd`] ? `<span class="field-error-text">${esc(errByField[`agents.${letter}.cmd`])}</span>` : ""}
              </div>

              <div class="form-grid-2">
                <div class="field">
                  <label class="form-label" for="maxruns-${letter}">Max Runs / Hour</label>
                  <input type="number" id="maxruns-${letter}" class="form-control ag-maxruns" data-agent="${letter}" min="1" max="60" value="${cfg.max_runs_per_hour}" ${disabledAttr} />
                </div>
                <div class="field">
                  <label class="form-label" for="timeout-${letter}">Timeout (minutes)</label>
                  <input type="number" id="timeout-${letter}" class="form-control ag-timeout" data-agent="${letter}" min="1" max="180" value="${cfg.timeout_minutes}" ${disabledAttr} />
                </div>
              </div>
            </div>
          </article>
        `;
      }).join("");
    }

    // Bind Step 2 inputs
    container.querySelectorAll(".ag-enabled").forEach((el) => {
      el.addEventListener("change", () => {
        const l = el.dataset.agent;
        state.config.agents[l].enabled = el.checked;
        state.saved = false;
        renderStep2();
        renderSummary();
      });
    });
    container.querySelectorAll(".ag-name").forEach((el) => {
      el.addEventListener("input", () => {
        const l = el.dataset.agent;
        state.config.agents[l].name = el.value;
        state.saved = false;
        const titleEl = $(`agent-title-${l}`);
        if (titleEl) titleEl.textContent = el.value.trim() || state.names[l] || AGENT_META[l].defaultName;
        renderSummary();
      });
    });
    container.querySelectorAll(".ag-remove").forEach((el) => {
      el.addEventListener("click", () => {
        const l = el.dataset.agent;
        delete state.config.agents[l];
        state.saved = false;
        state.validation = null;
        renderStep2();
        renderSummary();
      });
    });
    container.querySelectorAll(".ag-cwd").forEach((el) => {
      el.addEventListener("input", () => {
        state.config.agents[el.dataset.agent].cwd = el.value;
        state.saved = false;
        renderSummary();
      });
    });
    container.querySelectorAll(".ag-browse-cwd").forEach((el) => {
      el.addEventListener("click", async () => {
        const l = el.dataset.agent;
        if (!api() || !api().pick_folder) {
          showToast("Folder picker requires the desktop app window.", true);
          return;
        }
        const res = await api().pick_folder(state.config.agents[l].cwd || state.busDir || "");
        if (res && res.ok && res.path) {
          state.config.agents[l].cwd = res.path;
          state.saved = false;
          renderStep2();
          renderSummary();
        }
      });
    });
    container.querySelectorAll(".ag-branch").forEach((el) => {
      el.addEventListener("input", () => {
        state.config.agents[el.dataset.agent].branch = el.value;
        state.saved = false;
        renderSummary();
      });
    });
    container.querySelectorAll(".ag-cmd").forEach((el) => {
      el.addEventListener("input", () => {
        const l = el.dataset.agent;
        const lines = el.value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
        state.config.agents[l].cmd = lines;
        state.saved = false;
        const hasP = lines.some((t) => t.includes("{prompt}"));
        const pill = $(`prompt-pill-${l}`);
        if (pill) {
          pill.className = "token-pill " + (hasP ? "ok" : "warn");
          pill.textContent = hasP ? "✓ {prompt} present" : "⚠ add {prompt}";
        }
        renderSummary();
      });
    });
    container.querySelectorAll(".ag-maxruns").forEach((el) => {
      el.addEventListener("input", () => {
        state.config.agents[el.dataset.agent].max_runs_per_hour = Math.max(1, parseInt(el.value, 10) || 12);
        state.saved = false;
      });
    });
    container.querySelectorAll(".ag-timeout").forEach((el) => {
      el.addEventListener("input", () => {
        state.config.agents[el.dataset.agent].timeout_minutes = Math.max(1, parseInt(el.value, 10) || 30);
        state.saved = false;
      });
    });

    bindFoldersAndPermissions(container);

    // Advanced timing fields
    $("cfg-poll").value = state.config.poll_seconds;
    $("cfg-debounce").value = state.config.debounce_seconds;
    $("cfg-live").value = state.config.live_minutes;
    $("cfg-align").value = state.config.align_minutes;
  }

  // ---- Programs, folders and permissions ----
  function needsGit(letter, cfg) {
    const skips = ["--dangerously-bypass-approvals-and-sandbox", "--yolo", "--skip-git-repo-check"];
    return letter === "S" && !(cfg.cmd || []).some((t) => skips.includes(t));
  }

  function folderHelp(letter, cfg) {
    const suggestion = String(cfg.cwd || "").trim() ? "" : ` (in your user folder, LatchCrew\\${esc(agentDisplayName(letter))})`;
    return `<div class="folder-help"><button type="button" class="btn btn-ghost btn-sm ag-make" data-agent="${letter}" hidden>Create folder${suggestion}</button>
      <span class="field-hint" id="folder-note-${letter}"></span></div>`;
  }

  async function refreshFolder(letter) {
    const cfg = state.config.agents[letter];
    if (!cfg || !api() || !api().describe_folder) return;
    const info = await api().describe_folder(cfg.cwd);
    const button = document.querySelector(`.ag-make[data-agent="${letter}"]`);
    const note = $(`folder-note-${letter}`);
    if (!button || !note) return;
    const git = needsGit(letter, cfg);
    button.hidden = info.exists && (info.git || !git);
    if (info.exists && git && !info.git) button.textContent = "Make Git repository";
    note.textContent = git && !(info.exists && info.git) ? "Codex only runs in a Git repository at this permission level." : "";
  }

  async function refreshPermission(letter) {
    const cfg = state.config.agents[letter];
    if (!cfg || !api() || !api().describe_permission) return;
    state.choices = state.choices || await api().permission_choices();
    const { level, note } = await api().describe_permission(cfg.cmd);
    const select = $(`perm-${letter}`);
    if (!select) return;
    const chosen = state.choices.find((c) => c.level === level);
    const first = level === "custom" ? "Custom (set in the command)" : "Choose what this agent may do…";
    select.innerHTML = (chosen ? "" : `<option value="">${first}</option>`)
      + state.choices.map((c) => `<option value="${c.level}">${esc(c.label)}</option>`).join("");
    select.value = chosen ? level : "";
    $(`perm-note-${letter}`).textContent = chosen ? note : "";
  }

  function bindFoldersAndPermissions(container) {
    for (const letter of configuredLetters()) {
      refreshFolder(letter);
      refreshPermission(letter);
      refreshModel(letter);
    }
    container.querySelectorAll(".ag-model, .ag-effort").forEach((el) => {
      el.addEventListener("change", async () => {
        const l = el.dataset.agent;
        const res = await api().set_model(state.config.agents[l].cmd, $(`model-${l}`).value, $(`effort-${l}`).value);
        if (!res.ok) { showToast(res.message, true); refreshModel(l); return; }
        state.config.agents[l].cmd = res.cmd;
        const box = $(`cmd-${l}`);
        if (box) box.value = res.cmd.join("\n");
        state.saved = false;
        state.validation = null;
        renderSummary();
      });
    });
    container.querySelectorAll(".ag-cmd").forEach((el) => el.addEventListener("change", () => refreshModel(el.dataset.agent)));
    container.querySelectorAll(".ag-cwd").forEach((el) => el.addEventListener("change", () => refreshFolder(el.dataset.agent)));
    container.querySelectorAll(".ag-make").forEach((el) => {
      el.addEventListener("click", async () => {
        const l = el.dataset.agent;
        const cfg = state.config.agents[l];
        const res = await api().prepare_folder(cfg.cwd, agentDisplayName(l), needsGit(l, cfg));
        showToast(res.message, !res.ok);
        if (res.path) cfg.cwd = res.path;
        state.saved = false;
        state.validation = null;
        renderStep2();
        renderSummary();
      });
    });
    container.querySelectorAll(".ag-perm").forEach((el) => {
      el.addEventListener("change", async () => {
        const l = el.dataset.agent;
        if (!el.value) return;
        const res = await api().set_permission(state.busDir, state.config.agents[l].cmd, el.value);
        if (!res.ok) { showToast(res.message, true); return; }
        state.config.agents[l].cmd = res.cmd;
        state.saved = false;
        state.validation = null;
        renderStep2();
        renderSummary();
      });
    });
  }

  async function refreshModel(letter) {
    const cfg = state.config.agents[letter];
    if (!cfg || !api() || !api().describe_model) return;
    const info = await api().describe_model(cfg.cmd);
    const row = $(`model-row-${letter}`);
    if (!row) return;
    row.hidden = !info.supported;
    if (!info.supported) return;
    $(`model-${letter}`).value = info.model;
    $(`models-${letter}`).innerHTML = info.models.map((m) => `<option value="${esc(m)}"></option>`).join("");
    const efforts = info.effort && !info.efforts.includes(info.effort) ? [info.effort, ...info.efforts] : info.efforts;
    $(`effort-${letter}`).innerHTML = `<option value="">Default</option>` + efforts.map((e) => `<option value="${esc(e)}">${esc(e)}</option>`).join("");
    $(`effort-${letter}`).value = info.effort;
  }

  let toolsTimer = null;
  async function renderTools() {
    if (!api() || !api().get_tools) return;
    const res = await api().get_tools();
    const list = $("tools-list");
    list.innerHTML = res.tools.map((t) => `
      <div class="tool-row">
        <span>${esc(t.label)}</span>
        <span class="token-pill ${t.installed ? "ok" : "warn"}">${t.installed ? "✓ Installed" : t.installing ? "Installing…" : "Not installed"}</span>
        <span class="tool-actions">${t.installed
          ? (t.canSignIn ? `<button type="button" class="btn btn-ghost btn-sm" data-sign-in="${t.key}">Sign in</button>` : "")
          : t.installing ? "" : `<button type="button" class="btn btn-ghost btn-sm" data-install="${t.key}">Install</button>`}</span>
      </div>`).join("");
    res.tools.filter((t) => t.notice).forEach((t) => showToast(t.notice.message, !t.notice.ok));
    list.querySelectorAll("[data-install], [data-sign-in]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const out = btn.dataset.install ? await api().install_tool(btn.dataset.install) : await api().sign_in_tool(btn.dataset.signIn);
        showToast(out.message, !out.ok);
        if (btn.dataset.install) await renderTools();
      });
    });
    // While an install window is open, check every few seconds so the row turns Installed by itself.
    clearTimeout(toolsTimer);
    if (res.tools.some((t) => t.installing)) toolsTimer = setTimeout(renderTools, 3000);
  }

  function renderStep3() {
    const val = state.validation || localFallbackValidate(state.busDir, state.config);
    const errs = normalizeErrors(val.errors);
    const warns = Array.isArray(val.warnings) ? val.warnings : [];
    const box = $("validation-box");

    if (state.inspectErrors.length) {
      box.className = "validation-box fail";
      box.innerHTML = `
        <div class="val-title" style="color:var(--err-soft)">✕ Existing agents.json is Malformed</div>
        <div style="font-size:12.5px;color:var(--err-soft)">Fix or archive the malformed file in Step 1 before saving. Existing file was preserved untouched.</div>
      `;
    } else if (val.ok) {
      box.className = "validation-box pass";
      box.innerHTML = `
        <div class="val-title" style="color:var(--ok-mint)">✓ Configuration Passed Validation</div>
        ${warns.length
          ? `<ul class="val-list">${warns.map((w) => `<li class="val-warn">⚠ ${esc(w)}</li>`).join("")}</ul>`
          : `<div style="font-size:12.5px;color:var(--text-body)">All configured executables, working folders, branches, and command arguments passed validation.</div>`}
      `;
    } else {
      box.className = "validation-box fail";
      box.innerHTML = `
        <div class="val-title" style="color:var(--err-soft)">✕ ${errs.length} Validation Issue${errs.length === 1 ? "" : "s"} Found</div>
        <ul class="val-list">
          ${errs.map((e) => {
            const targetStep = e.field === "busDir" ? 1 : 2;
            return `<li class="val-err"><span>• ${esc(e.message)}</span><button type="button" class="val-jump" data-jump="${targetStep}">Fix in Step ${targetStep}</button></li>`;
          }).join("")}
          ${warns.map((w) => `<li class="val-warn"><span>⚠ ${esc(w)}</span></li>`).join("")}
        </ul>
      `;
      box.querySelectorAll("[data-jump]").forEach((btn) => {
        btn.addEventListener("click", () => goToStep(Number(btn.dataset.jump)));
      });
    }

    const safetyBackup = $("safety-backup-text");
    if (state.mode === "reuse") {
      safetyBackup.innerHTML = "Reusing existing <code>agents.json</code> without overwriting.";
    } else if (state.hasExistingConfig) {
      safetyBackup.innerHTML = "Updating existing <code>agents.json</code>: an automatic backup will be written to <code>state/config-backups/</code> first.";
    } else {
      safetyBackup.innerHTML = "Fresh install: a new <code>agents.json</code> will be written atomically to the selected bus folder.";
    }

    const previewData = (val && val.normalized) || state.config;
    $("json-preview").textContent = JSON.stringify(previewData, null, 2);
    $("preview-meta").textContent = `${state.busDir ? state.busDir + "\\agents.json" : "agents.json"}`;

    const receipt = $("save-receipt");
    if (state.saved && state.saveReceipt) {
      receipt.hidden = false;
      receipt.innerHTML = `
        <strong>✓ Saved successfully</strong><br/>
        Config: <code>${esc(state.saveReceipt.path || state.busDir + "\\agents.json")}</code>
        ${state.saveReceipt.backupPath ? `<br/>Backup created: <code>${esc(state.saveReceipt.backupPath)}</code>` : ""}
      `;
    } else {
      receipt.hidden = true;
    }
  }

  function renderSummary() {
    $("sum-bus-dir").textContent = state.busDir || "Not selected";
    $("sum-mode").textContent = state.inspectErrors.length
      ? "Blocked (Malformed Existing Config)"
      : (state.mode === "reuse"
          ? "Reuse Existing Config"
          : (state.hasExistingConfig ? "Reconfigure & Backup Existing" : "Fresh Configuration"));

    const sumOwner = $("sum-owner");
    if (sumOwner) {
      const ownerVal = (state.config.owner || "").trim();
      sumOwner.textContent = ownerVal || "Not set (required)";
      sumOwner.style.color = ownerVal ? "" : "var(--warn-gold)";
    }

    const configured = configuredLetters();
    let enabled = 0;
    $("sum-agents").innerHTML = AGENT_ORDER.map((letter) => {
      const meta = AGENT_META[letter];
      const cfg = state.config.agents[letter];
      const dispName = agentDisplayName(letter);
      if (!cfg) {
        return `
          <div class="sum-agent-row" style="opacity:0.55">
            <span><strong style="color:${meta.color}">${meta.icon}</strong> ${esc(dispName)} <span style="color:var(--text-muted)">(${letter})</span></span>
            <span class="sum-agent-status off">Not added</span>
          </div>
        `;
      }
      if (cfg.enabled) enabled += 1;
      return `
        <div class="sum-agent-row">
          <span><strong style="color:${meta.color}">${meta.icon}</strong> ${esc(dispName)} <span style="color:var(--text-muted)">(${letter})</span></span>
          <span class="sum-agent-status ${cfg.enabled ? "on" : "off"}">${cfg.enabled ? esc(cfg.branch || "enabled") : "Disabled"}</span>
        </div>
      `;
    }).join("");
    $("enabled-count-badge").textContent = `${enabled} Enabled`;

    const hasDir = Boolean(state.busDir.trim()) && !state.inspectErrors.length;
    const ownerOk = state.namesLocked || Boolean((state.config.owner || "").trim() && NAME_RE.test(state.config.owner.trim()) && !RESERVED_NAMES.has(state.config.owner.trim().toLowerCase()));
    const valOk = Boolean(state.validation && state.validation.ok) && !state.inspectErrors.length;
    const valFail = Boolean((state.validation && !state.validation.ok) || state.inspectErrors.length);
    const items = [
      { label: state.inspectErrors.length ? "Existing config malformed" : "Bus folder selected", st: state.inspectErrors.length ? "err" : (hasDir ? "ok" : "pending") },
      { label: ownerOk ? `Display name: ${(state.config.owner || state.names.R || "Locked").trim()}` : "Your display name required", st: ownerOk ? "ok" : "pending" },
      { label: `${configured.length} configured (${enabled} enabled)`, st: enabled > 0 ? "ok" : "pending" },
      { label: valFail ? "Validation needs fixes" : "Config validated", st: valOk ? "ok" : (valFail ? "err" : "pending") },
      { label: state.mode === "reuse" ? "Existing config ready" : "Config saved (backup if existing)", st: (state.saved || (state.mode === "reuse" && valOk)) ? "ok" : "pending" },
    ];
    $("preflight-list").innerHTML = items.map((it) => `
      <li>
        <span class="chk-dot ${it.st}">${it.st === "ok" ? "✓" : (it.st === "err" ? "✕" : "•")}</span>
        <span>${esc(it.label)}</span>
      </li>
    `).join("");
  }

  function syncStepChrome() {
    for (let s = 1; s <= 3; s += 1) {
      $(`step-${s}`).hidden = state.step !== s;
    }
    $("stepper").querySelectorAll(".step-pill").forEach((pill) => {
      const n = Number(pill.dataset.step);
      pill.classList.toggle("active", n === state.step);
      pill.classList.toggle("done", n < state.step || (n === 3 && state.saved));
    });

    const blockedByInspect = state.inspectErrors.length > 0;
    $("btn-back").hidden = state.step === 1;
    const btnNext = $("btn-next");
    const btnSave = $("btn-save");
    const btnLaunch = $("btn-launch");

    if (state.step === 1) {
      btnNext.hidden = false;
      btnNext.disabled = blockedByInspect || !state.busDir.trim();
      btnNext.textContent = state.mode === "reuse" ? "Next: Validate Existing →" : "Next: Configure Agents →";
      btnSave.hidden = true;
      btnLaunch.hidden = true;
    } else if (state.step === 2) {
      btnNext.hidden = false;
      btnNext.disabled = blockedByInspect;
      btnNext.textContent = "Next: Validate & Save →";
      btnSave.hidden = true;
      btnLaunch.hidden = true;
    } else {
      btnNext.hidden = true;
      const canLaunch = !blockedByInspect && (state.saved || (state.mode === "reuse" && state.validation && state.validation.ok));
      btnSave.hidden = state.mode === "reuse" || state.saved;
      btnSave.disabled = blockedByInspect || !(state.validation && state.validation.ok);
      btnLaunch.hidden = !canLaunch;
    }
  }

  async function runValidation() {
    const clientNameErrors = validatePartyNames(state.config);
    if (state.inspectErrors.length) {
      state.validation = { ok: false, errors: state.inspectErrors.slice(), warnings: state.inspectWarnings.slice() };
    } else if (api() && api().validate_config) {
      try {
        const res = await api().validate_config(state.busDir, state.config);
        const mergedErrors = Array.isArray(res && res.errors) ? res.errors.slice() : [];
        for (const ne of clientNameErrors) {
          if (!mergedErrors.some((e) => String(e).toLowerCase() === ne.toLowerCase())) {
            mergedErrors.unshift(ne);
          }
        }
        state.validation = {
          ...(res || {}),
          ok: Boolean(res && res.ok) && mergedErrors.length === 0,
          errors: mergedErrors,
          warnings: Array.isArray(res && res.warnings) ? res.warnings : [],
        };
      } catch (err) {
        state.validation = { ok: false, errors: [String(err)], warnings: [] };
      }
    } else {
      state.validation = localFallbackValidate(state.busDir, state.config);
    }
    renderStep3();
    renderSummary();
    syncStepChrome();
  }

  async function inspectBusDir(dir) {
    state.busDir = (dir || "").trim();
    state.saved = false;
    state.validation = null;
    state.inspectErrors = [];
    state.inspectWarnings = [];
    if (api() && api().inspect_bus_dir && state.busDir) {
      try {
        const res = await api().inspect_bus_dir(state.busDir);
        state.busDir = res.busDir || state.busDir;
        state.busExists = Boolean(res.exists);
        state.hasExistingConfig = Boolean(res.hasExistingConfig);
        state.existingConfig = res.existingConfig || null;
        state.inspectErrors = Array.isArray(res.errors) ? res.errors : [];
        state.inspectWarnings = Array.isArray(res.warnings) ? res.warnings : [];
        applyInitialNames(res);
        if (state.inspectErrors.length) {
          state.mode = "blocked";
        } else if (state.hasExistingConfig && state.existingConfig) {
          state.mode = "replace";
          state.config = mergeConfig(DEFAULT_BASE, state.existingConfig);
        } else {
          state.mode = "fresh";
          state.config = mergeConfig(DEFAULT_BASE, null);
        }
      } catch (err) {
        state.inspectErrors = [String(err)];
        showToast(`Could not inspect folder: ${err}`, true);
      }
    }
    renderStep1();
    renderStep2();
    renderSummary();
    syncStepChrome();
  }

  async function goToStep(step) {
    if (state.inspectErrors.length && step > 1) {
      showToast("Resolve the malformed existing agents.json first.", true);
      state.step = 1;
    } else {
      state.step = Math.max(1, Math.min(3, step));
    }
    if (state.step === 1) renderStep1();
    if (state.step === 2) renderStep2();
    if (state.step === 3) await runValidation();
    renderSummary();
    syncStepChrome();
  }

  function wireEvents() {
    $("theme-select").addEventListener("change", (e) => applyTheme(e.target.value, true));

    $("stepper").querySelectorAll(".step-pill").forEach((pill) => {
      pill.addEventListener("click", () => goToStep(Number(pill.dataset.step)));
    });

    $("bus-dir-input").addEventListener("change", (e) => inspectBusDir(e.target.value));
    $("btn-inspect-bus").addEventListener("click", () => inspectBusDir($("bus-dir-input").value));
    $("btn-browse-bus").addEventListener("click", async () => {
      if (!api() || !api().pick_folder) {
        showToast("Folder picker requires the desktop app window.", true);
        return;
      }
      const res = await api().pick_folder($("bus-dir-input").value || "");
      if (res && res.ok && res.path) {
        await inspectBusDir(res.path);
      }
    });

    $("mode-reuse").addEventListener("change", () => {
      if ($("mode-reuse").checked) {
        state.mode = "reuse";
        if (state.existingConfig) state.config = mergeConfig(DEFAULT_BASE, state.existingConfig);
        renderStep1();
        renderStep2();
        renderSummary();
        syncStepChrome();
      }
    });
    $("mode-replace").addEventListener("change", () => {
      if ($("mode-replace").checked) {
        state.mode = "replace";
        renderStep1();
        renderStep2();
        renderSummary();
        syncStepChrome();
      }
    });

    // Owner display name
    $("cfg-owner").addEventListener("input", (e) => {
      state.config.owner = e.target.value;
      state.saved = false;
      const errEl = $("owner-name-error");
      const card = $("owner-name-card");
      if (errEl && card && !state.namesLocked) {
        const val = e.target.value.trim();
        const bad = !val || !NAME_RE.test(val) || RESERVED_NAMES.has(val.toLowerCase());
        const msg = val && bad ? `your name must be ${NAME_RULE}` : "";
        errEl.textContent = msg;
        errEl.hidden = !msg;
        card.classList.toggle("has-error", Boolean(msg));
      }
      renderSummary();
    });

    // Advanced timing
    $("cfg-poll").addEventListener("input", (e) => { state.config.poll_seconds = Math.max(5, parseInt(e.target.value, 10) || 15); state.saved = false; });
    $("cfg-debounce").addEventListener("input", (e) => { state.config.debounce_seconds = Math.max(0, parseInt(e.target.value, 10) || 45); state.saved = false; });
    $("cfg-live").addEventListener("input", (e) => { state.config.live_minutes = Math.max(1, parseInt(e.target.value, 10) || 5); state.saved = false; });
    $("cfg-align").addEventListener("input", (e) => { state.config.align_minutes = Math.max(1, parseInt(e.target.value, 10) || 10); state.saved = false; });

    $("btn-revalidate").addEventListener("click", () => runValidation());
    $("btn-check-tools").addEventListener("click", () => renderTools());
    window.addEventListener("focus", () => renderTools());   // back from an install window
    $("btn-back").addEventListener("click", () => {
      if (state.step === 3 && state.mode === "reuse") goToStep(1);
      else goToStep(state.step - 1);
    });
    $("btn-next").addEventListener("click", () => {
      if (state.step === 1 && state.mode === "reuse") goToStep(3);
      else goToStep(state.step + 1);
    });

    $("btn-save").addEventListener("click", async () => {
      await runValidation();
      if (!state.validation || !state.validation.ok) {
        showToast("Please resolve validation errors before saving.", true);
        return;
      }
      if (!api() || !api().save_config) {
        state.saved = true;
        state.saveReceipt = { path: `${state.busDir}\\agents.json` };
        renderStep3();
        renderSummary();
        syncStepChrome();
        return;
      }
      const res = await api().save_config(state.busDir, state.config, state.mode === "replace");
      if (!res || !res.ok) {
        const errs = normalizeErrors(res && res.errors);
        if (errs.length) {
          state.validation = { ok: false, errors: res.errors, warnings: [] };
          renderStep3();
        }
        showToast((res && res.message) || (errs[0] && errs[0].message) || "Failed to save configuration.", true);
        return;
      }
      state.saved = true;
      state.saveReceipt = res;
      showToast(res.message || "Configuration saved.", false);
      renderStep3();
      renderSummary();
      syncStepChrome();
    });

    $("btn-launch").addEventListener("click", async () => {
      if (api() && api().finish_setup) {
        const res = await api().finish_setup(true);
        if (res && !res.ok) showToast(res.message || "Could not finish setup.", true);
      } else {
        showToast("Setup complete — opening LatchCrew Console.", false);
      }
    });

    $("btn-cancel").addEventListener("click", async () => {
      if (api() && api().finish_setup) {
        const res = await api().finish_setup(false);
        if (res && !res.ok) {
          showToast("Setup incomplete — close the window [✕] to exit without saving.", false);
        }
      }
    });
  }

  // ---- update check: the bridge starts it when setup opens; this shows the result and drives download/install ----
  const update = { hidden: false, timer: null, busy: false };

  function fmtVersion(v) { return v ? `v${String(v).replace(/^v/i, "")}` : ""; }

  function renderUpdate(u) {
    const box = $("setup-update");
    if (!box || !u) return;
    const phase = u.phase || "idle";
    const btn = $("btn-setup-update");
    const skip = $("btn-setup-update-skip");
    const prog = $("setup-update-progress");
    const show = !update.hidden && ["checking", "available", "downloading", "downloaded", "installing", "installer_started", "error"].includes(phase);
    box.hidden = !show;
    box.classList.toggle("is-ready", phase === "downloaded" || phase === "installer_started");
    box.classList.toggle("is-error", phase === "error");
    btn.hidden = true; skip.hidden = true; prog.hidden = true;
    btn.disabled = update.busy;
    const current = fmtVersion(u.current_version);
    const latest = fmtVersion(u.latest_version);
    let pill = "UPDATE", text = "";
    if (phase === "checking") {
      pill = "CHECKING"; text = "Checking for a newer version of LatchCrew…";
    } else if (phase === "available") {
      text = `LatchCrew ${latest} is available (this is ${current}). Updating first is recommended.`;
      if (u.can_install === false) {
        text += " This release has no checksum, so download it from the Releases page.";
      } else {
        btn.hidden = false; btn.textContent = "Download update";
      }
      skip.hidden = false;
    } else if (phase === "downloading") {
      pill = "DOWNLOADING"; text = `Downloading LatchCrew ${latest}…`;
      prog.hidden = false;
      const pct = Math.max(0, Math.min(100, Number(u.progress) || 0));
      $("setup-update-progress-fill").style.width = `${pct}%`;
      $("setup-update-progress-pct").textContent = `${Math.round(pct)}%`;
    } else if (phase === "downloaded") {
      pill = "READY"; text = `LatchCrew ${latest} is downloaded and verified. Installing closes setup; it reopens when the installer finishes.`;
      btn.hidden = false; btn.textContent = "Install now"; skip.hidden = false;
    } else if (phase === "installing" || phase === "installer_started") {
      pill = "INSTALLING"; text = `Starting the LatchCrew ${latest} installer…`;
    } else if (phase === "error") {
      pill = "UPDATE"; text = `Could not check or download the update: ${u.error || "unknown error"}. You can keep setting up this version.`;
    }
    $("setup-update-pill").textContent = pill;
    $("setup-update-text").textContent = text;
    $("setup-update-text").title = text;
    btn.dataset.phase = phase;
    const polling = ["idle", "checking", "downloading", "installing"].includes(phase);
    if (polling && !update.timer) update.timer = setInterval(pollUpdate, 1000);
    if (!polling && update.timer) { clearInterval(update.timer); update.timer = null; }
  }

  async function pollUpdate() {
    if (!api() || !api().get_update_status) return;
    try { renderUpdate(await api().get_update_status()); } catch (err) { /* setup goes on without the notice */ }
  }

  function wireUpdate() {
    if (!$("setup-update")) return;
    $("btn-setup-update").addEventListener("click", async () => {
      if (!api() || update.busy) return;
      const phase = $("btn-setup-update").dataset.phase;
      update.busy = true;
      try {
        const res = phase === "downloaded" ? await api().install_update(true) : await api().download_update();
        if (res && !res.ok) showToast(res.message || "Update did not start.", true);
      } finally {
        update.busy = false;
        await pollUpdate();
      }
    });
    const hide = () => {
      update.hidden = true;
      $("setup-update").hidden = true;
      if (update.timer) { clearInterval(update.timer); update.timer = null; }
    };
    $("btn-setup-update-skip").addEventListener("click", hide);
    $("btn-setup-update-dismiss").addEventListener("click", hide);
  }

  async function hydrateFromPayload(payload) {
    state.busDir = payload.busDir || "";
    state.busExists = payload.exists !== undefined ? Boolean(payload.exists) : Boolean(state.busDir);
    state.hasExistingConfig = Boolean(payload.hasExistingConfig);
    state.existingConfig = payload.existingConfig || null;
    state.inspectErrors = Array.isArray(payload.errors) ? payload.errors : [];
    state.inspectWarnings = Array.isArray(payload.warnings) ? payload.warnings : [];
    applyInitialNames(payload);
    const base = payload.defaults ? mergeConfig(DEFAULT_BASE, payload.defaults) : mergeConfig(DEFAULT_BASE, null);
    if (state.inspectErrors.length) {
      state.mode = "blocked";
      state.config = base;
    } else if (state.hasExistingConfig && state.existingConfig) {
      state.mode = payload.mode || "replace";
      state.config = mergeConfig(base, state.existingConfig);
    } else {
      state.mode = "fresh";
      state.config = base;
    }
    if (payload.validation) state.validation = payload.validation;
    if (payload.saved) {
      state.saved = true;
      state.saveReceipt = payload.saveReceipt || { path: `${state.busDir}\\agents.json` };
    }
    await goToStep(window.__STATIC_STEP__ || 1);
  }

  async function boot() {
    initTheme();
    wireEvents();
    wireUpdate();
    pollUpdate();
    if (api() && api().get_initial_state) {
      try {
        const init = await api().get_initial_state();
        await hydrateFromPayload(init || {});
        await renderTools();
      } catch (err) {
        showToast(`Failed to initialize setup: ${err}`, true);
        await hydrateFromPayload({});
      }
    } else {
      await hydrateFromPayload({});
    }
  }

  if (window.__STATIC_SETUP__) {
    initTheme();
    wireEvents();
    hydrateFromPayload(window.__STATIC_SETUP__);
  } else if (window.pywebview) {
    boot();
  } else {
    window.addEventListener("pywebviewready", boot);
  }
})();
