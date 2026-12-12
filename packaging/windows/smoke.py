"""Exercise the ZIP with the build toolchain off PATH."""
import ctypes
from unittest.mock import patch
import hashlib
from ctypes import wintypes
import subprocess
import time
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

root = Path(sys.argv[1])
sys.path.insert(0, str(root / 'runtime/app'))
import start
start.configure()
from lessonboard import LessonWindow, Gdk, Gtk
from canvas import visible_page_items
from codeitem import source_api
from documents import PdfDocument
from lessonfiles import lesson_snapshot
from projectfile import load_project, save_project
from pdfexport import write_pdf


def wait_for(predicate):
    deadline = time.monotonic() + 5
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("Window did not reach the expected state")
        Gtk.main_iteration_do(False)
        time.sleep(.005)


def exercise_header(window):
    def full_width():
        return (window.window_controls.get_mapped() and window.header.get_allocated_width() > 1
                and abs(window.header.get_allocated_width() - window.get_titlebar().get_allocated_width()) < 8)

    wait_for(full_width)
    assert window.header.get_parent() == window.get_titlebar()
    assert window.files.control.get_mapped() and window.theme_button.get_mapped()
    assert window.present_button.get_mapped()
    window.maximize_button.clicked()
    wait_for(lambda: window.is_maximized() and window.maximize_button.get_tooltip_text() == 'Restore')
    window.maximize_button.clicked()
    wait_for(lambda: not window.is_maximized())
    window.toggle_fullscreen()
    wait_for(lambda: window.presenting)
    assert not window.window_controls.get_visible()
    window.toggle_fullscreen()
    wait_for(lambda: not window.presenting and full_width())
    assert window.header.get_parent() == window.get_titlebar()
    print("Single toolbar, maximize, restore and fullscreen round trip passed")


def exercise_eyedropper(window):
    from colorpicker import color_hex

    def draw_swatch(widget, cr):
        cr.set_source_rgb(.2, .4, .6)
        cr.paint()
        return True

    def pump():
        end = time.monotonic() + .25
        wait_for(lambda: time.monotonic() >= end)

    user = ctypes.windll.user32
    patch = Gtk.Window(type=Gtk.WindowType.POPUP)
    patch.set_default_size(120, 120)
    patch.move(30, 30)
    patch.connect("draw", draw_swatch)
    patch.show_all()
    window.line_color.clicked()
    dialog = window.color_dialog
    dialog.chooser.set_rgba(Gdk.RGBA(1, 0, 0, .6))
    pump()
    dialog.eyedropper.clicked()
    pump()
    assert dialog._grab, dialog.error.get_text()
    assert user.SetCursorPos(80, 80)
    pump()
    user.mouse_event(2, 0, 0, 0, 0)  # primary down
    user.mouse_event(4, 0, 0, 0, 0)  # primary up
    wait_for(dialog.get_visible)
    assert not dialog._grab and not dialog.error.get_visible(), dialog.error.get_text()
    sampled = color_hex(dialog.chooser.get_rgba())
    assert sampled == "#33669999", sampled
    print("Windows eyedropper sampled", sampled, "and preserved opacity")
    dialog.eyedropper.clicked()
    pump()
    user.keybd_event(0x1b, 0, 0, 0)
    user.keybd_event(0x1b, 0, 2, 0)
    wait_for(dialog.get_visible)
    assert not dialog._grab and color_hex(dialog.chooser.get_rgba()) == sampled
    print("Windows eyedropper Escape restored the dialog")
    dialog.response(Gtk.ResponseType.CANCEL)
    patch.destroy()


def exercise_line_color(window):
    board = window.board
    pen = window.prefs.ink
    window.line_button.set_active(True)
    window.line_color.clicked()
    window.color_dialog.chooser.set_rgba(Gdk.RGBA(.2, .4, .6, 1))
    window.color_dialog.response(Gtk.ResponseType.OK)
    window.set_line_style("both")
    x, y, width, height = board._geometry()
    board._begin(None, x + width * .25, y + height * .4)
    board._end(None, width * .2, 20)
    arrow, = board.visible_items()
    assert arrow.style == "both" and arrow.rgb == (.2, .4, .6)
    window.select_tool("pointer")
    board._selection.select((arrow,))
    assert window.stroke_color.get_visible()
    window.stroke_color.clicked()
    window.color_dialog.chooser.set_rgba(Gdk.RGBA(1, 0, 0, 1))
    window.color_dialog.response(Gtk.ResponseType.OK)
    assert board.selected_stroke().rgb == (1, 0, 0)
    window.undo()
    assert board.selected_stroke() is arrow
    window.redo()
    assert board.selected_stroke().rgb == (1, 0, 0)
    assert window.prefs.ink == pen
    print("Stroke color, double arrow and undo/redo passed")


def exercise_update(window, project):
    import updates
    archive = Path("Lessonboard-Windows-x64.zip")
    expected = hashlib.file_digest(archive.open("rb"), "sha256").hexdigest()
    candidate = updates.Release("0.1.1", updates.WINDOWS, archive.stat().st_size, expected, "Update test")
    with patch("updates.check", return_value=candidate), patch("updates._open", side_effect=lambda _: archive.open("rb")):
        window.files.updates.clicked()
        def prompt():
            return next((d for d in Gtk.Window.list_toplevels() if isinstance(d, Gtk.MessageDialog)
                         and d.get_visible() and d.get_widget_for_response(Gtk.ResponseType.ACCEPT)), None)
        wait_for(prompt)
        dialog = prompt()
        dialog.response(Gtk.ResponseType.ACCEPT)
        deadline = time.monotonic() + 60
        while window.files.updates.get_sensitive() and time.monotonic() < deadline:
            Gtk.main_iteration_do(False)
            time.sleep(.005)
        assert not window.files.updates.get_sensitive(), dialog.get_property('secondary-text')
        dialog.response(Gtk.ResponseType.CANCEL)
    assert (root / ".lessonboard-alt").is_file()
    exercise_launcher(project, "runtime-alt")
    alternate = root / "runtime-alt"
    with patch("updates.installation", return_value=alternate):
        updates.restore()
    assert not (root / ".lessonboard-alt").exists()
    exercise_launcher(project)
    print("Verified update from ZIP, launch with alternate runtime and restore passed")


def exercise_launcher(project, slot="runtime"):
    user = ctypes.windll.user32
    user.FindWindowW.restype = ctypes.c_void_p
    started = time.monotonic()
    subprocess.run([root / 'Lessonboard.exe', project], timeout=10, check=True)
    while time.monotonic() - started < 25:
        handle = user.FindWindowW(None, f"{project.name} · Lessonboard")
        if handle:
            pid = wintypes.DWORD()
            user.GetWindowThreadProcessId(ctypes.c_void_p(handle), ctypes.byref(pid))
            kernel = ctypes.windll.kernel32
            kernel.OpenProcess.restype = wintypes.HANDLE
            proc = wintypes.HANDLE(kernel.OpenProcess(0x1000, False, pid))
            exe = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(exe))
            assert kernel.QueryFullProcessImageNameW(proc, 0, exe, ctypes.byref(size))
            kernel.CloseHandle(proc)
            assert Path(exe.value).is_relative_to(root / slot), exe.value
            outer, origin = wintypes.RECT(), wintypes.POINT()
            assert user.GetWindowRect(ctypes.c_void_p(handle), ctypes.byref(outer))
            assert user.ClientToScreen(ctypes.c_void_p(handle), ctypes.byref(origin))
            print('Native top inset', origin.y - outer.top)
            assert origin.y - outer.top < user.GetSystemMetrics(4)  # SM_CYCAPTION
            print("Lessonboard.exe opened a named project in %.2fs" % (time.monotonic() - started))
            user.PostMessageW(ctypes.c_void_p(handle), 0x0010, 0, 0)  # WM_CLOSE
            for _ in range(80):
                if not user.IsWindow(ctypes.c_void_p(handle)):
                    return
                time.sleep(.1)
            raise RuntimeError("Launched window did not close")
        time.sleep(.1)
    raise RuntimeError("Lessonboard.exe did not open the project")


print('GTK', Gtk.get_major_version(), 'GtkSource', source_api())
assert source_api()
w = LessonWindow(None)
w.add_blank_page()
exercise_header(w)
exercise_eyedropper(w)
exercise_line_color(w)
pages = lesson_snapshot(w)
with TemporaryDirectory() as temp:
    path = Path(temp) / 'Math lesson é.lb'
    save_project(path, pages, 0)
    loaded, _ = load_project(path)
    assert len(loaded) == 1
    arrow, = visible_page_items(loaded[0][2])
    assert arrow.style == "both" and arrow.rgb == (1, 0, 0)
    pdf = path.with_suffix('.pdf')
    write_pdf(pdf, pages)
    assert PdfDocument(pdf).render(0).get_width() > 0
    original = pdf.read_bytes()
    with pdf.open('rb'):
        try:
            write_pdf(pdf, pages)
        except PermissionError:
            assert pdf.read_bytes() == original and not list(Path(temp).glob('.lessonboard-*'))
        else:
            raise AssertionError("Expected Windows to protect the open PDF")
    assert not w.files.directory.is_relative_to(root)
    w.files.directory = Path(temp) / 'recovery'
    w.files.changed()
    w.files.autosave()
    deadline = time.monotonic() + 8
    while w.files.writing and time.monotonic() < deadline:
        Gtk.main_iteration_do(False)
        time.sleep(.005)
    assert not w.files.writing and w.files.recovery != path
    assert len(load_project(w.files.recovery)[0]) == 1
    print('Locked PDF and separate autosave passed')
    exercise_update(w, path)
print('Portable editor, save, reopen and PDF round trip passed')
w.destroy()
