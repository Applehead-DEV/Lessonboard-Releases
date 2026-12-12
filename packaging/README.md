# Linux preview build

Use a clean Debian 13 amd64 build machine. Install these build dependencies there.

```sh
sudo apt install squashfs-tools python3 python3-gi python3-gi-cairo python3-cairo gir1.2-gtk-3.0 gir1.2-gtksource-4 gir1.2-poppler-0.18 gir1.2-webkit2-4.1 gir1.2-xdp-1.0 bubblewrap xdg-dbus-proxy glib-networking libglib2.0-bin libgles2 libproxy1v5 gstreamer1.0-plugins-base libgstreamer-plugins-bad1.0-0 libpulse0 libgdk-pixbuf2.0-bin librsvg2-common poppler-data fonts-dejavu-core adwaita-icon-theme shared-mime-info desktop-file-utils gsettings-desktop-schemas
python3 packaging/build-appimage.py
```

The builder verifies the pinned AppImage runtime, then writes `dist/Lessonboard-x86_64.AppImage`. For offline builds set `APPIMAGE_RUNTIME` to the matching runtime file. Additional arguments can supply trusted Debian package roots with their own `usr` directories. The builder inspects native dependencies using `ldd`.

Target recent x86-64 Linux desktops with glibc, user namespaces and overlay filesystem support. The bundled Bubblewrap overlays libraries privately for GTK and WebKit. Graphics drivers, sound service, certificates and display come from the host. If FUSE mounting fails, run `./Lessonboard-x86_64.AppImage --appimage-extract-and-run`. This uses extra temporary space. Register from that session to keep using the fallback.

Before redistribution, refresh the libraries and review license, corresponding source and codec obligations. See the [media notes](../media/README.md) and [filter sources](../filters/README.md).
