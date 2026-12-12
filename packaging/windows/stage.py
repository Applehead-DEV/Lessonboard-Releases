"""Assemble a standalone folder from a dedicated MSYS2 UCRT64 environment."""
from pathlib import Path
from shutil import copy2, copytree, ignore_patterns
import sys

root = Path(__file__).resolve().parents[2]
prefix = Path(sys.prefix)
out = root / 'dist/Lessonboard'
runtime = out / 'runtime'
app = runtime / 'app'
app.mkdir(parents=True)
print('Python', sys.version, prefix)
copy2(root / 'Lessonboard.exe', out)
copy2(root / 'lessonweb.dll', app)
copy2(root / 'packaging/io.lessonboard.Lessonboard.svg', app)
for path in [*root.glob('*.py'), root / 'defaults.ini', root / 'LICENSE', root / 'NOTICE.md', root / 'packaging/windows/start.py']:
    copy2(path, app)
for name in ('styles', 'icons', 'filters'):
    copytree(root / name, app / name, ignore=ignore_patterns('prebuilt'))
bin_dir = runtime / 'bin'
bin_dir.mkdir()
for mask in ('*.dll', 'python.exe', 'pythonw.exe', 'gdk-pixbuf-query-loaders.exe'):
    for path in (prefix / 'bin').glob(mask):
        copy2(path, bin_dir)
for file in ('python.exe', 'pythonw.exe', 'libgtk-3-0.dll'):
    assert (bin_dir / file).exists(), file
for name in ('lib/python%d.%d' % sys.version_info[:2], 'lib/girepository-1.0',
             'lib/gdk-pixbuf-2.0', 'share/glib-2.0/schemas', 'share/gtksourceview-4',
             'share/icons', 'share/licenses', 'share/poppler', 'share/gtk-3.0', 'etc/fonts'):
    if (prefix / name).is_dir():
        copytree(prefix / name, runtime / name, ignore=ignore_patterns('__pycache__', '*.pyc', '*.a', 'test', 'tests'))
    else:
        print('No optional directory', name)
copy2(root / 'packages.txt', runtime)
copy2(root / 'sdk/LICENSE.txt', runtime / 'WebView2-LICENSE.txt')
print('Staged', sum(p.stat().st_size for p in out.rglob('*') if p.is_file()) // 2**20, 'MiB')
