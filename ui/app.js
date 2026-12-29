/* LatchCrew Desktop frontend controller (pywebview JS↔Python bridge). */
(() => {
  // Look-and-feel preferences persist in the bus folder via prefs.js (WebView2 forgets localStorage).
  const savePref = (k, v) => { if (window.LatchPrefs) window.LatchPrefs.set(k, v); else localStorage.setItem(k, v); };
  const dropPref = (k) => { if (window.LatchPrefs) window.LatchPrefs.remove(k); else localStorage.removeItem(k); };
  const state = {
    settings: null,           // what Settings shows (get_settings)
    settingsSection: "general",
    localMods: null,          // Settings > Local Mods & Privacy payload
    localModsPreview: null,   // latest preview_local_mods_snapshot payload
    localModsPreviewTab: "brief",
    snap: null,
    allProjectsFor: null,
    filterAgent: "",
    filterKind: "",
    filterTopic: "",
    search: "",
    fullBodies: false,
    showSystemMsgs: false,
    activeWorkTab: "overview",
    flowMode: "flow",
    workView: "overview",
    selectedWorkId: "",
    workSearch: "",
    workStageFilter: "",
    showOlderShipped: false,
    inspectorMode: "item",
    inspComposerKind: "ask",
    inspComposerTo: "",
    inspComposerItemId: "",
    inspComposerPurpose: "",
    visibleWorkIds: [],
    workDetailCache: new Map(),
    workMessageCache: new Map(),
    workDetailPending: new Set(),
    workDetailAttempted: new Set(),
    projectsData: null,
    lastWorkSig: "",
    lastWorkOverviewSig: "",
    lastInspectorSig: "",
    lastMessageFp: "",
    refreshSeq: 0,
    appliedRefreshSeq: 0,
    activeSideTab: "asks",
    activeRunAgent: "A",
    inspectorOpen: false,
    wasRunning: {},
    cmdHistory: [],
    cmdHistIdx: -1,
    pendingReply: null,
    approveCtx: null,
    pendingFullPerm: null,
    updater: null,
    updaterBusy: "",
    updateNotified: "",   // the version the user was already told about this session
    dismissedUpdateKey: "",
    confirmInstallOpen: false,
    expandedThreads: new Set(),
    collapsedThreads: new Set(),
    activeThreadReplyId: "",
    attachments: [],
    composerSending: false,
    composerEnter: "newline",
    threadReplyDraft: { rootId: "", letter: "S", kind: "fyi", text: "", closeIds: [] },
    lastFeedSig: "",
    lastAgentsSig: "",
    lastUsageModalSig: "",
    usageFocusAgent: "",
    lastPartiesSig: "",
    ackedVisibleIds: new Set(),
    pendingVisibleIds: new Set(),
    visibleAckTimer: null,
    feedObserver: null,
    toastTimer: null,
    density: "comfortable",
    richFormat: true,
    ambientParticles: false,
    zenFeed: false,
    splitPct: null,
    runFilterText: "",
    runFilterKind: "all",
    runFollow: true,
    runClearedCounts: {},
    lastRunLogSig: "",
    paletteOpen: false,
    paletteQuery: "",
    paletteIndex: 0,
    paletteItems: [],
    suggestOpen: false,
    suggestIndex: 0,
    suggestItems: [],
    threadsAllCollapsed: false,
  };

  // Fallback display metadata before the first snapshot arrives; overwritten by get_snapshot().parties.
  const PARTY_ORDER = ["A", "S", "G", "P", "X", "L", "R"];
  const AGENT_LETTERS = ["A", "S", "G", "P", "X", "L"];
  const STOCK_AGENTS = ["A", "S", "G"];
  // Agents set up in agents.json (get_snapshot().shownAgents). The others stay out of the main view.
  let shownAgents = STOCK_AGENTS.slice();
  const isShown = (l) => !AGENT_LETTERS.includes(l) || shownAgents.includes(l);
  const PARTY_COLOR_TOKEN = {
    A: "var(--id-alder)",
    S: "var(--id-sable)",
    G: "var(--id-leo)",
    P: "var(--id-copilot)",
    X: "var(--id-grok)",
    L: "var(--id-grok)",
    R: "var(--id-owner)",
    D: "var(--id-system)",
  };
  const AGENT_STYLE = {
    A: { icon: "◆", color: PARTY_COLOR_TOKEN.A, name: "Claude" },
    S: { icon: "▲", color: PARTY_COLOR_TOKEN.S, name: "Codex" },
    G: { icon: "●", color: PARTY_COLOR_TOKEN.G, name: "Gemini" },
    P: { icon: "■", color: PARTY_COLOR_TOKEN.P, name: "Copilot" },
    X: { icon: "✚", color: PARTY_COLOR_TOKEN.X, name: "Grok" },
    L: { icon: "◉", color: PARTY_COLOR_TOKEN.L, name: "Local" },
    R: { icon: "★", color: PARTY_COLOR_TOKEN.R, name: "Owner" },
    D: { icon: "◇", color: PARTY_COLOR_TOKEN.D, name: "Dispatcher" },
  };

  function identityColor(letterOrName, fallback) {
    const raw = String(letterOrName || "").trim();
    const upper = raw.toUpperCase();
    if (PARTY_COLOR_TOKEN[upper]) return PARTY_COLOR_TOKEN[upper];
    if (raw) {
      const low = raw.toLowerCase();
      for (const [letter, meta] of Object.entries(AGENT_STYLE)) {
        if (meta && meta.name && meta.name.toLowerCase() === low && PARTY_COLOR_TOKEN[letter]) {
          return PARTY_COLOR_TOKEN[letter];
        }
      }
    }
    return fallback || "var(--id-system)";
  }

  function syncPartiesFromSnapshot(snap) {
    const src = (snap && snap.parties && typeof snap.parties === "object") ? snap.parties : null;
    if (src) {
      for (const letter of Object.keys(AGENT_STYLE)) {
        const p = src[letter];
        if (p && typeof p === "object") {
          AGENT_STYLE[letter] = {
            icon: p.icon || AGENT_STYLE[letter].icon,
            color: PARTY_COLOR_TOKEN[letter] || p.color || AGENT_STYLE[letter].color,
            name: p.name || AGENT_STYLE[letter].name,
          };
        }
      }
    } else if (snap && Array.isArray(snap.agents)) {
      for (const a of snap.agents) {
        if (a && a.letter && AGENT_STYLE[a.letter]) {
          AGENT_STYLE[a.letter] = {
            icon: a.icon || AGENT_STYLE[a.letter].icon,
            color: PARTY_COLOR_TOKEN[a.letter] || a.color || AGENT_STYLE[a.letter].color,
            name: a.name || AGENT_STYLE[a.letter].name,
          };
        }
      }
    }
    if (snap && Array.isArray(snap.shownAgents)) {
      shownAgents = AGENT_LETTERS.filter((l) => snap.shownAgents.includes(l));
    }
    const sig = [...AGENT_LETTERS, "R", "D"].map((l) => {
      const p = AGENT_STYLE[l];
      return `${l}:${p.name}:${p.color}:${p.icon}`;
    }).join("|") + "|shown:" + shownAgents.join("");
    if (sig !== state.lastPartiesSig) {
      state.lastPartiesSig = sig;
      renderPartiesChrome();
    }
  }

  function renderPartiesChrome() {
    const filterWrap = $("agent-filters");
    if (filterWrap) {
      const validNames = new Set(PARTY_ORDER.filter(isShown).map((l) => AGENT_STYLE[l].name));
      if (state.filterAgent && !validNames.has(state.filterAgent)) {
        state.filterAgent = "";
      }
      const chips = [`<button class="chip${state.filterAgent === "" ? " active" : ""}" data-agent="">All</button>`];
      for (const l of PARTY_ORDER.filter(isShown)) {
        const p = AGENT_STYLE[l];
        const active = state.filterAgent === p.name ? " active" : "";
        chips.push(`<button class="chip${active}" data-agent="${esc(p.name)}"><span style="color:${esc(p.color)}">${esc(p.icon)}</span> ${esc(p.name)}</button>`);
      }
      filterWrap.innerHTML = chips.join("");
    }

    const runTabs = $("run-subtabs");
    if (shownAgents.length && !shownAgents.includes(state.activeRunAgent)) {
      state.activeRunAgent = shownAgents[0];
    }
    if (runTabs) {
      runTabs.innerHTML = shownAgents.map((l) => {
        const p = AGENT_STYLE[l];
        const active = l === state.activeRunAgent ? " active" : "";
        return `<button class="run-pill${active}" data-run="${l}"><span style="color:${esc(p.color)}">${esc(p.icon)}</span> ${esc(p.name)}</button>`;
      }).join("");
    }

    const quickMentions = $("quick-mentions");
    if (quickMentions) {
      quickMentions.innerHTML = shownAgents.map((l) => {
        const p = AGENT_STYLE[l];
        const handle = `@${p.name.toLowerCase()}`;
        return `<button class="quick-chip" data-insert="${esc(handle)} "><span style="color:${esc(p.color)}">${esc(p.icon)}</span> ${esc(handle)}</button>`;
      }).join("");
    }

    const cmdInput = $("cmd-input");
    if (cmdInput) {
      const [first, second] = shownAgents.length ? [shownAgents[0], shownAgents[1] || shownAgents[0]] : ["A", "S"];
      const aLow = AGENT_STYLE[first].name.toLowerCase();
      const sLow = AGENT_STYLE[second].name.toLowerCase();
      cmdInput.placeholder = `Message all · @all wakes everyone · @${sLow} ask · !fyi @${aLow} note · /approve @${sLow} merge PR 42 · /t 6 ${sLow} both · a ; b`;
    }
  }

  // Eastern Time (America/New_York with EST/EDT label) formatters (S187)
  const ET_TIME = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York",
    hour: "numeric",
    minute: "2-digit",
    timeZoneName: "short",
  });
  const ET_TIME_SEC = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York",
    hour: "numeric",
    minute: "2-digit",
    second: "2-digit",
    timeZoneName: "short",
  });
  const ET_DATE_TIME = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZoneName: "short",
  });

  function parseUtcDate(raw) {
    if (!raw) return null;
    const s = String(raw).trim();
    if (!s) return null;
    // Canonical UTC ISO: "2026-12-15T03:00:59Z" or "2026-12-15 03:00:59Z" or "+00:00"
    let iso = s;
    if (/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}/.test(iso)) {
      iso = iso.replace(" ", "T");
    }
    if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/.test(iso)) {
      iso += "Z";
    }
    if (/^\d{2}:\d{2}(:\d{2})?Z?$/.test(iso)) {
      const todayUtc = new Date().toISOString().slice(0, 10);
      iso = `${todayUtc}T${iso.replace(/Z$/, "")}${iso.length <= 6 ? ":00" : ""}Z`;
    }
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? null : d;
  }

  function formatEastern(raw, opts = {}) {
    const d = parseUtcDate(raw);
    if (!d) return String(raw || "");
    if (opts.date) return ET_DATE_TIME.format(d);
    if (opts.seconds) return ET_TIME_SEC.format(d);
    return ET_TIME.format(d);
  }

  function formatRunLineEastern(text) {
    return String(text || "").replace(
      /\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})\b/g,
      (m) => formatEastern(m, { seconds: true })
    );
  }

  function partyInfo(letterOrName) {
    if (!letterOrName) return { icon: "•", color: "#94A3B8", name: "?" };
    if (AGENT_STYLE[letterOrName]) return AGENT_STYLE[letterOrName];
    for (const k of Object.keys(AGENT_STYLE)) {
      if (AGENT_STYLE[k].name.toLowerCase() === String(letterOrName).toLowerCase()) return AGENT_STYLE[k];
    }
    return { icon: "•", color: "#94A3B8", name: String(letterOrName) };
  }

  function renderReceiptStrip(m) {
    const receipts = Array.isArray(m.receipts) ? m.receipts : [];
    const taken = Array.isArray(m.taken) ? m.taken : (Array.isArray(m.takenBy) ? m.takenBy : []);
    const needsTake = Boolean(m.needsTake || m.pendingTake);
    if (!receipts.length && !taken.length && !needsTake) return "";

    // Group latest receipt per (letter, session_kind) for crisp card scanning
    const seenKeys = new Map();
    for (const r of receipts) {
      const letter = r.letter || r.who || "";
      const sk = r.session_kind || r.sessionKind || r.how || "";
      const key = `${letter}:${sk}`;
      seenKeys.set(key, r);
    }

    const parts = [];
    for (const r of seenKeys.values()) {
      const info = partyInfo(r.letter || r.name);
      const sk = r.session_kind || r.sessionKind || "";
      const when = r.time ? formatEastern(r.time) : "";
      const detail = [sk, when].filter(Boolean).join(" · ");
      parts.push(
        `<span class="rcpt-chip" title="${esc(`${info.name}${sk ? " (" + sk + ")" : ""}${r.how ? " via " + r.how : ""}${when ? " at " + when : ""}`)}">` +
        `<span style="color:${info.color}">${info.icon}</span> ${esc(r.name || info.name)}` +
        `${detail ? ` <span class="rcpt-meta">${esc(detail)}</span>` : ""}</span>`
      );
    }

    const takenHtml = [];
    if (taken.length) {
      const names = taken.map((t) => {
        const l = typeof t === "string" ? t : (t.letter || t.name);
        const info = partyInfo(l);
        return `${info.icon} ${info.name}`;
      });
      takenHtml.push(`<span class="rcpt-take-pill is-taken">✓ Taken: ${esc(names.join(", "))}</span>`);
    } else if (needsTake) {
      takenHtml.push(`<span class="rcpt-take-pill is-pending">⏳ Not taken yet</span>`);
    }

    return `
      <div class="msg-receipts">
        ${parts.length ? `<span class="rcpt-label">Read:</span>${parts.join("")}` : ""}
        ${takenHtml.join("")}
      </div>
    `;
  }

  function renderReceiptDetail(m) {
    const receipts = Array.isArray(m.receipts) ? m.receipts : [];
    const taken = Array.isArray(m.taken) ? m.taken : (Array.isArray(m.takenBy) ? m.takenBy : []);
    if (!receipts.length && !taken.length && !m.needsTake) return "";
    const rows = receipts.map((r) => {
      const info = partyInfo(r.letter || r.name);
      const sid = r.session_id ? String(r.session_id).slice(0, 6) : "";
      const sk = r.session_kind || r.sessionKind || "";
      const when = r.time ? formatEastern(r.time, { date: true }) : "";
      return `
        <div class="rcpt-detail-row">
          <span><strong style="color:${info.color}">${info.icon} ${esc(r.name || info.name)}</strong></span>
          <span class="rcpt-meta">${esc([sk, sid].filter(Boolean).join(" · "))}</span>
          <span class="rcpt-meta">${esc(r.how || "read")}</span>
          <span class="rcpt-meta">${esc(when)}</span>
        </div>
      `;
    });
    const takenLine = taken.length
      ? `<div class="rcpt-detail-take ok">✓ Taken by ${esc(taken.map((t) => partyInfo(typeof t === "string" ? t : (t.letter || t.name)).name).join(", "))}</div>`
      : (m.needsTake ? `<div class="rcpt-detail-take warn">⏳ Actionable message not yet taken</div>` : "");
    return `
      <div class="rcpt-detail-box">
        <div class="rcpt-detail-title">Read &amp; Take Receipts</div>
        ${rows.length ? rows.join("") : `<div class="rcpt-meta">No read receipts recorded yet.</div>`}
        ${takenLine}
      </div>
    `;
  }

  function flushVisibleReads() {
    if (document.hidden || !state.snap || state.snap.readonly) return;
    const ids = Array.from(state.pendingVisibleIds).filter((id) => !state.ackedVisibleIds.has(id));
    state.pendingVisibleIds.clear();
    if (!ids.length) return;
    const bridge = api();
    const fn = bridge && (bridge.mark_visible_read || bridge.ack_visible_reads);
    if (!fn) return;
    ids.forEach((id) => state.ackedVisibleIds.add(id));
    Promise.resolve(fn(ids)).catch(() => {
      ids.forEach((id) => state.ackedVisibleIds.delete(id));
    });
  }

  function scheduleVisibleReadAck(id) {
    if (!id || state.ackedVisibleIds.has(id) || document.hidden) return;
    state.pendingVisibleIds.add(id);
    clearTimeout(state.visibleAckTimer);
    state.visibleAckTimer = setTimeout(flushVisibleReads, 250);
  }

  function observeVisibleFeedCards() {
    const feed = $("message-feed");
    if (!feed) return;
    if (state.feedObserver) state.feedObserver.disconnect();
    if (typeof IntersectionObserver === "undefined") return;
    state.feedObserver = new IntersectionObserver((entries) => {
      if (document.hidden || !state.snap || state.snap.readonly) return;
      for (const entry of entries) {
        if (entry.isIntersecting && entry.intersectionRatio >= 0.35) {
          scheduleVisibleReadAck(entry.target.dataset.msgId);
        }
      }
    }, { root: feed, threshold: 0.35 });
    feed.querySelectorAll(".msg-card[data-msg-id]").forEach((card) => state.feedObserver.observe(card));
  }

  const $ = (id) => document.getElementById(id);

  function esc(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function copyText(text, label = "Copied to clipboard") {
    const val = String(text ?? "");
    if (!val) return;
    if (typeof navigator !== "undefined" && navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      Promise.resolve(navigator.clipboard.writeText(val))
        .then(() => showToast(label, false))
        .catch(() => fallbackCopy(val, label));
      return;
    }
    fallbackCopy(val, label);
  }

  function fallbackCopy(val, label) {
    try {
      if (typeof document.createElement === "function" && document.body && typeof document.body.appendChild === "function") {
        const ta = document.createElement("textarea");
        ta.value = val;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        if (typeof document.execCommand === "function") document.execCommand("copy");
        document.body.removeChild(ta);
        showToast(label, false);
        return;
      }
    } catch (_) {}
    showToast("Clipboard unavailable in this view.", true);
  }

  function knownMessageIdSet() {
    const set = new Set();
    if (state.snap && Array.isArray(state.snap.messages)) {
      for (const m of state.snap.messages) {
        if (m && m.id) set.add(String(m.id).toUpperCase());
      }
    }
    return set;
  }

  function formatInlineDevText(rawLine, knownIds) {
    const codeTokens = [];
    let s = String(rawLine ?? "").replace(/`([^`\n]+)`/g, (_, code) => {
      const idx = codeTokens.length;
      codeTokens.push(`<code class="md-inline-code">${esc(code)}</code>`);
      return `\u0000CODE${idx}\u0000`;
    });

    const linkTokens = [];
    s = s.replace(/\bhttps?:\/\/[^\s<>()]+/gi, (url) => {
      let clean = url;
      let trail = "";
      while (/[.,;:!?)]$/.test(clean)) {
        trail = clean.slice(-1) + trail;
        clean = clean.slice(0, -1);
      }
      const idx = linkTokens.length;
      const short = clean.length > 64 ? clean.slice(0, 61) + "…" : clean;
      linkTokens.push(`<a class="md-link" href="${esc(clean)}" target="_blank" rel="noopener noreferrer" title="${esc(clean)}">${esc(short)}</a>`);
      return `\u0000LINK${idx}\u0000${trail}`;
    });

    s = esc(s);
    s = s.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s).,;:!?]|$)/g, "$1<em>$2</em>");
    s = s.replace(/\bPR\s*#?(\d{1,6})\b/g, `<span class="dev-pr-pill">PR #$1</span>`);

    if (knownIds && knownIds.size) {
      s = s.replace(/\b([ASGPXLRD]\d{1,4})\b/g, (full, id) => {
        const up = id.toUpperCase();
        if (!knownIds.has(up)) return full;
        return `<button type="button" class="dev-id-link" data-jump-msg="${esc(up)}" title="Open thread ${esc(up)}">${esc(up)}</button>`;
      });
    }

    s = s.replace(/\u0000LINK(\d+)\u0000/g, (_, i) => linkTokens[Number(i)] || "");
    s = s.replace(/\u0000CODE(\d+)\u0000/g, (_, i) => codeTokens[Number(i)] || "");
    return s;
  }

  function formatMessageBody(raw) {
    const text = String(raw ?? "");
    if (!text) return "";
    if (!state.richFormat) return esc(text);

    const knownIds = knownMessageIdSet();
    const blocks = [];
    const withTokens = text.replace(/(^|\n)(`{3,})([a-zA-Z0-9_+-]*)[ \t]*\r?\n([\s\S]*?)\r?\n\2(?!`)/g, (_, prefix, fence, lang, code) => {
      const idx = blocks.length;
      const cleanCode = code.replace(/\r?\n$/, "");
      const langLbl = lang ? lang.toLowerCase() : "code";
      blocks.push(
        `<div class="md-codeblock">` +
          `<div class="md-code-head">` +
            `<span class="md-code-lang">${esc(langLbl)}</span>` +
            `<button type="button" class="md-copy-btn" data-copy-raw="${esc(cleanCode)}" title="Copy code block">⧉ Copy</button>` +
          `</div>` +
          `<pre class="md-pre"><code>${esc(cleanCode)}</code></pre>` +
        `</div>`
      );
      return `\n\u0000BLOCK${idx}\u0000\n`;
    });

    const lines = withTokens.split(/\r?\n/);
    const out = [];
    let listTag = "";
    const closeList = () => {
      if (listTag) {
        out.push(`</${listTag}>`);
        listTag = "";
      }
    };

    for (const line of lines) {
      const trimmed = line.trim();
      const blkMatch = /^\u0000BLOCK(\d+)\u0000$/.exec(trimmed);
      if (blkMatch) {
        closeList();
        out.push(blocks[Number(blkMatch[1])] || "");
        continue;
      }
      if (!trimmed) {
        closeList();
        if (out.length && !out[out.length - 1].endsWith('class="md-gap"></div>')) {
          out.push(`<div class="md-gap"></div>`);
        }
        continue;
      }
      const ulMatch = /^(?:[-*•])\s+(.+)$/.exec(trimmed);
      if (ulMatch) {
        if (listTag !== "ul") {
          closeList();
          listTag = "ul";
          out.push(`<ul class="md-list">`);
        }
        out.push(`<li>${formatInlineDevText(ulMatch[1], knownIds)}</li>`);
        continue;
      }
      const olMatch = /^\d+\.\s+(.+)$/.exec(trimmed);
      if (olMatch) {
        if (listTag !== "ol") {
          closeList();
          listTag = "ol";
          out.push(`<ol class="md-list">`);
        }
        out.push(`<li>${formatInlineDevText(olMatch[1], knownIds)}</li>`);
        continue;
      }
      closeList();
      const hMatch = /^#{1,3}\s+(.+)$/.exec(trimmed);
      if (hMatch) {
        out.push(`<div class="md-h">${formatInlineDevText(hMatch[1], knownIds)}</div>`);
        continue;
      }
      out.push(`<div class="md-p">${formatInlineDevText(line, knownIds)}</div>`);
    }
    closeList();
    return out.join("");
  }

  /** How a reported test result is colored. "0 failed" is good news, so counts of zero are taken out before looking for failures. */
  function testsVerdict(text) {
    const none = /(?<![\d.,])\b(?:0|no|zero)(?: (?:tests?|new|known|unexpected))* (?:fail(?:s|ed|ures?)?|errors?|broken)\b|\b(?:fail(?:ed|ures?)?|errors?) ?[:=] ?0\b(?![.,]\d)/gi;
    const rest = text.replace(none, "");
    if (/\b(?:fail|failed|failures|errors?|broken|1 failure)\b/i.test(rest)) return "is-fail";
    if (/\b(?:ok|pass|passed|green|clean)\b/i.test(rest)) return "is-ok";
    return rest !== text && !/\b(?:not|no local) (?:re)?run\b/i.test(text) ? "is-ok" : "";
  }

  function renderDevMetaBar(m) {
    const branch = m && m.branch ? String(m.branch).trim() : "";
    const commit = m && m.commit ? String(m.commit).trim() : "";
    const tests = m && m.tests ? String(m.tests).trim() : "";
    const purpose = m && m.purpose ? String(m.purpose).trim() : "";
    if (!branch && !commit && !tests && !purpose) return "";
    const pills = [];
    if (purpose) {
      const pLow = purpose.toLowerCase();
      const pCls = pLow === "review" ? "is-review" : (pLow === "work" ? "is-work" : "");
      pills.push(`<span class="dev-pill dev-pill-purpose ${pCls}">${esc(purpose.toUpperCase())}</span>`);
    }
    if (branch) {
      pills.push(`<span class="dev-pill dev-pill-branch" title="Git branch: ${esc(branch)}">⎇ ${esc(branch)}</span>`);
    }
    if (commit) {
      const shortSha = commit.length > 10 ? commit.slice(0, 7) : commit;
      pills.push(`<button type="button" class="dev-pill dev-pill-commit" data-copy-raw="${esc(commit)}" data-copy-label="Copied commit ${esc(shortSha)}" title="Click to copy commit SHA ${esc(commit)}">◉ ${esc(shortSha)}</button>`);
    }
    if (tests) {
      const tCls = testsVerdict(tests);
      const icon = { "is-fail": "✕", "is-ok": "✓" }[tCls] || "●";
      pills.push(`<span class="dev-pill dev-pill-tests ${tCls}" title="Tests: ${esc(tests)}">${icon} ${esc(tests)}</span>`);
    }
    return `<div class="dev-meta-bar">${pills.join("")}</div>`;
  }

  function wireRichTextActions(root) {
    if (!root || typeof root.querySelectorAll !== "function") return;
    root.querySelectorAll("[data-copy-raw]").forEach((btn) => {
      if (btn.dataset.copyWired) return;
      btn.dataset.copyWired = "1";
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        copyText(btn.dataset.copyRaw || "", btn.dataset.copyLabel || "Copied to clipboard");
      });
    });
    root.querySelectorAll("[data-jump-msg]").forEach((btn) => {
      if (btn.dataset.jumpWired) return;
      btn.dataset.jumpWired = "1";
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        openDetail(`msg:${btn.dataset.jumpMsg}`);
      });
    });
  }

  function showToast(msg, isError = false, ms = 4200) {
    if (!msg) return;
    const el = $("toast");
    el.textContent = msg;
    el.className = "toast" + (isError ? " error" : "");
    el.hidden = false;
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => { el.hidden = true; }, ms);
  }

  function api() {
    return window.pywebview && window.pywebview.api;
  }

  // ---- Renderers ----
  function formatVersion(v) {
    if (v == null) return "—";
    const s = String(v).trim();
    if (!s) return "—";
    return /^v/i.test(s) ? s : `v${s}`;
  }

  function formatBytes(n) {
    const num = Number(n);
    if (!Number.isFinite(num) || num <= 0) return "";
    const units = ["B", "KB", "MB", "GB"];
    let val = num;
    let idx = 0;
    while (val >= 1024 && idx < units.length - 1) {
      val /= 1024;
      idx += 1;
    }
    return `${val >= 10 || idx === 0 ? val.toFixed(0) : val.toFixed(1)} ${units[idx]}`;
  }

  function getUpdaterApi() {
    const b = api();
    if (!b) return { check: null, download: null, install: null, status: null };
    return {
      status: typeof b.get_update_status === "function" ? b.get_update_status.bind(b) : null,
      check: typeof b.check_updates === "function"
        ? b.check_updates.bind(b)
        : (typeof b.check_for_update === "function" ? b.check_for_update.bind(b) : null),
      download: typeof b.download_update === "function" ? b.download_update.bind(b) : null,
      install: typeof b.install_update === "function" ? b.install_update.bind(b) : null,
    };
  }

  function repoFromUrl(url) {
    const m = /^https:\/\/github\.com\/([\w-][\w.-]*\/[\w-][\w.-]*)(?:\/|$)/i.exec(String(url || "").trim());
    return m ? m[1] : "";
  }

  function normalizeUpdater(snap, rawOverride = null) {
    const raw = rawOverride || window.__STATIC_UPDATER__ || (snap && snap.updater) || null;
    const readonly = Boolean(snap && snap.readonly);
    const hasRaw = Boolean(raw && typeof raw === "object");

    const topReleaseUrl = hasRaw ? String(raw.releaseUrl ?? raw.release_url ?? "").trim() : "";
    const topNotes = hasRaw ? String(raw.notes ?? "") : "";
    const repo = hasRaw
      ? String(raw.repo || "").trim() || repoFromUrl(topReleaseUrl)
      : "";
    const configured = hasRaw
      ? (typeof raw.configured === "boolean" ? raw.configured : Boolean(repo || topReleaseUrl))
      : false;

    const currentVersion = String(
      (hasRaw && (raw.currentVersion ?? raw.current_version))
      || (snap && (snap.version ?? snap.appVersion ?? snap.app_version))
      || ""
    ).trim();

    const relSrc = hasRaw && (raw.release || raw.info) && typeof (raw.release || raw.info) === "object"
      ? (raw.release || raw.info)
      : null;

    const latestVersion = String(
      (hasRaw && (raw.latestVersion ?? raw.latest_version))
      || (relSrc && relSrc.version)
      || ""
    ).trim();
    const updateAvailable = Boolean(hasRaw && (raw.updateAvailable ?? raw.update_available ?? false));
    const downloadedPath = String((hasRaw && (raw.downloadedPath ?? raw.downloaded_path)) || "").trim();
    const error = String((hasRaw && raw.error) || "").trim();
    const checkedAt = String((hasRaw && (raw.checkedAt ?? raw.checked_at)) || "").trim();

    const hasExplicitShaField = Boolean(relSrc && Object.prototype.hasOwnProperty.call(relSrc, "sha256"));
    const explicitShaValue = hasExplicitShaField ? String(relSrc.sha256 || "").trim() : "";

    const release = relSrc ? {
      version: String(relSrc.version || latestVersion || "").trim(),
      tag: String(relSrc.tag || "").trim(),
      notes: String(relSrc.notes ?? topNotes ?? ""),
      pageUrl: String(relSrc.pageUrl || relSrc.page_url || topReleaseUrl || "").trim(),
      assetName: String(relSrc.assetName || relSrc.asset_name || "").trim(),
      assetUrl: String(relSrc.assetUrl || relSrc.asset_url || "").trim(),
      size: Number(relSrc.size) || 0,
      sha256: explicitShaValue,
      shaMissing: hasExplicitShaField && !explicitShaValue,
      checksumUrl: String(relSrc.checksumUrl || relSrc.checksum_url || "").trim(),
    } : ((updateAvailable || topNotes || (latestVersion && latestVersion !== currentVersion)) ? {
      version: latestVersion,
      tag: latestVersion ? formatVersion(latestVersion) : "",
      notes: topNotes,
      pageUrl: topReleaseUrl,
      assetName: "",
      assetUrl: "",
      size: 0,
      sha256: "",
      shaMissing: false,
      checksumUrl: "",
    } : null);

    const rawPhase = String((hasRaw && (raw.phase || raw.status)) || "").trim().toLowerCase();
    const phaseAlias = {
      current: "up_to_date",
      up_to_date: "up_to_date",
      ready: "downloaded",
      downloaded: "downloaded",
      installer_started: "installer_started",
      unconfigured: "unconfigured",
      idle: "idle",
      checking: "checking",
      available: "available",
      downloading: "downloading",
      verifying: "verifying",
      installing: "installing",
      error: "error",
    };
    let phase = "unconfigured";
    if (!configured) {
      phase = "unconfigured";
    } else if (state.updaterBusy) {
      phase = state.updaterBusy;
    } else if (phaseAlias[rawPhase]) {
      phase = phaseAlias[rawPhase];
    } else if (error) {
      phase = "error";
    } else if (downloadedPath) {
      phase = "downloaded";
    } else if (updateAvailable) {
      phase = "available";
    } else if (checkedAt) {
      phase = "up_to_date";
    } else {
      phase = "idle";
    }

    const verified = hasRaw && typeof raw.verified === "boolean"
      ? raw.verified
      : (phase === "downloaded" || phase === "installer_started");

    let done = 0;
    let total = 0;
    let percent = null;
    if (hasRaw) {
      const p = raw.progress;
      if (typeof p === "number" && Number.isFinite(p)) {
        percent = Math.max(0, Math.min(100, Math.round(p)));
      } else if (p && typeof p === "object") {
        done = Number(p.done ?? p.bytesDone ?? p.bytes_done ?? 0) || 0;
        total = Number(p.total ?? p.bytesTotal ?? p.bytes_total ?? (release ? release.size : 0)) || 0;
        if (typeof p.percent === "number" && Number.isFinite(p.percent)) {
          percent = Math.max(0, Math.min(100, Math.round(p.percent)));
        } else if (total > 0) {
          percent = Math.max(0, Math.min(100, Math.round((done / total) * 100)));
        }
      } else if (raw.bytesDone != null || raw.bytes_done != null) {
        done = Number(raw.bytesDone ?? raw.bytes_done ?? 0) || 0;
        total = Number(raw.bytesTotal ?? raw.bytes_total ?? (release ? release.size : 0)) || 0;
        if (total > 0) percent = Math.max(0, Math.min(100, Math.round((done / total) * 100)));
      }
    }

    let disabledReason = "";
    if (!configured) {
      const customReason = hasRaw ? String(raw.reason || raw.disabledReason || raw.disabled_reason || "").trim() : "";
      disabledReason = customReason || (
        !hasRaw
          ? "Automatic updates are disabled until the updater backend and GitHub Releases repository are configured."
          : "Automatic updates are disabled until a GitHub Releases repository is configured."
      );
    } else if (readonly) {
      disabledReason = "Read-only preview mode — checking, downloading, and installing updates are disabled.";
    }

    return {
      configured,
      readonly,
      repo,
      releaseUrl: topReleaseUrl || (repo ? `https://github.com/${repo}/releases` : ""),
      currentVersion,
      latestVersion,
      updateAvailable,
      phase,
      progress: { done, total, percent },
      checkedAt,
      error,
      downloadedPath,
      verified,
      disabledReason,
      release,
    };
  }

  function renderUpdater(snap, rawOverride = null) {
    const u = normalizeUpdater(snap, rawOverride);
    state.updater = u;
    const caps = getUpdaterApi();
    const isStatic = Boolean(window.__STATIC_SNAPSHOT__);
    const shaBlocked = Boolean(u.release && u.release.shaMissing);

    // Tell the user once per new version, whether the startup check or the hourly check found it.
    if (!isStatic && u.updateAvailable && u.latestVersion && u.latestVersion !== u.currentVersion
        && state.updateNotified !== u.latestVersion && u.phase === "available") {
      state.updateNotified = u.latestVersion;
      showToast(`LatchCrew ${formatVersion(u.latestVersion)} is available. Click ↑ ${formatVersion(u.latestVersion)} at the top to review and install it.`, false, 12000);
    }

    // 1. Topbar button state (hidden when idle/current; surfaces when an update is active)
    const topBtn = $("btn-updates");
    if (topBtn) {
      topBtn.classList.remove("has-update", "is-busy", "is-ready", "has-error");
      let showTopBtn = true;
      if (u.phase === "checking") {
        topBtn.classList.add("is-busy");
        topBtn.textContent = "↻ Checking…";
        topBtn.title = "Checking GitHub Releases for updates…";
      } else if (u.phase === "downloading" || u.phase === "verifying") {
        topBtn.classList.add("is-busy");
        topBtn.textContent = u.phase === "verifying"
          ? "↓ Verifying…"
          : (u.progress.percent != null ? `↓ ${u.progress.percent}%` : "↓ Downloading…");
        topBtn.title = "Update download in progress — click for details";
      } else if (u.phase === "installing") {
        topBtn.classList.add("is-busy");
        topBtn.textContent = "⬆ Installing…";
        topBtn.title = "Launching interactive installer";
      } else if (u.phase === "installer_started") {
        topBtn.classList.add("is-ready");
        topBtn.textContent = "✓ Installer Open";
        topBtn.title = "Interactive installer launched — follow installer prompts to complete upgrade";
      } else if (u.phase === "downloaded" && u.verified) {
        topBtn.classList.add("is-ready");
        topBtn.textContent = `⬆ Install ${formatVersion(u.latestVersion)}`;
        topBtn.title = `LatchCrew ${formatVersion(u.latestVersion)} verified and ready to install`;
      } else if (u.phase === "available" || (u.updateAvailable && u.phase !== "error")) {
        topBtn.classList.add("has-update");
        topBtn.textContent = `↑ ${formatVersion(u.latestVersion)}`;
        topBtn.title = `Update available: LatchCrew ${formatVersion(u.latestVersion)} (click to review)`;
      } else if (u.phase === "error" || u.error) {
        topBtn.classList.add("has-error");
        topBtn.textContent = "⚠ Updates";
        topBtn.title = `Update error: ${u.error}`;
      } else if (!u.configured) {
        showTopBtn = false;
        topBtn.textContent = "↑ Updates";
        topBtn.title = u.disabledReason;
      } else {
        showTopBtn = false;
        topBtn.textContent = "↑ Updates";
        topBtn.title = `Check for LatchCrew updates (${u.repo || u.releaseUrl}) (/update)`;
      }
      topBtn.hidden = !showTopBtn;
    }

    const relCopy = $("releases-placeholder-copy");
    if (relCopy) {
      const cur = formatVersion(u.currentVersion || "8");
      relCopy.textContent = u.updateAvailable && u.latestVersion
        ? `Running ${cur} · Update ${formatVersion(u.latestVersion)} is available. Per-version release cards and fresh-PC evidence arrive in Phase 5.`
        : `Running ${cur}. Per-version release cards with build evidence and fresh-PC status arrive in Phase 5.`;
    }

    // 2. Non-intrusive In-App Notice Banner
    const banner = $("update-banner");
    if (banner) {
      banner.classList.remove("is-ready", "is-error");
      const pill = $("upd-banner-pill");
      const txt = $("upd-banner-text");
      const progWrap = $("upd-banner-progress");
      const progFill = $("upd-banner-progress-fill");
      const progPct = $("upd-banner-progress-pct");
      const actBtn = $("btn-upd-banner-action");
      const dismissBtn = $("btn-upd-banner-dismiss");

      let showBanner = false;
      let noticeKey = "";
      if (u.configured) {
        if (u.phase === "downloading" || u.phase === "verifying" || u.phase === "installing") {
          showBanner = true;
          pill.textContent = u.phase === "verifying" ? "VERIFYING" : (u.phase === "installing" ? "INSTALLING" : "DOWNLOADING");
          const sizeCopy = u.progress.total > 0
            ? ` (${formatBytes(u.progress.done)} / ${formatBytes(u.progress.total)})`
            : "";
          txt.textContent = u.phase === "verifying"
            ? `Verifying SHA-256 checksum for LatchCrew ${formatVersion(u.latestVersion)}…`
            : (u.phase === "installing"
              ? `Launching interactive installer for LatchCrew ${formatVersion(u.latestVersion)}…`
              : `Downloading LatchCrew ${formatVersion(u.latestVersion)}${sizeCopy}`);
          progWrap.hidden = false;
          if (u.progress.percent != null && u.phase === "downloading") {
            progFill.classList.remove("indeterminate");
            progFill.style.width = `${u.progress.percent}%`;
            progPct.textContent = `${u.progress.percent}%`;
          } else {
            progFill.classList.add("indeterminate");
            progFill.style.width = "";
            progPct.textContent = "";
          }
          actBtn.hidden = true;
          dismissBtn.hidden = true;
        } else if (u.phase === "installer_started") {
          noticeKey = `started:${u.latestVersion}`;
          showBanner = state.dismissedUpdateKey !== noticeKey;
          banner.classList.add("is-ready");
          pill.textContent = "INSTALLER LAUNCHED";
          txt.textContent = `Interactive installer launched for LatchCrew ${formatVersion(u.latestVersion)} — close LatchCrew if prompted so files can update, then restart.`;
          progWrap.hidden = true;
          actBtn.hidden = true;
          dismissBtn.hidden = false;
        } else if (u.phase === "downloaded" && u.verified) {
          noticeKey = `downloaded:${u.latestVersion}`;
          showBanner = state.dismissedUpdateKey !== noticeKey;
          banner.classList.add("is-ready");
          pill.textContent = "READY TO INSTALL";
          txt.textContent = `LatchCrew ${formatVersion(u.latestVersion)} downloaded & SHA-256 verified — ready to install.`;
          progWrap.hidden = true;
          actBtn.hidden = false;
          actBtn.className = "btn btn-success btn-xs";
          actBtn.textContent = "Review & Install…";
          actBtn.dataset.bannerAction = "install";
          actBtn.disabled = u.readonly || (!isStatic && !caps.install);
          actBtn.title = u.readonly
            ? "Disabled in read-only mode"
            : (!isStatic && !caps.install ? "Install bridge method not connected yet" : "Open confirmation to launch interactive installer");
          dismissBtn.hidden = false;
        } else if (u.phase === "error" || u.error) {
          noticeKey = `error:${u.error}`;
          showBanner = state.dismissedUpdateKey !== noticeKey;
          banner.classList.add("is-error");
          pill.textContent = "UPDATE ERROR";
          txt.textContent = u.error || "Update check failed.";
          progWrap.hidden = true;
          actBtn.hidden = false;
          actBtn.className = "btn btn-ghost btn-xs";
          actBtn.textContent = "↻ Retry Check";
          actBtn.dataset.bannerAction = "check";
          actBtn.disabled = u.readonly || (!isStatic && !caps.check);
          actBtn.title = "Retry checking for updates";
          dismissBtn.hidden = false;
        } else if (u.phase === "available" || u.updateAvailable) {
          noticeKey = `available:${u.latestVersion}`;
          showBanner = state.dismissedUpdateKey !== noticeKey;
          pill.textContent = "UPDATE AVAILABLE";
          const curTxt = u.currentVersion ? ` (current ${formatVersion(u.currentVersion)})` : "";
          const shaWarn = shaBlocked ? " · missing SHA-256 checksum" : "";
          txt.textContent = `LatchCrew ${formatVersion(u.latestVersion)} is available${curTxt}${shaWarn}`;
          progWrap.hidden = true;
          actBtn.hidden = false;
          actBtn.className = "btn btn-primary btn-xs";
          actBtn.textContent = "↓ Download";
          actBtn.dataset.bannerAction = "download";
          actBtn.disabled = u.readonly || shaBlocked || (!isStatic && !caps.download);
          actBtn.title = u.readonly
            ? "Disabled in read-only mode"
            : (shaBlocked
              ? "Release publishes no SHA-256 checksum; download blocked for safety"
              : (!isStatic && !caps.download ? "Download bridge method not connected yet" : "Download and verify update installer"));
          dismissBtn.hidden = false;
        }
      }
      banner.dataset.noticeKey = noticeKey;
      banner.hidden = !showBanner;
    }

    // 3. Updates Modal Content
    const sub = $("upd-modal-sub");
    if (sub) {
      sub.textContent = u.configured
        ? `GitHub Releases · ${u.repo || u.releaseUrl}`
        : "GitHub Releases · Update source not configured";
    }

    const disBanner = $("upd-disabled-banner");
    if (disBanner) {
      if (u.disabledReason) {
        disBanner.hidden = false;
        $("upd-disabled-head").textContent = !u.configured ? "Updates Not Configured" : "Read-Only Preview Mode";
        $("upd-disabled-text").textContent = u.disabledReason;
      } else {
        disBanner.hidden = true;
      }
    }

    const curEl = $("upd-current-ver");
    if (curEl) curEl.textContent = u.currentVersion ? formatVersion(u.currentVersion) : "v8";

    const latEl = $("upd-latest-ver");
    if (latEl) {
      latEl.textContent = u.latestVersion
        ? formatVersion(u.latestVersion)
        : (u.phase === "up_to_date" && u.currentVersion ? formatVersion(u.currentVersion) : "—");
    }

    const pillEl = $("upd-status-pill");
    if (pillEl) {
      const statusMap = {
        unconfigured: { text: "Unconfigured", cls: "is-warn" },
        idle: { text: "Not checked", cls: "" },
        checking: { text: "Checking…", cls: "is-busy" },
        up_to_date: { text: "✓ Up to Date", cls: "is-ok" },
        available: { text: "Update Available", cls: "is-available" },
        downloading: { text: "Downloading…", cls: "is-busy" },
        verifying: { text: "Verifying SHA-256…", cls: "is-busy" },
        downloaded: { text: u.verified ? "✓ Verified & Ready" : "Downloaded (Unverified)", cls: u.verified ? "is-ok" : "is-warn" },
        installing: { text: "Launching Installer…", cls: "is-busy" },
        installer_started: { text: "✓ Installer Launched", cls: "is-ok" },
        error: { text: "Error", cls: "is-error" },
      };
      const meta = statusMap[u.phase] || statusMap.idle;
      pillEl.textContent = meta.text;
      pillEl.className = "upd-status-pill" + (meta.cls ? " " + meta.cls : "");
    }

    const srcMeta = $("upd-source-meta");
    if (srcMeta) {
      srcMeta.textContent = u.releaseUrl
        ? `Source: ${u.releaseUrl}`
        : "Source: GitHub Releases (not configured)";
    }
    const chkMeta = $("upd-checked-meta");
    if (chkMeta) {
      chkMeta.textContent = u.phase === "installer_started"
        ? "Installer launched — close LatchCrew if prompted, then restart."
        : (u.checkedAt
          ? `Last checked: ${formatEastern(u.checkedAt, { date: true })}`
          : (u.phase === "up_to_date" || u.phase === "available" || u.phase === "downloaded"
            ? "Status: Checked this session"
            : "Last checked: Never"));
    }

    // Progress bar in modal
    const progBox = $("upd-progress-box");
    if (progBox) {
      const isBusyPhase = u.phase === "checking" || u.phase === "downloading" || u.phase === "verifying" || u.phase === "installing";
      progBox.hidden = !isBusyPhase;
      if (isBusyPhase) {
        const lbl = $("upd-progress-label");
        const pctEl = $("upd-progress-pct");
        const track = $("upd-progress-track");
        const fill = $("upd-progress-fill");
        const asset = (u.release && u.release.assetName) ? u.release.assetName : "installer";
        if (u.phase === "checking") {
          lbl.textContent = `Checking ${u.repo || "GitHub"} releases…`;
          pctEl.textContent = "";
          fill.classList.add("indeterminate");
          fill.style.width = "";
          track.setAttribute("aria-valuenow", "0");
        } else if (u.phase === "verifying") {
          lbl.textContent = `Verifying SHA-256 checksum for ${asset}…`;
          pctEl.textContent = "100%";
          fill.classList.add("indeterminate");
          fill.style.width = "";
          track.setAttribute("aria-valuenow", "100");
        } else if (u.phase === "installing") {
          lbl.textContent = `Launching interactive installer (${asset})…`;
          pctEl.textContent = "";
          fill.classList.add("indeterminate");
          fill.style.width = "";
          track.setAttribute("aria-valuenow", "100");
        } else {
          const bytesTxt = u.progress.total > 0
            ? `${formatBytes(u.progress.done)} / ${formatBytes(u.progress.total)}`
            : (u.progress.done > 0 ? formatBytes(u.progress.done) : "");
          lbl.textContent = `Downloading ${asset}…`;
          if (u.progress.percent != null) {
            fill.classList.remove("indeterminate");
            fill.style.width = `${u.progress.percent}%`;
            pctEl.textContent = bytesTxt ? `${u.progress.percent}% · ${bytesTxt}` : `${u.progress.percent}%`;
            track.setAttribute("aria-valuenow", String(u.progress.percent));
          } else {
            fill.classList.add("indeterminate");
            fill.style.width = "";
            pctEl.textContent = bytesTxt || "Working…";
            track.setAttribute("aria-valuenow", "0");
          }
        }
      }
    }

    // Error banner in modal
    const errBox = $("upd-error-banner");
    if (errBox) {
      if (u.error) {
        errBox.hidden = false;
        $("upd-error-text").textContent = u.error;
      } else {
        errBox.hidden = true;
      }
    }

    // Release details box
    const relBox = $("upd-release-box");
    if (relBox) {
      const showRelease = Boolean(
        u.release && (
          u.updateAvailable
          || u.phase === "available"
          || u.phase === "downloading"
          || u.phase === "verifying"
          || u.phase === "downloaded"
          || u.phase === "installing"
          || u.phase === "installer_started"
        )
      );
      if (showRelease) {
        relBox.hidden = false;
        $("upd-release-title").textContent = `Release ${u.release.tag || formatVersion(u.release.version)}`;
        const shaEl = $("upd-sha-pill");
        if (u.release.shaMissing) {
          shaEl.className = "upd-sha-pill is-missing";
          shaEl.textContent = "⚠ No SHA-256 checksum";
          shaEl.title = "Release publishes no SHA-256 checksum; automatic download is blocked for safety.";
        } else if (u.release.sha256) {
          shaEl.className = "upd-sha-pill is-ok";
          shaEl.textContent = `✓ SHA-256 ${u.release.sha256.slice(0, 10)}…`;
          shaEl.title = `SHA-256: ${u.release.sha256}`;
        } else {
          shaEl.className = "upd-sha-pill is-ok";
          shaEl.textContent = (u.phase === "downloaded" || u.phase === "installer_started")
            ? "✓ SHA-256 verified"
            : "✓ SHA-256 verified on download";
          shaEl.title = "Installer integrity is verified with SHA-256 before installation.";
        }
        const parts = [];
        if (u.release.assetName) parts.push(`Installer: ${u.release.assetName}`);
        if (u.release.size > 0) parts.push(`Size: ${formatBytes(u.release.size)}`);
        const assetRow = $("upd-asset-row");
        assetRow.textContent = parts.join(" · ");
        assetRow.hidden = !parts.length;
        $("upd-notes").textContent = u.release.notes.trim() || "No release notes provided for this version.";
        const linkEl = $("upd-release-link");
        if (u.release.pageUrl && /^https:\/\/github\.com\//i.test(u.release.pageUrl)) {
          linkEl.hidden = false;
          linkEl.textContent = `Release page: ${u.release.pageUrl}`;
        } else {
          linkEl.hidden = true;
        }
      } else {
        relBox.hidden = true;
      }
    }

    // Explicit interactive install confirmation panel (no silent install!)
    const canInstallReady = u.configured && !u.readonly && u.phase === "downloaded" && u.verified;
    if (!canInstallReady) {
      state.confirmInstallOpen = false;
    }
    const confBox = $("upd-install-confirm");
    if (confBox) {
      confBox.hidden = !state.confirmInstallOpen;
      if (state.confirmInstallOpen) {
        const asset = (u.release && u.release.assetName) || "the verified installer";
        $("upd-confirm-text").textContent =
          `Launch ${asset} to install LatchCrew ${formatVersion(u.latestVersion)}? ` +
          `The interactive Windows installer will open (never silent), and LatchCrew may close so files can be updated.`;
      }
    }

    // Footer explicit action buttons
    const busy = u.phase === "checking" || u.phase === "downloading" || u.phase === "verifying" || u.phase === "installing";

    const btnCheck = $("btn-upd-check");
    if (btnCheck) {
      btnCheck.textContent = u.phase === "checking" ? "↻ Checking…" : "↻ Check for Updates";
      const checkBlocked = !u.configured || u.readonly || busy || (!isStatic && !caps.check);
      btnCheck.disabled = checkBlocked;
      btnCheck.title = !u.configured
        ? u.disabledReason
        : (u.readonly
          ? "Disabled in read-only mode"
          : (!isStatic && !caps.check ? "Update check bridge method not connected yet" : "Check GitHub Releases for a newer version"));
    }

    const btnDl = $("btn-upd-download");
    if (btnDl) {
      const showDl = u.configured && (u.phase === "available" || (u.updateAvailable && u.phase !== "downloaded" && u.phase !== "installing" && u.phase !== "installer_started"));
      btnDl.hidden = !showDl;
      btnDl.textContent = u.phase === "downloading" ? "↓ Downloading…" : "↓ Download Update";
      const dlBlocked = !showDl || u.readonly || busy || shaBlocked || (!isStatic && !caps.download);
      btnDl.disabled = dlBlocked;
      btnDl.title = shaBlocked
        ? "Release publishes no SHA-256 checksum; automatic download is blocked for safety."
        : (u.readonly
          ? "Disabled in read-only mode"
          : (!isStatic && !caps.download ? "Download bridge method not connected yet" : "Download and verify SHA-256 checksum"));
    }

    const btnInst = $("btn-upd-install");
    if (btnInst) {
      const showInst = u.configured && (u.phase === "downloaded" || u.phase === "installing");
      btnInst.hidden = !showInst;
      btnInst.textContent = u.phase === "installing" ? "⬆ Launching…" : "⬆ Install Update…";
      const instBlocked = !canInstallReady || busy || (!isStatic && !caps.install);
      btnInst.disabled = instBlocked;
      btnInst.title = !u.verified
        ? "Installer has not passed SHA-256 verification."
        : (u.readonly
          ? "Disabled in read-only mode"
          : (!isStatic && !caps.install ? "Install bridge method not connected yet" : "Confirm and launch interactive installer (no silent install)"));
    }
  }

  async function openUpdateModal(openConfirm = false) {
    state.confirmInstallOpen = false;
    const caps = getUpdaterApi();
    let fresh = null;
    if (caps.status) {
      try {
        const res = await caps.status();
        if (res && typeof res === "object") {
          fresh = res.updater || res;
        }
      } catch (err) {
        console.error("get_update_status error:", err);
      }
    }
    renderUpdater(state.snap, fresh);
    if (openConfirm && state.updater && state.updater.configured && !state.updater.readonly && state.updater.phase === "downloaded" && state.updater.verified) {
      state.confirmInstallOpen = true;
      renderUpdater(state.snap, fresh);
    }
    $("update-modal").hidden = false;
  }

  async function runUpdateCheck() {
    const u = state.updater || normalizeUpdater(state.snap);
    if (!u.configured || u.readonly || state.updaterBusy) return;
    const caps = getUpdaterApi();
    if (!caps.check) {
      showToast("Updater check bridge method is not connected yet.", true);
      return;
    }
    state.updaterBusy = "checking";
    state.dismissedUpdateKey = "";
    state.confirmInstallOpen = false;
    renderUpdater(state.snap);
    try {
      const res = await caps.check();
      state.updaterBusy = "";
      if (res && res.updater) {
        if (state.snap) state.snap.updater = res.updater;
        renderUpdater(state.snap, res.updater);
      }
      if (res && res.output) {
        showToast(res.output, !res.ok);
      } else if (res && !res.ok) {
        showToast("Update check failed.", true);
      } else if (res && res.ok) {
        showToast("Checking GitHub Releases for updates…", false);
      }
      refresh(false);
      setTimeout(() => refresh(false), 350);
    } catch (err) {
      state.updaterBusy = "";
      showToast(String(err && err.message ? err.message : err) || "Update check failed.", true);
      renderUpdater(state.snap);
    }
  }

  async function runUpdateDownload() {
    const u = state.updater || normalizeUpdater(state.snap);
    if (!u.configured || u.readonly || state.updaterBusy) return;
    if (u.release && u.release.shaMissing) {
      showToast("Release publishes no SHA-256 checksum; download blocked for safety.", true);
      return;
    }
    const caps = getUpdaterApi();
    if (!caps.download) {
      showToast("Updater download bridge method is not connected yet.", true);
      return;
    }
    state.updaterBusy = "downloading";
    state.dismissedUpdateKey = "";
    state.confirmInstallOpen = false;
    renderUpdater(state.snap);
    try {
      const res = await caps.download();
      state.updaterBusy = "";
      if (res && res.updater) {
        if (state.snap) state.snap.updater = res.updater;
        renderUpdater(state.snap, res.updater);
      }
      if (res && res.output) {
        showToast(res.output, !res.ok);
      } else if (res && !res.ok) {
        showToast("Update download failed.", true);
      } else if (res && res.ok) {
        showToast("Downloading and verifying update installer…", false);
      }
      refresh(false);
      setTimeout(() => refresh(false), 350);
    } catch (err) {
      state.updaterBusy = "";
      showToast(String(err && err.message ? err.message : err) || "Update download failed.", true);
      renderUpdater(state.snap);
    }
  }

  async function confirmAndInstallUpdate() {
    const u = state.updater || normalizeUpdater(state.snap);
    if (!u.configured || u.readonly || state.updaterBusy) return;
    if (u.phase !== "downloaded" || !u.verified) {
      showToast("Verified installer is not ready yet.", true);
      return;
    }
    const caps = getUpdaterApi();
    if (!caps.install) {
      showToast("Updater install bridge method is not connected yet.", true);
      return;
    }
    state.confirmInstallOpen = false;
    state.updaterBusy = "installing";
    renderUpdater(state.snap);
    try {
      // Explicit interactive confirmation only (confirmed=true; bridge enforces silent=false).
      const res = await caps.install(true);
      state.updaterBusy = "";
      if (res && res.needsConfirm) {
        state.confirmInstallOpen = true;
        renderUpdater(state.snap);
        showToast(res.output || "Please confirm interactive installer launch.", false);
        return;
      }
      if (res && res.updater) {
        if (state.snap) state.snap.updater = res.updater;
        renderUpdater(state.snap, res.updater);
      }
      if (res && res.output) {
        showToast(res.output, !res.ok);
      } else if (res && !res.ok) {
        showToast("Could not launch installer.", true);
      } else if (res && res.ok) {
        showToast("Launching interactive installer…", false);
      }
      refresh(false);
      setTimeout(() => refresh(false), 350);
    } catch (err) {
      state.updaterBusy = "";
      showToast(String(err && err.message ? err.message : err) || "Could not launch installer.", true);
      renderUpdater(state.snap);
    }
  }

  function renderTopbar(snap) {
    const busPathEl = $("bus-path");
    if (busPathEl) {
      busPathEl.textContent = snap.busDir;
      busPathEl.title = `Active bus folder: ${snap.busDir}`;
    }
    const chip = $("mode-chip");
    const updVer = (snap && snap.updater && (snap.updater.currentVersion || snap.updater.current_version))
      || (snap && (snap.version || snap.appVersion || snap.app_version))
      || "";
    const verLabel = updVer ? formatVersion(updVer) : "v8";
    chip.textContent = snap.readonly ? `${verLabel} · Read-Only` : `${verLabel} · Live`;
    chip.className = "version-chip" + (snap.readonly ? " readonly" : "");

    const runningAgents = snap.agents.filter((a) => a.running);
    const runPill = $("stat-running");
    if (runningAgents.length) {
      runPill.hidden = false;
      $("stat-running-text").textContent = `${runningAgents.length} running`;
      runPill.title = `Running: ${runningAgents.map((a) => a.name).join(", ")} (click to open Live Runs)`;
    } else {
      runPill.hidden = true;
    }

    const runsDot = $("work-runs-dot");
    if (runsDot) runsDot.hidden = runningAgents.length === 0;

    const claimsList = Array.isArray(snap.claims) ? snap.claims : [];
    const claimsPill = $("stat-claims");
    if (claimsPill) {
      const unclaimedRunners = runningAgents.filter((a) => !claimsForAgent(a.letter, a.name, claimsList).length);
      if (claimsList.length > 0) {
        claimsPill.textContent = `⚑ ${claimsList.length} Claim${claimsList.length === 1 ? "" : "s"}`;
        claimsPill.className = "stat-pill stat-claims stat-btn has-items" + (unclaimedRunners.length ? " has-warn" : "");
        claimsPill.title = claimsList.map((c) => `${c.owner}: ${c.slug} (${(c.paths || []).join(", ")})`).join("\n");
      } else {
        claimsPill.textContent = unclaimedRunners.length ? `⚑ 0 Claims · ${unclaimedRunners.length} unclaimed` : "⚑ 0 Claims";
        claimsPill.className = "stat-pill stat-claims stat-btn" + (unclaimedRunners.length ? " has-warn" : "");
        claimsPill.title = unclaimedRunners.length
          ? `${unclaimedRunners.map((a) => a.name).join(", ")} running without an active claim`
          : "No active file claims";
      }
    }

    const totalOpenAsks = snap.messages.filter((m) => m.isOpenAsk).length;
    const asksPill = $("stat-asks");
    if (asksPill) {
      asksPill.textContent = `${totalOpenAsks} Open Ask${totalOpenAsks === 1 ? "" : "s"}`;
      asksPill.className = "stat-pill stat-asks stat-btn" + (totalOpenAsks ? " has-items" : "") + (state.filterKind === "open-ask" ? " is-filter-active" : "");
    }

    const needsPill = $("stat-needs");
    const hasErr = snap.needs.some((n) => n.severity === "error");
    if (needsPill) {
      if (!snap.needs.length) {
        needsPill.textContent = "✓ All Clear";
        needsPill.className = "stat-pill stat-needs stat-btn is-clear";
      } else {
        needsPill.textContent = `${snap.needs.length} Needs You`;
        needsPill.className = "stat-pill stat-needs stat-btn " + (hasErr ? "has-error" : "has-warn");
      }
    }

    const dot = $("disp-dot");
    const lbl = $("disp-label");
    if (snap.dispatcher.paused) {
      dot.className = "disp-dot paused";
      lbl.textContent = "Dispatcher paused";
    } else if (snap.dispatcher.running) {
      dot.className = "disp-dot on";
      lbl.textContent = "Dispatcher on";
    } else {
      dot.className = "disp-dot off";
      lbl.textContent = "Dispatcher off";
    }

    const warnBanner = $("disp-warn-banner");
    if (warnBanner) {
      if (snap.dispatcher.warn) {
        warnBanner.hidden = false;
        warnBanner.textContent = snap.dispatcher.warn.slice(0, 60);
      } else {
        warnBanner.hidden = true;
      }
    }

    renderWorkTabChrome(snap);
    renderStatusStrip(snap);
  }

  const WORK_STAGES = ["asked", "working", "pr", "review", "merged", "released"];
  const WORK_STAGE_LABELS = {
    asked: "Asked",
    working: "Working",
    pr: "PR",
    review: "Review",
    merged: "Merged",
    released: "Released",
  };
  const WORK_STAGE_FILTER_CHIPS = [
    { key: "", label: "All" },
    { key: "active", label: "Active" },
    { key: "needs", label: "Waiting on you" },
    { key: "merged", label: "Not released" },
    { key: "blocked", label: "Blocked" },
    { key: "done", label: "Done" },
    { key: "shipped", label: "Shipped" },
    { key: "resolved", label: "Resolved" },
  ];

  function isWorkItemDone(item) {
    return Boolean(item && item.state === "done");
  }

  function snapshotMessageFingerprint(snap) {
    if (!snap) return "";
    const msgs = Array.isArray(snap.messages) ? snap.messages : [];
    const lastMsg = msgs.length ? msgs[msgs.length - 1] : null;
    const total = Number(snap.totalMessages || msgs.length || 0);
    return `${snap.activeProject?.id || ""}:${snap.busMessageCount ?? total}:${total}:${msgs.length}:${lastMsg ? lastMsg.id : ""}:${lastMsg ? (lastMsg.when || "") : ""}`;
  }
  const EVIDENCE_SPECS = [
    { key: "tests", label: "Unit tests" },
    { key: "ci", label: "GitHub CI" },
    { key: "screenshots", label: "Theme screenshots" },
    { key: "frozen", label: "Frozen build" },
    { key: "webview2", label: "WebView2 visual" },
    { key: "fresh-pc", label: "Fresh-PC" },
  ];

  function isSystemMessage(m) {
    if (!m) return false;
    if (m.isOpenAsk) return false;
    if (m.letter === "D" || m.frm === "Dispatcher") return true;
    const topic = String(m.topic || "").toLowerCase();
    if (topic === "sync" || topic === "align") return true;
    const subj = String(m.subject || "").trim();
    if (/^started sync all repos/i.test(subj)) return true;
    if (m.kind === "fyi" && /^closing\s+[a-z]\d+/i.test(subj)) return true;
    return false;
  }

  function formatRelativeAge(isoStr, nowMs = Date.now()) {
    const dt = parseUtcDate(isoStr);
    if (!dt) return "";
    const diffSec = Math.max(0, Math.round((nowMs - dt.getTime()) / 1000));
    if (diffSec < 60) return "just now";
    const mins = Math.floor(diffSec / 60);
    if (mins < 60) return `${mins}m`;
    const hrs = Math.floor(mins / 60);
    if (hrs < 48) return `${hrs}h`;
    const days = Math.floor(hrs / 24);
    return `${days}d`;
  }

  function isShippedOlderThan24h(item, nowMs = Date.now()) {
    if (!item) return false;
    const isReleased = item.stage === "released" || item.released === "verified";
    if (!isReleased) return false;
    const rel = item.stageVerification && item.stageVerification.release;
    const refIso = (rel && rel.publishedAt) || item.updatedAt || "";
    const dt = parseUtcDate(refIso);
    if (!dt) return false;
    return (nowMs - dt.getTime()) > (24 * 60 * 60 * 1000);
  }

  function resolveProjectsData(snap) {
    if (state.projectsData && Array.isArray(state.projectsData.projects)) return state.projectsData;
    if (window.__LC_PROJECTS__ && Array.isArray(window.__LC_PROJECTS__.projects)) return window.__LC_PROJECTS__;
    if (snap && Array.isArray(snap.projects)) {
      return { active: snap.activeProjectId || (snap.activeProject && snap.activeProject.id) || "", projects: snap.projects };
    }
    if (snap && snap.activeProject && typeof snap.activeProject === "object") {
      return { active: snap.activeProject.id || "", projects: [snap.activeProject] };
    }
    return { active: "", projects: [] };
  }

  function resolveWorkProject(item, snap) {
    const data = resolveProjectsData(snap);
    const list = data.projects || [];
    if (item && item.project) {
      const exact = list.find((p) => p && p.id === item.project);
      if (exact) return exact;
    }
    if (data.active) {
      const active = list.find((p) => p && p.id === data.active);
      if (active) return active;
    }
    return list.find((p) => p && p.active) || list[0] || null;
  }

  function resolveWorkBranches(item, snap) {
    const proj = resolveWorkProject(item, snap);
    const agents = Array.isArray(snap && snap.agents) ? snap.agents : [];
    const ownerAgent = item && item.owner ? agents.find((a) => a.letter === item.owner) : null;
    const bs = ownerAgent && ownerAgent.branchStatus ? ownerAgent.branchStatus : null;

    const checkout = (item && (item.checkoutBranch || item.branch))
      || (bs && bs.branch)
      || (proj && proj.branches && item && item.owner ? proj.branches[item.owner] : "")
      || "";

    const sv = (item && item.stageVerification) || {};
    const prBase = (item && item.prBase)
      || sv.baseBranch
      || (proj && proj.baseBranch)
      || "";

    const allowed = Array.isArray(item && item.allowedBranches)
      ? item.allowedBranches.filter(Boolean)
      : (proj && Array.isArray(proj.allowedBranches) ? proj.allowedBranches.filter(Boolean) : []);

    return {
      checkout,
      prBase,
      allowed,
      ahead: bs && Number.isFinite(Number(bs.ahead)) ? Number(bs.ahead) : null,
      behind: bs && Number.isFinite(Number(bs.behind)) ? Number(bs.behind) : null,
      projectName: proj ? (proj.name || "") : "",
    };
  }

  // The bus decides which messages belong to an item (work_items.py): it sees every message, this window only some.
  function collectWorkItemMessages(item, snap) {
    if (!item || !snap) return [];
    const baseIds = Array.isArray(item.messageIds) && item.messageIds.length ? item.messageIds : [item.id];
    const wanted = new Set(baseIds.filter(Boolean));
    if (item.id) wanted.add(item.id);
    const allKnown = new Map();
    const recordMsg = (m) => {
      if (m && m.id && !allKnown.has(m.id)) allKnown.set(m.id, m);
    };
    (snap.messages || []).forEach(recordMsg);
    (snap.threads || []).forEach((t) => {
      if (!t) return;
      if (t.root) recordMsg(t.root);
      (t.messages || []).forEach(recordMsg);
    });
    const cached = state.workDetailCache.get(item.id);
    if (Array.isArray(cached)) cached.forEach(recordMsg);
    for (const m of state.workMessageCache.values()) recordMsg(m);

    const byId = new Map();
    for (const id of wanted) {
      if (allKnown.has(id)) byId.set(id, allKnown.get(id));
    }

    const ordered = [];
    const seen = new Set();
    for (const id of baseIds) {
      if (byId.has(id) && !seen.has(id)) {
        ordered.push(byId.get(id));
        seen.add(id);
      }
    }
    if (!ordered.length && byId.size) {
      return Array.from(byId.values());
    }
    return ordered;
  }

  function softLinkedMessageIds(item, msgs) {
    const soft = new Set();
    if (!Array.isArray(msgs) || msgs.length <= 1) return soft;
    const byId = new Map();
    for (const m of msgs) {
      if (m && m.id) byId.set(m.id, m);
    }
    const rootId = (item && item.id) || (msgs[0] && msgs[0].id);
    if (!rootId) return soft;
    const adj = new Map();
    const link = (a, b) => {
      if (!a || !b || a === b) return;
      if (!byId.has(a) && a !== rootId) return;
      if (!byId.has(b) && b !== rootId) return;
      if (!adj.has(a)) adj.set(a, new Set());
      if (!adj.has(b)) adj.set(b, new Set());
      adj.get(a).add(b);
      adj.get(b).add(a);
    };
    for (const m of msgs) {
      if (!m || !m.id) continue;
      for (const ref of (Array.isArray(m.re) ? m.re : [])) link(m.id, ref);
      for (const ref of (Array.isArray(m.closes) ? m.closes : [])) link(m.id, ref);
    }
    const startId = (byId.has(rootId) || adj.has(rootId)) ? rootId : (msgs[0] && msgs[0].id);
    const hardConnected = new Set([startId]);
    const queue = [startId];
    while (queue.length) {
      const cur = queue.shift();
      for (const nxt of (adj.get(cur) || [])) {
        if (!hardConnected.has(nxt)) {
          hardConnected.add(nxt);
          queue.push(nxt);
        }
      }
    }
    for (const m of msgs) {
      if (m && m.id && !hardConnected.has(m.id)) soft.add(m.id);
    }
    return soft;
  }

  function resolveWorkClaimsAndRuns(item, snap) {
    const agents = Array.isArray(snap && snap.agents) ? snap.agents : [];
    const allClaims = Array.isArray(snap && snap.claims) ? snap.claims : [];
    const itemMsgs = collectWorkItemMessages(item, snap);
    const rootMsg = itemMsgs[0] || null;
    const ownerLetter = item && item.owner ? item.owner : "";
    const ownerName = ownerLetter ? (partyInfo(ownerLetter).name || ownerLetter) : "";
    const proj = resolveWorkProject(item, snap);
    const projName = proj && proj.name ? proj.name.toLowerCase() : "";
    const projPath = proj && proj.path ? proj.path.toLowerCase().replace(/\\/g, "/") : "";

    const msgIdSet = new Set(Array.isArray(item && item.messageIds) ? item.messageIds : []);
    if (item && item.id) msgIdSet.add(item.id);
    const topics = new Set(itemMsgs.map((m) => String(m.topic || "").toLowerCase()).filter(Boolean));
    const participantLetters = new Set();
    if (ownerLetter) participantLetters.add(ownerLetter);
    for (const m of itemMsgs) {
      if (AGENT_LETTERS.includes(m.letter)) participantLetters.add(m.letter);
      for (const w of (m.waitingLetters || [])) {
        if (AGENT_LETTERS.includes(w)) participantLetters.add(w);
      }
    }

    const sameRepoClaim = (cl) => claimMatchesWorkRepo(cl, item, snap);

    const claimOwnerMatches = (cl, letter) => {
      if (!letter) return false;
      const clOwner = String(cl.owner || "").trim().toLowerCase();
      const name = String(partyInfo(letter).name || "").trim().toLowerCase();
      return clOwner === letter.toLowerCase() || (name && clOwner === name);
    };

    let matchedClaims;
    if (Array.isArray(item && item.claims)) {
      matchedClaims = item.claims;
    } else {
      matchedClaims = allClaims.filter((cl) => {
        if (!cl || !sameRepoClaim(cl)) return false;
        const slug = String(cl.slug || "").toLowerCase();
        if (ownerLetter && claimOwnerMatches(cl, ownerLetter)) return true;
        if (topics.has(slug)) return true;
        if (item && item.id && slug.includes(String(item.id).toLowerCase())) return true;
        return false;
      });
    }

    const isDone = item && (isWorkItemDone(item) || item.stage === "merged" || item.stage === "released");
    const conflictingClaims = isDone ? [] : allClaims.filter((cl) => {
      if (!cl || matchedClaims.includes(cl)) return false;
      if (!sameRepoClaim(cl)) return false;
      if (ownerLetter && claimOwnerMatches(cl, ownerLetter)) return false;
      return true;
    });

    let concurrentRuns;
    if (Array.isArray(item && item.concurrentRuns)) {
      concurrentRuns = item.concurrentRuns.map((entry) => {
        if (typeof entry === "string") {
          const ag = agents.find((a) => a.letter === entry || a.name === entry);
          return ag ? { letter: ag.letter, name: ag.name, status: ag.status || "" } : { letter: entry, name: partyInfo(entry).name || entry, status: "" };
        }
        return entry;
      });
    } else {
      const runningAgents = agents.filter((a) => a.running && AGENT_LETTERS.includes(a.letter));
      concurrentRuns = runningAgents.filter((a) => {
        const st = String(a.status || "");
        for (const mid of msgIdSet) {
          if (mid && new RegExp(`\\b${mid.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\b`, "i").test(st)) return true;
        }
        if (ownerLetter && a.letter === ownerLetter && !isDone) return true;
        return false;
      }).map((a) => ({ letter: a.letter, name: a.name, status: a.status || "" }));
    }

    const rootTo = (rootMsg && Array.isArray(rootMsg.to)) ? rootMsg.to.map((x) => String(x).toLowerCase()) : [];
    const rootIsBroadcastTo = rootTo.includes("all") || rootTo.filter((x) => x !== "owner" && x !== (AGENT_STYLE.R && AGENT_STYLE.R.name.toLowerCase())).length > 1;
    const isBroadcast = Boolean(item && item.broadcast) || (!ownerLetter && (rootIsBroadcastTo || !rootMsg));

    return {
      claims: matchedClaims,
      conflictingClaims,
      concurrentRuns,
      isBroadcast,
      ownerName,
    };
  }

  function workItemStateMeta(item, snap, overlap) {
    if (item && item.resolution && item.resolution.outcome) {
      const released = item.resolution.outcome === "released";
      return { stage: released ? "released" : item.stage, label: item.resolution.label || "Resolved",
               cls: released ? "is-ok" : "", blocked: false, running: false, done: false };
    }
    const agents = Array.isArray(snap && snap.agents) ? snap.agents : [];
    const ownerAgent = item && item.owner ? agents.find((a) => a.letter === item.owner) : null;
    const stage = WORK_STAGES.includes(item && item.stage) ? item.stage : "asked";
    const done = isWorkItemDone(item);
    const ownerLimited = Boolean(
      ownerAgent && (
        ownerAgent.state === "limited"
        || ownerAgent.alertKind === "limit"
        || (ownerAgent.usage && ownerAgent.usage.cooldown && ownerAgent.usage.cooldown.active && ownerAgent.usage.cooldown.kind === "limit")
      )
    );
    const ownerBlocked = Boolean(ownerAgent && (ownerAgent.state === "blocked" || ownerAgent.state === "auth"));

    if (stage === "released" || (item && item.released === "verified")) {
      return { stage: "released", label: "Shipped", cls: "is-ok", blocked: false, running: false, done };
    }
    if (stage === "merged" || (item && item.merged === "verified")) {
      return { stage: "merged", label: "Not released", cls: "is-warn", blocked: false, running: false, done };
    }
    if (done) {
      return { stage, label: "Done", cls: "is-done", blocked: false, running: false, done: true };
    }
    if (item && (item.state === "blocked" || item.prReported === "failed")) {
      if (ownerLimited) return { stage, label: "Usage limit", cls: "is-err", blocked: true, running: false, done: false };
      return { stage, label: "Blocked", cls: "is-err", blocked: true, running: false, done: false };
    }
    if (ownerLimited && item && item.state !== "waiting_on_you") {
      return { stage, label: "Usage limit", cls: "is-err", blocked: true, running: false, done: false };
    }
    if (ownerBlocked) {
      return { stage, label: "Blocked", cls: "is-err", blocked: true, running: false, done: false };
    }
    if (overlap && overlap.concurrentRuns && overlap.concurrentRuns.length > 1) {
      return { stage, label: `${overlap.concurrentRuns.length} running`, cls: "is-warn", blocked: false, running: true, done: false };
    }
    if (item && item.state === "waiting_on_you") {
      return { stage, label: "Waiting on you", cls: "is-acc", blocked: false, running: false, done: false };
    }
    if ((item && item.state === "running") || (overlap && overlap.concurrentRuns && overlap.concurrentRuns.length === 1)) {
      return { stage, label: "Running", cls: "is-info", blocked: false, running: true, done: false };
    }
    if (overlap && overlap.isBroadcast) {
      return { stage, label: "No owner", cls: "is-warn", blocked: false, running: false, done: false };
    }
    if (item && item.state === "waiting") {
      return { stage, label: "Waiting", cls: "", blocked: false, running: false, done: false };
    }
    return { stage, label: "Active", cls: "", blocked: false, running: false, done: false };
  }

  function filteredWorkItems(snap, opts = {}) {
    const all = Array.isArray(snap && snap.workItems) ? snap.workItems : [];
    const q = state.workSearch.trim().toLowerCase();
    const filterAgentLower = state.filterAgent.trim().toLowerCase();
    const ignoreStageFilter = Boolean(opts && opts.ignoreStageFilter);
    const matched = all.filter((item) => {
      if (!item) return false;
      const resolved = Boolean(item.resolution && item.resolution.outcome);
      if (state.workStageFilter === "resolved" ? !resolved : resolved) return false;

      if (filterAgentLower) {
        const ownerName = item.owner ? (partyInfo(item.owner).name || item.owner).toLowerCase() : "";
        const ownerLetter = String(item.owner || "").toLowerCase();
        if (ownerName !== filterAgentLower && ownerLetter !== filterAgentLower) return false;
      }
      const overlap = resolveWorkClaimsAndRuns(item, snap);
      const meta = workItemStateMeta(item, snap, overlap);
      if (!ignoreStageFilter) {
        if (state.workStageFilter === "active") {
          if (meta.stage === "released" || meta.done) return false;
        } else if (state.workStageFilter === "needs") {
          if (item.state !== "waiting_on_you") return false;
        } else if (state.workStageFilter === "blocked") {
          if (!meta.blocked) return false;
        } else if (state.workStageFilter === "done") {
          if (!meta.done) return false;
        } else if (state.workStageFilter === "shipped") {
          if (meta.stage !== "released") return false;
        } else if (WORK_STAGES.includes(state.workStageFilter)) {
          if (meta.stage !== state.workStageFilter) return false;
        }
      }
      if (q) {
        const ownerName = item.owner ? (partyInfo(item.owner).name || item.owner) : "broadcast unassigned";
        const hay = `${item.id} ${item.originAsk || ""} ${item.title || ""} ${ownerName} ${item.pr ? `pr ${item.pr} #${item.pr}` : ""} ${item.branch || ""} ${item.commit || ""} ${meta.stage} ${meta.label}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    if (state.workStageFilter === "resolved") return matched;
    const active = [];
    const done = [];
    for (const item of matched) {
      if (isWorkItemDone(item)) done.push(item);
      else active.push(item);
    }
    return active.concat(done);
  }

  function renderWorkRowHtml(item, snap, nowMs) {
    const overlap = resolveWorkClaimsAndRuns(item, snap);
    const meta = workItemStateMeta(item, snap, overlap);
    const isSel = item.id === state.selectedWorkId;
    const ownerMeta = item.owner ? partyInfo(item.owner) : null;
    const ownerColor = item.owner ? identityColor(item.owner) : "var(--warn)";
    const ownerInitial = ownerMeta && ownerMeta.name ? ownerMeta.name.charAt(0).toUpperCase() : "?";

    const whoHtml = item.owner
      ? `<span class="work-who"><span class="work-who-ava" style="background:${ownerColor}">${esc(ownerInitial)}</span>${esc(ownerMeta.name)}</span>`
      : `<span class="work-who-unassigned" title="Broadcast work without a single named owner">⚠ No single owner</span>`;

    const prHtml = item.pr ? `<span class="mono">PR ${esc(item.pr)}</span>` : "";
    const rel = item.stageVerification && item.stageVerification.release;
    const age = formatRelativeAge(item.updatedAt || item.startedAt, nowMs);
    let originHtml = "";
    if (meta.stage === "released" && rel && rel.version) {
      originHtml = `<span class="mono">v${esc(rel.version)}</span>`;
    } else if (meta.stage === "merged") {
      originHtml = `<span>merged${age ? ` ${esc(age)} ago` : ""}</span>`;
    } else if (item.originAsk) {
      originHtml = `<span>from ${esc(item.originAsk)}${age ? ` · ${esc(age)}` : ""}</span>`;
    } else if (age) {
      originHtml = `<span>${esc(age)}</span>`;
    }

    const claimBadge = overlap.claims.length
      ? `<span class="work-sub-pill is-claim" title="${esc(overlap.claims.map((c) => `${c.owner}: ${c.slug} (${(c.paths || []).join(", ")})`).join(" | "))}">⚑ ${overlap.claims.length} claim${overlap.claims.length === 1 ? "" : "s"}</span>`
      : "";
    const overlapBadge = overlap.concurrentRuns.length > 1
      ? `<span class="work-sub-pill is-overlap" title="Multiple agents running on this work item">⚠ ${overlap.concurrentRuns.length} concurrent runs</span>`
      : (overlap.conflictingClaims.length
        ? `<span class="work-sub-pill is-overlap" title="Another agent holds an active claim on this repository">⚠ ${overlap.conflictingClaims.length} other claim${overlap.conflictingClaims.length === 1 ? "" : "s"}</span>`
        : "");

    const stageIdx = Math.max(0, WORK_STAGES.indexOf(meta.stage));
    const stepsHtml = WORK_STAGES.map((st, idx) => {
      let cls = "work-step";
      if (idx < stageIdx) cls += " is-done";
      else if (idx === stageIdx) {
        if (meta.blocked) cls += " is-blk";
        else if (meta.done || meta.stage === "merged" || meta.stage === "released") cls += " is-ok";
        else cls += " is-now";
        if (meta.running) cls += " is-running";
      }
      return `<i class="${cls}"></i>`;
    }).join("");

    const labelsHtml = WORK_STAGES.map((st, idx) => {
      const isCur = idx === stageIdx;
      const lbl = (isCur && meta.blocked) ? "Blocked" : WORK_STAGE_LABELS[st];
      const cls = isCur ? (meta.blocked ? "is-blk" : "is-active") : "";
      return `<span${cls ? ` class="${cls}"` : ""}>${esc(lbl)}</span>`;
    }).join("");

    return `
      <div class="work-row${isSel ? " is-selected" : ""}${meta.done ? " is-done" : ""}" role="option" tabindex="-1" aria-selected="${isSel ? "true" : "false"}" data-work-id="${esc(item.id)}" style="--row-accent:${ownerColor}">
        <div class="work-row-main">
          <div class="work-row-title">${esc(item.title || item.id)}</div>
          <div class="work-row-sub">
            ${whoHtml}
            ${prHtml}
            ${originHtml}
            ${claimBadge}
            ${overlapBadge}
          </div>
        </div>
        <div class="work-track-wrap" aria-label="Stage: ${esc(meta.blocked ? "Blocked" : WORK_STAGE_LABELS[meta.stage])}">
          <div class="work-track">${stepsHtml}</div>
          <div class="work-track-labels">${labelsHtml}</div>
        </div>
        <div class="work-row-state">
          <span class="work-chip ${meta.cls}">${esc(meta.label)}</span>
        </div>
      </div>
    `;
  }

  const WORK_VIEW_MODES = ["overview", "matrix", "list"];

  function applyWorkView(view, persist = true) {
    const next = WORK_VIEW_MODES.includes(view) ? view : "overview";
    state.workView = next;
    const pane = $("work-pane-work");
    if (pane && pane.dataset) pane.dataset.workView = next;
    const sw = $("work-view-switcher");
    if (sw) {
      sw.querySelectorAll(".work-view-btn[data-work-view-btn]").forEach((btn) => {
        const on = btn.dataset.workViewBtn === next;
        btn.classList.toggle("active", on);
        btn.setAttribute("aria-selected", on ? "true" : "false");
      });
    }
    if (persist) {
      try { savePref("latchcrew.workView", next); } catch (_) {}
    }
    if (state.snap) {
      renderWorkOverview(state.snap, true);
    }
  }

  function claimsForAgent(letter, name, claims) {
    const list = Array.isArray(claims) ? claims : [];
    const lLow = String(letter || "").trim().toLowerCase();
    const nLow = String(name || "").trim().toLowerCase();
    return list.filter((cl) => {
      if (!cl) return false;
      const clLetter = String(cl.ownerLetter || "").trim().toLowerCase();
      const clOwner = String(cl.owner || "").trim().toLowerCase();
      return (lLow && (clLetter === lLow || clOwner === lLow)) || (nLow && clOwner === nLow);
    });
  }

  function claimOwnerLetter(cl, snap) {
    if (!cl) return "";
    if (cl.ownerLetter && AGENT_LETTERS.includes(cl.ownerLetter)) return cl.ownerLetter;
    const raw = String(cl.owner || "").trim().toLowerCase();
    if (!raw) return "";
    const agents = Array.isArray(snap && snap.agents) ? snap.agents : [];
    const found = agents.find((a) => a && (String(a.letter || "").toLowerCase() === raw || String(a.name || "").toLowerCase() === raw));
    if (found) return found.letter;
    for (const l of AGENT_LETTERS) {
      if ((AGENT_STYLE[l] && AGENT_STYLE[l].name || "").toLowerCase() === raw) return l;
    }
    return "";
  }

  function claimMatchesWorkRepo(cl, item, snap) {
    const repo = String(cl && cl.repo || "").trim().toLowerCase().replace(/\\/g, "/").replace(/\/+$/, "");
    if (!repo) return true;
    const data = resolveProjectsData(snap);
    const list = data.projects || [];
    let proj = null;
    if (item && item.project) {
      proj = list.find((p) => p && p.id === item.project) || null;
      if (!proj) {
        return repo === String(item.project).trim().toLowerCase();
      }
    } else {
      proj = resolveWorkProject(item, snap);
    }
    if (!proj) return false;
    const repoBase = repo.split("/").pop();
    const projName = String(proj.name || "").trim().toLowerCase();
    const projPath = String(proj.path || "").trim().toLowerCase().replace(/\\/g, "/").replace(/\/+$/, "");
    const projPathBase = projPath ? projPath.split("/").pop() : "";
    const projRemote = String(proj.remote || "").trim().toLowerCase().replace(/\.git$/, "").replace(/\/+$/, "");
    const projRemoteBase = projRemote ? projRemote.split("/").pop() : "";
    if (projPath && (repo === projPath || repo.startsWith(`${projPath}/`) || projPath.startsWith(`${repo}/`))) return true;
    if (projName && (repo === projName || repoBase === projName)) return true;
    if (projPathBase && (repo === projPathBase || repoBase === projPathBase)) return true;
    if (projRemoteBase && (repo === projRemoteBase || repoBase === projRemoteBase)) return true;
    return false;
  }

  function findWorkItemForClaim(cl, snap) {
    if (!cl) return null;
    const items = Array.isArray(snap && snap.workItems) ? snap.workItems : [];
    const slugLow = String(cl.slug || "").trim().toLowerCase();
    const slugWords = slugLow.replace(/[-_]+/g, " ").trim();
    const ownerL = claimOwnerLetter(cl, snap);
    const activeSameRepo = items.filter((w) => w && !isWorkItemDone(w) && w.stage !== "released" && w.released !== "verified" && claimMatchesWorkRepo(cl, w, snap));
    if (!activeSameRepo.length) return null;

    const explicitMatch = (w) => {
      if (Array.isArray(w.claims) && w.claims.some((c) => c && String(c.slug || "").trim().toLowerCase() === slugLow)) {
        return true;
      }
      if (!slugLow) return false;
      const idLow = String(w.id || "").trim().toLowerCase();
      const originLow = String(w.originAsk || "").trim().toLowerCase();
      if (idLow && idLow === slugLow) return true;
      if (originLow && originLow === slugLow) return true;
      const prTag = w.pr ? `pr-${w.pr}` : "";
      const prCompact = w.pr ? `pr${w.pr}` : "";
      if (prTag && (slugLow === prTag || slugLow === prCompact || slugLow.startsWith(`${prTag}-`) || slugLow.startsWith(`${prCompact}-`))) {
        return true;
      }
      const itemMsgs = collectWorkItemMessages(w, snap);
      if (itemMsgs.some((m) => m && String(m.topic || "").trim().toLowerCase() === slugLow)) {
        return true;
      }
      if (slugWords && slugWords.length >= 3 && String(w.title || "").toLowerCase().includes(slugWords)) {
        return true;
      }
      return false;
    };

    if (ownerL) {
      const ownedMatch = activeSameRepo.find((w) => w.owner === ownerL && explicitMatch(w));
      if (ownedMatch) return ownedMatch;
    }
    return activeSameRepo.find((w) => explicitMatch(w)) || null;
  }

  function toggleWorkAgentFilter(agentName) {
    const target = String(agentName || "").trim();
    state.filterAgent = (state.filterAgent === target) ? "" : target;
    const af = $("agent-filters");
    if (af) af.querySelectorAll(".chip").forEach((c) => c.classList.toggle("active", c.dataset.agent === state.filterAgent));
    if (state.snap) {
      renderAgents(state.snap);
      renderWorkList(state.snap, true);
      renderWorkInspector(state.snap, true);
      renderFeed(state.snap, true);
    }
  }

  function syncWorkStageFilterUi() {
    const stageFilters = $("work-stage-filters");
    if (stageFilters) {
      const renderChipsHtml = () => WORK_STAGE_FILTER_CHIPS.map(({ key, label }) => {
        const on = key === state.workStageFilter;
        return `<button type="button" class="chip${on ? " active" : ""}" data-work-stage="${esc(key)}" aria-pressed="${on ? "true" : "false"}">${esc(label)}</button>`;
      }).join("");
      if (stageFilters.dataset.filtersReady !== "1") {
        stageFilters.innerHTML = renderChipsHtml();
        stageFilters.dataset.filtersReady = "1";
        stageFilters.dataset.renderedFilter = state.workStageFilter;
      } else {
        const btns = stageFilters.querySelectorAll(".chip[data-work-stage]");
        if (btns && btns.length) {
          btns.forEach((c) => {
            const on = (c.dataset.workStage || "") === state.workStageFilter;
            c.classList.toggle("active", on);
            c.setAttribute("aria-pressed", on ? "true" : "false");
          });
        } else if (stageFilters.dataset.renderedFilter !== state.workStageFilter) {
          stageFilters.innerHTML = renderChipsHtml();
          stageFilters.dataset.renderedFilter = state.workStageFilter;
        }
      }
    }
    const stagePill = $("work-stage-pill");
    if (stagePill) {
      const exactOnly = ["asked", "working", "pr", "review"].includes(state.workStageFilter);
      if (exactOnly) {
        const lbl = WORK_STAGE_LABELS[state.workStageFilter] || state.workStageFilter;
        stagePill.hidden = false;
        stagePill.innerHTML = `Stage: <strong>${esc(lbl)}</strong> ✕`;
      } else {
        stagePill.hidden = true;
        stagePill.innerHTML = "";
      }
    }
  }

  function applyWorkStageFilter(stageKey, opts = {}) {
    const map = {
      asked: "asked",
      working: "working",
      pr: "pr",
      review: "review",
      merged: "merged",
      released: "shipped",
      active: "active",
      needs: "needs",
      blocked: "blocked",
      done: "done",
      shipped: "shipped",
      resolved: "resolved",
    };
    const next = stageKey ? (map[stageKey] !== undefined ? map[stageKey] : stageKey) : "";
    const allowToggle = opts.toggle !== false;
    state.workStageFilter = (allowToggle && state.workStageFilter === next && next !== "") ? "" : next;
    syncWorkStageFilterUi();
    if (state.snap) {
      renderWorkList(state.snap, true);
      renderWorkInspector(state.snap, true);
    }
  }

  function renderWorkClaimsBar(snap, nowMs) {
    const barEl = $("work-claims-bar");
    const countEl = $("work-claims-count");
    const alertEl = $("work-claims-alert");
    const cardsEl = $("work-claims-cards");
    if (!barEl || !cardsEl) return;

    const claims = Array.isArray(snap && snap.claims) ? snap.claims : [];
    const agents = Array.isArray(snap && snap.agents) ? snap.agents : [];
    const runningAgents = agents.filter((a) => a && a.running && AGENT_LETTERS.includes(a.letter));
    const unclaimedRunners = runningAgents.filter((a) => !claimsForAgent(a.letter, a.name, claims).length);

    // Group claims by repo to highlight shared-repo activity
    const repoOwners = new Map();
    for (const cl of claims) {
      const repo = String(cl.repo || "workspace").trim().toLowerCase();
      if (!repoOwners.has(repo)) repoOwners.set(repo, new Set());
      repoOwners.get(repo).add(String(cl.owner || "?"));
    }
    const multiOwnerRepos = [];
    for (const [repo, owners] of repoOwners.entries()) {
      if (owners.size > 1) multiOwnerRepos.push({ repo, count: owners.size });
    }

    if (countEl) {
      countEl.textContent = claims.length ? `${claims.length} active` : "None active";
      countEl.className = "work-claims-count" + (claims.length ? " is-active" : "");
    }

    if (alertEl) {
      if (unclaimedRunners.length) {
        alertEl.hidden = false;
        alertEl.className = "work-claims-alert is-warn";
        alertEl.textContent = `⚠ ${unclaimedRunners.map((a) => a.name).join(", ")} running without a claim`;
      } else if (multiOwnerRepos.length) {
        alertEl.hidden = false;
        alertEl.className = "work-claims-alert is-info";
        alertEl.textContent = `⇄ ${multiOwnerRepos[0].count} agents actively claiming paths in ${multiOwnerRepos[0].repo}`;
      } else {
        alertEl.hidden = true;
        alertEl.textContent = "";
      }
    }

    barEl.classList.toggle("has-claims", claims.length > 0);
    barEl.classList.toggle("has-warning", unclaimedRunners.length > 0);

    if (!claims.length) {
      cardsEl.innerHTML = `<div class="work-claims-empty">No active file claims right now — agents lock paths via <code>bus.py claim</code> before editing so work never collides.</div>`;
      return;
    }

    cardsEl.innerHTML = claims.map((cl, idx) => {
      const ownerL = claimOwnerLetter(cl, snap);
      const ownerName = ownerL ? (partyInfo(ownerL).name || cl.owner) : (cl.owner || "Unknown");
      const color = ownerL ? identityColor(ownerL) : "var(--info)";
      const initial = ownerName.charAt(0).toUpperCase();
      const paths = Array.isArray(cl.paths) ? cl.paths : [];
      const shownPaths = paths.slice(0, 3);
      const extraPaths = paths.length - shownPaths.length;
      const age = cl.since ? formatRelativeAge(cl.since, nowMs) : "";
      const linked = findWorkItemForClaim(cl, snap);
      const pathChips = shownPaths.map((p) => `<span class="work-claim-path mono" title="${esc(p)}">${esc(p)}</span>`).join("")
        + (extraPaths > 0 ? `<span class="work-claim-path is-more" title="${esc(paths.slice(3).join(", "))}">+${extraPaths} more</span>` : "");
      const tip = [
        `${ownerName} claimed ${cl.slug}`,
        cl.repo ? `Repo: ${cl.repo}` : "",
        age ? `Held for ${age}` : "",
        paths.length ? `Paths: ${paths.join(", ")}` : "",
        linked ? `Click to inspect ${linked.id}: ${linked.title}` : `Click to filter by ${ownerName}`,
      ].filter(Boolean).join("\n");

      return `
        <button type="button" class="work-claim-card" data-claim-idx="${idx}" data-claim-owner="${esc(ownerName)}" data-claim-work="${esc(linked ? linked.id : "")}" style="--claim-color:${color}" title="${esc(tip)}">
          <div class="work-claim-card-top">
            <span class="work-who-ava" style="background:${color}">${esc(initial)}</span>
            <span class="work-claim-owner-name">${esc(ownerName)}</span>
            <span class="work-claim-slug mono">${esc(cl.slug || "claim")}</span>
            ${cl.repo ? `<span class="work-claim-repo">${esc(cl.repo)}</span>` : ""}
            ${age ? `<span class="work-claim-age">${esc(age)}</span>` : ""}
          </div>
          <div class="work-claim-paths-row">${pathChips || `<span class="work-claim-path is-more">(workspace lock)</span>`}</div>
        </button>
      `;
    }).join("");

    cardsEl.querySelectorAll(".work-claim-card").forEach((btn) => {
      btn.addEventListener("click", () => {
        const workId = btn.dataset.claimWork;
        const ownerName = btn.dataset.claimOwner;
        if (workId) {
          selectWorkItem(workId, { openDrawer: true });
        } else if (ownerName) {
          toggleWorkAgentFilter(ownerName);
        }
      });
    });
  }

  function renderWorkBranchGraph(snap, matched, nowMs) {
    const graphEl = $("work-branch-graph");
    const metaEl = $("work-branch-meta");
    if (!graphEl) return;

    const agents = (Array.isArray(snap && snap.agents) ? snap.agents : []).filter((a) => a && AGENT_LETTERS.includes(a.letter));
    const claims = Array.isArray(snap && snap.claims) ? snap.claims : [];
    const projData = resolveProjectsData(snap);
    const activeProj = (projData.projects || []).find((p) => p && (p.id === projData.active || p.active)) || (projData.projects || [])[0] || null;
    const baseBranch = (activeProj && activeProj.baseBranch) || "main";

    const items = Array.isArray(matched) ? matched : [];
    const unassignedItems = items.filter((w) => w && !w.owner && !isWorkItemDone(w) && w.stage !== "released" && w.released !== "verified");

    const lanes = agents.map((a) => {
      const bs = a.branchStatus || {};
      const branch = bs.branch
        || (activeProj && activeProj.branches && activeProj.branches[a.letter])
        || `${String(a.role || a.name || a.letter).toLowerCase().split(/\s+/)[0]}/main`;
      const owned = items.filter((w) => w && w.owner === a.letter);
      const activeOwned = owned.filter((w) => !isWorkItemDone(w) && w.stage !== "released" && w.released !== "verified");
      const recentShipped = owned.filter((w) => isWorkItemDone(w) || w.stage === "released" || w.released === "verified").slice(0, 1);
      const laneItems = activeOwned.slice(0, 4).concat(activeOwned.length < 3 ? recentShipped : []);
      const agentClaims = claimsForAgent(a.letter, a.name, claims);
      return {
        key: a.letter,
        letter: a.letter,
        name: a.name || partyInfo(a.letter).name,
        branch,
        color: identityColor(a.letter, a.color),
        running: Boolean(a.running),
        state: a.state || "idle",
        bs,
        claims: agentClaims,
        items: laneItems,
        totalOwned: owned.length,
        isUnassigned: false,
      };
    });

    if (unassignedItems.length) {
      lanes.push({
        key: "UNASSIGNED",
        letter: "",
        name: "Unassigned",
        branch: "broadcast / no owner",
        color: "var(--warn)",
        running: false,
        state: "warn",
        bs: null,
        claims: [],
        items: unassignedItems.slice(0, 4),
        totalOwned: unassignedItems.length,
        isUnassigned: true,
      });
    }

    const totalBranches = agents.length;
    const activeBranchItems = lanes.reduce((acc, l) => acc + l.items.filter((i) => i.stage !== "released").length, 0);
    if (metaEl) {
      metaEl.textContent = `${baseBranch} · ${totalBranches} crew branch${totalBranches === 1 ? "" : "es"} · ${activeBranchItems} in-flight`;
    }

    if (!lanes.length) {
      graphEl.innerHTML = `<div class="empty-state" style="padding:20px">Configure agents to visualize branch topology and work flow.</div>`;
      return;
    }

    const W = 760;
    const leftW = 186;
    const rightPad = 42;
    const stageSpan = W - leftW - rightPad;
    const stageXs = WORK_STAGES.map((_, idx) => Math.round(leftW + 24 + (idx / (WORK_STAGES.length - 1)) * (stageSpan - 48)));
    const trunkY = 44;
    const laneStep = 58;
    const firstLaneY = 98;
    const H = Math.max(150, firstLaneY + (lanes.length - 1) * laneStep + 46);

    // Find latest verified release version for trunk badge
    let latestReleaseVer = "";
    for (const w of (snap.workItems || [])) {
      const v = w && w.stageVerification && w.stageVerification.release && w.stageVerification.release.version;
      if (v) { latestReleaseVer = v; break; }
    }

    const svgParts = [];
    // Defs for handoff arrowheads
    svgParts.push(`
      <defs>
        <marker id="wbg-arrow-review" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M 0 1 L 7 4 L 0 7 z" fill="var(--info)" />
        </marker>
        <marker id="wbg-arrow-work" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M 0 1 L 7 4 L 0 7 z" fill="var(--accent)" />
        </marker>
      </defs>
    `);

    // Stage vertical guides & column headers
    WORK_STAGES.forEach((st, idx) => {
      const x = stageXs[idx];
      svgParts.push(`<line class="wbg-guide" x1="${x}" y1="22" x2="${x}" y2="${H - 12}" />`);
      svgParts.push(`<text class="wbg-stage-hdr" x="${x}" y="15" text-anchor="middle">${esc(WORK_STAGE_LABELS[st])}</text>`);
    });

    // Main trunk line
    const trunkX1 = leftW - 6;
    const trunkX2 = W - 18;
    svgParts.push(`<line class="wbg-trunk-line" x1="${trunkX1}" y1="${trunkY}" x2="${trunkX2}" y2="${trunkY}" />`);
    svgParts.push(`
      <g class="wbg-trunk-badge">
        <rect x="10" y="${trunkY - 12}" width="${leftW - 24}" height="24" rx="6" class="wbg-trunk-pill" />
        <circle cx="24" cy="${trunkY}" r="4.5" fill="var(--ok)" />
        <text x="35" y="${trunkY + 4}" class="wbg-trunk-text mono">${esc(baseBranch)}</text>
        ${latestReleaseVer ? `<text x="${leftW - 22}" y="${trunkY + 3.5}" text-anchor="end" class="wbg-trunk-ver mono">v${esc(latestReleaseVer)}</text>` : ""}
      </g>
    `);
    // Trunk head node
    svgParts.push(`<circle cx="${trunkX2}" cy="${trunkY}" r="4" fill="var(--ok)" />`);

    const laneYByLetter = new Map();
    const nodePosById = new Map();
    const handoffEdges = [];

    lanes.forEach((lane, idx) => {
      const ly = firstLaneY + idx * laneStep;
      if (lane.letter) laneYByLetter.set(lane.letter, ly);
      const isFiltered = state.filterAgent && state.filterAgent === lane.name;

      // Branch fork curve from trunk into lane
      const forkStartX = leftW + 2;
      const forkEndX = stageXs[0] - 4;
      const cpX = Math.round((forkStartX + forkEndX) / 2);
      const laneActive = lane.running || lane.items.some((i) => i.stage !== "released") || lane.claims.length > 0;
      svgParts.push(`<path class="wbg-branch-fork${laneActive ? " is-active" : ""}" d="M ${forkStartX} ${trunkY} C ${cpX} ${trunkY}, ${cpX} ${ly}, ${forkEndX} ${ly}" stroke="${lane.color}" />`);
      svgParts.push(`<line class="wbg-branch-rail${laneActive ? " is-active" : ""}" x1="${forkEndX}" y1="${ly}" x2="${trunkX2 - 8}" y2="${ly}" stroke="${lane.color}" />`);

      // Left branch label block (clickable to filter by agent)
      let deltaTxt = "";
      let deltaCls = "wbg-delta";
      if (lane.bs) {
        if (lane.bs.result === "SKIPPED" || lane.bs.result === "FAILED") {
          deltaTxt = lane.bs.result.toLowerCase();
          deltaCls = "wbg-delta is-err";
        } else if (lane.bs.ahead != null || lane.bs.behind != null) {
          const ah = lane.bs.ahead || 0;
          const bh = lane.bs.behind || 0;
          if (ah === 0 && bh === 0) {
            deltaTxt = "level";
            deltaCls = "wbg-delta is-ok";
          } else {
            deltaTxt = `↑${ah}${bh > 0 ? ` ↓${bh}` : ""}`;
            deltaCls = bh > 0 ? "wbg-delta is-warn" : "wbg-delta is-info";
          }
        }
      }
      const claimFlag = lane.claims.length ? ` ⚑${lane.claims.length}` : "";
      const initial = lane.isUnassigned ? "!" : (lane.name.charAt(0).toUpperCase() || "?");
      const brShort = lane.branch.length > 18 ? lane.branch.slice(0, 17) + "…" : lane.branch;

      svgParts.push(`
        <g class="wbg-lane-label${isFiltered ? " is-selected" : ""}" data-graph-agent="${esc(lane.isUnassigned ? "" : lane.name)}" role="button" tabindex="0">
          <title>${esc(`${lane.name} · ${lane.branch}${deltaTxt ? ` (${deltaTxt})` : ""}${lane.claims.length ? ` · Claims: ${lane.claims.map((c) => c.slug).join(", ")}` : ""}`)}</title>
          <rect x="10" y="${ly - 18}" width="${leftW - 24}" height="36" rx="8" class="wbg-lane-bg${isFiltered ? " is-selected" : ""}" />
          <circle cx="26" cy="${ly}" r="10" fill="${lane.color}" />
          <text x="26" y="${ly + 3.5}" text-anchor="middle" class="wbg-ava-txt">${esc(initial)}</text>
          ${lane.running ? `<circle cx="34" cy="${ly - 8}" r="3.5" fill="var(--ok)" stroke="var(--surface-1)" stroke-width="1.5" />` : ""}
          <text x="42" y="${ly - 3}" class="wbg-agent-name">${esc(lane.name)}${claimFlag ? `<tspan class="wbg-claim-tag">${esc(claimFlag)}</tspan>` : ""}</text>
          <text x="42" y="${ly + 11}" class="wbg-branch-name mono">${esc(brShort)}</text>
          ${deltaTxt ? `<text x="${leftW - 20}" y="${ly - 3}" text-anchor="end" class="${deltaCls} mono">${esc(deltaTxt)}</text>` : ""}
        </g>
      `);

      // Group items by stage index to avoid overlapping nodes in the same lane+stage
      const byStage = new Map();
      for (const it of lane.items) {
        const overlap = resolveWorkClaimsAndRuns(it, snap);
        const meta = workItemStateMeta(it, snap, overlap);
        const sIdx = Math.max(0, WORK_STAGES.indexOf(meta.stage));
        if (!byStage.has(sIdx)) byStage.set(sIdx, []);
        byStage.get(sIdx).push({ item: it, meta, overlap });
      }

      for (const [sIdx, bucket] of byStage.entries()) {
        const baseX = stageXs[sIdx];
        bucket.forEach((entry, bIdx) => {
          const { item, meta } = entry;
          const spread = bucket.length > 1 ? (bIdx - (bucket.length - 1) / 2) * 26 : 0;
          const nx = Math.max(leftW + 18, Math.min(trunkX2 - 14, Math.round(baseX + spread)));
          const ny = ly;
          nodePosById.set(item.id, { x: nx, y: ny, lane, item, meta });

          // Merge-back Bezier curve into main trunk for merged or shipped items
          if (meta.stage === "merged" || meta.stage === "released") {
            const mergeX = Math.min(trunkX2 - 8, nx + 26);
            svgParts.push(`<path class="wbg-merge-arc" d="M ${nx} ${ny} C ${nx + 14} ${ny}, ${mergeX - 10} ${trunkY}, ${mergeX} ${trunkY}" stroke="var(--ok)" />`);
            svgParts.push(`<circle cx="${mergeX}" cy="${trunkY}" r="3.5" fill="var(--ok)" />`);
          }

          // Collect cross-agent handoff/review arcs
          const reviewTargets = Array.isArray(item.reviewPending) ? item.reviewPending : [];
          const reviewedSet = new Set(Array.isArray(item.reviewedBy) ? item.reviewedBy : []);
          const lastReview = Array.isArray(item.handoffs)
            ? [...item.handoffs].reverse().find((h) => h && h.purpose === "review")
            : null;
          const reviewAuthor = (lastReview && lastReview.from) || lane.letter;
          if (meta.stage === "review" && reviewTargets.length) {
            for (const target of reviewTargets) {
              if (target === "all") {
                for (const other of lanes) {
                  if (other.letter && other.letter !== lane.letter && other.letter !== reviewAuthor && !reviewedSet.has(other.letter)) {
                    handoffEdges.push({ fromId: item.id, toLetter: other.letter, kind: "review", label: item.pr ? `PR #${item.pr}` : item.id });
                  }
                }
              } else if (target && target !== lane.letter && target !== reviewAuthor && !reviewedSet.has(target)) {
                handoffEdges.push({ fromId: item.id, toLetter: target, kind: "review", label: item.pr ? `PR #${item.pr}` : item.id });
              }
            }
          } else if (Array.isArray(item.handoffs) && item.handoffs.length && meta.stage !== "released" && meta.stage !== "merged") {
            const lastH = item.handoffs[item.handoffs.length - 1];
            if (lastH && lastH.from && Array.isArray(lastH.to)) {
              for (const t of lastH.to) {
                if (t && t !== "all" && t !== lane.letter && laneYByLetter.has(t)) {
                  handoffEdges.push({ fromId: item.id, toLetter: t, kind: lastH.purpose === "review" ? "review" : "work", label: lastH.purpose === "review" ? "review" : "handoff" });
                }
              }
            }
          }
        });
      }
    });

    // Draw cross-lane handoff & review curves underneath nodes
    const seenEdges = new Set();
    for (const edge of handoffEdges) {
      const fromPos = nodePosById.get(edge.fromId);
      const toY = laneYByLetter.get(edge.toLetter);
      if (!fromPos || toY == null || toY === fromPos.y) continue;
      const key = `${edge.fromId}->${edge.toLetter}`;
      if (seenEdges.has(key)) continue;
      seenEdges.add(key);
      const ctrlX = fromPos.x + 30;
      const targetX = fromPos.x + 8;
      const marker = edge.kind === "review" ? "url(#wbg-arrow-review)" : "url(#wbg-arrow-work)";
      const stroke = edge.kind === "review" ? "var(--info)" : "var(--accent)";
      svgParts.push(`<path class="wbg-handoff-arc" d="M ${fromPos.x} ${fromPos.y} Q ${ctrlX} ${(fromPos.y + toY) / 2}, ${targetX} ${toY + (toY > fromPos.y ? -9 : 9)}" stroke="${stroke}" marker-end="${marker}" />`);
    }

    // Draw interactive work nodes on top
    for (const [id, pos] of nodePosById.entries()) {
      const { x, y, lane, item, meta } = pos;
      const isSel = id === state.selectedWorkId;
      let fill = "var(--surface-1)";
      let stroke = lane.color;
      let glyph = "";
      let glyphFill = "var(--id-monogram-on)";

      if (meta.blocked) {
        fill = "var(--err)";
        stroke = "var(--err)";
        glyph = "!";
      } else if (meta.done || meta.stage === "merged" || meta.stage === "released") {
        fill = "var(--ok)";
        stroke = "var(--ok)";
        glyph = "✓";
      } else if (item.state === "waiting_on_you") {
        fill = "var(--warn)";
        stroke = "var(--warn)";
        glyph = "?";
      } else if (meta.running) {
        fill = lane.color;
        stroke = lane.color;
        glyph = "●";
      } else {
        fill = "var(--surface-1)";
        stroke = lane.color;
        glyph = "";
      }

      const tag = item.pr ? `#${item.pr}` : item.id;
      const age = formatRelativeAge(item.updatedAt || item.startedAt, nowMs);
      const tip = [
        `${item.id}${item.pr ? ` (PR #${item.pr})` : ""}: ${item.title}`,
        `Owner: ${lane.name} · Stage: ${WORK_STAGE_LABELS[meta.stage]} (${meta.label})`,
        item.branch ? `Branch: ${item.branch}` : "",
        age ? `Updated ${age} ago` : "",
      ].filter(Boolean).join("\n");

      svgParts.push(`
        <g class="wbg-node${isSel ? " is-selected" : ""}${meta.running ? " is-running" : ""}" data-work-id="${esc(id)}" role="button" tabindex="0">
          <title>${esc(tip)}</title>
          ${meta.running ? `<circle class="wbg-pulse-ring" cx="${x}" cy="${y}" r="13" stroke="${lane.color}" />` : ""}
          ${isSel ? `<circle class="wbg-select-ring" cx="${x}" cy="${y}" r="13" />` : ""}
          <circle cx="${x}" cy="${y}" r="8.5" fill="${fill}" stroke="${stroke}" stroke-width="2.2" />
          ${glyph ? `<text x="${x}" y="${y + 3.5}" text-anchor="middle" class="wbg-node-glyph" fill="${glyphFill}">${esc(glyph)}</text>` : `<circle cx="${x}" cy="${y}" r="3" fill="${lane.color}" />`}
          <text x="${x}" y="${y + 21}" text-anchor="middle" class="wbg-node-tag mono">${esc(tag)}</text>
        </g>
      `);
    }

    graphEl.innerHTML = `<svg class="wbg-svg" viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Branch and work flow graph">${svgParts.join("")}</svg>`;

    graphEl.querySelectorAll(".wbg-node[data-work-id]").forEach((node) => {
      node.addEventListener("click", () => {
        selectWorkItem(node.dataset.workId, { openDrawer: true });
      });
    });
    graphEl.querySelectorAll(".wbg-lane-label[data-graph-agent]").forEach((lbl) => {
      lbl.addEventListener("click", () => {
        const ag = lbl.dataset.graphAgent;
        if (ag) toggleWorkAgentFilter(ag);
      });
    });
  }

  function renderWorkActionMatrix(snap, matched) {
    const matEl = $("work-action-matrix");
    const metaEl = $("work-action-meta");
    if (!matEl) return;

    const allItems = Array.isArray(snap && snap.workItems) ? snap.workItems : [];
    const activeItems = (Array.isArray(matched) ? matched : allItems).filter((w) => w && w.stage !== "released" && w.released !== "verified" && !(isWorkItemDone(w) && w.stage !== "merged"));
    const activeWorkIds = new Set(activeItems.map((w) => w.id));
    const agents = (Array.isArray(snap && snap.agents) ? snap.agents : []).filter((a) => a && AGENT_LETTERS.includes(a.letter));
    const claims = Array.isArray(snap && snap.claims) ? snap.claims : [];
    const needs = Array.isArray(snap && snap.needs) ? snap.needs : [];
    const openAsks = Array.isArray(snap && snap.openAsks) ? snap.openAsks : [];

    // Resolve any message or open ask ID inside a thread back to its Work item root.
    const workByMsgId = new Map();
    for (const w of allItems) {
      if (!w || !w.id) continue;
      workByMsgId.set(w.id, w);
      for (const mid of (Array.isArray(w.messageIds) ? w.messageIds : [])) {
        if (mid) workByMsgId.set(mid, w);
      }
      for (const aid of (Array.isArray(w.openAsks) ? w.openAsks : [])) {
        if (aid) workByMsgId.set(aid, w);
      }
    }
    const openAskById = new Map();
    for (const oa of openAsks) {
      if (oa && oa.id) openAskById.set(oa.id, oa);
    }
    const isAskWaitingOn = (oa, letter, name) => {
      if (!oa) return false;
      const wLetters = Array.isArray(oa.waitingLetters) ? oa.waitingLetters.map((x) => String(x).toUpperCase()) : [];
      if (letter && wLetters.includes(letter.toUpperCase())) return true;
      const wNames = Array.isArray(oa.waiting) ? oa.waiting.map((x) => String(x).toLowerCase()) : [];
      return (letter && wNames.includes(letter.toLowerCase()))
        || (name && wNames.includes(String(name).toLowerCase()));
    };
    const isFilterActive = Boolean(state.filterAgent || state.workSearch.trim() || state.workStageFilter);

    // 1. Owner (You) row
    const ownerName = (AGENT_STYLE.R && AGENT_STYLE.R.name) || "Owner";
    const ownerActions = [];
    const seenOwnerAskIds = new Set();
    const needsById = new Map();
    for (const n of needs) {
      if (n && n.key && n.key.startsWith("msg:") && n.id) needsById.set(n.id, n);
    }

    for (const w of activeItems) {
      const waiting = Array.isArray(w.waitingOn) ? w.waitingOn : [];
      if (w.state === "waiting_on_you" || waiting.includes("R")) {
        const wOpenAsks = Array.isArray(w.openAsks) ? w.openAsks : [];
        const ownerNeedAsks = wOpenAsks.filter((aid) => needsById.has(aid));
        const activeAskIds = ownerNeedAsks.length
          ? ownerNeedAsks
          : (wOpenAsks.length ? [wOpenAsks[wOpenAsks.length - 1]] : [w.originAsk || w.id]);
        seenOwnerAskIds.add(w.id);
        for (const aid of activeAskIds) {
          seenOwnerAskIds.add(aid);
          const needObj = needsById.get(aid);
          const askText = (needObj && needObj.text) || w.title || "";
          const isAppr = /approv/i.test(askText);
          ownerActions.push({
            label: isAppr ? `Approve ${w.pr ? `PR #${w.pr}` : aid}` : `Answer ${aid}`,
            cls: isAppr ? "is-acc" : "is-warn",
            workId: w.id,
            title: askText,
          });
        }
      }
    }
    for (const n of needs) {
      if (n.key && n.key.startsWith("msg:") && seenOwnerAskIds.has(n.id)) continue;
      const linkedWork = (n.key && n.key.startsWith("msg:") && n.id) ? workByMsgId.get(n.id) : null;
      if (linkedWork && !activeWorkIds.has(linkedWork.id) && isFilterActive) continue;
      const inActiveWork = Boolean(linkedWork && activeWorkIds.has(linkedWork.id));
      ownerActions.push({
        label: `${n.badge || "ACTION"} · ${String(n.text || n.id).slice(0, 26)}`,
        cls: n.severity === "error" ? "is-err" : "is-warn",
        workId: inActiveWork ? linkedWork.id : "",
        needKey: inActiveWork ? "" : (n.key || ""),
        title: n.text || "",
      });
    }
    const mergedNotReleased = activeItems.filter((w) => w.stage === "merged" && w.released !== "verified");
    if (mergedNotReleased.length) {
      ownerActions.push({
        label: `Ship ${mergedNotReleased.length} merged`,
        cls: "is-ok",
        workId: mergedNotReleased[0].id,
        title: mergedNotReleased.map((w) => `${w.id}: ${w.title}`).join("\n"),
      });
    }

    const rows = [];
    rows.push({
      key: "R",
      name: ownerName,
      role: "owner",
      color: identityColor("R"),
      initial: ownerName.charAt(0).toUpperCase(),
      statusLabel: ownerActions.length ? `${ownerActions.length} action${ownerActions.length === 1 ? "" : "s"}` : "All clear",
      statusCls: ownerActions.length ? "is-acc" : "is-ok",
      actions: ownerActions.slice(0, 4),
      extraActions: Math.max(0, ownerActions.length - 4),
      owned: [],
      claims: [],
      branchText: "",
    });

    let totalAgentActions = 0;
    let totalRunning = 0;

    for (const a of agents) {
      if (a.running) totalRunning++;
      const aClaims = claimsForAgent(a.letter, a.name, claims);
      const aOwned = activeItems.filter((w) => w.owner === a.letter);
      const aActions = [];
      const handledAskWorkIds = new Set();
      const seenAskIds = new Set();

      // Open asks waiting on this agent (resolved to each ask's own Work thread root)
      for (const oa of openAsks) {
        if (!oa || !oa.id || seenAskIds.has(oa.id)) continue;
        if (!isAskWaitingOn(oa, a.letter, a.name)) continue;
        const linkedWork = workByMsgId.get(oa.id) || null;
        if (linkedWork) {
          if (!activeWorkIds.has(linkedWork.id)) continue;
          seenAskIds.add(oa.id);
          handledAskWorkIds.add(linkedWork.id);
          aActions.push({
            label: `Reply ${oa.id}`,
            cls: "is-acc",
            workId: linkedWork.id,
            title: oa.text || linkedWork.title,
          });
        } else if (!isFilterActive) {
          seenAskIds.add(oa.id);
          aActions.push({
            label: `Reply ${oa.id}`,
            cls: "is-acc",
            needKey: oa.key || `msg:${oa.id}`,
            title: oa.text || oa.id,
          });
        }
      }
      // Fallback for snapshots where waitingOn names the agent without an entry in snap.openAsks
      for (const w of activeItems) {
        if (handledAskWorkIds.has(w.id)) continue;
        const waiting = Array.isArray(w.waitingOn) ? w.waitingOn : [];
        if (!waiting.includes(a.letter)) continue;
        const wOpenAsks = Array.isArray(w.openAsks) ? w.openAsks : [];
        const matchingOpen = wOpenAsks.filter((aid) => {
          if (seenAskIds.has(aid)) return false;
          const oa = openAskById.get(aid);
          return !oa || isAskWaitingOn(oa, a.letter, a.name);
        });
        const askId = matchingOpen.length ? matchingOpen[matchingOpen.length - 1] : (w.originAsk || w.id);
        if (seenAskIds.has(askId)) continue;
        seenAskIds.add(askId);
        handledAskWorkIds.add(w.id);
        aActions.push({
          label: `Reply ${askId}`,
          cls: "is-acc",
          workId: w.id,
          title: w.title,
        });
      }
      // Pending reviews for this agent
      for (const w of activeItems) {
        const lastReview = Array.isArray(w.handoffs)
          ? [...w.handoffs].reverse().find((h) => h && h.purpose === "review")
          : null;
        if (w.owner === a.letter || (lastReview && lastReview.from === a.letter)) continue;
        const rp = Array.isArray(w.reviewPending) ? w.reviewPending : [];
        const rb = Array.isArray(w.reviewedBy) ? w.reviewedBy : [];
        if ((rp.includes(a.letter) || (rp.includes("all") && !rb.includes(a.letter))) && w.stage === "review") {
          aActions.push({
            label: `Review ${w.pr ? `PR #${w.pr}` : w.id}`,
            cls: "is-info",
            workId: w.id,
            title: w.title,
          });
        }
      }
      // Blocked owned work
      for (const w of aOwned) {
        if (w.state === "blocked" || w.prReported === "failed") {
          aActions.push({
            label: `Unblock ${w.pr ? `PR #${w.pr}` : w.id}`,
            cls: "is-err",
            workId: w.id,
            title: w.title,
          });
        }
      }
      if (a.running && !aClaims.length) {
        aActions.push({
          label: "Claim paths",
          cls: "is-warn",
          agentName: a.name,
          title: `${a.name} is currently running without an active claim`,
        });
      }

      totalAgentActions += aActions.length;

      let statusLabel = "Idle";
      let statusCls = "";
      if (a.running) { statusLabel = "Running"; statusCls = "is-info"; }
      else if (a.state === "limited" || a.alertKind === "limit") { statusLabel = "Limited"; statusCls = "is-err"; }
      else if (a.state === "blocked" || a.state === "auth" || a.alertKind === "error") { statusLabel = "Blocked"; statusCls = "is-err"; }
      else if (aActions.length) { statusLabel = "Needs action"; statusCls = "is-warn"; }

      const bs = a.branchStatus || {};
      const branchText = bs.branch
        ? `${bs.branch}${bs.ahead != null ? ` ↑${bs.ahead}${bs.behind ? ` ↓${bs.behind}` : ""}` : (bs.result ? ` · ${bs.result.toLowerCase()}` : "")}`
        : "";

      rows.push({
        key: a.letter,
        name: a.name,
        role: a.role || "",
        color: identityColor(a.letter, a.color),
        initial: (a.name || a.letter).charAt(0).toUpperCase(),
        statusLabel,
        statusCls,
        actions: aActions.slice(0, 3),
        extraActions: Math.max(0, aActions.length - 3),
        owned: aOwned.slice(0, 3),
        extraOwned: Math.max(0, aOwned.length - 3),
        claims: aClaims,
        branchText,
      });
    }

    const unassigned = activeItems.filter((w) => !w.owner);
    if (unassigned.length) {
      rows.push({
        key: "UNASSIGNED",
        name: "Unassigned",
        role: "broadcast",
        color: "var(--warn)",
        initial: "!",
        statusLabel: `${unassigned.length} unowned`,
        statusCls: "is-warn",
        actions: unassigned.slice(0, 3).map((w) => ({
          label: `Assign ${w.id}`,
          cls: "is-warn",
          workId: w.id,
          title: w.title,
        })),
        extraActions: Math.max(0, unassigned.length - 3),
        owned: unassigned.slice(0, 3),
        extraOwned: Math.max(0, unassigned.length - 3),
        claims: [],
        branchText: "Needs 1 owner",
      });
    }

    if (metaEl) {
      const parts = [];
      if (ownerActions.length) parts.push(`${ownerActions.length} for ${ownerName}`);
      if (totalAgentActions) parts.push(`${totalAgentActions} crew action${totalAgentActions === 1 ? "" : "s"}`);
      if (totalRunning) parts.push(`${totalRunning} running`);
      metaEl.textContent = parts.length ? parts.join(" · ") : "Crew clear";
    }

    const tableRowsHtml = rows.map((r) => {
      const actionsHtml = r.actions.length
        ? r.actions.map((act) => `<button type="button" class="wam-pill ${act.cls}"${act.workId ? ` data-wam-work="${esc(act.workId)}"` : ""}${act.needKey ? ` data-wam-need="${esc(act.needKey)}"` : ""}${act.agentName ? ` data-wam-agent="${esc(act.agentName)}"` : ""} title="${esc(act.title || act.label)}">${esc(act.label)}</button>`).join("")
          + (r.extraActions ? `<span class="wam-more">+${r.extraActions}</span>` : "")
        : `<span class="wam-quiet">Clear</span>`;

      const ownedHtml = r.owned.length
        ? r.owned.map((w) => {
          const stLbl = WORK_STAGE_LABELS[w.stage] || w.stage;
          return `<button type="button" class="wam-work-chip" data-wam-work="${esc(w.id)}" title="${esc(`${w.id}: ${w.title} (${stLbl})`)}"><span class="mono">${esc(w.pr ? `#${w.pr}` : w.id)}</span> · ${esc(stLbl)}</button>`;
        }).join("") + (r.extraOwned ? `<span class="wam-more">+${r.extraOwned}</span>` : "")
        : `<span class="wam-quiet">—</span>`;

      const claimsHtml = r.claims.length
        ? r.claims.map((c) => `<span class="wam-claim-chip mono" title="${esc(`${c.slug}: ${(c.paths || []).join(", ")}`)}">⚑ ${esc(c.slug)}</span>`).join("")
        : (r.branchText ? `<span class="wam-branch mono">${esc(r.branchText)}</span>` : `<span class="wam-quiet">—</span>`);

      return `
        <tr class="wam-row${r.key === "R" ? " is-owner" : ""}${r.key === "UNASSIGNED" ? " is-unassigned" : ""}">
          <td class="wam-col-party">
            <button type="button" class="wam-party-btn" data-wam-party="${esc(r.key === "R" || r.key === "UNASSIGNED" ? "" : r.name)}">
              <span class="work-who-ava" style="background:${r.color}">${esc(r.initial)}</span>
              <span class="wam-party-meta">
                <span class="wam-party-name">${esc(r.name)}</span>
                <span class="work-chip wam-status-chip ${r.statusCls}">${esc(r.statusLabel)}</span>
              </span>
            </button>
          </td>
          <td class="wam-col-actions"><div class="wam-pill-group">${actionsHtml}</div></td>
          <td class="wam-col-owned"><div class="wam-pill-group">${ownedHtml}</div></td>
          <td class="wam-col-claims"><div class="wam-pill-group">${claimsHtml}</div></td>
        </tr>
      `;
    }).join("");

    matEl.innerHTML = `
      <table class="work-matrix-table">
        <thead>
          <tr>
            <th>Party</th>
            <th>Needs To Do</th>
            <th>In-Flight Work</th>
            <th>Claims / Branch</th>
          </tr>
        </thead>
        <tbody>${tableRowsHtml}</tbody>
      </table>
    `;

    matEl.querySelectorAll("[data-wam-work]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const wid = btn.dataset.wamWork;
        if (wid) selectWorkItem(wid, { openDrawer: true });
      });
    });
    matEl.querySelectorAll("[data-wam-need]").forEach((btn) => {
      btn.addEventListener("click", () => {
        setInspectorMode("triage", { openDrawer: true });
        if (btn.dataset.wamNeed && api() && typeof api().get_detail === "function") {
          openDetail(btn.dataset.wamNeed);
        }
      });
    });
    matEl.querySelectorAll("[data-wam-party]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const name = btn.dataset.wamParty;
        if (name) toggleWorkAgentFilter(name);
      });
    });
  }

  function renderWorkStageMatrix(snap, matched) {
    const ribbonEl = $("work-stage-ribbon");
    const matEl = $("work-stage-matrix");
    const metaEl = $("work-stage-meta");
    if (!matEl) return;

    const items = Array.isArray(matched) ? matched : [];
    const exactStageActive = WORK_STAGES.includes(state.workStageFilter) || state.workStageFilter === "shipped";
    const ribbonItems = exactStageActive ? filteredWorkItems(snap, { ignoreStageFilter: true }) : items;
    const agents = (Array.isArray(snap && snap.agents) ? snap.agents : []).filter((a) => a && AGENT_LETTERS.includes(a.letter));

    // Stage totals
    const totals = Object.fromEntries(WORK_STAGES.map((s) => [s, 0]));
    for (const w of ribbonItems) {
      const overlap = resolveWorkClaimsAndRuns(w, snap);
      const meta = workItemStateMeta(w, snap, overlap);
      if (totals[meta.stage] != null) totals[meta.stage]++;
    }

    if (metaEl) {
      const doneTotal = ribbonItems.filter((w) => isWorkItemDone(w) && w.stage !== "released" && w.released !== "verified").length;
      const activeTotal = Math.max(0, ribbonItems.length - totals.released - doneTotal);
      metaEl.textContent = `${activeTotal} in pipeline${doneTotal ? ` · ${doneTotal} done` : ""} · ${totals.released} shipped`;
    }

    if (ribbonEl) {
      ribbonEl.innerHTML = WORK_STAGES.map((st) => {
        const cnt = totals[st] || 0;
        const cls = st === "released" ? "is-ok" : (st === "merged" ? "is-warn" : (cnt > 0 ? "is-acc" : ""));
        const isSelected = (st === "released" && state.workStageFilter === "shipped") || state.workStageFilter === st;
        const tip = isSelected ? `Clear ${WORK_STAGE_LABELS[st]} filter` : `Filter by ${WORK_STAGE_LABELS[st]}`;
        return `<button type="button" class="stage-ribbon-pill ${cls}${isSelected ? " active" : ""}" data-ribbon-stage="${esc(st)}" aria-pressed="${isSelected ? "true" : "false"}" title="${esc(tip)}">${esc(WORK_STAGE_LABELS[st])} <strong>${cnt}</strong></button>`;
      }).join("");
      ribbonEl.querySelectorAll("[data-ribbon-stage]").forEach((btn) => {
        btn.addEventListener("click", () => applyWorkStageFilter(btn.dataset.ribbonStage));
      });
    }

    const rowDefs = agents.map((a) => ({
      key: a.letter,
      name: a.name,
      color: identityColor(a.letter, a.color),
      initial: (a.name || a.letter).charAt(0).toUpperCase(),
      filterName: a.name,
    }));
    const hasUnassigned = items.some((w) => !w.owner);
    if (hasUnassigned) {
      rowDefs.push({
        key: "UNASSIGNED",
        name: "Unassigned",
        color: "var(--warn)",
        initial: "!",
        filterName: "",
      });
    }

    const bodyRows = rowDefs.map((row) => {
      const cells = WORK_STAGES.map((st) => {
        const cellItems = items.filter((w) => {
          const matchesOwner = row.key === "UNASSIGNED" ? !w.owner : w.owner === row.key;
          if (!matchesOwner) return false;
          const overlap = resolveWorkClaimsAndRuns(w, snap);
          return workItemStateMeta(w, snap, overlap).stage === st;
        });
        if (!cellItems.length) {
          return `<td class="wsm-cell is-empty"><span class="wsm-zero">·</span></td>`;
        }
        let cellCls = "";
        const metas = cellItems.map((w) => workItemStateMeta(w, snap, resolveWorkClaimsAndRuns(w, snap)));
        if (metas.some((m) => m.blocked)) cellCls = "is-err";
        else if (cellItems.some((w) => w.state === "waiting_on_you")) cellCls = "is-acc";
        else if (metas.some((m) => m.running)) cellCls = "is-info";
        else if (st === "merged" || row.key === "UNASSIGNED") cellCls = "is-warn";
        else if (st === "released" || metas.every((m) => m.done)) cellCls = "is-ok";
        const tip = cellItems.map((w) => `${w.id}${w.pr ? ` (#${w.pr})` : ""}: ${w.title}`).join("\n");
        const singleId = cellItems.length === 1 ? cellItems[0].id : "";
        return `
          <td class="wsm-cell">
            <button type="button" class="wsm-cell-btn ${cellCls}" data-wsm-stage="${esc(st)}" data-wsm-agent="${esc(row.filterName)}" data-wsm-work="${esc(singleId)}" title="${esc(tip)}">${cellItems.length}</button>
          </td>
        `;
      }).join("");
      return `
        <tr>
          <th class="wsm-row-head">
            <button type="button" class="wsm-party-btn" data-wsm-agent="${esc(row.filterName)}">
              <span class="work-who-ava" style="background:${row.color}">${esc(row.initial)}</span>
              <span>${esc(row.name)}</span>
            </button>
          </th>
          ${cells}
        </tr>
      `;
    }).join("");

    matEl.innerHTML = `
      <table class="wsm-table">
        <thead>
          <tr>
            <th>Crew</th>
            ${WORK_STAGES.map((st) => `<th>${esc(WORK_STAGE_LABELS[st])}</th>`).join("")}
          </tr>
        </thead>
        <tbody>${bodyRows}</tbody>
      </table>
    `;

    matEl.querySelectorAll(".wsm-cell-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const wid = btn.dataset.wsmWork;
        const ag = btn.dataset.wsmAgent;
        const st = btn.dataset.wsmStage;
        if (wid) {
          selectWorkItem(wid, { openDrawer: true });
          return;
        }
        const prevAgent = state.filterAgent;
        if (ag) {
          state.filterAgent = ag;
          const af = $("agent-filters");
          if (af) af.querySelectorAll(".chip").forEach((c) => c.classList.toggle("active", c.dataset.agent === state.filterAgent));
        }
        applyWorkStageFilter(st, { toggle: !ag || prevAgent === ag });
        if (state.snap) renderAgents(state.snap);
      });
    });
    matEl.querySelectorAll(".wsm-party-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (btn.dataset.wsmAgent) toggleWorkAgentFilter(btn.dataset.wsmAgent);
      });
    });
  }

  function renderWorkClaimsMatrix(snap, nowMs) {
    const matEl = $("work-claims-matrix");
    const metaEl = $("work-claims-matrix-meta");
    if (!matEl) return;

    const claims = Array.isArray(snap && snap.claims) ? snap.claims : [];
    const agents = (Array.isArray(snap && snap.agents) ? snap.agents : []).filter((a) => a && AGENT_LETTERS.includes(a.letter));
    const unclaimedRunners = agents.filter((a) => a.running && !claimsForAgent(a.letter, a.name, claims).length);

    if (metaEl) {
      metaEl.textContent = `${claims.length} active lock${claims.length === 1 ? "" : "s"}${unclaimedRunners.length ? ` · ${unclaimedRunners.length} unclaimed runner${unclaimedRunners.length === 1 ? "" : "s"}` : ""}`;
    }

    if (!claims.length && !unclaimedRunners.length) {
      matEl.innerHTML = `<div class="work-claims-empty">No active file claims or running agents.</div>`;
      return;
    }

    const rowsHtml = claims.map((cl) => {
      const ownerL = claimOwnerLetter(cl, snap);
      const ownerName = ownerL ? (partyInfo(ownerL).name || cl.owner) : (cl.owner || "Unknown");
      const color = ownerL ? identityColor(ownerL) : "var(--info)";
      const age = cl.since ? formatRelativeAge(cl.since, nowMs) : "—";
      const linked = findWorkItemForClaim(cl, snap);
      const paths = Array.isArray(cl.paths) ? cl.paths : [];
      return `
        <tr>
          <td class="mono"><strong>${esc(cl.slug || "claim")}</strong></td>
          <td><span class="work-who"><span class="work-who-ava" style="background:${color}">${esc(ownerName.charAt(0).toUpperCase())}</span>${esc(ownerName)}</span></td>
          <td class="mono">${esc(cl.repo || "—")}</td>
          <td class="mono wcm-paths">${esc(paths.join(", ") || "—")}</td>
          <td>${esc(age)}</td>
          <td>${linked ? `<button type="button" class="wam-work-chip" data-wcm-work="${esc(linked.id)}">${esc(linked.pr ? `PR #${linked.pr}` : linked.id)}</button>` : `<span class="wam-quiet">—</span>`}</td>
          <td><span class="work-chip is-info">Locked</span></td>
        </tr>
      `;
    });

    for (const a of unclaimedRunners) {
      const color = identityColor(a.letter, a.color);
      rowsHtml.push(`
        <tr>
          <td class="mono wam-quiet">(none)</td>
          <td><span class="work-who"><span class="work-who-ava" style="background:${color}">${esc(a.name.charAt(0).toUpperCase())}</span>${esc(a.name)}</span></td>
          <td class="mono">—</td>
          <td class="wam-quiet">Running without a file claim</td>
          <td>live</td>
          <td>—</td>
          <td><span class="work-chip is-warn">Unclaimed</span></td>
        </tr>
      `);
    }

    matEl.innerHTML = `
      <table class="work-matrix-table">
        <thead>
          <tr>
            <th>Slug</th>
            <th>Owner</th>
            <th>Repo</th>
            <th>Paths</th>
            <th>Age</th>
            <th>Work</th>
            <th>Status</th>
          </tr>
        </thead>
        <tbody>${rowsHtml.join("")}</tbody>
      </table>
    `;

    matEl.querySelectorAll("[data-wcm-work]").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (btn.dataset.wcmWork) selectWorkItem(btn.dataset.wcmWork, { openDrawer: true });
      });
    });
  }

  function renderWorkOverview(snap, force = false) {
    if (!snap) return;
    const matched = filteredWorkItems(snap);
    const nowMs = Date.now();
    const listMeta = $("work-list-meta");
    if (listMeta) {
      const total = Array.isArray(snap.workItems) ? snap.workItems.length : 0;
      listMeta.textContent = matched.length === total
        ? `${total} item${total === 1 ? "" : "s"}`
        : `${matched.length} of ${total} shown`;
    }

    const projData = resolveProjectsData(snap);
    const sig = JSON.stringify([
      state.workView,
      state.selectedWorkId,
      state.filterAgent,
      state.workSearch,
      state.workStageFilter,
      projData.active,
      snapshotMessageFingerprint(snap),
      (snap.claims || []).map((c) => `${c.owner}:${c.slug}:${c.repo || ""}:${(c.paths || []).join(",")}:${c.since || ""}`),
      (snap.needs || []).map((n) => `${n.key}:${n.badge}:${n.severity}`),
      (snap.openAsks || []).map((o) => `${o.id}:${(o.waiting || []).join(",")}`),
      (snap.agents || []).map((a) => `${a.letter}:${a.running}:${a.state}:${a.status}:${a.branchStatus ? `${a.branchStatus.branch}:${a.branchStatus.ahead}:${a.branchStatus.behind}:${a.branchStatus.result}` : ""}`),
      matched.map((it) => `${it.id}:${it.title || ""}:${it.stage}:${it.state}:${it.owner}:${it.pr}:${it.prReported || ""}:${it.updatedAt || ""}:${it.merged}:${it.released}:${(it.messageIds || []).join(",")}:${(it.openAsks || []).join(",")}:${(it.waitingOn || []).join(",")}:${(it.reviewPending || []).join(",")}:${(it.reviewedBy || []).join(",")}:${(it.handoffs || []).map((h) => h && h.id).join(",")}:${(it.resolution && it.resolution.outcome) || ""}`),
    ]);
    if (!force && sig === state.lastWorkOverviewSig) return;
    state.lastWorkOverviewSig = sig;

    renderWorkClaimsBar(snap, nowMs);
    renderWorkBranchGraph(snap, matched, nowMs);
    renderWorkActionMatrix(snap, matched);
    renderWorkStageMatrix(snap, matched);
    renderWorkClaimsMatrix(snap, nowMs);
  }

  function renderWorkList(snap, force = false) {
    const listEl = $("work-list");
    const foldWrap = $("work-shipped-fold");
    const foldBtn = $("btn-work-show-shipped");
    const foldList = $("work-shipped-list");
    const agentPill = $("work-agent-pill");
    if (!listEl || !snap) return;

    if (agentPill) {
      if (state.filterAgent) {
        agentPill.hidden = false;
        agentPill.innerHTML = `Crew: <strong>${esc(state.filterAgent)}</strong> ✕`;
      } else {
        agentPill.hidden = true;
        agentPill.innerHTML = "";
      }
    }

    syncWorkStageFilterUi();
    const nowMs = Date.now();
    const matched = filteredWorkItems(snap);
    const showFoldedInline = state.workStageFilter === "shipped" || state.workStageFilter === "done";
    const primary = [];
    const olderShipped = [];
    for (const item of matched) {
      if (!showFoldedInline && isShippedOlderThan24h(item, nowMs)) {
        olderShipped.push(item);
      } else {
        primary.push(item);
      }
    }

    const visibleIds = primary.map((it) => it.id).concat(state.showOlderShipped ? olderShipped.map((it) => it.id) : []);
    state.visibleWorkIds = visibleIds;
    if (visibleIds.length && !visibleIds.includes(state.selectedWorkId)) {
      const allIds = new Set((snap.workItems || []).map((it) => it.id));
      if (!state.selectedWorkId || !allIds.has(state.selectedWorkId)) {
        state.selectedWorkId = visibleIds[0];
      }
    } else if (!state.selectedWorkId && matched.length) {
      state.selectedWorkId = matched[0].id;
    }

    renderWorkOverview(snap, force);

    const sig = JSON.stringify([
      state.selectedWorkId,
      state.filterAgent,
      state.workSearch,
      state.workStageFilter,
      state.showOlderShipped,
      snapshotMessageFingerprint(snap),
      (snap.claims || []).map((c) => `${c.owner}:${c.slug}:${(c.paths || []).length}`),
      (snap.agents || []).map((a) => `${a.letter}:${a.running}:${a.state}:${a.status}`),
      matched.map((it) => `${it.id}:${it.title || ""}:${it.stage}:${it.state}:${it.owner}:${it.pr}:${it.prReported || ""}:${it.updatedAt || ""}:${it.merged}:${it.released}:${(it.openAsks || []).join(",")}:${(it.messageIds || []).join(",")}:${(it.resolution && it.resolution.outcome) || ""}`),
    ]);
    if (!force && sig === state.lastWorkSig) return;
    state.lastWorkSig = sig;

    if (!primary.length && !olderShipped.length) {
      listEl.innerHTML = `<div class="empty-state" style="padding:28px">${(snap.workItems || []).length ? "No work items match the current filter." : "No work items yet. Post an ask or handoff to start tracking work."}</div>`;
    } else if (!primary.length && olderShipped.length) {
      listEl.innerHTML = `<div class="empty-state" style="padding:20px">All matching items shipped over 24 hours ago.</div>`;
    } else {
      listEl.innerHTML = primary.map((it) => renderWorkRowHtml(it, snap, nowMs)).join("");
    }

    if (foldWrap && foldBtn && foldList) {
      if (olderShipped.length > 0 && state.workStageFilter !== "shipped") {
        foldWrap.hidden = false;
        foldBtn.textContent = state.showOlderShipped
          ? `▾ Hide ${olderShipped.length} shipped item${olderShipped.length === 1 ? "" : "s"} (>24h)`
          : `▸ ${olderShipped.length} shipped item${olderShipped.length === 1 ? "" : "s"} older than 24h`;
        foldBtn.setAttribute("aria-expanded", state.showOlderShipped ? "true" : "false");
        foldList.hidden = !state.showOlderShipped;
        foldList.innerHTML = state.showOlderShipped
          ? olderShipped.map((it) => renderWorkRowHtml(it, snap, nowMs)).join("")
          : "";
      } else {
        foldWrap.hidden = true;
        foldList.hidden = true;
        foldList.innerHTML = "";
      }
    }

    const wireRows = (container) => {
      if (!container) return;
      container.querySelectorAll(".work-row[data-work-id]").forEach((row) => {
        row.addEventListener("click", () => {
          selectWorkItem(row.dataset.workId, { openDrawer: true });
        });
      });
    };
    wireRows(listEl);
    wireRows(foldList);
  }

  function selectWorkItem(workId, opts = {}) {
    if (!workId) return;
    let resolvedId = workId;
    const items = Array.isArray(state.snap && state.snap.workItems) ? state.snap.workItems : [];
    if (items.length && !items.some((w) => w && w.id === resolvedId)) {
      const byMsg = items.find((w) => w && (
        (Array.isArray(w.messageIds) && w.messageIds.includes(resolvedId))
        || (Array.isArray(w.openAsks) && w.openAsks.includes(resolvedId))
      ));
      if (byMsg) resolvedId = byMsg.id;
    }
    state.selectedWorkId = resolvedId;
    state.inspectorMode = "item";
    syncInspectorMode();
    if (opts.openDrawer && isNarrowInspectorViewport()) {
      toggleInspectorDrawer(true);
    }
    if (state.snap) {
      renderWorkList(state.snap, true);
      renderWorkInspector(state.snap, true);
    }
  }

  function stepWorkSelection(delta) {
    const ids = state.visibleWorkIds || [];
    if (!ids.length) return;
    const curIdx = ids.indexOf(state.selectedWorkId);
    let nextIdx;
    if (curIdx < 0) nextIdx = delta > 0 ? 0 : ids.length - 1;
    else nextIdx = Math.max(0, Math.min(ids.length - 1, curIdx + delta));
    const nextId = ids[nextIdx];
    if (!nextId) return;
    state.selectedWorkId = nextId;
    state.inspectorMode = "item";
    syncInspectorMode();
    if (state.snap) {
      renderWorkList(state.snap, true);
      renderWorkInspector(state.snap, true);
    }
    const row = document.querySelector(`.work-row[data-work-id="${nextId}"]`);
    if (row && typeof row.scrollIntoView === "function") {
      row.scrollIntoView({ block: "nearest" });
    }
  }

  function syncInspectorMode() {
    const mode = state.inspectorMode === "triage" ? "triage" : "item";
    state.inspectorMode = mode;
    const tabs = $("inspector-mode-tabs");
    if (tabs) {
      tabs.querySelectorAll(".inspector-mode-tab[data-inspector-mode]").forEach((btn) => {
        const on = btn.dataset.inspectorMode === mode;
        btn.classList.toggle("active", on);
        btn.setAttribute("aria-selected", on ? "true" : "false");
      });
    }
    const itemView = $("inspector-item-view");
    const triageView = $("inspector-triage-view");
    const flowView = $("inspector-flow-view");
    const onFlow = Boolean(flowView) && state.activeWorkTab === "flow";
    if (itemView) itemView.hidden = mode !== "item" || onFlow;
    if (flowView) flowView.hidden = mode !== "item" || !onFlow;
    if (triageView) triageView.hidden = mode !== "triage";
  }

  function setInspectorMode(mode, opts = {}) {
    state.inspectorMode = mode === "triage" ? "triage" : "item";
    if (state.activeWorkTab === "overview") switchWorkTab(state.flowMode);   // the dashboard has no inspector
    syncInspectorMode();
    if (opts.openDrawer && isNarrowInspectorViewport()) {
      toggleInspectorDrawer(true);
    }
    if (state.inspectorMode === "item" && state.snap) {
      renderWorkInspector(state.snap, true);
    }
  }

  function ensureWorkDetailLoaded(item) {
    if (!item || !item.id || window.__STATIC_SNAPSHOT__) return;
    if (!api() || typeof api().get_detail !== "function") return;
    const expectedIds = Array.isArray(item.messageIds) && item.messageIds.length ? item.messageIds : [item.id];
    const haveIds = new Set(collectWorkItemMessages(item, state.snap).map((m) => m.id));
    const missingIds = expectedIds.filter((id) =>
      id && !haveIds.has(id) && !state.workDetailPending.has(id) && !state.workDetailAttempted.has(id)
    );
    if (!missingIds.length) return;
    const toFetch = missingIds.slice(0, 8);
    toFetch.forEach((id) => state.workDetailPending.add(id));
    Promise.all(toFetch.map((id) =>
      Promise.resolve(api().get_detail(`msg:${id}`))
        .then((detail) => {
          state.workDetailPending.delete(id);
          state.workDetailAttempted.add(id);
          if (detail && Array.isArray(detail.history)) {
            for (const m of detail.history) {
              if (m && m.id) state.workMessageCache.set(m.id, m);
            }
            if (id === item.id) state.workDetailCache.set(item.id, detail.history);
          }
        })
        .catch(() => {
          state.workDetailPending.delete(id);
          state.workDetailAttempted.add(id);
        })
    )).then(() => {
      if (state.snap && state.selectedWorkId === item.id) {
        renderWorkInspector(state.snap, true);
      }
    });
  }

  function evidenceCellDisplay(key, entry) {
    const info = (entry && typeof entry === "object") ? entry : { status: "unknown" };
    const st = String(info.status || "unknown");
    const commitShort = info.commit ? String(info.commit).slice(0, 7) : "";
    const tipParts = [];
    if (info.messageId) tipParts.push(`from ${info.messageId}`);
    if (commitShort) tipParts.push(`commit ${commitShort}`);
    if (info.run) tipParts.push(`CI: ${info.run}`);
    if (info.installerSha256) tipParts.push(`SHA-256 ${String(info.installerSha256).slice(0, 12)}…`);

    if (st === "pass") {
      return { text: "pass ✓", cls: "is-ok", title: tipParts.join(" · ") || "Verified pass" };
    }
    if (st === "fail") {
      return { text: "fail ✕", cls: "is-err", title: tipParts.join(" · ") || "Reported failure" };
    }
    if (st === "stale") {
      const prev = info.reportedStatus ? `was ${info.reportedStatus}` : "stale";
      return {
        text: commitShort ? `stale (${commitShort})` : "stale",
        cls: "is-warn",
        title: [`Stale (${prev}) — newer commit or installer present`, ...tipParts].join(" · "),
      };
    }
    if (st === "not-run") {
      return {
        text: "not run",
        cls: key === "fresh-pc" ? "is-err" : "is-warn",
        title: tipParts.join(" · ") || "Explicitly marked not run",
      };
    }
    return {
      text: "not run",
      cls: key === "fresh-pc" ? "is-warn" : "is-muted",
      title: "No typed --evidence report for this commit yet",
    };
  }

  function renderBroadcastWarningHtml(targetKind, prefix) {
    const active = shownAgents.filter((l) => AGENT_LETTERS.includes(l));
    const ownerBtns = active.map((l) => {
      const p = partyInfo(l);
      return `<button type="button" class="broadcast-pick-btn" data-${prefix}-pick-owner="${esc(l)}">Assign ${esc(p.name)}</button>`;
    }).join("");
    const fyiBtn = prefix === "main"
      ? `<button type="button" class="broadcast-pick-btn" data-main-switch-fyi="1">Switch to !fyi</button><button type="button" class="broadcast-pick-btn" data-main-use-askall="1">Group question (/ask-all)</button>`
      : (targetKind === "handoff"
        ? `<button type="button" class="broadcast-pick-btn" data-insp-switch-fyi="1">Switch to FYI</button><button type="button" class="broadcast-pick-btn" data-insp-set-purpose="review">Review handoff (all)</button>`
        : `<button type="button" class="broadcast-pick-btn" data-insp-switch-fyi="1">Switch to FYI</button><button type="button" class="broadcast-pick-btn" data-insp-set-purpose="shared">Group question (all)</button>`);
    const kindWord = targetKind === "handoff" ? "Broadcast handoff" : "Broadcast ask";
    const groupHint = targetKind === "handoff"
      ? "or choose Review handoff for a group review."
      : (prefix === "main"
        ? "or use <code>/ask-all</code> for an intentional group question."
        : "or choose Group question for an intentional group question.");
    return `
      <div><strong>⚠ ${esc(kindWord)} has no single owner.</strong> Sending implementation work to everyone wakes all agents and risks overlapping PRs. Pick one owner, switch to FYI, ${groupHint}</div>
      <div class="broadcast-warn-actions">${ownerBtns}${fyiBtn}</div>
    `;
  }

  function syncInspectorComposerState(item) {
    const kindsWrap = $("insp-composer-kinds");
    const toSel = $("insp-composer-to");
    const warnEl = $("insp-broadcast-warn");
    const inp = $("insp-composer-input");
    const sendBtn = $("btn-insp-send");
    if (!kindsWrap || !toSel) return;

    if (item && state.inspComposerItemId !== item.id) {
      state.inspComposerItemId = item.id;
      state.inspComposerTo = item.owner && AGENT_LETTERS.includes(item.owner) ? item.owner : "all";
      state.inspComposerPurpose = "";
    }

    kindsWrap.querySelectorAll(".insp-seg-btn[data-insp-kind]").forEach((btn) => {
      const on = btn.dataset.inspKind === state.inspComposerKind;
      btn.classList.toggle("active", on);
      btn.setAttribute("aria-pressed", on ? "true" : "false");
    });

    const opts = shownAgents.filter((l) => AGENT_LETTERS.includes(l)).map((l) => {
      const p = partyInfo(l);
      return `<option value="${esc(l)}"${state.inspComposerTo === l ? " selected" : ""}>${esc(p.name)}</option>`;
    });
    if (item && item.owner && AGENT_LETTERS.includes(item.owner) && !shownAgents.includes(item.owner)) {
      const p = partyInfo(item.owner);
      opts.unshift(`<option value="${esc(item.owner)}"${state.inspComposerTo === item.owner ? " selected" : ""}>${esc(p.name)}</option>`);
    }
    opts.push(`<option value="all"${state.inspComposerTo === "all" || !state.inspComposerTo ? " selected" : ""}>All (broadcast)</option>`);
    toSel.innerHTML = opts.join("");
    toSel.value = state.inspComposerTo || "all";

    const hasExplicitBroadcastPurpose = toSel.value === "all" && (
      (state.inspComposerKind === "ask" && state.inspComposerPurpose === "shared")
      || (state.inspComposerKind === "handoff" && state.inspComposerPurpose === "review")
    );
    const isBroadcastWork = (toSel.value === "all" || !toSel.value)
      && (state.inspComposerKind === "ask" || state.inspComposerKind === "handoff")
      && !hasExplicitBroadcastPurpose;
    if (warnEl) {
      if (isBroadcastWork) {
        warnEl.hidden = false;
        warnEl.innerHTML = renderBroadcastWarningHtml(state.inspComposerKind, "insp");
        warnEl.querySelectorAll("[data-insp-pick-owner]").forEach((btn) => {
          btn.addEventListener("click", () => {
            state.inspComposerTo = btn.dataset.inspPickOwner;
            state.inspComposerPurpose = "";
            syncInspectorComposerState(item);
            if (inp) inp.focus();
          });
        });
        const fyiBtn = warnEl.querySelector("[data-insp-switch-fyi]");
        if (fyiBtn) {
          fyiBtn.addEventListener("click", () => {
            state.inspComposerKind = "fyi";
            state.inspComposerPurpose = "";
            syncInspectorComposerState(item);
            if (inp) inp.focus();
          });
        }
        const purposeBtn = warnEl.querySelector("[data-insp-set-purpose]");
        if (purposeBtn) {
          purposeBtn.addEventListener("click", () => {
            state.inspComposerPurpose = purposeBtn.dataset.inspSetPurpose || "";
            syncInspectorComposerState(item);
            if (inp) inp.focus();
          });
        }
      } else {
        warnEl.hidden = true;
        warnEl.innerHTML = "";
      }
    }

    if (inp) {
      const targetName = toSel.value === "all" ? "everyone" : (partyInfo(toSel.value).name || toSel.value);
      if (state.inspComposerKind === "approve") {
        inp.placeholder = `Optional note or press Send to approve ${item && item.pr ? `PR ${item.pr}` : "this item"}…`;
      } else if (state.inspComposerKind === "handoff") {
        inp.placeholder = hasExplicitBroadcastPurpose
          ? `Review handoff to everyone for ${item ? item.id : "this item"}…`
          : `Hand off next step to ${targetName}…`;
      } else if (state.inspComposerKind === "fyi") {
        inp.placeholder = `FYI to ${targetName} (wakes nobody)…`;
      } else {
        inp.placeholder = hasExplicitBroadcastPurpose
          ? `Group question to everyone about ${item ? item.id : "this item"}…`
          : `Ask ${targetName} about ${item ? item.id : "this item"}…`;
      }
    }
    if (sendBtn) {
      if (state.inspComposerKind === "approve") {
        sendBtn.innerHTML = `Approve…`;
      } else if (hasExplicitBroadcastPurpose && state.inspComposerKind === "ask") {
        sendBtn.innerHTML = `Ask all <kbd class="kbd-inline">Ctrl↵</kbd>`;
      } else if (hasExplicitBroadcastPurpose && state.inspComposerKind === "handoff") {
        sendBtn.innerHTML = `Review all <kbd class="kbd-inline">Ctrl↵</kbd>`;
      } else {
        sendBtn.innerHTML = `Send <kbd class="kbd-inline">Ctrl↵</kbd>`;
      }
    }
  }

  function renderWorkInspector(snap, force = false) {
    if (!snap) return;
    const triageCount = $("inspector-triage-count");
    const needsCount = Array.isArray(snap.needs) ? snap.needs.length : 0;
    if (triageCount) {
      triageCount.textContent = String(needsCount);
      triageCount.hidden = needsCount === 0;
    }

    const workItems = filteredWorkItems(snap);
    const item = workItems.find((w) => w && w.id === state.selectedWorkId) || workItems[0] || null;
    if (item && state.selectedWorkId !== item.id) {
      state.selectedWorkId = item.id;
    }

    const emptyEl = $("insp-empty");
    const contentEl = $("insp-content");
    if (!emptyEl || !contentEl) return;

    if (!item) {
      emptyEl.hidden = false;
      contentEl.hidden = true;
      return;
    }
    emptyEl.hidden = true;
    contentEl.hidden = false;

    const overlap = resolveWorkClaimsAndRuns(item, snap);
    const meta = workItemStateMeta(item, snap, overlap);
    const branches = resolveWorkBranches(item, snap);
    const msgs = collectWorkItemMessages(item, snap);
    ensureWorkDetailLoaded(item);

    const sig = JSON.stringify([
      item.id, item.title, item.stage, item.state, item.owner, item.pr, item.prReported, item.commit, item.branch,
      item.merged, item.released, item.stageVerification, item.evidence, item.resolution,
      item.openAsks, item.waitingOn, item.updatedAt, item.messageIds,
      snapshotMessageFingerprint(snap),
      branches, overlap, msgs.map((m) => `${m.id}:${m.when || ""}:${m.kind || ""}:${m.subject || ""}`),
      state.inspComposerKind, state.inspComposerTo, state.inspComposerItemId, state.inspComposerPurpose,
    ]);
    if (!force && sig === state.lastInspectorSig) return;
    state.lastInspectorSig = sig;

    // 1. Header
    const leaderSelect = $("work-leader");
    const enabledLeaders = (snap.agents || []).filter((a) => a.letter !== "R" && a.canLead !== false && a.enabled !== false);
    const leaderChoice = leaderSelect.dataset.item === item.id ? leaderSelect.value : item.owner;
    leaderSelect.innerHTML = enabledLeaders.map((a) => `<option value="${esc(a.letter)}">${esc(a.name)}</option>`).join("");
    leaderSelect.value = enabledLeaders.some((a) => a.letter === leaderChoice) ? leaderChoice : (enabledLeaders[0] && enabledLeaders[0].letter) || "";
    leaderSelect.dataset.item = item.id;
    $("btn-work-assign").disabled = !enabledLeaders.length;
    $("btn-work-assign").textContent = item.owner ? "Reassign" : "Assign";
    const resolved = Boolean(item.resolution && item.resolution.outcome);
    $("btn-work-resolve").hidden = resolved;
    $("work-resolution").hidden = resolved;
    $("btn-work-reopen").hidden = !resolved;
    $("work-resolution-label").textContent = resolved
      ? `${item.resolution.label} · owner decision` : "";
    const titleEl = $("insp-title");
    if (titleEl) titleEl.textContent = item.title || item.id;

    const chipsEl = $("insp-chips");
    if (chipsEl) {
      const stageChipLbl = meta.blocked ? "Blocked" : WORK_STAGE_LABELS[meta.stage];
      const stageChipCls = meta.blocked ? "is-err" : ((meta.done || meta.stage === "merged" || meta.stage === "released") ? "is-ok" : "is-acc");
      const chips = [`<span class="work-chip ${stageChipCls}">${esc(stageChipLbl)}</span>`];
      if (meta.done && meta.stage !== "released") {
        chips.push(`<span class="work-chip is-done">Done</span>`);
      }
      if (meta.stage === "merged") {
        chips.push(`<span class="work-chip is-warn">Not released</span>`);
      } else if (meta.stage === "released" && item.stageVerification && item.stageVerification.release && item.stageVerification.release.version) {
        chips.push(`<span class="work-chip is-ok">v${esc(item.stageVerification.release.version)}</span>`);
      }
      if (item.pr) {
        chips.push(`<button type="button" class="insp-meta-pill mono" data-copy-raw="PR #${esc(item.pr)}" data-copy-label="Copied PR #${esc(item.pr)}" title="Click to copy PR number">PR #${esc(item.pr)}</button>`);
      }
      if (item.commit) {
        const shortSha = String(item.commit).slice(0, 7);
        chips.push(`<button type="button" class="insp-meta-pill mono" data-copy-raw="${esc(item.commit)}" data-copy-label="Copied ${esc(shortSha)}" title="Click to copy commit SHA ${esc(item.commit)}">${esc(shortSha)}</button>`);
      }
      if (item.originAsk) {
        chips.push(`<button type="button" class="insp-meta-pill mono" data-copy-raw="${esc(item.originAsk)}" data-copy-label="Copied ${esc(item.originAsk)}" title="Origin ask ID">${esc(item.originAsk)}</button>`);
      }
      const ownerBadge = item.owner
        ? `<span class="insp-meta-pill"><span class="work-who-ava" style="background:${identityColor(item.owner)}">${esc(partyInfo(item.owner).name.charAt(0).toUpperCase())}</span>${esc(partyInfo(item.owner).name)}</span>`
        : `<span class="work-chip is-warn">Unassigned (broadcast)</span>`;
      chips.push(ownerBadge);
      chipsEl.innerHTML = chips.join("");
      wireRichTextActions(chipsEl);
    }

    // 2. Three separate branch values: Checkout branch, PR base, Allowed branches
    const branchesEl = $("insp-branches");
    if (branchesEl) {
      const abSuffix = (branches.ahead != null || branches.behind != null)
        ? ` ↑${branches.ahead || 0} ↓${branches.behind || 0}`
        : "";
      const behindCls = branches.behind && branches.behind > 0 ? " is-warn" : "";
      const checkoutTxt = branches.checkout ? `${branches.checkout}${abSuffix}` : "Unset";
      const prBaseTxt = branches.prBase || "Not set";
      const allowedFull = branches.allowed.length ? branches.allowed.join(", ") : "Not configured";
      const allowedSummary = branches.allowed.length > 2
        ? `${branches.allowed.slice(0, 2).join(", ")} +${branches.allowed.length - 2}`
        : allowedFull;

      branchesEl.innerHTML = `
        <div class="insp-branch-cell" title="Agent checkout branch: ${esc(checkoutTxt)}">
          <span class="insp-branch-label">Checkout branch</span>
          <span class="insp-branch-val mono${branches.checkout ? behindCls : " is-muted"}">${esc(checkoutTxt)}</span>
        </div>
        <div class="insp-branch-cell" title="Pull request base branch: ${esc(prBaseTxt)}">
          <span class="insp-branch-label">PR base</span>
          <span class="insp-branch-val mono${branches.prBase ? "" : " is-muted"}">${esc(prBaseTxt)}</span>
        </div>
        <div class="insp-branch-cell" title="Allowed branches: ${esc(allowedFull)}">
          <span class="insp-branch-label">Allowed branches</span>
          <span class="insp-branch-val mono${branches.allowed.length ? "" : " is-muted"}">${esc(allowedSummary)}</span>
        </div>
      `;
    }

    // 3. Claims & Concurrent Runs (R138 / R139 overlap learnings)
    const overlapBox = $("insp-overlap-box");
    const overlapMeta = $("insp-overlap-meta");
    if (overlapBox) {
      const blocks = [];
      if (overlap.concurrentRuns.length > 1) {
        const names = overlap.concurrentRuns.map((r) => r.name || r.letter).join(", ");
        blocks.push(`<div class="insp-overlap-alert is-err"><strong>⚠ Overlap risk: ${overlap.concurrentRuns.length} concurrent runs</strong> (${esc(names)}) appear active on this item. Split into separate named handoffs or let one owner finish.</div>`);
      } else if (overlap.concurrentRuns.length === 1) {
        const r = overlap.concurrentRuns[0];
        blocks.push(`<div class="insp-claim-row"><div class="insp-claim-head"><span class="insp-claim-owner">● Running: ${esc(r.name || r.letter)}</span><span class="work-chip is-info">1 active run</span></div>${r.status ? `<div class="insp-claim-paths">${esc(r.status)}</div>` : ""}</div>`);
      }

      if (overlap.isBroadcast) {
        blocks.push(`<div class="insp-overlap-alert"><strong>⚠ No single owner:</strong> this broadcast item has no named owner yet. Assign one agent below before implementation starts.</div>`);
      }

      for (const cl of overlap.claims) {
        const pathList = Array.isArray(cl.paths) && cl.paths.length ? cl.paths.join(", ") : "(no paths listed)";
        blocks.push(`
          <div class="insp-claim-row">
            <div class="insp-claim-head">
              <span class="insp-claim-owner">⚑ ${esc(cl.owner || "Unknown")} · <span class="mono">${esc(cl.slug || "claim")}</span></span>
              <span class="work-sub-pill is-claim">Active claim</span>
            </div>
            <div class="insp-claim-paths mono">${esc(pathList)}</div>
          </div>
        `);
      }

      if (overlap.conflictingClaims.length) {
        const otherSummary = overlap.conflictingClaims.map((c) => `${c.owner} (${c.slug})`).join(", ");
        blocks.push(`<div class="insp-overlap-alert"><strong>Other active repo claim${overlap.conflictingClaims.length === 1 ? "" : "s"}:</strong> ${esc(otherSummary)}</div>`);
      }

      if (!blocks.length) {
        blocks.push(`<div class="insp-overlap-quiet">${meta.done || meta.stage === "merged" || meta.stage === "released" ? "No active claims or runs (item complete)." : "No active file claims or concurrent runs recorded."}</div>`);
      }
      overlapBox.innerHTML = blocks.join("");

      if (overlapMeta) {
        const parts = [];
        parts.push(`${overlap.claims.length} claim${overlap.claims.length === 1 ? "" : "s"}`);
        if (overlap.concurrentRuns.length) parts.push(`${overlap.concurrentRuns.length} running`);
        overlapMeta.textContent = parts.join(" · ");
      }
    }

    // 4. Typed Evidence 2x3 Grid + stage verification freshness
    const evGrid = $("insp-evidence-grid");
    const verifyMeta = $("insp-verify-meta");
    const legacyTestsEl = $("insp-legacy-tests");
    if (verifyMeta) {
      const sv = item.stageVerification || {};
      const age = sv.checkedAt ? formatRelativeAge(sv.checkedAt) : "";
      if (item.merged === "unknown" && item.released === "unknown") {
        verifyMeta.textContent = age ? `Stage unknown · checked ${age} ago` : "Stage check unknown";
      } else if (age) {
        verifyMeta.textContent = `Checked ${age} ago${sv.source ? ` (${sv.source})` : ""}`;
      } else {
        verifyMeta.textContent = sv.source ? `Source: ${sv.source}` : "";
      }
    }
    if (evGrid) {
      const evMap = (item.evidence && typeof item.evidence === "object") ? item.evidence : {};
      evGrid.innerHTML = EVIDENCE_SPECS.map(({ key, label }) => {
        const cell = evidenceCellDisplay(key, evMap[key]);
        return `
          <div class="insp-ev-cell" data-evidence-key="${esc(key)}" title="${esc(cell.title)}">
            <span class="insp-ev-label">${esc(label)}</span>
            <span class="insp-ev-val ${cell.cls}">${esc(cell.text)}</span>
          </div>
        `;
      }).join("");
    }
    if (legacyTestsEl) {
      const evTests = item.evidence && item.evidence.tests && item.evidence.tests.status;
      const legacyMsg = [...msgs].reverse().find((m) => m.tests && m.tests.trim());
      if (legacyMsg && (!evTests || evTests === "unknown")) {
        legacyTestsEl.hidden = false;
        legacyTestsEl.textContent = `Unverified report text (${legacyMsg.id}): ${legacyMsg.tests}`;
      } else {
        legacyTestsEl.hidden = true;
        legacyTestsEl.textContent = "";
      }
    }

    // 5. Timeline
    const tlEl = $("insp-timeline");
    if (tlEl) {
      if (!msgs.length) {
        tlEl.innerHTML = `<div class="insp-overlap-quiet">Loading thread events…</div>`;
      } else {
        const softIds = softLinkedMessageIds(item, msgs);
        tlEl.innerHTML = msgs.map((m) => {
          const quiet = isSystemMessage(m);
          const soft = softIds.has(m.id);
          const mColor = quiet ? "var(--surface-3)" : identityColor(m.letter || m.frm, m.color);
          const initial = quiet ? "⟲" : (m.frm ? m.frm.charAt(0).toUpperCase() : "?");
          const kindTag = m.kind === "mini" ? `mini ${m.id}` : m.id;
          const timeTxt = formatEastern(m.when || m.timeShort);
          const subj = String(m.subject || "").slice(0, 140);
          return `
            <div class="insp-tl-row${quiet ? " is-quiet" : ""}${soft ? " is-soft-linked" : ""}" data-tl-msg="${esc(m.id)}"${soft ? ' data-soft-linked="1"' : ""}>
              <span class="insp-tl-ava" style="${quiet ? "" : `background:${mColor}`}">${esc(initial)}</span>
              <div class="insp-tl-text">
                ${quiet ? "" : `<strong>${esc(m.frm)}</strong> `}${esc(subj)}
                <button type="button" class="insp-tl-id" data-copy-raw="${esc(m.id)}" data-copy-label="Copied ${esc(m.id)}" title="Click to copy ${esc(m.id)}">${esc(kindTag)}</button>${soft ? `<span class="insp-tl-soft" title="Soft-linked follow-up (cited message ID without --re)">follow-up</span>` : ""}
              </div>
              <time class="insp-tl-time">${esc(timeTxt)}</time>
            </div>
          `;
        }).join("");
        wireRichTextActions(tlEl);
      }
    }

    // 6. Scoped Composer
    syncInspectorComposerState(item);
  }

  async function submitInspectorComposer() {
    if (!state.snap) return;
    if (state.snap.readonly) {
      showToast("Read-only preview mode: posting disabled.", true);
      return;
    }
    const workItems = Array.isArray(state.snap.workItems) ? state.snap.workItems : [];
    const item = workItems.find((w) => w && w.id === state.selectedWorkId) || null;
    const inp = $("insp-composer-input");
    const toSel = $("insp-composer-to");
    const text = inp ? inp.value.trim() : "";
    const target = toSel ? toSel.value : (state.inspComposerTo || "all");
    const kind = state.inspComposerKind || "ask";

    if (kind === "approve") {
      const letter = AGENT_LETTERS.includes(target) ? target : (item && item.owner ? item.owner : "");
      const defAction = item && item.pr ? "merge" : "";
      const defTarget = item && item.pr ? `PR ${item.pr}` : (text || (item && item.commit ? item.commit.slice(0, 7) : ""));
      await openApproveModal(letter, defAction, defTarget);
      return;
    }

    if (!item) {
      showToast("Select a work item first.", true);
      return;
    }

    if (!text) {
      if (inp) inp.focus();
      return;
    }

    if (!api() || typeof api().reply_in_thread !== "function") {
      showToast("Thread reply API unavailable.", true);
      return;
    }

    const recipient = AGENT_LETTERS.includes(target) ? target : "all";
    const purpose = kind === "handoff"
      ? (recipient === "all" ? (state.inspComposerPurpose === "review" ? "review" : "work") : "work")
      : (kind === "ask" && recipient === "all" && state.inspComposerPurpose === "shared" ? "shared" : null);

    const res = purpose
      ? await api().reply_in_thread(item.id, recipient, kind, text, [], purpose)
      : await api().reply_in_thread(item.id, recipient, kind, text, []);

    if (res) {
      showToast(res.output || (res.ok ? "Sent." : "Failed."), !res.ok);
      if (res.ok && inp) {
        inp.value = "";
        autoSizeTextarea(inp, 112);
        state.inspComposerPurpose = "";
        state.workDetailCache.delete(item.id);
        syncInspectorComposerState(item);
        refresh(true);
      }
    }
  }

  function renderWorkTabChrome(snap) {
    const workItems = (Array.isArray(snap && snap.workItems) ? snap.workItems : []).filter((i) => !(i.resolution && i.resolution.outcome));
    const shippedCount = workItems.filter((w) => w && (w.stage === "released" || w.released === "verified")).length;
    const doneCount = workItems.filter((w) => isWorkItemDone(w) && w.stage !== "released" && w.released !== "verified").length;
    const activeCount = Math.max(0, workItems.length - shippedCount - doneCount);
    const workCountEl = $("work-tab-count");
    if (workCountEl) {
      workCountEl.textContent = String(activeCount);
      workCountEl.hidden = activeCount === 0;
    }

    const titleEl = $("work-col-title");
    const metaEl = $("work-col-meta");
    const tabTitles = {
      overview: "All projects",
      flow: "Flow",
      work: "Work",
      conversation: "Full log",
      runs: "Live Runs",
      releases: "Releases",
    };
    if (titleEl) titleEl.textContent = tabTitles[state.activeWorkTab] || "Work";
    if (metaEl && snap) {
      if (state.activeWorkTab === "work") {
        const parts = [`${activeCount} active`];
        if (doneCount > 0) parts.push(`${doneCount} done`);
        if (shippedCount > 0) parts.push(`${shippedCount} shipped`);
        metaEl.textContent = parts.join(" · ");
      } else if (state.activeWorkTab === "runs") {
        const running = (snap.agents || []).filter((a) => a.running).length;
        metaEl.textContent = running ? `${running} active` : "idle";
      } else if (state.activeWorkTab === "releases") {
        const updVer = (snap.updater && (snap.updater.currentVersion || snap.updater.current_version))
          || snap.version || "";
        metaEl.textContent = updVer ? formatVersion(updVer) : "";
      } else if (state.activeWorkTab === "overview") {
        metaEl.textContent = "Where you left off, and what needs you";
      } else {
        const total = Number(snap.totalMessages || (snap.messages && snap.messages.length) || 0);
        metaEl.textContent = `${total} message${total === 1 ? "" : "s"}`;
      }
    }
  }

  function renderStatusStrip(snap) {
    const eventsEl = $("strip-events");
    const countEl = $("strip-msg-count");
    if (!snap) return;

    const totalMsgs = Number(snap.totalMessages || (snap.messages && snap.messages.length) || 0);
    if (countEl) {
      countEl.textContent = `${totalMsgs} message${totalMsgs === 1 ? "" : "s"}`;
    }

    if (!eventsEl) return;
    const items = [];
    const msgs = Array.isArray(snap.messages) ? snap.messages : [];
    const nowMs = Date.now();
    const hourMs = 60 * 60 * 1000;

    let syncRecent = 0;
    let syncTotal = 0;
    for (const m of msgs) {
      const isSync = String(m.topic || "").toLowerCase() === "sync"
        || /started sync all repos/i.test(String(m.subject || ""));
      if (!isSync) continue;
      syncTotal += 1;
      const dt = parseUtcDate(m.when);
      if (dt && Math.abs(nowMs - dt.getTime()) <= hourMs) syncRecent += 1;
    }
    if (syncRecent > 0) {
      items.push(`<span class="strip-item">⟲ <strong>Sync All Repos</strong> ran ${syncRecent}× this hour</span>`);
    } else if (syncTotal > 0) {
      items.push(`<span class="strip-item">⟲ <strong>Sync All Repos</strong> ran ${syncTotal}×</span>`);
    }

    const agents = Array.isArray(snap.agents) ? snap.agents : [];
    const behindAgents = agents.filter((a) => a.branchStatus && Number(a.branchStatus.behind) > 0);
    if (behindAgents.length) {
      const b = behindAgents[0];
      items.push(`<span class="strip-item is-warn">${esc(b.name)} ↓${Number(b.branchStatus.behind)} behind main</span>`);
    } else {
      const aligned = agents.find((a) => a.branchStatus && a.branchStatus.branch);
      if (aligned) {
        const bs = aligned.branchStatus;
        const ahead = Number(bs.ahead) || 0;
        const txt = ahead > 0
          ? `${esc(aligned.name)} ${esc(bs.branch)} ↑${ahead}`
          : `${esc(aligned.name)} level with main`;
        items.push(`<span class="strip-item">${txt}</span>`);
      }
    }

    const limitedAgents = agents.filter((a) =>
      a.state === "limited"
      || a.state === "auth"
      || a.alertKind === "limit"
      || (a.usage && a.usage.cooldown && a.usage.cooldown.active)
    );
    for (const la of limitedAgents.slice(0, 2)) {
      const cd = la.usage && la.usage.cooldown;
      const untilTxt = (cd && (cd.untilLocal || (cd.until ? formatResetShort(cd.until) : ""))) || "";
      const copy = la.alert
        ? `${la.name}: ${la.alert}`
        : (untilTxt ? `${la.name} limited until ${untilTxt}` : `${la.name} limited`);
      items.push(`<span class="strip-item is-err">${esc(copy)}</span>`);
    }

    if (!items.length) {
      items.push(`<span class="strip-item">✓ Crew aligned · no active limits</span>`);
    }
    eventsEl.innerHTML = items.join("");
  }

  function syncWorkTabs() {
    const panes = ["overview", "flow", "conversation", "work", "runs", "releases"];
    if (!panes.includes(state.activeWorkTab)) state.activeWorkTab = "overview";
    // The Flow tab holds two panes: the graph, and the full log of messages beside it.
    const inFlow = state.activeWorkTab === "flow" || state.activeWorkTab === "conversation";
    const tabsWrap = $("work-tabs");
    if (tabsWrap) {
      tabsWrap.querySelectorAll(".work-tab[data-work-tab]").forEach((btn) => {
        const on = btn.dataset.workTab === (inFlow ? "flow" : state.activeWorkTab);
        btn.classList.toggle("active", on);
        btn.setAttribute("aria-selected", on ? "true" : "false");
      });
    }
    panes.forEach((tab) => {
      const pane = $(`work-pane-${tab}`);
      if (pane) pane.hidden = tab !== state.activeWorkTab;
    });
    const flowBar = $("flow-bar");
    if (flowBar) {
      flowBar.hidden = !inFlow;
      flowBar.classList.toggle("is-log", state.activeWorkTab === "conversation");
      flowBar.querySelectorAll("[data-flow-mode]").forEach((btn) => {
        const on = btn.dataset.flowMode === state.activeWorkTab;
        btn.classList.toggle("active", on);
        btn.setAttribute("aria-pressed", on ? "true" : "false");
      });
    }
    syncInspectorMode();
    if (window.LatchFlow) window.LatchFlow.setVisible(state.activeWorkTab === "flow");
    // The dashboard covers every project, so the inspector and message box of the active one step aside.
    const workspace = $("workspace");
    if (workspace) workspace.classList.toggle("is-overview", state.activeWorkTab === "overview");
    if (window.LatchOverview) window.LatchOverview.setVisible(state.activeWorkTab === "overview");
    if (state.snap) {
      renderWorkTabChrome(state.snap);
      if (state.activeWorkTab === "work") {
        renderWorkList(state.snap, true);
        renderWorkInspector(state.snap, true);
      } else if (state.activeWorkTab === "runs") {
        renderRuns(state.snap, true);
      } else if (state.activeWorkTab === "conversation") {
        renderFeed(state.snap, true);
      }
    }
  }

  /** What flow.js may use of this page. */
  function initFlow() {
    if (!window.LatchFlow) return;
    window.LatchFlow.init({
      esc, party: partyInfo, color: identityColor, age: formatRelativeAge, toast: showToast, openDetail,
      approve: openApproveModal, wire: wireRichTextActions, markRead: scheduleVisibleReadAck, autoSize: autoSizeTextarea,
      formatBody: formatMessageBody, fingerprint: snapshotMessageFingerprint,
      time: formatResetShort, dateTime: (raw) => formatEastern(raw, { date: true }),
      filterAgent: () => state.filterAgent,
      readonly: () => Boolean(!state.snap || state.snap.readonly || !api()),
      getPref: (key) => { try { return localStorage.getItem(key); } catch (_) { return ""; } },
      setPref: savePref,
      refresh: () => refresh(true),
      reply: (...args) => api().reply_in_thread(...args),
      fetchFlow: (run, seen) => window.__STATIC_SNAPSHOT__
        ? Promise.resolve(window.__STATIC_SNAPSHOT__.flow || null)
        : api() && typeof api().get_flow === "function" ? api().get_flow(run, seen) : Promise.resolve(null),
      showDetails: () => {
        if (state.zenFeed) toggleZenFeed(false);
        setInspectorMode("item", { openDrawer: true });
      },
    });
  }

  function initOverview() {
    if (!window.LatchOverview) return;
    const call = (name, ...args) => (api() && typeof api()[name] === "function" ? api()[name](...args) : Promise.resolve({ ok: false, output: "Unavailable in this preview." }));
    window.LatchOverview.init({
      esc, party: partyInfo, color: identityColor, age: formatRelativeAge, wire: wireRichTextActions,
      fetchOverview: (force) => window.__STATIC_SNAPSHOT__ ? Promise.resolve(window.__STATIC_SNAPSHOT__.overview || null) : call("get_overview", force),
      saveNote: (...args) => call("save_project_note", ...args),
      recordRunning: (...args) => call("record_running", ...args),
      switchProject: (pid) => window.LatchProjects ? window.LatchProjects.switchTo(pid) : Promise.resolve(null),
      openProjects: () => window.LatchProjects && window.LatchProjects.open(),
      refresh: () => refresh(true),
      openTarget: openProjectTarget,
    });
  }

  /** Resume: the Work card of what is next, else its pull request. A question opens in Flow, where it can be answered. */
  function openProjectTarget(target) {
    const items = (state.snap && state.snap.workItems) || [];
    const active = state.snap && state.snap.activeProject ? state.snap.activeProject.id : "";
    const question = target && target.kind === "decision" && target.id && !target.pr;
    const card = target && !question && items.find((w) => w && (
      (target.id && Array.isArray(w.messageIds) && w.messageIds.includes(target.id)) || (target.pr && w.pr === target.pr && w.project === active)));
    if (card) {
      switchWorkTab("work");
      selectWorkItem(card.id, { openDrawer: true });
      return;
    }
    if (target && target.id && window.LatchFlow) window.LatchFlow.open(target.id);
    else if (target && /^https:\/\//.test(target.url || "")) openWebLink(target.url);
    switchWorkTab("flow");
  }

  /** The same as a click on a link in the page: the app opens it in the browser. */
  function openWebLink(url) {
    const a = document.createElement("a");
    a.href = url; a.target = "_blank"; a.rel = "noopener noreferrer";
    a.click();
  }

  function switchWorkTab(tab) {
    state.activeWorkTab = tab || "overview";
    syncWorkTabs();
  }

  const ET_SHORT_TIME = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York",
    hour: "numeric",
    minute: "2-digit",
  });
  const ET_SHORT_DATE = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
  const ET_YMD = new Intl.DateTimeFormat("en-CA", {
    timeZone: "America/New_York",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  });

  function formatResetShort(raw) {
    const d = parseUtcDate(raw);
    if (!d) return "";
    const sameDay = ET_YMD.format(d) === ET_YMD.format(new Date());
    return sameDay ? ET_SHORT_TIME.format(d) : ET_SHORT_DATE.format(d);
  }

  function quotaTone(pct) {
    const n = Number(pct);
    if (!Number.isFinite(n)) return "unknown";
    if (n <= 15) return "low";
    if (n <= 40) return "warn";
    return "ok";
  }

  function renderSeatUsage(a) {
    const u = a && a.usage;
    if (!u || typeof u !== "object") return "";
    if (u.status === "ok" && u.primary) {
      const p = u.primary;
      const pct = Math.max(0, Math.min(100, Number(p.remainingPct) || 0));
      const tone = quotaTone(pct);
      // Beside the primary (shortest) window, show the tightest other window.
      const other = Array.isArray(u.buckets)
        ? u.buckets
          .filter((b) => b && b.id !== p.id)
          .sort((x, y) => (Number(x.remainingPct) || 0) - (Number(y.remainingPct) || 0))[0] || null
        : null;
      const resetTxt = p.resetsAt ? formatResetShort(p.resetsAt) : "";
      const secHtml = other
        ? `<span class="usage-sec is-${quotaTone(other.remainingPct)}" title="${esc(`${other.name}: ${other.remainingPct}% left${other.usedPct != null ? ` (${other.usedPct}% used)` : ""}`)}">${esc(other.label)} ${esc(other.remainingPct)}% left</span>`
        : "";
      const staleHtml = u.stale ? `<span class="usage-stale-tag" title="${esc(u.note || "Cached quota may be stale")}">stale</span>` : "";
      const resetHtml = resetTxt ? `<span class="usage-reset" title="Resets ${esc(formatEastern(p.resetsAt, { date: true }))}">↻ ${esc(resetTxt)}</span>` : "";
      const tip = [
        `${u.selectedGroup || a.role}: ${p.name} ${pct}% left (${100 - pct}% used)`,
        other ? `${other.name}: ${other.remainingPct}% left (${100 - (Number(other.remainingPct) || 0)}% used)` : "",
        "Bars show what is left; a full bar means unused",
        p.resetsAt ? `Resets ${formatEastern(p.resetsAt, { date: true })}` : "",
        u.observedAt ? `Observed ${formatEastern(u.observedAt)}` : "",
        u.note || "",
      ].filter(Boolean).join(" · ");
      return `
        <button type="button" class="seat-usage is-${tone}${u.stale ? " is-stale" : ""}" data-usage-agent="${esc(a.letter)}" title="${esc(tip)}">
          <div class="seat-usage-top">
            <span class="seat-usage-main">
              <span class="usage-pct is-${tone}">${pct}% left</span>
              <span class="usage-win">${esc(p.label || p.window || "quota")}</span>
              ${secHtml}
              ${staleHtml}
            </span>
            ${resetHtml}
          </div>
          <div class="usage-track" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct}" aria-label="${esc(a.name)} ${esc(p.label || p.window || "quota")} quota: ${pct}% left">
            <div class="usage-fill is-${tone}" style="width:${pct}%"></div>
          </div>
        </button>
      `;
    }
    if (u.status === "summary") {
      return `
        <button type="button" class="seat-usage is-summary" data-usage-agent="${esc(a.letter)}" title="${esc(u.summary || "Plan usage summary")}">
          <div class="seat-usage-top">
            <span class="usage-label-muted">Plan quota</span>
            <span class="usage-reset">Details ▸</span>
          </div>
        </button>
      `;
    }
    if (u.status === "loading" || u.refreshing) {
      return `
        <button type="button" class="seat-usage is-loading" data-usage-agent="${esc(a.letter)}" title="Checking live CLI quota…">
          <div class="seat-usage-top">
            <span class="usage-label-muted">Checking quota…</span>
          </div>
          <div class="usage-track"><div class="usage-fill is-loading"></div></div>
        </button>
      `;
    }
    const isUnsupported = u.status === "unsupported";
    const label = isUnsupported ? "Quota: N/A" : "Quota: Unavailable";
    const tip = [u.summary, u.note].filter(Boolean).join(" — ") || label;
    return `
      <button type="button" class="seat-usage is-muted" data-usage-agent="${esc(a.letter)}" title="${esc(tip)}">
        <div class="seat-usage-top">
          <span class="usage-label-muted">${esc(label)}</span>
          <span class="usage-reset">Details ▸</span>
        </div>
      </button>
    `;
  }

  function formatCompactTokens(n) {
    const val = Number(n);
    if (!Number.isFinite(val) || val <= 0) return "";
    if (val >= 1_000_000) return `${(val / 1_000_000).toFixed(val >= 10_000_000 ? 0 : 1)}M`;
    if (val >= 1000) return `${(val / 1000).toFixed(val >= 100_000 ? 0 : 1)}k`;
    return String(Math.round(val));
  }

  function formatCompactDurationMs(ms) {
    const val = Number(ms);
    if (!Number.isFinite(val) || val <= 0) return "";
    if (val < 1000) return `${Math.round(val)}ms`;
    const secs = val / 1000;
    if (secs < 10) return `${secs.toFixed(1)}s`;
    if (secs < 60) return `${Math.round(secs)}s`;
    const mins = Math.floor(secs / 60);
    const remSecs = Math.round(secs % 60);
    return remSecs > 0 ? `${mins}m ${remSecs}s` : `${mins}m`;
  }

  function renderCrewUsageRing(a, seatColor) {
    const u = a && a.usage;
    const cd = u && u.cooldown;
    const isLimited = a.state === "limited"
      || a.state === "auth"
      || a.alertKind === "limit"
      || a.alertKind === "error"
      || Boolean(cd && cd.active);
    const circ = 113.1; // 2 * pi * 18
    let ringSvg = "";
    if (isLimited) {
      ringSvg = `<svg viewBox="0 0 40 40" aria-hidden="true"><circle cx="20" cy="20" r="18" fill="none" stroke="var(--err)" stroke-width="3" stroke-dasharray="3 5"/></svg>`;
    } else if (u && u.status === "ok" && u.primary) {
      const pct = Math.max(0, Math.min(100, Number(u.primary.remainingPct) || 0));
      const stroke = pct > 50 ? "var(--ok)" : (pct >= 20 ? "var(--warn)" : "var(--err)");
      const dash = Math.round((pct / 100) * circ * 10) / 10;
      ringSvg = `<svg viewBox="0 0 40 40" aria-hidden="true"><circle cx="20" cy="20" r="18" fill="none" stroke="var(--surface-3)" stroke-width="3"/><circle cx="20" cy="20" r="18" fill="none" stroke="${stroke}" stroke-width="3" stroke-dasharray="${dash} ${circ}" transform="rotate(-90 20 20)" stroke-linecap="round"/></svg>`;
    } else if (u && (u.provider === "local" || u.localStats)) {
      const ls = u.localStats || {};
      if (ls.reachable === true) {
        const stroke = ls.modelAvailable === false ? "var(--warn)" : "var(--ok)";
        ringSvg = `<svg viewBox="0 0 40 40" aria-hidden="true"><circle cx="20" cy="20" r="18" fill="none" stroke="${stroke}" stroke-width="2.5"/></svg>`;
      } else if (u.status === "unavailable") {
        ringSvg = `<svg viewBox="0 0 40 40" aria-hidden="true"><circle cx="20" cy="20" r="18" fill="none" stroke="var(--warn)" stroke-width="2.5" stroke-dasharray="3 4"/></svg>`;
      } else {
        ringSvg = `<svg viewBox="0 0 40 40" aria-hidden="true"><circle cx="20" cy="20" r="18" fill="none" stroke="var(--hair-strong)" stroke-width="2.5"/></svg>`;
      }
    } else {
      ringSvg = `<svg viewBox="0 0 40 40" aria-hidden="true"><circle cx="20" cy="20" r="18" fill="none" stroke="var(--hair-strong)" stroke-width="2.5"/></svg>`;
    }
    const monogram = (String(a.name || a.letter || "?").trim().charAt(0) || "?").toUpperCase();
    return `<div class="crew-ava ava">${ringSvg}<span class="id-monogram" style="background:${seatColor}">${esc(monogram)}</span></div>`;
  }

  function renderCrewBranchLine(a) {
    const bs = a && a.branchStatus;
    if (!bs || !bs.branch) return "";
    const ahead = bs.ahead;
    const behind = bs.behind;
    let deltaHtml = "";
    if (ahead != null || behind != null) {
      const aNum = Number(ahead) || 0;
      const bNum = Number(behind) || 0;
      const behindHtml = bNum > 0
        ? `<em class="is-behind">↓${bNum}</em>`
        : `<span>↓0</span>`;
      deltaHtml = ` <span class="crew-br-delta">↑${aNum} ${behindHtml}</span>`;
    }
    return `<div class="crew-branch br" title="${esc(`${bs.branch}${bs.result ? " · " + bs.result : ""}`)}">${esc(bs.branch)}${deltaHtml}</div>`;
  }

  function renderCrewTelemetryMeta(a, stateShowsPrimary) {
    const u = a && a.usage;
    const rc = u && u.runCap ? u.runCap : null;
    const parts = [];
    const tipParts = [];
    let tone = "muted";
    let stale = false;

    if (u && (u.provider === "local" || u.localStats)) {
      const ls = u.localStats || {};
      const modelShort = ls.modelShort || u.model || "";
      const modelFull = ls.model || u.model || "";
      stale = Boolean(u.stale);

      if (modelShort) {
        parts.push(`<span class="local-stat-model" title="${esc(`Configured model: ${modelFull}`)}">${esc(modelShort)}</span>`);
      }
      if (ls.reachable === true) {
        if (ls.modelAvailable === false) {
          tone = "warn";
          parts.push(`<span class="local-stat-tag is-warn">missing</span>`);
        } else if (ls.modelLoaded === true) {
          tone = "ok";
          parts.push(`<span class="local-stat-tag is-ok">loaded</span>`);
        } else if (ls.modelLoaded === false) {
          tone = "muted";
          parts.push(`<span class="local-stat-tag is-muted">standby</span>`);
        } else {
          tone = "ok";
          parts.push(`<span class="local-stat-tag is-ok">ready</span>`);
        }
      } else if (u.status === "loading" || u.refreshing) {
        parts.push(`<span class="usage-label-muted">Checking API…</span>`);
      } else if (u.status === "unavailable") {
        tone = "warn";
        parts.push(`<span class="local-stat-tag is-warn">offline</span>`);
      }

      if (Number(ls.lastTokens) > 0) {
        const cachedNote = Number(ls.cachedTokens) > 0 ? ` (${Number(ls.cachedTokens).toLocaleString()} cached)` : "";
        parts.push(`<span class="local-stat-pill" title="${esc(`Last run tokens: ${Number(ls.lastTokens).toLocaleString()}${cachedNote}`)}">${esc(formatCompactTokens(ls.lastTokens))} tok</span>`);
      }
      if (Number(ls.cachedTokens) > 0) {
        parts.push(`<span class="local-stat-pill" title="Cached prompt tokens">${esc(formatCompactTokens(ls.cachedTokens))} cached</span>`);
      }
      if (Number(ls.tokensPerSecond) > 0) {
        const tps = Number(ls.tokensPerSecond);
        parts.push(`<span class="local-stat-pill" title="Approximate end-to-end completion rate">~${esc(tps.toFixed(tps >= 100 ? 0 : 1))} tok/s</span>`);
      }
      if (Number(ls.requestMs) > 0) {
        parts.push(`<span class="local-stat-pill" title="Last API request timing">${esc(formatCompactDurationMs(ls.requestMs))}</span>`);
      } else if (Number(ls.lastRunMs) > 0) {
        parts.push(`<span class="local-stat-pill" title="Last completed run duration">last ${esc(formatCompactDurationMs(ls.lastRunMs))}</span>`);
      } else if (Number(ls.pingMs) > 0) {
        parts.push(`<span class="local-stat-pill" title="Local API /models response time">${esc(formatCompactDurationMs(ls.pingMs))}</span>`);
      }

      if (u.stale) {
        parts.push(`<span class="usage-stale-tag" title="${esc(u.note || "Cached API stats may be stale")}">stale</span>`);
      }

      if (ls.backend) tipParts.push(ls.backend);
      if (modelFull) {
        const stateWord = ls.reachable === true
          ? (ls.modelAvailable === false ? "not listed" : (ls.modelLoaded === true ? "loaded" : (ls.modelLoaded === false ? "standby" : "ready")))
          : (u.status === "unavailable" ? "API offline" : "checking");
        tipParts.push(`${modelFull} (${stateWord})`);
      }
      if (Number(ls.modelCount) > 0) tipParts.push(`${ls.modelCount} model${ls.modelCount === 1 ? "" : "s"}`);
      if (Number(ls.pingMs) > 0) tipParts.push(`API ${formatCompactDurationMs(ls.pingMs)}`);
      if (Number(ls.lastRunMs) > 0) tipParts.push(`Last run ${formatCompactDurationMs(ls.lastRunMs)}`);
      if (Number(ls.lastTokens) > 0) tipParts.push(`${Number(ls.lastTokens).toLocaleString()} tokens`);
      if (Number(ls.cachedTokens) > 0) tipParts.push(`${Number(ls.cachedTokens).toLocaleString()} cached`);
      if (Number(ls.tokensPerSecond) > 0) tipParts.push(`~${Number(ls.tokensPerSecond).toFixed(1)} tok/s (approx)`);
      if (u.note) tipParts.push(u.note);
    } else if (u && u.status === "ok" && u.primary) {
      const p = u.primary;
      const pct = Math.max(0, Math.min(100, Number(p.remainingPct) || 0));
      tone = quotaTone(pct);
      stale = Boolean(u.stale);
      const other = Array.isArray(u.buckets)
        ? u.buckets
          .filter((b) => b && b.id !== p.id)
          .sort((x, y) => (Number(x.remainingPct) || 0) - (Number(y.remainingPct) || 0))[0] || null
        : null;

      if (!stateShowsPrimary) {
        parts.push(`<span class="usage-pct is-${tone}">${pct}% left</span><span class="usage-win">${esc(p.label || p.window || "quota")}</span>`);
      }
      if (other) {
        parts.push(`<span class="usage-sec is-${quotaTone(other.remainingPct)}" title="${esc(`${other.name}: ${other.remainingPct}% left`)}">${esc(other.label)} ${esc(other.remainingPct)}% left</span>`);
      }
      if (u.stale) {
        parts.push(`<span class="usage-stale-tag" title="${esc(u.note || "Cached quota may be stale")}">stale</span>`);
      }
      tipParts.push(`${u.selectedGroup || a.role}: ${p.name} ${pct}% left (${100 - pct}% used)`);
      if (other) tipParts.push(`${other.name}: ${other.remainingPct}% left`);
      if (p.resetsAt) tipParts.push(`Resets ${formatEastern(p.resetsAt, { date: true })}`);
      if (u.note) tipParts.push(u.note);
    } else if (u && u.status === "loading") {
      parts.push(`<span class="usage-label-muted">Checking quota…</span>`);
      tipParts.push("Checking live CLI quota…");
    } else if (u && u.status === "summary") {
      parts.push(`<span class="usage-label-muted">Plan quota</span>`);
      if (u.summary) tipParts.push(u.summary);
    }

    if (rc) {
      const isUnlimited = Number(rc.limit) === 0;
      if (isUnlimited) {
        parts.push(`<span class="runcap-pill is-unlimited" title="${esc(`LatchCrew run cap: unlimited (${rc.used} runs in the last hour) · timeout ${rc.timeoutMinutes}m`)}">${rc.used}/∞h</span>`);
        tipParts.push(`Run cap: unlimited (${rc.used} in 1h)`);
      } else {
        parts.push(`<span class="runcap-pill${rc.reached ? " is-reached" : ""}" title="${esc(`LatchCrew run cap: ${rc.used} of ${rc.limit} runs in the last hour · timeout ${rc.timeoutMinutes}m`)}">${rc.used}/${rc.limit}h</span>`);
        tipParts.push(`Run cap: ${rc.used}/${rc.limit}h`);
      }
    }

    if (!parts.length) return "";
    const tip = tipParts.filter(Boolean).join(" · ") || "Click to open Usage & Limits";
    return `<button type="button" class="seat-usage crew-usage-meta is-${tone}${stale ? " is-stale" : ""}" data-usage-agent="${esc(a.letter)}" title="${esc(tip)}">${parts.join("")}</button>`;
  }

  function renderCrewRailFooter(snap) {
    const ownerMeta = (snap && snap.parties && snap.parties.R) || AGENT_STYLE.R || { name: "Owner" };
    const ownerName = ownerMeta.name || "Owner";
    const ownerAva = $("rail-owner-ava");
    const ownerNameEl = $("rail-owner-name");
    if (ownerAva) ownerAva.textContent = ownerName.charAt(0).toUpperCase() || "O";
    if (ownerNameEl) ownerNameEl.textContent = ownerName;

    const budgetEl = $("rail-run-budget");
    if (budgetEl) {
      const agents = Array.isArray(snap && snap.agents) ? snap.agents : [];
      const caps = agents.map((a) => a.usage && a.usage.runCap).filter(Boolean);
      if (caps.length) {
        const totalUsed = caps.reduce((acc, c) => acc + (Number(c.used) || 0), 0);
        const hasUnlimited = caps.some((c) => Number(c.limit) === 0);
        const allUnlimited = caps.every((c) => Number(c.limit) === 0);
        const limits = [...new Set(caps.map((c) => Number(c.limit) || 0).filter((n) => n > 0))];
        const limitCopy = allUnlimited
          ? "Unlimited runs/hour"
          : (hasUnlimited
            ? "Mixed run caps"
            : (limits.length === 1
              ? `${limits[0]} runs/hour each`
              : (limits.length > 1 ? `Up to ${Math.max(...limits)} runs/hour` : "Run budget")));
        budgetEl.textContent = `${limitCopy} · ${totalUsed} used this hour`;
      } else {
        budgetEl.textContent = `${agents.length} agent${agents.length === 1 ? "" : "s"} configured`;
      }
    }
  }

  function renderAgents(snap) {
    if (window.LatchFlow) window.LatchFlow.filterChanged();
    const refreshBtn = $("btn-usage-refresh");
    const modalRefreshBtn = $("btn-usage-modal-refresh");
    const isRefreshing = Boolean(snap && snap.usageMeta && snap.usageMeta.refreshing);
    if (refreshBtn) {
      refreshBtn.classList.toggle("is-spinning", isRefreshing);
      refreshBtn.title = isRefreshing ? "Refreshing live CLI quota…" : "Refresh live CLI quota";
    }
    if (modalRefreshBtn) {
      modalRefreshBtn.disabled = isRefreshing;
      modalRefreshBtn.textContent = isRefreshing ? "↻ Refreshing…" : "↻ Refresh Usage";
    }

    renderCrewRailFooter(snap);

    const sig = JSON.stringify([
      state.filterAgent,
      state.activeWorkTab,
      state.activeRunAgent,
      (snap.claims || []).map((c) => `${c.owner}:${c.slug}:${(c.paths || []).length}`),
      snap.agents.map((a) => [
        a.letter, a.name, a.state, a.stateLabel, a.running, a.alert, a.alertKind,
        a.status, a.minsAgo, a.session, a.finishedAt, a.usage, a.branchStatus,
      ]),
    ]);
    if (sig !== state.lastAgentsSig) {
      state.lastAgentsSig = sig;
      const grid = $("agent-grid");
      const allClaims = Array.isArray(snap.claims) ? snap.claims : [];
      grid.innerHTML = snap.agents.map((a) => {
        const u = a && a.usage;
        const cd = u && u.cooldown;
        const isLimited = a.state === "limited"
          || a.state === "auth"
          || a.alertKind === "limit"
          || a.alertKind === "error"
          || Boolean(cd && cd.active);
        const isSelected = state.activeWorkTab === "runs"
          ? state.activeRunAgent === a.letter
          : state.filterAgent === a.name;
        const cls = [
          "crew-seat",
          "agent-seat",
          "seat",
          a.running ? "is-running" : "",
          a.alertKind === "error" ? "is-error" : "",
          isLimited ? "is-limited" : "",
          isSelected ? "sel is-selected" : "",
        ].filter(Boolean).join(" ");

        let stateLine = "";
        let stateShowsPrimary = false;
        if (a.running) {
          stateLine = `Working · ${a.status || a.role}`;
        } else if (isLimited) {
          const untilTxt = (cd && (cd.untilLocal || (cd.until ? formatResetShort(cd.until) : ""))) || "";
          stateLine = a.alert || (untilTxt ? `Limited until ${untilTxt}` : "Usage limit reached");
        } else if (u && u.status === "ok" && u.primary) {
          const pct = Math.max(0, Math.min(100, Number(u.primary.remainingPct) || 0));
          const win = u.primary.label || u.primary.window || "quota";
          stateLine = `Idle · ${pct}% left (${win})`;
          stateShowsPrimary = true;
        } else {
          stateLine = a.status || (a.minsAgo != null ? `Idle · seen ${a.minsAgo}m ago` : a.role);
        }

        const seatColor = identityColor(a.letter || a.name, a.color);
        const isLive = Boolean(a.running || a.session === "cli");
        const isExp = a.letter === "P" || a.letter === "X";
        const roleShort = isExp ? "exp" : String(a.role || "").split(/\s+/)[0].toLowerCase();
        const liveDotHtml = isLive ? `<span class="crew-live-dot live" title="${a.running ? "Running live now" : "Session attached"}"></span>` : "";
        const roleHtml = roleShort ? `<span class="crew-role-tag br">${esc(roleShort)}</span>` : "";
        const agentClaims = claimsForAgent(a.letter, a.name, allClaims);
        const claimLineHtml = agentClaims.length
          ? `<div class="crew-claim-line" title="${esc(agentClaims.map((c) => `${c.slug}: ${(c.paths || []).join(", ")}`).join("\n"))}"><span class="crew-claim-badge">⚑ ${esc(agentClaims[0].slug)}${agentClaims.length > 1 ? ` +${agentClaims.length - 1}` : ""}</span></div>`
          : "";
        const hoverTip = [
          `${a.name} (${a.role}) · ${a.stateLabel || a.state}`,
          stateLine,
          a.branchStatus && a.branchStatus.branch ? `Branch: ${a.branchStatus.branch}` : "",
          agentClaims.length ? `Claims: ${agentClaims.map((c) => `${c.slug} (${(c.paths || []).join(", ")})`).join(" | ")}` : "",
          u && u.status === "ok" && Array.isArray(u.buckets) && u.buckets.length
            ? u.buckets.map((b) => `${b.name || b.label}: ${b.remainingPct}% left`).join(" · ")
            : (u && u.localStats && u.summary ? u.summary : ""),
        ].filter(Boolean).join("\n");

        return `
          <div class="${cls}" style="--seat-color:${seatColor}" data-seat="${a.letter}" data-seat-name="${esc(a.name)}" tabindex="0" role="button" aria-pressed="${isSelected ? "true" : "false"}" aria-label="${esc(`${a.name}: ${stateLine}`)}" title="${esc(hoverTip)}">
            ${renderCrewUsageRing(a, seatColor)}
            <div class="crew-seat-body">
              <div class="crew-seat-top seat-top">
                <span class="seat-name crew-seat-name">
                  <span class="crew-glyph" style="color:${seatColor}" aria-hidden="true">${a.icon}</span>
                  <span>${esc(a.name)}</span>
                </span>
                ${liveDotHtml}
                ${roleHtml}
              </div>
              <div class="crew-seat-state seat-status s">${esc(stateLine)}</div>
              ${renderCrewBranchLine(a)}
              ${claimLineHtml}
              ${renderCrewTelemetryMeta(a, stateShowsPrimary)}
            </div>
          </div>
        `;
      }).join("");

      grid.querySelectorAll(".seat-usage[data-usage-agent]").forEach((btn) => {
        btn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          openUsageModal(btn.dataset.usageAgent || "");
        });
      });

      grid.querySelectorAll(".agent-seat").forEach((el) => {
        const activateSeat = () => {
          const letter = el.dataset.seat;
          const seatName = el.dataset.seatName || "";
          if (!AGENT_LETTERS.includes(letter)) return;
          if (state.activeWorkTab === "runs") {
            state.activeRunAgent = letter;
            renderRuns(state.snap, true);
            renderAgents(state.snap);
            return;
          }
          // Filter Work list & Conversation feed by clicked agent (toggle off if already selected)
          state.filterAgent = state.filterAgent === seatName ? "" : seatName;
          const af = $("agent-filters");
          if (af) {
            af.querySelectorAll(".chip").forEach((c) => c.classList.toggle("active", c.dataset.agent === state.filterAgent));
          }
          if (state.snap) {
            renderAgents(state.snap);
            renderWorkList(state.snap, true);
            renderFeed(state.snap, true);
          }
        };
        el.addEventListener("click", activateSeat);
        el.addEventListener("keydown", (ev) => {
          if ((ev.key === "Enter" || ev.key === " ") && ev.target === el) {
            ev.preventDefault();
            activateSeat();
          }
        });
      });
    }

    const usageModal = $("usage-modal");
    if (usageModal && !usageModal.hidden) {
      renderUsageModal(snap);
    }
  }

  function renderUsageBucketRow(b) {
    const pct = Math.max(0, Math.min(100, Number(b.remainingPct) || 0));
    const used = Math.max(0, Math.min(100, Number(b.usedPct != null ? b.usedPct : (100 - pct)) || 0));
    const tone = quotaTone(pct);
    const resetCopy = b.resetsAt ? `Resets ${formatEastern(b.resetsAt, { date: true })}` : "No reset scheduled";
    return `
      <div class="usage-bucket">
        <div class="usage-bucket-head">
          <span class="usage-bucket-name">
            <span class="usage-win-badge">${esc(b.label || b.window || "quota")}</span>
            <span>${esc(b.name || b.label || "Limit")}</span>
          </span>
          <span class="usage-bar-meta">
            <strong class="usage-pct is-${tone}">${pct}% left</strong>
            <span class="usage-used-dim">(${used}% used)</span>
          </span>
        </div>
        <div class="usage-track usage-track-md" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct}">
          <div class="usage-fill is-${tone}" style="width:${pct}%"></div>
        </div>
        <div class="usage-bucket-foot">
          <span>${esc(resetCopy)}</span>
          ${b.description && b.description !== `${pct}% remaining (${used}% used)` ? `<span class="usage-bucket-desc">${esc(b.description)}</span>` : ""}
        </div>
      </div>
    `;
  }

  function renderUsageModal(snap) {
    const body = $("usage-modal-body");
    if (!body || !snap) return;
    const agents = (snap.agents || []).filter((a) => AGENT_LETTERS.includes(a.letter));
    const sig = JSON.stringify([state.usageFocusAgent, snap.readonly, agents.map((a) => [a.letter, a.name, a.state, a.stateLabel, a.usage])]);
    if (sig === state.lastUsageModalSig) return;
    state.lastUsageModalSig = sig;

    if (!agents.length) {
      body.innerHTML = `<div class="empty-state">No agents configured yet.</div>`;
      return;
    }

    const okQuotas = agents.filter((a) => a.usage && a.usage.status === "ok" && a.usage.primary);
    const lowestPct = okQuotas.length
      ? Math.min(...okQuotas.map((a) => Math.max(0, Math.min(100, Number(a.usage.primary.remainingPct) || 0))))
      : null;
    const totalRunsHour = agents.reduce((acc, a) => acc + Number((a.usage && a.usage.runCap && a.usage.runCap.used) || 0), 0);
    const activeCooldowns = agents.filter((a) => a.usage && a.usage.cooldown && a.usage.cooldown.active).length;
    const summaryStripHtml = `
      <div class="usage-fleet-strip">
        <div class="usage-fleet-stat">
          <span class="usage-fleet-label">Live Quota</span>
          <strong class="usage-fleet-val">${okQuotas.length} / ${agents.length}</strong>
        </div>
        <div class="usage-fleet-stat">
          <span class="usage-fleet-label">Lowest Headroom</span>
          <strong class="usage-fleet-val ${lowestPct == null ? "" : `usage-pct is-${quotaTone(lowestPct)}`}">${lowestPct == null ? "—" : `${lowestPct}%`}</strong>
        </div>
        <div class="usage-fleet-stat">
          <span class="usage-fleet-label">Runs (1h)</span>
          <strong class="usage-fleet-val">${totalRunsHour}</strong>
        </div>
        <div class="usage-fleet-stat">
          <span class="usage-fleet-label">Cooldowns</span>
          <strong class="usage-fleet-val ${activeCooldowns ? "usage-pct is-warn" : ""}">${activeCooldowns ? `${activeCooldowns} active` : "Clear"}</strong>
        </div>
      </div>
    `;

    body.innerHTML = `${summaryStripHtml}<div class="usage-grid">${agents.map((a) => {
      const u = a.usage || {};
      const rc = u.runCap || { used: 0, limit: 12, timeoutMinutes: 30, reached: false };
      const cd = u.cooldown || { active: false, kind: "", until: "", untilLocal: "", reason: "" };
      const focused = state.usageFocusAgent && state.usageFocusAgent === a.letter;

      const isLocal = u.provider === "local" || Boolean(u.localStats);
      const sectionLabel = isLocal ? "Local API" : "Provider Quota";
      let providerHtml = "";
      if (isLocal) {
        const ls = u.localStats || {};
        const rows = [];
        const statusText = ls.reachable === true
          ? (ls.modelAvailable === false
            ? "Reachable · model not listed"
            : (ls.modelLoaded === true
              ? "Reachable · model loaded"
              : (ls.modelLoaded === false ? "Reachable · standby" : "Reachable")))
          : (u.status === "loading" || u.refreshing ? "Checking Local API…" : "Offline / unreachable");
        rows.push(["Status", statusText]);
        if (ls.backend) rows.push(["Backend", ls.backend]);
        if (ls.model || u.model) rows.push(["Model", ls.model || u.model]);
        if (ls.loadedModel && ls.loadedModel !== (ls.model || u.model)) {
          rows.push(["Loaded", ls.loadedModel]);
        }
        if (Number(ls.modelCount) > 0) rows.push(["Models", String(ls.modelCount)]);
        if (Number(ls.contextLength) > 0) rows.push(["Context", `${Number(ls.contextLength).toLocaleString()} tok`]);
        if (Number(ls.pingMs) > 0) rows.push(["API response", formatCompactDurationMs(ls.pingMs)]);
        if (Number(ls.requestMs) > 0) rows.push(["Last request", formatCompactDurationMs(ls.requestMs)]);
        if (Number(ls.lastRunMs) > 0) rows.push(["Last run", formatCompactDurationMs(ls.lastRunMs)]);
        if (Number(ls.lastTokens) > 0) {
          let tokCopy = Number(ls.lastTokens).toLocaleString();
          if (Number(ls.promptTokens) > 0 && Number(ls.completionTokens) > 0) {
            const cachedPart = Number(ls.cachedTokens) > 0 ? `, ${Number(ls.cachedTokens).toLocaleString()} cached` : "";
            tokCopy += ` (${Number(ls.promptTokens).toLocaleString()} in${cachedPart} / ${Number(ls.completionTokens).toLocaleString()} out)`;
          } else if (Number(ls.cachedTokens) > 0) {
            tokCopy += ` (${Number(ls.cachedTokens).toLocaleString()} cached)`;
          }
          rows.push(["Last run tokens", tokCopy]);
        } else if (Number(ls.cachedTokens) > 0) {
          rows.push(["Cached tokens", Number(ls.cachedTokens).toLocaleString()]);
        }
        if (Number(ls.tokensLastHour) > 0) {
          rows.push(["Tokens (1h)", Number(ls.tokensLastHour).toLocaleString()]);
        }
        if (Number(ls.tokensPerSecond) > 0) {
          rows.push(["Est. rate", `~${Number(ls.tokensPerSecond).toFixed(1)} tok/s`]);
        }
        if (Number(ls.requests) > 1) {
          rows.push(["Requests", String(ls.requests)]);
        }
        providerHtml = rows.map(([k, v]) => `<div class="usage-kv-row"><span>${esc(k)}</span><span>${esc(v)}</span></div>`).join("");
        if (u.status === "unavailable" && u.note) {
          providerHtml += `<div class="usage-note-box is-warn">${esc(u.note)}</div>`;
        }
      } else if (u.status === "ok" && Array.isArray(u.groups) && u.groups.length) {
        const groupBadgeLabel = u.model ? "Active model group" : "Primary quota";
        providerHtml = u.groups.map((g) => {
          const isSelected = u.groups.length > 1 && g.name && g.name === u.selectedGroup;
          return `
            <div class="usage-group${isSelected ? " is-active-group" : ""}">
              <div class="usage-group-head">
                <span class="usage-group-name">${esc(g.name || "Quota")}</span>
                ${isSelected ? `<span class="usage-active-pill">${esc(groupBadgeLabel)}</span>` : ""}
              </div>
              ${(g.buckets || []).map(renderUsageBucketRow).join("")}
            </div>
          `;
        }).join("");
      } else if (u.status === "ok" && Array.isArray(u.buckets) && u.buckets.length) {
        providerHtml = u.buckets.map(renderUsageBucketRow).join("");
      } else if (u.status === "summary") {
        providerHtml = `<div class="usage-note-box">${esc(u.summary || "Plan usage summary available.")}</div>`;
      } else if (u.status === "loading" || u.refreshing) {
        providerHtml = `<div class="usage-note-box">Checking live CLI quota…</div>`;
      } else if (u.status === "unsupported") {
        providerHtml = `<div class="usage-note-box is-muted">${esc(u.summary || "Live quota is not exposed by this CLI.")}</div>`;
      } else {
        providerHtml = `<div class="usage-note-box is-warn">${esc(u.note || "Live quota unavailable.")}</div>`;
      }

      const creditsHtml = (u.credits && (u.credits.unlimited || u.credits.hasCredits))
        ? `<div class="usage-kv-row"><span>Credits</span><span>${u.credits.unlimited ? "Unlimited" : esc(u.credits.balance || "Available")}</span></div>`
        : "";

      const metaParts = [];
      if (u.source) metaParts.push(`Source: ${u.source}`);
      if (u.observedAt) metaParts.push(`Observed ${formatEastern(u.observedAt, { date: true })}`);
      const metaHtml = metaParts.length ? `<div class="usage-source-meta">${esc(metaParts.join(" · "))}</div>` : "";
      const warnNoteHtml = (u.note && (u.status === "ok" || u.status === "summary"))
        ? `<div class="usage-inline-warn">${esc(u.note)}</div>`
        : "";

      const isUnlimitedCap = Number(rc.limit) === 0;
      const runPct = !isUnlimitedCap && rc.limit > 0 ? Math.min(100, Math.round((rc.used / rc.limit) * 100)) : 0;
      const runCapLabel = isUnlimitedCap
        ? `${rc.used} runs · unlimited`
        : `${rc.used} / ${rc.limit} runs · 1h`;
      const cooldownHtml = cd.active
        ? `
          <div class="usage-cooldown-box is-${cd.kind === "auth" ? "error" : "warn"}">
            <div class="usage-cooldown-copy">
              <strong>${cd.kind === "limit" ? `Limited until ${esc(cd.untilLocal || formatResetShort(cd.until) || "?")}` : (cd.kind === "solo" ? "Paused (solo mode)" : "Signed out")}</strong>
              ${cd.reason ? `<div class="usage-cooldown-reason">${esc(cd.reason)}</div>` : ""}
            </div>
            ${!snap.readonly ? `<button type="button" class="btn btn-ghost btn-xs" data-resume-agent="${esc(a.name.toLowerCase())}">Resume</button>` : ""}
          </div>
        `
        : `<div class="usage-cooldown-clear">✓ Clear — no active dispatcher pause</div>`;

      const seatColor = identityColor(a.letter || a.name, a.color);
      return `
        <article class="usage-card${focused ? " is-focused" : ""}" style="--seat-color:${seatColor}">
          <div class="usage-card-head">
            <div class="usage-card-id">
              <span class="seat-name" style="color:${seatColor}"><span>${a.icon}</span><span>${esc(a.name)}</span></span>
              <span class="usage-role">${esc(a.role)}</span>
            </div>
            <div class="usage-card-badges">
              ${u.plan ? `<span class="usage-plan-pill">${esc(u.plan)}</span>` : ""}
              ${u.model ? `<span class="usage-model-pill" title="Configured --model">${esc(u.model)}</span>` : ""}
              ${u.stale ? `<span class="usage-stale-tag">stale</span>` : ""}
              <span class="state-pill ${a.state}">${esc(a.stateLabel)}</span>
            </div>
          </div>

          <div class="usage-section">
            <div class="usage-section-label">${esc(sectionLabel)}</div>
            ${providerHtml}
            ${creditsHtml}
            ${warnNoteHtml}
            ${metaHtml}
          </div>

          <div class="usage-split-footer">
            <div class="usage-section usage-section-compact">
              <div class="usage-section-label">LatchCrew Run Cap</div>
              <div class="usage-runcap-row">
                <span class="runcap-pill${isUnlimitedCap ? " is-unlimited" : (rc.reached ? " is-reached" : "")}">${esc(runCapLabel)}</span>
                <span class="usage-timeout-meta">Timeout ${rc.timeoutMinutes}m</span>
              </div>
              <div class="usage-track usage-track-sm">
                <div class="usage-fill is-${isUnlimitedCap ? "ok" : (rc.reached ? "low" : (runPct >= 75 ? "warn" : "ok"))}" style="width:${runPct}%"></div>
              </div>
            </div>
            <div class="usage-section usage-section-compact">
              <div class="usage-section-label">Dispatcher Cooldown</div>
              ${cooldownHtml}
            </div>
          </div>
        </article>
      `;
    }).join("")}</div>`;

    body.querySelectorAll("[data-resume-agent]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!api() || !api().run_command) return;
        const res = await api().run_command(`/resume ${btn.dataset.resumeAgent}`);
        showToast((res && res.output) || "Resumed.", !(res && res.ok));
        refresh(false);
      });
    });
  }

  function openUsageModal(focusLetter = "") {
    state.usageFocusAgent = focusLetter || "";
    state.lastUsageModalSig = "";
    if (state.snap) renderUsageModal(state.snap);
    $("usage-modal").hidden = false;
  }

  async function triggerUsageRefresh(force = true) {
    const b = api();
    if (!b || typeof b.refresh_usage !== "function") {
      showToast("Usage refresh is unavailable in preview mode.", false);
      return;
    }
    try {
      const res = await b.refresh_usage(null, force);
      if (res && res.output) showToast(res.output, !res.ok);
      refresh(false);
      setTimeout(() => refresh(false), 1200);
      setTimeout(() => refresh(false), 3000);
    } catch (err) {
      showToast(String(err && err.message ? err.message : err) || "Usage refresh failed.", true);
    }
  }

  function renderNeeds(snap) {
    const card = $("needs-card");
    const badge = $("needs-badge");
    const list = $("needs-list");
    badge.textContent = String(snap.needs.length);

    const hasErr = snap.needs.some((n) => n.severity === "error");
    card.className = "panel-block needs-card" + (snap.needs.length ? (hasErr ? " has-error" : " has-warn") : "");

    if (!snap.needs.length) {
      list.innerHTML = `<div class="empty-state ok">✓ All clear — nothing needs your attention.</div>`;
      return;
    }

    list.innerHTML = snap.needs.map((n) => {
      const nColor = identityColor(n.letter || n.frm || n.id, n.color);
      return `
      <div class="needs-item" data-key="${esc(n.key)}">
        <span class="needs-badge ${n.severity}">${esc(n.badge)}</span>
        <div class="needs-copy">
          <div class="needs-text">
            <span style="color:${nColor};font-weight:600">${n.icon} ${esc(n.frm)}</span>
            <span style="color:var(--text-muted);font-family:var(--font-mono);font-size:11px"> ${esc(n.id)}</span> · ${esc(n.text)}
          </div>
          <div class="needs-hint">${esc(n.hint)}</div>
        </div>
      </div>
    `;
    }).join("");

    list.querySelectorAll(".needs-item").forEach((el) => {
      el.addEventListener("click", () => openDetail(el.dataset.key));
    });
  }

  function renderTopicSelect(snap) {
    const scope = $("conversation-project-filter");
    scope.hidden = !snap.activeProject;
    if (snap.activeProject) scope.options[0].textContent = snap.activeProject.name;
    scope.value = snap.conversationAllProjects ? "all" : "current";
    const sel = $("topic-filter");
    const current = state.filterTopic;
    const options = [`<option value="">All topics</option>`]
      .concat(snap.topics.map((t) => `<option value="${esc(t)}"${t === current ? " selected" : ""}>topic: ${esc(t)}</option>`));
    sel.innerHTML = options.join("");
  }

  function kindPillHtml(m) {
    if (m.kind === "ask") {
      return m.isOpenAsk
        ? `<span class="kind-pill ask">ASK</span>`
        : `<span class="kind-pill ask-done">ASK ✓</span>`;
    }
    if (m.kind === "approve") {
      if (m.isRevoked) return `<span class="kind-pill revoked">REVOKED</span>`;
      if (m.isChatApprove) return `<span class="kind-pill chat-app">APPROVED · CHAT</span>`;
      return `<span class="kind-pill approve">APPROVED</span>`;
    }
    if (m.kind === "handoff") return `<span class="kind-pill handoff">HANDOFF</span>`;
    if (m.kind === "mini") return `<span class="kind-pill mini" title="Answers a handoff; wakes nobody">MINI HANDOFF</span>`;
    if (m.kind === "done") return `<span class="kind-pill done">DONE</span>`;
    return `<span class="kind-pill fyi">FYI</span>`;
  }

  function shouldHideSystemMsg(m) {
    if (state.showSystemMsgs) return false;
    if (state.filterTopic === "sync" || state.filterTopic === "align") return false;
    if (state.search.trim()) return false;
    return isSystemMessage(m);
  }

  function updateShowSystemButton(snap) {
    const btn = $("btn-show-system");
    if (!btn || !snap) return;
    const msgs = Array.isArray(snap.messages) ? snap.messages : [];
    const sysCount = msgs.filter((m) => isSystemMessage(m)).length;
    btn.classList.toggle("active", state.showSystemMsgs);
    btn.setAttribute("aria-pressed", state.showSystemMsgs ? "true" : "false");
    btn.textContent = state.showSystemMsgs
      ? `System shown${sysCount ? ` (${sysCount})` : ""}`
      : (sysCount ? `Show system (${sysCount})` : "Show system");
  }

  function messageMatchesFilter(m, q) {
    if (shouldHideSystemMsg(m)) return false;
    if (state.filterAgent && m.frm !== state.filterAgent) return false;
    if (state.filterTopic && m.topic !== state.filterTopic) return false;
    if (state.filterKind === "open-ask" && !m.isOpenAsk) return false;
    else if (state.filterKind && state.filterKind !== "open-ask" && m.kind !== state.filterKind) return false;
    if (q) {
      const hay = `${m.id} ${m.frm} ${(m.to || []).join(" ")} ${m.topic} ${m.subject} ${m.body}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  }

  function filteredMessages(snap) {
    const q = state.search.trim().toLowerCase();
    return snap.messages.filter((m) => messageMatchesFilter(m, q));
  }

  function hasActiveFeedFilter() {
    return Boolean(state.filterAgent || state.filterTopic || state.filterKind || state.search.trim());
  }

  function filteredThreads(snap) {
    const threads = Array.isArray(snap.threads) ? snap.threads : [];
    const q = state.search.trim().toLowerCase();
    const activeFilter = hasActiveFeedFilter();
    const out = [];
    for (const t of threads) {
      if (!t || !t.root) continue;
      const root = t.root;
      const allMsgs = Array.isArray(t.messages) ? t.messages : [root];
      const replies = allMsgs.filter((m) => m.id !== root.id && !shouldHideSystemMsg(m));
      if (!activeFilter) {
        if (shouldHideSystemMsg(root) && replies.length === 0) continue;
        out.push({ thread: t, root, replies, matchedReply: false });
        continue;
      }
      const rootMatches = messageMatchesFilter(root, q);
      const matchedReplies = replies.filter((m) => messageMatchesFilter(m, q));
      if (rootMatches || matchedReplies.length) {
        out.push({ thread: t, root, replies, matchedReply: matchedReplies.length > 0 });
      }
    }
    return out;
  }

  function isThreadExpanded(threadId, openCount, matchedReply, unread = 0) {
    if (state.activeThreadReplyId === threadId) return true;
    if (unread > 0 && !state.collapsedThreads.has(threadId)) { state.expandedThreads.add(threadId); return true; }
    if (state.expandedThreads.has(threadId)) return true;
    if (state.collapsedThreads.has(threadId)) return false;
    return openCount > 0 || matchedReply;
  }

  function defaultThreadReplyTarget(root, replies) {
    const all = [root, ...replies];
    for (let i = all.length - 1; i >= 0; i--) {
      const m = all[i];
      if (m.isOpenAsk && AGENT_LETTERS.includes(m.letter)) {
        return { letter: m.letter, kind: "ask" };
      }
    }
    for (let i = all.length - 1; i >= 0; i--) {
      const m = all[i];
      if (AGENT_LETTERS.includes(m.letter)) {
        return { letter: m.letter, kind: "fyi" };
      }
    }
    return { letter: "S", kind: "fyi" };
  }

  function formatSize(n) { return n >= 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB"; }

  function renderAttachTray() {
    const tray = $("attach-tray");
    if (!tray) return;
    tray.hidden = !state.attachments.length;
    tray.innerHTML = state.attachments.map((f, i) =>
      `<span class="attach-chip">${f.kind === "image" ? "🖼" : f.kind === "audio" ? "🎵" : f.kind === "video" ? "🎬" : "📄"} ${esc(f.name)} <small>${formatSize(f.size)}</small>` +
      `<button type="button" data-remove-attach="${i}" aria-label="Remove ${esc(f.name)}">×</button></span>`).join("");
    tray.querySelectorAll("[data-remove-attach]").forEach((b) => b.addEventListener("click", () => {
      state.attachments.splice(Number(b.dataset.removeAttach), 1); renderAttachTray();
    }));
  }

  async function pickAttachments() {
    const bridge = api();
    if (!bridge || typeof bridge.pick_attachments !== "function") { showToast("Attaching files needs the desktop app.", true); return; }
    const res = await bridge.pick_attachments();
    if (res && res.output) showToast(res.output, !res.ok);
    const have = new Set(state.attachments.map((f) => f.path));
    for (const f of (res && res.files) || []) if (!have.has(f.path) && state.attachments.length < 5) state.attachments.push(f);
    renderAttachTray();
  }

  function attachmentsHtml(m) {
    if (!m.attachments || !m.attachments.length) return "";
    return `<div class="msg-attachments">` + m.attachments.map((a) => {
      const id = esc(m.id), nm = esc(a.name);
      const media = a.kind === "image" ? `<img class="att-media" alt="${nm}" data-att-load="${id}|${nm}" />`
        : a.kind === "audio" ? `<audio class="att-media" controls preload="none" data-att-load="${id}|${nm}"></audio>`
        : a.kind === "video" ? `<video class="att-media" controls preload="none" data-att-load="${id}|${nm}"></video>` : "";
      return `<div class="att-item">${media}<button type="button" class="mini-btn" data-att-open="${id}|${nm}">📎 ${nm}</button></div>`;
    }).join("") + `</div>`;
  }

  function wireAttachments(root) {
    const bridge = api();
    root.querySelectorAll("[data-att-load]").forEach((el) => {
      if (el.dataset.attDone) return;
      el.dataset.attDone = "1";
      const [mid, name] = el.dataset.attLoad.split("|");
      if (bridge && bridge.get_attachment) bridge.get_attachment(mid, name).then((r) => { if (r && r.ok) el.src = r.uri; });
    });
    root.querySelectorAll("[data-att-open]").forEach((b) => b.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const [mid, name] = b.dataset.attOpen.split("|");
      if (bridge && bridge.open_attachment) bridge.open_attachment(mid, name).then((r) => { if (r && !r.ok) showToast(r.output, true); });
    }));
  }

  function renderMessageCardHtml(m, opts = {}) {
    const { isReply = false, threadRootId = "", threadBarHtml = "", canThreadReply = false } = opts;
    const isNew = isReply && m.letter !== "R" && !(m.receipts || []).some((r) => r.letter === "R");
    const replyTo = isReply && m.re && m.re.length
      ? `<div class="reply-to">↩ replying to ${esc(m.re.join(", "))}</div>` : "";
    const cls = [
      "msg-card",
      isReply ? "is-reply" : "",
      m.isOpenAsk ? "is-open-ask" : "",
      m.isRevoked ? "is-revoked" : "",
      isNew ? "is-new" : "",
    ].filter(Boolean).join(" ");
    const sess = m.session ? `<span class="sess-tag ${m.session === "remote" ? "remote" : ""}">${esc(m.session)}</span>` : "";
    const bodyHtml = m.body
      ? `<div class="msg-body ${state.richFormat ? "is-rich " : ""}${state.fullBodies ? "" : "clamped"}">${formatMessageBody(m.body)}</div>`
      : "";
    const devMetaHtml = renderDevMetaBar(m);
    const chips = [];
    if (m.topic) chips.push(`<span class="meta-chip">#${esc(m.topic)}</span>`);
    if (m.re && m.re.length) chips.push(`<span class="meta-chip">re ${esc(m.re.join(", "))}</span>`);
    if (m.closes && m.closes.length) chips.push(`<span class="meta-chip">closes ${esc(m.closes.join(", "))}</span>`);
    if (m.action && m.target) chips.push(`<span class="meta-chip">${esc(m.action)}: ${esc(m.target)}</span>`);
    if (m.isOpenAsk && m.waiting && m.waiting.length) chips.push(`<span class="meta-chip waiting">waiting: ${esc(m.waiting.join(", "))}</span>`);

    const ownerName = AGENT_STYLE.R ? AGENT_STYLE.R.name : "";
    const replyTargetLetter = AGENT_LETTERS.includes(m.letter) ? m.letter : "";
    let replyBtn = "";
    if (canThreadReply && threadRootId) {
      replyBtn = `<button type="button" class="mini-btn" data-thread-reply="${esc(threadRootId)}" data-reply-letter="${esc(replyTargetLetter)}">↩ Reply in thread</button>`;
    } else if (m.isOpenAsk && m.letter !== "R" && m.frm !== ownerName) {
      replyBtn = `<button type="button" class="mini-btn" data-reply-agent="${esc(m.frm.toLowerCase())}">↩ Reply</button>`;
    }
    const closeBtn = m.isOpenAsk
      ? `<button type="button" class="mini-btn" data-close-id="${esc(m.id)}">✓ Close</button>`
      : "";

    const timeEt = formatEastern(m.when || m.timeShort, { seconds: true });
    const timeTitle = formatEastern(m.when || m.timeShort, { date: true });

    const msgColor = identityColor(m.letter || m.frm, m.color);
    return `
      <article class="${cls}" style="--card-accent:${msgColor}" data-msg-id="${esc(m.id)}">
        <div class="msg-head">
          <button type="button" class="msg-id msg-id-btn" data-copy-raw="${esc(m.id)}" data-copy-label="Copied ${esc(m.id)}" title="Click to copy ID ${esc(m.id)}">${esc(m.id)}</button>
          ${isNew ? `<span class="new-badge">NEW</span>` : ""}
          <span class="msg-sender" style="color:${msgColor}">${m.icon} ${esc(m.frm)}</span>
          ${sess}
          <span class="msg-arrow">→</span>
          <span class="msg-to">${esc((m.to || []).join(", "))}</span>
          <div class="msg-head-right">
            ${kindPillHtml(m)}
            <span class="msg-time" title="${esc(timeTitle)}">${esc(timeEt)}</span>
          </div>
        </div>
        ${replyTo}
        <div class="msg-subject">${state.richFormat ? formatInlineDevText(m.subject, knownMessageIdSet()) : esc(m.subject)}</div>
        ${devMetaHtml}
        ${bodyHtml}
        ${attachmentsHtml(m)}
        ${renderReceiptStrip(m)}
        <div class="msg-foot">
          ${chips.join("")}
          <div class="card-quick-actions">
            ${replyBtn}
            ${closeBtn}
            <button type="button" class="mini-btn" data-thread-id="${esc(threadRootId || m.id)}">Thread</button>
          </div>
        </div>
        ${threadBarHtml}
      </article>
    `;
  }

  function renderThreadReplyBoxHtml(root, replies) {
    const rootId = root.id;
    const draft = state.threadReplyDraft && state.threadReplyDraft.rootId === rootId
      ? state.threadReplyDraft
      : { rootId, ...defaultThreadReplyTarget(root, replies), text: "", closeIds: [] };
    const checkedSet = new Set(draft.closeIds || []);
    const openAsksInThread = [root, ...replies].filter((m) => m.isOpenAsk);
    const agentOpts = AGENT_LETTERS.filter((l) => shownAgents.includes(l) || l === draft.letter).map((l) => {
      const p = AGENT_STYLE[l] || { icon: "•", name: l };
      return `<option value="${l}"${l === draft.letter ? " selected" : ""}>${p.icon} ${esc(p.name)}</option>`;
    }).join("");
    // C4: never pre-tick any ask; only explicitly checked asks close.
    const closesHtml = openAsksInThread.length
      ? `
        <div class="thread-reply-closes">
          <div class="thread-reply-closes-label">Close open asks with this reply (optional — unchecked stays open):</div>
          ${openAsksInThread.map((a) => `
            <label class="thread-close-opt">
              <input type="checkbox" class="thread-close-chk" value="${esc(a.id)}"${checkedSet.has(a.id) ? " checked" : ""} />
              <span><strong style="font-family:var(--font-mono)">${esc(a.id)}</strong> (${esc(a.frm)}): ${esc(a.subject)}</span>
            </label>
          `).join("")}
        </div>
      `
      : "";

    return `
      <div class="thread-reply-box" data-reply-box-for="${esc(rootId)}">
        <div class="thread-reply-head">
          <span class="thread-reply-title">↩ Reply in thread ${esc(rootId)}</span>
          <select class="select-compact thread-reply-agent" aria-label="Reply recipient">
            ${agentOpts}
          </select>
          <select class="select-compact thread-reply-kind" aria-label="Reply kind">
            <option value="ask"${draft.kind === "ask" ? " selected" : ""}>ASK (needs response)</option>
            <option value="fyi"${draft.kind === "fyi" ? " selected" : ""}>FYI (no action needed)</option>
          </select>
        </div>
        ${closesHtml}
        <form class="thread-reply-form" data-reply-form-for="${esc(rootId)}">
          <textarea rows="3" class="thread-reply-input" aria-label="Thread reply" placeholder="Reply linked to ${esc(rootId)}…" autocomplete="off">${esc(draft.text)}</textarea>
          <button type="submit" class="btn btn-primary btn-xs">Send ↵</button>
          <button type="button" class="btn btn-ghost btn-xs thread-reply-cancel">Cancel</button>
        </form>
      </div>
    `;
  }

  function openThreadReply(rootId, preferredLetter = "") {
    if (!state.snap || state.snap.readonly) {
      showToast("Read-only preview mode: replying disabled.", true);
      return;
    }
    const threads = Array.isArray(state.snap.threads) ? state.snap.threads : [];
    const t = threads.find((x) => x && x.id === rootId);
    const root = t ? t.root : null;
    const replies = t && Array.isArray(t.messages) ? t.messages.filter((m) => m.id !== rootId) : [];
    const def = root ? defaultThreadReplyTarget(root, replies) : { letter: "S", kind: "fyi" };
    const chosenLetter = AGENT_LETTERS.includes(preferredLetter) ? preferredLetter : def.letter;
    state.activeThreadReplyId = rootId;
    state.expandedThreads.add(rootId);
    state.collapsedThreads.delete(rootId);
    state.threadReplyDraft = {
      rootId,
      letter: chosenLetter,
      kind: def.kind,
      text: "",
      closeIds: [],
    };
    renderFeed(state.snap, true);
    const box = document.querySelector(`.thread-reply-box[data-reply-box-for="${rootId}"] .thread-reply-input`);
    if (box) box.focus();
  }

  function renderActiveFilters() {
    const bar = $("feed-active-filters");
    if (!bar) return;
    const pills = [];
    if (state.filterAgent) {
      pills.push(`<button type="button" class="active-filter-pill" data-clear-filter="agent" title="Clear agent filter">Agent: <strong>${esc(state.filterAgent)}</strong> ✕</button>`);
    }
    if (state.filterKind) {
      const kindLabels = {
        ask: "Asks", "open-ask": "Open Asks", approve: "Approvals",
        handoff: "Handoffs", mini: "Mini handoffs", done: "Done", fyi: "FYI",
      };
      pills.push(`<button type="button" class="active-filter-pill" data-clear-filter="kind" title="Clear kind filter">Kind: <strong>${esc(kindLabels[state.filterKind] || state.filterKind)}</strong> ✕</button>`);
    }
    if (state.filterTopic) {
      pills.push(`<button type="button" class="active-filter-pill" data-clear-filter="topic" title="Clear topic filter">Topic: <strong>#${esc(state.filterTopic)}</strong> ✕</button>`);
    }
    if (state.search.trim()) {
      pills.push(`<button type="button" class="active-filter-pill" data-clear-filter="search" title="Clear search">Search: <strong>“${esc(state.search.trim())}”</strong> ✕</button>`);
    }
    if (!pills.length) {
      bar.hidden = true;
      bar.innerHTML = "";
      return;
    }
    bar.hidden = false;
    bar.innerHTML = `<span class="active-filters-label">Filters:</span>${pills.join("")}<button type="button" class="active-filter-clear" data-clear-filter="all">Clear all</button>`;
    bar.querySelectorAll("[data-clear-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const which = btn.dataset.clearFilter;
        if (which === "all" || which === "agent") {
          state.filterAgent = "";
          const af = $("agent-filters");
          if (af) af.querySelectorAll(".chip").forEach((c) => c.classList.toggle("active", c.dataset.agent === ""));
        }
        if (which === "all" || which === "kind") {
          state.filterKind = "";
          const kf = $("kind-filter");
          if (kf) kf.value = "";
        }
        if (which === "all" || which === "topic") {
          state.filterTopic = "";
          const tf = $("topic-filter");
          if (tf) tf.value = "";
        }
        if (which === "all" || which === "search") {
          state.search = "";
          const si = $("search-input");
          if (si) si.value = "";
          const sc = $("search-clear");
          if (sc) sc.hidden = true;
        }
        if (state.snap) {
          renderTopbar(state.snap);
          renderFeed(state.snap, true);
        }
      });
    });
  }

  function updateFeedJumpButton() {
    const feed = $("message-feed");
    const btn = $("btn-jump-latest");
    if (!feed || !btn) return;
    const dist = (feed.scrollHeight || 0) - (feed.scrollTop || 0) - (feed.clientHeight || 0);
    btn.hidden = !(dist > 140);
  }

  function renderFeed(snap, force = false) {
    updateShowSystemButton(snap);
    renderActiveFilters();
    const useThreads = Array.isArray(snap.threads) && snap.threads.length > 0;
    const canThreadReply = !snap.readonly && (Boolean(window.__STATIC_SNAPSHOT__) || Boolean(api() && typeof api().reply_in_thread === "function"));
    const feed = $("message-feed");

    if (useThreads) {
      const tList = filteredThreads(snap);
      const visibleMsgCount = tList.reduce((acc, item) => acc + 1 + item.replies.length, 0);
      const expandedSig = Array.from(state.expandedThreads).sort().join(",");
      const collapsedSig = Array.from(state.collapsedThreads).sort().join(",");
      const msgSig = (m) => `${m.id}:${m.isOpenAsk}:${m.isRevoked}:${(m.receipts || []).length}:${(m.taken || m.takenBy || []).length}`;
      const sig = `T|${tList.map(({ thread, root, replies }) =>
        `${thread.id}:${thread.reply_count}:${thread.open_count}:${thread.unread_count}:${msgSig(root)}:${replies.map(msgSig).join(".")}`
      ).join("|")}|E:${expandedSig}|C:${collapsedSig}|R:${state.activeThreadReplyId}|F:${state.fullBodies}|RF:${state.richFormat}|SYS:${state.showSystemMsgs}`;

      $("feed-count").textContent = `Showing ${tList.length} conversation${tList.length === 1 ? "" : "s"} (${visibleMsgCount} of ${snap.totalMessages} messages)`;
      if (!force && sig === state.lastFeedSig) return;
      state.lastFeedSig = sig;

      const wasAtBottom = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 60;
      if (!tList.length) {
        feed.innerHTML = `<div class="empty-state" style="padding:24px">No conversations match the current filter.</div>`;
        updateFeedJumpButton();
        return;
      }

      feed.innerHTML = tList.map(({ thread, root, replies, matchedReply }) => {
        const totalReplies = Math.max(Number(thread.reply_count) || 0, replies.length);
        const openCount = Number(thread.open_count) || 0;
        const unread = Number(thread.unread_count) || 0;
        const expanded = isThreadExpanded(thread.id, openCount, matchedReply, unread);
        const hasReplies = totalReplies > 0;

        let threadBarHtml = "";
        if (hasReplies) {
          const arrow = expanded ? "▾" : "▸";
          const replyLbl = `${totalReplies} repl${totalReplies === 1 ? "y" : "ies"}`;
          const newPill = unread > 0 ? `<span class="thread-new-pill">${unread} new</span>` : "";
          const openPill = openCount > 0 ? `<span class="thread-open-pill">${openCount} open</span>` : "";
          const lastWhen = thread.latest_when ? `<span class="thread-latest-meta">Last reply ${esc(formatEastern(thread.latest_when))}</span>` : "";
          threadBarHtml = `
            <div class="thread-bar">
              <button type="button" class="thread-toggle-btn" data-toggle-thread="${esc(thread.id)}" aria-expanded="${expanded ? "true" : "false"}">
                ${arrow} ${esc(replyLbl)}
              </button>
              ${newPill}
              ${openPill}
              ${lastWhen}
            </div>
          `;
        }

        const rootHtml = renderMessageCardHtml(root, {
          isReply: false,
          threadRootId: thread.id,
          threadBarHtml,
          canThreadReply,
        });

        let repliesHtml = "";
        if (hasReplies) {
          const moreCount = totalReplies - replies.length;
          const moreBtn = moreCount > 0
            ? `<button type="button" class="thread-more-btn" data-thread-id="${esc(thread.id)}">View full history (${totalReplies} total replies, ${moreCount} earlier)…</button>`
            : "";
          const replyCards = replies.map((r) => renderMessageCardHtml(r, {
            isReply: true,
            threadRootId: thread.id,
            canThreadReply,
          })).join("");
          repliesHtml = `
            <div class="thread-replies" data-replies-for="${esc(thread.id)}"${expanded ? "" : " hidden"}>
              ${moreBtn}
              ${replyCards}
            </div>
          `;
        }

        const inlineReplyHtml = (canThreadReply && state.activeThreadReplyId === thread.id)
          ? renderThreadReplyBoxHtml(root, replies)
          : "";

        return `
          <section class="thread-group" data-thread-id="${esc(thread.id)}">
            ${rootHtml}
            ${repliesHtml}
            ${inlineReplyHtml}
          </section>
        `;
      }).join("");

      wireFeedCardHandlers(feed);
      wireThreadHandlers(feed);
      wireAttachments(feed);
      if (wasAtBottom || !feed.scrollTop) {
        feed.scrollTop = feed.scrollHeight;
      }
      updateFeedJumpButton();
      observeVisibleFeedCards();
      return;
    }

    const list = filteredMessages(snap);
    const sig = `${list.map((m) => `${m.id}:${m.isOpenAsk}:${m.isRevoked}:${(m.receipts || []).length}:${(m.taken || m.takenBy || []).length}`).join(",")}|${state.fullBodies}|RF:${state.richFormat}`;
    $("feed-count").textContent = `Showing ${list.length} of ${snap.totalMessages} messages`;
    if (!force && sig === state.lastFeedSig) return;
    state.lastFeedSig = sig;

    const wasAtBottom = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 60;

    if (!list.length) {
      const emptyLabel = snap.activeProject && !snap.conversationAllProjects && !snap.totalMessages
        ? `No messages in ${esc(snap.activeProject.name)} yet.` : "No messages match the current filter.";
      feed.innerHTML = `<div class="empty-state" style="padding:24px">${emptyLabel}</div>`;
      updateFeedJumpButton();
      return;
    }

    feed.innerHTML = list.map((m) => renderMessageCardHtml(m, { isReply: false, canThreadReply: false })).join("");

    wireFeedCardHandlers(feed);

    if (wasAtBottom || !feed.scrollTop) {
      feed.scrollTop = feed.scrollHeight;
    }
    updateFeedJumpButton();
    observeVisibleFeedCards();
  }

  function wireFeedCardHandlers(feed) {
    feed.querySelectorAll(".msg-card").forEach((card) => {
      card.addEventListener("click", (ev) => {
        if (ev.target.closest("button, a, input, select, label, form")) return;
        openDetail(`msg:${card.dataset.msgId}`);
      });
    });

    feed.querySelectorAll("button[data-thread-id]").forEach((btn) => {
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        openDetail(`msg:${btn.dataset.threadId}`);
      });
    });

    feed.querySelectorAll("[data-reply-agent]").forEach((btn) => {
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const inp = $("cmd-input");
        inp.value = `@${btn.dataset.replyAgent} `;
        updateComposerMode();
        inp.focus();
      });
    });

    feed.querySelectorAll("[data-close-id]").forEach((btn) => {
      btn.addEventListener("click", async (ev) => {
        ev.stopPropagation();
        const res = await api().run_command(`/close ${btn.dataset.closeId}`);
        showToast(res.output, !res.ok);
        refresh(true);
      });
    });

    wireRichTextActions(feed);
  }

  function wireThreadHandlers(feed) {
    feed.querySelectorAll("[data-toggle-thread]").forEach((btn) => {
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const tid = btn.dataset.toggleThread;
        const isNowOpen = btn.getAttribute("aria-expanded") === "true";
        if (isNowOpen) {
          state.expandedThreads.delete(tid);
          state.collapsedThreads.add(tid);
          if (state.activeThreadReplyId === tid) state.activeThreadReplyId = "";
        } else {
          state.collapsedThreads.delete(tid);
          state.expandedThreads.add(tid);
        }
        if (state.snap) renderFeed(state.snap, true);
      });
    });

    feed.querySelectorAll("[data-thread-reply]").forEach((btn) => {
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        openThreadReply(btn.dataset.threadReply, btn.dataset.replyLetter || "");
      });
    });

    feed.querySelectorAll(".thread-reply-box").forEach((box) => {
      const rootId = box.dataset.replyBoxFor;
      const agentSel = box.querySelector(".thread-reply-agent");
      const kindSel = box.querySelector(".thread-reply-kind");
      const inputEl = box.querySelector(".thread-reply-input");
      const cancelBtn = box.querySelector(".thread-reply-cancel");
      const form = box.querySelector(".thread-reply-form");

      const syncDraft = () => {
        const checked = Array.from(box.querySelectorAll(".thread-close-chk"))
          .filter((c) => c.checked)
          .map((c) => c.value);
        state.threadReplyDraft = {
          rootId,
          letter: agentSel ? agentSel.value : "S",
          kind: kindSel ? kindSel.value : "fyi",
          text: inputEl ? inputEl.value : "",
          closeIds: checked,
        };
      };

      if (agentSel) agentSel.addEventListener("change", syncDraft);
      if (kindSel) kindSel.addEventListener("change", syncDraft);
      if (inputEl) {
        if (window.LatchComposer) window.LatchComposer.attach(inputEl, formatMessageBody, wireRichTextActions);
        inputEl.addEventListener("input", () => { syncDraft(); autoSizeTextarea(inputEl, 200); });
        inputEl.addEventListener("keydown", e => {
          if (window.LatchComposer && window.LatchComposer.shouldSend(e, state.composerEnter)) {
            e.preventDefault(); form.requestSubmit();
          }
        });
      }
      box.querySelectorAll(".thread-close-chk").forEach((c) => c.addEventListener("change", syncDraft));

      if (cancelBtn) {
        cancelBtn.addEventListener("click", () => {
          state.activeThreadReplyId = "";
          state.threadReplyDraft = { rootId: "", letter: "S", kind: "fyi", text: "", closeIds: [] };
          if (state.snap) renderFeed(state.snap, true);
        });
      }

      if (form) {
        form.addEventListener("submit", async (ev) => {
          ev.preventDefault();
          syncDraft();
          const d = state.threadReplyDraft;
          const text = (d.text || "").trim();
          if (!text) {
            showToast("Please enter a reply message.", true);
            return;
          }
          const bridge = api();
          if (!bridge || typeof bridge.reply_in_thread !== "function") {
            showToast("Thread reply API is unavailable.", true);
            return;
          }
          const res = await bridge.reply_in_thread(rootId, d.letter, d.kind, text, d.closeIds);
          showToast((res && res.output) || (res && res.ok ? "Reply sent in conversation." : "Failed to send reply."), !(res && res.ok));
          if (res && res.ok) {
            state.activeThreadReplyId = "";
            state.threadReplyDraft = { rootId: "", letter: "S", kind: "fyi", text: "", closeIds: [] };
            state.expandedThreads.add(rootId);
            state.collapsedThreads.delete(rootId);
            refresh(true);
          }
        });
      }
    });
  }

  function getFilteredRunLines(snap) {
    const raw = (snap && snap.runs && snap.runs[state.activeRunAgent]) || [];
    const offset = Number(state.runClearedCounts[state.activeRunAgent]) || 0;
    const base = offset > 0 && offset <= raw.length ? raw.slice(offset) : raw;
    const q = (state.runFilterText || "").trim().toLowerCase();
    const kind = state.runFilterKind || "all";
    const filtered = base.filter((l) => {
      if (kind === "tool" && l.kind !== "tool" && l.kind !== "result") return false;
      if (kind === "text" && l.kind !== "text") return false;
      if (kind === "status" && l.kind !== "banner" && l.kind !== "finished") return false;
      if (q && !String(l.text || "").toLowerCase().includes(q)) return false;
      return true;
    });
    return { raw, base, filtered };
  }

  function updateRunJumpButton() {
    const log = $("run-log");
    const btn = $("btn-run-bottom");
    if (!log || !btn) return;
    const dist = (log.scrollHeight || 0) - (log.scrollTop || 0) - (log.clientHeight || 0);
    btn.hidden = state.runFollow || !(dist > 70);
  }

  function renderRuns(snap, force = false) {
    if (!snap) return;
    document.querySelectorAll(".run-pill").forEach((btn) => {
      const x = btn.dataset.run;
      const ag = snap.agents.find((a) => a.letter === x);
      const st = AGENT_STYLE[x] || { icon: "", color: "#94A3B8", name: x };
      const runningDot = ag && ag.running ? " ●" : "";
      btn.classList.toggle("active", x === state.activeRunAgent);
      btn.innerHTML = `<span style="color:${esc(identityColor(x, (ag && ag.color) || st.color))}">${esc((ag && ag.icon) || st.icon)}</span> ${esc((ag && ag.name) || st.name)}${runningDot}`;
    });

    const log = $("run-log");
    const statsEl = $("run-stats");
    const followBtn = $("btn-run-follow");
    if (followBtn) {
      followBtn.classList.toggle("active", state.runFollow);
      followBtn.setAttribute("aria-pressed", state.runFollow ? "true" : "false");
    }

    const { raw, base, filtered } = getFilteredRunLines(snap);
    const activeAg = (snap.agents || []).find((a) => a.letter === state.activeRunAgent);
    const toolCount = base.filter((l) => l.kind === "tool").length;

    if (statsEl) {
      const isFiltered = Boolean((state.runFilterText || "").trim() || (state.runFilterKind && state.runFilterKind !== "all"));
      const parts = [];
      if (!base.length) {
        parts.push(raw.length ? "View cleared — waiting for new output" : "No headless run output yet");
      } else if (isFiltered) {
        parts.push(`Showing ${filtered.length} of ${base.length} lines`);
      } else {
        parts.push(`${base.length} line${base.length === 1 ? "" : "s"}`);
      }
      if (toolCount) parts.push(`${toolCount} tool call${toolCount === 1 ? "" : "s"}`);
      if (activeAg && activeAg.running) parts.push("● Live");
      statsEl.textContent = parts.join(" · ");
      statsEl.classList.toggle("is-live", Boolean(activeAg && activeAg.running));
    }

    const lastText = filtered.length ? filtered[filtered.length - 1].text : "";
    const sig = `${state.activeRunAgent}|${raw.length}|${base.length}|${filtered.length}|${state.runFilterKind}|${state.runFilterText}|${lastText}`;
    if (!force && sig === state.lastRunLogSig) return;
    state.lastRunLogSig = sig;

    if (!filtered.length) {
      log.innerHTML = base.length
        ? `<div class="empty-state">No run lines match the current filter.</div>`
        : `<div class="empty-state">No headless run log for this agent yet.</div>`;
      updateRunJumpButton();
      return;
    }

    const kindBadges = { banner: "RUN", tool: "TOOL", result: "OUT", finished: "DONE" };
    log.innerHTML = filtered.map((l) => {
      const tag = kindBadges[l.kind] ? `<span class="run-tag run-tag-${esc(l.kind)}">${kindBadges[l.kind]}</span>` : "";
      return `<div class="run-line ${esc(l.kind)}">${tag}<span class="run-line-body">${esc(formatRunLineEastern(l.text))}</span></div>`;
    }).join("");
    if (state.runFollow) {
      log.scrollTop = log.scrollHeight;
    }
    updateRunJumpButton();
  }

  function renderSideLists(snap) {
    $("tab-asks-count").textContent = String(snap.openAsks.length);
    const asksEl = $("asks-list");
    if (!snap.openAsks.length) {
      asksEl.innerHTML = `<div class="empty-state">No open inter-agent asks.</div>`;
    } else {
      asksEl.innerHTML = snap.openAsks.map((a) => {
        const aColor = identityColor(a.letter || a.frm, a.color);
        return `
        <div class="list-row" data-key="${esc(a.key)}">
          <div style="display:flex;justify-content:space-between;margin-bottom:3px">
            <span style="color:${aColor};font-weight:600">${a.icon} ${esc(a.id)} ${esc(a.frm)} → ${esc(a.waiting.join(", "))}</span>
            <span style="color:var(--text-muted);font-family:var(--font-mono);font-size:11px">${esc(formatEastern(a.whenIso || a.when))}</span>
          </div>
          <div style="color:var(--text-body);font-size:12.5px">${esc(a.text)}</div>
        </div>
      `;
      }).join("");
      asksEl.querySelectorAll(".list-row").forEach((el) => {
        el.addEventListener("click", () => openDetail(el.dataset.key));
      });
    }

    const listsEl = $("lists-list");
    const items = [];
    for (const c of snap.checklists) {
      const members = c.members.map((m) =>
        `<span style="color:${m.done ? "var(--ok-mint)" : "var(--text-body)"}">${esc(m.name)} ${m.done ? "✓" : "…"}</span>`
      ).join(" · ");
      items.push(`
        <div class="list-row" data-key="${esc(c.key)}">
          <div style="font-weight:700;color:var(--text-primary);margin-bottom:3px">Checklist: ${esc(c.slug)}</div>
          <div style="font-size:12px">${members}</div>
        </div>
      `);
    }
    for (const cl of snap.claims) {
      items.push(`
        <div class="list-row static">
          <div style="font-weight:700;color:var(--focus-blue);font-size:12px">Claim: ${esc(cl.slug)} <span style="color:var(--text-muted);font-weight:500">(${esc(cl.owner)}${cl.repo ? " · " + esc(cl.repo) : ""})</span></div>
          <div style="font-family:var(--font-mono);font-size:11px;color:var(--text-body);margin-top:2px">${esc(cl.paths.join(", "))}</div>
        </div>
      `);
    }
    listsEl.innerHTML = items.length ? items.join("") : `<div class="empty-state">No open checklists or active claims.</div>`;
    listsEl.querySelectorAll(".list-row[data-key]").forEach((el) => {
      el.addEventListener("click", () => openDetail(el.dataset.key));
    });

    const tasksEl = $("tasks-list");
    tasksEl.innerHTML = snap.tasks.map((t) => `
      <div class="list-row" data-task-n="${t.n}">
        <div class="task-row">
          <span class="task-num">${String(t.n).padStart(2, "0")}</span>
          <span class="task-name">${esc(t.name)}</span>
          <span style="margin-left:auto;font-family:var(--font-mono);font-size:10.5px;color:var(--text-muted)">${esc(t.usage)}</span>
        </div>
        <div class="task-help">${esc(t.help)}</div>
      </div>
    `).join("");
    tasksEl.querySelectorAll("[data-task-n]").forEach((el) => {
      el.addEventListener("click", () => {
        const inp = $("cmd-input");
        inp.value = `/t ${el.dataset.taskN} `;
        inp.focus();
      });
    });
  }

  function syncSideTabs() {
    if (state.activeSideTab === "runs") {
      switchWorkTab("runs");
      state.activeSideTab = "asks";
    }
    const valid = new Set(["asks", "lists", "tasks"]);
    if (!valid.has(state.activeSideTab)) state.activeSideTab = "asks";
    const tabs = $("side-tabs");
    if (tabs) {
      tabs.querySelectorAll(".seg-tab").forEach((b) => {
        b.classList.toggle("active", b.dataset.tab === state.activeSideTab);
      });
    }
    ["asks", "lists", "tasks"].forEach((t) => {
      const el = $(`tab-${t}`);
      if (el) el.hidden = t !== state.activeSideTab;
    });
  }

  async function runDoctorCommand() {
    if (!api() || !api().run_command) return;
    const res = await api().run_command("/doctor");
    showToast(res.output, !res.ok);
    setTimeout(() => refresh(), 1500);
  }

  async function runSyncCommand() {
    if (!api() || !api().run_command) return;
    const res = await api().run_command("/sync");
    showToast(res.output, !res.ok);
  }

  function isNarrowInspectorViewport() {
    return Boolean(
      typeof window.matchMedia === "function" &&
      window.matchMedia("(max-width: 1280px)").matches
    );
  }

  function toggleInspectorDrawer(explicit = null) {
    state.inspectorOpen = explicit == null ? !state.inspectorOpen : Boolean(explicit);
    const ws = $("workspace");
    if (ws) ws.classList.toggle("is-inspector-open", state.inspectorOpen);
    const btn = $("btn-inspector-toggle");
    if (btn) {
      btn.classList.toggle("active", state.inspectorOpen);
      btn.setAttribute("aria-pressed", state.inspectorOpen ? "true" : "false");
      btn.setAttribute("aria-expanded", state.inspectorOpen ? "true" : "false");
    }
  }

  // ---- Modals ----
  async function openDetail(key) {
    const activeProjectId = state.snap?.activeProject?.id;
    const d = await api().get_detail(key);
    if (activeProjectId !== state.snap?.activeProject?.id) return;
    $("detail-title").textContent = d.title || key;
    $("detail-sub").textContent = d.subtitle || "";

    let history = Array.isArray(d.history) ? d.history.slice() : [];
    let softIds = new Set();
    if (String(key || "").startsWith("msg:") && state.snap) {
      const inThreadProject = (m) => d.project === undefined || (m.project || "") === d.project;
      const msgId = String(key).slice(4);
      const workItem = (state.snap.workItems || []).find((w) =>
        w && (w.id === msgId || (Array.isArray(w.messageIds) && w.messageIds.includes(msgId)))
      );
      if (workItem) {
        const byId = new Map();
        for (const m of history) {
          if (m && m.id) {
            byId.set(m.id, m);
            state.workMessageCache.set(m.id, m);
          }
        }
        for (const m of collectWorkItemMessages(workItem, state.snap)) {
          if (m && m.id && inThreadProject(m) && !byId.has(m.id)) byId.set(m.id, m);
        }
        const expected = Array.isArray(workItem.messageIds) ? workItem.messageIds : [];
        const missing = expected.filter((id) => id && !byId.has(id)).slice(0, 8);
        if (missing.length && api() && typeof api().get_detail === "function") {
          await Promise.all(missing.map((id) =>
            Promise.resolve(api().get_detail(`msg:${id}`))
              .then((extra) => {
                if (extra && Array.isArray(extra.history)) {
                  for (const m of extra.history) {
                    if (m && m.id) {
                      state.workMessageCache.set(m.id, m);
                      if (inThreadProject(m) && !byId.has(m.id)) byId.set(m.id, m);
                    }
                  }
                }
              })
              .catch(() => {})
          ));
          if (activeProjectId !== state.snap?.activeProject?.id) return;
        }
        const merged = [];
        const seen = new Set();
        for (const id of expected) {
          if (byId.has(id) && !seen.has(id)) {
            merged.push(byId.get(id));
            seen.add(id);
          }
        }
        const rest = Array.from(byId.values())
          .filter((m) => m && m.id && !seen.has(m.id))
          .sort((a, b) => String(a.when || "").localeCompare(String(b.when || "")));
        history = merged.concat(rest);
        softIds = softLinkedMessageIds(workItem, history);
      }
    }

    const histEl = $("detail-history");
    if (history.length) {
      const knownIds = knownMessageIdSet();
      histEl.innerHTML = history.map((m) => {
        const mColor = identityColor(m.letter || m.frm, m.color);
        const soft = softIds.has(m.id);
        return `
        <div class="msg-card${soft ? " is-soft-linked" : ""}" style="--card-accent:${mColor};cursor:default"${soft ? ' data-soft-linked="1"' : ""}>
          <div class="msg-head">
            <button type="button" class="msg-id msg-id-btn" data-copy-raw="${esc(m.id)}" data-copy-label="Copied ${esc(m.id)}" title="Click to copy ID ${esc(m.id)}">${esc(m.id)}</button>
            <span class="msg-sender" style="color:${mColor}">${m.icon} ${esc(m.frm)}</span>
            <span class="msg-arrow">→</span>
            <span class="msg-to">${esc(m.to.join(", "))}</span>
            <div class="msg-head-right">${soft ? `<span class="insp-tl-soft" title="Soft-linked follow-up (cited message ID without --re)">follow-up</span>` : ""}${kindPillHtml(m)}<span class="msg-time">${esc(formatEastern(m.when || m.dateShort, { date: true }))}</span></div>
          </div>
          <div class="msg-subject">${state.richFormat ? formatInlineDevText(m.subject, knownIds) : esc(m.subject)}</div>
          ${renderDevMetaBar(m)}
          ${m.body ? `<div class="msg-body ${state.richFormat ? "is-rich" : ""}">${formatMessageBody(m.body)}</div>` : ""}
          ${renderReceiptDetail(m)}
        </div>
      `;
      }).join("");
      wireRichTextActions(histEl);
    } else if (d.rawText) {
      histEl.innerHTML = `<div class="reply-quote">${esc(d.rawText)}</div>`;
    } else {
      histEl.innerHTML = `<div class="empty-state">No message history for this item.</div>`;
    }

    $("detail-need").innerHTML = `<strong>Who must act:</strong> ${esc(d.who)}<br><span style="color:var(--text-body)">${esc(d.why)}</span>`;

    const dlog = $("detail-dlog");
    if (d.dispatchLog && d.dispatchLog.length) {
      dlog.hidden = false;
      dlog.textContent = "Dispatcher log\n" + d.dispatchLog.join("\n");
    } else {
      dlog.hidden = true;
    }

    const btns = $("detail-buttons");
    btns.innerHTML = (d.buttons || []).map((b, i) =>
      `<button class="btn ${i === 0 ? "btn-primary" : "btn-ghost"}" data-fill-cmd="${esc(b.cmd)}">${esc(b.label)}</button>`
    ).join("") + `<button class="btn btn-ghost" data-close="detail-modal">Close (Esc)</button>`;

    btns.querySelectorAll("[data-fill-cmd]").forEach((b) => {
      b.addEventListener("click", () => {
        $("detail-modal").hidden = true;
        const inp = $("cmd-input");
        inp.value = b.dataset.fillCmd;
        inp.focus();
      });
    });
    btns.querySelectorAll("[data-close]").forEach((b) => {
      b.addEventListener("click", () => { $("detail-modal").hidden = true; });
    });

    $("detail-modal").hidden = false;
  }

  function openReplyPicker(info) {
    state.pendingReply = info;
    $("reply-title").innerHTML = `Reply to <span style="color:${info.color}">${info.icon} ${esc(info.agentName)}</span> (${info.kind.toUpperCase()})`;
    $("reply-quote").textContent = info.text;
    // C4: never pre-tick any ask; the owner explicitly checks which asks this reply closes.
    $("reply-asks-list").innerHTML = info.asks.map((a) => `
      <label class="reply-ask-row">
        <input type="checkbox" value="${esc(a.id)}" />
        <div>
          <div><strong style="font-family:var(--font-mono);color:var(--warn-gold)">${esc(a.id)}</strong> <span style="color:var(--text-muted);font-size:11px">${esc(formatEastern(a.whenIso || a.when))}</span></div>
          <div style="color:var(--text-primary);margin-top:2px">${esc(a.subject)}</div>
        </div>
      </label>
    `).join("");
    $("reply-modal").hidden = false;
  }

  async function openApproveModal(defaultAgent = "", defaultAction = "", defaultTarget = "") {
    if (!api() || typeof api().approval_context !== "function") {
      showToast("Approval dialog is unavailable in preview mode.", false);
      return;
    }
    const ctx = await api().approval_context(defaultAgent || null);
    state.approveCtx = ctx;
    $("ap-agent").innerHTML = `<option value="">Pick one agent…</option>` +
      ctx.agents.map((a) => `<option value="${a.letter}"${a.letter === ctx.defaultAgent ? " selected" : ""}>${a.icon} ${esc(a.name)}</option>`).join("");
    $("ap-action").innerHTML = `<option value="">Pick action…</option>` +
      ctx.actions.map((a) => `<option value="${esc(a)}"${a === defaultAction ? " selected" : ""}>${esc(a)}</option>`).join("");
    $("ap-expiry").innerHTML = ctx.expiry.map((e) => `<option value="${e.hours}"${e.hours === 24 ? " selected" : ""}>${esc(e.label)}</option>`).join("");
    $("ap-target").value = defaultTarget || "";
    $("ap-error").hidden = true;
    updateApprovePreview();
    $("approve-modal").hidden = false;
    ($("ap-agent").value ? ($("ap-action").value ? $("ap-target") : $("ap-action")) : $("ap-agent")).focus();
  }

  function updateApprovePreview() {
    const letter = $("ap-agent").value;
    const action = $("ap-action").value || "<action>";
    const target = $("ap-target").value.trim() || "<target>";
    const hours = $("ap-expiry").value || "24";
    const agentObj = state.approveCtx && state.approveCtx.agents.find((a) => a.letter === letter);
    const who = agentObj ? `@${agentObj.name.toLowerCase()}` : "@<agent>";
    $("ap-preview").textContent = `/approve ${who} ${action} ${target}   (expires in ${hours}h, single-use)`;

    const match = state.approveCtx && letter ? state.approveCtx.matchingAsk[letter] : null;
    const note = $("ap-answers-note");
    if (match) {
      note.hidden = false;
      note.textContent = `Also answers and closes ${match.id}: ${match.subject}`;
    } else {
      note.hidden = false;
      note.textContent = "For other questions, use Reply in the conversation. This form only authorizes install, merge, or push.";
    }
  }

  // ---- Agents & Permissions (the Agents section of Settings; A97 / R80) ----
  async function loadAgentPerms() {
    state.pendingFullPerm = null;
    $("ag-perm-confirm").hidden = true;
    let data = window.__STATIC_PERMS__ || null;
    if (!data) {
      if (!api() || !api().get_agent_permissions) {
        showToast("Agents permissions API unavailable.", true);
        return;
      }
      data = await api().get_agent_permissions();
    }
    if (!data || !data.ok) {
      showToast((data && data.output) || "Could not load agent permissions.", true);
      return;
    }
    renderAgentsPerms(data);
    return true;
  }

  function renderAgentsPerms(data) {
    const readonly = Boolean(data.readonly);
    $("ag-perm-readonly").hidden = !readonly;
    const list = $("ag-perm-list");
    const agents = Array.isArray(data.agents) ? data.agents : [];
    if (!agents.length) {
      list.innerHTML = `<div class="empty-state">No agents configured in agents.json yet. Run LatchCrew Setup to add agents.</div>`;
      return;
    }

    list.innerHTML = agents.map((ag) => {
      const st = AGENT_STYLE[ag.letter] || { icon: "•", color: "#7C5CFF" };
      const opts = Array.isArray(ag.options) ? ag.options : [];
      const lvlClass = ag.level === "full" ? "level-full" : (ag.level === "edit" ? "level-edit" : (ag.level === "read" ? "level-read" : ""));
      const disAttr = readonly ? "disabled" : "";
      const optionsHtml = opts.length
        ? `<div class="perm-options-grid">
            ${opts.map((opt) => {
              const active = ag.level === opt.level;
              const optClass = opt.level === "full" ? " opt-full" : "";
              return `
                <button type="button" class="perm-opt-btn${active ? " active" : ""}${optClass}"
                  data-perm-agent="${esc(ag.letter)}" data-perm-level="${esc(opt.level)}"
                  ${disAttr} aria-pressed="${active ? "true" : "false"}">
                  <span class="perm-opt-label">
                    <span>${esc(opt.label)}</span>
                    ${active ? "<span>✓</span>" : ""}
                  </span>
                  <span class="perm-opt-note">${esc(opt.note)}</span>
                </button>
              `;
            }).join("")}
          </div>`
        : `<div class="perm-custom-note">Custom program — permissions must be set in its command by hand (read-only):</div>
           <div class="perm-cmd-box">${esc(ag.command || "(no command)")}</div>`;

      return `
        <article class="perm-agent-card${ag.enabled ? "" : " is-disabled"}" style="--agent-accent:${st.color}">
          <div class="perm-agent-head">
            <div class="perm-agent-id">
              <span style="color:${st.color};font-size:15px">${st.icon}</span>
              <span class="perm-agent-name">${esc(ag.name)} <span style="color:var(--text-muted);font-family:var(--font-mono);font-size:12px">(${esc(ag.letter)})</span></span>
              <span class="perm-level-pill ${lvlClass}">${esc(ag.levelLabel || ag.level)}</span>
            </div>
            <label class="perm-toggle">
              <input type="checkbox" class="perm-enable-chk" data-enable-agent="${esc(ag.letter)}" ${ag.enabled ? "checked" : ""} ${disAttr} />
              <span>${ag.enabled ? "Enabled" : "Removed / Disabled"}</span>
            </label>
          </div>
          ${optionsHtml}
          ${opts.length ? `<div class="perm-cmd-box">${esc(ag.command || "")}</div>` : ""}
        </article>
      `;
    }).join("");

    if (readonly) return;

    list.querySelectorAll(".perm-enable-chk").forEach((chk) => {
      chk.addEventListener("change", async () => {
        const letter = chk.dataset.enableAgent;
        const enabled = chk.checked;
        const res = await api().set_agent_enabled(letter, enabled);
        showToast((res && res.output) || (enabled ? "Agent enabled." : "Agent disabled."), !(res && res.ok));
        await reloadSettings();
        refresh(false);
      });
    });

    list.querySelectorAll(".perm-opt-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const letter = btn.dataset.permAgent;
        const level = btn.dataset.permLevel;
        const res = await api().set_agent_permission(letter, level, false);
        if (res && res.needsConfirm) {
          state.pendingFullPerm = { letter, level };
          $("ag-perm-confirm-text").textContent = res.output || "No permission prompts and no sandbox: it can run any command on this computer.";
          $("ag-perm-confirm").hidden = false;
          $("ag-perm-confirm").scrollIntoView({ behavior: "smooth", block: "nearest" });
          return;
        }
        state.pendingFullPerm = null;
        $("ag-perm-confirm").hidden = true;
        showToast((res && res.output) || "Permission updated.", !(res && res.ok));
        await loadAgentPerms();
        refresh(false);
      });
    });
  }

  // ---- Settings (one menu for what used to be spread over slash commands and config files) ----
  const SETTINGS_SECTIONS = ["general", "agents", "dispatcher", "names", "projects", "sync", "updates", "localmods", "about"];
  const SETTINGS_ALIASES = {
    appearance: "general", theme: "general", timing: "dispatcher", project: "projects", update: "updates",
    mods: "localmods", "local-mods": "localmods", privacy: "localmods", reapply: "localmods",
  };

  function showSettingsSection(name) {
    const want = String(name || "").toLowerCase();
    const sec = SETTINGS_SECTIONS.includes(want) ? want : (SETTINGS_ALIASES[want] || "general");
    state.settingsSection = sec;
    const modal = $("settings-modal");
    modal.querySelectorAll(".settings-nav-item").forEach((b) => {
      const on = b.dataset.section === sec;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
    });
    modal.querySelectorAll(".settings-pane").forEach((p) => { p.hidden = p.dataset.pane !== sec; });
    if (sec === "projects") renderSettingsProject();
    if (sec === "localmods") loadLocalMods();
  }

  async function openSettings(section = "") {
    showSettingsSection(section || state.settingsSection || "general");
    $("settings-modal").hidden = false;
    await reloadSettings();
  }

  async function reloadSettings() {
    let data = window.__STATIC_SETTINGS__ || null;
    if (!data && api() && api().get_settings) data = await api().get_settings();
    if (data && data.ok) {
      state.settings = data;
      renderSettings();
    } else {
      setSettingsStatus((data && data.output) || "Settings are unavailable in this preview.", true);
    }
    await loadAgentPerms();
  }

  function setSettingsStatus(text, isError = false) {
    const el = $("settings-status");
    el.textContent = text || "";
    el.classList.toggle("is-error", Boolean(isError));
  }

  function settingsField(kind, key, letter, label, value, def, min, max, unit, help, readonly) {
    const id = `set-${kind}-${letter || "x"}-${key}`;
    const isDefault = Number(value) === Number(def);
    return `
      <label class="settings-field" for="${esc(id)}">
        <span class="settings-label">${esc(label)}</span>
        <span class="settings-input-row">
          <input type="number" id="${esc(id)}" class="form-control settings-number" data-setting="${esc(kind)}"
            data-key="${esc(key)}" data-letter="${esc(letter || "")}" data-saved="${esc(value)}" value="${esc(value)}"
            min="${esc(min)}" max="${esc(max)}" step="any" ${readonly ? "disabled" : ""} />
          ${unit ? `<span class="settings-unit">${esc(unit)}</span>` : ""}
        </span>
        <span class="settings-help">${help ? esc(help) + " " : ""}${isDefault ? "Default." : `Default ${esc(def)}.`}</span>
      </label>`;
  }

  function renderSettings() {
    const d = state.settings;
    if (!d) return;
    const ro = Boolean(d.readonly);
    $("settings-readonly").hidden = !ro;
    $("btn-settings-agent-setup").disabled = ro;
    $("settings-modal-sub").textContent = d.busDir ? `Bus folder: ${d.busDir}` : "LatchCrew settings for this bus folder";
    const noAgents = !d.configured;

    $("settings-timing").innerHTML = noAgents
      ? `<div class="empty-state">No agents are set up yet. Use Run agent setup under Agents.</div>`
      : (d.timing || []).map((f) => settingsField("timing", f.key, "", f.label, f.value, f.default, f.min, f.max, f.unit, f.help, ro)).join("");

    $("settings-agent-limits").innerHTML = (d.agents || []).length
      ? d.agents.map((a) => `
          <div class="settings-agent-limits">
            <div class="settings-label">${esc(a.name)} <span class="settings-muted">(${esc(a.letter)})${a.enabled ? "" : " · removed"}</span></div>
            ${(a.limits || []).map((f) => settingsField("limit", f.key, a.letter, f.label, f.value, f.default, f.min, f.max, "", "", ro)).join("")}
          </div>`).join("")
      : `<div class="empty-state">No agents configured yet.</div>`;

    const locked = Boolean(d.namesLocked);
    $("settings-names-note").textContent = "Names and message letters apply to new posts. Earlier messages keep their IDs and replies.";
    const nameLabels = { R: "Your name", A: "Agent A", S: "Agent S", G: "Agent G", P: "Agent P (experimental)", X: "Agent X (experimental)" };
    // Experimental agents' names show once they are set up.
    $("settings-names").innerHTML = ["R", ...AGENT_LETTERS].filter((x) => STOCK_AGENTS.includes(x) || x === "R" || shownAgents.includes(x)).map((x) => {
      const v = (d.names || {})[x] || "";
      return `
        <label class="settings-field" for="set-name-${x}">
          <span class="settings-label">${esc(nameLabels[x])}</span>
          <input type="text" id="set-name-${x}" class="form-control" data-setting="name" data-key="${x}" data-letter="${x}"
            data-saved="${esc(v)}" value="${esc(v)}" maxlength="20" ${ro || locked ? "disabled" : ""} />
        </label>
        <label class="settings-field" for="set-prefix-${x}">
          <span class="settings-label">${esc(nameLabels[x])} message letter</span>
          <input type="text" id="set-prefix-${x}" class="form-control" data-setting="prefix" data-key="${x}"
            data-saved="${esc((d.prefixes || {})[x] || x)}" value="${esc((d.prefixes || {})[x] || x)}" maxlength="1" ${ro || locked ? "disabled" : ""} />
        </label>`;
    }).join("");

    const sync = d.sync || {};
    const lastSync = sync.lastRun ? formatEtDateTime(sync.lastRun) : "never from this console";
    $("settings-sync").innerHTML = `
      <div class="settings-kv"><span>Repos synced</span><span>${sync.script ? "agent checkouts and project folders; type /sync and say what else to include" : "sync.py missing: reinstall LatchCrew"}</span></div>
      <div class="settings-kv"><span>Last sync</span><span>${esc(lastSync)}</span></div>
      <p class="settings-help">Sync fetches every repo and fast-forwards clean checkouts that haven't diverged. It never merges, resets or touches uncommitted work, and posts a summary when done. Same as /sync; at most once a minute.</p>`;
    $("btn-settings-sync").disabled = ro || !sync.script;

    renderSettingsLive();
    $("settings-about").innerHTML = `
      <div class="settings-kv"><span>Version</span><span>${esc(formatVersion(d.version))}</span></div>
      <div class="settings-kv"><span>Bus folder</span><span class="settings-mono">${esc(d.busDir || "")}</span></div>
      <div class="settings-kv"><span>Configuration</span><span class="settings-mono">agents.json, names.json, projects.json</span></div>
      <p class="settings-help">Saving here keeps a backup of agents.json in state/config-backups.</p>`;
    $("btn-settings-open-bus").disabled = !d.busDir;

    $("settings-modal").querySelectorAll("[data-setting]").forEach((inp) => {
      inp.addEventListener("input", updateSettingsDirty);
      inp.addEventListener("change", updateSettingsDirty);
    });
    updateSettingsDirty();
  }

  function formatEtDateTime(raw) {
    const dt = parseUtcDate(raw);
    return dt ? ET_DATE_TIME.format(dt) : String(raw || "");
  }

  // Parts of Settings that follow the live snapshot (dispatcher, updates)
  function renderSettingsLive() {
    if (!state.settings || $("settings-modal").hidden) return;
    const snap = state.snap || {};
    const disp = snap.dispatcher || {};
    const ro = Boolean(state.settings.readonly);
    $("settings-disp-state").textContent = !disp.running
      ? "Stopped. Start it to have agents pick up work."
      : (disp.paused ? "Paused: no agent is started until you resume." : "Running: wakes agents for new asks, handoffs and approvals.");
    const dbtn = $("btn-settings-disp");
    dbtn.textContent = !disp.running ? "Start" : (disp.paused ? "Resume" : "Pause");
    dbtn.disabled = ro;

    const u = normalizeUpdater(snap);
    const status = u.phase === "available" ? `Update available: ${formatVersion(u.latestVersion)}`
      : (u.phase === "up_to_date" ? "Up to date" : (u.phase === "error" ? `Last check failed: ${u.error}` : (u.phase || "Not checked")));
    $("settings-updates").innerHTML = `
      <div class="settings-kv"><span>Installed</span><span>${esc(formatVersion(u.currentVersion || state.settings.version))}</span></div>
      <div class="settings-kv"><span>Latest release</span><span>${esc(u.latestVersion ? formatVersion(u.latestVersion) : "—")}</span></div>
      <div class="settings-kv"><span>Status</span><span>${esc(status)}</span></div>
      <div class="settings-kv"><span>Last checked</span><span>${esc(u.checkedAt ? formatEtDateTime(u.checkedAt) : "Never")}</span></div>
      <p class="settings-help">LatchCrew checks GitHub Releases each time it opens. Nothing installs until you confirm it in Updates.</p>`;
    $("btn-settings-update-check").disabled = ro || ["checking", "downloading", "installing"].includes(u.phase);
  }

  async function renderSettingsProject() {
    const box = $("settings-project");
    if (!api() || !api().list_projects) {
      box.innerHTML = `<p class="settings-help">Projects are unavailable in this preview.</p>`;
      return;
    }
    const res = await api().list_projects();
    if (!res || !res.ok) {
      box.innerHTML = `<p class="settings-help">${esc((res && res.output) || "Could not read the project list.")}</p>`;
      return;
    }
    const list = res.projects || [];
    const p = list.find((x) => x.id === res.active);
    box.innerHTML = p ? `
      <div class="settings-kv"><span>Active project</span><span>${esc(p.name)}</span></div>
      <div class="settings-kv"><span>Folder</span><span class="settings-mono">${esc(p.path)}</span></div>
      <div class="settings-kv"><span>Agents work in</span><span>${p.layout === "shared" ? "One shared folder" : "Their own worktree each"}</span></div>
      <div class="settings-kv"><span>Allowed branches</span><span class="settings-mono">${esc((p.allowedBranches || []).join(", ") || "none set")}</span></div>
      <div class="settings-kv"><span>Recent projects</span><span>${list.length}</span></div>
      <p class="settings-help">Switch projects, change the layout or the allowed branches in Projects.</p>`
      : `<p class="settings-help">No project is active. Open Projects to choose the repository the agents work in.</p>`;
  }

  function collectSettingsChanges() {
    const changes = { timing: {}, agents: {}, names: {}, prefixes: {} };
    let count = 0;
    let bad = "";
    $("settings-modal").querySelectorAll("[data-setting]").forEach((inp) => {
      if (inp.disabled) return;
      const kind = inp.dataset.setting;
      const raw = String(inp.value ?? "").trim();
      if (raw === String(inp.dataset.saved ?? "")) return;
      if (kind === "name" || kind === "prefix") {
        if (kind === "prefix" && !/^[a-z]$/i.test(raw)) {
          bad = bad || "Enter one letter for each message prefix.";
          inp.classList.add("is-invalid");
          return;
        }
        (kind === "name" ? changes.names : changes.prefixes)[inp.dataset.key] = kind === "prefix" ? raw.toUpperCase() : raw;
        count += 1;
        return;
      }
      const n = Number(raw);
      const lo = Number(inp.getAttribute("min"));
      const hi = Number(inp.getAttribute("max"));
      if (raw === "" || !Number.isFinite(n) || n < lo || n > hi) {
        bad = bad || `Enter a number from ${lo} to ${hi}.`;
        inp.classList.add("is-invalid");
        return;
      }
      inp.classList.remove("is-invalid");
      if (n === Number(inp.dataset.saved)) return;
      if (kind === "timing") changes.timing[inp.dataset.key] = n;
      else (changes.agents[inp.dataset.letter] = changes.agents[inp.dataset.letter] || {})[inp.dataset.key] = n;
      count += 1;
    });
    return { changes, count, bad };
  }

  function updateSettingsDirty() {
    const { count, bad } = collectSettingsChanges();
    const ro = Boolean(state.settings && state.settings.readonly);
    $("btn-settings-save").disabled = ro || !count || Boolean(bad);
    $("btn-settings-revert").disabled = !count && !bad;
    setSettingsStatus(bad || (count ? `${count} unsaved change${count === 1 ? "" : "s"}` : ""), Boolean(bad));
    return count;
  }

  async function saveSettings() {
    const { changes, count, bad } = collectSettingsChanges();
    if (bad || !count || !api() || !api().save_settings) return;
    $("btn-settings-save").disabled = true;
    setSettingsStatus("Saving…");
    const res = await api().save_settings(changes, state.settings && state.settings.sha256);
    showToast((res && res.output) || "Settings saved.", !(res && res.ok));
    if (res && res.ok) {
      await reloadSettings();
      refresh(false);
    } else {
      setSettingsStatus((res && res.output) || "Not saved.", true);
      $("btn-settings-save").disabled = false;
    }
  }

  function closeSettings() {
    $("settings-modal").hidden = true;
  }

  // ---- Live-install guardrails, privacy verification, local mod snapshots, and Reapply flow (R147 + R150) ----
  function renderLocalModsBanner(snap) {
    const lm = (snap && snap.localMods) || {};
    const banner = $("local-mods-banner");
    if (banner) {
      const show = Boolean(lm.hasOverwritableChanges && lm.guardEnabled !== false && !lm.dismissed);
      banner.hidden = !show;
      if (show) {
        const n = Number(lm.overwritableCount || lm.changedCount || 0);
        $("lm-banner-text").textContent =
          `${n} local edit${n === 1 ? "" : "s"} in your live LatchCrew install — stays 100% on your PC (never visible to developers); updates may overwrite modified files.`;
      }
    }
    const updNote = $("upd-local-mods-note");
    if (updNote) {
      const showUpd = Boolean(lm.hasOverwritableChanges);
      updNote.hidden = !showUpd;
      if (showUpd) {
        const n = Number(lm.overwritableCount || 0);
        $("upd-local-mods-text").textContent =
          `${n} local live-install modification${n === 1 ? "" : "s"} detected. ${
            lm.autoSnapshotOnUpdate ? "LatchCrew will save a local pre-update snapshot before updating" : "Save a local snapshot first"
          }, then use Reapply Local Customizations after updating.`;
      }
    }
  }

  async function loadLocalMods() {
    if (!api() || !api().get_local_mods) {
      const sum = $("lm-privacy-summary");
      if (sum) sum.textContent = "Local Mods & Privacy inspection is unavailable in this preview.";
      return;
    }
    const res = await api().get_local_mods();
    if (!res || !res.ok) {
      showToast((res && res.output) || "Could not load Local Mods status.", true);
      return;
    }
    state.localMods = res;
    renderLocalMods();
  }

  function renderLocalModsPreviewTab() {
    const p = state.localModsPreview;
    const wrap = $("lm-preview-wrap");
    if (!wrap) return;
    if (!p || !p.ok) {
      wrap.hidden = true;
      return;
    }
    wrap.hidden = false;
    const tab = state.localModsPreviewTab || "brief";
    wrap.querySelectorAll(".lm-preview-tab").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.lmTab === tab);
    });
    const text = tab === "diff"
      ? (p.diff || "")
      : (tab === "settings" ? JSON.stringify(p.settings || {}, null, 2) : (p.brief || ""));
    $("lm-preview-text").textContent = text;
    const badge = $("lm-preview-privacy");
    const priv = p.privacy || {};
    badge.textContent = priv.ok ? "✓ Privacy Verified" : "⚠ Review Flagged Items";
    badge.className = "lm-badge " + (priv.ok ? "is-ok" : "is-warn");
    $("btn-lm-copy-brief").disabled = !p.brief;
  }

  async function refreshReapplyPreview() {
    const snapSel = $("lm-reapply-snapshot");
    const agentSel = $("lm-reapply-agent");
    const preview = $("lm-reapply-preview");
    const btn = $("btn-lm-reapply-start");
    if (!snapSel || !agentSel || !preview || !btn) return;
    const ro = Boolean(state.localMods && state.localMods.readonly);
    const sid = snapSel.value;
    const letter = agentSel.value;
    if (!sid || !letter || !api() || !api().preview_reapply_flow) {
      preview.hidden = true;
      btn.disabled = true;
      return;
    }
    const res = await api().preview_reapply_flow(letter, sid);
    if (!res || !res.ok) {
      preview.textContent = (res && res.output) || "Preview unavailable.";
      preview.hidden = false;
      btn.disabled = true;
      return;
    }
    const files = (res.attachments || []).map((p) => p.split(/[\\/]/).pop()).join(", ");
    preview.textContent = `${res.subject}\n\n${res.body}\n\nAttachments: ${files || "none"}`;
    preview.hidden = false;
    btn.disabled = ro;
  }

  function renderLocalMods() {
    const d = state.localMods;
    if (!d) return;
    const ro = Boolean(d.readonly);
    const priv = d.privacy || {};
    const pBadge = $("lm-privacy-badge");
    pBadge.textContent = priv.ok ? "✓ Verified Local" : "⚠ Attention";
    pBadge.className = "lm-badge " + (priv.ok ? "is-ok" : "is-warn");
    $("lm-privacy-summary").textContent = priv.summary || "";
    $("lm-privacy-checks").innerHTML = (priv.checks || []).map((c) => `
      <li class="lm-check-item ${c.ok ? "is-ok" : "is-warn"}">
        <span class="lm-check-mark" aria-hidden="true">${c.ok ? "✓" : "⚠"}</span>
        <div>
          <div class="lm-check-label">${esc(c.label)}</div>
          <div class="lm-check-detail">${esc(c.detail)}</div>
        </div>
      </li>`).join("");

    const drift = d.drift || {};
    const dBadge = $("lm-drift-badge");
    if (drift.hasOverwritableChanges) {
      dBadge.textContent = `${drift.overwritableCount} Modified`;
      dBadge.className = "lm-badge is-warn";
    } else if (drift.hasChanges) {
      dBadge.textContent = `${drift.userEditableCount} Custom`;
      dBadge.className = "lm-badge is-ok";
    } else {
      dBadge.textContent = "✓ Official Match";
      dBadge.className = "lm-badge is-ok";
    }
    $("lm-drift-summary").innerHTML = `
      <div class="settings-kv"><span>Baseline version</span><span>${esc(formatVersion(drift.baselineVersion || d.version))}</span></div>
      <div class="settings-kv"><span>Persistent storage</span><span class="settings-mono">state/ui-prefs.json, state/local-mods/</span></div>
      <div class="settings-kv"><span>Live install status</span><span>${
        drift.hasOverwritableChanges
          ? `${esc(drift.overwritableCount)} shipped file(s) modified locally (updates may overwrite them)`
          : (drift.hasChanges ? `${esc(drift.userEditableCount)} user-editable customization(s) preserved on update` : "All shipped files match the official release.")
      }${drift.isDevCheckout ? " · Source git checkout detected for app UI" : ""}</span></div>`;

    const files = drift.files || [];
    $("lm-drift-list").innerHTML = files.length
      ? files.map((f) => `
          <div class="lm-drift-row">
            <span class="lm-scope-pill">${esc(f.scope)}</span>
            <span class="settings-mono lm-drift-path">${esc(f.path)}</span>
            <span class="lm-status-pill">${esc(f.status)}</span>
            <span class="lm-ow-pill ${f.overwrittenOnUpdate ? "is-warn" : "is-ok"}">${f.overwrittenOnUpdate ? "overwritten on update" : "kept on update"}</span>
          </div>`).join("")
      : "";

    const prefs = d.prefs || {};
    const guardEl = $("lm-guard-toggle");
    const autoEl = $("lm-auto-snap-toggle");
    guardEl.checked = prefs.guard_live_install !== false;
    guardEl.disabled = ro;
    autoEl.checked = prefs.auto_snapshot_on_update !== false;
    autoEl.disabled = ro;
    $("btn-lm-save-snap").disabled = ro;
    $("btn-lm-export-zip").disabled = ro;

    const noteEl = $("lm-brief-note");
    if (!noteEl.value && prefs.default_note) noteEl.value = prefs.default_note;

    const snaps = d.snapshots || [];
    const snapSel = $("lm-reapply-snapshot");
    const prevSnap = snapSel.value;
    snapSel.innerHTML = snaps.length
      ? snaps.map((s) => {
          const tag = s.trigger === "pre_update" ? " [pre-update]" : "";
          return `<option value="${esc(s.id)}">${esc(s.id)}${esc(tag)} · v${esc(s.version)} · ${esc(s.changedCount)} file(s)</option>`;
        }).join("")
      : `<option value="">No saved snapshots yet — save one above first</option>`;
    if (prevSnap && snaps.some((s) => s.id === prevSnap)) snapSel.value = prevSnap;
    snapSel.disabled = !snaps.length;

    const agents = d.agents || [];
    const agentSel = $("lm-reapply-agent");
    const prevAgent = agentSel.value;
    agentSel.innerHTML = agents.length
      ? agents.map((a) => `<option value="${esc(a.letter)}">${esc(a.icon || "")} ${esc(a.name)} (${esc(a.letter)})</option>`).join("")
      : `<option value="">No enabled agents configured</option>`;
    if (prevAgent && agents.some((a) => a.letter === prevAgent)) agentSel.value = prevAgent;
    agentSel.disabled = !agents.length;

    renderLocalModsPreviewTab();
    refreshReapplyPreview();
  }

  function wireLocalMods() {
    const bannerOpen = $("btn-lm-banner-open");
    if (bannerOpen) bannerOpen.addEventListener("click", () => openSettings("localmods"));
    const bannerDismiss = $("btn-lm-banner-dismiss");
    if (bannerDismiss) {
      bannerDismiss.addEventListener("click", async () => {
        const hash = state.snap && state.snap.localMods ? state.snap.localMods.driftHash : "";
        $("local-mods-banner").hidden = true;
        if (hash && api() && api().dismiss_local_mods_banner) {
          await api().dismiss_local_mods_banner(hash);
        }
      });
    }
    const updOpenLm = $("btn-upd-open-local-mods");
    if (updOpenLm) {
      updOpenLm.addEventListener("click", () => {
        $("update-modal").hidden = true;
        openSettings("localmods");
      });
    }
    const refreshBtn = $("btn-lm-refresh");
    if (refreshBtn) refreshBtn.addEventListener("click", () => loadLocalMods());

    const guardToggle = $("lm-guard-toggle");
    if (guardToggle) {
      guardToggle.addEventListener("change", async () => {
        if (!api() || !api().save_local_mods_prefs) return;
        const res = await api().save_local_mods_prefs({ guard_live_install: guardToggle.checked });
        showToast(res && res.ok ? (guardToggle.checked ? "Live-install guardrail enabled." : "Live-install guardrail disabled.") : ((res && res.output) || "Could not save."), !(res && res.ok));
        if (res && res.ok) refresh(false);
      });
    }
    const autoToggle = $("lm-auto-snap-toggle");
    if (autoToggle) {
      autoToggle.addEventListener("change", async () => {
        if (!api() || !api().save_local_mods_prefs) return;
        const res = await api().save_local_mods_prefs({ auto_snapshot_on_update: autoToggle.checked });
        showToast(res && res.ok ? (autoToggle.checked ? "Pre-update local snapshot enabled." : "Pre-update local snapshot disabled.") : ((res && res.output) || "Could not save."), !(res && res.ok));
      });
    }
    const openFolder = $("btn-lm-open-folder");
    if (openFolder) {
      openFolder.addEventListener("click", async () => {
        if (!api() || !api().open_local_mods_folder) return;
        const res = await api().open_local_mods_folder();
        showToast((res && res.output) || "", !(res && res.ok));
      });
    }
    const previewBtn = $("btn-lm-preview");
    if (previewBtn) {
      previewBtn.addEventListener("click", async () => {
        if (!api() || !api().preview_local_mods_snapshot) return;
        const res = await api().preview_local_mods_snapshot($("lm-brief-note").value || "");
        if (res && res.ok) {
          state.localModsPreview = res;
          state.localModsPreviewTab = "brief";
          renderLocalModsPreviewTab();
        } else {
          showToast((res && res.output) || "Could not preview snapshot.", true);
        }
      });
    }
    const previewTabs = $("lm-preview-tabs");
    if (previewTabs) {
      previewTabs.addEventListener("click", (e) => {
        const btn = e.target.closest("[data-lm-tab]");
        if (!btn) return;
        state.localModsPreviewTab = btn.dataset.lmTab;
        renderLocalModsPreviewTab();
      });
    }
    const saveSnapBtn = $("btn-lm-save-snap");
    if (saveSnapBtn) {
      saveSnapBtn.addEventListener("click", async () => {
        if (!api() || !api().save_local_mods_snapshot) return;
        const res = await api().save_local_mods_snapshot($("lm-brief-note").value || "");
        showToast((res && res.output) || "Saved local snapshot.", !(res && res.ok));
        if (res && res.ok) {
          await loadLocalMods();
          refresh(false);
        }
      });
    }
    const exportBtn = $("btn-lm-export-zip");
    if (exportBtn) {
      exportBtn.addEventListener("click", async () => {
        if (!api() || !api().export_local_mods_bundle) return;
        const res = await api().export_local_mods_bundle("", $("lm-brief-note").value || "");
        showToast((res && res.output) || "Exported local zip.", !(res && res.ok));
        if (res && res.ok) {
          await loadLocalMods();
          refresh(false);
        }
      });
    }
    const copyBriefBtn = $("btn-lm-copy-brief");
    if (copyBriefBtn) {
      copyBriefBtn.addEventListener("click", () => {
        if (state.localModsPreview && state.localModsPreview.brief) {
          copyText(state.localModsPreview.brief, "Copied local modifications brief Markdown");
        }
      });
    }
    const snapSel = $("lm-reapply-snapshot");
    if (snapSel) snapSel.addEventListener("change", () => refreshReapplyPreview());
    const agentSel = $("lm-reapply-agent");
    if (agentSel) agentSel.addEventListener("change", () => refreshReapplyPreview());
    const reapplyBtn = $("btn-lm-reapply-start");
    if (reapplyBtn) {
      reapplyBtn.addEventListener("click", async () => {
        if (!api() || !api().start_reapply_flow) return;
        const letter = $("lm-reapply-agent").value;
        const sid = $("lm-reapply-snapshot").value;
        if (!letter || !sid) return;
        reapplyBtn.disabled = true;
        const res = await api().start_reapply_flow(letter, sid);
        showToast((res && res.output) || "Started Reapply flow.", !(res && res.ok));
        reapplyBtn.disabled = false;
        if (res && res.ok) {
          closeSettings();
          refresh(true);
        }
      });
    }
  }

  function wireSettings() {
    wireLocalMods();
    const modal = $("settings-modal");
    modal.querySelectorAll(".settings-nav-item").forEach((b) => {
      b.addEventListener("click", () => showSettingsSection(b.dataset.section));
    });
    $("btn-settings").addEventListener("click", () => openSettings());
    $("btn-agents-manage").addEventListener("click", () => openSettings("agents"));
    $("btn-settings-save").addEventListener("click", () => saveSettings());
    $("btn-settings-revert").addEventListener("click", () => { renderSettings(); setSettingsStatus("Changes discarded."); });
    $("btn-settings-disp").addEventListener("click", async () => {
      $("btn-dispatcher").click();
      setTimeout(() => renderSettingsLive(), 900);
    });
    $("btn-settings-projects").addEventListener("click", () => {
      closeSettings();
      $("project-chip").click();
    });
    $("btn-settings-sync").addEventListener("click", async () => {
      const res = await api().run_command("/sync");
      showToast((res && res.output) || "Sync started.", !(res && res.ok));
      setTimeout(() => reloadSettings(), 1200);
    });
    $("btn-settings-update-check").addEventListener("click", async () => {
      const caps = getUpdaterApi();
      if (!caps.check) return;
      await caps.check();
      setTimeout(() => refresh(false), 600);
    });
    $("btn-settings-update-open").addEventListener("click", () => {
      closeSettings();
      openUpdateModal(false);
    });
    $("btn-settings-agent-setup").addEventListener("click", async () => {
      if (!api() || !api().open_agent_setup) return;
      const res = await api().open_agent_setup();
      showToast((res && res.output) || "", !(res && res.ok));
    });
    $("btn-settings-open-bus").addEventListener("click", async () => {
      if (!api() || !api().open_bus_folder) return;
      const res = await api().open_bus_folder();
      showToast((res && res.output) || "", !(res && res.ok));
    });
    $("btn-settings-diag-preview").addEventListener("click", async () => {
      if (!api() || !api().preview_diagnostics) return;
      const res = await api().preview_diagnostics();
      const box = $("settings-diag");
      box.textContent = (res && res.output) || "";
      box.hidden = false;
      $("btn-settings-diag-save").disabled = !(res && res.ok) || Boolean(state.settings && state.settings.readonly);
      if (!(res && res.ok)) showToast((res && res.output) || "Could not build diagnostics", true);
    });
    $("btn-settings-diag-save").addEventListener("click", async () => {
      if (!api() || !api().export_diagnostics) return;
      const res = await api().export_diagnostics();
      showToast((res && res.output) || "", !(res && res.ok));
    });
    $("btn-settings-whats-new").addEventListener("click", () => {
      closeSettings();
      openWhatsNew(false);
    });
    $("btn-settings-doctor").addEventListener("click", () => {
      closeSettings();
      runDoctorCommand();
    });
  }

  // ---- What's new (once after an update; Settings > About opens it any time) ----
  function renderWhatsNew(data) {
    const list = (data && data.entries) || [];
    $("whats-new-sub").textContent = data && data.version ? `You're on ${formatVersion(data.version)}` : "";
    $("whats-new-body").innerHTML = list.length
      ? list.map((e) => `
          <section class="whats-new-release">
            <h3 class="settings-pane-title">${esc(formatVersion(e.version))}</h3>
            <ul>${(e.items || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
          </section>`).join("")
      : `<div class="empty-state">No release notes in this build.</div>`;
  }

  async function openWhatsNew(onlyIfNew = false) {
    if (!api() || !api().get_whats_new) return;
    const data = await api().get_whats_new();
    if (!data || (onlyIfNew && !data.show)) return;
    renderWhatsNew(data);
    $("whats-new-modal").hidden = false;
    if (data.show && api().mark_whats_new_seen) await api().mark_whats_new_seen();
  }

  // ---- Refresh Loop ----
  async function refresh(forceFeed = false) {
    if (!api()) return;
    const seq = ++state.refreshSeq;
    try {
      const snap = await api().get_snapshot(100, state.allProjectsFor);
      if (seq < state.appliedRefreshSeq || !snap) return;
      state.appliedRefreshSeq = seq;
      const projectChanged = state.snap && (state.snap.activeProject?.id || "") !== (snap.activeProject?.id || "");
      if (projectChanged) {
        state.allProjectsFor = null;
        state.filterTopic = "";
        state.search = "";
        $("search-input").value = "";
        $("search-clear").hidden = true;
        $("detail-modal").hidden = true;
        $("message-feed").scrollTop = 0;
      }
      const msgFp = snapshotMessageFingerprint(snap);
      const messageArrived = Boolean(state.lastMessageFp && msgFp !== state.lastMessageFp);
      state.lastMessageFp = msgFp;
      if (messageArrived || forceFeed) {
        state.workDetailCache.clear();
        state.workDetailAttempted.clear();
      }
      // Keep track of newly running agents (select active run agent without hijacking Conversation)
      for (const a of (snap.agents || [])) {
        if (AGENT_LETTERS.includes(a.letter)) {
          if (a.running && !state.wasRunning[a.letter]) {
            state.activeRunAgent = a.letter;
          }
          state.wasRunning[a.letter] = a.running;
        }
      }
      state.snap = snap;
      syncPartiesFromSnapshot(snap);
      renderTopbar(snap);
      renderUpdater(snap);
      renderLocalModsBanner(snap);
      if (window.LatchSync) window.LatchSync.render(snap);
      renderSettingsLive();
      renderAgents(snap);
      renderNeeds(snap);
      const forceWork = Boolean(forceFeed || messageArrived || projectChanged);
      renderWorkList(snap, forceWork);
      renderWorkInspector(snap, forceWork);
      renderTopicSelect(snap);
      renderFeed(snap, forceFeed);
      renderRuns(snap);
      renderSideLists(snap);
      if (window.LatchFlow) window.LatchFlow.update(snap, forceFeed);
      if (window.LatchOverview) window.LatchOverview.update(snap, forceFeed);
    } catch (err) {
      console.error("refresh error:", err);
    }
  }

  // ---- Composer Mode Preview & Autocomplete ----
  const SLASH_COMMANDS = [
    { cmd: "/approve", insert: "/approve ", desc: "Issue a structured single-use approval (F2)" },
    { cmd: "/ask-all", insert: "/ask-all ", desc: "Ask an intentional group question that wakes all agents" },
    { cmd: "/close", insert: "/close ", desc: "Close an open ask by message ID" },
    { cmd: "/t", insert: "/t ", desc: "Run a numbered task from the Tasks menu" },
    { cmd: "/usage", insert: "/usage", desc: "Open Agent Usage & Limits and refresh live quota" },
    { cmd: "/settings", insert: "/settings", desc: "Open LatchCrew Settings (Ctrl+,)" },
    { cmd: "/agents", insert: "/agents", desc: "Open Agents & Permissions settings" },
    { cmd: "/doctor", insert: "/doctor", desc: "Run LatchCrew Doctor health checks" },
    { cmd: "/sync", insert: "/sync", desc: "Sync all repositories and align branches" },
    { cmd: "/update", insert: "/update", desc: "Check or install LatchCrew updates" },
    { cmd: "/filter", insert: "/filter ", desc: "Filter feed by agent, kind, topic, or clear" },
    { cmd: "/find", insert: "/find ", desc: "Search feed messages, IDs, or topics" },
    { cmd: "/thread", insert: "/thread ", desc: "Open full thread history by message ID" },
    { cmd: "/full", insert: "/full", desc: "Toggle full message bodies (Ctrl+F)" },
    { cmd: "/resume", insert: "/resume ", desc: "Clear a usage-limit pause for an agent" },
    { cmd: "/clear", insert: "/clear", desc: "Clear active feed filters and run log view" },
  ];

  function computeComposerMode(raw) {
    const s = String(raw || "").trim();
    if (!s) return { label: "ASK · All", cls: "is-ask", tip: "Posts a message to the crew" };
    if (/^\/approve\b/i.test(s)) return { label: "APPROVE", cls: "is-approve", tip: "Structured single-use approval" };
    if (/^\/ask-all\b/i.test(s)) return { label: "ASK · Group", cls: "is-ask", tip: "Intentional group question (wakes all active agents)" };
    if (/^\/t\b/i.test(s)) return { label: "TASK", cls: "is-task", tip: "Run a task from the Tasks menu" };
    if (s.startsWith("/")) {
      const cmd = s.split(/\s+/, 1)[0];
      return { label: `CMD ${cmd}`, cls: "is-cmd", tip: "Console slash command" };
    }
    if (/^!fyi\b/i.test(s)) {
      const m = /^!fyi\s+@([a-z0-9_-]+)/i.exec(s);
      return {
        label: m ? `FYI · @${m[1]}` : "FYI · All",
        cls: "is-fyi",
        tip: "Informational note (wakes nobody)",
      };
    }
    if (/^@all\b/i.test(s)) return { label: "ASK · @all", cls: "is-ask", tip: "Ask and wake every active agent" };
    const chain = /^@[a-z0-9_-]+(?:(?:\s+@|\s*,\s*@|[,:+]@?)[a-z0-9_-]+)*/i.exec(s);
    if (chain) {
      const known = new Set(["all", ...AGENT_LETTERS.map((l) => partyInfo(l).name.toLowerCase())]);
      const parts = chain[0].split(/[\s,:+@]+/).filter(Boolean).map((n) => n.toLowerCase());
      const names = [...new Set(parts.filter((n, i) => i === 0 || known.has(n)))];
      if (names.includes("all")) return { label: "ASK · @all", cls: "is-ask", tip: "Ask and wake every active agent" };
      if (names.length > 1) {
        const list = names.map((n) => `@${n}`).join(" ");
        return { label: `ASK · ${list}`, cls: "is-ask", tip: `Group question: each of ${list} answers` };
      }
      return { label: `ASK · @${names[0]}`, cls: "is-ask", tip: `Direct ask to @${names[0]}` };
    }
    return { label: "ASK · All", cls: "is-ask", tip: "Broadcast message to the crew" };
  }

  function autoSizeTextarea(el, maxPx = 132) {
    if (!el || !el.style) return;
    if (window.LatchComposer) window.LatchComposer.refresh(el);
    if (!String(el.value || "")) {
      el.style.height = "";
      return;
    }
    el.style.height = "auto";
    const sh = Number(el.scrollHeight) || 0;
    if (sh > 0) {
      el.style.height = `${Math.min(sh, maxPx)}px`;
    }
  }

  function updateComposerMode() {
    const pill = $("composer-mode-pill");
    const inp = $("cmd-input");
    if (!pill || !inp) return;
    autoSizeTextarea(inp, 240);
    const raw = inp.value;
    const mode = computeComposerMode(raw);
    pill.textContent = mode.label;
    pill.className = `composer-mode-pill ${mode.cls}`;
    pill.title = mode.tip;
    const recipient = $("composer-recipient");
    if (recipient) {
      const labels = AGENT_LETTERS.filter(l => !state.snap || (state.snap.agents || []).some(a => a.letter === l))
        .map(l => partyInfo(l).name);
      const names = labels.map(n => n.toLowerCase());
      const signature = labels.join("|");
      if (recipient.dataset.names !== signature) {
        recipient.innerHTML = `<option value="">Crew</option>` + labels.map(n => `<option value="${esc(n.toLowerCase())}">${esc(n)}</option>`).join("");
        recipient.dataset.names = signature;
      }
      const direct = /^(?:!fyi\s+)?@([a-z0-9_-]+)\s/i.exec(raw);
      recipient.value = direct && names.includes(direct[1].toLowerCase()) ? direct[1].toLowerCase() : "";
    }

    const warnEl = $("composer-broadcast-warn");
    if (warnEl) {
      const trimmed = String(raw || "").trim();
      const isBroadcastAsk = Boolean(trimmed)
        && !trimmed.startsWith("/")
        && !/^!fyi\b/i.test(trimmed)
        && (/^@all\b/i.test(trimmed) || !/^@[a-z0-9_-]+/i.test(trimmed));
      if (isBroadcastAsk) {
        warnEl.hidden = false;
        warnEl.innerHTML = renderBroadcastWarningHtml("ask", "main");
        warnEl.querySelectorAll("[data-main-pick-owner]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const name = partyInfo(btn.dataset.mainPickOwner).name.toLowerCase();
            const cleaned = inp.value.trim().replace(/^@all\s+/i, "");
            inp.value = `@${name} ${cleaned}`;
            updateComposerMode();
            inp.focus();
          });
        });
        const fyiBtn = warnEl.querySelector("[data-main-switch-fyi]");
        if (fyiBtn) {
          fyiBtn.addEventListener("click", () => {
            const cleaned = inp.value.trim().replace(/^@all\s+/i, "");
            inp.value = `!fyi @all ${cleaned}`;
            updateComposerMode();
            inp.focus();
          });
        }
        const askAllBtn = warnEl.querySelector("[data-main-use-askall]");
        if (askAllBtn) {
          askAllBtn.addEventListener("click", () => {
            const cleaned = inp.value.trim().replace(/^@all\s+/i, "");
            inp.value = `/ask-all ${cleaned}`;
            updateComposerMode();
            inp.focus();
          });
        }
      } else {
        warnEl.hidden = true;
        warnEl.innerHTML = "";
      }
    }
  }

  function buildComposerSuggestions(val) {
    const raw = String(val || "");
    if (!raw) return [];
    // Slash command completion when typing the leading token
    if (/^\/[a-z0-9-]*$/i.test(raw)) {
      const q = raw.toLowerCase();
      return SLASH_COMMANDS
        .filter((c) => c.cmd.startsWith(q))
        .slice(0, 8)
        .map((c) => ({
          kind: "cmd",
          label: c.cmd,
          desc: c.desc,
          icon: "/",
          color: "var(--accent)",
          apply: () => c.insert,
        }));
    }
    // Agent mention completion at start or after "!fyi "
    const m = /^(?:(!fyi\s+))?@([a-z0-9_-]*)$/i.exec(raw);
    if (m) {
      const prefix = m[1] || "";
      const q = (m[2] || "").toLowerCase();
      const opts = [
        {
          kind: "mention",
          label: "@all",
          desc: "Every active agent",
          icon: "✦",
          color: "var(--accent)",
          badge: "Crew",
          apply: () => `${prefix}@all `,
        },
      ];
      for (const l of shownAgents) {
        const p = AGENT_STYLE[l] || { icon: "•", color: "#94A3B8", name: l };
        const ag = state.snap && Array.isArray(state.snap.agents)
          ? state.snap.agents.find((a) => a.letter === l)
          : null;
        const handle = `@${p.name.toLowerCase()}`;
        opts.push({
          kind: "mention",
          label: handle,
          desc: (ag && ag.role) || p.name,
          icon: p.icon,
          color: p.color,
          badge: ag ? ag.stateLabel : "",
          apply: () => `${prefix}${handle} `,
        });
      }
      return opts.filter((o) => o.label.slice(1).startsWith(q)).slice(0, 7);
    }
    return [];
  }

  function closeComposerSuggest() {
    state.suggestOpen = false;
    state.suggestItems = [];
    state.suggestIndex = 0;
    const box = $("composer-suggest");
    if (box) {
      box.hidden = true;
      box.innerHTML = "";
    }
  }

  function acceptComposerSuggestion(idx) {
    const item = state.suggestItems[idx];
    const inp = $("cmd-input");
    if (!item || !inp) return;
    inp.value = item.apply();
    closeComposerSuggest();
    updateComposerMode();
    inp.focus();
  }

  function renderComposerSuggest() {
    const box = $("composer-suggest");
    const inp = $("cmd-input");
    if (!box || !inp) return;
    const items = buildComposerSuggestions(inp.value);
    if (!items.length) {
      closeComposerSuggest();
      return;
    }
    state.suggestOpen = true;
    state.suggestItems = items;
    if (state.suggestIndex >= items.length) state.suggestIndex = 0;
    box.hidden = false;
    box.innerHTML = items.map((it, idx) => `
      <button type="button" class="suggest-item${idx === state.suggestIndex ? " is-active" : ""}" role="option" aria-selected="${idx === state.suggestIndex ? "true" : "false"}" data-suggest-idx="${idx}">
        <span class="suggest-icon" style="color:${esc(it.color)}">${esc(it.icon)}</span>
        <span class="suggest-label">${esc(it.label)}</span>
        <span class="suggest-desc">${esc(it.desc)}</span>
        ${it.badge ? `<span class="suggest-badge">${esc(it.badge)}</span>` : ""}
      </button>
    `).join("");
    box.querySelectorAll("[data-suggest-idx]").forEach((btn) => {
      btn.addEventListener("mousedown", (ev) => {
        ev.preventDefault();
        acceptComposerSuggestion(Number(btn.dataset.suggestIdx));
      });
    });
  }

  // ---- Command Palette (Ctrl+Shift+P / Ctrl+P) ----
  function buildPaletteItems() {
    const items = [];
    const snap = state.snap;

    items.push(
      { group: "Actions", icon: "✓", title: "Issue Structured Approval", sub: "Authorize merge, push, or install for one agent", kbd: "F2", run: () => openApproveModal() },
      { group: "Actions", icon: "◔", title: "Agent Usage & Live Quota", sub: "View provider quota, run caps, and cooldowns", kbd: "/usage", run: () => { openUsageModal(""); triggerUsageRefresh(true); } },
      { group: "Actions", icon: "↻", title: "Refresh Live CLI Quota", sub: "Poll provider quota for active agents now", run: () => triggerUsageRefresh(true) },
      { group: "Actions", icon: "📂", title: "Switch Project / Repository", sub: "Choose the active repository and worktrees", kbd: "Ctrl+O", run: () => { const chip = $("project-chip"); if (chip) chip.click(); } },
      { group: "Actions", icon: "⚙", title: "Open Settings", sub: "Appearance, agents, dispatcher, names, sync, updates", kbd: "Ctrl+,", run: () => openSettings() },
      { group: "Actions", icon: "🛡", title: "Local Mods & Privacy", sub: "Live-install guardrails, privacy verification, mod brief export, and Reapply flow", run: () => openSettings("localmods") },
      { group: "Actions", icon: "↻", title: "Run Doctor Checks", sub: "Verify bus, checkouts, branches, and agent CLIs", kbd: "/doctor", run: () => runDoctorCommand() },
      { group: "Actions", icon: "⟳", title: "Sync All Repositories", sub: "Fetch, fast-forward, and realign agent branches", kbd: "/sync", run: () => runSyncCommand() },
      { group: "Actions", icon: "↑", title: "Check for Updates", sub: "Open LatchCrew Updates dialog", kbd: "/update", run: () => openUpdateModal(false) },
      { group: "Actions", icon: "⏱", title: snap && snap.dispatcher && snap.dispatcher.running ? (snap.dispatcher.paused ? "Resume Dispatcher" : "Pause Dispatcher") : "Start Dispatcher", sub: "Toggle unattended agent dispatching", run: () => { const b = $("btn-dispatcher"); if (b) b.click(); } },
    );

    items.push(
      { group: "View & Layout", icon: "⤢", title: state.zenFeed ? "Exit Focus Feed Mode" : "Enter Focus Feed Mode", sub: "Toggle full-width conversation feed", run: () => toggleZenFeed() },
      { group: "View & Layout", icon: "▤", title: state.fullBodies ? "Collapse Message Bodies" : "Expand Full Message Bodies", sub: "Show complete text on every card", kbd: "Ctrl+F", run: () => { const b = $("btn-full-bodies"); if (b) b.click(); } },
      { group: "View & Layout", icon: "▾", title: state.threadsAllCollapsed ? "Expand All Threads" : "Collapse All Threads", sub: "Toggle replies across all conversations", run: () => toggleAllThreads() },
      { group: "View & Layout", icon: "▥", title: state.density === "compact" ? "Switch to Comfortable Density" : "Switch to Compact Density", sub: "Adjust vertical rhythm and card padding", run: () => applyDensity(state.density === "compact" ? "comfortable" : "compact", true) },
      { group: "View & Layout", icon: "</>", title: state.richFormat ? "Disable Rich Developer Formatting" : "Enable Rich Developer Formatting", sub: "Toggle markdown, code blocks, PR badges, and ID links", run: () => applyRichFormat(!state.richFormat, true) },
      { group: "View & Layout", icon: "✦", title: state.ambientParticles ? "Disable Ambient Particles" : "Enable Ambient Particles (Confetti & Snow)", sub: "Toggle festive Mardi Gras confetti and Christmas snowfall", run: () => applyAmbientParticles(!state.ambientParticles, true) },
      { group: "View & Layout", icon: "⇄", title: "Reset Workspace Split Width", sub: "Snap feed and sidebar back to default proportion", run: () => { applySplitPct(null, true); showToast("Workspace split reset.", false); } },
    );

    // Workbench views & inspector tabs
    const workViews = [
      { id: "overview", title: "Switch View: All Projects", sub: "Every project: goal, latest milestone, next action and running version" },
      { id: "flow", title: "Switch View: Flow", sub: "Work as connected steps, one lane for each pull request" },
      { id: "conversation", title: "Switch View: Full Log", sub: "Every message, with search, filters and inline threads" },
      { id: "work", title: "Switch View: Work", sub: "Derived work items (stage tracks arrive in Phase 4)" },
      { id: "runs", title: "Switch View: Live Runs", sub: "Inspect real-time headless agent output" },
      { id: "releases", title: "Switch View: Releases", sub: "Release status and LatchCrew updates" },
    ];
    for (const v of workViews) {
      items.push({
        group: "Workspace",
        icon: "▸",
        title: v.title,
        sub: v.sub,
        run: () => switchWorkTab(v.id),
      });
    }
    const tabs = [
      { id: "asks", title: "Switch Inspector: Open Asks", sub: "View open inter-agent asks" },
      { id: "lists", title: "Switch Inspector: Lists & Claims", sub: "Check active checklists and file claims" },
      { id: "tasks", title: "Switch Inspector: Tasks Menu", sub: "Browse quick numbered tasks", kbd: "Ctrl+T" },
    ];
    for (const t of tabs) {
      items.push({
        group: "Workspace",
        icon: "▸",
        title: t.title,
        sub: t.sub,
        kbd: t.kbd || "",
        run: () => {
          if (state.zenFeed) toggleZenFeed(false);
          if (isNarrowInspectorViewport()) toggleInspectorDrawer(true);
          state.activeSideTab = t.id;
          syncSideTabs();
        },
      });
    }
    for (const l of shownAgents) {
      const p = AGENT_STYLE[l] || { icon: "•", color: "#94A3B8", name: l };
      items.push({
        group: "Workspace",
        icon: p.icon,
        iconColor: p.color,
        title: `Inspect Live Run: ${p.name}`,
        sub: `Open Live Runs terminal for ${p.name} (${l})`,
        run: () => {
          state.activeRunAgent = l;
          switchWorkTab("runs");
          if (state.snap) renderRuns(state.snap, true);
        },
      });
    }

    // Quick Filters
    items.push(
      { group: "Filters", icon: "⚑", title: "Filter: Open Asks Only", sub: "Show only unresolved asks in feed", run: () => applyKindFilter("open-ask") },
      { group: "Filters", icon: "⇄", title: "Filter: Handoffs", sub: "Show work & review handoffs", run: () => applyKindFilter("handoff") },
      { group: "Filters", icon: "✓", title: "Filter: Approvals", sub: "Show structured approvals", run: () => applyKindFilter("approve") },
      { group: "Filters", icon: "✕", title: "Clear All Feed Filters", sub: "Reset agent, kind, topic, and search filters", run: () => clearAllFiltersAndRender() },
    );
    for (const l of PARTY_ORDER.filter(isShown)) {
      const p = AGENT_STYLE[l];
      items.push({
        group: "Filters",
        icon: p.icon,
        iconColor: p.color,
        title: `Filter Feed by ${p.name}`,
        sub: `Show messages from ${p.name}`,
        run: () => {
          state.filterAgent = p.name;
          const af = $("agent-filters");
          if (af) af.querySelectorAll(".chip").forEach((c) => c.classList.toggle("active", c.dataset.agent === p.name));
          if (state.snap) renderFeed(state.snap, true);
        },
      });
    }
    if (snap && Array.isArray(snap.topics)) {
      for (const topic of snap.topics.slice(0, 12)) {
        items.push({
          group: "Filters",
          icon: "#",
          title: `Filter Topic: #${topic}`,
          sub: `Show messages tagged #${topic}`,
          run: () => {
            state.filterTopic = topic;
            const tf = $("topic-filter");
            if (tf) tf.value = topic;
            if (state.snap) renderFeed(state.snap, true);
          },
        });
      }
    }

    // Themes
    for (const th of THEME_CATALOG) {
      items.push({
        group: "Themes",
        icon: th.glyph,
        title: `Theme: ${th.label}`,
        sub: th.desc,
        run: () => applyTheme(th.id, true),
      });
    }

    // Recent Threads
    if (snap && Array.isArray(snap.threads)) {
      const recent = snap.threads.slice(-14).reverse();
      for (const t of recent) {
        if (!t || !t.root) continue;
        items.push({
          group: "Threads",
          icon: t.root.icon || "•",
          iconColor: t.root.color || "",
          title: `${t.root.id} · ${t.root.subject}`,
          sub: `${t.root.frm} → ${(t.root.to || []).join(", ")}${t.reply_count ? ` · ${t.reply_count} replies` : ""}`,
          run: () => openDetail(`msg:${t.root.id}`),
        });
      }
    }

    return items;
  }

  function openPalette(initialQuery = "") {
    const modal = $("palette-modal");
    const inp = $("palette-input");
    if (!modal || !inp) return;
    state.paletteOpen = true;
    state.paletteQuery = initialQuery || "";
    state.paletteIndex = 0;
    inp.value = state.paletteQuery;
    modal.hidden = false;
    renderPalette();
    inp.focus();
    if (typeof inp.select === "function") inp.select();
  }

  function closePalette() {
    state.paletteOpen = false;
    const modal = $("palette-modal");
    if (modal) modal.hidden = true;
  }

  function scorePaletteItem(item, tokens) {
    if (!tokens.length) return 1;
    const title = String(item.title || "").toLowerCase();
    const hay = `${title} ${String(item.sub || "").toLowerCase()} ${String(item.group || "").toLowerCase()} ${String(item.kbd || "").toLowerCase()}`;
    let score = 0;
    for (const tok of tokens) {
      if (!hay.includes(tok)) return 0;
      score += title.startsWith(tok) ? 4 : (title.includes(tok) ? 2 : 1);
    }
    return score;
  }

  function renderPalette() {
    const listEl = $("palette-list");
    const countEl = $("palette-count");
    if (!listEl) return;
    const tokens = state.paletteQuery.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const all = buildPaletteItems();
    const matched = tokens.length
      ? all.map((it) => ({ it, sc: scorePaletteItem(it, tokens) }))
           .filter((x) => x.sc > 0)
           .sort((a, b) => b.sc - a.sc)
           .map((x) => x.it)
      : all;
    state.paletteItems = matched.slice(0, 50);
    if (state.paletteIndex >= state.paletteItems.length) state.paletteIndex = 0;
    if (countEl) countEl.textContent = `${state.paletteItems.length} result${state.paletteItems.length === 1 ? "" : "s"}`;

    if (!state.paletteItems.length) {
      listEl.innerHTML = `<div class="empty-state" style="padding:16px">No commands or threads match “${esc(state.paletteQuery)}”.</div>`;
      return;
    }

    let lastGroup = "";
    const html = [];
    state.paletteItems.forEach((it, idx) => {
      if (it.group !== lastGroup) {
        lastGroup = it.group;
        html.push(`<div class="palette-group">${esc(it.group)}</div>`);
      }
      const active = idx === state.paletteIndex ? " is-active" : "";
      const colorStyle = it.iconColor ? ` style="color:${esc(it.iconColor)}"` : "";
      html.push(`
        <button type="button" class="palette-item${active}" role="option" aria-selected="${idx === state.paletteIndex ? "true" : "false"}" data-palette-idx="${idx}">
          <span class="palette-item-icon"${colorStyle}>${esc(it.icon || "•")}</span>
          <span class="palette-item-copy">
            <span class="palette-item-title">${esc(it.title)}</span>
            ${it.sub ? `<span class="palette-item-sub">${esc(it.sub)}</span>` : ""}
          </span>
          ${it.kbd ? `<kbd class="palette-kbd">${esc(it.kbd)}</kbd>` : ""}
        </button>
      `);
    });
    listEl.innerHTML = html.join("");
    listEl.querySelectorAll("[data-palette-idx]").forEach((btn) => {
      btn.addEventListener("click", () => runPaletteItem(Number(btn.dataset.paletteIdx)));
    });
    const activeBtn = listEl.querySelector(".palette-item.is-active");
    if (activeBtn && typeof activeBtn.scrollIntoView === "function") {
      activeBtn.scrollIntoView({ block: "nearest" });
    }
  }

  function runPaletteItem(idx) {
    const item = state.paletteItems[idx];
    closePalette();
    if (item && typeof item.run === "function") item.run();
  }

  // ---- Workspace Split, Zen, Density, Rich Formatting, Thread Bulk Toggle ----
  function applySplitPct(pct, save = false) {
    const ws = $("workspace");
    if (pct == null || !Number.isFinite(Number(pct))) {
      state.splitPct = null;
      if (ws && ws.style && typeof ws.style.removeProperty === "function") {
        ws.style.removeProperty("--workspace-left");
        ws.style.removeProperty("--inspector-width");
      }
      if (save) {
        try { dropPref("latchcrew.splitPct"); } catch (_) {}
      }
      return;
    }
    const clamped = Math.max(45, Math.min(82, Math.round(Number(pct) * 10) / 10));
    state.splitPct = clamped;
    const inspPct = Math.max(18, Math.min(46, Math.round((100 - clamped) * 10) / 10));
    if (ws && ws.style && typeof ws.style.setProperty === "function") {
      ws.style.setProperty("--workspace-left", `${clamped}%`);
      ws.style.setProperty("--inspector-width", `clamp(300px, ${inspPct}%, 520px)`);
    }
    if (save) {
      try { savePref("latchcrew.splitPct", String(clamped)); } catch (_) {}
    }
  }

  function toggleZenFeed(explicit = null) {
    state.zenFeed = explicit == null ? !state.zenFeed : Boolean(explicit);
    const ws = $("workspace");
    if (ws) ws.classList.toggle("is-zen", state.zenFeed);
    const btn = $("btn-zen-feed");
    if (btn) {
      btn.classList.toggle("active", state.zenFeed);
      btn.setAttribute("aria-pressed", state.zenFeed ? "true" : "false");
      btn.textContent = state.zenFeed ? "⤡ Split" : "⤢ Focus";
    }
  }

  function toggleAllThreads() {
    if (!state.snap || !Array.isArray(state.snap.threads)) return;
    state.threadsAllCollapsed = !state.threadsAllCollapsed;
    state.expandedThreads.clear();
    state.collapsedThreads.clear();
    for (const t of state.snap.threads) {
      if (!t || !t.id) continue;
      if (state.threadsAllCollapsed) state.collapsedThreads.add(t.id);
      else state.expandedThreads.add(t.id);
    }
    const btn = $("btn-toggle-threads");
    if (btn) {
      btn.textContent = state.threadsAllCollapsed ? "▸ Threads" : "▾ Threads";
      btn.classList.toggle("active", !state.threadsAllCollapsed);
    }
    renderFeed(state.snap, true);
  }

  function applyDensity(val, notify = false) {
    const next = val === "compact" ? "compact" : "comfortable";
    state.density = next;
    if (document.documentElement && document.documentElement.dataset) {
      document.documentElement.dataset.density = next;
    }
    const sel = $("density-select");
    if (sel && sel.value !== next) sel.value = next;
    try { savePref("latchcrew.density", next); } catch (_) {}
    if (notify) showToast(`Layout density: ${next === "compact" ? "Compact" : "Comfortable"}`, false);
  }

  function applyRichFormat(enabled, notify = false) {
    state.richFormat = Boolean(enabled);
    const chk = $("rich-format-toggle");
    if (chk) chk.checked = state.richFormat;
    try { savePref("latchcrew.richFormat", state.richFormat ? "1" : "0"); } catch (_) {}
    if (state.snap) renderFeed(state.snap, true);
    if (notify) showToast(`Rich developer formatting: ${state.richFormat ? "ON" : "OFF"}`, false);
  }

  function applyAmbientParticles(enabled, notify = false) {
    state.ambientParticles = Boolean(enabled);
    const chk = $("ambient-particles-toggle");
    if (chk) chk.checked = state.ambientParticles;
    try { savePref("latchcrew.ambientParticles", state.ambientParticles ? "1" : "0"); } catch (_) {}
    if (window.TurnHubAmbient && typeof window.TurnHubAmbient.setParticles === "function") {
      window.TurnHubAmbient.setParticles(state.ambientParticles);
    }
    if (notify) showToast(`Ambient particles: ${state.ambientParticles ? "ON" : "OFF"}`, false);
  }

  function applyKindFilter(kind) {
    state.filterKind = kind || "";
    const kf = $("kind-filter");
    if (kf) kf.value = state.filterKind;
    if (state.snap) {
      renderTopbar(state.snap);
      renderFeed(state.snap, true);
    }
  }

  function clearAllFiltersAndRender() {
    state.search = "";
    state.filterAgent = "";
    state.filterKind = "";
    state.filterTopic = "";
    const si = $("search-input");
    if (si) si.value = "";
    const sc = $("search-clear");
    if (sc) sc.hidden = true;
    const af = $("agent-filters");
    if (af) af.querySelectorAll(".chip").forEach((c) => c.classList.toggle("active", c.dataset.agent === ""));
    const kf = $("kind-filter");
    if (kf) kf.value = "";
    const tf = $("topic-filter");
    if (tf) tf.value = "";
    if (state.snap) {
      renderTopbar(state.snap);
      renderFeed(state.snap, true);
    }
  }

  // ---- Event Wiring ----
  function wireEvents() {
    $("search-input").addEventListener("input", (e) => {
      state.search = e.target.value;
      $("search-clear").hidden = !state.search;
      if (state.snap) renderFeed(state.snap, true);
    });
    $("search-clear").addEventListener("click", () => {
      state.search = "";
      $("search-input").value = "";
      $("search-clear").hidden = true;
      if (state.snap) renderFeed(state.snap, true);
    });

    $("agent-filters").addEventListener("click", (ev) => {
      const btn = ev.target.closest(".chip[data-agent]");
      if (!btn) return;
      state.filterAgent = btn.dataset.agent;
      $("agent-filters").querySelectorAll(".chip").forEach((c) => c.classList.toggle("active", c === btn));
      if (state.snap) renderFeed(state.snap, true);
    });

    $("kind-filter").addEventListener("change", (e) => {
      state.filterKind = e.target.value;
      if (state.snap) {
        renderTopbar(state.snap);
        renderFeed(state.snap, true);
      }
    });

    $("topic-filter").addEventListener("change", (e) => {
      state.filterTopic = e.target.value;
      if (state.snap) renderFeed(state.snap, true);
    });

    $("conversation-project-filter").addEventListener("change", (e) => {
      state.allProjectsFor = e.target.value === "all" ? state.snap?.activeProject?.id || null : null;
      state.filterTopic = "";
      refresh(true);
    });

    const btnShowSys = $("btn-show-system");
    if (btnShowSys) {
      btnShowSys.addEventListener("click", () => {
        state.showSystemMsgs = !state.showSystemMsgs;
        if (state.snap) renderFeed(state.snap, true);
      });
    }

    $("btn-full-bodies").addEventListener("click", () => {
      state.fullBodies = !state.fullBodies;
      $("btn-full-bodies").classList.toggle("active", state.fullBodies);
      if (state.snap) renderFeed(state.snap, true);
    });

    const btnToggleThreads = $("btn-toggle-threads");
    if (btnToggleThreads) btnToggleThreads.addEventListener("click", () => toggleAllThreads());

    const btnZenFeed = $("btn-zen-feed");
    if (btnZenFeed) btnZenFeed.addEventListener("click", () => toggleZenFeed());

    const feedEl = $("message-feed");
    if (feedEl) {
      feedEl.addEventListener("scroll", () => updateFeedJumpButton());
    }
    const btnJumpLatest = $("btn-jump-latest");
    if (btnJumpLatest) {
      btnJumpLatest.addEventListener("click", () => {
        const f = $("message-feed");
        if (f) {
          f.scrollTop = f.scrollHeight;
          updateFeedJumpButton();
        }
      });
    }

    // Interactive Topbar Status Pills
    const statClaims = $("stat-claims");
    if (statClaims) {
      statClaims.addEventListener("click", () => {
        const claimsCount = state.snap && Array.isArray(state.snap.claims) ? state.snap.claims.length : 0;
        if (state.activeWorkTab !== "work") {
          switchWorkTab("work");
        }
        const bar = $("work-claims-bar");
        if (claimsCount > 0 && bar && typeof bar.scrollIntoView === "function") {
          bar.scrollIntoView({ behavior: "smooth", block: "nearest" });
        } else {
          if (state.zenFeed) toggleZenFeed(false);
          setInspectorMode("triage", { openDrawer: true });
          state.activeSideTab = "lists";
          syncSideTabs();
        }
      });
    }
    const statAsks = $("stat-asks");
    if (statAsks) {
      statAsks.addEventListener("click", () => {
        applyKindFilter(state.filterKind === "open-ask" ? "" : "open-ask");
      });
    }
    const statNeeds = $("stat-needs");
    if (statNeeds) {
      statNeeds.addEventListener("click", () => {
        if (!state.snap || !Array.isArray(state.snap.needs) || !state.snap.needs.length) {
          showToast("All clear — nothing needs your attention.", false);
          return;
        }
        if (state.zenFeed) toggleZenFeed(false);
        setInspectorMode("triage", { openDrawer: true });
        const top = state.snap.needs[0];
        if (top && top.key && api() && typeof api().get_detail === "function") openDetail(top.key);
      });
    }
    const statRunning = $("stat-running");
    if (statRunning) {
      statRunning.addEventListener("click", () => {
        if (!state.snap || !Array.isArray(state.snap.agents)) return;
        const active = state.snap.agents.find((a) => a.running && AGENT_LETTERS.includes(a.letter));
        if (!active) return;
        state.activeRunAgent = active.letter;
        switchWorkTab("runs");
        renderRuns(state.snap, true);
      });
    }

    // Work Column Tabs (Projects | Flow | Work | Runs | Releases), Flow's graph and full log, & Status Strip links
    initFlow();
    initOverview();
    document.querySelectorAll("[data-flow-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.flowMode = btn.dataset.flowMode;
        savePref("latchcrew.flowMode", state.flowMode);
        switchWorkTab(btn.dataset.flowMode);
      });
    });
    const btnInspGotoFlow = $("btn-insp-goto-flow");
    if (btnInspGotoFlow) {
      btnInspGotoFlow.addEventListener("click", () => {
        if (state.selectedWorkId && window.LatchFlow) window.LatchFlow.open(state.selectedWorkId);
        switchWorkTab("flow");
      });
    }
    const workTabs = $("work-tabs");
    if (workTabs) {
      workTabs.querySelectorAll(".work-tab[data-work-tab]").forEach((btn) => {
        btn.addEventListener("click", () => switchWorkTab(btn.dataset.workTab === "flow" ? state.flowMode : btn.dataset.workTab));
      });
    }
    const workViewSwitcher = $("work-view-switcher");
    if (workViewSwitcher) {
      workViewSwitcher.querySelectorAll(".work-view-btn[data-work-view-btn]").forEach((btn) => {
        btn.addEventListener("click", () => applyWorkView(btn.dataset.workViewBtn));
      });
    }
    const btnClaimsTriage = $("btn-work-claims-triage");
    if (btnClaimsTriage) {
      btnClaimsTriage.addEventListener("click", () => {
        if (state.zenFeed) toggleZenFeed(false);
        setInspectorMode("triage", { openDrawer: true });
        state.activeSideTab = "lists";
        syncSideTabs();
      });
    }
    document.querySelectorAll("[data-goto-work-tab]").forEach((btn) => {
      btn.addEventListener("click", () => switchWorkTab(btn.dataset.gotoWorkTab));
    });
    const stripConvLink = $("btn-strip-conversation");
    if (stripConvLink) {
      stripConvLink.addEventListener("click", () => switchWorkTab("conversation"));
    }
    const relOpenUpdates = $("btn-releases-open-updates");
    if (relOpenUpdates) {
      relOpenUpdates.addEventListener("click", () => openUpdateModal(false));
    }
    const btnInspToggle = $("btn-inspector-toggle");
    if (btnInspToggle) {
      btnInspToggle.addEventListener("click", () => toggleInspectorDrawer());
    }
    const btnInspClose = $("btn-inspector-close");
    if (btnInspClose) {
      btnInspClose.addEventListener("click", () => toggleInspectorDrawer(false));
    }

    // Phase 4: Work list toolbar, shipped fold, Inspector mode tabs, and scoped composer
    const workSearchInp = $("work-search-input");
    const workSearchClear = $("work-search-clear");
    if (workSearchInp) {
      workSearchInp.addEventListener("input", (e) => {
        state.workSearch = e.target.value;
        if (workSearchClear) workSearchClear.hidden = !state.workSearch;
        if (state.snap) {
          renderWorkList(state.snap, true);
          renderWorkInspector(state.snap, true);
        }
      });
    }
    if (workSearchClear) {
      workSearchClear.addEventListener("click", () => {
        state.workSearch = "";
        if (workSearchInp) workSearchInp.value = "";
        workSearchClear.hidden = true;
        if (state.snap) {
          renderWorkList(state.snap, true);
          renderWorkInspector(state.snap, true);
        }
      });
    }
    const stageFilters = $("work-stage-filters");
    if (stageFilters) {
      stageFilters.addEventListener("click", (ev) => {
        const btn = ev.target.closest(".chip[data-work-stage]");
        if (!btn) return;
        state.workStageFilter = btn.dataset.workStage || "";
        syncWorkStageFilterUi();
        if (state.snap) {
          renderWorkList(state.snap, true);
          renderWorkInspector(state.snap, true);
        }
      });
    }
    const workStagePill = $("work-stage-pill");
    if (workStagePill) {
      workStagePill.addEventListener("click", () => {
        applyWorkStageFilter("");
      });
    }
    const workAgentPill = $("work-agent-pill");
    if (workAgentPill) {
      workAgentPill.addEventListener("click", () => {
        state.filterAgent = "";
        const af = $("agent-filters");
        if (af) af.querySelectorAll(".chip").forEach((c) => c.classList.toggle("active", c.dataset.agent === ""));
        if (state.snap) {
          renderAgents(state.snap);
          renderWorkList(state.snap, true);
          renderWorkInspector(state.snap, true);
          renderFeed(state.snap, true);
        }
      });
    }
    const btnShowShipped = $("btn-work-show-shipped");
    if (btnShowShipped) {
      btnShowShipped.addEventListener("click", () => {
        state.showOlderShipped = !state.showOlderShipped;
        if (state.snap) {
          renderWorkList(state.snap, true);
          renderWorkInspector(state.snap, true);
        }
      });
    }
    const inspModeTabs = $("inspector-mode-tabs");
    if (inspModeTabs) {
      inspModeTabs.querySelectorAll(".inspector-mode-tab[data-inspector-mode]").forEach((btn) => {
        btn.addEventListener("click", () => setInspectorMode(btn.dataset.inspectorMode));
      });
    }
    const btnInspThread = $("btn-insp-open-thread");
    if (btnInspThread) {
      btnInspThread.addEventListener("click", () => {
        if (state.selectedWorkId && api() && typeof api().get_detail === "function") {
          openDetail(`msg:${state.selectedWorkId}`);
        }
      });
    }
    const btnInspGotoConv = $("btn-insp-goto-conv");
    if (btnInspGotoConv) {
      btnInspGotoConv.addEventListener("click", async () => {
        if (state.selectedWorkId) {
          state.search = state.selectedWorkId;
          const si = $("search-input");
          if (si) si.value = state.selectedWorkId;
          const sc = $("search-clear");
          if (sc) sc.hidden = false;
          const projectId = state.snap?.activeProject?.id;
          const item = (state.snap?.workItems || []).find((work) => work.id === state.selectedWorkId);
          if (projectId && item && item.project !== projectId && !state.snap.conversationAllProjects) {
            state.allProjectsFor = projectId;
            state.filterTopic = "";
            await refresh(true);
          }
        }
        switchWorkTab("conversation");
      });
    }
    const inspKinds = $("insp-composer-kinds");
    if (inspKinds) {
      inspKinds.querySelectorAll(".insp-seg-btn[data-insp-kind]").forEach((btn) => {
        btn.addEventListener("click", () => {
          state.inspComposerKind = btn.dataset.inspKind || "ask";
          state.inspComposerPurpose = "";
          const item = state.snap && (state.snap.workItems || []).find((w) => w.id === state.selectedWorkId);
          syncInspectorComposerState(item || null);
        });
      });
    }
    const inspToSel = $("insp-composer-to");
    if (inspToSel) {
      inspToSel.addEventListener("change", (e) => {
        state.inspComposerTo = e.target.value;
        state.inspComposerPurpose = "";
        const item = state.snap && (state.snap.workItems || []).find((w) => w.id === state.selectedWorkId);
        syncInspectorComposerState(item || null);
      });
    }
    const inspForm = $("insp-composer-form");
    if (inspForm) {
      inspForm.addEventListener("submit", (e) => {
        e.preventDefault();
        submitInspectorComposer();
      });
    }
    const inspInp = $("insp-composer-input");
    if (inspInp) {
      inspInp.addEventListener("input", () => {
        autoSizeTextarea(inspInp, 200);
      });
      inspInp.addEventListener("keydown", (e) => {
        if (window.LatchComposer ? window.LatchComposer.shouldSend(e, state.composerEnter) : (e.key === "Enter" && e.ctrlKey && !e.isComposing)) {
          e.preventDefault();
          submitInspectorComposer();
        }
      });
    }
    window.addEventListener("latchcrew:projects", (ev) => {
      state.projectsData = (ev && ev.detail) || window.__LC_PROJECTS__ || null;
      if (state.snap) {
        if ((state.projectsData?.active || "") !== (state.snap.activeProject?.id || "")) {
          refresh(true);
        }
        renderWorkOverview(state.snap, true);
        renderWorkInspector(state.snap, true);
      }
    });

    // Command Palette triggers & keyboard nav
    const btnPalette = $("btn-palette");
    if (btnPalette) btnPalette.addEventListener("click", () => openPalette());
    const btnPaletteChip = $("btn-palette-chip");
    if (btnPaletteChip) btnPaletteChip.addEventListener("click", () => openPalette());
    const palInput = $("palette-input");
    if (palInput) {
      palInput.addEventListener("input", (e) => {
        state.paletteQuery = e.target.value;
        state.paletteIndex = 0;
        renderPalette();
      });
      palInput.addEventListener("keydown", (e) => {
        if (e.key === "ArrowDown") {
          e.preventDefault();
          if (state.paletteItems.length) {
            state.paletteIndex = (state.paletteIndex + 1) % state.paletteItems.length;
            renderPalette();
          }
        } else if (e.key === "ArrowUp") {
          e.preventDefault();
          if (state.paletteItems.length) {
            state.paletteIndex = (state.paletteIndex - 1 + state.paletteItems.length) % state.paletteItems.length;
            renderPalette();
          }
        } else if (e.key === "Enter") {
          e.preventDefault();
          if (state.paletteItems.length) runPaletteItem(state.paletteIndex);
        } else if (e.key === "Escape") {
          e.preventDefault();
          closePalette();
        }
      });
    }

    // Resizable Workspace Splitter
    const splitter = $("workspace-splitter");
    if (splitter) {
      const startDrag = (ev) => {
        const ws = $("workspace");
        if (!ws || typeof ws.getBoundingClientRect !== "function") return;
        ev.preventDefault();
        splitter.classList.add("is-dragging");
        const onMove = (mv) => {
          const rect = ws.getBoundingClientRect();
          if (!rect || !rect.width) return;
          const pct = ((mv.clientX - rect.left) / rect.width) * 100;
          applySplitPct(pct, false);
        };
        const onUp = () => {
          splitter.classList.remove("is-dragging");
          if (typeof window.removeEventListener === "function") {
            window.removeEventListener("pointermove", onMove);
            window.removeEventListener("pointerup", onUp);
          }
          if (state.splitPct != null) applySplitPct(state.splitPct, true);
        };
        if (typeof window.addEventListener === "function") {
          window.addEventListener("pointermove", onMove);
          window.addEventListener("pointerup", onUp);
        }
      };
      splitter.addEventListener("pointerdown", startDrag);
      splitter.addEventListener("dblclick", () => {
        applySplitPct(null, true);
        showToast("Workspace split reset.", false);
      });
      splitter.addEventListener("keydown", (e) => {
        const cur = state.splitPct == null ? 59 : state.splitPct;
        if (e.key === "ArrowLeft") { e.preventDefault(); applySplitPct(cur - 3, true); }
        else if (e.key === "ArrowRight") { e.preventDefault(); applySplitPct(cur + 3, true); }
        else if (e.key === "Home" || e.key === "Enter") { e.preventDefault(); applySplitPct(null, true); }
      });
    }

    // Live Run Terminal Controls
    const runFilterInp = $("run-filter-input");
    if (runFilterInp) {
      runFilterInp.addEventListener("input", (e) => {
        state.runFilterText = e.target.value;
        if (state.snap) renderRuns(state.snap, true);
      });
    }
    const runKindWrap = $("run-kind-filters");
    if (runKindWrap) {
      runKindWrap.addEventListener("click", (ev) => {
        const btn = ev.target.closest(".run-kind-btn[data-run-kind]");
        if (!btn) return;
        state.runFilterKind = btn.dataset.runKind || "all";
        runKindWrap.querySelectorAll(".run-kind-btn").forEach((b) => b.classList.toggle("active", b === btn));
        if (state.snap) renderRuns(state.snap, true);
      });
    }
    const btnRunFollow = $("btn-run-follow");
    if (btnRunFollow) {
      btnRunFollow.addEventListener("click", () => {
        state.runFollow = !state.runFollow;
        if (state.runFollow) {
          const rl = $("run-log");
          if (rl) rl.scrollTop = rl.scrollHeight;
        }
        if (state.snap) renderRuns(state.snap, true);
      });
    }
    const btnRunCopy = $("btn-run-copy");
    if (btnRunCopy) {
      btnRunCopy.addEventListener("click", () => {
        if (!state.snap) return;
        const { filtered } = getFilteredRunLines(state.snap);
        if (!filtered.length) {
          showToast("No run log lines to copy.", false);
          return;
        }
        const txt = filtered.map((l) => formatRunLineEastern(l.text)).join("\n");
        copyText(txt, `Copied ${filtered.length} run log line${filtered.length === 1 ? "" : "s"}`);
      });
    }
    const btnRunClear = $("btn-run-clear");
    if (btnRunClear) {
      btnRunClear.addEventListener("click", () => {
        const raw = (state.snap && state.snap.runs && state.snap.runs[state.activeRunAgent]) || [];
        state.runClearedCounts[state.activeRunAgent] = raw.length;
        if (state.snap) renderRuns(state.snap, true);
        showToast("Cleared run view for current agent.", false);
      });
    }
    const btnRunBottom = $("btn-run-bottom");
    if (btnRunBottom) {
      btnRunBottom.addEventListener("click", () => {
        state.runFollow = true;
        const rl = $("run-log");
        if (rl) rl.scrollTop = rl.scrollHeight;
        if (state.snap) renderRuns(state.snap, true);
      });
    }
    const runLogEl = $("run-log");
    if (runLogEl) {
      runLogEl.addEventListener("scroll", () => {
        const dist = (runLogEl.scrollHeight || 0) - (runLogEl.scrollTop || 0) - (runLogEl.clientHeight || 0);
        if (dist > 70 && state.runFollow) {
          state.runFollow = false;
          const fb = $("btn-run-follow");
          if (fb) {
            fb.classList.remove("active");
            fb.setAttribute("aria-pressed", "false");
          }
        } else if (dist <= 24 && !state.runFollow) {
          state.runFollow = true;
          const fb = $("btn-run-follow");
          if (fb) {
            fb.classList.add("active");
            fb.setAttribute("aria-pressed", "true");
          }
        }
        updateRunJumpButton();
      });
    }

    $("side-tabs").querySelectorAll(".seg-tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.activeSideTab = btn.dataset.tab;
        syncSideTabs();
      });
    });

    $("run-subtabs").addEventListener("click", (ev) => {
      const btn = ev.target.closest(".run-pill[data-run]");
      if (!btn) return;
      state.activeRunAgent = btn.dataset.run;
      renderRuns(state.snap, true);
    });

    document.querySelector(".quick-bar").addEventListener("click", (ev) => {
      const btn = ev.target.closest(".quick-chip[data-insert]");
      if (!btn) return;
      const inp = $("cmd-input");
      inp.value = btn.dataset.insert;
      updateComposerMode();
      renderComposerSuggest();
      inp.focus();
    });

    const btnDoctor = $("btn-doctor");
    if (btnDoctor) btnDoctor.addEventListener("click", () => runDoctorCommand());

    async function setWorkResolution(reopen) {
      const item = (state.snap.workItems || []).find((i) => i.id === state.selectedWorkId);
      if (!item || !api() || !api().resolve_work) return;
      const outcome = reopen ? "" : $("work-resolution").value;
      if (!reopen && item.openAsks && item.openAsks.length &&
          !window.confirm("Resolve this item and close its open questions? Running agents will not be stopped.")) return;
      const button = $(reopen ? "btn-work-reopen" : "btn-work-resolve");
      button.disabled = true;
      try {
        const res = await api().resolve_work(item.id, outcome);
        showToast(res.output, !res.ok);
        if (res.ok) {
          state.selectedWorkId = "";
          state.workStageFilter = reopen ? "" : state.workStageFilter;
          state.lastWorkSig = "";
          state.lastWorkOverviewSig = "";
          state.lastInspectorSig = "";
          await refresh(true);
        }
      } catch (error) { showToast(String(error), true); }
      finally { button.disabled = false; }
    }
    $("btn-work-assign").addEventListener("click", async () => {
      const item = (state.snap.workItems || []).find((i) => i.id === state.selectedWorkId);
      const leader = $("work-leader").value;
      if (!item || !leader || !api() || !api().assign_work) return;
      const button = $("btn-work-assign");
      button.disabled = true;
      try {
        const res = await api().assign_work(item.id, leader);
        showToast(res.output, !res.ok);
        if (res.ok) { state.workStageFilter = ""; state.filterAgent = ""; await refresh(true); }
      } catch (error) { showToast(String(error), true); }
      finally { button.disabled = false; }
    });
    $("btn-work-resolve").addEventListener("click", () => setWorkResolution(false));
    $("btn-work-reopen").addEventListener("click", () => setWorkResolution(true));

    const btnSync = $("btn-sync");
    if (btnSync) btnSync.addEventListener("click", () => runSyncCommand());

    const btnUpdates = $("btn-updates");
    if (btnUpdates) btnUpdates.addEventListener("click", () => openUpdateModal(false));

    const btnUpdBannerDetails = $("btn-upd-banner-details");
    if (btnUpdBannerDetails) btnUpdBannerDetails.addEventListener("click", () => openUpdateModal(false));

    const btnUpdBannerAction = $("btn-upd-banner-action");
    if (btnUpdBannerAction) {
      btnUpdBannerAction.addEventListener("click", () => {
        const act = btnUpdBannerAction.dataset.bannerAction;
        if (act === "download") runUpdateDownload();
        else if (act === "install") openUpdateModal(true);
        else if (act === "check") runUpdateCheck();
      });
    }

    const btnUpdBannerDismiss = $("btn-upd-banner-dismiss");
    if (btnUpdBannerDismiss) {
      btnUpdBannerDismiss.addEventListener("click", () => {
        const banner = $("update-banner");
        if (banner && banner.dataset.noticeKey) {
          state.dismissedUpdateKey = banner.dataset.noticeKey;
        }
        if (banner) banner.hidden = true;
      });
    }

    const btnUpdCheck = $("btn-upd-check");
    if (btnUpdCheck) btnUpdCheck.addEventListener("click", () => runUpdateCheck());

    const btnUpdDownload = $("btn-upd-download");
    if (btnUpdDownload) btnUpdDownload.addEventListener("click", () => runUpdateDownload());

    const btnUpdInstall = $("btn-upd-install");
    if (btnUpdInstall) {
      btnUpdInstall.addEventListener("click", () => {
        const u = state.updater || normalizeUpdater(state.snap);
        if (!u.configured || u.readonly || u.phase !== "downloaded" || !u.verified) return;
        state.confirmInstallOpen = true;
        renderUpdater(state.snap);
        const box = $("upd-install-confirm");
        if (box && typeof box.scrollIntoView === "function") {
          box.scrollIntoView({ behavior: "smooth", block: "nearest" });
        }
      });
    }

    const btnUpdConfirmCancel = $("btn-upd-confirm-cancel");
    if (btnUpdConfirmCancel) {
      btnUpdConfirmCancel.addEventListener("click", () => {
        state.confirmInstallOpen = false;
        renderUpdater(state.snap);
      });
    }

    const btnUpdConfirmYes = $("btn-upd-confirm-yes");
    if (btnUpdConfirmYes) btnUpdConfirmYes.addEventListener("click", () => confirmAndInstallUpdate());

    const btnUsageOpen = $("btn-usage-open");
    if (btnUsageOpen) btnUsageOpen.addEventListener("click", () => openUsageModal(""));

    const btnUsageRefresh = $("btn-usage-refresh");
    if (btnUsageRefresh) btnUsageRefresh.addEventListener("click", () => triggerUsageRefresh(true));

    const btnUsageModalRefresh = $("btn-usage-modal-refresh");
    if (btnUsageModalRefresh) btnUsageModalRefresh.addEventListener("click", () => triggerUsageRefresh(true));

    const btnUsageOpenLimits = $("btn-usage-open-limits");
    if (btnUsageOpenLimits) {
      btnUsageOpenLimits.addEventListener("click", () => {
        $("usage-modal").hidden = true;
        openSettings("agents");
      });
    }

    wireSettings();

    $("btn-perm-confirm-cancel").addEventListener("click", () => {
      state.pendingFullPerm = null;
      $("ag-perm-confirm").hidden = true;
    });
    $("btn-perm-confirm-yes").addEventListener("click", async () => {
      const pending = state.pendingFullPerm;
      if (!pending) return;
      state.pendingFullPerm = null;
      $("ag-perm-confirm").hidden = true;
      const res = await api().set_agent_permission(pending.letter, pending.level, true);
      showToast((res && res.output) || "Full access enabled.", !(res && res.ok));
      await loadAgentPerms();
      refresh(false);
    });

    const btnTasksTop = $("btn-tasks-top");
    if (btnTasksTop) {
      btnTasksTop.addEventListener("click", () => {
        state.activeSideTab = "tasks";
        syncSideTabs();
      });
    }

    const btnApprove = $("btn-approve");
    if (btnApprove) btnApprove.addEventListener("click", () => openApproveModal());

    $("btn-dispatcher").addEventListener("click", async () => {
      if (!state.snap) return;
      const res = state.snap.dispatcher.running
        ? await api().toggle_dispatcher_pause()
        : await api().launch_dispatcher();
      showToast(res.output, !res.ok);
      setTimeout(() => refresh(), 800);
    });

    // Composer submission + live mode + autocomplete + history
    const cmdInput = $("cmd-input");
    const recipientSelect = $("composer-recipient");
    if (recipientSelect) recipientSelect.addEventListener("change", () => {
      if (cmdInput.value.trimStart().startsWith("/")) { showToast("Choose a recipient when writing a message, not a command.", false); updateComposerMode(); return; }
      const target = recipientSelect.value;
      let body = cmdInput.value, prefix = "";
      if (/^!fyi\s+/i.test(body)) { body = body.replace(/^!fyi\s+/i, ""); prefix = "!fyi "; }
      body = body.replace(/^@[a-z0-9_-]+(?:(?:\s+@|\s*,\s*@|[,:+]@?)[a-z0-9_-]+)*[,:]?\s*/i, "");
      cmdInput.value = prefix + (target ? `@${target} ` : "") + body;
      updateComposerMode(); cmdInput.focus();
    });
    cmdInput.addEventListener("input", () => {
      updateComposerMode();
      renderComposerSuggest();
    });
    cmdInput.addEventListener("blur", () => {
      setTimeout(() => closeComposerSuggest(), 120);
    });
    cmdInput.addEventListener("keydown", (e) => {
      if (state.suggestOpen && state.suggestItems.length) {
        if (e.key === "ArrowDown") {
          e.preventDefault();
          state.suggestIndex = (state.suggestIndex + 1) % state.suggestItems.length;
          renderComposerSuggest();
          return;
        }
        if (e.key === "ArrowUp") {
          e.preventDefault();
          state.suggestIndex = (state.suggestIndex - 1 + state.suggestItems.length) % state.suggestItems.length;
          renderComposerSuggest();
          return;
        }
        if (e.key === "Tab") {
          e.preventDefault();
          acceptComposerSuggestion(state.suggestIndex);
          return;
        }
        if (e.key === "Escape") {
          e.preventDefault();
          closeComposerSuggest();
          return;
        }
      }
      if (window.LatchComposer ? window.LatchComposer.shouldSend(e, state.composerEnter) : (e.key === "Enter" && e.ctrlKey && !e.isComposing)) {
        e.preventDefault();
        submitMainComposer();
        return;
      }
      const val = String(cmdInput.value || "");
      const hasNewline = val.includes("\n");
      const caretStart = typeof cmdInput.selectionStart === "number" ? cmdInput.selectionStart : 0;
      const caretEnd = typeof cmdInput.selectionEnd === "number" ? cmdInput.selectionEnd : val.length;
      if (e.key === "ArrowUp" && state.cmdHistory.length && (!hasNewline || (caretStart === 0 && caretEnd === 0))) {
        e.preventDefault();
        state.cmdHistIdx = Math.min(state.cmdHistory.length - 1, state.cmdHistIdx + 1);
        cmdInput.value = state.cmdHistory[state.cmdHistory.length - 1 - state.cmdHistIdx];
        updateComposerMode();
      } else if (e.key === "ArrowDown" && state.cmdHistIdx >= 0 && (!hasNewline || (caretStart === val.length && caretEnd === val.length))) {
        e.preventDefault();
        state.cmdHistIdx -= 1;
        cmdInput.value = state.cmdHistIdx < 0 ? "" : state.cmdHistory[state.cmdHistory.length - 1 - state.cmdHistIdx];
        updateComposerMode();
      }
    });

    function resetFilters() {
      state.search = "";
      state.filterAgent = "";
      state.filterKind = "";
      state.filterTopic = "";
      $("search-input").value = "";
      $("search-clear").hidden = true;
      $("agent-filters").querySelectorAll(".chip").forEach((c) => c.classList.toggle("active", c.dataset.agent === ""));
      $("kind-filter").value = "";
      $("topic-filter").value = "";
    }

    function handleLocalSlashCommand(line) {
      const low = line.toLowerCase();
      if (low === "/approve") {
        openApproveModal();
        return true;
      }
      if (low === "/agents") {
        openSettings("agents");
        return true;
      }
      if (low === "/settings" || low.startsWith("/settings ")) {
        openSettings(line.slice(9).trim());
        return true;
      }
      if (low === "/update" || low === "/updates") {
        openUpdateModal(false);
        return true;
      }
      if (low === "/usage" || low === "/quota") {
        openUsageModal("");
        triggerUsageRefresh(true);
        return true;
      }
      if (low.startsWith("/thread ")) {
        openDetail(`msg:${line.slice(8).trim().toUpperCase()}`);
        return true;
      }
      if (low === "/full") {
        $("btn-full-bodies").click();
        showToast(`Full message bodies: ${state.fullBodies ? "ON" : "OFF"}`, false);
        return true;
      }
      if (low === "/clear") {
        clearAllFiltersAndRender();
        const raw = (state.snap && state.snap.runs && state.snap.runs[state.activeRunAgent]) || [];
        state.runClearedCounts[state.activeRunAgent] = raw.length;
        if (state.snap) renderRuns(state.snap, true);
        showToast("Cleared filters and run view.", false);
        return true;
      }
      if (low === "/find" || low.startsWith("/find ")) {
        const q = line.slice(5).trim();
        state.search = q;
        $("search-input").value = q;
        $("search-clear").hidden = !q;
        if (state.snap) renderFeed(state.snap, true);
        showToast(q ? `Filter search: "${q}"` : "Search filter cleared.", false);
        return true;
      }
      if (low === "/filter" || low.startsWith("/filter ")) {
        const arg = line.slice(7).trim();
        const argLow = arg.toLowerCase();
        if (!arg || argLow === "off" || argLow === "clear" || argLow === "all") {
          resetFilters();
          if (state.snap) renderFeed(state.snap, true);
          showToast("Feed filters cleared.", false);
          return true;
        }
        const agentMap = {};
        for (const l of PARTY_ORDER) {
          const nm = AGENT_STYLE[l] && AGENT_STYLE[l].name;
          if (nm) {
            agentMap[l.toLowerCase()] = nm;
            agentMap[nm.toLowerCase()] = nm;
          }
        }
        const kindMap = { ask: "ask", asks: "ask", open: "open-ask", "open-ask": "open-ask", approve: "approve", approvals: "approve", handoff: "handoff", handoffs: "handoff", mini: "mini", minis: "mini", done: "done", fyi: "fyi" };
        if (agentMap[argLow]) {
          state.filterAgent = agentMap[argLow];
          $("agent-filters").querySelectorAll(".chip").forEach((c) => c.classList.toggle("active", c.dataset.agent === state.filterAgent));
          if (state.snap) renderFeed(state.snap, true);
          showToast(`Filtered by agent: ${state.filterAgent}`, false);
          return true;
        }
        if (kindMap[argLow]) {
          state.filterKind = kindMap[argLow];
          $("kind-filter").value = state.filterKind;
          if (state.snap) renderFeed(state.snap, true);
          showToast(`Filtered by kind: ${state.filterKind}`, false);
          return true;
        }
        const topicClean = arg.replace(/^#/, "");
        const hasTopic = state.snap && state.snap.topics && state.snap.topics.includes(topicClean);
        if (hasTopic) {
          state.filterTopic = topicClean;
          $("topic-filter").value = topicClean;
          renderFeed(state.snap, true);
          showToast(`Filtered by topic: #${topicClean}`, false);
        } else {
          state.search = arg;
          $("search-input").value = arg;
          $("search-clear").hidden = false;
          if (state.snap) renderFeed(state.snap, true);
          showToast(`Filtered feed for: "${arg}"`, false);
        }
        return true;
      }
      return false;
    }

    async function submitMainComposer() {
      if (state.composerSending) return;
      closeComposerSuggest();
      const line = cmdInput.value.trim();
      if (!line) return;
      const files = state.attachments.map(f => f.path);
      const send = $("btn-send");
      state.composerSending = true;
      if (send) { send.disabled = true; send.textContent = "Sending…"; }
      try {
        if (handleLocalSlashCommand(line)) { cmdInput.value = ""; updateComposerMode(); return; }
        const chk = await api().check_reply_needed(line);
        if (chk && chk.needsPicker) { openReplyPicker({ ...chk, draftLine: line, files }); return; }
        // Normal messages are literal text. Only an explicit slash command can chain actions.
        const res = await api().run_command(line, files, true);
        if (res && res.ok) {
          state.cmdHistory.push(line); state.cmdHistIdx = -1;
          if (cmdInput.value.trim() === line) cmdInput.value = "";
          state.attachments = state.attachments.filter(f => !files.includes(f.path));
          renderAttachTray(); updateComposerMode();
        }
        if (res && typeof res.openApprove === "string") {
          if (res.output) showToast(res.output, false);
          openApproveModal(res.openApprove); return;
        }
        if (!res || !res.ok) showToast(res?.output || "Message was not sent. Your draft is still here.", true);
        else if (res.output) showToast(res.output, false);
        refresh(true);
      } catch (error) {
        showToast("Send failed. Your draft is still here. " + String(error?.message || error), true);
      } finally {
        state.composerSending = false;
        if (send) { send.disabled = false; send.textContent = "Send"; }
      }
    }

    $("btn-attach").addEventListener("click", pickAttachments);
    $("composer-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      await submitMainComposer();
    });

    // A failed or cancelled reply keeps the same draft and attachment queue.
    async function sendPickedReply(ids) {
      const p = state.pendingReply;
      if (!p || p.sending) return;
      p.sending = true;
      try {
        const res = await api().send_explicit_reply(p.letter, p.kind, p.text, ids, p.files || []);
        showToast(res.output, !res.ok);
        if (res.ok) {
          if (p.draftLine && cmdInput.value.trim() === p.draftLine) cmdInput.value = "";
          state.attachments = state.attachments.filter(f => !(p.files || []).includes(f.path));
          renderAttachTray(); updateComposerMode();
          $("reply-modal").hidden = true; state.pendingReply = null; refresh(true);
        }
      } catch (error) { showToast("Reply failed. Your draft is still here.", true); }
      finally { p.sending = false; }
    }
    $("btn-reply-close").addEventListener("click", () => {
      const ids = Array.from($("reply-asks-list").querySelectorAll("input:checked")).map(i => i.value);
      sendPickedReply(ids);
    });
    $("btn-reply-none").addEventListener("click", () => sendPickedReply([]));

    // Approve Modal fields & submit
    ["ap-agent", "ap-action", "ap-expiry", "ap-target"].forEach((id) => {
      $(id).addEventListener("input", updateApprovePreview);
      $(id).addEventListener("change", updateApprovePreview);
    });
    $("btn-ap-submit").addEventListener("click", async () => {
      const letter = $("ap-agent").value;
      const action = $("ap-action").value;
      const target = $("ap-target").value.trim();
      const hours = parseInt($("ap-expiry").value, 10) || 24;
      const match = state.approveCtx && letter ? state.approveCtx.matchingAsk[letter] : null;
      const errEl = $("ap-error");
      if (!letter || !action || !target) {
        errEl.textContent = "Please choose one agent, one action, and enter a target.";
        errEl.hidden = false;
        return;
      }
      const res = await api().send_approval(letter, action, target, hours, match ? match.id : null);
      if (!res.ok) {
        errEl.textContent = res.output;
        errEl.hidden = false;
        return;
      }
      $("approve-modal").hidden = true;
      showToast(res.output, false);
      refresh(true);
    });

    // Close modal buttons & backdrop clicks
    document.querySelectorAll("[data-close]").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (btn.dataset.close === "update-modal") state.confirmInstallOpen = false;
        if (btn.dataset.close === "palette-modal") state.paletteOpen = false;
        $(btn.dataset.close).hidden = true;
      });
    });
    document.querySelectorAll(".modal-backdrop").forEach((bd) => {
      bd.addEventListener("click", (e) => {
        if (e.target === bd) {
          if (bd.id === "update-modal") state.confirmInstallOpen = false;
          if (bd.id === "palette-modal") state.paletteOpen = false;
          bd.hidden = true;
        }
      });
    });

    // Keyboard shortcuts
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        state.confirmInstallOpen = false;
        state.paletteOpen = false;
        closeComposerSuggest();
        if (state.inspectorOpen) toggleInspectorDrawer(false);
        document.querySelectorAll(".modal-backdrop").forEach((m) => { m.hidden = true; });
        return;
      }
      if (e.ctrlKey && e.key.toLowerCase() === "p") {
        e.preventDefault();
        if (state.paletteOpen) closePalette();
        else openPalette();
      } else if (e.ctrlKey && e.key.toLowerCase() === "k") {
        e.preventDefault();
        if (state.activeWorkTab !== "conversation") switchWorkTab("conversation");
        $("search-input").focus();
        $("search-input").select();
      } else if (e.key === "F2") {
        e.preventDefault();
        openApproveModal();
      } else if (e.ctrlKey && e.key === ",") {
        e.preventDefault();
        openSettings();
      } else if (e.ctrlKey && e.key.toLowerCase() === "t") {
        e.preventDefault();
        if (state.zenFeed) toggleZenFeed(false);
        setInspectorMode("triage", { openDrawer: true });
        state.activeSideTab = "tasks";
        syncSideTabs();
      } else if (e.ctrlKey && e.key.toLowerCase() === "f") {
        e.preventDefault();
        $("btn-full-bodies").click();
      } else if (!e.ctrlKey && !e.metaKey && !e.altKey && state.activeWorkTab === "work") {
        const tag = e.target && e.target.tagName ? String(e.target.tagName).toUpperCase() : "";
        const inField = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || (e.target && e.target.isContentEditable);
        const anyModalOpen = Array.from(document.querySelectorAll(".modal-backdrop")).some((m) => m && !m.hidden);
        if (!inField && !anyModalOpen) {
          const k = String(e.key || "").toLowerCase();
          if (k === "j") {
            e.preventDefault();
            stepWorkSelection(1);
          } else if (k === "k") {
            e.preventDefault();
            stepWorkSelection(-1);
          } else if (e.key === "Enter" && tag !== "BUTTON" && tag !== "A") {
            e.preventDefault();
            if (state.selectedWorkId) {
              setInspectorMode("item", { openDrawer: true });
              const inspInput = $("insp-composer-input");
              if (inspInput) inspInput.focus();
            }
          }
        }
      }
    });
    // Theme switcher + Appearance preferences
    const themeSel = $("theme-select");
    if (themeSel) {
      themeSel.addEventListener("change", () => {
        applyTheme(themeSel.value, true);
      });
    }
    const enterSel = $("composer-enter-select");
    if (enterSel) enterSel.addEventListener("change", () => applyComposerEnter(enterSel.value));
    const densitySel = $("density-select");
    if (densitySel) {
      densitySel.addEventListener("change", () => {
        applyDensity(densitySel.value, true);
      });
    }
    const richToggle = $("rich-format-toggle");
    if (richToggle) {
      richToggle.addEventListener("change", () => {
        applyRichFormat(richToggle.checked, true);
      });
    }
    const particlesToggle = $("ambient-particles-toggle");
    if (particlesToggle) {
      particlesToggle.addEventListener("change", () => {
        applyAmbientParticles(particlesToggle.checked, true);
      });
    }
    // Refresh & acknowledge visible reads when window becomes visible again (never mark read while minimized)
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden && !window.__STATIC_SNAPSHOT__) {
        refresh(false);
        observeVisibleFeedCards();
        flushVisibleReads();
      }
    });
  }

  const VALID_THEMES = new Set(["mardi_gras", "christmas", "obsidian", "light", "xp"]);
  const THEME_LABELS = {
    mardi_gras: "TurnHub Mardi Gras",
    christmas: "TurnHub Christmas",
    obsidian: "TurnHub Graphite Dark",
    light: "Mica Light",
    xp: "Windows XP Luna",
  };
  const THEME_CATALOG = [
    { id: "mardi_gras", glyph: "⚜", label: "Mardi Gras", desc: "Calm dark surfaces with gold, violet & emerald frame", sw: ["#110D18", "#18131F", "#F2B84B", "#7B3FBF"] },
    { id: "christmas", glyph: "❄", label: "Christmas", desc: "Calm dark surfaces with evergreen pine & gold frame", sw: ["#0E1714", "#18131F", "#F6BB4A", "#1F6B46"] },
    { id: "obsidian", glyph: "☾", label: "Graphite Dark", desc: "Plain dark workspace with crisp blue accent", sw: ["#111318", "#18131F", "#8CBBFF", "#4CD68C"] },
    { id: "light", glyph: "☀", label: "Mica Light", desc: "Calm light surfaces with Windows Mica violet frame", sw: ["#F4F2F7", "#FFFFFF", "#6A3FB5", "#0F6E3C"] },
    { id: "xp", glyph: "⊞", label: "XP Luna", desc: "Nostalgic blue title band over calm light surfaces", sw: ["#F4F2F7", "#FFFFFF", "#2C62B8", "#0F6E3C"] },
  ];

  function renderThemeSwatches(activeId) {
    const grid = $("theme-swatch-grid");
    if (!grid) return;
    grid.innerHTML = THEME_CATALOG.map((th) => {
      const on = th.id === activeId;
      return `
        <button type="button" class="theme-swatch-card${on ? " is-active" : ""}" role="radio" aria-checked="${on ? "true" : "false"}" data-theme-pick="${esc(th.id)}">
          <span class="theme-swatch-preview" style="background:${th.sw[0]}">
            <span class="theme-swatch-bar" style="background:${th.sw[1]}">
              <span class="theme-swatch-dot" style="background:${th.sw[2]}"></span>
              <span class="theme-swatch-dot" style="background:${th.sw[3]}"></span>
            </span>
          </span>
          <span class="theme-swatch-meta">
            <span class="theme-swatch-name">${esc(th.glyph)} ${esc(th.label)}</span>
            <span class="theme-swatch-desc">${esc(th.desc)}</span>
          </span>
        </button>
      `;
    }).join("");
    grid.querySelectorAll("[data-theme-pick]").forEach((btn) => {
      btn.addEventListener("click", () => applyTheme(btn.dataset.themePick, true));
    });
  }

  function applyTheme(theme, notify) {
    const valid = VALID_THEMES.has(theme) ? theme : "mardi_gras";
    document.documentElement.dataset.theme = valid;
    const sel = $("theme-select");
    if (sel && sel.value !== valid) sel.value = valid;
    renderThemeSwatches(valid);
    try { savePref("latchcrew.theme", valid); } catch (_) {}
    if (window.TurnHubAmbient && typeof window.TurnHubAmbient.setTheme === "function") {
      window.TurnHubAmbient.setTheme(valid);
    }
    if (notify) {
      const label = THEME_LABELS[valid] || valid;
      showToast(`Theme: ${label}`, false);
    }
  }

  function applyComposerEnter(value) {
    state.composerEnter = value === "send" ? "send" : "newline";
    savePref("latchcrew.composerEnter", state.composerEnter);
    const select = $("composer-enter-select");
    if (select) select.value = state.composerEnter;
    document.querySelectorAll("[data-composer-key-hint]").forEach(el => {
      el.textContent = state.composerEnter === "send" ? "Enter to send · Shift+Enter for a new line" : "Enter for a new line · Ctrl+Enter to send";
    });
  }

  function initPreferences() {
    let savedDensity = "comfortable";
    let savedRich = true;
    let savedParticles = false;
    let savedSplit = null;
    let savedWorkView = "overview";
    try {
      savedDensity = localStorage.getItem("latchcrew.density") || "comfortable";
      const rf = localStorage.getItem("latchcrew.richFormat");
      if (rf === "0") savedRich = false;
      const ap = localStorage.getItem("latchcrew.ambientParticles");
      if (ap === "1") savedParticles = true;
      const sp = localStorage.getItem("latchcrew.splitPct");
      if (sp) savedSplit = Number(sp);
      if (localStorage.getItem("latchcrew.flowMode") === "conversation") state.flowMode = "conversation";
      const wv = localStorage.getItem("latchcrew.workView");
      if (wv && WORK_VIEW_MODES.includes(wv)) savedWorkView = wv;
    } catch (_) {}
    try { applyComposerEnter(localStorage.getItem("latchcrew.composerEnter")); } catch (_) {}
    for (const id of ["cmd-input", "insp-composer-input", "flow-input"]) {
      if (window.LatchComposer) window.LatchComposer.attach($(id), formatMessageBody, wireRichTextActions);
    }
    applyDensity(savedDensity, false);
    applyRichFormat(savedRich, false);
    applyAmbientParticles(savedParticles, false);
    applyWorkView(savedWorkView, false);
    if (savedSplit != null && Number.isFinite(savedSplit)) applySplitPct(savedSplit, false);
    updateComposerMode();
  }

  function initTheme() {
    if (document.documentElement && document.documentElement.classList) {
      document.documentElement.classList.add("is-booting");
    }
    let saved = "mardi_gras";
    if (window.__STATIC_THEME__) {
      saved = window.__STATIC_THEME__;
    } else {
      try { saved = localStorage.getItem("latchcrew.theme") || localStorage.getItem("agentbus.theme") || "mardi_gras"; } catch (_) {}
    }
    applyTheme(saved, false);
    if (!window.__STATIC_SNAPSHOT__ && document.documentElement && document.documentElement.classList) {
      setTimeout(() => {
        document.documentElement.classList.remove("is-booting");
      }, 60);
    }
  }

  async function boot() {
    // Saved look and feel lives in the bus folder; wait briefly for it so the theme doesn't flash back to default.
    if (window.LatchPrefs) await Promise.race([window.LatchPrefs.load(), new Promise((r) => setTimeout(r, 1500))]);
    initTheme();
    initPreferences();
    renderPartiesChrome();
    wireEvents();
    syncWorkTabs();
    syncInspectorMode();
    syncSideTabs();
    refresh(true);
    openWhatsNew(true).catch(() => {});
    setInterval(() => {
      if (!document.hidden) refresh(false);
    }, 1400);
  }

  // Supports both live pywebview AND static preview mode (when window.__STATIC_SNAPSHOT__ is injected)
  if (window.__STATIC_SNAPSHOT__) {
    initTheme();
    initPreferences();
    wireEvents();
    syncWorkTabs();
    syncInspectorMode();
    syncSideTabs();
    state.snap = window.__STATIC_SNAPSHOT__;
    state.lastMessageFp = snapshotMessageFingerprint(state.snap);
    syncPartiesFromSnapshot(state.snap);
    renderTopbar(state.snap);
    renderUpdater(state.snap);
    renderAgents(state.snap);
    renderNeeds(state.snap);
    renderWorkList(state.snap, true);
    renderWorkInspector(state.snap, true);
    renderTopicSelect(state.snap);
    renderFeed(state.snap, true);
    renderRuns(state.snap);
    renderSideLists(state.snap);
    if (window.LatchFlow) window.LatchFlow.update(state.snap, true);
    if (window.LatchOverview) window.LatchOverview.update(state.snap, true);
  } else if (window.pywebview) {
    boot();
  } else {
    window.addEventListener("pywebviewready", boot);
  }
})();
