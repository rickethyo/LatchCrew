# LatchCrew

Windows desktop console (pywebview + WebView2, packaged with PyInstaller and Inno Setup) for coordinating local CLI agents
through a shared file-based message bus. This is a **public** repository.

## Layout
- `core/`: the bus itself (`bus.py`, `dispatch.py`, `doctor.py`, `updater.py`, ...). The installer copies it into each user's bus folder.
- `app.py`, `bridge.py`, `lifecycle.py`, `setup_bridge.py`, `agent_*.py`: the desktop app and agent setup.
- `ui/`: the console and setup screens. `installer/latchcrew.iss`: the installer. `tests/`: unit and opt-in frozen-package tests.

## Commands
- Tests: `python -m unittest discover -s tests` (Python 3.12; dependencies in `requirements-build.txt`). `tests/hermetic.py` removes inherited `LATCHCREW_*`, `AGENTBUS_*` and `GIT_CONFIG_*` variables, so the suite gives the same result inside an agent session; a test that needs one sets it itself.
- Build: `python build_exe.py --mode onedir` and `--mode onefile`, each into a fresh `dist/`. Commit first: the build records the source hashes.
- Packaging checks: `RUN_FROZEN_PACKAGING=1 python -m unittest discover -s tests -p test_frozen_packaging.py` (needs both builds).
- Installer: `ISCC /DPayloadDir=<dist\v8-onedir\LatchCrew> installer\latchcrew.iss` (Inno Setup 7).

## Rules
- Nothing personal in the repo: no real names, machine paths, accounts or runtime data (messages, `agents.json`, `names.json`), including in tests and docs. Use fixtures such as Ann, Ben and Sam.
- The product is for general users, not one PC. Don't hardcode paths, names or tools.
- Versions: `app_version.py`, `installer/latchcrew.iss` and the top `whats_new.py` entry must match, and rise for every release or installed copies won't be offered it. Feature pull requests never change the version; the release owner sets all three at once with `tools/set_version.py` (see `docs/RELEASE-CHECKLIST.md`).
- Publish a release only when the owner asks, from the exact commit that passed tests and packaging checks. The fresh-PC walkthrough in `docs/RELEASE-CHECKLIST.md` tests installation, not features (the owner tests features on their own PC): the owner decides when a release needs it. Report it as not run when it wasn't, and never publish on your own because it passed. Attach `LatchCrew-v8-Setup.exe` and its `.sha256`. The installer is not code-signed yet.
- After each push to `main`, the `Agent branch maintenance` workflow (`.github/workflows/agent-branches.yml`, `tools/sync_agent_branches.py`) fast-forwards only the permanent branches `claude/main`, `codex/main`, `gemini/main`, `copilot/main`, `grok/main` and `local/main`, and only when `main` is strictly ahead. It never forces, leaves ahead or diverged branches alone (the summary says which), reports a missing branch without recreating it, fails on API errors and runs one at a time. It aligns repository branches only, not user machines.
- Releases are built on GitHub's own Windows runners by the `Release` workflow (`.github/workflows/release.yml`), started by hand on `main` (`gh workflow run release.yml --ref main`; `dry_run` builds without a release). It tests, builds, runs the packaging checks and creates a draft release. The repository has no self-hosted runner. `tools/release.ps1` does the same on the owner's own Windows machine as a fallback.
- Commit, push your branch and open pull requests freely. Never push directly to `main`. Merge and publish only when the owner asks; ask once, naming the action, and don't re-ask for what he approved.
- Say what you did not test. Update `README.md` and `INSTALL-V8.md` when behavior they describe changes.
