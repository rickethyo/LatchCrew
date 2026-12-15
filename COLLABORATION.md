# Active work

- Owner: Codex; branch `codex/main`; baseline `0691021`.
- Scope: ordinary permission questions use conversation replies, rather than the install/merge/push approval dialog. Narrow approval matching and explain the reply path.
- Validation: targeted action tests and JavaScript syntax check; installer rebuild not run for this source fix.

- Duplicate-run follow-up: Codex owns per-agent session reservations in bus/dispatcher, expiry, owner-only release and concurrent-start regression coverage. Reservation refreshes on agent commands and defaults to 30 minutes.
- Guard validation: six focused concurrency/lifecycle tests passed; full source suite passed 132 active tests (3 frozen packaging skips). Frozen package rebuild not run for this core-only follow-up.
