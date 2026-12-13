"""Optional, process-local GStreamer fallbacks for WebKitGTK."""
import os
from pathlib import Path
import sys


SYSTEM_DIRS = (Path("/usr/lib/gstreamer-1.0"), Path("/usr/lib/x86_64-linux-gnu/gstreamer-1.0"))


NVIDIA_VERSION = Path("/sys/module/nvidia/version")
NVIDIA_INFO = Path("/proc/driver/nvidia/version")


def _avoid_nvidia_gl_crash():
    # With 620.85.02, attaching GStreamer's OpenGL framebuffer can raise
    # SIGFPE inside libnvidia-eglcore. Leave WebKit page compositing alone.
    if "WEBKIT_GST_DISABLE_GL_SINK" in os.environ:
        return
    try:
        version = NVIDIA_VERSION.read_text().strip()
    except OSError:
        try:
            # Some systems only expose the NVRM version in procfs.
            version = NVIDIA_INFO.read_text().partition("\n")[0]
        except OSError:
            return
    if "620.85.02" in version.split():
        os.environ["WEBKIT_GST_DISABLE_GL_SINK"] = "1"


def configure_media():
    if sys.platform != "linux" or os.uname().machine != "x86_64":
        return None
    _avoid_nvidia_gl_crash()
    root = Path(__file__).resolve().parent / "media" / "linux-x86_64"
    plugins = root / "plugins"
    if not plugins.is_dir():
        return None

    # Prefer the distro's native and security-updated plugins. Respect custom
    # GStreamer paths, including intentionally restricted environments.
    configured = os.environ.get("GST_PLUGIN_SYSTEM_PATH_1_0")
    if configured is not None or "GST_PLUGIN_SYSTEM_PATH" in os.environ:
        return root if str(plugins) in (configured or "").split(os.pathsep) else None
    system = next((p for p in SYSTEM_DIRS if (p / "libgstcoreelements.so").exists()), None)
    if not system:
        return None
    # Use the distro's own libav plugin first. The optional Debian bridge
    # requires the matching FFmpeg 7 ABI and ships no FFmpeg libraries.
    bridge = root.parent / "bridge"
    use_bridge = (not (system / "libgstlibav.so").is_file()
                  and (bridge / "libgstlibav.so").is_file()
                  and all((system.parent / lib).is_file() for lib in
                          ("libavcodec.so.61", "libavformat.so.61", "libavfilter.so.10", "libavutil.so.59")))
    if not use_bridge and all((system / file.name).is_file() for file in plugins.glob("*.so")):
        return None

    search = [str(system), str(plugins)]
    if use_bridge:
        search.append(str(bridge))
    os.environ["GST_PLUGIN_SYSTEM_PATH_1_0"] = os.pathsep.join(search)
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    os.environ.setdefault("GST_REGISTRY_1_0", str(cache / "lessonboard" / "gst-registry.bin"))
    # Only add a library search directory for WebKit children if needed.
    if any(not (system.parent / lib.name).exists() for lib in (root / "lib").glob("*.so.*")):
        paths = [os.environ.get("LD_LIBRARY_PATH"), str(system.parent), str(root / "lib")]
        os.environ["LD_LIBRARY_PATH"] = os.pathsep.join(filter(None, paths))
    return root
