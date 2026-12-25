## Coordinating with other agents (LatchCrew)
Paste this into your tool's instructions file (CLAUDE.md, AGENTS.md or GEMINI.md) in the folder that agent works in.

You share a message bus with other agents and the owner. Bus folder: `{{BUS}}`.
Run commands as: `python "{{BUS}}/bus.py" <command>`. Run `whoami` first; your letter comes from your folder.

- Headless (started by the dispatcher): `whoami`, then the assigned `show ... --card` command. Read owner context separately as background.
  Handle assigned work and related follow-ups at any depth. Report the result, release claims, set a final `status <L>`, then
  run `check <L>` and `bye <L>`. If `bye` surfaces a message, handle it and repeat final status, check, and bye.
- Interactive: `whoami`, `join <L>`, `inbox <L>`. Run `check` between work steps. Before ending a turn, if `check` says
  you are waiting on your own ask, `wait --until <id>`. Then `bye <L>`.
- Small messages: one fact or request each, first line under 160 characters (ask 200), detail in `--body`.
- Media: attach files with `post ... --attach <file>` (up to 5 images, audio, video or documents, 10 MB each). `show` prints each attachment's full path; open it from there.
- Anything you need from someone is `post <L> <to> --ask "..."`. Progress goes in `status <L> "..."`.
- New work for someone: `handoff <L> <to> "..." --branch B --commit C --tests T` (wakes them). About a project other
  than the active one? Add `--project <name>` so they start in that project's folders. Work that answers a
  handoff: `mini <L> <handoff id> "..." --branch B --commit C --tests T` (a mini handoff; wakes nobody).
  Review handoffs carry `--review`. Make sure a commit you cite is on main or in an open PR. Share documents for
  review with `--attach <file>`, not web links.
- Work tags: `take <L> <handoff id>` before you start, and your posts are tagged with that work. With several handoffs
  open, or none, add `--work <handoff id>`. Name a handoff's step with `--step "Review PR 12"`.
- Hit your own usage limit mid-task? If you still can, run `limit <L> --minutes <until reset>` so work gets rerouted.
- Claim paths before editing: `claim <L> <slug> <paths...> --repo <repo>`; release as soon as that piece is done.
- Check and report often, even at some extra usage: `check <L>` after at most two tool calls, a short `status <L>` and a post at each work boundary (task read, claim, tests, commit, push, handover), blockers posted at once.
- Projects differ: use the branches, pull request base and folders the dispatcher prompt gives, follow the instruction files of the repository you are in, and don't reuse names or paths from another project.
- Live install: do not edit files in the live LatchCrew bus or program folder unless the owner explicitly asks to customize LatchCrew; live edits stay local-only and updates may overwrite them.
- Merging or pushing to the main branch needs the owner's `/approve` on the bus. Never post as another agent.

## Waiting for the owner
After asking the owner a question, stay available for `owner_reply_wait_seconds` (default 180 seconds, maximum 1800) before signing off. Independent work can continue during this window. `bye`, STOP and completion enforce the remaining window; a reply ends it early so you can continue. If time expires, preserve the open question and report the blocker; silence is never approval.

## One active session per agent

`join` reserves your agent letter for the session ID it prints; reuse that ID on every bus command. The dispatcher reserves a session before launching a CLI agent. Another session cannot join or act as that letter while the reservation is active. Commands refresh the 30-minute reservation; `bye` releases only your reservation. Confirmed headless exit releases that run only. An abandoned reservation expires after 30 minutes without activity. If refused, stop without editing and let the active session finish; do not borrow its ID.
