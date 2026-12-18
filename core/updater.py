"""Release updater: check GitHub's latest release, download the installer, verify its SHA-256, install only on request.

Windows HTTPS uses native certificate-chain validation, including trusted-root retrieval on fresh PCs.
Network access goes through an injectable `opener(url, headers) -> file-like`, so tests never touch the network.
Nothing here publishes releases, and nothing installs unless the caller invokes `install_update` with `confirmed=True`.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import ssl
import sys
import urllib.error
import urllib.request
from urllib.parse import urlparse

DEFAULT_REPO = "rickethyo/LatchCrew"
API = "https://api.github.com/repos/{repo}/releases/latest"
TRUSTED_HOSTS = ("api.github.com", "github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com")
MAX_INSTALLER_BYTES = 500 * 1024 * 1024
_SHA = re.compile(r"\b([0-9a-fA-F]{64})\b")


class UpdateError(Exception):
    """Any updater failure; the message is safe to show the user."""


class _NotFound(UpdateError):
    """HTTP 404 from a trusted host."""


@dataclass(frozen=True)
class UpdateInfo:
    version: str
    tag: str
    notes: str
    page_url: str
    asset_name: str
    asset_url: str
    size: int
    sha256: str | None          # None when the release published no checksum; download_verified then refuses
    checksum_url: str | None = None


def parse_version(text: str) -> tuple[int, ...]:
    m = re.match(r"^\s*v?(\d+(?:\.\d+)*)\s*$", str(text))
    if not m: raise UpdateError(f"Unrecognised version: {text!r}")
    return tuple(int(p) for p in m.group(1).split("."))


def is_newer(candidate: str, current: str) -> bool:
    a, b = parse_version(candidate), parse_version(current)
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def _trusted(url: str) -> str:
    u = urlparse(url)
    if u.scheme != "https" or (u.hostname or "").lower() not in TRUSTED_HOSTS:
        raise UpdateError(f"Refusing untrusted update URL: {url}")
    return url


class _TrustedRedirects(urllib.request.HTTPRedirectHandler):
    """Every redirect hop must stay on https and a trusted host, not just the first URL."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _trusted(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _https_context():
    if sys.platform == "win32":
        # A snapshot of Windows' cached roots cannot bootstrap a fresh Windows
        # install. CryptoAPI validates the chain and retrieves missing trust roots.
        import truststore
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    return ssl.create_default_context()


_OPENER = None


def default_opener(url: str, headers: dict | None = None):
    global _OPENER
    if _OPENER is None:
        _OPENER = urllib.request.build_opener(_TrustedRedirects, urllib.request.HTTPSHandler(context=_https_context()))
    req = urllib.request.Request(_trusted(url), headers={"User-Agent": "LatchCrew-updater", **(headers or {})})
    resp = _OPENER.open(req, timeout=30)
    try: _trusted(resp.geturl())
    except UpdateError:
        resp.close(); raise
    return resp


def _read(opener, url: str, limit: int = 1024 * 1024) -> bytes:
    try:
        with opener(_trusted(url), {"Accept": "application/vnd.github+json"}) as r:
            return r.read(limit)
    except UpdateError: raise
    except urllib.error.HTTPError as e:
        if e.code == 404: raise _NotFound(url) from e
        raise UpdateError(f"Could not reach {urlparse(url).hostname}: HTTP {e.code}") from e
    except Exception as e: raise UpdateError(f"Could not reach {urlparse(url).hostname}: {e}") from e


def _installer_asset(assets: list[dict], platform: str) -> dict | None:
    ext = (".exe", ".msi") if platform == "win32" else (".dmg", ".pkg") if platform == "darwin" else (".appimage", ".deb")
    found = [a for a in assets if str(a.get("name", "")).lower().endswith(ext)]
    # Prefer a "setup"/"installer" name over a portable build when several match.
    found.sort(key=lambda a: 0 if re.search(r"setup|install", a["name"], re.I) else 1)
    return found[0] if found else None


def _checksum_from(assets: list[dict], asset: dict, body: str, opener) -> tuple[str | None, str | None]:
    digest = str(asset.get("digest") or "")
    if digest.lower().startswith("sha256:") and _SHA.fullmatch(digest[7:]):
        return digest[7:].lower(), None
    name = asset["name"]
    for a in assets:
        n = str(a.get("name", ""))
        if n.lower() in (name.lower() + ".sha256", "sha256sums", "sha256sums.txt", "checksums.txt"):
            text = _read(opener, a["browser_download_url"]).decode("utf-8", "replace")
            for line in text.splitlines():
                m = _SHA.search(line)
                if m and (name.lower() in line.lower() or n.lower() == name.lower() + ".sha256"):
                    return m.group(1).lower(), a["browser_download_url"]
    for line in body.splitlines():                       # last resort: "<asset name> ... <64 hex>" in the release notes
        m = _SHA.search(line)
        if m and name.lower() in line.lower(): return m.group(1).lower(), None
    return None, None


def check_for_update(current_version: str, repo: str = DEFAULT_REPO, opener=default_opener, platform: str | None = None) -> UpdateInfo | None:
    """Return the newer release's details, or None when current_version is up to date (or no release is published, or it is a draft/prerelease)."""
    if not re.fullmatch(r"[\w-][\w.-]*/[\w-][\w.-]*", repo): raise UpdateError(f"Bad repository: {repo!r}")
    try: rel = json.loads(_read(opener, API.format(repo=repo)))
    except _NotFound: return None          # 404 on /releases/latest: nothing published yet, not an error
    except ValueError as e: raise UpdateError("GitHub returned an unreadable release.") from e
    if not isinstance(rel, dict) or rel.get("draft") or rel.get("prerelease"): return None
    tag = str(rel.get("tag_name") or "")
    if not is_newer(tag, current_version): return None
    assets = [a for a in rel.get("assets") or [] if isinstance(a, dict) and a.get("name") and a.get("browser_download_url")]
    asset = _installer_asset(assets, platform or sys.platform)
    if not asset: raise UpdateError(f"Release {tag} has no installer for this platform.")
    sha, sha_url = _checksum_from(assets, asset, str(rel.get("body") or ""), opener)
    return UpdateInfo(".".join(map(str, parse_version(tag))), tag, str(rel.get("body") or ""), str(rel.get("html_url") or ""),
                      asset["name"], _trusted(asset["browser_download_url"]), int(asset.get("size") or 0), sha, sha_url)


def download_verified(info: UpdateInfo, dest_dir, opener=default_opener, progress=None) -> Path:
    """Download the installer to dest_dir and verify its SHA-256. A mismatch deletes the file and raises.
    A release with no published checksum is refused: an unverified installer is never handed to install_update."""
    if not info.sha256: raise UpdateError("This release publishes no SHA-256 checksum, so it will not be installed automatically.")
    name = Path(info.asset_name).name
    if name != info.asset_name or not name: raise UpdateError("Unsafe installer file name.")
    dest = Path(dest_dir); dest.mkdir(parents=True, exist_ok=True)
    part, final = dest / (name + ".part"), dest / name
    h, total = hashlib.sha256(), 0
    try:
        with opener(_trusted(info.asset_url), {"Accept": "application/octet-stream"}) as r, open(part, "wb") as f:
            while chunk := r.read(1024 * 256):
                total += len(chunk)
                if total > MAX_INSTALLER_BYTES: raise UpdateError("Installer is larger than expected.")
                h.update(chunk); f.write(chunk)
                if progress: progress(total, info.size)
        if h.hexdigest() != info.sha256.lower(): raise UpdateError("Downloaded installer failed its SHA-256 check and was deleted.")
        os.replace(part, final)
        return final
    except UpdateError: raise
    except Exception as e: raise UpdateError(f"Download failed: {e}") from e
    finally:
        if part.exists(): part.unlink()


def install_update(installer, confirmed: bool = False, silent: bool = False, run=subprocess.Popen) -> None:
    """Start the installer. Refuses unless confirmed=True, so a bridge must pass the user's explicit yes through.
    The caller should exit the app afterwards so the installer can replace its files."""
    if confirmed is not True: raise UpdateError("Install needs explicit confirmation.")
    p = Path(installer)
    if not p.is_file(): raise UpdateError("Installer file is missing.")
    ext = p.suffix.lower()
    if ext == ".msi": cmd = ["msiexec", "/i", str(p)] + (["/qb"] if silent else [])
    elif ext == ".exe": cmd = [str(p)] + (["/VERYSILENT", "/NORESTART"] if silent else [])
    else: raise UpdateError(f"Don't know how to run a {ext} installer.")
    run(cmd, close_fds=True)
