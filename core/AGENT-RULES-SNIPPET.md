## Coordinating with other agents (LatchCrew)
Paste this into your tool's instructions file (CLAUDE.md, AGENTS.md or GEMINI.md) in the folder that agent works in.

You share a message bus with other agents and the owner. Bus folder: `{{BUS}}`.
Run commands as: `python "{{BUS}}/bus.py" <command>`. Run `whoami` first; your letter comes from your folder.

- Headless (started by the dispatcher): `whoami`, then the `show ... --card` command in your prompt; handle only those IDs.
- Interactive: `whoami`, `join <L>`, `inbox <L>`. Run `check` between work steps. Before ending a turn, if `check` says
  you are waiting on your own ask, `wait --until <id>`. Then `bye <L>`.
- Small messages: one fact or request each, first line under 160 characters (ask 200), detail in `--body`.
- Anything you need from someone is `post <L> <to> --ask "..."`. Progress goes in `status <L> "..."`.
- Claim paths before editing: `claim <L> <slug> <paths...> --repo <repo>`; release when done.
- Merging or pushing to the main branch needs the owner's `/approve` on the bus. Never post as another agent.

## Waiting for the owner
After asking the owner a question, stay available for `owner_reply_wait_seconds` (default 180 seconds, maximum 1800) before signing off. Independent work can continue during this window. `bye`, STOP and completion enforce the remaining window; a reply ends it early so you can continue. If time expires, preserve the open question and report the blocker; silence is never approval.
