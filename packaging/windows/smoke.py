"""Exercise the ZIP with the build toolchain off PATH."""
import ctypes
from types import SimpleNamespace
from unittest.mock import Mock, patch
import hashlib
import os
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


def exercise_shapes(window):
    from imagecrop import ImageCrop
    from shapes import SHAPES
    board = window.board
    window.select_tool("pen")
    old = window.transparency.get_value()
    window.transparency.set_value(45)
    window.edit_slot(window.prefs.color_slot)
    assert not window.color_dialog.chooser.get_use_alpha()
    event = Gdk.Event.new(Gdk.EventType.TOUCH_BEGIN)
    event.window = board.get_window()
    assert window.color_dialog.emit("event", event)
    assert window.color_dialog is None
    for kind in ("quadrant", "axes"):
        window.shape_button.set_active(True)
        choice = window.shape_choices[kind]
        assert isinstance(choice.get_child(), Gtk.Image) and SHAPES[kind] in choice.get_tooltip_text()
        choice.clicked()
        x, y, width, height = board._geometry()
        board._begin(None, x+width/2, y+height/2)
        board._end(None, 0, 0)
        item = board.selected_shape
        assert item.kind == kind and item.opacity == 1 and board.crop_target is item
        x, y, u, v = dict(ImageCrop(item).bars(board._geometry()))["e"]
        board._begin(None, (x+u)/2, (y+v)/2)
        board._end(None, -20, 0)
        assert board.selected_shape.crop
        window.undo()
        assert board.selected_shape is item
        window.undo()
        assert not board.visible_items()
    window.select_tool("pen")
    assert board._opacity == .55
    window.transparency.set_value(old)


def exercise_group(window):
    from canvas import Stroke, visible_layers
    from pageitems import ImageItem, ShapeItem, TableItem
    board = window.board
    window.select_tool("pointer")
    from imagecrop import ImageCrop
    original = len(board._strokes)
    table = TableItem((.17, .3), .14, .1, (("x", "y"),))
    axes = ShapeItem("axes", (.45, .4), .17, .17, (0, 0, 0), .005, 1)
    ink = Stroke((.7, 0, 0), .005, [(.42, .41), (.46, .39)])
    board.insert_items([table, axes], [ink])
    board._selection.select((ink,))
    wait_for(window.pen_arrow.get_mapped)
    window.pen_arrow.clicked()
    assert board.selected_stroke().end_arrow
    board._selection.select((table, axes, board.selected_stroke()))
    wait_for(window.group_button.get_mapped)
    window.group_button.clicked()
    assert board.is_grouped_selection()
    wait_for(window.ungroup_button.get_mapped)
    assert window.code_pin.get_mapped() and all(b.get_mapped() for b in window.flip_buttons)
    x, y, w, h = board.selection_rect()
    board._selection.begin(x+w, y+h, shift=False)
    board._selection.end(.15*w, .15*h)
    assert board.selection_rect()[2] > w
    assert window.selection_host.get_mapped() and window.selection_host.get_has_window()
    for button in (window.ungroup_button, *window.flip_buttons, window.code_pin, window.selection_more):
        assert button.get_tooltip_text()
    for horizontal in (True, False):
        x, y, width, height = board.selection_rect()
        board._selection.begin(x+width*(1 if horizontal else .5), y+height*(.5 if horizontal else 1), shift=False)
        board._selection.end(10 if horizontal else 0, 0 if horizontal else 10)
        assert board.selection_rect()[2 if horizontal else 3] > (width if horizontal else height)
    x, y, u, v = dict(ImageCrop(board.crop_target).bars(board._geometry()))["w"]
    board._begin(None, (x+u)/2, (y+v)/2)
    board._end(None, 12, 0)
    assert all(obj.group_clip for obj in board.selected_objects)
    window.flip_buttons[0].clicked()
    assert board.is_grouped_selection() and board.visible_items()[1].flip_x
    window.code_pin.clicked()
    image = board.visible_items()[-1]
    assert isinstance(image, ImageItem) and image.group_id is None
    with TemporaryDirectory() as folder:
        path = Path(folder) / 'Grouped.lb'
        save_project(path, lesson_snapshot(window), 0)
        pages, _ = load_project(path)
        layers = visible_layers(pages[0][2])
        assert len(layers) == 4 and all(o.group_id == layers[0].group_id for o in layers[:3])
        assert layers[0].group_id and not layers[-1].group_id
        assert any(isinstance(o, Stroke) and o.end_arrow for o in layers)
        assert layers[0].group_clip and all(obj.group_clip == layers[0].group_clip for obj in layers[:3])
    board._selection.select([board.visible_items()[0]])
    assert len(board.selected_objects) == 3
    window.ungroup_button.clicked()
    assert not any(o.group_id or o.group_clip for o in board.selected_objects)
    for _ in range(len(board._strokes)-original):
        window.undo()
    assert not visible_layers(board._strokes)
    print("Grouping, scaling, flip, pin, reopen, ungroup and undo passed")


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
    vx, vy = board.selected_stroke().vector
    for i, vector in enumerate(((-vx, vy), (-vx, -vy))):
        control = window.flip_buttons[i]
        assert control.get_visible() and control.get_tooltip_text().startswith("Flip ")
        control.clicked()
        assert board.selected_stroke().vector == vector
    window.undo()
    window.undo()
    assert board.selected_stroke().vector == (vx, vy)
    print("Stroke color, double arrow and undo/redo passed")


def exercise_timer(window):
    import winsound
    import timeralarm

    assert callable(winsound.PlaySound)
    assert timeralarm.wav(timeralarm.samples(50))[:4] == b"RIFF"
    w = window
    assert w.timer_button.get_mapped()
    w.timer_button.clicked()
    panel = w.timers.settings
    panel.minutes.set_value(0)
    panel.seconds.set_value(1)
    panel.volume.set_value(0)
    panel.accept.clicked()
    timer, = w.timers.cards
    wait_for(timer.get_mapped)
    from timers import MIN_WIDTH, timer_limit
    overlay = window.overlay
    assert timer.width == w.timers.start_size()
    timer.resize_from(timer.x, timer.y, timer.width, -9999, False)
    overlay.queue_allocate()
    wait_for(lambda: timer.get_allocated_width() == MIN_WIDTH)
    timer.resize_from(timer.x, timer.y, MIN_WIDTH, 9999, True)
    overlay.queue_allocate()
    wait_for(lambda: timer.get_allocated_width() == timer_limit(overlay))
    timer.pin.clicked()
    assert timer.clock.page is None
    wait_for(lambda: timer.clock.state == "Time’s up")
    timer.play.clicked()
    assert timer.clock.state == "Ready" and timer.value == 1
    timer.extra.clicked()
    assert timer.value == 61
    timer.less.clicked()
    assert timer.value == 1
    timer.less.clicked()
    assert timer.value == 0 and timer.clock.state == "Time’s up"
    timer.play.clicked()
    timer.more.clicked()
    w.timers.settings.shrink()
    assert timer.compact
    wait_for(lambda: timer.get_allocated_width() == timer.width)
    assert timer.target(1, 1) is timer.top_grip
    timer.resize_from(12, 12, timer.width, -48, False)
    overlay.queue_allocate()
    wait_for(lambda: timer.get_allocated_width() == timer.width)
    assert timer.target(timer.width-1, 2) is timer.top_right_grip
    assert timer.target(1, timer.get_allocated_height()-1) is timer.bottom_left_grip
    assert timer.target(timer.width-1, timer.get_allocated_height()-1) is timer.bottom_grip
    timer.show_handle()
    wait_for(timer.floating_grip.get_mapped)
    timer.park("right", .5)
    assert not timer.floating_grip.get_visible()
    assert timer.parked in w.timers.parked_here() and not timer.get_visible()
    w.timers.restore(timer.parked)
    assert timer.get_visible()
    timer.expand.clicked()
    timer.pin.clicked()
    assert timer.clock.page is w.pages[w.index]
    w.timers.remove(timer)
    from lessonclock import Clock
    watch = w.timers.add(Clock(w.pages[0], 300, 0, True))
    watch.set_compact(True)
    wait_for(lambda: watch.get_allocated_width() == watch.width)
    watch.park("left", .5)
    assert watch.parked in w.timers.parked_here()
    w.timers.restore(watch.parked)
    watch.resize_from(50, 30, watch.width, -32, True)
    overlay.queue_allocate()
    wait_for(lambda: watch.get_allocated_width() == watch.width)
    with patch("timers.Gtk.MessageDialog", side_effect=AssertionError("unexpected dialog")):
        w.timers.open(watch).delete.clicked()
    assert not w.timers.cards and not w.timers.source
    # A direct .clicked() misses native GTK input windows over the scaled icon.
    for stopwatch in (False, True):
        card = w.timers.add(Clock(w.pages[0], 300, 0, stopwatch))
        wait_for(card.get_mapped)
        started = card.clock.started
        card.set_compact(True)
        card.x, card.y, card.width = 80, 80, 240
        overlay.queue_allocate()
        wait_for(lambda: card.get_allocated_width() == 240 and card.expand.get_mapped())
        x, y, bw, bh = card.scaled_rect(card.expand)
        _, left, top = card.get_window().get_origin()
        # GTK reports logical coordinates. SetCursorPos uses screen pixels.
        scale = card.get_scale_factor()
        user = ctypes.windll.user32
        assert user.SetCursorPos(round((left + x + bw/2) * scale),
                                 round((top + y + bh/2) * scale))
        user.mouse_event(2, 0, 0, 0, 0)
        user.mouse_event(4, 0, 0, 0, 0)
        wait_for(lambda: not card.compact)
        assert card.clock.started == started
        w.timers.remove(card)
    print("Windows compact timer and stopwatch expanded without pausing")
    print("Windows countdown, pin, expiry, dismiss, compact and chime data passed")


def exercise_table(window):
    """Test the table in the extracted app, including a simulated touch sequence."""
    board, tool = window.board, window.tables
    assert window.insert_table_button.get_parent() == window.tools
    wait_for(window.insert_table_button.get_mapped)
    window.insert_table_button.clicked()
    wait_for(tool.picker.get_mapped)
    picker = tool.picker
    if picker.grid.get_visible():
        grid = picker.grid
        wait_for(lambda: grid.get_allocated_width() >= 352)
        picker.release(grid, SimpleNamespace(button=1, x=.31*grid.get_allocated_width(),
                                             y=.31*grid.get_allocated_height()))
    else:
        picker.small.get_children()[-1].clicked()
    wait_for(lambda: board.place_at is not None)
    touch = Mock()
    touch.get_current_sequence.return_value = object()
    touch.get_last_event.return_value = None

    def tap(x, y):
        board._begin(touch, x, y)
        board._end(touch, 0, 0)

    x, y, w, h = board._geometry()
    tap(x + w*.73, y + h*.5)
    _, table = board.visible_items()
    assert len(table.cells) == len(table.cells[0]) == 3
    x, y, cw, ch = table.cell_rect(board._geometry(), 0, 0)
    tap(x+cw/2, y+ch/2)
    assert tool.selected() is table and board.table_range is None and not tool.item
    tap(x+cw/2, y+ch/2)
    wait_for(tool.entry.get_mapped)
    assert board.table_range == (0, 0, 0, 0) and tool.item is table
    for value, key in (("Input", Gdk.KEY_Tab), ("Output", Gdk.KEY_Return)):
        tool.entry.set_text(value)
        assert window.key_press(window, SimpleNamespace(keyval=key, state=0))
    assert (tool.row, tool.col) == (1, 1)
    tool.entry.set_text("42")
    assert visible_page_items(lesson_snapshot(window)[0][2])[-1].cells[1][1] == "42"
    window.finish_editors()
    window.undo()
    assert board.visible_items()[-1].cells[1][1] == ""
    window.redo()
    assert board.visible_items()[-1].cells[1][1] == "42"
    # Tap anywhere in the table, then start the range in a different cell.
    tap(x+cw*2.5, y+ch*1.5)
    board._begin(touch, x+cw*.5, y+ch*.5)
    board._end(touch, cw, ch)
    assert board.table_range == (0, 0, 1, 1) and not tool.item
    wait_for(tool.fill.get_mapped)
    tool.fill.clicked()
    assert window.color_dialog.chooser.get_use_alpha()
    color = Gdk.RGBA()
    assert color.parse("#f0bf51")
    color.alpha = .5
    window.color_dialog.chooser.set_rgba(color)
    window.color_dialog.response(Gtk.ResponseType.OK)
    assert tool.selected().background(1, 1) == "#f0bf5180"
    assert tool.selected().background(2, 1) != "#f0bf5180"
    tool.lines.clicked()
    wait_for(tool.line_panel.get_mapped)
    _, grid, outline, apply = tool.line_panel.get_child().get_children()
    grid.get_children()[1].set_value(3)
    outline.get_children()[1].set_value(5)
    from colorpicker import rgba
    for row, value in ((grid, "#0764af80"), (outline, "#40ab26")):
        row.get_children()[2].clicked()
        window.color_dialog.chooser.set_rgba(rgba(value))
        window.color_dialog.response(Gtk.ResponseType.OK)
    apply.clicked()
    assert tool.selected().line_color(1, 1) == "#0764af80"
    assert tool.selected().border_color() == "#40ab26"
    mover = window.mover
    wait_for(mover.grip.get_mapped)
    # Wait for the color dialog to release its grab and the table strip to settle.
    wait_for(lambda: abs(window.selection_strip.translate_coordinates(board, 0, 0)[0] +
                         window.selection_strip.get_allocated_width()/2 - x - 1.5*cw) < 2)
    settled = time.monotonic() + .3
    wait_for(lambda: time.monotonic() >= settled)
    start = mover.grip.translate_coordinates(board, 0, 0)
    _, bx, by = board.get_window().get_origin()
    gx, gy = bx+start[0]+10, by+start[1]+10
    # A grip can cross the boundary without pinning the object to the page.
    table = tool.selected()
    mover.begin(mover.grip, SimpleNamespace(button=1, x_root=gx, y_root=gy))
    delta = -board._geometry()[2]
    mover.move(mover.grip, SimpleNamespace(button=1, x_root=gx+delta, y_root=gy))
    moved = board._selection.preview().items[0][1]
    assert abs(moved.pos[0] - table.pos[0] + 1) < .001
    assert board.parking.target[0] == "left"
    mover.cancel()
    assert board.parking.target is None and table in board.visible_items()
    mover.begin(mover.grip, SimpleNamespace(button=1, x_root=gx, y_root=gy))
    for dx in (-32, -58):
        event = SimpleNamespace(button=1, x_root=gx+dx, y_root=gy)
        mover.move(mover.grip, event)
        wait_for(lambda: abs(mover.grip.translate_coordinates(board, 0, 0)[0] - start[0] - dx) <= 1)
    mover.end(mover.grip, event)
    assert tool.selected().line_size(0, 0) == 3 and tool.selected().border_size() == 5
    from imagecrop import ImageCrop

    def crop_left(delta):
        frame = ImageCrop(tool.selected())
        x1, y1, x2, y2 = dict(frame.bars(board._geometry()))["w"]
        board._begin(touch, (x1+x2)/2, (y1+y2)/2)
        assert board.crop and board.crop.action == "w"
        board._end(touch, delta, 0)

    crop_left(cw)
    assert tool.selected().crop == (1, 0, 3, 3)
    crop_left(-cw)
    assert tool.selected().crop is None and tool.selected().cells[0][0] == "Input"
    window.undo()
    assert tool.selected().crop == (1, 0, 3, 3)
    window.code_pin.clicked()
    assert len(board.visible_items()) == 3
    window.undo()
    table = board.visible_items()[-1]
    board._selection.select((table,))
    board.parking.park("top", .3)
    wait_for(window.park_tabs.tabs["top"].get_mapped)
    assert table not in board.visible_items()
    window.park_tabs.activate("top")
    assert table in board.visible_items() and not board.parking.groups()
    print("Table touch, crop, colors, snapshot, park and restore passed")


def exercise_update(window, project):
    import updates
    archive = Path("Lessonboard-Windows-x64.zip")
    expected = hashlib.file_digest(archive.open("rb"), "sha256").hexdigest()
    candidate = updates.Release("0.2.0", updates.WINDOWS, archive.stat().st_size, expected, "Update test")
    with patch("updates.check", return_value=candidate), patch("updates._open", side_effect=lambda _: archive.open("rb")):
        window.update_button.clicked()
        def prompt():
            return next((d for d in Gtk.Window.list_toplevels() if isinstance(d, Gtk.MessageDialog)
                         and d.get_visible() and d.get_widget_for_response(Gtk.ResponseType.ACCEPT)), None)
        wait_for(prompt)
        dialog = prompt()
        dialog.response(Gtk.ResponseType.ACCEPT)
        deadline = time.monotonic() + 60
        while window.update_button.get_sensitive() and time.monotonic() < deadline:
            Gtk.main_iteration_do(False)
            time.sleep(.005)
        assert not window.update_button.get_sensitive(), dialog.get_property('secondary-text')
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
    with subprocess.Popen([root / 'Lessonboard.exe', project]) as launcher:
        first_seen = None
        while launcher.poll() is None and time.monotonic() - started < 25:
            splash = ctypes.c_void_p(user.FindWindowW("Static", "Lessonboard startup"))
            if splash.value and user.IsWindowVisible(splash) and first_seen is None:
                owner = wintypes.DWORD()
                user.GetWindowThreadProcessId(splash, ctypes.byref(owner))
                if owner.value == launcher.pid:
                    first_seen = time.monotonic() - started
                    bounds = wintypes.RECT()
                    assert user.GetWindowRect(splash, ctypes.byref(bounds))
                    side = bounds.right - bounds.left
                    assert side == bounds.bottom - bounds.top and 96 <= side <= 512
                    assert user.GetWindowLongW(splash, -20) & 0x08000000  # WS_EX_NOACTIVATE
                    print(f"Startup icon {side}px visible at {1000 * first_seen:.0f} ms")
            time.sleep(.012)
        assert launcher.wait(timeout=2) == 0 and first_seen is not None, "missing startup icon"
        assert not user.FindWindowW("Static", "Lessonboard startup"), "startup icon lingered"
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
w.toggle_preview_orientation(w.pages[0])
x, y, width, height = w.board._geometry()
padding = min(24, min(w.board._size())*.035)
assert abs(x-padding) < .01 and abs(width + 2*x - w.board._size()[0]) < .01
if height + y > w.board._size()[1] + 1:
    assert w.board._vertical_view()[0] == 0
    w.board._pan_begin(None, 100, 100)
    w.board._pan_end(None, 0, -height)
    assert w.board._vertical_view()[1] == 1
w.undo()
assert w.pages[0].document.width > w.pages[0].document.height
exercise_eyedropper(w)
exercise_shapes(w)
exercise_group(w)
exercise_line_color(w)
exercise_table(w)
exercise_timer(w)
pages = lesson_snapshot(w)
with TemporaryDirectory() as temp:
    path = Path(temp) / 'Math lesson é.lb'
    save_project(path, pages, 0)
    loaded, _ = load_project(path)
    assert len(loaded) == 1
    arrow, table = visible_page_items(loaded[0][2])
    assert table.crop == (1, 0, 3, 3)
    assert table.cells[0][:2] == ("Input", "Output") and table.cells[1][1] == "42"
    assert table.background(1, 1) == "#f0bf5180" and table.border_size() == 5
    assert arrow.style == "both" and arrow.rgb == (1, 0, 0)
    assert table.line_color(1, 1) == "#0764af80" and table.border_color() == "#40ab26"
    pdf = path.with_suffix('.pdf')
    write_pdf(pdf, pages)
    document = PdfDocument(pdf)
    assert document.render(0).get_width() > 0
    text = document._pdf.get_page(0).get_text()
    assert "Output" in text and "Input" not in text
    del document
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
    recovered, _ = load_project(w.files.recovery)
    assert len(recovered) == 1 and visible_page_items(recovered[0][2])[-1].cells == table.cells
    print('Locked PDF and separate autosave passed')
    exercise_update(w, path)
print('Portable editor, save, reopen and PDF round trip passed')
w.destroy()


def exercise_object_controls():
    # The tests add their parent to sys.path. Stage just the tests away from
    # the checkout so imports can only use the extracted app and its runtime.
    import shutil
    import unittest
    checks = (
        "test_lessonfiles.LessonFileTests.test_manual_update_check",
        "test_lessonfiles.LessonFileTests.test_help_copies_only_latest_report_and_opens_separate_folder",
        "test_lessonfiles.RecoveryRetentionTests.test_older_than_90_days_only_generated_files",
        "test_diagnostics.ReportTests",
        "test_add_history.AddHistoryTests.test_remove_first_middle_last_and_only_page",
        "test_add_history.AddHistoryTests.test_import_remove_roundtrip_and_batch_history",
        "test_add_history.AddHistoryTests.test_remove_restore_parked_content_and_save",
        "test_clock_touch.ClockTouchTests",
        "test_windows_touch.WindowsTouchTests",
        "test_web_key_order.WebKeyOrderTests",
        "test_ink_cache.InkCacheTests.test_translation_damage_covers_handles_reversal_and_off_page_motion",
        "test_ink_cache.InkCacheTests.test_refined_pen_release_repairs_only_the_live_stroke",
        "test_ink_cache.InkCacheTests.test_mixed_drag_background_stops_before_first_moving_ink",
        "test_hyperlinks.LinkTests",
        "test_hyperlinks.PointerLinkTests",
        "test_link_editor.LinkEditorTests",
        "test_pdf_links.PdfLinkTests",
        "test_live_grip.LiveGripTests",
        "test_ink_cache.InkCacheTests.test_group_drag_reuses_ink_and_matches_full_replay",
        "test_group_storage.GroupStorageTests.test_ungrouped_image_flips_do_not_block_older_readers",
        "test_group_storage.GroupStorageTests.test_plain_and_multiline_tables_require_supported_readers",
        "test_board_controls.BoardControlTests.test_icon_and_about",
        "test_board_controls.BoardControlTests.test_public_github_link",
        "test_board_controls.BoardControlTests.test_delivered_page_results_release_without_cyclic_collection",
        "test_board_controls.BoardControlTests.test_about_uses_desktop_titlebar_and_lessonboard_icon",
        "test_board_controls.BoardControlTests.test_hover_labels_cover_board_menus_and_floating_toolbar",
        "test_board_controls.BoardControlTests.test_timer_popup_does_not_resize_bars",
        "test_calculator.CalculatorTests.test_browser_and_desmos_toolbars_scale_text_and_keep_hints",
        "test_flips.FlipTests",
        "test_nudges.NudgeTests",
        "test_tables.TableTests.test_small_wrapped_cells_keep_searchable_words",
        "test_table_ranges.TableRangeTests.test_first_drag_moves_whole_table_and_preserves_contents",
        "test_table_ranges.TableRangeTests.test_tap_then_drag_selects_cells_even_after_delay_or_in_another_cell",
        "test_table_ranges.TableRangeTests.test_reverse_touch_drag_is_transient_and_highlighted",
        "test_shapes.ShapeWindowTests.test_shape_colors_after_restart",
        "test_tables.TableInteractionTests.test_table_defaults_after_restart",
        "test_tables.TableInteractionTests.test_enter_and_tab_cycle_visible_cells",
        "test_tables.TableInteractionTests.test_arrow_navigation_inside_cells_and_after_tap",
        "test_tables.TableInteractionTests.test_wrapping_and_manual_breaks_round_trip",
        "test_tables.TableInteractionTests.test_multiline_paste_respects_project_character_limit",
        "test_group_gestures.GroupGestureTests.test_crop_each_side_preview_restore_cancel_and_history",
        "test_group_snapshot.GroupPinTests.test_graph_pin_captures_labels_and_other_objects_in_layer_order",
        "test_group_snapshot.GroupPinTests.test_graph_pin_masks_crossing_objects_and_respects_group_crops",
        "test_pen_arrow.PenArrowTests",
        "test_timers.TimerWindowTests.test_expand_compact_clock_preserves_playback",
        "test_timers.TimerWindowTests.test_each_corner_resizes_around_its_opposite_without_pressing_buttons",
    )
    with TemporaryDirectory() as folder, patch.object(sys, "path", sys.path.copy()):
        suite_dir = Path(folder) / "tests"
        suite_dir.mkdir()
        for module in {name.split(".")[0] for name in checks}:
            shutil.copyfile(Path(__file__).resolve().parents[2]/"tests"/f"{module}.py", suite_dir/f"{module}.py")
        sys.path.insert(0, str(suite_dir))
        suite = unittest.defaultTestLoader.loadTestsFromNames(checks)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        assert result.wasSuccessful() and not result.skipped


exercise_object_controls()

# Touch injection is restricted to the private lab on hosted Windows runners.
touch_lab = Path(__file__).resolve().parents[2] / "tests/touch/check.py"
if touch_lab.is_file() and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted":
    subprocess.run([sys.executable, "-I", "-u", "-B", str(touch_lab), str(root)], timeout=420, check=True)
