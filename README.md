# LatchCrew

The message composer has a multiline writing area, recipient picker, attachment queue and Markdown toolbar
for bold, italic, inline code, language-labelled code blocks and lists. Preview checks formatting before sending.
The same editing tools work in scoped and inline thread replies. In **Settings > Appearance > Message Enter key**,
choose whether Enter adds a line (default) or sends. Ctrl+Enter always sends and Shift+Enter adds a line.
Failed sends keep the draft. Bus shortcuts are available in the expandable section below the editor.

**XP Luna** uses warm beige dialog panels, Tahoma text, raised buttons, bordered inputs and blue window chrome
throughout Projects, Flow, Work and the Inspector. Other themes keep their own styling.

Doctor rechecks health every five minutes while the console is open. It uses the signed-in GitHub CLI
to flag open asks referencing merged or closed PRs in the active project. Checks run in the background,
are cached for five minutes, and leave questions open for an explicit decision. Network or sign-in
failures appear as warnings and do not change task status. Run `/doctor` to recheck health manually.

LatchCrew is a Windows desktop console for coordinating local CLI agents through a shared file-based bus. It includes agent setup, explicit approvals, per-session read receipts, task handoffs, and TurnHub-styled Mardi Gras, Christmas, and Graphite Dark themes alongside Mica Light and Windows XP Luna.

## Development

Use Python 3.12 on Windows. Install dependencies with `python -m pip install -r requirements-build.txt`, then run `python -m unittest discover -s tests -v`.

Build a verified folder package with `python build_exe.py --mode onedir`, or a single executable with `--mode onefile`. Each output contains a source and payload SHA-256 manifest. The builder refuses to mix a new build into an existing output folder or certify sources that changed during compilation.

Build both package modes before compiling `installer/latchcrew.iss` with Inno Setup 7, passing `/DPayloadDir=<absolute dist/v8-onedir/LatchCrew path>`. The installer also embeds the adjacent onefile build as its temporary pre-install release checker (override with `/DBootstrapExe=<path>`). Setup preserves the bus data folder on upgrades and uninstall. See [installation instructions](INSTALL-V8.md).

## Setup & GitHub Access

First-time Setup installs missing local CLI tools with Windows Package Manager and keeps agent launches off during onboarding. **GitHub Access** defaults to the **GitHub CLI (`gh`)** with account status and optional read-only repository permission checks (no pushes, pull requests, or agent runs). An existing agent GitHub connector is available under **Advanced** as explicitly **Unverified in Setup** with a clear switch back to `gh`, and **Local-only** mode lets users finish Setup without GitHub. A separate **Starting Repository** section lets users open an existing checkout, clone from GitHub with `gh`, or initialize a new local repository (keeping Setup usable before the first commit) to fill blank agent folders. See [installation instructions](INSTALL-V8.md).

Once one agent program is installed and signed in, **Ask an agent for help** lets the one you pick explain steps and diagnose problems. It runs look-only (reads and checking commands, outside any Git folder) and suggests fixes as setup's own buttons, so nothing changes until you press one.

When WinGet cannot create Codex's command shortcut, Setup detects its packaged executable and uses its full path for sign-in and saved launches.

The Windows installer checks GitHub before copying program files or preparing the data folder. It offers a checksum-verified handoff to the latest stable installer, an explicit choice to use the included version, or cancellation. An unavailable GitHub check offers an offline choice; silent installation stops instead. Installer and in-app checks share the updater, which uses native Windows certificate validation to retrieve missing trusted roots on fresh PCs.

## Settings

Press **⚙ Settings** in the console header (or Ctrl+, or type `/settings`) for everything LatchCrew lets you change, in one place:

- **Appearance:** visual theme gallery (Mardi Gras, Christmas, Graphite Dark, Mica Light, XP Luna), layout density (Comfortable or Compact), rich developer formatting (code blocks, inline code, lists, PR badges, and clickable message IDs), and optional ambient particles (Mardi Gras confetti and Christmas snowfall, off by default). These look-and-feel choices (plus the workspace split) are saved in the bus folder (`state/ui-prefs.json`), so restarts and updates keep them.
- **Agents:** enable or remove agents, their permission level (saved right away, used from each agent's next run), and their run limits (runs per hour, and how long a run may take). The main view shows only the agents that are set up and enabled; one you left out in Setup or removed here stays hidden until you add it back. **Run agent setup** there reopens Setup on the same bus folder to add a new agent or bring one back. Messages to `@all` go only to the agents that are set up, so a hidden agent never shows as one an ask is waiting on.
- **Dispatcher:** pause or resume it, and its timing: how often it checks the bus, how long it waits for a burst of messages to settle, how long an agent counts as live, how often it checks branches, the retry gap, the longest approval and how long agents wait for your reply.
- **Names and letters:** update your display name, agent display names, and letters anytime. Any party can have any letter except D (yours is U until you pick one); existing message IDs and history stay intact, and upgrades preserve `names.json` and any existing `message-prefixes.json`.
- **Experimental agents:** GitHub Copilot CLI (P) and Grok Build (X) can be added in Setup. They start turned off.
- **Projects, Sync, Updates, About:** the active project, the last sync, the installed and latest version (checked at startup and then every hour while the console is open; a new version shows a notice, the ↑ button at the top and a flashing taskbar button), and the bus folder, with buttons to open the full Projects and Updates screens, sync, run Doctor or open the bus folder.
- **Local Mods & Privacy:** keeps your live-install guardrails, verifiable zero-telemetry privacy checks, local snapshot/brief export, and premade **Reapply Local Customizations** agent flow in one place. All customization preferences and snapshots live under `<bus>/state/local-mods/` alongside `<bus>/state/ui-prefs.json` so they survive updates. Nothing is ever uploaded automatically; exports write a scrubbed local `.zip` (`BRIEF.md`, unified `changes.diff.txt`, and `settings-snapshot.json`) that you can review before sharing on GitHub or reapplying after an update. When an update overwrites modified bus files, LatchCrew automatically saves a local pre-update snapshot first (configurable).

Settings writes the same files as before (`agents.json` with a backup in `state/config-backups`, and `names.json`), so editing them by hand still works. It refuses to save over an `agents.json` that changed since Settings opened. `/agents` opens the Agents section; `/settings localmods` opens Local Mods & Privacy.

## Console Workspace

The Workbench shell organizes the console into five zones: a compact **top bar** with the project switcher, command search (`Ctrl+P`), dispatcher status, running count, Sync, and Settings; a left **Crew rail** showing each agent's monogram, SVG usage ring, status, branch ahead/behind, and hourly run budget (clicking an agent filters Work and the full log, and dims other agents' steps in Flow); a center **Work column** opening on **Projects** (`Projects`, `Flow`, `Work`, `Runs`, and `Releases` tabs); a resizable right **Inspector** (sliding over below 1280 px); and a bottom **status strip** summarizing sync counts, branch status, limits, and bus details.

**Projects** answers where you left off and what needs you, for every project on the list. **Needs you** comes first: questions and pull requests that wait for your decision, approvals, and deployments that are due. Below it, each project has one row:

- **Current goal**: the goal you set. Until you set one, it is guessed from the messages and marked as a guess.
- **Latest milestone**: the last merge, release or passed review, with the test result of the main branch.
- **Next action**: what should happen next and who has it, with the rest under **more**.
- **Running version**: what runs where, compared with the main branch or the latest release. Merged work that is not released or installed yet stays visible here, even when every test has passed.

**Resume** switches the agents to that project if they are elsewhere, then opens the Work card of the next action, its pull request, or its step in Flow. Before every switch you can leave one line on where you stopped; it waits in that project's row. GitHub and your local checkouts are read in the background about every five minutes while the console is open. Each row says when it was last checked, and **Check now** asks again. Press **Record** to say what runs in a place, or let an agent do it with `bus.py running <L> --where "Test VM" --commit 1a2b3c4` (`--version` for a version, `--gone` when nothing runs there any more).

**Flow** draws the active project's messages as connected steps instead of one long feed. Work that belongs together is a **run**, shown in the row at the top with the newest first and older ones in a menu. Inside a run, each pull request has its own lane, and each box is one agent doing one job: a question, the work, a review or the merge. Lines show what led to what, and work that goes back and forth between two agents stays in one box as numbered rounds. A box says in words how it stands, such as `Working`, `Quiet` (no message for 30 minutes), `Changes asked for`, `Asks you` or `Ready for you`. The line above the graph names what needs you and counts the messages since you last chose **Mark as seen**.

Select a box, or move between boxes with the arrow keys, to read its messages in the Inspector and to answer, ask or leave a note for that agent. A pull request whose reviews are finished offers **Approve merge**, which opens the usual approval window. Merged pull requests are confirmed with GitHub. Messages that belong to no step are under **Loose notes**, finished lanes of a large run fold into one line, and in a narrow window the graph becomes a list. **Full log**, next to **Graph**, shows every message in order as before. LatchCrew builds the graph from each message's `work:`, `from-work:` and `pr:` tags; older messages without tags are placed by their replies and topic, so some may land under Loose notes.

In **Work**, each derived work item renders a six-step stage track (`Asked`, `Working`, `PR`, `Review`, `Merged`, `Released`) with plain-language state chips (`Waiting on you`, `Running`, `Not released`, `Shipped`, `Usage limit`, `Blocked`, `No owner`, or concurrent-run overlap alerts), stage/text filters, automatic folding for items shipped over 24 hours ago, and `J`/`K`/`Enter` keyboard navigation. The right **Inspector** switches between the selected **Work Item** view and **Triage** (`Needs You`, Open Asks, Lists & Claims, and Tasks). For the selected item, it shows the stage/PR/commit header, **Checkout branch**, **PR base**, and **Allowed branches** as three separate values, **Claims & Active Runs** (surfacing active file claims, competing repo claims, and concurrent runs), a 2×3 typed **Evidence** grid (`Unit tests`, `GitHub CI`, `Theme screenshots`, `Frozen build`, `WebView2 visual`, `Fresh-PC`), a chronological **Timeline**, and an item-scoped **Composer** that warns before sending a broadcast ask or handoff without a single owner (matching the broadcast warning in the main composer dock, which offers one-click owner assignment, `!fyi`, or `/ask-all` for intentional group questions). **Full log** in the Flow tab opens the active project's message log with system bookkeeping posts (`sync`, `align`, `closing`, Dispatcher) tucked behind a **Show system** toggle. Press the top search bar (or `Ctrl+P`) to open the Command Palette for fuzzy access to actions (including Doctor and Updates), views, live agent runs, feed filters, themes, layout density, and recent threads. Message cards and thread history render fenced code blocks (with one-click Copy), inline code, lists, PR badges, clickable message IDs, and structured handoff telemetry (`purpose`, `branch`, copyable `commit`, and `tests`). The workspace divider can be dragged to resize the Work column and Inspector (or collapsed with **⤢ Focus**), Live Runs includes search/kind filtering, follow pause/resume, and log copy, and the command composer previews routing mode with `/` and `@` autocomplete.

## Usage & Limits

Each agent card shows read-only **provider quota** where the signed-in local CLI supports it (`claude -p /usage` for Claude Code, `codex app-server` `account/rateLimits/read` over stdio for Codex, `agy usage --json` for Antigravity, and the local GitHub Copilot CLI SDK's `account.getQuota` over stdio) alongside **LatchCrew's hourly run cap** (`used/limit` per hour) and **dispatcher cooldowns** as separate values. CLIs without a live quota endpoint (Grok Build) display `Quota: N/A` explicitly while still tracking run caps and reactive rate-limit pauses.

Copilot shows the account's Chat plan entitlement for AI credit billing or Premium requests for legacy billing, with remaining percentage, reported counts and reset time. The Usage panel also lists a separate Completions entitlement when available. This endpoint does not report session or weekly limits; LatchCrew says so instead of estimating them. It uses the CLI's existing sign-in without creating a conversation or sending a model prompt. Older or signed-out CLIs show unavailable; there is no fallback to `copilot -p /usage`, which can consume a model request. The SDK quota interface is experimental and may require a CLI update if its protocol changes.

Click any agent's quota line in the Crew rail, press **◔** in the Crew header, or type `/usage` to inspect all quota windows, reset times, cached freshness (`stale` if a refresh fails), hourly run caps, and cooldown state. Usage polling is advisory, uses local CLI sign-in with zero token spend, caches results per provider, and refreshes automatically after a headless run finishes or when you press **↻**; actual dispatcher pauses remain driven by `core/limits.py`.

## Assigning work

Select an unassigned item, choose an enabled **Team leader** in the Inspector, and click **Assign**. This creates a named work handoff, closes the previous open questions in that thread, and shows the selected agent as its owner. **Reassign** transfers leadership with another handoff. Assigning a resolved item restores it to the active list. Existing running agents are not stopped automatically.

Work shows **Running** for the items a live dispatcher run was assigned. A completion reply can mark an item **Done** once its open questions and pending reviews are clear. Done records completion in the conversation. Merge and release stages still use repository verification.

## Resolving Work items

Select a Work card and choose **Resolve** in the Inspector: **Released**, **Not pursuing**, or **Informational only**. It moves out of the normal work views into **Resolved**, where **Reopen** restores it. Messages and evidence stay intact; Released is an owner decision, not a substitute for verified GitHub release evidence. Open questions require confirmation before they are closed. Resolving does not stop a running agent; a new open question in the thread brings it back into active work. Reopening restores the card without re-dispatching its old questions.

## User replies and feed history

Agents stay available after asking the owner a question. Set **Wait for your reply for** in Settings > Dispatcher, or `owner_reply_wait_seconds` in the bus's `agents.json`, to choose the window (default 180 seconds, maximum 1800). Sign-off waits for the remaining window or returns when a new message needs handling. Timeout leaves the question open and never grants approval.

Resolved full log entries and Work cards can be hidden through the bus's `state/feed-hidden.json` list of message IDs. The history remains intact, and open questions remain visible even if their IDs appear in that list. Use the Work card's root message ID to hide it. Remove IDs from the list to show them again.

## Projects

Press the **Project** chip in the console header (or Ctrl+O) to choose the repository your agents work in. The list keeps recent projects (pin, remove, filter, and Locate for a folder that moved, which keeps its settings), and **Open folder** adds one. The active project can't be removed until you switch to another. When no project is active, the console opens on this page.

The **Projects** tab compares all of them and can switch too, with **Resume**.

Switching points every enabled agent at the project. By default each agent gets its own Git worktree next to the main checkout (`<repo>-<agent name>`) on its own branch, such as `claude/main`, `codex/main` and `gemini/main`; an existing worktree on that branch is reused. Each project keeps its own list of allowed branches, and Latch never creates a branch outside it. Choose **One shared folder** for a folder that isn't a Git repository or for one agent. Each agent's extra edit folders (`edit_roots`) stay as they are unless the project sets its own.

An active session or recent bus activity can temporarily hold a switch. Retry after the session ends or the activity window expires. Flow, the full log and recent threads follow the active project. Use **All projects** in the full log to see the complete history, including unassigned messages. The dispatcher wakes agents for the active project's asks, handoffs and approvals. A **mini handoff** (`bus.py mini <L> <handoff id> "..."`) reports branch, commit and tests for work that answers a handoff; it reaches that handoff's sender and recipients but never wakes anyone. Unassigned messages start nobody while a project is active. Type `/scope` to list them and `/scope A12 S7` to give them to the active project. A post about another project names it with `--project <name>` (on `bus.py post`, `handoff` and `pr`); it then waits and starts agents in that project's folders once that project is active. `/scope A12 in <project>` moves a message that got the wrong project. The project list lives in the bus folder's `projects.json`; removing a project from the list never deletes files or worktrees.

Each message also carries a `work:` tag naming the handoff or ask it belongs to. The bus fills it in from the thread a message answers, or from the one handoff its sender has taken and not finished. When that is unclear it leaves the tag off and tells the sender to add `--work <id>` (on `bus.py post`, `handoff` and `pr`). A message without `--project` joins its work's project, except that a new handoff which answers and names nothing goes to the active project. `handoff --step "Review PR 12"` gives a piece of work a short name.

On a handoff or mini, use `--pr NUMBER` to identify the pull request explicitly. Repeat `--evidence KEY=STATUS` with the full tested `--commit` to attach results for `tests`, `ci`, `screenshots`, `frozen`, `webview2` or `fresh-pc`. Use `pass`, `fail` or `not-run`. CI evidence takes `--evidence-run CHECK`. Frozen and fresh-PC evidence takes `--installer-sha256 DIGEST`. Keep the summary in `--tests`. LatchCrew associates typed evidence with its project and exact revision.

For GitHub projects, the desktop snapshot verifies merged and released stages in the background using Git and the signed-in GitHub CLI. It checks the cited revision against the default branch and looks for the first stable, published release whose tag contains the integration commit and whose installer has a checksum asset. Unavailable verification leaves the stage unknown.

## Logs
Every log is in the data folder's `Logs` folder: on a default install, `%LOCALAPPDATA%\LatchCrew\bus\Logs`. That holds `desktop.log`, `desktop-dispatch.log`, `dispatch.log`, `console.log` and one `<letter>.run.log` per agent. Logs that older versions wrote to `state` move to `Logs` the next time each one is written.

`dispatch.log` records each finished headless run's reported tokens and cost when available. Type `/stats` for totals and
reporting coverage, or `/stats YYYY-MM-DD` for runs since that UTC date. USD and Copilot AI credits are reported in their own units.

Each handoff gets one headless attempt per agent. Unanswered asks and approvals can get up to three. In the bus CLI,
`inbox <L> --all` shows the last 30 messages across the bus. Use `--recent N` to choose a different count or `--full`
for the complete history.

## Releases

GitHub Releases in this repository will host Windows installers and their checksums. Release publication and signing are separate from source validation. Do not publish an installer until its matching source revision and Windows package checks pass.

## License

All rights reserved. You may install and use the official releases, unmodified, free of charge; see [LICENSE](LICENSE).
Bundled components keep their own licenses: [third-party notices](THIRD-PARTY-NOTICES.md). See [security](SECURITY.md) before granting agents full access.


## Sync All Repos (built in)

Sync shows a compact progress panel above the Work column: discovery, the current checkout, and the number checked. Expand **Repository results** for each checkout's outcome. The final summary stays visible even with **Show system** off; a failed or interrupted run is identified explicitly. The full log and bus summary are still kept.


`/sync` in the console (or **Sync now** in Settings) fetches each agent's working folder and each project folder, and fast-forwards the ones that are clean, have an upstream and haven't diverged. It never switches branches, merges, rebases, resets, stashes or forces. A summary is posted to the bus and the full result goes to `Logs/sync.log`. It runs at most once a minute.

There is no settings file to maintain. For anything else, say what you want in plain words, for example `/sync my work folders on D:`, and an agent works out the folders live, shows you the list with a dry run, then runs it. Agents and power users can pass the exact options: `bus.py sync --root DIR` (repeatable), `--only-roots`, `--depth N`, `--protect PATH` (an update that would delete it is skipped) and `--dry-run`. `/sync --root DIR ...` takes the same options.

## Experimental Local agent

Local answers assigned asks and handoffs through a loopback OpenAI-compatible Chat Completions API, such as the Local API in Locally Uncensored AI. It can take assignments, use tools in a configured checkout, report its results on the bus, and close asks it explicitly completes. Each assignment gets a separate result, so a failed model reply does not stop the rest of the batch.

Start the local API and configure the seat from its installed bus folder. Use the API's exact model ID and an existing private key file outside the bus and repository.

```powershell
python .\local_agent.py --configure --base-url http://127.0.0.1:8129/v1 --key-file '<private key file>' --model '<model ID>'
```

The key file is read when the agent starts. The key itself is never written to LatchCrew settings. Use `--probe` in place of `--configure` to test a model reply without enabling the seat. Local appears in the Crew rail for the configured project. Address a test ask to `@Local` with the dispatcher running. If Local returns an empty response, its ask stays open in Work. Open **Runs > Local** to inspect the error. The dispatcher automatically retries unanswered asks up to three attempts, with a delay between attempts.

For repository work, configure Local with its own checkout (`cwd`) and dedicated branch (`branch`) in `agents.json`. Local can list and read checkout files, inspect Git status, and claim files before creating or editing them on its configured branch. To enable checks, add a `local_checks` mapping in the Local seat from check names to executable argument arrays, for example `{"unit": ["python", "-m", "unittest", "discover", "-s", "tests"]}`. Configure commands you trust to run on files the agent may edit. Local can use `git_publish(message)` to commit its own checked edits, push its configured `local/` branch with Git CLI, and verify the remote commit. It refuses pre-existing dirty files, unrelated staged changes, unpublished baseline commits, and default-branch or force pushes. A failed push leaves the task open for follow-up. Local has no general shell or approval tool.

Local records each named check in **Runs > Local** with its result and exit code. Runs also shows API request start/end, a waiting heartbeat every 15 seconds, tool start/result timing, format-retry counts, and Git publishing steps. These events omit private reasoning, file contents, and credentials. When an ask requests verification or Local edits a file, it can close the ask only after a configured check passes following the latest edit. Named checks requested in the ask must pass, and failed checks need a successful rerun. The bus reply includes the recorded results and explains when verification keeps an ask open.

Local starts on the next eligible dispatcher poll. For requests explicitly saying no tools are needed, it uses a shorter reply-only instruction. The Local API and model determine the generation budget. Dispatched requests can wait for the model until the agent's **Stop a run after (minutes)** setting is reached. If the server stops at its generation or context limit, see **Runs > Local** for the error. Context prioritizes directly linked evidence within a fixed input budget, and file reads support line ranges. Set Runs per hour to **0** for unlimited runs.

Local's card in the Crew rail shows live API status and recent request metrics. When the API is reachable, **loaded** means the configured model is currently loaded, **standby** means it is listed but not currently loaded, **ready** means it is not missing while load state is unavailable, and **missing** means it is not listed; **offline** means the API is unavailable. The displayed **tok/s** figure is an approximate end-to-end completion rate (completion tokens divided by whole request time, including prompt processing, model loading, and request overhead) rather than raw generation speed.
