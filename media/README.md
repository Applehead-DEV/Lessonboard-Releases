# Browser video support for Linux

The public AppImage uses GStreamer with VP9 and Opus for WebM. It omits the OpenH264 and FAAD2 decoder libraries. Their plugins can use compatible versions on the host. The optional GStreamer libav plugin can also use compatible system FFmpeg 7 libraries. It is copied without its FFmpeg dependencies. See [Cisco’s terms](https://www.openh264.org/BINARY_LICENSE.txt) and [Via LA AAC](https://www.via-la.com/licensing-programs/aac/).

The following inventory includes the two decoder libraries used in private testing. They are absent from the public source ZIP too.

Lessonboard uses the host's WebKitGTK engine and GStreamer. On x86-64 Linux, it checks for missing media plugins the first time a browser block opens. When needed it adds the local fallback after the native plugins in the search path for this process. It does not install packages or change system configuration. The fallback needs GStreamer 1.26 or newer, the base libraries, and their usual runtime dependencies. The browser can use PulseAudio or the PipeWire PulseAudio service for sound.

On Linux x86-64 with NVIDIA driver 620.85.02, Lessonboard disables WebKit’s GStreamer OpenGL video sink when starting the browser. This avoids a reported driver crash during video startup. WebKit page compositing stays enabled. Video may use more CPU. An existing `WEBKIT_GST_DISABLE_GL_SINK` setting takes precedence. Other driver versions keep WebKit’s default.

These are unmodified files from Debian 13 amd64 packages. See the files in `notices` for copyright and license terms. Code from FAAD2 is copyright (c) Nero AG, www.nero.com. No patents or licenses for distribution of H.264/AAC are implied. Before any distribution, review licenses, corresponding source obligations and codec patent requirements. These files do not update with the OS. Refresh them when security fixes become available.

| Debian binary package | Version | Upstream and Debian sources | Included modules |
|---|---|---|---|
| gstreamer1.0-libav | [gst-libav1.0](https://snapshot.debian.org/package/gst-libav1.0/1.26.2-1%2Bdeb13u1/) | libgstlibav.so in bridge |
| gstreamer1.0-plugins-base | 1.26.2-1+deb13u2 | [gst-plugins-base1.0](https://snapshot.debian.org/package/gst-plugins-base1.0/1.26.2-1%2Bdeb13u2/) | opus |
| gstreamer1.0-plugins-good | 1.26.2-1+deb13u2 | [gst-plugins-good1.0](https://snapshot.debian.org/package/gst-plugins-good1.0/1.26.2-1%2Bdeb13u2/) | audiofx, audioparsers, autodetect, isomp4, matroska, pulseaudio, vpx |
| gstreamer1.0-plugins-bad | 1.26.2-3+deb13u3 | [gst-plugins-bad1.0](https://snapshot.debian.org/package/gst-plugins-bad1.0/1.26.2-3%2Bdeb13u3/) | faad, openh264, opusparse, subenc, videoparsersbad |
| libfaad2 | 2.11.2-1 | [faad2](https://snapshot.debian.org/package/faad2/2.11.2-1/) | libfaad.so.2 |
| libopenh264-8 | 2.6.0+dfsg-2 | [openh264](https://snapshot.debian.org/package/openh264/2.6.0%2Bdfsg-2/) | libopenh264.so.8 |
| libopus0 | 1.5.2-2 | [opus](https://snapshot.debian.org/package/opus/1.5.2-2/) | libopus.so.0 |
| libvpx9 | 1.15.0-2.1+deb13u1 | [libvpx](https://snapshot.debian.org/package/libvpx/1.15.0-2.1%2Bdeb13u1/) | libvpx.so.9 |

## Verification

From this directory run `sha256sum -c SHA256SUMS`. To reproduce the files, obtain the exact amd64 packages above from a signed Debian archive. Extract with `dpkg-deb -x`. Copy the listed `libgst*.so` plugins from `usr/lib/x86_64-linux-gnu/gstreamer-1.0`, and the four libraries from `usr/lib/x86_64-linux-gnu` following the library symlinks. Preserve the copyright notices from `usr/share/doc`.
