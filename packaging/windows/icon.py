"""Build an Explorer icon from the same SVG used by the GTK window."""
from pathlib import Path
import struct

import gi
gi.require_version('GdkPixbuf', '2.0')
from gi.repository import GdkPixbuf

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
