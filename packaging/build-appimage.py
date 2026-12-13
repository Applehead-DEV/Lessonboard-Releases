"""Make a single-file Linux build from a clean Debian 13 amd64 environment."""
from hashlib import sha256
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request, urlopen

# AppImage/type2-runtime fedfad5. Never execute an unverified runtime.
RUNTIME_URL = "https://api.github.com/repos/AppImage/type2-runtime/releases/assets/657374641"
RUNTIME_DOWNLOAD = "https://github.com/AppImage/type2-runtime/releases/download/continuous/runtime-x86_64"
RUNTIME_SHA256 = "617aa77314d57c8b8e4fae9c3f0b35af7b30d5529cb69e98f64f92510ed98a46"


def runtime():
    if source := os.getenv("APPIMAGE_RUNTIME"):
        data = Path(source).read_bytes()
    else:
        request = Request(RUNTIME_URL, headers={"Accept": "application/octet-stream"})
        try:
            with urlopen(request, timeout=60) as response:
                data = response.read()
        except HTTPError as error:
            if error.code not in (403, 429):
                raise
            # Shared runners can exhaust GitHub's anonymous API quota. The
            # direct asset must still match exactly the same pinned digest.
            with urlopen(RUNTIME_DOWNLOAD, timeout=60) as response:
                data = response.read()
    if sha256(data).hexdigest() != RUNTIME_SHA256:
        raise SystemExit("AppImage runtime checksum mismatch. Check the pinned release.")
    return data


def main():
    if sys.platform != "linux" or platform.machine() != "x86_64" or not shutil.which("mksquashfs"):
        raise SystemExit("Use a Debian 13 amd64 build machine with squashfs-tools.")
    stage = Path(__file__).resolve().with_name("stage.py")
    dist = stage.parents[1] / "dist"
    dist.mkdir(exist_ok=True)
    dest = dist / "Lessonboard-x86_64.AppImage"
    with TemporaryDirectory(dir=dist) as temp:
        work = Path(temp)
        app = work / dest.name
        app.write_bytes(runtime())
        directory = work / "AppDir"
        subprocess.run([sys.executable, stage, directory, *sys.argv[1:]], check=True)
        filesystem = work / "app.squashfs"
        subprocess.run(["mksquashfs", directory, filesystem, "-noappend", "-all-root",
                        "-no-xattrs", "-comp", "zstd", "-Xcompression-level", "16",
                        "-b", "1M", "-processors", "3", "-no-progress"], check=True)
        with app.open("ab") as output, filesystem.open("rb") as source:
            shutil.copyfileobj(source, output, length=1024 * 1024)
        app.chmod(0o755)
        app.replace(dest)
    print(f"{dest} ({dest.stat().st_size / 2**20:.1f} MiB)")


if __name__ == "__main__":
    main()
