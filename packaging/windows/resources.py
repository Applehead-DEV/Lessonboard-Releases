"""Generate the launcher icon and version macros from the application sources."""
from pathlib import Path
import runpy
import struct

import gi
gi.require_version('GdkPixbuf', '2.0')
from gi.repository import GdkPixbuf

version = runpy.run_path('updates.py')['VERSION']
parts = version.removesuffix('-alpha').split('.')
if len(parts) != 3 or any(not part.isascii() or not part.isdigit() or int(part) > 65535 for part in parts):
    raise ValueError(f'Invalid Windows version: {version}')
flags = 'VS_FF_PRERELEASE' if version.endswith('-alpha') else '0'
Path('lessonboard-version.h').write_text(
    f'#define LB_VERSION {",".join(str(int(part)) for part in parts)},0\n'
    f'#define LB_FLAGS {flags}\n'
    f'#define LB_VERSION_STRING "{version}"\n',
    encoding='ascii',
)

source = Path('packaging/io.lessonboard.Lessonboard.svg')
sizes = (16, 24, 32, 48, 64, 128, 256)
offset = 6 + 16 * len(sizes)
images = []
with open('Lessonboard.ico', 'wb') as stream:
    stream.write(struct.pack('<HHH', 0, 1, len(sizes)))
    for size in sizes:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(source), size, size, True)
        ok, png = pixbuf.save_to_bufferv('png', [], [])
        assert ok
        stream.write(struct.pack('<BBBBHHII', size % 256, size % 256, 0, 0, 1, 32, len(png), offset))
        images.append(png)
        offset += len(png)
    stream.writelines(images)

# Render the static vector once. The launcher composites the moving dot at
# native display resolution without waiting for the Python runtime.
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from splash import artwork
loader = GdkPixbuf.PixbufLoader.new_with_type('svg')
loader.set_size(896, 896)
loader.write(artwork(source).encode())
loader.close()
loader.get_pixbuf().savev('startup.png', 'png', [], [])
