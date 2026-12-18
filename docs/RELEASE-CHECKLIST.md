# Release checklist

One person owns each release. Feature pull requests never change the version; the release owner does it once,
right before building, with `tools/set_version.py`.

## 1. Cut the version (release owner only)

```
python tools/set_version.py 9.2.0 --note "One short line per change, written for the person using the app" --note "..."
```

This sets `app_version.py`, `installer/latchcrew.iss` and the top entry of `whats_new.py` together. Open a pull
request with only that change, and merge it before building.

## 2. Build the candidate

Run the **Release** workflow on `main` from the Actions tab, or `gh workflow run release.yml --ref main`. It runs on
GitHub's Windows runner: tests, both builds, packaging checks, the installer, then a **draft** release. The run's
artifact holds the installer, its `.sha256` and `LatchCrew-<version>-fresh-pc-checklist.md` with the SHA-256 filled in.
Tick `dry_run` to build without a release.

If GitHub Actions is down, `tools/release.ps1` does the same on your own Windows machine.

## 3. Fresh-PC walkthrough (installation testing)

This walkthrough tests installing and upgrading, not features; the owner tests features on their own PC. The owner
decides whether a release needs it, and publishes when they ask. It matters most for changes to the installer, setup,
the updater or first-run behaviour. When it was not run, say so in the release notes or on the bus.

Use a clean Windows VM checkpoint, and the exact installer from the draft. Check its SHA-256 first:

```
Get-FileHash .\LatchCrew-v8-Setup.exe -Algorithm SHA256
```

- [ ] The SHA-256 matches the draft's `.sha256` file.
- [ ] First install on the clean checkpoint finishes, and setup opens.
- [ ] Setup finds Python, Git and the GitHub CLI after installing them, without a restart.
- [ ] At least one agent CLI is found after install, and its sign-in works from setup.
- [ ] One agent answers an ask on the bus.
- [ ] Offline: the installer's GitHub check offers to continue with the included version, and nothing breaks.
- [ ] Update check: an older installed version is offered this one.
- [ ] Upgrade on a used bus keeps custom names, message letters and existing messages.

If a box fails, fix it on `main`, and build a new candidate with a
new version: never replace the installer on a draft you already tested.

## 4. After publishing

Copy the installer to the USB folder if you keep one, and note the release in the bus so agents know which commit
shipped.
