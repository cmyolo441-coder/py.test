"""Self-update: ``fullagent update``.

Two install shapes are supported:

- Source install (the pip wrapper ``install.sh`` writes): the running
  interpreter IS the venv python, so ``sys.executable -m pip install
  --upgrade git+<repo>`` refreshes the code in place.
- Frozen binary (PyInstaller release asset): download the latest
  platform asset from GitHub Releases and atomically replace
  ``sys.executable``.

``fullagent update --check`` only reports whether a newer release
exists.
"""

from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import urllib.request

REPO = "cmyolo441-coder/py.test"
_API = f"https://api.github.com/repos/{REPO}"
_GIT_URL = f"https://github.com/{REPO}.git"
_UA = {"User-Agent": "fullagent-updater",
       "Accept": "application/vnd.github+json"}


def _ver_tuple(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in v.strip().lstrip("v").split(".")
                 if x.isdigit())


def _latest_release() -> dict:
    req = urllib.request.Request(f"{_API}/releases/latest", headers=_UA)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def _main_version() -> str | None:
    """__version__ on the main branch — what a source install would get.

    Source installs track main, NOT GitHub releases: comparing against
    releases/latest is wrong whenever a release was deleted or main is
    ahead of the last tag.
    """
    url = (f"https://raw.githubusercontent.com/{REPO}/main/"
           f"fullagent/__init__.py")
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.urlopen(req, timeout=20) as r:
        text = r.read().decode("utf-8", "replace")
    m = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    return m.group(1) if m else None


def _binary_asset() -> str | None:
    if sys.platform.startswith("linux"):
        # Only x86_64 Linux assets are published: handing an arm64 host
        # the x64 binary replaced its executable with an unrunnable one.
        return ("fullagent-linux-x64"
                if platform.machine().lower() in ("x86_64", "amd64")
                else None)
    if sys.platform == "darwin":
        return ("fullagent-darwin-arm64"
                if platform.machine().lower() in ("arm64", "aarch64")
                else None)
    if sys.platform == "win32":
        return "fullagent-windows-x64.exe"
    return None


def _update_source() -> int:
    print(">> Source install — upgrading via pip "
          f"(git+{REPO})...")
    try:
        r = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--upgrade",
             f"git+{_GIT_URL}"],
            check=False, timeout=600)
    except subprocess.TimeoutExpired:
        print("!! pip upgrade timed out after 600s", file=sys.stderr)
        return 1
    if r.returncode != 0:
        print("!! pip upgrade failed", file=sys.stderr)
        return r.returncode or 1
    print(">> Done — run `fullagent` again for the new version.")
    return 0


def _update_binary(asset: str, tag: str, expected_size: int | None = None,
                   expected_sha256: str | None = None) -> int:
    url = (f"https://github.com/{REPO}/releases/download/"
           f"{tag}/{asset}")
    target = os.path.realpath(sys.executable)
    tmp_name: str | None = None
    try:
        tmp = tempfile.NamedTemporaryFile(
            prefix="fullagent-", dir=os.path.dirname(target) or ".",
            delete=False)
        tmp_name = tmp.name
        tmp.close()
        # Verify BEFORE replace: byte count + sha256 against the release
        # metadata. A clean-EOF truncated/wrong body previously replaced
        # the good binary with partial bytes (only mid-stream TCP drops
        # were caught, via IncompleteRead).
        import hashlib
        import time
        hasher = hashlib.sha256()
        count = 0
        deadline = time.monotonic() + 600
        req = urllib.request.Request(url, headers=_UA)
        with urllib.request.urlopen(req, timeout=60) as r, \
                open(tmp_name, "wb") as f:
            while True:
                if time.monotonic() > deadline:
                    raise TimeoutError("download exceeded 600s deadline")
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                hasher.update(chunk)
                count += len(chunk)
            f.flush()
            os.fsync(f.fileno())
        if expected_size is not None and count != expected_size:
            raise ValueError(
                f"download size mismatch: got {count} bytes, "
                f"release asset is {expected_size} bytes — refusing to install")
        if expected_sha256 and hasher.hexdigest() != expected_sha256.lower():
            raise ValueError(
                "download sha256 mismatch — refusing to install")
        if sys.platform != "win32":
            os.chmod(tmp_name, 0o755)
        os.replace(tmp_name, target)
        tmp_name = None  # consumed by replace
        # fsync the directory so the rename itself is durable.
        try:
            dfd = os.open(os.path.dirname(target) or ".", os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError:
            pass
    except Exception as e:  # noqa: BLE001 — any failure leaves old binary
        if tmp_name:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        print(f"!! update failed: {e}", file=sys.stderr)
        return 1
    print(f">> Updated binary to {tag} — restart `fullagent` to use it.")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(argv or [])
    check_only = "--check" in argv
    from . import __version__
    cur = __version__.lstrip("v")

    if getattr(sys, "frozen", False):
        # Binary installs track GitHub Releases.
        try:
            release = _latest_release()
            tag = str(release.get("tag_name") or "")
        except Exception as e:  # noqa: BLE001 — network/DNS/offline
            print(f"update: could not reach GitHub releases ({e})",
                  file=sys.stderr)
            return 1
        latest, channel = tag.lstrip("v"), "release"
        newer = bool(tag) and _ver_tuple(tag) > _ver_tuple(cur)
        if newer:
            asset = _binary_asset()
            if asset is None:
                print(f"update: no binary asset for this platform "
                      f"({sys.platform}/{platform.machine()})",
                      file=sys.stderr)
                return 1
            if check_only:
                print(f"installed: v{cur}   latest: {tag}  (update available)")
                return 0
            # Expected size/digest come from the release asset metadata —
            # without them a truncated download cannot be detected, so
            # refuse to replace the binary unverified.
            meta = next((a for a in (release.get("assets") or [])
                         if isinstance(a, dict) and a.get("name") == asset),
                        None)
            if meta is None:
                print(f"update: release {tag} has no asset '{asset}' "
                        "with verifiable metadata — refusing to update",
                      file=sys.stderr)
                return 1
            digest = str(meta.get("digest") or "")
            sha = digest.split(":", 1)[1] if digest.startswith("sha256:") \
                else None
            size = meta.get("size")
            return _update_binary(
                asset, tag,
                expected_size=int(size) if isinstance(size, int) else None,
                expected_sha256=sha or None)
    else:
        # Source installs track the main branch.
        try:
            latest = _main_version()
        except Exception as e:  # noqa: BLE001
            print(f"update: could not reach GitHub ({e})", file=sys.stderr)
            return 1
        channel = "main"
        # pip decides what actually changes; version equality only skips
        # the (slow) reinstall when main is not ahead
        newer = bool(latest) and _ver_tuple(latest) > _ver_tuple(cur)

    if check_only:
        state = " (update available)" if newer else " (up to date)"
        print(f"installed: v{cur}   latest {channel}: {latest or '?'}{state}")
        return 0
    if not newer:
        print(f"fullagent is up to date (v{cur}, latest {channel} "
              f"{latest or '?'}).")
        return 0
    return _update_source()
