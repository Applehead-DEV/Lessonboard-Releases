"""Entry point for the extracted Windows application."""
import ctypes
import os
from pathlib import Path
import runpy
import sys


def configure():
    app = Path(__file__).resolve().parent
    runtime = app.parent
    sys.path.insert(0, str(app))
    os.environ['PATH'] = str(runtime / 'bin') + os.pathsep + os.environ['PATH']
    os.environ['GI_TYPELIB_PATH'] = str(runtime / 'lib/girepository-1.0')
    os.environ['XDG_DATA_DIRS'] = str(runtime / 'share')
    os.environ['GSETTINGS_SCHEMA_DIR'] = str(runtime / 'share/glib-2.0/schemas')
    os.environ['XDG_CONFIG_HOME'] = os.environ['LOCALAPPDATA']
    os.environ['XDG_STATE_HOME'] = os.environ['LOCALAPPDATA']
    os.environ['LESSONBOARD_WINDOWS_EXE'] = str(runtime.parent / 'Lessonboard.exe')
    return app


if __name__ == '__main__':
    try:
        configure()
        # Use the packaged, source-validated bytecode for the main module too.
        runpy.run_module('lessonboard', run_name='__main__', alter_sys=True)
    except (Exception, SystemExit) as error:
        if isinstance(error, SystemExit) and not error.code:
            raise
        ctypes.windll.user32.MessageBoxW(None, f"Could not start Lessonboard.\n{error}", "Lessonboard", 16)
        raise
