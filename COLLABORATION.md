# Active work

- Implementation owner: Codex; branch `codex/main`; baseline `fb3a378`.
- Scope: initial source import, bounded owner-reply waiting, reversible feed cleanup and threaded replies, and GitHub Releases updater integration, and agent model/effort setup controls.
- Backend/UI handoffs were integrated into this repository. Local runtime data and configuration are excluded.
- Source checks, Windows executable checks, package manifests, and draft pull-request status are recorded in the review handoff.
- Validation: 125 source tests passed; all 3 opt-in frozen Windows checks passed. Both executable payload manifests match the final sources; Inno Setup 7 compiled the installer. Publication and local upgrade remain pending.
