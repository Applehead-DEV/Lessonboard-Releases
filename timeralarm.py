"""A short generated chime. No files, browser, or external player needed."""
from array import array
import io
import math
import sys
import threading
import wave

RATE = 22050
_playing = threading.Lock()


def samples(volume):
    pcm = array("h")
    for note in (523.25, 659.25, 783.99):
        for i in range(RATE // 3):
            envelope = min(1, i / 180, (RATE // 3 - i) / 800) * math.exp(-5 * i / RATE)
            pcm.append(round(220 * volume * envelope * math.sin(math.tau * note * i / RATE)))
    return pcm.tobytes()


def wav(pcm):
    output = io.BytesIO()
    with wave.open(output, "wb") as sound:
        sound.setparams((1, 2, RATE, 0, "NONE", ""))
        sound.writeframes(pcm)
    return output.getvalue()


def _pulse(pcm):
    import ctypes as c

    class Spec(c.Structure):
        _fields_ = [("format", c.c_int), ("rate", c.c_uint32), ("channels", c.c_uint8)]

    lib = c.CDLL("libpulse-simple.so.0")
    ptr, string = c.c_void_p, c.c_char_p
    lib.pa_simple_new.argtypes = [string, string, c.c_int, string, string, ptr, ptr, ptr, ptr]
    lib.pa_simple_new.restype = ptr
    lib.pa_simple_write.argtypes = [ptr, ptr, c.c_size_t, ptr]
    lib.pa_simple_drain.argtypes = [ptr, ptr]
    lib.pa_simple_free.argtypes = [ptr]
    lib.pa_simple_free.restype = None
    spec = Spec(3, RATE, 1)  # PA_SAMPLE_S16LE
    stream = lib.pa_simple_new(None, b"Lessonboard", 1, None, b"Timer", c.byref(spec), None, None, None)
    if not stream:
        raise OSError("Audio output unavailable")
    try:
        if lib.pa_simple_write(stream, pcm, len(pcm), None) < 0 or lib.pa_simple_drain(stream, None) < 0:
            raise OSError("Audio playback failed")
    finally:
        lib.pa_simple_free(stream)


def chime(volume, unavailable):
    if not volume or not _playing.acquire(blocking=False):
        return

    def play():
        try:
            pcm = samples(volume)
            if sys.platform == "win32":
                import winsound
                winsound.PlaySound(wav(pcm), winsound.SND_MEMORY | winsound.SND_NODEFAULT)
            else:
                _pulse(pcm)
        except (OSError, ImportError, RuntimeError):
            unavailable()
        finally:
            _playing.release()

    threading.Thread(target=play, name="timer-alarm", daemon=True).start()
