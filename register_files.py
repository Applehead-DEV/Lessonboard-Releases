"""Opt in to opening local Lessonboard projects from Linux file managers."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

MIME = "application/x-lessonboard"
DESKTOP = "io.lessonboard.Lessonboard.desktop"

MIME_XML = f"""<?xml version="1.0" encoding="UTF-8"?>
<mime-info xmlns="http://www.freedesktop.org/standards/shared-mime-info">
  <mime-type type="{MIME}">
    <comment>Lessonboard project</comment>
    <icon name="x-office-presentation"/>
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
    icon = DESKTOP.removesuffix(".desktop") if packaged else "x-office-presentation"
    return f"""[Desktop Entry]
Type=Application
Name=Lessonboard
Comment=Open a Lessonboard project
Icon={icon}
Terminal=false
Categories=Education;
Exec={command}"{path}"{options} %f
MimeType={MIME};
"""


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
        icon = DESKTOP.removesuffix(".desktop") + ".svg"
        target = data / "icons/hicolor/scalable/apps"
        target.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(Path(__file__).with_name(icon), target / icon)
    else:
        entry = desktop_entry(Path(__file__).resolve().with_name("lessonboard.py"))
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
