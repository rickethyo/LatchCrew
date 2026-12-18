"""Model and effort for each agent CLI: reads and rewrites an agents.json command list. Empty means the CLI's own default."""
import agent_permissions

EFFORTS = {"claude": ["low", "medium", "high", "xhigh", "max"], "codex": ["low", "medium", "high", "xhigh"],
           "agy": ["none", "low", "medium", "high", "xhigh", "max"],
           "copilot": [],   # no effort switch; Copilot reads effortLevel from its own settings.json
           "grok": ["none", "minimal", "low", "medium", "high", "xhigh", "max"]}
MODELS = {"claude": ["opus", "sonnet", "haiku", "fable"], "codex": [], "agy": [], "copilot": [], "grok": []}   # suggestions; any name may be typed
CODEX_EFFORT = "model_reasoning_effort="


def _split(cmd):
    """(command without model and effort switches, model, effort)."""
    who = agent_permissions.provider(cmd)
    kept, found, i = [cmd[0]], {"model": "", "effort": ""}, 1
    while i < len(cmd):
        name, eq, value = cmd[i].partition("=")
        following = cmd[i + 1] if i + 1 < len(cmd) else ""
        key = "model" if name == "--model" or name == "-m" and who in ("codex", "grok") else \
              "effort" if name == "--effort" and who != "codex" else ""
        if key:
            if not eq: value, i = following, i + 1
            found[key] = value
        elif who == "codex" and name in ("-c", "--config") and (value if eq else following).startswith(CODEX_EFFORT):
            found["effort"] = (value if eq else following)[len(CODEX_EFFORT):].strip("\"'")
            if not eq: i += 1
        else: kept.append(cmd[i])
        i += 1
    return kept, found["model"], found["effort"]


def describe(cmd):
    who = agent_permissions.provider(cmd)
    if not who: return {"supported": False}
    _, model, effort = _split(cmd)
    return {"supported": True, "model": model, "effort": effort, "models": MODELS[who], "efforts": EFFORTS[who]}


def apply(cmd, model, effort):
    """A new command with this model and effort; every other argument stays."""
    who = agent_permissions.provider(cmd)
    if not who: raise ValueError("set the model for this program in its command")
    model, effort = str(model or "").strip(), str(effort or "").strip()
    if model.startswith("-") or any(c.isspace() for c in model): raise ValueError("a model name has no spaces")
    if effort and effort not in EFFORTS[who]: raise ValueError("pick an effort level from the list")
    kept = _split(cmd)[0]
    extra = ["--model", model] if model else []
    if effort: extra += ["-c", CODEX_EFFORT + effort] if who == "codex" else ["--effort", effort]
    at = kept.index("exec") + 1 if who == "codex" and "exec" in kept else len(kept)
    return kept[:at] + extra + kept[at:]
