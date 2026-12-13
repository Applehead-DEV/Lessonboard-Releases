#!/usr/bin/env python3
"""Build a relocatable folder on Debian 13 amd64 with the application dependencies installed."""
import gzip
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

project = Path(__file__).resolve().parents[1]
out = Path(sys.argv[1]).resolve()
out.mkdir(parents=True, exist_ok=False)
runtime = out / "runtime"
arch = "x86_64-linux-gnu"
lib = Path("lib") / arch
# Extra Debian packages can be extracted into staging roots instead of installed.
roots = [Path(s).resolve() / "usr" for s in sys.argv[2:]] + [Path("/usr")]
packages = set()


def source(relative):
    for root in roots:
        path = root / relative
        if path.exists():
            return path
    raise FileNotFoundError(relative)


def copy(path, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    if path.is_dir():
        shutil.copytree(path, dest, dirs_exist_ok=True, symlinks=True,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    else:
        shutil.copy2(path, dest)


def include(relative):
    copy(source(relative), runtime / "usr" / relative)


package = project / "packaging"
for path in [*project.glob("*.py"), project / "defaults.ini", project / "icons", project / "styles",
             project / "README.md", project / "LICENSE", project / "NOTICE.md", package / "AppRun", package / "LICENSE-runtime",
             package / "io.lessonboard.Lessonboard.desktop", package / "io.lessonboard.Lessonboard.svg"]:
    copy(path, out / path.name)
(out / ".DirIcon").symlink_to("io.lessonboard.Lessonboard.svg")
# The AppImage already compresses its contents. Let WebKit read the compiled
# rules in-place instead of decompressing a second copy on first launch.
for path in (project / "filters").iterdir():
    if path.is_file():
        copy(path, out / "filters" / path.name)
compiled = out / "filters" / "compiled"
compiled.mkdir()
for name in ("easylist", "ublock-filters", "ublock-privacy"):
    path = project / "filters/prebuilt" / f"ContentRuleList-{name}.gz"
    with gzip.open(path) as source_list, (compiled / path.stem).open("wb") as target:
        shutil.copyfileobj(source_list, target)

# Use system H.264 and AAC libraries when present. The associated plugins
# are installed after dependency resolution to avoid bundling those decoders.
media = project / "media"
copy(media / "notices", out / "media/notices")
copy(media / "README.md", out / "media/README.md")
optional = {"libgstfaad.so", "libgstopenh264.so"}
for path in (media / "linux-x86_64/lib").iterdir():
    if path.name not in {"libfaad.so.2", "libopenh264.so.8"}:
        copy(path, runtime / "usr" / lib / path.name)
plugins = runtime / "usr" / lib / "gstreamer-1.0"
for path in (media / "linux-x86_64/plugins").glob("*.so"):
    if path.name not in optional:
        copy(path, plugins / path.name)

for name in ("bin/python3.13", "bin/bwrap", "bin/xdg-dbus-proxy", "bin/gio",
             "bin/update-desktop-database", "bin/update-mime-database", "lib/python3.13",
             "lib/python3/dist-packages/gi", "lib/python3/dist-packages/cairo",
             "share/gtksourceview-4", "share/icons/Adwaita", "share/icons/hicolor/index.theme",
             "share/glib-2.0/schemas", "share/gtk-3.0", "share/poppler", "share/mime",
             "share/common-licenses", "share/fonts/truetype/dejavu"):
    include(name)

# Development-only paths contain dangling links to the builder's Python.
for path in (runtime / "usr/lib/python3.13").glob("config-*"):
    if path.is_dir():
        shutil.rmtree(path)

for name in ("webkit2gtk-4.1", "gio/modules", "libproxy", "gtk-3.0", "gdk-pixbuf-2.0",
             "gstreamer1.0/gstreamer-1.0/gst-plugin-scanner", "glib-2.0/gio-launch-desktop"):
    include(lib / name)
for module in ("coreelements", "typefindfunctions", "audioconvert", "audioresample",
               "videoconvertscale", "playback", "app", "volume", "audiomixer",
               "subparse", "ogg", "vorbis", "videofilter", "compositor"):
    include(lib / f"gstreamer-1.0/libgst{module}.so")

for name in ("Atk", "cairo", "fontconfig", "freetype2", "Gdk", "GdkPixbuf", "GdkX11",
             "Gio", "GLib", "GModule", "GObject", "Gtk", "GtkSource", "HarfBuzz",
             "JavaScriptCore", "Pango", "PangoCairo", "PangoFT2", "Poppler", "Soup",
             "WebKit2", "Xdp", "xlib", "xft"):
    files = [p for root in roots for p in (root / lib / "girepository-1.0").glob(name + "-*.typelib")]
    if not files:
        raise FileNotFoundError(name)
    for path in files:
        include(lib / "girepository-1.0" / path.name)

for name in ("libgtk-3.so.0", "libgtksourceview-4.so.0", "libpoppler-glib.so.8",
             "libwebkit2gtk-4.1.so.0", "libGLESv2.so.2", "libportal.so.1", "libpulse-simple.so.0"):
    include(lib / name)

# Include the transitive ELF dependencies, keeping the machine's C library and GPU drivers.
env = dict(os.environ, LC_ALL="C", LD_LIBRARY_PATH=":".join(str(root / lib) for root in [runtime / "usr", *roots]))
skip = re.compile(r"lib(c|m|mvec|pthread|dl|rt|anl|resolv|util|nss_.*)\.so\.")
all_files = list((runtime / "usr").rglob("*"))
binaries = [p for p in all_files if p.is_file() and (".so" in p.name or os.access(p, os.X_OK))
            and p.open("rb").read(4) == b"\x7fELF"]
for start in range(0, len(binaries), 50):
    result = subprocess.check_output(["ldd", *binaries[start:start+50]], text=True, env=env)
    for missing in re.findall(r"(\S+) => not found", result):
        raise FileNotFoundError(missing)
    for name, location in re.findall(r"(\S+) => (/\S+)", result):
        dest = runtime / "usr" / lib / name
        if not dest.exists() and not skip.match(name):
            copy(Path(location), dest)

for name in optional:
    copy(media / "linux-x86_64/plugins" / name, plugins / name)
copy(media / "bridge/libgstlibav.so", plugins / "libgstlibav.so")
for name in ("libfaad.so.2", "libopenh264.so.8", "libavcodec.so.*"):
    if list((runtime / "usr" / lib).glob(name)):
        raise RuntimeError(f"Unexpected decoder dependency {name}")

# Keep package notices and a version list alongside the native libraries.
docs = runtime / "licenses"
docs.mkdir()
for root in roots[:-1]:
    for notice in (root / "share/doc").glob("*/copyright"):
        if notice.exists():
            copy(notice, docs / notice.parent.name)
names = {p.name for p in (runtime / "usr" / lib).glob("*.so*")}
for listing in Path("/var/lib/dpkg/info").glob("*.list"):
    if any(line.rsplit("/", 1)[-1] in names for line in listing.read_text().splitlines()):
        packages.add(listing.stem.split(":")[0])
packages.update("""
python3.13 python3.13-minimal libpython3.13-stdlib libpython3.13-minimal python3-gi
python3-cairo bubblewrap libgtksourceview-4-common adwaita-icon-theme hicolor-icon-theme
fonts-dejavu-core shared-mime-info poppler-data glib-networking gstreamer1.0-plugins-base
desktop-file-utils libglib2.0-bin libgdk-pixbuf-2.0-0 libgtk-3-common gsettings-desktop-schemas
python3-gi-cairo xdg-dbus-proxy gir1.2-gtk-3.0 gir1.2-gtksource-4 gir1.2-poppler-0.18
gir1.2-webkit2-4.1 gir1.2-xdp-1.0 libportal1
""".split())
packages.update('libwebkit2gtk-4.1-0 libjavascriptcoregtk-4.1-0 gir1.2-javascriptcoregtk-4.1 gir1.2-soup-3.0'.split())
for package in sorted(packages):
    notice = Path("/usr/share/doc") / package / "copyright"
    if notice.exists():
        copy(notice, docs / package)
installed = set(subprocess.check_output(["dpkg-query", "-W", "-f=${Package}\n"], text=True).splitlines())
with (runtime / "versions.txt").open("w") as file:
    subprocess.run(["dpkg-query", "-W", "-f=${Package} ${Version} ${source:Package}\n",
                    *sorted(packages & installed)], stdout=file, check=True)
# Extra packages from staging roots are not part of the host dpkg database.
with (runtime / "versions.txt").open("a") as file:
    for root in roots[:-1]:
        for changelog in sorted((root / "share/doc").glob("*/changelog.Debian.gz")):
            if changelog.is_file() and (docs / changelog.parent.name).exists():
                with gzip.open(changelog, "rt", errors="replace") as data:
                    print(changelog.parent.name, data.readline().split(";")[0], file=file)

# SquashFS stores root ownership. A private builder umask must not make
# the files inaccessible to the desktop user.
for path in [out, *out.rglob("*")]:
    if not path.is_symlink():
        path.chmod(0o755 if path.is_dir() or path.stat().st_mode & 0o111 else 0o644)
