# Installing LatchCrew

1. Double-click **LatchCrew-v8-Setup.exe**. No administrator password is needed. Windows may warn about an unrecognized
   app because the installer is not code-signed.
   Before installing program files or preparing your data folder, it checks GitHub for a newer stable release.
   Choose **Yes** to download the latest installer, verify its SHA-256 and switch to it; **No** installs the included
   version, and **Cancel** stops. If GitHub is unavailable, you can explicitly continue offline or cancel.
   Silent installs stop if a newer version is found or the check fails. The check needs no Python, Git or GitHub sign-in.
   Windows HTTPS uses native certificate validation, including automatic retrieval of missing trusted roots on fresh PCs.
2. Keep the suggested folders unless you have a reason to change them.
3. Enter your display name: one word, for example your first name. Agents address you by it, and your bus messages are numbered with a letter from it (Mia: M1, M2). Agents run headless at most 12 times an hour each by default; change it under **⚙ Settings > Agents**.
4. Finish the install with **Set up your agents** ticked. Setup first checks GitHub for a newer LatchCrew. If there is
   one, choose **Download update**, then **Install now**: setup closes and the newer installer runs; finish it and setup opens again.
   **Continue with this version** skips it. Without an internet connection setup carries on as normal.
5. Under **Programs on This PC**, install everything under **Required** and **Sign in** to each agent you use. Python, Git
   and the GitHub CLI are required, and so are the agents until one is installed; the other agents then move to
   **Optional**. Experimental agents are always optional. Each agent row shows **✓ Signed in** once it is signed in (checked with the
   program's own status command, such as `codex login status`, `agy login --status` or `gh auth status`, or by whether
   its saved sign-in exists), and the button becomes **Re-sign in**. Setup checks again when a sign-in window closes and
   when you press **Check again**.
   Once one agent program is installed and signed in, **✦ Ask an agent for help** (bottom left) lets that agent explain any step, diagnose a failed install, or check your settings. You pick which one program helps, and only one answers at a time. It runs look-only, outside any Git folder: it can read and run checking commands such as `where`, `--version` or `gh auth status`, but it cannot install or change anything. Fixes it suggests appear as setup's own **Install** / **Sign in** buttons or as commands to copy, and run only when you press or run them. It sees your question, what the setup window shows, which programs are found, your PATH and the end of the latest winget log, and sends them to that agent's service.
6. Under **GitHub Access (Optional)**, choose how agents work with GitHub pull requests and repositories:
   - **GitHub CLI (`gh`) (Recommended):** the default path on Windows. Setup checks whether `gh` is installed and signed in, lets you **Install** or **Sign in** (`gh auth login`), shows your signed-in account, and offers an optional **read-only** repository access check (`owner/repo`) that reports read access and write permission without pushing, opening a PR, or launching any agent.
   - **Local-only (Skip GitHub):** skip GitHub setup completely and work in local folders. GitHub status never blocks finishing Setup.
   - **Advanced: Existing GitHub Connector:** available under the advanced drawer if an agent CLI already has its own GitHub connector. Because Setup never launches agents or mutates remote repositories, connector status is explicitly shown as **Unverified in Setup** (a readable Git remote does not prove connector write access), with a one-click option to switch back to `gh`.
7. If you don't have a local repository yet, use **Starting Repository** to **Open existing** checkout, **Clone from GitHub** (using `gh` after checking read access), or **Create local repo** (initializes `main` without inventing a Git commit identity) and fill blank agent folders. A brand-new local repository with no commits yet keeps Setup usable; add your first commit before creating linked agent worktrees. Then add your agents and give each a name, a folder and a permission level. Per-agent **Create folder** is still available too. You can update display names and message letters later from **⚙ Settings** in the console without breaking existing message IDs.

After setup, pick the repository your agents work in from the **Project** chip in the console header. It sets each
agent's folder for you (its own Git worktree by default), so you don't have to change folders in Setup when you change
repositories.

When the main checkout is named `Include`, new worktrees use its parent folder's name, for example
`Example\Example-Copilot` alongside `Example\Include`.

To change agents, permission levels, timing, names or the theme later, press **⚙ Settings** in the console header. Your theme and layout choices are kept when you install an update. XP Luna gives the workspace beige dialog panels, Tahoma text and raised Windows-style controls. While the console is open it checks for a new LatchCrew version every hour and tells you when one is available.
Name one recipient on each implementation ask or handoff. For independent answers from the crew, use
`/ask-all` or `@all` in the message box, chain several agents (`@ann @ben`, `@ann,ben` or `@ann:ben`, as many as you
have), or use `--shared` with `bus.py post --ask`. Use `bus.py handoff --review` for group reviews.
The console opens on **Projects**, with one row for each project and everything that waits for you on top. After you
install or update something, press **Record** in that project's row, or have the agent run
`bus.py running <L> --where "Test VM" --commit 1a2b3c4`, so the row can tell you when that place falls behind.
Older group work stays in **Full log**, next to **Graph** in the Flow tab. It opens the active project's threads, and **All projects** shows the full history. Send a new ask or handoff to a named recipient to start older group work.
Each handoff gets one headless attempt per recipient. Unanswered asks and approvals can get up to three.

To attach a test result to a handoff or mini, use the full tested `--commit` and `--evidence tests=pass`. Use
`--pr NUMBER` to identify the pull request. Run `bus.py handoff --help` or `bus.py mini --help` for other evidence flags.
Type `/stats` to see the tokens and costs reported by headless runs, with the number of runs that reported each metric.
Press **◔ Usage** (or type `/usage`) to view live read-only CLI quota for supported providers (Claude Code, Codex, Antigravity, and GitHub Copilot) separately from each agent's LatchCrew hourly run cap and reactive dispatcher cooldown. Copilot uses its signed-in local CLI's experimental SDK `account.getQuota` interface, with no conversation or model prompt. Its card shows the Chat or legacy Premium requests plan entitlement; the panel includes reported counts and resets plus the separate Completions quota when available. Session and weekly limits are not returned by this endpoint. If quota is unavailable, check Copilot sign-in and update the CLI; LatchCrew does not send `/usage` as a model prompt.

Agents need Python 3.9 or later to send messages, and Codex needs Git unless it has Full access. Agents that open
pull requests use the GitHub CLI (`gh`) by default; **Sign in** runs `gh auth login`, and Setup shows the signed-in account and optional read-only repository permission checks. If you prefer an existing agent connector, select it under **Advanced: Existing GitHub Connector** (shown as unverified in Setup), or choose **Local-only** to work without GitHub. Setup can install these programs with
Windows Package Manager. Each install opens its own window: accept any terms there, and any Windows
permission prompt (Codex installs the Visual C++ runtime, and the GitHub CLI installs for all users). When the window closes, setup checks the program and marks it
installed, or says why it failed; you don't need to restart setup. A Python installed without "Add to PATH" is found too.
If WinGet installs Codex but cannot create its command shortcut, Setup finds the packaged executable directly
and uses its full path for sign-in and saved agent commands. No Windows setting changes are needed.

Permission levels for agents running unattended:

- **Read only:** Claude and Codex can't post on the bus, so they never reply.
- **Edit files:** Claude and Codex change files and reply. Gemini stops if it tries any other command.
- **Full access:** no prompts and no sandbox. The agent can run any command on your computer.

**Experimental agents.** Setup can also add **GitHub Copilot CLI** (letter P) and **Grok Build** (letter X). They aren't
part of a new crew unless you press **+ Add**, they start turned off, and the main view hides them until you turn them on.
An agent you remove or turn off also drops out of Doctor and Needs you, including any old usage-limit pause.
Doctor runs at startup and every five minutes while the console is open. With GitHub CLI signed in,
it checks PRs mentioned by open asks in the active project and flags merged or closed PRs for review.
It keeps asks open until someone explicitly closes them; a merge alone does not settle every decision.
Copilot installs with WinGet (`GitHub.Copilot`), needs a Copilot subscription and signs in with `copilot login`. Grok
isn't on WinGet: **Install** runs xAI's own PowerShell installer in a visible window, and **Sign in** runs `grok login`.
Neither has been tried unattended with LatchCrew yet, so expect rough edges.

The [experimental Local API seat](README.md#experimental-local-agent) uses the server's generation budget. Its dispatched requests can wait for the model until **Stop a run after (minutes)** is reached in the agent's settings.

**Letters.** Every party has a letter that numbers its messages (A1, U1) and names it in bus commands. They default to
A, S, G, P and X for the agents and U for you. In Setup (before the first message) or later in **⚙ Settings** you can give
anyone any letter except D, the dispatcher's. If you take an agent's default letter, that agent moves to a free letter of
its name (taking S moves Codex to C). A letter that already numbers someone's messages stays theirs. A bus whose owner
messages were numbered from the owner's name (Mia: M1) keeps that letter.

Upgrading: run the newer setup program. Your messages, settings, `names.json`, `state/ui-prefs.json`, `state/local-mods/`, and any existing `message-prefixes.json` are kept. If you or your agents modified shipped LatchCrew files in the live bus folder, LatchCrew warns you that local edits stay on your computer (developers cannot see your files) and saves a local pre-update snapshot under `state/local-mods/snapshots/` before updating. After updating, open **⚙ Settings > Local Mods** (or run task `/t 16 <agent>`) to start the premade **Reapply Local Customizations** flow so one selected agent inspects your saved snapshot and proposes compatible adaptations while preserving the new installation's form and function first.
Uninstalling keeps the data folder; delete it yourself if you don't want it.

## Visible sync feedback

Run `/sync` or choose Sync now. A compact panel above the workspace shows discovery, the current checkout and completed count, then keeps the summary and expandable per-repository results. This feedback is visible even when the full log hides system messages. Failed and interrupted runs stay visible; run `/sync` again to retry.

## Resolving work

Work marks a completed handoff **Done** when its conversation has no open questions or pending reviews. **Running** follows the items assigned to the live dispatcher run.

Choose a card, select Released, Not pursuing or Informational only in the Inspector, then Resolve. The Resolved filter keeps these cards available with Reopen; no message history is deleted. Open questions ask for confirmation before closing. Owner release decisions remain separate from verified release evidence.

Choose an enabled Team leader in the Work Inspector and Assign to hand that item to one agent. Reassign changes the leader. This is a real work handoff, not only a display label.


## Message editor

Messages and replies support multiline text, Markdown formatting, code blocks with a language label and a preview.
Use the recipient picker or @ mentions to choose who receives a message. Attachments stay queued until a send succeeds.
Settings > Appearance > Message Enter key selects Enter to add a line (default) or Enter to send.
Ctrl+Enter always sends; Shift+Enter always adds a line. Failed sends keep the draft for retrying.
