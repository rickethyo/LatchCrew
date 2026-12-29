/* Shared plain-text Markdown editor. HTML enters previews only through the escaped message renderer. */
(function (root) {
  "use strict";
  function shouldSend(e, mode) {
    return e.key === "Enter" && !e.isComposing && !e.shiftKey && !e.altKey
      && (e.ctrlKey || e.metaKey || mode === "send");
  }
  function format(text, start, end, kind, language = "") {
    const selected = text.slice(start, end);
    let before = "", after = "", body = selected;
    if (kind === "list") {
      body = (selected || "List item").split("\n").map(line => "- " + line).join("\n");
    } else if (kind === "block") {
      const fence = "`".repeat(Math.max(3, ...Array.from(selected.matchAll(/`+/g), m => m[0].length + 1)));
      before = (start && text[start - 1] !== "\n" ? "\n" : "") + fence
        + (/^[a-z0-9_+-]*$/i.test(language) ? language : "") + "\n";
      after = "\n" + fence + (text[end] && text[end] !== "\n" ? "\n" : "");
      body ||= "code";
    } else {
      before = after = { bold: "**", italic: "*", inline: "`" }[kind] || "";
      body ||= kind === "inline" ? "code" : "text";
    }
    return { text: text.slice(0, start) + before + body + after + text.slice(end),
      start: start + before.length, end: start + before.length + body.length };
  }
  const editors = new WeakMap();
  function refresh(input) { editors.get(input)?.(); }
  function attach(input, render, wirePreview = () => {}) {
    if (!input || editors.has(input)) return;
    const doc = input.ownerDocument;
    input.classList.add("message-editor");
    const tools = doc.createElement("div"); tools.className = "composer-tools";
    tools.setAttribute("role", "toolbar"); tools.setAttribute("aria-label", "Message formatting");
    const language = doc.createElement("select"); language.className = "composer-language";
    language.setAttribute("aria-label", "Code block language");
    for (const [value, label] of [["", "Plain text"], ["python", "Python"], ["javascript", "JavaScript"],
      ["json", "JSON"], ["powershell", "PowerShell"], ["sql", "SQL"], ["bash", "Shell"], ["html", "HTML"]]) {
      const option = doc.createElement("option"); option.value = value; option.textContent = label; language.append(option);
    }
    const preview = doc.createElement("div"); preview.className = "composer-preview"; preview.hidden = true;
    preview.setAttribute("role", "region"); preview.setAttribute("aria-label", "Message preview");
    let selection = null;
    for (const event of ["select", "keyup", "mouseup", "blur"]) input.addEventListener(event, () => {
      selection = [input.selectionStart, input.selectionEnd];
    });
    function button(label, title, action) {
      const btn = doc.createElement("button"); btn.type = "button"; btn.className = "composer-tool";
      btn.textContent = label; btn.title = title; btn.setAttribute("aria-label", title);
      btn.addEventListener("mousedown", e => e.preventDefault());
      btn.addEventListener("click", action); tools.append(btn); return btn;
    }
    for (const [kind, label, title] of [["bold", "B", "Bold"], ["italic", "I", "Italic"],
      ["inline", "</>", "Inline code"], ["block", "{ }", "Code block"], ["list", "• List", "Bulleted list"]]) {
      button(label, title, () => {
        const range = selection || [input.selectionStart, input.selectionEnd];
        const result = format(input.value, range[0], range[1], kind, language.value);
        input.value = result.text; input.focus(); input.setSelectionRange(result.start, result.end);
        selection = [result.start, result.end]; input.dispatchEvent(new Event("input", { bubbles: true }));
      });
    }
    tools.append(language);
    let previewed = "";
    function draw() {
      previewed = input.value;
      preview.innerHTML = previewed ? render(previewed) : "<span class=\"composer-empty\">Nothing to preview yet.</span>";
      wirePreview(preview);
    }
    function show(on) {
      preview.hidden = !on; input.hidden = on;
      toggle.textContent = on ? "Edit" : "Preview";
      toggle.title = on ? "Edit message" : "Preview message";
      toggle.setAttribute("aria-label", toggle.title);
      toggle.setAttribute("aria-pressed", String(on));
      if (on) draw();
    }
    const toggle = button("Preview", "Preview message", () => {
      show(preview.hidden);
      if (preview.hidden) input.focus();
    }); toggle.setAttribute("aria-pressed", "false");
    input.after(tools, preview);
    editors.set(input, () => {
      if (preview.hidden) return;
      // The text was sent or cleared: bring the editor back, so there is somewhere to type.
      if (previewed && !input.value) show(false); else draw();
    });
    input.addEventListener("input", () => { selection = null; refresh(input); });
  }
  const api = { shouldSend, format, attach, refresh };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.LatchComposer = api;
})(typeof window !== "undefined" ? window : globalThis);
