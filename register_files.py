"""Opt in to opening local Lessonboard projects from Linux file managers."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

MIME = "application/x-lessonboard"
APP_ID = "io.lessonboard.Lessonboard"
DESKTOP = APP_ID + ".desktop"
# The portable packages stage the very same SVG beside this module.
ICON = Path(__file__).resolve().with_name(APP_ID + ".svg")
if not ICON.is_file():
    ICON = ICON.parent / "packaging" / ICON.name

MIME_XML = f"""<?xml version="1.0" encoding="UTF-8"?>
<mime-info xmlns="http://www.freedesktop.org/standards/shared-mime-info">
  <mime-type type="{MIME}">
    <comment>Lessonboard project</comment>
    <icon name="{APP_ID}"/>
    <sub-class-of type="application/zip"/>
    <glob pattern="*.lb"/>
    <glob pattern="*.lessonboard"/>
  </mime-type>
</mime-info>
"""


def desktop_entry(script, *, packaged=False, extract=False):
    # Escape Exec quoting, then the desktop entry's own backslash escapes.
    path = str(script)
    if any(c in path for c in "\r\n"):
        raise ValueError("Move Lessonboard to a folder without line breaks first.")
    for char in ('\\', '"', '$', '`'):
        path = path.replace(char, '\\' + char)
    path = path.replace('\\', '\\\\').replace('%', '%%')
    command = "" if packaged else "/usr/bin/python3 "
    options = " --appimage-extract-and-run" if packaged and extract else ""
    return f"""[Desktop Entry]
Type=Application
Name=Lessonboard
Comment=Open a Lessonboard project
Icon={APP_ID}
StartupWMClass=Lessonboard
Terminal=false
Categories=Education;
Exec={command}"{path}"{options} %f
MimeType={MIME};
"""


def install_icon(data):
    target = data / "icons/hicolor/scalable/apps" / ICON.name
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.is_symlink() and (not target.exists() or target.read_bytes() != ICON.read_bytes()):
        shutil.copyfile(ICON, target)


def refresh_registered_icon():
    """Refresh only a previously registered launcher, without touching MIME settings."""
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    launcher = data / "applications" / DESKTOP
    if not data.is_absolute() or not launcher.is_file() or launcher.is_symlink():
        return
    text = launcher.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    legacy = "Icon=x-office-presentation\n"
    current = f"Icon={APP_ID}\n"
    if "Name=Lessonboard\n" in lines and (current in lines or legacy in lines):
        install_icon(data)
        if legacy in lines:
            lines[lines.index(legacy)] = current
            launcher.write_text("".join(lines), encoding="utf-8")


def register(appimage=None):
    if not sys.platform.startswith("linux") or os.geteuid() == 0:
        raise ValueError("Run this as your regular Linux desktop user.")
    for command in ("update-mime-database", "gio"):
        if not shutil.which(command):
            raise ValueError(f"Desktop integration needs the {command} command.")
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    if not data.is_absolute():
        raise ValueError("XDG_DATA_HOME must be an absolute path.")
    if appimage is not None:
        appimage = Path(appimage)
        if not appimage.is_absolute() or not appimage.is_file() or not os.access(appimage, os.X_OK):
            raise ValueError("Open the AppImage from its permanent location first.")
        # On desktops without FUSE, preserve the fallback used at registration.
        extracted = Path(os.environ.get("APPDIR", "")).name.startswith("appimage_extracted_")
        entry = desktop_entry(appimage, packaged=True, extract=extracted)
    else:
        entry = desktop_entry(Path(__file__).resolve().with_name("lessonboard.py"))
    install_icon(data)
    apps = data / "applications"
    mime = data / "mime"
    apps.mkdir(parents=True, exist_ok=True)
    (mime / "packages").mkdir(parents=True, exist_ok=True)
    (apps / DESKTOP).write_text(entry, encoding="utf-8")
    (mime / "packages" / "lessonboard.xml").write_text(MIME_XML, encoding="utf-8")
    subprocess.run(["update-mime-database", mime], check=True)
    if shutil.which("update-desktop-database"):
        subprocess.run(["update-desktop-database", apps], check=True)
    subprocess.run(["gio", "mime", MIME, DESKTOP], check=True)


if __name__ == "__main__":
    try:
        register()
    except (OSError, subprocess.CalledProcessError, ValueError) as error:
        sys.exit(f"Couldn’t register Lessonboard. {error}")
    print("Lessonboard now opens .lb and .lessonboard projects for this user.")
