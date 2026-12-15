# LatchCrew

LatchCrew is a Windows desktop console for coordinating local CLI agents through a shared file-based bus. It includes agent setup, explicit approvals, per-session read receipts, task handoffs, and TurnHub-styled Mardi Gras, Christmas, and Graphite Dark themes alongside Mica Light and Windows XP Luna.

## Development

Use Python 3.12 on Windows. Install dependencies with `python -m pip install -r requirements-build.txt`, then run `python -m unittest discover -s tests -v`.

Build a verified folder package with `python build_exe.py --mode onedir`, or a single executable with `--mode onefile`. Each output contains a source and payload SHA-256 manifest. The builder refuses to mix a new build into an existing output folder or certify sources that changed during compilation.

Compile `installer/agentbus.iss` with Inno Setup 7, passing `/DPayloadDir=<absolute dist/v8-onedir/LatchCrew path>`. Setup preserves the bus data folder on upgrades and uninstall. See [installation instructions](INSTALL-V8.md).

## User replies and feed history

Agents stay available after asking the owner a question. Set `owner_reply_wait_seconds` in the bus's `agents.json` to choose the window (default 180 seconds, maximum 1800). Sign-off waits for the remaining window or returns when a new message needs handling. Timeout leaves the question open and never grants approval.

Resolved feed entries can be hidden through the bus's `state/feed-hidden.json` list of message IDs. The history remains intact, and open questions remain visible even if their IDs appear in that list. Remove IDs from the list to show them again.

## Releases

GitHub Releases in this repository will host Windows installers and their checksums. Release publication and signing are separate from source validation. Do not publish an installer until its matching source revision and Windows package checks pass.

## License

All rights reserved. You may install and use the official releases, unmodified, free of charge; see [LICENSE](LICENSE).
Bundled components keep their own licenses: [third-party notices](THIRD-PARTY-NOTICES.md). See [security](SECURITY.md) before granting agents full access.
