/* LatchCrew v8 Setup & Onboarding UI Controller
 * Communicates with SetupBridge via pywebview.api:
 *   get_initial_state()
 *   pick_folder(initial_dir)
 *   inspect_bus_dir(bus_dir)
 *   get_tools() / install_tool(key) / sign_in_tool(key)
 *   get_github_access() / check_github_repo(repo)
 *   prepare_starting_repository(mode, folder, repo)
 *   describe_folder(path) / prepare_folder(path, name, git_repo)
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
    // Experimental: not added unless the owner adds them, and they start turned off.
    P: {
      defaultName: "Copilot",
      role: "GitHub Copilot CLI · experimental",
      icon: "■",
      color: "#EC4899",
      experimental: true,
      preset: {
        name: "Copilot",
        enabled: false,
        cwd: "",
        branch: "",
        cmd: ["copilot", "-p", "{prompt}", "--no-ask-user"],
        max_runs_per_hour: 12,
        timeout_minutes: 30,
      },
    },
    X: {
      defaultName: "Grok",
      role: "Grok Build · experimental",
      icon: "✚",
      color: "#64748B",
      experimental: true,
      preset: {
        name: "Grok",
        enabled: false,
        cwd: "",
        branch: "",
        cmd: ["grok", "-p", "{prompt}", "--output-format", "streaming-messages-json", "--no-auto-update"],
        max_runs_per_hour: 12,
        timeout_minutes: 30,
      },
    },
  };
  const AGENT_ORDER = ["A", "S", "G", "P", "X"];
  const LETTER_RE = /^[A-Z]$/;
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
    names: { A: "Claude", S: "Codex", G: "Gemini", P: "Copilot", X: "Grok", R: "" },
    letters: { A: "A", S: "S", G: "G", P: "P", X: "X", R: "U" },   // what each party is called on the bus
    namesLocked: false,
    mode: "fresh", // "fresh" | "reuse" | "replace"
    config: clone(DEFAULT_BASE),
    inspectErrors: [],
    inspectWarnings: [],
    validation: null,
    saved: false,
    saveReceipt: null,
    toastTimer: null,
    toolsByKey: {},
    starterMode: "open", // "open" | "clone" | "create"
    starterFolder: "",
    starterRepo: "",
    starterBusy: false,
    starterResult: null, // { ok, path, repo, hasCommit, message }
    github: {
      mode: "gh",        // "gh" | "connector" | "none"
      repo: "",
      access: null,      // { installed, ok, login, message, apiSupported }
      checkingAccess: false,
      repoResult: null,  // { ok, repo, readable, writable, message, missingRepo? }
      checkingRepo: false,
    },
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
    try { if (window.LatchPrefs) window.LatchPrefs.set("latchcrew.theme", valid); else localStorage.setItem("latchcrew.theme", valid); } catch (_) {}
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
    state.names = { R: hasCustomOrExistingOwner ? rawR : (state.namesLocked ? (rawR || "Owner") : "") };
    for (const l of AGENT_ORDER) {
      state.names[l] = (typeof inc[l] === "string" && inc[l].trim()) || AGENT_META[l].defaultName;
    }
    const letters = (payload && payload.letters && typeof payload.letters === "object") ? payload.letters : {};
    state.letters = { R: "U" };
    for (const l of AGENT_ORDER) state.letters[l] = l;
    for (const k of Object.keys(state.letters)) {
      if (typeof letters[k] === "string" && LETTER_RE.test(letters[k])) state.letters[k] = letters[k];
    }
    state.config.letters = clone(state.letters);
  }

  function letterOf(party) {
    const chosen = state.config.letters && state.config.letters[party];
    return (typeof chosen === "string" && LETTER_RE.test(chosen.trim().toUpperCase())) ? chosen.trim().toUpperCase() : state.letters[party];
  }

  function letterField(party, disabled) {
    const v = (state.config.letters && state.config.letters[party]) || "";
    return `<input type="text" id="letter-${party}" class="form-control mono-input ag-letter" data-party="${party}" value="${esc(v)}"
      maxlength="1" style="width:4em;text-transform:uppercase" aria-label="Letter" ${disabled ? "disabled" : ""} />`;
  }

  function bindLetter(el) {
    el.addEventListener("input", () => {
      el.value = el.value.toUpperCase().replace(/[^A-Z]/g, "").slice(0, 1);
      state.config.letters = state.config.letters || {};
      state.config.letters[el.dataset.party] = el.value;
      state.saved = false;
      renderSummary();
    });
  }

  function agentDisplayName(letter) {
    const cfg = state.config.agents && state.config.agents[letter];
    const fromCfg = cfg && typeof cfg.name === "string" && cfg.name.trim();
    return fromCfg || (state.names && state.names[letter]) || AGENT_META[letter].defaultName;
  }

  function mergeConfig(base, incoming, isExisting = false) {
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
      if (incoming.github && typeof incoming.github === "object"
          && (incoming.github.method === "gh" || incoming.github.method === "connector")) {
        out.github = {
          method: incoming.github.method,
          repo: String(incoming.github.repo || "").trim(),
        };
      } else if (isExisting) {
        delete out.github;
      } else if (!out.github) {
        out.github = { method: "gh", repo: "" };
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
      if (isExisting) {
        delete out.github;
      } else if (!out.github) {
        out.github = { method: "gh", repo: "" };
      }
    }
    out.letters = clone(state.letters);   // the bus's current letters; edits in Step 2 go here
    return out;
  }

  function hydrateGithubFromConfig(cfg) {
    const gh = cfg && cfg.github && typeof cfg.github === "object" ? cfg.github : null;
    if (gh && (gh.method === "gh" || gh.method === "connector")) {
      state.github.mode = gh.method;
      state.github.repo = String(gh.repo || "").trim();
    } else {
      state.github.mode = "none";
      state.github.repo = "";
    }
    state.github.repoResult = null;
    const drawer = $("gh-connector-drawer");
    if (drawer) drawer.open = state.github.mode === "connector";
  }

  function syncGithubConfig() {
    if (state.github.mode === "gh" || state.github.mode === "connector") {
      state.config.github = {
        method: state.github.mode,
        repo: String(state.github.repo || "").trim(),
      };
    } else {
      delete state.config.github;
    }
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

    const letterOwners = new Map([["D", "the dispatcher"]]);
    for (const party of ["R", ...AGENT_ORDER]) {
      if (party !== "R" && !agents[party]) continue;
      const raw = String((data && data.letters && data.letters[party]) || "").trim().toUpperCase();
      if (!raw) continue;
      const who = party === "R" ? "your letter" : `${(agents[party] && agents[party].name) || AGENT_META[party].defaultName}'s letter`;
      if (!LETTER_RE.test(raw)) errors.push(`${who} must be one letter from A to Z`);
      else if (letterOwners.has(raw)) errors.push(`${who} is the same as ${letterOwners.get(raw)}'s`);
      else letterOwners.set(raw, who.replace(/'s letter$/, "").replace("your letter", "yours"));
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
        const nm = e.match(/^agent\s+([A-Z])'s\s+name\b/i);
        if (nm) {
          const letter = nm[1].toUpperCase();
          return { field: `agents.${letter}.name`, letter, message: e };
        }
        const m = e.match(/^([A-Z]):\s*(.*)$/);
        const letter = m ? m[1] : "";
        let field = "";
        if (letter) {
          const msgLow = m[2].toLowerCase();
          if (msgLow.includes("folder") || msgLow.includes("cwd")) field = `agents.${letter}.cwd`;
          else if (msgLow.includes("branch")) field = `agents.${letter}.branch`;
          else if (msgLow.includes("command") || msgLow.includes("executable") || msgLow.includes("prompt")) field = `agents.${letter}.cmd`;
          else field = `agents.${letter}`;
        } else if (low.includes("github")) {
          field = "github";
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
    if (data && data.github !== undefined && data.github !== null) {
      if (typeof data.github !== "object" || !["gh", "connector"].includes(data.github.method)) {
        errors.push("github.method must be 'gh' or 'connector'.");
      }
    }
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
    const ownerLetter = $("owner-letter-slot");
    if (ownerLetter) {
      ownerLetter.innerHTML = letterField("R", namesReadOnly);
      ownerLetter.querySelectorAll(".ag-letter").forEach((el) => bindLetter(el));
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
        : "One word, 2–20 chars (letters, digits, <code>-</code> or <code>_</code>), starting with a letter. Unique across all crew members.";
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
        const tag = m.experimental ? " · experimental" : "";
        return `<button type="button" class="btn btn-ghost btn-sm ag-add-btn" data-add="${l}"><span style="color:${m.color}">${m.icon}</span> + Add ${esc(label)} (${esc(letterOf(l))})${tag}</button>`;
      }).join("");
      addBar.querySelectorAll(".ag-add-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
          const l = btn.dataset.add;
          const preset = clone(AGENT_META[l].preset);
          preset.name = state.names[l] || AGENT_META[l].defaultName;
          if (state.starterFolder) preset.cwd = state.starterFolder;
          state.config.agents[l] = preset;
          state.saved = false;
          state.validation = null;
          renderStep2();
          renderSummary();
        });
      });
    } else {
      addBar.innerHTML = `<span class="token-pill ok">✓ All ${AGENT_ORDER.length} agents in roster</span>`;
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
                  <div class="agent-title-text"><span id="agent-title-${letter}">${esc(dispName)}</span> <span style="color:var(--text-muted);font-family:var(--font-mono);font-size:12px">(${esc(letterOf(letter))})</span></div>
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
                  <label class="form-label" for="letter-${letter}">Letter</label>
                  ${letterField(letter, namesReadOnly)}
                  <span class="field-hint">Numbers its messages (${esc(letterOf(letter))}1) and names it in bus commands. Any letter but D.</span>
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
                  <input type="number" id="maxruns-${letter}" class="form-control ag-maxruns" data-agent="${letter}" min="0" max="60" title="0 = unlimited" value="${cfg.max_runs_per_hour}" ${disabledAttr} />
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
    container.querySelectorAll(".ag-letter").forEach((el) => bindLetter(el));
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
        const runs = Number.parseInt(el.value, 10);
        state.config.agents[el.dataset.agent].max_runs_per_hour = Math.max(0, Number.isFinite(runs) ? runs : 12);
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
    renderGithubAccess();
    renderStarterFolder();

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
  async function renderTools(force = false) {
    if (!api() || !api().get_tools) return;
    const res = await api().get_tools(Boolean(force));
    const tools = Array.isArray(res && res.tools) ? res.tools : [];
    const prevGhInstalling = Boolean(state.toolsByKey.gh && (state.toolsByKey.gh.installing || state.toolsByKey.gh.signingIn));
    state.toolsByKey = {};
    tools.forEach((t) => { state.toolsByKey[t.key] = t; });
    const list = $("tools-list");
    if (list) {
      // Signed in, signing in, not signed in, or just Installed when LatchCrew can't tell (signedIn null).
      const pill = (t) => {
        if (!t.installed) return `<span class="token-pill warn">${t.installing ? "Installing…" : "Not installed"}</span>`;
        if (t.canSignIn && t.signingIn) return `<span class="token-pill warn">Signing in…</span>`;
        if (t.canSignIn && t.signedIn === true) return `<span class="token-pill ok">✓ Signed in</span>`;
        if (t.canSignIn && t.signedIn === false) return `<span class="token-pill warn">Installed · not signed in</span>`;
        return `<span class="token-pill ok">✓ Installed</span>`;
      };
      const row = (t) => `
        <div class="tool-row">
          <span>${esc(t.label)}</span>
          ${pill(t)}
          <span class="tool-actions">${t.installed
            ? (t.canSignIn && !t.signingIn ? `<button type="button" class="btn btn-ghost btn-sm" data-sign-in="${t.key}"${t.signedIn ? ' title="Sign in again or switch account"' : ""}>${t.signedIn ? "Re-sign in" : "Sign in"}</button>` : "")
            : t.installing ? "" : `<button type="button" class="btn btn-ghost btn-sm" data-install="${t.key}">Install</button>`}</span>
        </div>`;
      // Required: Python, Git, GitHub CLI and the agents until one is installed. Optional: the rest.
      const group = (name, title, note) => {
        const items = tools.filter((t) => (t.group || "required") === name);
        return items.length ? `<div class="tools-group"><div class="tools-group-title">${title}<span>${note}</span></div>${items.map(row).join("")}</div>` : "";
      };
      list.innerHTML = group("required", "Required", "Setup needs these, and at least one agent.")
        + group("optional", "Optional", "Other agents, and experimental ones. Install any time.");
      list.querySelectorAll("[data-install], [data-sign-in]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const out = btn.dataset.install ? await api().install_tool(btn.dataset.install) : await api().sign_in_tool(btn.dataset.signIn);
          if (out && out.message) showToast(out.message, !out.ok);
          await renderTools();   // shows Installing… or Signing in… and keeps checking until the window closes
          if (btn.dataset.install) {
            if (btn.dataset.install === "gh") await refreshGithubAccess();
          }
        });
      });
    }
    tools.filter((t) => t.notice).forEach((t) => showToast(t.notice.message, !t.notice.ok));
    if (prevGhInstalling && !(state.toolsByKey.gh && (state.toolsByKey.gh.installing || state.toolsByKey.gh.signingIn))) {
      await refreshGithubAccess();
    } else {
      renderGithubAccess();
    }
    // While an install or sign-in window is open, check every few seconds so the row updates by itself.
    clearTimeout(toolsTimer);
    if (tools.some((t) => t.installing || t.signingIn)) toolsTimer = setTimeout(renderTools, 3000);
  }

  // ---- GitHub Access (gh default + Advanced unverified connector + non-blocking local-only) ----
  function effectiveGithubAccess() {
    if (state.github.access) return state.github.access;
    const ghTool = state.toolsByKey.gh;
    if (ghTool) {
      return {
        installed: Boolean(ghTool.installed),
        ok: false,
        login: "",
        message: ghTool.installed
          ? "GitHub CLI is installed. Press Refresh or Sign in to check your account."
          : "GitHub CLI (gh) is not installed yet.",
        apiSupported: Boolean(api() && api().get_github_access),
      };
    }
    return null;
  }

  function setGithubMode(mode) {
    if (state.mode === "reuse") return;
    const normalized = (mode === "gh" || mode === "connector") ? mode : "none";
    state.github.mode = normalized;
    if (normalized !== "gh") state.github.repoResult = null;
    syncGithubConfig();
    state.saved = false;
    state.validation = null;
    const drawer = $("gh-connector-drawer");
    if (drawer) drawer.open = normalized === "connector";
    renderGithubAccess();
    renderSummary();
    if (state.step === 3) renderStep3();
  }

  async function refreshGithubAccess() {
    const gh = state.github;
    if (!api() || !api().get_github_access) {
      const ghTool = state.toolsByKey.gh;
      gh.access = {
        installed: Boolean(ghTool && ghTool.installed),
        ok: false,
        login: "",
        message: ghTool && ghTool.installed
          ? "GitHub CLI is installed. Account check is unavailable until backend support is loaded."
          : "GitHub CLI (gh) was not detected.",
        apiSupported: false,
      };
      renderGithubAccess();
      renderSummary();
      if (state.step === 3) renderStep3();
      return;
    }
    gh.checkingAccess = true;
    renderGithubAccess();
    try {
      const res = await api().get_github_access();
      gh.access = {
        installed: Boolean(res && res.installed),
        ok: Boolean(res && res.ok),
        login: String((res && res.login) || "").trim(),
        message: String((res && res.message) || "").trim(),
        apiSupported: true,
      };
    } catch (err) {
      gh.access = {
        installed: Boolean(state.toolsByKey.gh && state.toolsByKey.gh.installed),
        ok: false,
        login: "",
        message: `Could not check GitHub CLI status: ${err}`,
        apiSupported: true,
      };
    } finally {
      gh.checkingAccess = false;
    }
    renderGithubAccess();
    renderSummary();
    if (state.step === 3) renderStep3();
  }

  async function runGithubRepoCheck() {
    if (state.github.mode !== "gh") return;
    const repo = String(state.github.repo || "").trim();
    if (!repo) {
      state.github.repoResult = {
        ok: false,
        repo: "",
        readable: false,
        writable: null,
        message: "Enter owner/repo or a GitHub URL to verify access, or leave blank if you don't have a GitHub repository yet.",
        missingRepo: true,
      };
      renderGithubAccess();
      return;
    }
    if (!api() || !api().check_github_repo) {
      state.github.repoResult = {
        ok: false,
        repo,
        readable: false,
        writable: null,
        message: "Read-only repository check is not available in this build yet.",
      };
      renderGithubAccess();
      return;
    }
    state.github.checkingRepo = true;
    renderGithubAccess();
    try {
      const res = await api().check_github_repo(repo);
      state.github.repoResult = {
        ok: Boolean(res && res.ok),
        repo: String((res && res.repo) || repo),
        readable: Boolean(res && res.readable),
        writable: res && typeof res.writable === "boolean" ? res.writable : null,
        message: String((res && res.message) || "").trim(),
      };
    } catch (err) {
      state.github.repoResult = {
        ok: false,
        repo,
        readable: false,
        writable: null,
        message: `Repository check failed: ${err}`,
      };
    } finally {
      state.github.checkingRepo = false;
    }
    renderGithubAccess();
    renderSummary();
    if (state.step === 3) renderStep3();
  }

  function renderGithubAccess() {
    const card = $("github-access-card");
    if (!card) return;
    const isReuse = state.mode === "reuse";
    const mode = state.github.mode;
    const access = effectiveGithubAccess();
    const ghTool = state.toolsByKey.gh;
    const gitTool = state.toolsByKey.git;
    const ghInstalling = Boolean(ghTool && ghTool.installing);

    // Radio selection & cards
    const rGh = $("gh-mode-gh");
    const rNone = $("gh-mode-none");
    if (rGh) { rGh.checked = mode === "gh"; rGh.disabled = isReuse; }
    if (rNone) { rNone.checked = mode === "none"; rNone.disabled = isReuse; }
    const cardGh = $("gh-mode-card-gh");
    const cardNone = $("gh-mode-card-none");
    if (cardGh) cardGh.classList.toggle("selected", mode === "gh");
    if (cardNone) cardNone.classList.toggle("selected", mode === "none");

    // Panels
    const ghPanel = $("gh-panel");
    const localPanel = $("gh-local-panel");
    if (ghPanel) ghPanel.hidden = mode !== "gh";
    if (localPanel) localPanel.hidden = mode !== "none";

    // Header status pill
    const pill = $("gh-status-pill");
    if (pill) {
      if (mode === "none") {
        pill.className = "token-pill neutral";
        pill.textContent = "Local-only";
      } else if (mode === "connector") {
        pill.className = "token-pill warn";
        pill.textContent = "⚠ Connector · Unverified";
      } else if (state.github.checkingAccess) {
        pill.className = "token-pill neutral";
        pill.textContent = "Checking…";
      } else if (ghInstalling) {
        pill.className = "token-pill warn";
        pill.textContent = "Installing gh…";
      } else if (access && access.installed && access.ok) {
        pill.className = "token-pill ok";
        pill.textContent = access.login ? `✓ @${access.login}` : "✓ Signed in";
      } else if (access && access.installed) {
        pill.className = "token-pill warn";
        pill.textContent = "Not signed in";
      } else {
        pill.className = "token-pill warn";
        pill.textContent = "gh not installed";
      }
    }

    // gh status banner
    const banner = $("gh-access-banner");
    if (banner) {
      const dis = isReuse ? "disabled" : "";
      if (state.github.checkingAccess) {
        banner.className = "detect-banner";
        banner.innerHTML = "Checking GitHub CLI (<code>gh</code>) installation and signed-in account…";
      } else if (ghInstalling) {
        banner.className = "detect-banner warn";
        banner.innerHTML = `
          <div><strong>Installing GitHub CLI (<code>gh</code>) in a separate window…</strong></div>
          <div class="gh-banner-sub">Accept any Windows prompt in that window. Setup will automatically re-check when it closes.</div>
        `;
      } else if (!access || !access.installed) {
        const msg = (access && access.message) || "GitHub CLI (gh) is not installed on this PC.";
        banner.className = "detect-banner warn";
        banner.innerHTML = `
          <div><strong>GitHub CLI (<code>gh</code>) not found.</strong> ${esc(msg)}</div>
          <div class="gh-banner-sub">Install <code>gh</code> via Windows Package Manager, or install manually from <code>cli.github.com</code> and press Refresh. You can also skip GitHub and work locally.</div>
          <div class="gh-inline-actions">
            <button type="button" class="btn btn-primary btn-sm" id="btn-gh-install" ${dis}>Install GitHub CLI</button>
            <button type="button" class="btn btn-ghost btn-sm" id="btn-gh-skip-missing" ${dis}>Skip GitHub (Local-only)</button>
          </div>
        `;
      } else if (!access.ok) {
        const msg = access.message || "GitHub CLI is installed, but no account is signed in (or sign-in expired).";
        banner.className = "detect-banner warn";
        banner.innerHTML = `
          <div><strong>GitHub CLI installed — sign in required.</strong> ${esc(msg)}</div>
          <div class="gh-banner-sub">Sign in runs <code>gh auth login</code> in its own window. Setup checks your account automatically when you return.</div>
          <div class="gh-inline-actions">
            <button type="button" class="btn btn-primary btn-sm" id="btn-gh-signin" ${dis}>Sign in to GitHub</button>
            <button type="button" class="btn btn-ghost btn-sm" id="btn-gh-skip-auth" ${dis}>Skip GitHub (Local-only)</button>
          </div>
        `;
      } else {
        const who = access.login ? `<strong>@${esc(access.login)}</strong>` : "your GitHub account";
        const redundant = access.login && access.message && access.message.toLowerCase().includes(`@${access.login.toLowerCase()}`);
        const extra = (access.message && !redundant) ? ` · ${esc(access.message)}` : "";
        banner.className = "detect-banner ok";
        banner.innerHTML = `
          <div class="gh-banner-row">
            <div><strong>GitHub CLI ready:</strong> signed in as ${who}${extra}</div>
            <button type="button" class="btn btn-ghost btn-sm" id="btn-gh-signin" ${dis}>Re-sign in</button>
          </div>
        `;
      }

      const btnInstall = $("btn-gh-install");
      if (btnInstall) {
        btnInstall.addEventListener("click", async () => {
          if (!api() || !api().install_tool) {
            showToast("Installing tools requires the desktop app window.", true);
            return;
          }
          const out = await api().install_tool("gh");
          if (out && out.message) showToast(out.message, !out.ok);
          await renderTools();
          await refreshGithubAccess();
        });
      }
      const btnSignin = $("btn-gh-signin");
      if (btnSignin) {
        btnSignin.addEventListener("click", async () => {
          if (!api() || !api().sign_in_tool) {
            showToast("Sign-in requires the desktop app window.", true);
            return;
          }
          const out = await api().sign_in_tool("gh");
          if (out && out.message) showToast(out.message, !out.ok);
        });
      }
      const btnSkipMissing = $("btn-gh-skip-missing");
      if (btnSkipMissing) btnSkipMissing.addEventListener("click", () => setGithubMode("none"));
      const btnSkipAuth = $("btn-gh-skip-auth");
      if (btnSkipAuth) btnSkipAuth.addEventListener("click", () => setGithubMode("none"));
    }

    // Missing Git notice inside gh panel
    const gitNotice = $("gh-git-notice");
    if (gitNotice) {
      gitNotice.hidden = !(gitTool && !gitTool.installed && !gitTool.installing);
    }

    // Repo input & check button
    const repoInput = $("gh-repo-input");
    if (repoInput) {
      if (repoInput.value !== state.github.repo) repoInput.value = state.github.repo;
      repoInput.disabled = isReuse;
    }
    const btnCheckRepo = $("btn-gh-check-repo");
    if (btnCheckRepo) {
      btnCheckRepo.disabled = state.github.checkingRepo;
      btnCheckRepo.textContent = state.github.checkingRepo ? "Checking…" : "Check access";
    }

    // Repo check readout
    const repoBox = $("gh-repo-result");
    if (repoBox) {
      const r = state.github.repoResult;
      if (!r) {
        repoBox.hidden = true;
        repoBox.innerHTML = "";
      } else {
        repoBox.hidden = false;
        const readPill = r.readable
          ? `<span class="token-pill ok">✓ Read access</span>`
          : `<span class="token-pill err">✕ No read access</span>`;
        let writePill = `<span class="token-pill neutral">• Write unknown</span>`;
        if (r.writable === true) writePill = `<span class="token-pill ok">✓ Write reported</span>`;
        else if (r.writable === false) writePill = `<span class="token-pill warn">✕ Read-only (no write)</span>`;

        const healthy = r.ok && r.readable && r.writable !== false;
        repoBox.className = "gh-repo-result " + (r.missingRepo ? "neutral" : (healthy ? "ok" : "warn"));
        const dis = isReuse ? "disabled" : "";
        const recovery = (!r.missingRepo && !healthy) ? `
          <div class="gh-inline-actions" style="margin-top:8px">
            <button type="button" class="btn btn-ghost btn-sm" id="btn-gh-repo-resignin" ${dis}>Re-sign in (gh)</button>
            <button type="button" class="btn btn-ghost btn-sm" id="btn-gh-repo-use-connector" ${dis}>Try Existing Connector (Unverified)</button>
            <button type="button" class="btn btn-ghost btn-sm" id="btn-gh-repo-local" ${dis}>Continue Local-only</button>
          </div>
        ` : "";
        repoBox.innerHTML = r.missingRepo
          ? `<div>${esc(r.message)}</div>`
          : `
            <div class="gh-repo-result-head">
              <span class="mono-text"><strong>${esc(r.repo || state.github.repo)}</strong></span>
              <span class="gh-repo-pills">${readPill}${writePill}</span>
            </div>
            ${r.message ? `<div class="gh-repo-msg">${esc(r.message)}</div>` : ""}
            ${recovery}
          `;
        const bResign = $("btn-gh-repo-resignin");
        if (bResign) {
          bResign.addEventListener("click", async () => {
            if (api() && api().sign_in_tool) {
              const out = await api().sign_in_tool("gh");
              if (out && out.message) showToast(out.message, !out.ok);
            }
          });
        }
        const bConn = $("btn-gh-repo-use-connector");
        if (bConn) bConn.addEventListener("click", () => setGithubMode("connector"));
        const bLoc = $("btn-gh-repo-local");
        if (bLoc) bLoc.addEventListener("click", () => setGithubMode("none"));
      }
    }

    // Local-only button
    const btnEnableGh = $("btn-gh-enable-from-local");
    if (btnEnableGh) btnEnableGh.disabled = isReuse;

    // Advanced Connector drawer
    const connInactive = $("gh-connector-inactive");
    const connActive = $("gh-connector-active");
    const btnUseConn = $("btn-gh-use-connector");
    const connRepo = $("gh-connector-repo-input");
    const btnToGh = $("btn-gh-switch-to-gh");
    const btnToLocal = $("btn-gh-switch-to-local");
    if (connInactive) connInactive.hidden = mode === "connector";
    if (connActive) connActive.hidden = mode !== "connector";
    if (btnUseConn) btnUseConn.disabled = isReuse;
    if (connRepo) {
      if (connRepo.value !== state.github.repo) connRepo.value = state.github.repo;
      connRepo.disabled = isReuse;
    }
    if (btnToGh) btnToGh.disabled = isReuse;
    if (btnToLocal) btnToLocal.disabled = isReuse;
  }

  // ---- Starting Repository (separate from GitHub Access; explicit open/clone/create via prepare_starting_repository) ----
  function setStarterMode(mode) {
    if (state.mode === "reuse") return;
    state.starterMode = ["open", "clone", "create"].includes(mode) ? mode : "open";
    if (state.starterMode === "clone" && !state.starterRepo && state.github.repo) {
      state.starterRepo = state.github.repo;
    }
    state.starterResult = null;
    renderStarterFolder();
  }

  function applyStarterFolder(overwriteAll, silentIfEmpty = false) {
    if (state.mode === "reuse") return 0;
    const path = String(state.starterFolder || "").trim();
    if (!path) {
      if (!silentIfEmpty) showToast("Choose or prepare a starting folder first.", true);
      return 0;
    }
    const letters = configuredLetters();
    if (!letters.length) {
      if (!silentIfEmpty) showToast("Starter folder saved — new agents you add below will use it automatically.", false);
      renderStarterFolder();
      return 0;
    }
    let updated = 0;
    for (const l of letters) {
      const cfg = state.config.agents[l];
      if (!cfg) continue;
      if (overwriteAll || !String(cfg.cwd || "").trim()) {
        cfg.cwd = path;
        updated += 1;
      }
    }
    if (updated > 0) {
      state.saved = false;
      state.validation = null;
      showToast(`Applied folder to ${updated} agent${updated === 1 ? "" : "s"}.`, false);
      renderStep2();
      renderSummary();
    } else if (!silentIfEmpty) {
      showToast("All configured agents already have a working folder. Use 'Apply to all agents' to replace them.", false);
    }
    return updated;
  }

  async function runStarterRepository() {
    if (state.mode === "reuse" || state.starterBusy) return;
    const mode = state.starterMode;
    const folder = String(state.starterFolder || "").trim();
    const repo = mode === "clone" ? String(state.starterRepo || "").trim() : "";

    if (!folder) {
      state.starterResult = { ok: false, path: "", repo: "", hasCommit: null, message: "Enter or browse to a full folder path first." };
      renderStarterFolder();
      return;
    }
    if (mode === "clone" && !repo) {
      state.starterResult = { ok: false, path: "", repo: "", hasCommit: null, message: "Enter a GitHub repository (owner/repo or URL) to clone." };
      renderStarterFolder();
      return;
    }

    state.starterBusy = true;
    renderStarterFolder();
    let res = null;
    try {
      if (api() && api().prepare_starting_repository) {
        res = await api().prepare_starting_repository(mode, folder, repo);
      } else if (mode === "create" && api() && api().prepare_folder) {
        const out = await api().prepare_folder(folder, "workspace", true);
        res = { ok: Boolean(out && out.ok), path: (out && out.path) || folder, repo: "", hasCommit: false, message: (out && out.message) || "" };
      } else if (mode === "open" && api() && api().describe_folder) {
        const info = await api().describe_folder(folder);
        res = info && info.exists
          ? { ok: true, path: folder, repo: "", hasCommit: null, message: info.git ? "Existing Git folder ready." : "Existing local folder ready." }
          : { ok: false, path: "", repo: "", hasCommit: null, message: "That working folder could not be found." };
      } else {
        res = { ok: false, path: "", repo: "", hasCommit: null, message: "Starting repository action is not available in this build yet." };
      }
    } catch (err) {
      res = { ok: false, path: "", repo: "", hasCommit: null, message: `Could not prepare repository: ${err}` };
    } finally {
      state.starterBusy = false;
    }

    state.starterResult = {
      ok: Boolean(res && res.ok),
      path: String((res && res.path) || ""),
      repo: String((res && res.repo) || "").trim(),
      hasCommit: res && typeof res.hasCommit === "boolean" ? res.hasCommit : null,
      message: String((res && res.message) || "").trim(),
    };

    if (state.starterResult.message) showToast(state.starterResult.message, !state.starterResult.ok);

    if (state.starterResult.ok && state.starterResult.path) {
      state.starterFolder = state.starterResult.path;
      if (state.starterResult.repo && !state.github.repo) {
        state.github.repo = state.starterResult.repo;
        syncGithubConfig();
        renderGithubAccess();
      }
      applyStarterFolder(false, true);
    }
    renderStarterFolder();
    renderSummary();
  }

  function renderStarterFolder() {
    const card = $("starter-folder-card");
    if (!card) return;
    const isReuse = state.mode === "reuse";
    const mode = state.starterMode;

    for (const m of ["open", "clone", "create"]) {
      const radio = $(`starter-mode-${m}`);
      const pill = $(`starter-mode-pill-${m}`);
      if (radio) { radio.checked = mode === m; radio.disabled = isReuse || state.starterBusy; }
      if (pill) pill.classList.toggle("selected", mode === m);
    }

    const repoField = $("starter-repo-field");
    const repoInput = $("starter-repo-input");
    if (repoField) repoField.hidden = mode !== "clone";
    if (repoInput) {
      if (repoInput.value !== state.starterRepo) repoInput.value = state.starterRepo;
      repoInput.disabled = isReuse || state.starterBusy;
    }

    const folderLabel = $("starter-folder-label");
    const input = $("starter-folder-input");
    const btnBrowse = $("btn-starter-browse");
    const btnRun = $("btn-starter-run");
    const btnBlank = $("btn-starter-apply-blank");
    const btnAll = $("btn-starter-apply-all");
    const note = $("starter-folder-note");
    const status = $("starter-folder-status");
    const resultBox = $("starter-repo-result");

    const modeCopy = {
      open: {
        label: "Existing Checkout Folder",
        placeholder: "C:\\Users\\you\\Projects\\my-repo",
        button: state.starterBusy ? "Checking…" : "Open checkout",
        note: "Select an existing local Git checkout. Setup detects its origin remote and fills blank agent folders.",
      },
      clone: {
        label: "Destination Folder (new or empty)",
        placeholder: "C:\\Users\\you\\Projects\\my-repo",
        button: state.starterBusy ? "Cloning…" : "Clone repository",
        note: "Clones with GitHub CLI (gh) into a new or empty folder only when you press Clone repository.",
      },
      create: {
        label: "New Local Repository Folder (new or empty)",
        placeholder: "C:\\Users\\you\\Projects\\new-project",
        button: state.starterBusy ? "Creating…" : "Create repository",
        note: "Initializes a local Git repository (main branch) without inventing a Git commit identity.",
      },
    }[mode];

    if (folderLabel) folderLabel.textContent = modeCopy.label;
    if (input) {
      if (input.value !== state.starterFolder) input.value = state.starterFolder;
      input.placeholder = modeCopy.placeholder;
      input.disabled = isReuse || state.starterBusy;
    }
    if (btnBrowse) btnBrowse.disabled = isReuse || state.starterBusy;
    if (btnRun) {
      btnRun.disabled = isReuse || state.starterBusy;
      btnRun.textContent = modeCopy.button;
    }
    const hasPath = Boolean(String(state.starterFolder || "").trim());
    if (btnBlank) btnBlank.disabled = isReuse || state.starterBusy || !hasPath;
    if (btnAll) btnAll.disabled = isReuse || state.starterBusy || !hasPath;
    if (note) note.textContent = modeCopy.note;

    const r = state.starterResult;
    if (status) {
      if (state.starterBusy) {
        status.textContent = mode === "clone" ? "Cloning…" : "Preparing…";
      } else if (r && r.ok) {
        status.textContent = r.hasCommit === false ? "✓ Repo ready (no commits yet)" : "✓ Checkout ready";
      } else if (r && !r.ok) {
        status.textContent = "Needs attention";
      } else {
        status.textContent = "Optional · open, clone, or create a local repo";
      }
    }

    if (resultBox) {
      if (!r) {
        resultBox.hidden = true;
        resultBox.innerHTML = "";
      } else {
        resultBox.hidden = false;
        resultBox.className = "gh-repo-result " + (r.ok ? "ok" : "warn");
        const pills = [];
        if (r.ok && r.repo) pills.push(`<span class="token-pill neutral">${esc(r.repo)}</span>`);
        if (r.ok && r.hasCommit === true) pills.push(`<span class="token-pill ok">✓ Has commits</span>`);
        if (r.ok && r.hasCommit === false) pills.push(`<span class="token-pill warn">No commits yet</span>`);
        const unbornHint = (r.ok && r.hasCommit === false)
          ? `<div class="gh-banner-sub">Setup stays usable with no commits yet. Add your first commit before creating linked agent worktrees.</div>`
          : "";
        resultBox.innerHTML = `
          <div class="gh-repo-result-head">
            <span class="mono-text"><strong>${esc(r.path || state.starterFolder || "Starting repository")}</strong></span>
            ${pills.length ? `<span class="gh-repo-pills">${pills.join("")}</span>` : ""}
          </div>
          ${r.message ? `<div class="gh-repo-msg">${esc(r.message)}</div>` : ""}
          ${unbornHint}
        `;
      }
    }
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
            const branchFix = e.letter && /not on the configured Git branch/i.test(e.message)
              ? `<button type="button" class="val-jump" data-worktree="${esc(e.letter)}">Make worktree</button>` : "";
            return `<li class="val-err"><span>• ${esc(e.message)}</span>${branchFix}<button type="button" class="val-jump" data-jump="${targetStep}">Fix in Step ${targetStep}</button></li>`;
          }).join("")}
          ${warns.map((w) => `<li class="val-warn"><span>⚠ ${esc(w)}</span></li>`).join("")}
        </ul>
      `;
      box.querySelectorAll("[data-jump]").forEach((btn) => {
        btn.addEventListener("click", () => goToStep(Number(btn.dataset.jump)));
      });
      // An agent whose branch has no folder: make a worktree on it next to the repository, like the project picker.
      box.querySelectorAll("[data-worktree]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const letter = btn.dataset.worktree;
          const cfg = state.config.agents && state.config.agents[letter];
          if (!cfg || !api() || !api().make_agent_worktree) return;
          btn.disabled = true;
          const out = await api().make_agent_worktree(cfg.cwd, cfg.branch, agentDisplayName(letter));
          if (out && out.ok && out.cwd) { cfg.cwd = out.cwd; state.saved = false; }
          showToast((out && out.message) || "", !(out && out.ok));
          await runValidation();
        });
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

    const safetyGh = $("safety-github-text");
    if (safetyGh) {
      const ghMode = state.github.mode;
      const access = effectiveGithubAccess();
      if (ghMode === "none") {
        safetyGh.innerHTML = "GitHub access: <strong>Local-only</strong> (no GitHub provider saved; non-blocking).";
      } else if (ghMode === "connector") {
        safetyGh.innerHTML = "GitHub access: <strong>Existing connector (Unverified in Setup)</strong>. Saved as explicit preference without launching agents; switch to <code>gh</code> in Step 2 if needed.";
      } else if (access && access.installed && access.ok) {
        const who = access.login ? `<code>@${esc(access.login)}</code>` : "signed-in account";
        safetyGh.innerHTML = `GitHub access: <strong>GitHub CLI (<code>gh</code>)</strong> ready as ${who}.`;
      } else if (access && access.installed) {
        safetyGh.innerHTML = "GitHub access: <strong>GitHub CLI (<code>gh</code>)</strong> selected, not signed in yet (non-blocking — you can save now and sign in later).";
      } else {
        safetyGh.innerHTML = "GitHub access: <strong>GitHub CLI (<code>gh</code>)</strong> selected, not installed yet (non-blocking — you can save now and work locally or install later).";
      }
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

    const sumGithub = $("sum-github");
    const ghMode = state.github.mode;
    const ghAccess = effectiveGithubAccess();
    const ghTool = state.toolsByKey.gh;
    const ghInstalling = Boolean(ghTool && ghTool.installing);
    if (sumGithub) {
      if (ghMode === "none") {
        sumGithub.textContent = "Local-only (no GitHub)";
        sumGithub.style.color = "";
      } else if (ghMode === "connector") {
        const repoSuffix = state.github.repo ? ` · ${state.github.repo}` : "";
        sumGithub.textContent = `Existing connector (Unverified)${repoSuffix}`;
        sumGithub.style.color = "var(--warn-gold)";
      } else if (ghInstalling) {
        sumGithub.textContent = "GitHub CLI (installing…)";
        sumGithub.style.color = "var(--warn-gold)";
      } else if (ghAccess && ghAccess.installed && ghAccess.ok) {
        const who = ghAccess.login ? `@${ghAccess.login}` : "signed in";
        sumGithub.textContent = `GitHub CLI (${who})`;
        sumGithub.style.color = "";
      } else if (ghAccess && ghAccess.installed) {
        sumGithub.textContent = "GitHub CLI (not signed in)";
        sumGithub.style.color = "var(--warn-gold)";
      } else if (ghAccess) {
        sumGithub.textContent = "GitHub CLI (not installed)";
        sumGithub.style.color = "var(--warn-gold)";
      } else {
        sumGithub.textContent = "GitHub CLI (recommended)";
        sumGithub.style.color = "";
      }
    }

    const configured = configuredLetters();
    let enabled = 0;
    $("sum-agents").innerHTML = AGENT_ORDER.filter((l) => !AGENT_META[l].experimental || state.config.agents[l]).map((letter) => {
      const meta = AGENT_META[letter];
      const cfg = state.config.agents[letter];
      const dispName = agentDisplayName(letter);
      if (!cfg) {
        return `
          <div class="sum-agent-row" style="opacity:0.55">
            <span><strong style="color:${meta.color}">${meta.icon}</strong> ${esc(dispName)} <span style="color:var(--text-muted)">(${esc(letterOf(letter))})</span></span>
            <span class="sum-agent-status off">Not added</span>
          </div>
        `;
      }
      if (cfg.enabled) enabled += 1;
      return `
        <div class="sum-agent-row">
          <span><strong style="color:${meta.color}">${meta.icon}</strong> ${esc(dispName)} <span style="color:var(--text-muted)">(${esc(letterOf(letter))})</span></span>
          <span class="sum-agent-status ${cfg.enabled ? "on" : "off"}">${cfg.enabled ? esc(cfg.branch || "enabled") : "Disabled"}</span>
        </div>
      `;
    }).join("");
    $("enabled-count-badge").textContent = `${enabled} Enabled`;

    const hasDir = Boolean(state.busDir.trim()) && !state.inspectErrors.length;
    const ownerOk = state.namesLocked || Boolean((state.config.owner || "").trim() && NAME_RE.test(state.config.owner.trim()) && !RESERVED_NAMES.has(state.config.owner.trim().toLowerCase()));
    const valOk = Boolean(state.validation && state.validation.ok) && !state.inspectErrors.length;
    const valFail = Boolean((state.validation && !state.validation.ok) || state.inspectErrors.length);
    let ghPreflight;
    if (ghMode === "none") {
      ghPreflight = { label: "GitHub: Local-only (optional)", st: "ok" };
    } else if (ghMode === "connector") {
      ghPreflight = { label: "GitHub connector: unverified in Setup", st: "warn" };
    } else if (ghAccess && ghAccess.installed && ghAccess.ok) {
      const who = ghAccess.login ? `@${ghAccess.login}` : "signed in";
      const r = state.github.repoResult;
      if (r && !r.missingRepo && r.ok && r.readable && r.writable === true) {
        ghPreflight = { label: `GitHub CLI ready (${who}, write verified)`, st: "ok" };
      } else if (r && !r.missingRepo && (!r.ok || !r.readable || r.writable === false)) {
        ghPreflight = { label: `GitHub CLI (${who}; repo check needs attention)`, st: "warn" };
      } else {
        ghPreflight = { label: `GitHub CLI signed in (${who})`, st: "ok" };
      }
    } else if (ghAccess && ghAccess.installed) {
      ghPreflight = { label: "GitHub CLI not signed in (optional)", st: "pending" };
    } else {
      ghPreflight = { label: "GitHub CLI not installed (optional)", st: "pending" };
    }

    const items = [
      { label: state.inspectErrors.length ? "Existing config malformed" : "Bus folder selected", st: state.inspectErrors.length ? "err" : (hasDir ? "ok" : "pending") },
      { label: ownerOk ? `Display name: ${(state.config.owner || state.names.R || "Locked").trim()}` : "Your display name required", st: ownerOk ? "ok" : "pending" },
      { label: `${configured.length} configured (${enabled} enabled)`, st: enabled > 0 ? "ok" : "pending" },
      ghPreflight,
      { label: valFail ? "Validation needs fixes" : "Config validated", st: valOk ? "ok" : (valFail ? "err" : "pending") },
      { label: state.mode === "reuse" ? "Existing config ready" : "Config saved (backup if existing)", st: (state.saved || (state.mode === "reuse" && valOk)) ? "ok" : "pending" },
    ];
    $("preflight-list").innerHTML = items.map((it) => `
      <li>
        <span class="chk-dot ${it.st}">${it.st === "ok" ? "✓" : (it.st === "err" ? "✕" : (it.st === "warn" ? "!" : "•"))}</span>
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
        // Agents setup moved to the worktree on their branch: keep that in the form, so saving keeps it too.
        Object.entries((res && res.placed) || {}).forEach(([letter, cwd]) => {
          if (state.config.agents && state.config.agents[letter]) { state.config.agents[letter].cwd = cwd; state.saved = false; }
        });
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
          state.config = mergeConfig(DEFAULT_BASE, state.existingConfig, true);
          hydrateGithubFromConfig(state.config);
        } else {
          state.mode = "fresh";
          state.config = mergeConfig(DEFAULT_BASE, null, false);
          hydrateGithubFromConfig(state.config);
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
        if (state.existingConfig) {
          state.config = mergeConfig(DEFAULT_BASE, state.existingConfig, true);
          hydrateGithubFromConfig(state.config);
        }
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
    $("btn-check-tools").addEventListener("click", async () => {
      await renderTools(true);
      await refreshGithubAccess();
    });
    window.addEventListener("focus", () => {
      renderTools();
      refreshGithubAccess();
    });   // back from an install or gh auth login window

    // GitHub Access card events
    const ghModeGh = $("gh-mode-gh");
    if (ghModeGh) ghModeGh.addEventListener("change", () => { if (ghModeGh.checked) setGithubMode("gh"); });
    const ghModeNone = $("gh-mode-none");
    if (ghModeNone) ghModeNone.addEventListener("change", () => { if (ghModeNone.checked) setGithubMode("none"); });
    const btnGhRefresh = $("btn-gh-refresh");
    if (btnGhRefresh) {
      btnGhRefresh.addEventListener("click", async () => {
        await renderTools();
        await refreshGithubAccess();
      });
    }
    const btnGhInstallGit = $("btn-gh-install-git");
    if (btnGhInstallGit) {
      btnGhInstallGit.addEventListener("click", async () => {
        if (!api() || !api().install_tool) {
          showToast("Installing tools requires the desktop app window.", true);
          return;
        }
        const out = await api().install_tool("git");
        if (out && out.message) showToast(out.message, !out.ok);
        await renderTools();
      });
    }
    const ghRepoInput = $("gh-repo-input");
    if (ghRepoInput) {
      ghRepoInput.addEventListener("input", (e) => {
        state.github.repo = e.target.value;
        state.github.repoResult = null;
        syncGithubConfig();
        state.saved = false;
        renderSummary();
      });
      ghRepoInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          runGithubRepoCheck();
        }
      });
    }
    const btnGhCheckRepo = $("btn-gh-check-repo");
    if (btnGhCheckRepo) btnGhCheckRepo.addEventListener("click", () => runGithubRepoCheck());
    const btnGhEnableLocal = $("btn-gh-enable-from-local");
    if (btnGhEnableLocal) btnGhEnableLocal.addEventListener("click", () => setGithubMode("gh"));
    const btnGhUseConnector = $("btn-gh-use-connector");
    if (btnGhUseConnector) btnGhUseConnector.addEventListener("click", () => setGithubMode("connector"));
    const btnGhSwitchGh = $("btn-gh-switch-to-gh");
    if (btnGhSwitchGh) btnGhSwitchGh.addEventListener("click", () => setGithubMode("gh"));
    const btnGhSwitchLocal = $("btn-gh-switch-to-local");
    if (btnGhSwitchLocal) btnGhSwitchLocal.addEventListener("click", () => setGithubMode("none"));
    const ghConnRepo = $("gh-connector-repo-input");
    if (ghConnRepo) {
      ghConnRepo.addEventListener("input", (e) => {
        state.github.repo = e.target.value;
        syncGithubConfig();
        state.saved = false;
        renderSummary();
      });
    }

    // Starting Repository events
    for (const m of ["open", "clone", "create"]) {
      const radio = $(`starter-mode-${m}`);
      if (radio) radio.addEventListener("change", () => { if (radio.checked) setStarterMode(m); });
    }
    const starterRepoInput = $("starter-repo-input");
    if (starterRepoInput) {
      starterRepoInput.addEventListener("input", (e) => {
        state.starterRepo = e.target.value;
        state.starterResult = null;
      });
    }
    const starterInput = $("starter-folder-input");
    if (starterInput) {
      starterInput.addEventListener("input", (e) => {
        state.starterFolder = e.target.value;
        state.starterResult = null;
        renderStarterFolder();
      });
    }
    const btnStarterBrowse = $("btn-starter-browse");
    if (btnStarterBrowse) {
      btnStarterBrowse.addEventListener("click", async () => {
        if (!api() || !api().pick_folder) {
          showToast("Folder picker requires the desktop app window.", true);
          return;
        }
        const res = await api().pick_folder(state.starterFolder || state.busDir || "");
        if (res && res.ok && res.path) {
          state.starterFolder = res.path;
          state.starterResult = null;
          renderStarterFolder();
        }
      });
    }
    const btnStarterRun = $("btn-starter-run");
    if (btnStarterRun) btnStarterRun.addEventListener("click", () => runStarterRepository());
    const btnStarterBlank = $("btn-starter-apply-blank");
    if (btnStarterBlank) btnStarterBlank.addEventListener("click", () => applyStarterFolder(false));
    const btnStarterAll = $("btn-starter-apply-all");
    if (btnStarterAll) btnStarterAll.addEventListener("click", () => applyStarterFolder(true));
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
    const base = payload.defaults ? mergeConfig(DEFAULT_BASE, payload.defaults, false) : mergeConfig(DEFAULT_BASE, null, false);
    if (state.inspectErrors.length) {
      state.mode = "blocked";
      state.config = base;
      hydrateGithubFromConfig(state.config);
    } else if (state.hasExistingConfig && state.existingConfig) {
      state.mode = payload.mode || "replace";
      state.config = mergeConfig(base, state.existingConfig, true);
      hydrateGithubFromConfig(state.config);
    } else {
      state.mode = "fresh";
      state.config = base;
      hydrateGithubFromConfig(state.config);
    }
    if (payload.validation) state.validation = payload.validation;
    if (payload.saved) {
      state.saved = true;
      state.saveReceipt = payload.saveReceipt || { path: `${state.busDir}\\agents.json` };
    }
    await goToStep(window.__STATIC_STEP__ || 1);
  }

  async function boot() {
    if (window.LatchPrefs) await Promise.race([window.LatchPrefs.load(), new Promise((r) => setTimeout(r, 1500))]);
    initTheme();
    wireEvents();
    wireUpdate();
    pollUpdate();
    if (api() && api().get_initial_state) {
      try {
        const init = await api().get_initial_state();
        await hydrateFromPayload(init || {});
        await renderTools();
        await refreshGithubAccess();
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
