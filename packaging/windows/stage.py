"""Assemble a standalone folder from a dedicated MSYS2 UCRT64 environment."""
from pathlib import Path
import py_compile
from shutil import copy2, copytree, ignore_patterns
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile


def stage_python(prefix, runtime, app):
    version = '%d.%d' % sys.version_info[:2]
    lib = Path('lib') / ('python' + version)
    archive = lib.with_name('python' + version.replace('.', '') + '.zip')
    # CPython searches this path before the loose modules. Fail the build if
    # the MSYS2 layout changes instead of shipping an unusable archive.
    if prefix / archive not in map(Path, sys.path):
        raise RuntimeError(f'Expected {archive} on the embedded Python search path')

    # Keep the interpreter landmark, bootstrap codecs, extension modules and
    # packages with adjacent data files on disk. Retain all license files.
    loose = {'os.py', 'encodings', 'lib-dynload', 'site-packages', 'sysconfig'}
    exclude = ignore_patterns('__pycache__', '*.pyc', '*.a', 'test', 'tests',
                              '_test*.pyd', '_ctypes_test*.pyd', 'xx*.pyd',
                              '_xxtest*.pyd', '_tkinter*.pyd')
    tools = {'ensurepip', 'idlelib', 'venv', 'tkinter', 'turtle.py', 'turtledemo',
             'Tools', 'config-' + version}

    # One uncompressed archive avoids opening and compiling hundreds of
    # source files on every launch. The outer download ZIP handles compression.
    (runtime / lib).mkdir(parents=True)
    with TemporaryDirectory() as tmp, ZipFile(runtime / archive, 'x') as bundle:
        def skip(directory, names):
            rel = Path(directory).relative_to(prefix / lib)
            ignored = exclude(directory, names)
            if not rel.parts:
                ignored.update(tools)
            for name in names:
                path = rel / name
                if name in ignored or path.parts[0] in loose or path.suffix != '.py':
                    continue
                compiled = py_compile.compile(
                    str(prefix / lib / path), cfile=str(Path(tmp) / 'module.pyc'),
                    dfile=path.as_posix(), doraise=True,
                    invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
                bundle.write(compiled, path.as_posix() + 'c')
                ignored.add(name)
            return ignored

        copytree(prefix / lib, runtime / lib, ignore=skip, dirs_exist_ok=True)
    for directory in sorted((runtime / lib).rglob('*'), reverse=True):
        if directory.is_dir() and not any(directory.iterdir()):
            directory.rmdir()

    # Keep editable sources. Hash validation works even when extraction
    # changes timestamps and never uses stale bytecode after a source edit.
    for folder in (app, runtime / lib / 'site-packages' / 'gi'):
        for path in folder.rglob('*.py'):
            py_compile.compile(str(path), dfile=path.relative_to(folder).as_posix(),
                               doraise=True, invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH)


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
        if path.name in {'tk86.dll', 'tcl86.dll'}:  # Only used by _tkinter
            continue
        copy2(path, bin_dir)
for file in ('python.exe', 'pythonw.exe', 'libgtk-3-0.dll'):
    assert (bin_dir / file).exists(), file
stage_python(prefix, runtime, app)
for name in ('lib/girepository-1.0',
             'lib/gdk-pixbuf-2.0', 'share/glib-2.0/schemas', 'share/gtksourceview-4',
             'share/icons', 'share/licenses', 'share/poppler', 'share/gtk-3.0', 'etc/fonts'):
    if (prefix / name).is_dir():
        copytree(prefix / name, runtime / name, ignore=ignore_patterns('__pycache__', '*.pyc', '*.a', 'test', 'tests'))
    else:
        print('No optional directory', name)
copy2(root / 'packages.txt', runtime)
copy2(root / 'sdk/LICENSE.txt', runtime / 'WebView2-LICENSE.txt')
print('Staged', sum(p.stat().st_size for p in out.rglob('*') if p.is_file()) // 2**20, 'MiB')
