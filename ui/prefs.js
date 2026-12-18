/* LatchCrew look-and-feel preferences that survive restarts and updates.
 *
 * The window runs WebView2 in private mode, so localStorage starts empty every launch and after every
 * reinstall. LatchPrefs keeps localStorage as the quick copy the screens already read, and mirrors every
 * `latchcrew.*` change to <bus>/state/ui-prefs.json through the bridge (get_ui_prefs / save_ui_prefs).
 * Call `await LatchPrefs.load()` before reading any preference at startup.
 */
(function () {
  "use strict";
  const PREFIX = "latchcrew.";
  const pending = {};
  let timer = null;
  let loaded = null;

  function bridge() {
    const api = window.pywebview && window.pywebview.api;
    return api && typeof api.get_ui_prefs === "function" && typeof api.save_ui_prefs === "function" ? api : null;
  }

  function flush() {
    timer = null;
    const api = bridge();
    const changes = Object.assign({}, pending);
    for (const k of Object.keys(pending)) delete pending[k];
    if (!api || !Object.keys(changes).length) return;
    Promise.resolve(api.save_ui_prefs(changes)).catch(() => {});
  }

  function queue(key, value) {
    if (typeof key !== "string" || !key.startsWith(PREFIX)) return;
    pending[key] = value;
    clearTimeout(timer);
    timer = setTimeout(flush, 300);
  }

  function load() {
    if (loaded) return loaded;
    const api = bridge();
    if (!api) { loaded = Promise.resolve({}); return loaded; }
    loaded = Promise.resolve(api.get_ui_prefs()).then((res) => {
      const saved = (res && res.prefs && typeof res.prefs === "object") ? res.prefs : {};
      const toUpload = {};
      try {
        for (const [k, v] of Object.entries(saved)) {
          if (k.startsWith(PREFIX) && typeof v === "string") localStorage.setItem(k, v);
        }
        // Anything only localStorage remembers (older builds) moves into the file once.
        for (let i = 0; i < localStorage.length; i++) {
          const k = localStorage.key(i);
          if (k && k.startsWith(PREFIX) && !(k in saved)) toUpload[k] = localStorage.getItem(k);
        }
      } catch (_) {}
      for (const [k, v] of Object.entries(toUpload)) queue(k, v);
      return saved;
    }).catch(() => ({}));
    return loaded;
  }

  function set(key, value) {
    const text = String(value);
    try { localStorage.setItem(key, text); } catch (_) {}
    queue(key, text);
  }

  function remove(key) {
    try { localStorage.removeItem(key); } catch (_) {}
    queue(key, null);
  }

  function get(key) {
    try { return localStorage.getItem(key); } catch (_) { return null; }
  }

  window.addEventListener("beforeunload", () => { if (timer) { clearTimeout(timer); flush(); } });
  window.LatchPrefs = { load, get, set, remove, flush };
})();
