"""What changed in each LatchCrew release, shown once after an update and any time from Settings > About.

Add an entry at the top for every release. Keep each line short and written for the person using the app.
"""
import json
from pathlib import Path

CHANGES = (
    ("11.1.1", (
        'Preview hides the writing box, and the box comes back after you send.',
        'Answer in Flow works for questions an agent asked outside a handoff, and the step shows who asked.',
        'The dispatcher no longer fails to start when its old lock file is briefly in use.',
        "Replies still find an agent's open questions after you rename that agent.",
    )),
    ("11.1.0", (
        'The message box has room for several lines, a recipient picker, formatting buttons, code blocks and a preview. Work and Flow replies use the same editor.',
        'Enter now adds a line and Ctrl+Enter sends. To send with Enter, change Message Enter key in Settings > Appearance.',
        'A message that fails to send keeps its text and attachments, and pasted code is never run as bus commands.',
    )),
    ("11.0.2", (
        'Restores XP Luna with beige panels, Tahoma text, raised buttons and classic Windows-style tabs throughout the workspace.',
    )),
    ("11.0.1", (
        'Doctor rechecks health every five minutes while LatchCrew is open.',
        'Open asks referencing merged or closed pull requests are flagged for review using GitHub CLI, with cached checks and clear offline warnings.',
    )),
    ("11.0.0", (
        'LatchCrew opens on a new Projects tab. Each project has one row with its goal, latest milestone, next action and running version.',
        'Needs you lists the decisions, approvals and deployments from every project that wait for you.',
        'Each row shows how far the newest work got: merged, tested, released and running. A version that is behind is named.',
        'Resume opens the pull request or work a project is waiting on. You can leave a one-line note when you switch projects.',
        "The Flow tab replaces Conversation. It shows a project's work as connected steps, and Full log there still has every message.",
    )),
    ("10.5.0", (
        "Each agent message is tagged with the work it belongs to, taken from the thread it answers or the sender's open handoff.",
        'When the work is unclear, the message stays untagged and the agent is asked to name it.',
        "Progress notes stay in their work's project after you switch projects.",
        'Handoffs can carry a short step name.',
    )),
    ("10.4.4", (
        'The running badge disappears when the last agent finishes.',
        'Conversation and Recent Threads follow the active project. All projects shows the full message history.',
        'Project switching explains when recent bus activity or an active session is holding the switch.',
    )),
    ("10.4.3", (
        'Local can commit and push its checked edits with Git CLI and verify the remote branch.',
        'Local Runs shows API waiting, tool activity, checks and Git publishing progress.',
        'Local reuses unchanged reads and valid checks, detects repetition, and handles Windows line endings.',
    )),
    ("10.4.2", (
        'Local retries when its model returns a malformed reply, and names its configured model correctly.',
        'Sending messages stays fast as your message history grows.',
        'Text after ; or && in a message stays in that message unless a command follows it.',
        'Posting recovers after a crash leaves a damaged lock file, and Doctor lists leftover locks.',
        'A damaged project list is reported instead of being replaced with an empty one.',
        'The Work tab counts only active items and shows only messages that belong to the selected item.',
        'Branch checks work in repositories whose main branch is master, and Local can read Git status again.',
    )),
    ("10.4.0", (
        'The Work tab shows completed items, the responsible agent, and live status for the agents working on each item.',
        'Agent messages that cite a Work item now appear as follow-ups in that item.',
        'Local sends less conversation history and avoids repeating file edits in model requests.',
        'After updates to main, GitHub automatically advances agent branches that have no changes of their own.',
    )),
    ("10.3.5", (
        'Local tasks can continue beyond 12 tool calls until completion, cancellation, or the configured run timeout.',
        'Agent running indicators now check whether the logged process is still alive.',
    )),
    ("10.3.4", (
        "Switching projects now creates branches and worktrees for agents the project doesn't have one for yet.",
        "Tests no longer depend on the caller's agent and git environment.",
    )),
    ("10.3.3", (
        'Local requests use the model generation budget and configured run timeout; incomplete server-stopped replies stay open.',
        'Agent sign-off requires pushing completed changes and verifying the remote commit, with explicit handoff when blocked.',
        'Clarified Local model status and approximate request speed metrics.',
    )),
    ("10.3.2", (
        'The Local Crew card shows API model status, measured token and timing stats, and unlimited run caps.',
        'Local records check outcomes and requires passing post-edit verification before closing verified work.',
        'Local starts sooner, sends bounded thread context, and keeps thinking enabled.',
        'A run cap of zero allows unlimited runs. Headless agents get clearer reminders to read bus updates.',
    )),
    ("10.3.1", (
        'Local can claim and edit files in its configured checkout, run named checks, and close asks it completes.',
    )),
    ("10.3.0", (
        'Add an experimental Local agent for a local OpenAI-compatible API.',
        'Headless agents see assigned work separately from owner context, follow nested replies, and have clearer sign-off steps.',
    )),
    ("10.2.2", (
        'Sync shows visible progress and keeps a summary with expandable results for every repository.',
        'Resolve Work items as Released, Not pursuing or Informational, and reopen them from the Resolved view.',
        'Assign or reassign a team leader directly from the Work Inspector.',
        'Inspect local installation changes, save a local snapshot and brief, and ask an agent to help reapply compatible customizations after an update.',
    )),
    ("10.2.1", (
        'Resolved requests hidden from Conversation also disappear from Work, while open questions and all message history stay available.',
    )),
    ("10.2.0", (
        "LatchCrew checks for an update about once an hour while it's open and lets you know when one is ready.",
        'Your theme and look settings are kept across updates and reinstalls.',
        'Review status follows actual review replies, Reply actions open the right Work thread, and claims link only to work in the same repository.',
    )),
    ("10.1.2", (
        'Agents that keep working through an update stay marked as running after the dispatcher restarts.',
    )),
    ("10.1.1", (
        'Sync no longer needs a settings file: type /sync and say in plain words what else to include, and an agent works out the folders and shows you the list first.',
        '/sync also takes exact options: --root, --only-roots, --depth, --protect and --dry-run.',
    )),
    ("10.1.0", (
        'Sync All Repos is now built in: /sync (or Settings > Sync now) updates every agent checkout and project folder, and posts a summary. Extra folders go in sync.json.',
        'Agents find tools you install while LatchCrew is running (such as the GitHub CLI) without a restart.',
        'Doctor checks that the GitHub CLI is signed in and has the permissions pull requests need.',
        'Agent runs are told their checkout branch and which branch pull requests go to.',
        'A dispatcher lock left behind by a crash or reboot is no longer mistaken for a running dispatcher.',
    )),
    ("10.0.0", (
        'A new Workbench layout: a crew rail, a Work column with Work, Conversation, Runs and Releases tabs, and an Inspector for what needs you.',
        'Work items now track six stages, including merged and released, and handoffs carry typed evidence such as tests and commits.',
        'Responsive Inspector controls below 1280 px, plus a calmer theme and a command palette (Ctrl+P).',
    )),
    ("9.3.0", (
        'A calmer look: shared colours for dark and light themes, new agent colours, and a check that text stays readable in every theme.',
        'Confetti and snow are off by default; turn them on in Settings > Appearance.',
        "Agents use less usage per run: they read recent messages instead of the whole bus, and each run's usage is logged.",
        'A handoff an agent ran on without taking is no longer retried over and over.',
        'Work items and branch status are added to the console data, ready for the new Work view.',
    )),
    ("9.2.4", (
        'Messages show code blocks, lists, links and clickable message IDs, with a toggle in Settings > Appearance.',
        'Handoffs show their branch, commit and test results as badges.',
        'Press Ctrl+P for a command palette of actions, tabs, themes and recent threads.',
        'Live runs can be searched and filtered, and the composer suggests commands and @names as you type.',
        'Resizable feed and inspector, a Focus mode, compact density and a theme gallery.',
    )),
    ("9.2.3", (
        'Usage meters say how much is left, lead with the 5-hour window, and show the lowest other window beside it in amber or red as it runs low.',
        'Doctor and Needs you no longer show agents you removed or turned off.',
    )),
    ("9.2.2", (
        'GitHub Copilot agent cards now show account usage quota (Chat or Premium requests, plus Completions and reset times in the Usage view) from the local CLI.',
    )),
    ("9.2.1", (
        'Claude agent cards now show live usage quota (5-hour session, weekly limits, and reset times) in the card meter and Usage view.',
    )),
    ("9.2.0", (
        'Codex and Antigravity agent cards show how much usage quota is left and when it resets. See details with ◔ Usage or /usage.',
        'Hourly run caps and cooldowns now show on each agent card, separate from quota.',
        'Console polish across all themes: steadier agent cards, clearer keyboard focus and reduced-motion support.',
        'Worktrees beside an Include checkout are named after the parent project.',
        "A dispatcher run signs off only the asks it was given, so agents don't pick up old, unrelated work.",
    )),
    ("9.1.1", (
        'Setup shows which agent CLIs are signed in and checks again when their sign-in window closes.',
        'Open agent Setup from Settings and reuse or create a worktree when adding an agent back.',
        'Preview a diagnostics bundle in Settings and save a copy with sensitive details removed.',
        'Setup separates required programs from optional tools.',
    )),
    ("9.1.0", (
        "Setup can install and sign in the GitHub CLI, and check that your agents can reach your repository.",
        "Setup has a GitHub Access card and helps you pick a starting repository: open, clone or create one.",
        "Stuck in setup? Ask an agent for help from the button at the bottom left (it only looks, never changes).",
        "GitHub Copilot and Grok can join as experimental agents, and every crew member can use any free letter.",
        "The installer checks GitHub for a newer version before it installs, and downloads use Windows' own trust store.",
        "Codex works right after a fresh install, even when WinGet doesn't create its command.",
        "An @all ask waits only on agents that are set up.",
        "Run-limit changes in Settings save even when a turned-off agent has no folder.",
        "Setup's summary and checklist moved to the left, with polish across all themes.",
    )),
    ("9.0.0", (
        "What's new: this window opens once after each update. Find it again any time under Settings > About.",
        "Your messages are numbered with a letter from your name (Mia: M1, M2). Buses that already use R keep it.",
        "Agents may run headless up to 12 times an hour by default (was 4). Change it under Settings > Agents.",
        "The main view hides agents that aren't set up.",
        "Setup finds Python and Codex right after installing them, and says when an install fails.",
        "A message can name its own project (--project on post, /scope in the console).",
        "Every log now goes to one Logs folder in the data folder.",
        "Releases are built locally and carry a SHA-256 checksum.",
    )),
    ("8.7.0", (
        "A Settings menu (⚙ or Ctrl+,) gathers theme, agents, dispatcher timing, names, projects, sync and updates.",
        "Setup checks for a newer LatchCrew when it opens.",
    )),
)
SEEN_FILE = ("state", "whats-new.json")


def _version(text):
    try:
        return tuple(int(x) for x in str(text).split("."))
    except ValueError:
        return ()


def entries():
    return [{"version": v, "items": list(items)} for v, items in CHANGES]


def _seen_path(bus_dir):
    return Path(bus_dir).joinpath(*SEEN_FILE)


def _has_history(bus_dir):
    """A bus that already has messages was in use before this version, so this start follows an update."""
    msgs = Path(bus_dir) / "msgs"
    return msgs.is_dir() and any(p.suffix == ".md" for p in msgs.iterdir())


def status(bus_dir, version):
    """What the console needs: the notes, and whether to open them now (once per version, after an update)."""
    try:
        seen = json.loads(_seen_path(bus_dir).read_text(encoding="utf-8")).get("seen")
    except (OSError, ValueError, AttributeError):
        seen = None
    if seen is None:
        show = _has_history(bus_dir)   # a brand-new bus is a fresh install, not an update
    else:
        show = _version(seen) < _version(version)
    return {"ok": True, "version": version, "show": bool(show) and any(v == version for v, _ in CHANGES),
            "entries": entries()}


def mark_seen(bus_dir, version):
    path = _seen_path(bus_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"seen": version}) + "\n", encoding="utf-8")
    tmp.replace(path)
    return {"ok": True}
