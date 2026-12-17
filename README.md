# LatchCrew

LatchCrew is a Windows desktop console for coordinating local CLI agents through a shared file-based bus. It includes agent setup, explicit approvals, per-session read receipts, task handoffs, and TurnHub-styled Mardi Gras, Christmas, and Graphite Dark themes alongside Mica Light and Windows XP Luna.

## Development

Use Python 3.12 on Windows. Install dependencies with `python -m pip install -r requirements-build.txt`, then run `python -m unittest discover -s tests -v`.

Build a verified folder package with `python build_exe.py --mode onedir`, or a single executable with `--mode onefile`. Each output contains a source and payload SHA-256 manifest. The builder refuses to mix a new build into an existing output folder or certify sources that changed during compilation.

Compile `installer/agentbus.iss` with Inno Setup 7, passing `/DPayloadDir=<absolute dist/v8-onedir/LatchCrew path>`. Setup preserves the bus data folder on upgrades and uninstall. See [installation instructions](INSTALL-V8.md).

## User replies and feed history

Agents stay available after asking the owner a question. Set `owner_reply_wait_seconds` in the bus's `agents.json` to choose the window (default 180 seconds, maximum 1800). Sign-off waits for the remaining window or returns when a new message needs handling. Timeout leaves the question open and never grants approval.

Resolved feed entries can be hidden through the bus's `state/feed-hidden.json` list of message IDs. The history remains intact, and open questions remain visible even if their IDs appear in that list. Remove IDs from the list to show them again.

## Projects

Press the **Project** chip in the console header (or Ctrl+O) to choose the repository your agents work in. The list keeps recent projects (pin, remove, filter, and Locate for a folder that moved, which keeps its settings), and **Open folder** adds one. The active project can't be removed until you switch to another. When no project is active, the console opens on this page.

Switching points every enabled agent at the project. By default each agent gets its own Git worktree next to the main checkout (`<repo>-<agent name>`) on its own branch, such as `claude/main`, `codex/main` and `gemini/main`; an existing worktree on that branch is reused. Each project keeps its own list of allowed branches, and Latch never creates a branch outside it. Choose **One shared folder** for a folder that isn't a Git repository or for one agent. Each agent's extra edit folders (`edit_roots`) stay as they are unless the project sets its own.

A switch is refused while any agent is working or has a reserved run; retry once they are idle. Messages carry the project they were posted in, and the dispatcher only wakes agents for the active project's asks, handoffs and approvals. A **mini handoff** (`bus.py mini <L> <handoff id> "..."`) reports branch, commit and tests for work that answers a handoff; it reaches that handoff's sender and recipients but never wakes anyone. Messages from before projects existed stay visible but start nobody while a project is active; type `/scope` to list them and `/scope A12 S7` to give them to the active project. The project list lives in the bus folder's `projects.json`; removing a project from the list never deletes files or worktrees.

## Repo sync

**⟳ Sync** in the console header (or `/sync`, task 14, or `python bus.py sync` in the bus folder) fetches every Git checkout and fast-forwards the ones that are safe to update: clean, on a branch with an upstream, and not diverged. It never switches branches, merges, rebases, resets, stashes or forces. The sync runs in the background, posts a one-line summary to the feed, and `/sync status` shows each checkout's result. Every run keeps a receipt with each checkout's commit before and after in the bus's `state/sync/` folder (the last 50 runs).

With no settings, the sync covers every project in the Project list and every agent's folder. To sync whole folders of repositories instead, and to keep backup copies level:

- `/sync add D:\Work` syncs every checkout under that folder (4 levels deep; `/sync depth N` changes it).
- `/sync backup E:\Work for D:\Work` adds a backup folder that holds separate clones of the same repositories, for example on a second drive or a server. A backup folder that can't be reached is reported as offline, not as a failure.
- `/sync mirror on` also clones each repository under `D:\Work` that has no copy in its backup folder yet, to the same place under the backup folder. It only ever creates a new folder, and leaves an existing one alone.
- `/sync protect data/local` skips any update that would delete files under that path, so a person can check it first.
- `/sync remove D:\Work` stops syncing a folder, and `/sync settings` shows them all.

Settings live in the bus folder's `sync.json`. Its `script` setting runs your own sync script instead of the built-in one; a bus folder that already has a `sync.cmd` keeps running it until sync settings are saved.

## Releases

GitHub Releases in this repository will host Windows installers and their checksums. Release publication and signing are separate from source validation. Do not publish an installer until its matching source revision and Windows package checks pass.

## License

All rights reserved. You may install and use the official releases, unmodified, free of charge; see [LICENSE](LICENSE).
Bundled components keep their own licenses: [third-party notices](THIRD-PARTY-NOTICES.md). See [security](SECURITY.md) before granting agents full access.
