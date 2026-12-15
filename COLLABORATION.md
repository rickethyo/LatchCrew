# Active work

- Owner: Codex; branch `codex/main`; baseline `0691021`.
- Scope: ordinary permission questions use conversation replies, rather than the install/merge/push approval dialog. Narrow approval matching and explain the reply path.
- Validation: targeted action tests and JavaScript syntax check; installer rebuild not run for this source fix.

- Duplicate-run follow-up: Codex owns per-agent session reservations in bus/dispatcher, expiry, owner-only release and concurrent-start regression coverage. Reservation refreshes on agent commands and defaults to 30 minutes.
- Guard validation: six focused concurrency/lifecycle tests passed; full source suite passed 132 active tests (3 frozen packaging skips). Frozen package rebuild not run for this core-only follow-up.

- Owner: Gemini; branch `gemini/turnhub-themes`; baseline `9278682`.
- Scope: apply the TurnHub Mardi Gras, Christmas, and Graphite app visual language (tokens, ambient canvas, draped header bead/light strands, masquerade/holly/crest emblems, frosted shimmer cards, precision corner ticks, and eyebrow section rules) across LatchCrew console and setup UI.
- Validation: `tests/test_updater_ui.py` passed (Node syntax check on `turnhub-ambient.js`, `app.js`, `setup.js` + theme/markup assertions), canvas draw smoke-test passed across all 5 themes, and full source suite passed 132 active tests (3 frozen packaging skips). Frozen package and installer rebuild not run.

- Owner: Codex; branch `codex/main`; baseline `9157f1c`.
- Scope: R18 release of merged theme updates as 8.3.0; synchronize app and installer versions.
- Validation: 132 source tests passed (3 frozen skips), with inherited Git config cleared for the test process. Packaging pending; publication authorized by R18, integration requires bus approval.
