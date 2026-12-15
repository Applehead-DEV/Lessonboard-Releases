"""User-initiated portable updates. Never load a release into a running lesson."""
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import ssl
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, HTTPSHandler
from zipfile import ZipFile

VERSION = "0.3.1"
REPO = "Applehead-DEV/Lessonboard-Releases"
RELEASES = f"https://github.com/{REPO}/releases"
# Pin the repository identity even if its name is recycled.
API = "https://api.github.com/repositories/1494339711/releases/latest"
WINDOWS = "Lessonboard-Windows-x64.zip"
LINUX = "Lessonboard-x86_64.AppImage"
MAX_BYTES = 512 * 1024**2
DOWNLOAD_HOSTS = {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}


class ReleaseRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        if url.scheme != "https" or url.netloc not in DOWNLOAD_HOSTS:
            raise ValueError("Unexpected GitHub download location.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url):
    if sys.platform == "win32":
        from windowsupdate import open_url
        hosts = {"api.github.com"} if url == API else DOWNLOAD_HOSTS
        return open_url(url, f"Lessonboard/{VERSION}", hosts)
    ctx = ssl.create_default_context()
    # The AppImage overlays /usr. Use the desktop's certificate bundle.
    if sys.platform == "linux":
        for path in ("/etc/ssl/certs/ca-certificates.crt", "/etc/ssl/certs/ca-bundle.crt",
                     "/etc/pki/tls/certs/ca-bundle.crt"):
            if Path(path).is_file():
                ctx.load_verify_locations(path)
                break
    client = build_opener(ReleaseRedirect(), HTTPSHandler(context=ctx))
    return client.open(Request(url, headers={"User-Agent": f"Lessonboard/{VERSION}"}), timeout=25)


@dataclass(frozen=True)
class Release:
    version: str
    name: str
    size: int
    digest: str
    notes: str

    @property
    def url(self):
        return f"{RELEASES}/download/v{self.version}/{self.name}"


def parse_release(info, name):
    tag = info["tag_name"]
    if info["draft"] or info["prerelease"] or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
        raise ValueError("Invalid published version.")
    # A public release supersedes its matching alpha. Never downgrade to an older series.
    current = tuple(map(int, VERSION.removesuffix("-alpha").split(".")))
    published = tuple(map(int, tag[1:].split(".")))
    if published < current or (published == current and not VERSION.endswith("-alpha")):
        return None
    asset = next((a for a in info["assets"] if a["name"] == name), None)
    if not asset or not re.fullmatch("sha256:[a-f0-9]{64}", asset.get("digest") or ""):
        raise ValueError("No verified download for this platform.")
    if asset["browser_download_url"] != f"{RELEASES}/download/{tag}/{name}":
        raise ValueError("Unexpected release location.")
    if not 0 < asset["size"] <= MAX_BYTES:
        raise ValueError("Unexpected download size.")
    return Release(tag[1:], name, asset["size"], asset["digest"][7:], (info.get("body") or "").strip()[:420])


def check():
    with _open(API) as response:
        info = json.loads(response.read(1024**2))
    return parse_release(info, WINDOWS if sys.platform == "win32" else LINUX)


def download(release, dest, progress):
    total = 0
    digest = sha256()
    with _open(release.url) as response, dest.open("xb") as out:
        while chunk := response.read(512 * 1024):
            total += len(chunk)
            if total > release.size:
                raise ValueError("Download exceeded the published size.")
            digest.update(chunk)
            out.write(chunk)
            progress(total / release.size)
    if total != release.size or digest.hexdigest() != release.digest:
        raise ValueError("Download failed the GitHub SHA-256 check.")


def installation():
    if sys.platform == "win32":
        if os.getenv("LESSONBOARD_WINDOWS_EXE"):
            return Path(__file__).resolve().parent.parent
    elif path := os.getenv("LESSONBOARD_APPIMAGE"):
        return Path(path)
    return None


def windows_slot(current):
    root = current.parent
    marker = root / ".lessonboard-alt"
    if marker.is_symlink() or current.name != ("runtime-alt" if marker.exists() else "runtime"):
        raise RuntimeError("Another window updated Lessonboard. Reopen it first.")
    return root / ("runtime" if marker.exists() else "runtime-alt")


def activate(current, other):
    # The small launcher stays in place. Only the next launch sees the new runtime.
    if other != windows_slot(current):
        raise RuntimeError("Installation changed during update.")
    marker = current.parent / ".lessonboard-alt"
    if other.name == "runtime-alt":
        marker.touch(exist_ok=False)
    else:
        marker.unlink()


def is_runtime(folder):
    return (not folder.is_symlink() and (folder / "app/start.py").is_file()
            and (folder / "app/lessonboard.py").is_file()
            and (folder / "bin/pythonw.exe").is_file() and (folder / "app/updates.py").is_file())


def unpack(archive, target):
    # Only extract runtime files from the portable layout.
    with ZipFile(archive) as z:
        if len(z.infolist()) > 40000 or sum(f.file_size for f in z.infolist()) > 1024**3:
            raise ValueError("Unexpected portable ZIP size.")
        for item in z.infolist():
            if item.is_dir() or item.filename == "Lessonboard/Lessonboard.exe":
                continue
            parts = item.filename.split("/")
            if (parts[:2] != ["Lessonboard", "runtime"] or len(parts) < 3
                    or any(not p or p.endswith((".", " ")) or ":" in p or "\\" in p for p in parts)):
                raise ValueError("Unexpected portable ZIP path.")
            path = target.joinpath(*parts[2:])
            path.parent.mkdir(parents=True, exist_ok=True)
            with z.open(item) as src, path.open("xb") as dst:
                shutil.copyfileobj(src, dst)
    if not is_runtime(target):
        raise ValueError("Incomplete Windows runtime.")


def clean_runtime(folder):
    # A teacher may have put other files in the portable directory. Never
    # retire an old runtime unless its complete file inventory still matches.
    inventory = folder / "runtime-files.txt"
    if not is_runtime(folder) or folder.is_junction() or not inventory.is_file():
        return False
    expected = set(inventory.read_text(encoding="utf-8").splitlines())
    expected.add(inventory.name)
    for path in folder.rglob("*"):
        if path.is_symlink() or path.is_junction():
            return False
        if path.is_file():
            rel = path.relative_to(folder).as_posix()
            if rel not in expected:
                return False
    return True


def install_windows(current, archive):
    other = windows_slot(current)
    staged = archive.parent / "staged"
    unpack(archive, staged)
    old = archive.parent / "retired"
    if other.exists() or other.is_symlink():
        if not clean_runtime(other):
            raise ValueError("Move your files out of the inactive runtime folder first.")
        other.rename(old)
    try:
        staged.rename(other)
        activate(current, other)
    except Exception:
        if not staged.exists():
            other.rename(staged)
        if old.exists():
            old.rename(other)
        raise


def previous(app):
    return app.with_name(app.name + ".previous")


def is_image(path):
    if path.is_symlink() or not path.is_file():
        return False
    with path.open("rb") as f:
        head = f.read(11)
    return head[:4] == b"\x7fELF" and head[8:] == b"AI\x02"


def install_linux(app, staged):
    backup = previous(app)
    if not is_image(app) or not is_image(staged):
        raise ValueError("Expected a regular Lessonboard AppImage.")
    if backup.is_symlink() or (backup.exists() and not is_image(backup)):
        raise ValueError("Move the existing .previous file first.")
    staged.chmod(0o755)
    saved = staged.parent / "backup"
    try:
        os.link(app, saved)
    except OSError:
        shutil.copy2(app, saved)
    saved.replace(backup)
    staged.replace(app)


def install(release, progress):
    current = installation()
    if current is None:
        raise RuntimeError("Use a packaged copy to install updates.")
    if release.name not in (WINDOWS, LINUX):
        raise ValueError("Unsupported package.")
    # Stage on the same volume. Unverified bytes never replace a running copy.
    with TemporaryDirectory(dir=current.parent, prefix=".lessonboard-update-") as folder:
        dest = Path(folder) / release.name
        download(release, dest, progress)
        if release.name == WINDOWS:
            install_windows(current, dest)
        else:
            install_linux(current, dest)


def can_restore(current):
    if current is None:
        return False
    if sys.platform == 'win32':
        return is_runtime(windows_slot(current))
    return is_image(previous(current))


def restore():
    current = installation()
    if not can_restore(current):
        raise ValueError("There is no previous version to restore.")
    if sys.platform == "win32":
        activate(current, windows_slot(current))
    else:
        with TemporaryDirectory(dir=current.parent, prefix=".lessonboard-restore-") as folder:
            staged = Path(folder) / LINUX
            shutil.copy2(previous(current), staged)
            install_linux(current, staged)
