#!/usr/bin/python3
"""Lessonboard — a native desktop board for presenting and marking up documents."""
import os
import sys

_startup = None
if __name__ == "__main__" and sys.platform == "linux":
    import splash
    _startup = splash.begin()

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from itertools import count
from pathlib import Path

try:
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    gi.require_version("Poppler", "0.18")
    gi.require_foreign("cairo")
    from gi.repository import Gdk, GdkPixbuf, Gio, GLib, GObject, Gtk, Pango
    from boardclipboard import SelectionSnapshot
    from canvas import BoardCanvas, OrientationChange, Park, RestorePark, Stroke, layer_order, parked_groups
    from fullscreenbars import FullscreenBars
    from colorpicker import choose_color, color_hex, draw_swatch, fixed_color_buttons, rgba, swatch_chip
    from documents import BlankDocument, PdfDocument, open_document
    from insertion import PageInsertion
    from pagesidebar import PageSidebar
    from thumbnails import ThumbnailCache
    from textoverlay import PageTextOverlay
    from wheelinput import bind_slider_wheel
except (ImportError, ValueError) as error:
    sys.exit(f"Lessonboard needs system Python with GTK 3, PyGObject, Pycairo and Poppler.\n{error}\nSee README.md for setup.")

from lineitem import STYLES
from pageitems import CalculatorItem, CodeItem, ItemChange, PageAddition as BoardContent, TableItem, WebItem
from calculator import CalculatorEditor
from codeitem import SnippetWidths, set_app_theme
from codecontrols import CodeControls, code_defaults
from codeeditor import CodeEditor
from selection import GroupChange
from shapes import AXES, SHAPES
from preferences import MAX_PEN_WIDTH, Preferences
from shortcuts import ARROW_STEPS, COMMANDS, Shortcuts, cancel_on_escape, dialog_button
from lessonfiles import LessonFiles, PROJECT_SUFFIXES, prune_recovery
from register_files import APP_ID, ICON, refresh_registered_icon
from pinning import SnapshotPins
from parking import Parking
from parktabs import ParkTabs
from movegrip import SelectionMover, size_buttons, toolbar_side, SelectionTrash
from tabletool import TableTool, configure_touch_popover
from touchkeyboard import TouchKeyboard
from timers import Timers, CSS as TIMER_CSS

HORIZONTAL = Gtk.Orientation.HORIZONTAL
VERTICAL = Gtk.Orientation.VERTICAL
CSS = b"""
.lesson button.trash-over image, .lesson.dark button.trash-over image { color: white; }
button, entry, spinbutton, combobox box.linked, popover, menu, menuitem, tooltip,
colorswatch, colorswatch overlay, scale trough, scale highlight, scale slider,
decoration, headerbar { border-radius: 2px; }
.lesson { background: #e5eae3; color: #233a2e; }
.lesson .bar, .lesson .foot, .lesson .tools { background: #fafcf8; color: #233a2e; }
.lesson .bar { padding: 2px 8px; border-bottom: 1px solid #ccd5cc; }
.lesson .lesson-files button { min-height: 26px; padding: 1px 9px; }
.lesson.compact .lesson-files button { min-height: 22px; padding: 1px 5px; font-size: .93em; }
.lesson .foot { padding: 1px 6px; border-top: 1px solid #ccd5cc; }
.lesson .zoom-percent { min-height: 0; min-width: 0; padding: 0 2px; color: inherit;
 background: transparent; border: 1px solid transparent; border-radius: 2px; box-shadow: none; }
.lesson .zoom-percent:hover, .lesson .zoom-percent:focus { border-color: #8496aa; }
.lesson .shape-appearance { background-color: #fafcf8; border: 1px solid #bfcdbf; border-radius: 2px; padding: 2px; }
.lesson .shape-appearance button { min-width: 30px; min-height: 30px; padding: 1px; }
.lesson .shape-appearance.floating { padding: 1px; }
.lesson .shape-appearance.floating button { min-height: 20px; min-width: 20px; padding: 0; }
.lesson .shape-appearance.floating entry { min-height: 20px; padding: 0 4px; }
.lesson .tools { padding: 2px; border: 1px solid #d3dcd3; }
.lesson label { color: #263d32; }
.lesson .filename { color: #52675a; }
.lesson button { background-image: none; background-color: transparent; color: #2f4739;
 border: 1px solid transparent; border-radius: 2px; box-shadow: none; text-shadow: none; }
.lesson .bar button, .lesson .foot button, .lesson .tools button {
 min-height: 1.5em; min-width: 1.5em; padding: 1px 3px; }
.lesson button:hover { background-color: #e2ebe1; }
.lesson button:disabled, .lesson button:disabled image { color: #a7b1aa; }
.lesson button:checked, .lesson button.selected-tool { background-color: #daeadc; color: #185333; }
.lesson .shape-appearance button.pin { background-color: #d8f1e8; color: #174e44; border: 1px solid #77ac9c;
 padding: 1px; margin: 0 2px; }
.lesson .shape-appearance button.pin:hover { background-color: #c2e9dc; }
.lesson.dark .shape-appearance button.pin { background-color: #254b45; border-color: #548976; color: #e6fff7; }
.lesson.dark .shape-appearance button.pin:hover { background-color: #32665e; }
.lesson button.action { border-color: #c9d3ca; }
.lesson button.color-slot { padding: 2px; min-width: 1.25em; min-height: 1.25em; }
.lesson button.primary { background-color: #23583c; color: #ffffff; }
.lesson button.primary:hover { background-color: #19492f; }
.lesson .status, .lesson .status label { background: #274734; color: #ffffff; }
.lesson .status { padding: 4px 8px; border-radius: 2px; }
.lesson.compact .bar, .lesson.compact .foot { padding: 1px 3px; }
.lesson.compact .tools { padding: 1px; }
.lesson .tools.main-tools button { min-width: 30px; min-height: 30px; padding: 0; }
.lesson.compact .bar button, .lesson.compact .foot button, .lesson.compact .tools button {
 min-height: 1.35em; min-width: 1.35em; padding: 0 2px; }
.lesson.compact .tools.main-tools button { min-width: 26px; min-height: 26px; padding: 0; }
.lesson.dark { background-color: #171d27; color: #e5ebf5; }
.lesson.dark .bar, .lesson.dark .foot, .lesson.dark .tools, .lesson.dark .shape-appearance {
 background-color: #202732; border-color: #354153; color: #e5ebf5; }
.lesson.dark label, .lesson.dark button { color: #e5ebf5; }
.lesson.dark .filename { color: #b0bdd0; }
.lesson.dark button.action { border-color: #516179; }
.lesson.dark button:hover, .lesson.dark button:checked, .lesson.dark button.selected-tool { background-color: #35465e; }
.lesson.dark button.primary { background-color: #395578; color: #f5f8ff; }
.lesson.dark button.primary:hover { background-color: #48698e; }
.lesson.dark button:disabled, .lesson.dark button:disabled image { color: #758194; }
.lesson .lesson-title { min-height: 0; padding: 0; border: none; box-shadow: none; }
.lesson .bar button.window-close:hover { background-color: #c42b1c; color: white; }
.lesson.dark .status, .lesson.dark .status label { background-color: #d0ddef; color: #18253a; }
.lesson.dark popover { background-color: #252d39; border-color: #465469; }
.lesson.dark scale value { color: #cfdaea; }
.lesson.dark scale trough { background-image: none; background-color: #465265; }
.lesson.dark scale highlight { background-image: none; background-color: #87aee1; }
.lesson.dark scale slider { background-image: none; background-color: #b9cce4; border-color: #829cbf; }
"""
def style(widget, name):
    widget.get_style_context().add_class(name)
    return widget


def local_icon(name):
    path = Path(__file__).resolve().parent / "icons" / f"lessonboard-{name}-symbolic.svg"
    icon = Gio.FileIcon.new(Gio.File.new_for_path(str(path)))
    return Gtk.Image.new_from_gicon(icon, Gtk.IconSize.BUTTON)


def button(icon, title, action):
    widget = Gtk.Button()
    widget.set_image(icon if isinstance(icon, Gtk.Image) else Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
    widget.set_tooltip_text(title)
    widget.get_accessible().set_name(title)
    widget.connect("clicked", lambda *_: action())
    return widget


@dataclass(eq=False)
class Page:
    document: object
    number: int
    strokes: list = field(default_factory=list)
    undo_order: list = field(default_factory=list)
    redo_strokes: list = field(default_factory=list)
    code_positions: dict = field(default_factory=dict)


@dataclass
class PageChange:
    """One reversible insertion or removal, retaining the original page objects."""
    pages: tuple
    positions: tuple
    previous: Page | None
    navigate: bool
    order: int
    removed: bool = False


@dataclass(frozen=True)
class BackgroundChange:
    before: tuple
    after: tuple


class LessonWindow(Gtk.ApplicationWindow):
    def __init__(self, application, preferences=None):
        super().__init__(application=application, title="Lessonboard")
        display = self.get_display()
        monitor = display.get_primary_monitor() or display.get_monitor(0)
        if monitor:
            area = monitor.get_workarea()
            self.set_default_size(round(area.width * 0.82), round(area.height * 0.82))
        self.set_icon_from_file(str(ICON))
        style(self, "lesson")
        self.reports = getattr(application, "reports", None)
        self.prefs = preferences or Preferences()
        self.shortcuts = Shortcuts(self.prefs.shortcuts)
        self.shortcut_editor = None
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="page-render")
        self.pages = []
        self.history_order = count(1)
        self.page_changes = []
        self.undone_page_changes = []
        self.index = self.target = 0
        self.cache = OrderedDict()
        self.pending_page = None
        self.generation = 0
        self.importing = self.presenting = self.closed = False
        self.notice_timer = 0
        self.chooser = None
        self.chooser_idle = 0
        self.color_dialog = None
        self.layout_state = None
        self.pref_save_timer = 0
        self.tool = "pointer"
        self.restore_view = True
        self.page_sidebar = None
        self.thumbnails = ThumbnailCache(self)
        self.calculator = None
        self.code_editor = None
        self.text_overlay = None
        self.board = BoardCanvas(self.sync, on_stroke=self.stroke_committed,
                                 on_size_scroll=self.scroll_tool_size, on_page_press=self.close_tool_menus)
        self.board.tool_widths = self.prefs.tool_widths
        self.update_ink()
        self.pins = SnapshotPins(self)
        self.files = LessonFiles(self)
        self.timers = None
        self.handle_touch = None
        self.numpad = TouchKeyboard(self, numeric=True)
        self.keyboard = TouchKeyboard(self)
        self.build_ui()
        self.board.trash = SelectionTrash(self)
        self.timers = Timers(self)
        self.board.on_marquee = self.timers.marquee
        self.board.clock_frame = self.timers.frame
        self.tables = TableTool(self, local_icon)
        self.calculator = CalculatorEditor(self)
        self.board.on_edit_calculator = self.calculator.open
        self.board.on_page_link = self.page_link
        self.board.on_open_link = lambda uri: self.calculator.insert(browser=True, uri=uri)
        self.code_editor = CodeEditor(self)
        self.text_overlay = PageTextOverlay(self, local_icon)
        self.text_controls = self.text_overlay.controls
        self.insertion = PageInsertion(self)
        self.page_sidebar = PageSidebar(self)
        self.fullscreen_bars = FullscreenBars(self, local_icon)
        self.board.parking = Parking(self)
        self.park_tabs = ParkTabs(self)
        if self.reports:
            self.reports.note("Board ready")
            for widget, name in ((self.selection_more.get_popover(), "More"),
                                 (self.tables.line_panel, "Table lines"),
                                 (self.insert_table_button.get_popover(), "Table picker")):
                widget.connect("map", lambda _, label=name: self.reports.note(label + " opened"))
                widget.connect("unmap", lambda _, label=name: self.reports.note(label + " closed"))
        self.refresh_shortcut_hints()
        self.board.on_park_view_changed = self.park_tabs.reposition
        self._tab_page = None
        self.arrow_key = None
        self._held_deletes = {}
        self.apply_theme()
        self.connect("key-press-event", self.key_press)
        self.connect("key-release-event", self.key_release)
        self.connect("focus-out-event", self.window_blurred)
        self.connect_after("set-focus", self.zoom_focus_changed)
        self.connect("window-state-event", self.window_state)
        self.connect("configure-event", self.window_configured)
        self.connect("destroy", self.cleanup)
        self.show_all()
        self.notice.hide()
        self.sync()
        self.board.grab_focus()

    def dock_header(self):
        if sys.platform == "win32":
            self.get_titlebar().pack_start(self.header, True, True, 0)
            self.queue_resize()
        else:
            self.root.pack_start(self.header, False, False, 0)
            self.root.reorder_child(self.header, 0)

    def build_ui(self):
        root = Gtk.Box(orientation=VERTICAL)
        self.root = root
        self.add(root)
        self.header = style(Gtk.Box(spacing=6), "bar")
        if sys.platform == "win32":
            # GTK keeps the drag target and resize borders. The header can
            # still move into the presentation overlay while this box hides.
            self.set_titlebar(style(Gtk.Box(), "lesson-title"))
        self.dock_header()
        left = Gtk.Box(spacing=6)
        right = Gtk.Box(spacing=6)
        self.header.pack_start(left, True, True, 0)
        self.header.pack_end(right, False, False, 0)
        self.fullscreen_close = style(button("window-close-symbolic", "Close Lessonboard", self.close),
                                      "window-close")
        self.fullscreen_close.set_no_show_all(True)
        self.fullscreen_close.set_always_show_image(True)
        right.pack_end(self.fullscreen_close, False, False, 0)
        logo = Gio.FileIcon.new(Gio.File.new_for_path(str(ICON)))
        self.brand = Gtk.Image.new_from_gicon(logo, Gtk.IconSize.BUTTON)
        self.brand.set_pixel_size(26)
        self.brand.get_accessible().set_name("Lessonboard")
        left.pack_start(self.brand, False, False, 0)
        self.header_separator = Gtk.Separator(orientation=VERTICAL)
        left.pack_start(self.header_separator, False, False, 1)
        self.file_label = style(Gtk.Label(xalign=0), "filename")
        self.file_label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        left.pack_start(self.file_label, True, True, 0)
        self.present_button = style(button("view-fullscreen-symbolic", "Full screen", self.toggle_fullscreen), "primary")
        self.theme_button = Gtk.Button()
        self.theme_button.connect("clicked", self.toggle_theme)
        if sys.platform == "win32":
            self.window_controls = Gtk.Box(spacing=1)
            self.maximize_button = button("window-maximize-symbolic", "Maximize", self.toggle_maximized)
            for control in (button("window-minimize-symbolic", "Minimize", self.iconify),
                            self.maximize_button,
                            style(button("window-close-symbolic", "Close", self.close), "window-close")):
                self.window_controls.add(control)
            right.pack_end(self.window_controls, False, False, 0)
        self.timer_button = button("alarm-symbolic", "Timer", self.open_timer)
        for control in (self.theme_button, self.present_button, self.files.menu(), self.timer_button):
            right.pack_end(control, False, False, 0)
        if sys.platform == "win32":
            self.get_titlebar().show_all()

        at_top = self.prefs.toolbar == "top"
        middle = Gtk.Box(orientation=VERTICAL if at_top else HORIZONTAL)
        self.middle = middle
        root.pack_start(middle, True, True, 0)
        self.tools = style(Gtk.Box(orientation=HORIZONTAL if at_top else VERTICAL, spacing=2), "tools")
        style(self.tools, "main-tools")
        self.pointer_button = button(local_icon("pointer"), "Pointer",
                                     lambda: self.select_tool("pointer"))
        self.pen_button = self.tool_settings(False)
        self.eraser_button = self.tool_settings(True)
        self.text_button = button(local_icon("text-box"), "Text",
                                  lambda: self.select_tool("text"))
        self.insert_table_button = Gtk.MenuButton()
        self.insert_table_button.add(Gtk.Image.new_from_icon_name("view-grid-symbolic", Gtk.IconSize.BUTTON))
        self.insert_table_button.set_tooltip_text("Table")
        self.insert_table_button.get_accessible().set_name("Table")
        self.code_button = button(local_icon("code"), "Code",
                                  lambda: self.select_tool("code"))
        self.calculator_button = button(local_icon("calculator"), "Desmos",
                                        lambda: self.calculator.insert())
        self.browser_button = button(local_icon("browser"), "Browser",
                                     lambda: self.calculator.insert(browser=True))
        self.board.on_new_code = self.new_code
        self.board.on_edit_code = self.edit_code
        self.pan_button = button(local_icon("pan"), "Pan", lambda: self.select_tool("pan"))
        self.line_button = self.line_settings()
        self.shape_button = self.shape_settings()
        self.board.on_placement_canceled = lambda: self.message("")
        self.board.on_shape_created = lambda: self.select_tool("pointer")
        self.add_page_button = self.page_settings()
        self.tool_menus = (self.pen_button, self.eraser_button, self.line_button,
                           self.shape_button, self.insert_table_button, self.add_page_button)
        direction = {"left": Gtk.ArrowType.RIGHT, "right": Gtk.ArrowType.LEFT, "top": Gtk.ArrowType.DOWN}
        for menu in self.tool_menus:
            menu.set_direction(direction[self.prefs.toolbar])
            menu.connect("toggled", self.exclusive_tool_menu)
        for control in (self.add_page_button, self.pointer_button, self.pen_button, self.line_button, self.eraser_button,
                        self.shape_button, self.text_button, self.insert_table_button, self.code_button,
                        self.calculator_button, self.browser_button, self.pan_button):
            self.tools.pack_start(control, False, False, 0)

        self.select_tool(self.tool)
        if self.prefs.toolbar == "right":
            middle.pack_end(self.tools, False, False, 0)
        else:
            middle.pack_start(self.tools, False, False, 0)
        overlay = Gtk.Overlay()
        self.overlay = overlay
        viewport = Gtk.Box()
        middle.pack_start(viewport, True, True, 0)
        viewport.pack_start(overlay, True, True, 0)
        viewport.pack_start(self.board.scroll_cue, False, False, 0)
        overlay.add(self.board)
        self.add_selection_controls()
        self.empty_label = Gtk.Label(label="Import a PDF or image, or add a blank page.")
        self.empty_label.set_halign(Gtk.Align.CENTER)
        self.empty_label.set_valign(Gtk.Align.CENTER)
        overlay.add_overlay(self.empty_label)
        overlay.set_overlay_pass_through(self.empty_label, True)
        self.notice = style(Gtk.Label(), "status")
        self.notice.set_line_wrap(True)
        self.notice.set_max_width_chars(64)
        self.notice.set_halign(Gtk.Align.CENTER)
        self.notice.set_valign(Gtk.Align.END)
        self.notice.set_margin_bottom(14)
        overlay.add_overlay(self.notice)
        self.footer = style(Gtk.Box(spacing=3), "foot")
        root.pack_end(self.footer, False, False, 0)
        self.prev_button = button("go-previous-symbolic", "Previous page (Left)", lambda: self.move_page(-1))
        self.next_button = button("go-next-symbolic", "Next page (Right)", lambda: self.move_page(1))
        self.page_label = Gtk.Label()
        self.page_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.pages_button = Gtk.Button()
        self.pages_button.add(self.page_label)
        self.pages_button.set_tooltip_text("Page previews")
        self.pages_button.get_accessible().set_name("Page previews")
        self.pages_button.connect("clicked", lambda *_: self.page_sidebar.toggle())
        self.actions_button = self.board_actions()
        self.keyboard_button = button(local_icon("keyboard"), "Touch keyboard", self.keyboard.toggle)
        self.numpad_button = button(local_icon("numpad"), "Number pad", self.numpad.toggle)
        for key_button in (self.keyboard_button, self.numpad_button):
            key_button.set_focus_on_click(False)
            key_button.set_always_show_image(True)
        for widget in (self.prev_button, self.pages_button, self.next_button, self.actions_button,
                       self.keyboard_button, self.numpad_button):
            self.footer.pack_start(widget, False, False, 0)
        history = Gtk.Box(spacing=2)
        self.undo_button = button("edit-undo-symbolic", "Undo (Ctrl+Z)", self.undo)
        self.clear_button = button(local_icon("broom"), "Clear all", self.clear_ink)
        self.redo_button = button("edit-redo-symbolic", "Redo (Ctrl+Shift+Z or Ctrl+Y)", self.redo)
        history.add(self.undo_button)
        history.add(self.clear_button)
        history.add(self.redo_button)
        self.footer.set_center_widget(history)
        self.zoom_out_button = button("zoom-out-symbolic", "Zoom out (Ctrl+−)", lambda: self.board.zoom_step(-1))
        self.zoom_in_button = button("zoom-in-symbolic", "Zoom in (Ctrl++)", lambda: self.board.zoom_step(1))
        self.zoom_label = style(Gtk.Entry(), "zoom-percent")
        self.displayed_zoom = None
        self.editing_zoom = False
        self.zoom_label.set_width_chars(7)
        self.zoom_label.set_max_width_chars(7)
        self.zoom_label.set_alignment(0.5)
        self.zoom_label.set_tooltip_text("Zoom")
        self.zoom_label.get_accessible().set_name("Zoom percentage")
        self.zoom_label.connect("button-press-event", self.click_zoom)
        self.zoom_label.connect("activate", self.apply_typed_zoom)
        self.fit_button = button("zoom-fit-best-symbolic", "Reset View", self.board.fit)
        for widget in (self.fit_button, self.zoom_in_button, self.zoom_label, self.zoom_out_button):
            self.footer.pack_end(widget, False, False, 0)

    def add_selection_controls(self):
        strip = style(Gtk.Box(spacing=2), "shape-appearance")
        style(strip, "floating")
        self.mover = SelectionMover(self)
        strip.add(self.mover.grip)
        controls = Gtk.Box(spacing=2)
        self.shape_colors = []
        for part in ("outline", "fill"):
            def sample(part=part):
                shape = self.board.selected_shape
                if shape:
                    if part == "fill":
                        return Gdk.RGBA(*(shape.fill or (0, 0, 0, 0)))
                    return Gdk.RGBA(*shape.rgb, shape.opacity)
            control = Gtk.Button()
            control.add(swatch_chip(sample, outline=part == "outline"))
            title = f"Shape {part} color"
            control.set_tooltip_text(title)
            control.get_accessible().set_name(title)
            control.connect("clicked", lambda _, part=part: self.choose_shape_color(part))
            controls.add(control)
            self.shape_colors.append(control)
        self.stroke_color = self.stroke_color_button(selected=True)
        controls.add(self.stroke_color)
        width = Gtk.MenuButton()
        width.set_image(local_icon("line-width"))
        width.set_always_show_image(True)
        self.width_button = width
        width.set_tooltip_text("Outline width and style")
        width.get_accessible().set_name("Outline width and style")
        popup = Gtk.Popover.new(width)
        spin = Gtk.SpinButton.new_with_range(1, MAX_PEN_WIDTH, 1)
        spin.set_tooltip_text("Stroke width")
        spin.get_accessible().set_name("Stroke width in pixels")
        options = Gtk.Box(orientation=VERTICAL, spacing=6, margin=6)
        options.add(spin)
        pattern = Gtk.ComboBoxText()
        pattern.set_tooltip_text("Outline style")
        pattern.get_accessible().set_name("Outline style")
        pattern.append("solid", "Solid")
        pattern.append("dotted", "Dashed")
        options.add(pattern)
        popup.add(options)
        options.show_all()
        width.set_popover(popup)
        def open_width(menu):
            shape = self.board.selected_shape
            current = self.board.selected_width()
            if menu.get_active() and current is not None:
                spin.handler_block(handler)
                spin.set_value(current * self.board._geometry()[2])
                spin.handler_unblock(handler)
                pattern.set_visible(shape is not None)
                if shape:
                    pattern.handler_block(pattern_handler)
                    pattern.set_active_id(shape.outline_style)
                    pattern.handler_unblock(pattern_handler)
        def change_width(control):
            shape = self.board.selected_shape
            line = self.board._selection.single_line()
            self.board.set_selected_width(control.get_value() / self.board._geometry()[2])
            tool = shape.kind if shape else line.style if line else None
            if tool in SHAPES or tool in STYLES:
                self.prefs.tool_widths[tool] = control.get_value_as_int()
                self.queue_preference_save()
        def change_pattern(combo):
            self.board.style_shape(self.board.selected_shape, outline_style=combo.get_active_id())
        pattern_handler = pattern.connect("changed", change_pattern)
        handler = spin.connect("value-changed", change_width)
        width.connect("toggled", open_width)
        controls.add(width)
        self.pen_arrow = button(local_icon("line-end"), "Add arrowhead", self.toggle_pen_arrow)
        controls.add(self.pen_arrow)
        controls.show_all()
        controls.set_no_show_all(True)
        self.shape_appearance = controls
        strip.add(controls)
        self.line_choices = self.line_style_choices(self.change_selected_line)
        self.line_choices.set_no_show_all(True)
        strip.add(self.line_choices)
        self.code_controls = None
        self.group_button = button(local_icon("group"), "Group", self.board.group_selection)
        self.ungroup_button = button(local_icon("ungroup"), "Ungroup", self.board.ungroup_selection)
        self.flip_buttons = (
            button(local_icon("flip-horizontal"), "Flip horizontally", lambda: self.board.flip_selection(True)),
            button(local_icon("flip-vertical"), "Flip vertically", lambda: self.board.flip_selection(False)),
        )
        for control in (self.group_button, self.ungroup_button, *self.flip_buttons):
            control.get_accessible().set_name(control.get_tooltip_text())
            control.set_no_show_all(True)
            strip.add(control)
        self.code_pin = self.pins.button()
        self.code_pin.set_no_show_all(True)
        strip.add(self.code_pin)
        self.selection_delete = button("user-trash-symbolic", "Delete", self.delete_selected_objects)
        self.selection_delete.set_focus_on_click(False)
        strip.add(self.selection_delete)
        more = Gtk.MenuButton()
        more.set_image(Gtk.Image.new_from_icon_name("view-more-horizontal-symbolic", Gtk.IconSize.MENU))
        more.set_tooltip_text("More actions")
        more.get_accessible().set_name("More actions")
        popup = Gtk.Popover.new(more)
        configure_touch_popover(popup)
        options = Gtk.Box(orientation=VERTICAL)
        popup.add(options)

        def run(_, action):
            more.set_active(False)
            if self.code_editor.active:
                self.code_editor.finish()
            if self.board.selected_objects:
                self.board.grab_focus()
                action()

        def edit_text():
            item = self.board.selected_text
            if item:
                self.text_overlay.edit(item, item.pos)

        for label, action in (("Edit text", edit_text), ("Edit code", lambda: self.edit_code(self.selected_code())),
                              ("Open calculator", lambda: self.calculator.open(self.board.selected_image)),
                              ("Group", self.board.group_selection),
                              ("Ungroup", self.board.ungroup_selection),
                              ("Pin snapshot", self.pins.pin),
                              ("Copy", lambda: self.insertion.copy_selection()),
                              ("Duplicate", self.duplicate_selection),
                              ("Delete", self.delete_selected_objects)):
            entry = Gtk.Button(label=label)
            entry.set_tooltip_text(label)
            if label == "Delete":
                entry.set_image(Gtk.Image.new_from_icon_name("user-trash-symbolic", Gtk.IconSize.BUTTON))
                entry.set_always_show_image(True)
            entry.set_size_request(-1, 44)
            entry.connect("clicked", run, action)
            options.add(entry)
            if label == "Edit text":
                self.edit_text_action = entry
            elif label == "Copy":
                self.copy_action = entry
            elif label == "Group":
                self.group_action = entry
            elif label == "Ungroup":
                self.ungroup_action = entry
            elif label == "Pin snapshot":
                self.pin_action = entry
            elif label == "Edit code":
                self.edit_code_action = entry
            elif label == "Open calculator":
                self.open_calculator_action = entry
        layers = Gtk.MenuButton(label="Layers")
        layers.set_tooltip_text("Layers")
        layers.set_image(Gtk.Image.new_from_icon_name("go-next-symbolic", Gtk.IconSize.MENU))
        layers.set_image_position(Gtk.PositionType.RIGHT)
        layers.set_always_show_image(True)
        layers.set_size_request(-1, 44)
        layer_popup = Gtk.Popover.new(layers)
        configure_touch_popover(layer_popup)
        layer_options = Gtk.Box(orientation=VERTICAL)
        layer_popup.add(layer_options)
        layer_actions = {}

        def move_layer(entry, action):
            layers.set_active(False)
            run(entry, lambda: self.board.move_layer(action))

        for action, title in (("front", "Bring to front"), ("forward", "Move forward"),
                              ("backward", "Move backward"), ("back", "Send to back")):
            entry = Gtk.Button(label=title)
            entry.set_tooltip_text(title)
            entry.set_size_request(-1, 44)
            entry.connect("clicked", move_layer, action)
            layer_options.add(entry)
            layer_actions[action] = entry

        def update_layers(menu):
            if menu.get_active():
                for action, entry in layer_actions.items():
                    entry.set_sensitive(self.board.can_move_layer(action))

        layer_options.show_all()
        layers.set_direction(Gtk.ArrowType.RIGHT)
        layers.set_popover(layer_popup)
        layers.connect("toggled", update_layers)
        options.add(layers)
        options.reorder_child(layers, len(options.get_children()) - 2)
        options.show_all()
        self.edit_text_action.set_no_show_all(True)
        self.open_calculator_action.set_no_show_all(True)
        self.edit_code_action.set_no_show_all(True)
        self.group_action.set_no_show_all(True)
        self.ungroup_action.set_no_show_all(True)
        self.pin_action.set_no_show_all(True)
        more.set_popover(popup)
        strip.add(more)
        self.selection_more = more
        self.selection_strip = strip
        self.selection_side = None
        strip.show_all()
        strip.set_no_show_all(True)
        strip.hide()
        # GTK looks for the hovered widget through its event window. Without
        # a host it can find the board underneath this windowless strip.
        self.selection_host = Gtk.EventBox()
        self.selection_host.set_no_show_all(True)
        self.selection_host.add(strip)
        self.overlay.add_overlay(self.selection_host)
        strip.bind_property("visible", self.selection_host, "visible", GObject.BindingFlags.SYNC_CREATE)
        self.overlay.connect("get-child-position", self.position_selection_controls)
        self.board.on_selection = self.update_selection_controls
        self.board.connect("button-press-event", self.selection_context_press)

    def delete_selected_objects(self):
        # Save the latest draft first so Undo restores exactly what was visible.
        self.tables.finish()
        if self.code_editor.active:
            self.code_editor.finish()
        if self.board.editing_text:
            self.text_overlay.finish()
            item = self.board.selected_text
            if not item:
                return
            self.board._selection.select((item,))
        self.board.grab_focus()
        for card in tuple(self.timers.selected):
            self.timers.remove(card)
        self.board.delete_selection()

    def selection_context_press(self, board, event):
        if event.button != Gdk.BUTTON_SECONDARY or self.tool != "pointer" or board.editing_text:
            return False
        hit = board._selection.hit_at(event.x, event.y)
        if hit is None:
            return False
        if hit not in board.selected_objects:
            board._selection.select((hit,))
        self.selection_more.set_active(True)
        return True

    def selected_code(self):
        objects = self.board.selected_objects
        item = next(iter(objects)) if len(objects) == 1 else None
        return item if isinstance(item, CodeItem) and not item.group_clip else None

    def new_code(self, x, y, width):
        geometry = self.board._geometry()
        ox, oy, pw, ph = geometry
        fit_width = pw / self.board.zoom
        box_width = min(fit_width, max(80, width) / self.board.zoom if width is not None else 80)
        item = CodeItem(text="", pos=((x-ox)/pw, (y-oy)/ph), fit_width=fit_width,
                        width=box_width, manual_width=box_width if width is not None else None,
                        **code_defaults(self.prefs))
        self.select_tool("pointer")
        item = replace(item, pos=item.clamp(item.pos, geometry))
        self.code_editor.open(replace(item, max_height=item.viewport_height(geometry)), new=True)

    def edit_code(self, item, point=None):
        if item:
            self.code_editor.open(item, point=point)

    def style_code(self, **changes):
        if self.code_editor.active:
            self.code_editor.style(**changes)
            return
        item = self.selected_code()
        if item and any(getattr(item, k) != v for k, v in changes.items()):
            updated = replace(item, **changes)
            if changes.keys() & {"indent_width", "size", "line_numbers", "wrap"}:
                widths = SnippetWidths(updated.text, updated.indent_width)
                updated = replace(updated, width=widths.fit(updated))
            self.board._commit_pointer(ItemChange(item, updated), (updated,))

    def toggle_pen_arrow(self):
        item = self.board.selected_stroke()
        if isinstance(item, Stroke):
            self.board._replace_stroke(item, replace(item, end_arrow=not item.end_arrow))

    def update_selection_controls(self):
        if self.calculator:
            self.calculator.sync_playback()
        board = self.board
        drag = board._selection.drag or board._text_drag
        editor_active = self.code_editor and self.code_editor.active
        board.editing_code = self.code_editor.original if editor_active else None
        visible = bool((editor_active or board.selected_objects) and not board.editing_text and
                       not board.crop and not (drag and drag.moving and not self.mover.active))
        if not visible:
            self.selection_more.set_active(False)
        code = self.code_editor.draft if editor_active else self.selected_code()
        self.tables.sync()
        self.mover.grip.set_tooltip_text("Move table"
                                         if self.tables.selected() else "Move selection")
        table = self.tables.selected()
        grouped = board.is_grouped_selection()
        can_group = len(board.selected_objects) > 1 and not grouped
        self.group_button.set_visible(can_group)
        self.group_action.set_visible(can_group)
        self.ungroup_button.set_visible(grouped)
        self.ungroup_action.set_visible(grouped)
        can_flip = board.can_flip_selection()
        for control in self.flip_buttons:
            control.set_visible(can_flip)
        can_pin = table is not None or isinstance(board.selected_image, WebItem) or self.pins.can_pin_selection()
        self.code_pin.set_visible(can_pin or code is not None)
        if code and self.code_controls is None:
            self.code_controls = CodeControls(self)
            self.selection_strip.pack_start(self.code_controls, False, False, 0)
            self.selection_strip.reorder_child(self.code_controls, 1)
        if self.code_controls:
            self.code_controls.sync(code)
        web = board.selected_image
        self.pin_action.set_visible(can_pin or (code is not None and not editor_active))
        self.open_calculator_action.set_visible(isinstance(web, WebItem))
        if isinstance(web, WebItem):
            label = "Open calculator" if isinstance(web, CalculatorItem) else "Open browser"
            self.open_calculator_action.set_label(label)
            self.open_calculator_action.set_tooltip_text(label)
        self.edit_code_action.set_visible(code is not None and not editor_active)
        line = board._selection.single_line()
        stroke = board.selected_stroke()
        self.stroke_color.set_visible(stroke is not None)
        can_arrow = isinstance(stroke, Stroke) and stroke.arrowhead(1) is not None
        self.pen_arrow.set_visible(can_arrow)
        if can_arrow:
            label = "Remove arrowhead" if stroke.end_arrow else "Add arrowhead"
            self.pen_arrow.set_tooltip_text(label)
            self.pen_arrow.get_accessible().set_name(label)
            ctx = self.pen_arrow.get_style_context()
            if stroke.end_arrow:
                ctx.add_class("selected-tool")
            else:
                ctx.remove_class("selected-tool")
        self.stroke_color.queue_draw()
        self.line_choices.set_visible(line is not None)
        if line:
            self.highlight_line_style(self.line_choices, line.style)
        shape = board.selected_shape
        shape_selected = shape is not None
        outline, fill = self.shape_colors
        outline.set_visible(shape_selected)
        fill.set_visible(shape_selected and shape.kind not in AXES)
        for control in self.shape_colors:
            control.queue_draw()
        width_title = "Outline width and style" if shape_selected else "Stroke width"
        self.width_button.set_tooltip_text(width_title)
        self.width_button.get_accessible().set_name(width_title)
        self.shape_appearance.set_visible(board.selected_width() is not None)
        self.edit_text_action.set_visible(len(board.selected_objects) == 1 and board.selected_text is not None)
        self.selection_strip.set_visible(visible)
        if visible:
            self.overlay.queue_allocate()

    def position_selection_controls(self, overlay, child, allocation):
        if child not in (self.selection_host, self.selection_strip):
            return False
        if self.code_editor and self.code_editor.active and self.code_editor.rect:
            x, y, w, h = self.code_editor.rect
        elif self.board.selected_objects:
            x, y, w, h = self.board.selection_rect()
        else:
            return False
        vw, vh = self.board._size()
        side = toolbar_side(w, (vw, vh))
        if side != self.selection_side:
            self.selection_side = side
            size_buttons(side, self.mover.grip, self.selection_delete, self.selection_more, self.code_pin,
                         self.group_button, self.ungroup_button, *self.flip_buttons,
                         *self.shape_appearance, *self.line_choices, *self.tables.controls)
        code = self.code_controls and self.code_controls.get_visible()
        if code:
            available = min(w, vw-8)
            reserved = sum(w.get_preferred_width()[1] for w in
                           (self.mover.grip, self.code_pin, self.selection_delete, self.selection_more, self.group_button,
                            self.ungroup_button, *self.flip_buttons) if w.get_visible()) + 12
            self.code_controls.adapt(available-reserved, side)
        _, size = child.get_preferred_size()
        width, height = size.width, size.height
        allocation.width, allocation.height = width, height
        if x + w < 0 or x > vw or y + h < 0 or y > vh:
            allocation.x, allocation.y = -width - 1, -height - 1
            return True
        if self.mover.active and self.mover.offset:
            # Stay on the grabbed side until release, even at an edge.
            left, top = x + self.mover.offset[0], y + self.mover.offset[1]
        else:
            shape = self.board.selected_shape
            rotate_y = shape.handles(self.board._geometry())["rotate"][1] if shape else y
            gap = 12 if self.tables.controls.get_visible() else 18
            left = x if code else x + (w - width) / 2
            bottom, top_edge = max(y + h, rotate_y), min(y, rotate_y)
            if self.board.selected_text and self.text_overlay:
                frame = self.text_overlay.positions.get(self.text_overlay.frame)
                if frame:
                    top_edge = min(top_edge, frame[1])
                    bottom = max(bottom, frame[1] + frame[3])
            top = top_edge - gap - height
            if top < 4:
                top = bottom + gap
                if top + height > vh - 4:
                    top = y + (h - height) / 2
                    left = x + w + gap if x + w + gap + width <= vw else x - gap - width
        allocation.x = round(max(4, min(left, vw - width - 4)))
        allocation.y = round(max(4, min(top, vh - height - 4)))
        return True

    def choose_shape_color(self, part):
        shape = self.board.selected_shape
        if shape is None or self.color_dialog:
            return
        if part == "fill":
            initial = Gdk.RGBA(*(shape.fill or (*shape.rgb, 1)))
        else:
            initial = Gdk.RGBA(*shape.rgb, shape.opacity)

        def apply(color):
            if shape is not self.board.selected_shape:
                return
            if part == "fill":
                self.board.style_shape(shape, fill=tuple(color) if color else None)
                self.remember_option(shape.kind + "_fill", color_hex(color) if color else "")
            else:
                self.board.style_shape(shape, rgb=(color.red, color.green, color.blue), opacity=color.alpha)
                self.remember_option(shape.kind + "_outline", color_hex(color))

        self.color_dialog = choose_color(self, initial, apply)
        if part == "fill":
            reset = Gtk.Button(label="No fill", height_request=36)
            reset.set_tooltip_text("Clear fill")
            reset.connect("clicked", lambda *_: apply(None))
            self.color_dialog.add_action_widget(reset, Gtk.ResponseType.CANCEL)
            reset.show()
        self.color_dialog.set_title(f"Shape {part} color")
        self.color_dialog.connect("destroy", self.color_dialog_closed)

    def board_actions(self):
        menu = Gtk.MenuButton()
        menu.add(Gtk.Image.new_from_icon_name("open-menu-symbolic", Gtk.IconSize.BUTTON))
        menu.set_tooltip_text("Board actions")
        menu.get_accessible().set_name("Board actions")
        popup = Gtk.Popover.new(menu)
        box = Gtk.Box(orientation=VERTICAL, margin=3)
        popup.add(box)
        def check_updates(control):
            from updatedialog import UpdateDialog
            UpdateDialog(self, control)

        def open_github():
            from updates import REPO
            from webbar import open_in_browser
            menu.set_active(False)
            open_in_browser(self, f"https://github.com/{REPO}")

        def entry(title, action, container=box):
            row = Gtk.Button(label=title)
            row.set_tooltip_text(title)
            row.set_relief(Gtk.ReliefStyle.NONE)
            row.get_child().set_xalign(0)
            row.connect("clicked", lambda *_: menu.set_active(False))
            row.connect("clicked", action)
            container.add(row)
            return row

        touch = Gtk.CheckButton(label="Auto-show touch keyboard")
        touch.set_tooltip_text("Show when tapping a text field")
        touch.set_active(self.prefs.touch_keyboard)
        touch.connect("toggled", lambda row: self.remember_option("touch_keyboard", row.get_active()))
        box.add(touch)
        self.shortcuts_button = entry("Keyboard Shortcuts", lambda *_: self.show_shortcuts())
        self.update_button = entry("Check for Updates", check_updates)
        links = Gtk.Box(spacing=4)
        box.add(links)
        self.about_button = entry("About", self.show_about, links)
        self.about_button.set_hexpand(True)
        github = button(local_icon("github"), "Lessonboard GitHub", open_github)
        github.set_relief(Gtk.ReliefStyle.NONE)
        github.set_always_show_image(True)
        github.set_size_request(44, 44)
        links.add(github)
        help_button = Gtk.MenuButton(label="Help")
        help_button.set_tooltip_text("Help")
        help_button.set_relief(Gtk.ReliefStyle.NONE)
        help_button.set_image(Gtk.Image.new_from_icon_name("go-next-symbolic", Gtk.IconSize.MENU))
        help_button.set_image_position(Gtk.PositionType.RIGHT)
        help_button.set_always_show_image(True)
        help_button.set_direction(Gtk.ArrowType.RIGHT)
        help_popup = Gtk.Popover.new(help_button)
        help_popup.set_transitions_enabled(False)
        options = Gtk.Box(orientation=VERTICAL, margin=3)
        help_popup.add(options)
        help_button.set_popover(help_popup)
        box.add(help_button)

        def help_action(label, action):
            row = Gtk.Button(label=label)
            row.set_tooltip_text(label)
            row.set_size_request(-1, 44)
            row.connect("clicked", lambda *_: help_button.set_active(False))
            row.connect("clicked", lambda *_: menu.set_active(False))
            row.connect("clicked", action)
            options.add(row)
            return row

        copy = help_action("Copy latest report", self.copy_report)
        folder = help_action("Open log folder", self.open_log_folder)

        def update_help(button):
            if button.get_active():
                copy.set_sensitive(bool(self.reports and self.reports.read()))
                folder.set_sensitive(bool(self.reports))

        help_button.connect("toggled", update_help)
        options.show_all()
        box.show_all()
        menu.set_popover(popup)
        return menu

    def copy_report(self, *_):
        text = self.reports.read()
        if not text:
            self.message("No report available")
            return
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(text, -1)
        self.message("Report copied")

    def open_log_folder(self, *_):
        folder = self.reports.path.parent

        def opened(source, result):
            try:
                Gio.AppInfo.launch_default_for_uri_finish(result)
            except GLib.Error:
                if not self.closed:
                    self.message("Couldn’t open the log folder")

        try:
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            if sys.platform == "win32":
                os.startfile(str(folder))
            else:
                Gio.AppInfo.launch_default_for_uri_async(folder.as_uri(), None, None, opened)
        except (OSError, ValueError, GLib.Error):
            self.message("Couldn’t open the log folder")

    def show_about(self, *_):
        import updates
        from webbar import open_in_browser

        # Keep the desktop's title bar. Some window managers draw it even
        # when GTK supplies a second header with its own close icon.
        dialog = Gtk.AboutDialog(transient_for=self, modal=True, destroy_with_parent=True,
                                 use_header_bar=False)
        dialog.set_icon(self.get_icon())
        # GTK omits its footer button on desktops that prefer header bars.
        if dialog.get_widget_for_response(Gtk.ResponseType.DELETE_EVENT) is None:
            dialog_button(dialog, "Close", Gtk.ResponseType.CLOSE)
        dialog.set_program_name("Lessonboard")
        dialog.set_version(updates.VERSION)
        dialog.set_logo(GdkPixbuf.Pixbuf.new_from_file_at_scale(str(ICON), 72, 72, True))
        dialog.set_website(updates.RELEASES)
        dialog.set_website_label("GitHub Releases")
        dialog.set_license_type(Gtk.License.GPL_3_0_ONLY)

        def open_link(_, url):
            open_in_browser(self, url)
            return True

        dialog.connect("activate-link", open_link)
        dialog.connect("key-press-event", cancel_on_escape)
        dialog.connect("response", lambda *_: dialog.destroy())
        dialog.show()

    def show_shortcuts(self):
        if self.shortcut_editor:
            self.shortcut_editor.present()
            return
        from shortcuteditor import ShortcutEditor
        self.shortcut_editor = ShortcutEditor(self)
        self.shortcut_editor.connect("destroy", lambda *_: setattr(self, "shortcut_editor", None))

    def shortcut_hint(self, action, title):
        keys = self.shortcuts.label(action)
        return f"{title} ({keys})" if keys else title

    def refresh_shortcut_hints(self):
        # Keep hover labels to the name and current shortcut. Show variants inside menus.
        self.files.hints()
        for action, widget in (
                ("calculator", self.calculator_button), ("browser", self.browser_button), ("code", self.code_button),
                ("clear", self.clear_button), ("new_page", self.insert_page_button),
                ("import", self.add_files_button), ("import_here", self.import_here_button),
                ("table", self.insert_table_button), ("previews", self.pages_button),
                ("help", self.shortcuts_button), ("snapshot", self.code_pin),
                ("group", self.group_button), ("ungroup", self.ungroup_button),
                ("flip_horizontal", self.flip_buttons[0]), ("flip_vertical", self.flip_buttons[1]),
                ("previous", self.prev_button),
                ("next", self.next_button), ("undo", self.undo_button), ("redo", self.redo_button),
                ("zoom_in", self.zoom_in_button), ("zoom_out", self.zoom_out_button),
                ("fit", self.fit_button), ("fullscreen", self.present_button),
                ("pointer", self.pointer_button), ("pen", self.pen_button), ("eraser", self.eraser_button),
                ("line", self.line_button), ("shape", self.shape_button), ("text", self.text_button), ("pan", self.pan_button),
                ("bold", self.text_controls.bold_button), ("italic", self.text_controls.italic_button),
                ("underline", self.text_controls.underline_button)):
            widget.set_tooltip_text(self.shortcut_hint(action, COMMANDS[action][0]))
        def hint(action):
            return self.shortcut_hint(action, COMMANDS[action][0])
        for action, entry in (("copy", self.copy_action), ("group", self.group_action),
                              ("ungroup", self.ungroup_action), ("snapshot", self.pin_action)):
            entry.set_tooltip_text(self.shortcut_hint(action, entry.get_label()))
        if hasattr(self.calculator, "pin_button"):
            self.calculator.pin_button.set_tooltip_text(hint("snapshot"))
        self.timer_button.set_tooltip_text(hint("timer"))
        for kind, choice in self.shape_choices.items():
            choice.set_tooltip_text(self.shortcut_hint(kind, SHAPES[kind]))
        for action, choice in zip(("line", "arrow", "double_arrow"), self.line_presets):
            choice.set_tooltip_text(hint(action))
        for row in self.page_sidebar.rows.values():
            if row.actions:
                row.refresh_shortcuts()
        self.theme_button.set_tooltip_text(self.shortcut_hint("theme", self.theme_button.get_accessible().get_name()))
        self.board.trash.label = self.clear_button.get_tooltip_text()
        self.refresh_palette()

    def zoom_text(self):
        return f"{self.board.zoom * 100:.2f}".rstrip("0").rstrip(".") + "%"

    def click_zoom(self, entry, event):
        if event.button != Gdk.BUTTON_PRIMARY or self.get_focus() == entry:
            return False
        entry.grab_focus()
        entry.select_region(0, -1)
        return True

    def commit_zoom(self):
        text = self.zoom_label.get_text().strip()
        if text != self.zoom_text():
            try:
                value = float(text.removesuffix("%").strip()) / 100
            except ValueError:
                return False
            if not self.board.MIN_ZOOM <= value <= self.board.MAX_ZOOM:
                return False
            self.board.set_zoom(value)
        self.zoom_label.set_text(self.zoom_text())
        return True

    def apply_typed_zoom(self, entry):
        if self.commit_zoom():
            self.board.grab_focus()
        else:
            self.message(f"Enter a zoom from {self.board.MIN_ZOOM:.0%} to {self.board.MAX_ZOOM:.0%}.")
            entry.select_region(0, -1)

    def zoom_focus_changed(self, window, focus):
        was_editing = self.editing_zoom
        self.editing_zoom = focus == self.zoom_label
        if self.editing_zoom:
            self.zoom_label.select_region(0, -1)
        elif was_editing and not self.commit_zoom():
            self.zoom_label.set_text(self.zoom_text())

    def visible_page_bounds(self):
        """Visible page without any overlapping presentation controls."""
        w, h = self.board._size()
        if self.board._page is None:
            return 0, 0, w, h
        x, y, pw, ph = self.board._geometry()
        l, t, r, b = max(0, x), max(0, y), min(w, x+pw), min(h, y+ph)
        if self.presenting:
            if self.header.get_visible():
                t = max(t, self.header.get_allocated_height())
            if self.footer.get_visible():
                b = min(b, h-self.footer.get_allocated_height())
            if self.tools.get_visible():
                side = self.prefs.toolbar
                if side == "left":
                    l = max(l, self.tools.get_allocated_width())
                elif side == "right":
                    r = min(r, w-self.tools.get_allocated_width())
                else:
                    t = max(t, self.header.get_allocated_height()+self.tools.get_allocated_height())
            rail = self.page_sidebar.rail
            if rail.get_visible():
                inset = self.fullscreen_bars.frames[rail].get_margin_end()
                r = min(r, w - inset - rail.get_allocated_width())
        return l, t, max(1, r-l), max(1, b-t)

    def window_configured(self, widget, event):
        # On Wayland a popover can send its own configure events through
        # this window. Its dimensions must never switch the whole UI to compact.
        if event.window == self.get_window():
            self.size_scroll_cue(widget, event)
            self.adapt_bars(widget, event)
        return False

    def size_scroll_cue(self, widget, event):
        # Set the request before allocation so it follows this resize, not the next.
        cue_width = max(6, round(14 * min(1, event.width/1000, event.height/680)))
        if self.board.scroll_cue.get_size_request()[0] != cue_width:
            self.board.scroll_cue.set_size_request(cue_width, -1)
        return False

    def adapt_bars(self, widget, allocation):
        # GTK reports logical pixels and scales them for the current monitor.
        # Respond to the actual window too, including tiled and fullscreen sizes.
        compact = allocation.width < 840 or allocation.height < 640
        show_separator = allocation.width >= 430
        state = compact, show_separator
        if state == self.layout_state:
            return
        self.layout_state = state
        context = self.get_style_context()
        if compact:
            context.add_class("compact")
        else:
            context.remove_class("compact")
        self.tools.set_spacing(1 if compact else 2)
        self.header.set_spacing(3 if compact else 6)
        self.footer.set_spacing(1 if compact else 3)
        self.brand.set_pixel_size(22 if compact else 26)
        self.header_separator.set_visible(show_separator)

    def tool_settings(self, eraser):
        if eraser:
            title, key = "Eraser", "E"
            image = local_icon("eraser")
        else:
            title, key = "Pen", "P"
            image = Gtk.Image.new_from_icon_name("document-edit-symbolic", Gtk.IconSize.BUTTON)
        menu = Gtk.MenuButton()
        menu.add(image)
        menu.set_tooltip_text(f"{title} ({key})")
        menu.get_accessible().set_name(f"{title} settings")
        popup, controls = self.settings_popup(menu)

        if eraser:
            self.eraser_mode = Gtk.ComboBoxText()
            self.eraser_mode.append("brush", "Brush")
            self.eraser_mode.append("stroke", "Stroke")
            self.eraser_mode.set_active_id(self.prefs.eraser_mode)
            self.eraser_mode.set_tooltip_text("Eraser mode")
            self.eraser_mode.get_accessible().set_name("Eraser mode")
            self.eraser_mode.connect("changed", self.change_eraser_mode)
            mode_row = Gtk.Box(spacing=6)
            mode_row.add(Gtk.Label(label="Mode"))
            mode_row.pack_start(self.eraser_mode, False, False, 0)
            controls.attach(mode_row, 0, 2, 2, 1)
            self.eraser_size = self.pen_slider("Eraser size", 1, 64, self.prefs.eraser_width, " px")
            self.eraser_size.connect("value-changed", self.change_eraser_width)
            controls.attach(Gtk.Label(label="Eraser size", xalign=0), 0, 0, 2, 1)
            controls.attach(self.brush_size_row(self.eraser_size), 0, 1, 2, 1)
        else:
            self.add_pen_controls(controls)
        controls.show_all()
        menu.set_popover(popup)
        menu.connect("toggled", self.tool_menu_toggled, eraser)
        return menu

    def line_style_choices(self, choose):
        choices = Gtk.Box(spacing=2)
        for style_id, title in STYLES.items():
            control = button(local_icon("line-" + style_id), title, lambda value=style_id: choose(value))
            control.set_size_request(44, 44)
            choices.add(control)
        choices.show_all()
        return choices

    @staticmethod
    def highlight_line_style(choices, selected):
        for value, control in zip(STYLES, choices.get_children()):
            context = control.get_style_context()
            if value == selected:
                context.add_class("selected-tool")
            else:
                context.remove_class("selected-tool")

    def set_line_style(self, value):
        self.remember_option("line_style", value)
        if value != "plain":
            self.remember_option("arrow_style", value)
        self.highlight_line_style(self.line_presets, value)
        if self.tool == "line":
            self.board.line_style = value

    def change_selected_line(self, value):
        item = self.board._selection.single_line()
        if item and value != item.style:
            updated = replace(item, style=value)
            self.board._commit_pointer(ItemChange(item, updated), (updated,))
        self.set_line_style(value)

    def stroke_color_button(self, *, selected):
        control = Gtk.Button()
        title = "Color"
        control.set_tooltip_text(title)
        control.get_accessible().set_name(title)
        def sample():
            item = self.board.selected_stroke() if selected else None
            return Gdk.RGBA(*item.rgb, item.opacity) if item else rgba(self.prefs.line_color)

        control.set_image(swatch_chip(sample, outline=True))
        control.set_always_show_image(True)
        if not selected:
            control.set_label(title)

        def choose(*_):
            item = self.board.selected_stroke() if selected else None
            if self.color_dialog or (selected and item is None):
                return
            if not selected:
                self.line_button.set_active(False)
            initial = sample()

            def apply(color):
                if selected:
                    self.board.set_stroke_color(item, (color.red, color.green, color.blue), color.alpha)
                else:
                    self.set_line_color(color_hex(color))

            self.color_dialog = choose_color(self, initial, apply)
            self.color_dialog.set_title(title)
            self.color_dialog.connect("destroy", self.color_dialog_closed)

        control.connect("clicked", choose)
        return control

    def set_line_color(self, value):
        self.remember_option("line_color", value)
        self.line_color.queue_draw()
        self.update_ink()

    def line_settings(self):
        menu = Gtk.MenuButton()
        menu.add(local_icon("line-tool"))
        menu.set_tooltip_text("Line")
        menu.get_accessible().set_name("Line")
        popup, grid = self.settings_popup(menu)
        def choose(value):
            self.set_line_style(value)
            menu.set_active(False)
            self.board.grab_focus()
        self.line_presets = self.line_style_choices(choose)
        self.highlight_line_style(self.line_presets, self.prefs.line_style)
        grid.add(self.line_presets)
        self.line_color = self.stroke_color_button(selected=False)
        grid.attach(self.line_color, 0, 1, 1, 1)
        grid.show_all()
        menu.set_popover(popup)
        menu.connect("toggled", lambda control: self.select_tool("line") if control.get_active() else None)
        return menu

    def shape_settings(self):
        menu = Gtk.MenuButton()
        menu.add(local_icon("shapes"))
        menu.set_tooltip_text("Shape")
        menu.get_accessible().set_name("Shape")
        popup, grid = self.settings_popup(menu)
        grid.set_column_spacing(4)
        grid.set_row_spacing(4)
        self.shape_choices = {}
        columns = 3
        for index, (kind, label) in enumerate(SHAPES.items()):
            choice = Gtk.Button()
            icon = local_icon(kind)
            icon.set_pixel_size(26)
            choice.add(icon)
            choice.set_size_request(48, 44)
            choice.get_accessible().set_name(label)
            choice.connect("clicked", self.choose_shape, kind)
            grid.attach(choice, index % columns, index // columns, 1, 1)
            self.shape_choices[kind] = choice
        snap = Gtk.CheckButton(label="Snap rotation to 15°")
        snap.set_tooltip_text(snap.get_label())
        self.board.snap_rotation = self.prefs.snap_rotation
        snap.set_active(self.board.snap_rotation)
        def toggle_snap(control):
            self.board.snap_rotation = control.get_active()
            self.remember_option("snap_rotation", self.board.snap_rotation)
        snap.connect("toggled", toggle_snap)
        grid.attach(snap, 0, (len(SHAPES) + columns - 1) // columns, columns, 1)
        grid.show_all()
        menu.set_popover(popup)
        menu.connect("toggled", lambda control: self.select_tool("shape") if control.get_active() else None)
        return menu

    def choose_shape(self, choice, kind):
        self.prefs.shape_kind = kind
        self.queue_preference_save()
        self.select_tool("shape")
        self.shape_button.set_active(False)
        self.board.grab_focus()

    def settings_popup(self, menu):
        popup = Gtk.Popover.new(menu)
        popup.set_modal(False)
        controls = Gtk.Grid(column_spacing=12, row_spacing=6, margin=10)
        popup.add(controls)
        return popup, controls

    def page_settings(self):
        menu = Gtk.MenuButton()
        menu.add(Gtk.Image.new_from_icon_name("document-new-symbolic", Gtk.IconSize.BUTTON))
        menu.set_tooltip_text("Add")
        menu.get_accessible().set_name("Add")
        popup, controls = self.settings_popup(menu)
        self.page_background = rgba(self.prefs.page_background)
        self.custom_page_background = Gdk.RGBA()
        if self.prefs.custom_page_background:
            self.custom_page_background = rgba(self.prefs.custom_page_background)
        choices = Gtk.Box(spacing=2)
        self.page_color_buttons = fixed_color_buttons(self.set_page_background)
        self.background_button = Gtk.Button()
        self.background_button.set_tooltip_text("BG color")
        self.background_button.get_accessible().set_name("BG color")
        self.custom_color_icon = Gtk.Stack()
        palette = Gtk.Image.new_from_icon_name("applications-graphics-symbolic", Gtk.IconSize.BUTTON)
        self.custom_color_icon.add_named(palette, "palette")
        chip = Gtk.DrawingArea()
        chip.set_size_request(14, 14)
        chip.connect("draw", lambda widget, cr: draw_swatch(widget, cr, self.custom_page_background))
        self.custom_color_icon.add_named(chip, "swatch")
        self.custom_color_icon.show_all()
        self.background_button.add(self.custom_color_icon)
        self.background_button.connect("clicked", self.choose_page_background)
        self.page_color_buttons["Custom"] = self.background_button
        for choice in self.page_color_buttons.values():
            choices.add(choice)
        self.refresh_page_colors()
        patterns = Gtk.Box()
        patterns.get_style_context().add_class("linked")
        plain = Gtk.RadioButton.new_with_label_from_widget(None, "Plain")
        graph = Gtk.RadioButton.new_with_label_from_widget(plain, "Graph")
        graph.set_image(Gtk.Image.new_from_icon_name("view-grid-symbolic", Gtk.IconSize.MENU))
        graph.set_always_show_image(True)
        for choice, pattern in ((plain, "plain"), (graph, "graph")):
            choice.set_tooltip_text(choice.get_label())
            choice.set_mode(False)
            choice.set_active(self.prefs.page_pattern == pattern)
            choice.connect("toggled", self.choose_page_pattern, pattern)
            patterns.add(choice)

        def menu_action(label, icon):
            action = Gtk.Button(label=label)
            image = Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.MENU)
            image.set_margin_end(6)
            action.set_image(image)
            action.set_always_show_image(True)
            action.get_child().set_halign(Gtk.Align.START)
            return action

        self.insert_page_button = menu_action(COMMANDS["new_page"][0], "list-add-symbolic")
        self.insert_page_button.connect("clicked", lambda *_: self.add_blank_page())
        controls.attach(Gtk.Label(label="Background", xalign=0), 0, 0, 1, 1)
        controls.attach(patterns, 1, 0, 1, 1)
        controls.attach(Gtk.Label(label="BG color", xalign=0), 0, 1, 1, 1)
        controls.attach(choices, 1, 1, 1, 1)
        controls.attach(self.insert_page_button, 0, 2, 2, 1)
        controls.attach(Gtk.Separator(), 0, 3, 2, 1)
        add_files = self.add_files_button = menu_action(COMMANDS["import"][0], "edit-copy-symbolic")
        add_files.connect("clicked", lambda *_: self.choose_files())
        controls.attach(add_files, 0, 4, 2, 1)
        action = self.import_here_button = menu_action(COMMANDS["import_here"][0], "insert-image-symbolic")
        action.connect("clicked", lambda *_: self.choose_files(insert=True))
        controls.attach(action, 0, 5, 2, 1)
        controls.show_all()
        menu.set_popover(popup)
        return menu

    def choose_page_pattern(self, choice, pattern):
        if choice.get_active() and self.prefs.page_pattern != pattern:
            self.prefs.page_pattern = pattern
            self.queue_preference_save()

    def exclusive_tool_menu(self, menu):
        if menu.get_active():
            for other in self.tool_menus:
                if other is not menu and other.get_popover():
                    other.set_active(False)
                    other.get_popover().hide()

    def choose_page_background(self, *_):
        initial = self.custom_page_background if self.prefs.custom_page_background else self.page_background
        self.open_background_picker(initial, self.set_page_background)

    def open_background_picker(self, initial, apply):
        if self.color_dialog:
            self.color_dialog.present()
            return
        self.color_dialog = choose_color(self, initial, apply)
        self.color_dialog.set_title("Page background")
        self.color_dialog.connect("destroy", self.color_dialog_closed)

    def set_page_background(self, color):
        if self.pages and isinstance(self.pages[self.index].document, BlankDocument):
            self.change_preview_background(self.pages[self.index], color)
        else:
            self.remember_background(color)

    def refresh_page_colors(self):
        selected = {"#ffffff": "White", "#000000": "Black"}.get(color_hex(self.page_background), "Custom")
        for name, choice in self.page_color_buttons.items():
            context = choice.get_style_context()
            if name == selected:
                context.add_class("selected-tool")
            else:
                context.remove_class("selected-tool")
            choice.get_accessible().set_description("Selected page color" if name == selected else "")
        self.custom_color_icon.set_visible_child_name("swatch" if self.prefs.custom_page_background else "palette")
        self.custom_color_icon.queue_draw()

    def remember_background(self, color):
        self.page_background = color.copy()
        background = color_hex(color)
        if background not in ("#ffffff", "#000000"):
            self.prefs.custom_page_background = background
            self.custom_page_background = rgba(background)
        self.refresh_page_colors()
        if background != self.prefs.page_background:
            self.prefs.page_background = background
            self.queue_preference_save()

    def add_blank_page(self):
        self.insert_blank_page(self.page_background)
        self.add_page_button.set_active(False)
        self.board.grab_focus()

    def open_timer(self):
        self.close_tool_menus()
        return self.timers.open()

    def page_link(self, x, y, geometry):
        if self.pages and not self.pending_page and not self.importing:
            page = self.pages[self.index]
            if isinstance(page.document, PdfDocument):
                return page.document.link_at(page.number, x, y, geometry)
        return None

    def close_tool_menus(self):
        dismissed = self.page_sidebar and self.page_sidebar.dismiss_preview()
        for menu in self.tool_menus:
            menu.set_active(False)
            # GtkMenuButton animates dismissal. Clear the page before the first ink sample.
            menu.get_popover().hide()
        return dismissed

    def tool_menu_toggled(self, menu, eraser):
        if menu.get_active():
            self.select_tool("eraser" if eraser else "pen")

    @property
    def erasing(self):
        return self.tool == "eraser"

    def finish_editors(self, deselect=False):
        if self.handle_touch:
            self.handle_touch.interrupt()
        self.mover.cancel()
        self.tables.finish()
        if self.calculator:
            self.calculator.finish()
        if self.code_editor and self.code_editor.active:
            self.code_editor.finish()
        self.text_overlay.finish(deselect=deselect, focus=False)

    def select_tool(self, tool):
        if self.calculator:
            self.calculator.finish(select=tool == "pointer")
        self.board.cancel_placement()
        if self.text_overlay and tool != self.tool:
            self.finish_editors(deselect=True)
        self.add_page_button.set_active(False)
        self.insert_table_button.set_active(False)
        if self.reports and tool != self.tool:
            self.reports.note("Tool " + tool)
        self.tool = tool
        self.update_ink()
        if self.calculator:
            self.calculator.sync_playback()
        for name, control in (("pointer", self.pointer_button), ("pen", self.pen_button),
                              ("eraser", self.eraser_button), ("line", self.line_button), ("shape", self.shape_button), ("text", self.text_button), ("code", self.code_button), ("pan", self.pan_button)):
            context = control.get_style_context()
            if name == tool:
                context.add_class("selected-tool")
            else:
                if isinstance(control, Gtk.MenuButton):
                    control.set_active(False)
                context.remove_class("selected-tool")
        self.update_eraser()
        self.board.set_pan_tool(tool == "pan")
        self.board.set_text_tool(tool == "text")
        self.board.set_pointer_tool(tool == "pointer")
        if self.tool != "pen":
            self.board.quick_arrow = None
        if self.board.line_draft:
            self.board._cancel_ink()
        if self.board.code_tool != (tool == "code"):
            self.board._cancel_ink()
        self.board.code_tool = tool == "code"
        self.board.line_style = self.prefs.line_style if tool == "line" else None
        kind = self.prefs.shape_kind if tool == "shape" else None
        fill = getattr(self.prefs, kind + "_fill", "") if kind else ""
        self.board.set_shape_tool(kind, tuple(rgba(fill)) if fill else None)
        self.board._cursor()
        for kind, choice in self.shape_choices.items():
            context = choice.get_style_context()
            if kind == self.prefs.shape_kind:
                context.add_class("selected-tool")
            else:
                context.remove_class("selected-tool")

    def add_pen_controls(self, controls):
        self.brush_size = self.pen_slider("Brush size", 1, MAX_PEN_WIDTH, self.prefs.width, " px")
        self.transparency = self.pen_slider("Transparency", 0, 100, self.prefs.transparency, "%")
        self.brush_size.connect("value-changed", self.change_width)
        self.transparency.connect("value-changed", self.change_transparency)
        for row, (title, slider) in enumerate((("Brush size", self.brush_size),
                                               ("Transparency", self.transparency))):
            controls.attach(Gtk.Label(label=title, xalign=0), 0, 2 * row, 2, 1)
            control = self.brush_size_row(slider) if slider is self.brush_size else slider
            controls.attach(control, 0, 2 * row + 1, 2, 1)

        palette = Gtk.Box(orientation=HORIZONTAL, spacing=2, homogeneous=True)
        self.color_buttons = []
        for slot in range(len(self.prefs.colors)):
            chip = Gtk.DrawingArea()
            chip.set_size_request(18, 18)
            chip.connect("draw", self.draw_color_chip, slot)
            swatch = style(Gtk.Button(), "color-slot")
            swatch.add(chip)
            swatch.connect("clicked", self.choose_slot, slot)
            swatch.connect("key-press-event", self.color_button_key)
            swatch.connect("key-release-event", self.color_button_key)
            palette.pack_start(swatch, True, True, 0)
            self.color_buttons.append(swatch)
        self.refresh_palette()
        controls.attach(Gtk.Label(label="Colors", xalign=0), 0, 4, 2, 1)
        controls.attach(palette, 0, 5, 2, 1)

    @staticmethod
    def brush_size_row(slider):
        row = Gtk.Box(spacing=4)
        for icon, title, step in (("list-remove-symbolic", "Decrease size by 1 px", -1),
                                  ("list-add-symbolic", "Increase size by 1 px", 1)):
            control = button(icon, title, lambda step=step: slider.set_value(slider.get_value() + step))
            control.set_size_request(32, 32)
            if step > 0:
                row.pack_start(slider, True, True, 0)
            row.pack_start(control, False, False, 0)
        return row

    @staticmethod
    def pen_slider(name, low, high, value, unit):
        slider = Gtk.Scale.new_with_range(HORIZONTAL, low, high, 1)
        slider.set_digits(0)
        slider.set_round_digits(0)
        slider.set_value_pos(Gtk.PositionType.RIGHT)
        slider.set_size_request(184, -1)
        slider.set_hexpand(True)
        slider.set_tooltip_text(name)
        slider.get_accessible().set_name(name)
        slider.connect("format-value", lambda _, val: f"{val:.0f}{unit}")
        bind_slider_wheel(slider, 5 if unit == "%" else 1)
        slider.set_value(value)
        return slider

    @staticmethod
    def color_button_key(button, event):
        if (event.state & Gtk.accelerator_get_default_mod_mask()
                or event.keyval not in (Gdk.KEY_space, Gdk.KEY_Return, Gdk.KEY_KP_Enter)):
            return False
        if event.type == Gdk.EventType.KEY_RELEASE:
            button.clicked()
        return True

    def draw_color_chip(self, widget, cr, slot):
        color = Gdk.RGBA()
        color.parse(self.prefs.colors[slot])
        draw_swatch(widget, cr, color)
        if slot == self.prefs.color_slot:
            cr.translate(widget.get_allocated_width() / 2, widget.get_allocated_height() / 2)
            brightness = 0.299 * color.red + 0.587 * color.green + 0.114 * color.blue
            contrast = 0 if brightness > 0.56 else 1
            cr.set_source_rgb(contrast, contrast, contrast)
            cr.set_line_width(2)
            cr.move_to(-4, 0)
            cr.line_to(-1, 3)
            cr.line_to(4.5, -3.5)
            cr.stroke()
        return True

    def refresh_palette(self):
        for slot, swatch in enumerate(self.color_buttons):
            number = slot + 1
            label = (self.shortcut_hint("edit_color", "Edit color") if slot == self.prefs.color_slot
                     else self.shortcut_hint(f"color{number}", "Pen color"))
            swatch.set_tooltip_text(label)
            swatch.get_accessible().set_name(f"{label} · {self.prefs.colors[slot]}")
            swatch.queue_draw()

    def choose_slot(self, button, slot):
        if slot == self.prefs.color_slot:
            self.edit_slot(slot)
        else:
            self.select_slot(slot)

    def select_slot(self, slot):
        self.prefs.color_slot = slot
        self.refresh_palette()
        self.apply_pen()

    def edit_slot(self, slot):
        if self.color_dialog:
            self.color_dialog.present()
            return
        color = Gdk.RGBA()
        color.parse(self.prefs.colors[slot])
        self.color_dialog = choose_color(self, color, lambda rgba: self.change_color(slot, rgba), alpha=False)
        self.color_dialog.set_title(f"Pen color {slot + 1}")
        self.color_dialog.connect("destroy", self.color_dialog_closed)

    def color_dialog_closed(self, *_):
        self.color_dialog = None

    def change_color(self, slot, color):
        self.prefs.colors[slot] = color_hex(color)[:7]
        self.refresh_palette()
        self.apply_pen()

    def scroll_tool_size(self, steps):
        if self.tool not in ("pen", "eraser"):
            return
        slider = self.eraser_size if self.erasing else self.brush_size
        slider.set_value(slider.get_value() + steps)

    def change_width(self, slider):
        self.prefs.width = round(slider.get_value())
        self.apply_pen()

    def change_eraser_width(self, slider):
        self.prefs.eraser_width = round(slider.get_value())
        self.update_eraser()
        self.queue_preference_save()

    def change_eraser_mode(self, combo):
        self.prefs.eraser_mode = combo.get_active_id()
        self.update_eraser()
        self.queue_preference_save()

    def update_eraser(self):
        self.board.set_eraser(self.erasing, self.prefs.eraser_width, self.prefs.eraser_mode)

    def change_transparency(self, slider):
        self.prefs.transparency = round(slider.get_value())
        self.apply_pen()

    def update_ink(self):
        line = rgba(self.prefs.line_color)
        # Ctrl-drag and the temporary arrow shortcut create real LineItems too.
        self.board.line_ink = (line.red, line.green, line.blue), line.alpha
        outline = getattr(self.prefs, self.prefs.shape_kind + "_outline") if self.tool == "shape" else ""
        if outline:
            self.board.set_ink(outline[:7], self.prefs.width, rgba(outline).alpha)
        elif self.tool == "line":
            self.board.set_ink(self.prefs.line_color[:7], self.prefs.width, line.alpha)
        else:
            opacity = 1 - self.prefs.transparency / 100 if self.tool == "pen" else 1
            self.board.set_ink(self.prefs.ink, self.prefs.width, opacity)

    def apply_pen(self):
        self.update_ink()
        self.queue_preference_save()

    def remember_option(self, name, value):
        if getattr(self.prefs, name) != value:
            setattr(self.prefs, name, value)
            self.queue_preference_save()

    def queue_preference_save(self):
        # Keep dragging a slider independent of filesystem latency.
        if self.pref_save_timer:
            GLib.source_remove(self.pref_save_timer)
        self.pref_save_timer = GLib.timeout_add(200, self.save_preferences)

    def save_preferences(self):
        self.pref_save_timer = 0
        try:
            self.prefs.save()
        except OSError:
            if not self.closed:
                self.message("Settings changed for this session. Couldn’t save preferences.")
        return False

    def apply_theme(self):
        dark = self.prefs.theme == "dark"
        context = self.get_style_context()
        if dark:
            context.add_class("dark")
        else:
            context.remove_class("dark")
        Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", dark)
        set_app_theme(self.prefs.theme)
        self.board.set_dark(dark)
        for page in tuple(self.thumbnails.cache) + tuple(self.thumbnails.wanted):
            self.refresh_thumbnail(page)
        if self.thumbnails.job_page:
            self.refresh_thumbnail(self.thumbnails.job_page)
        icon = "weather-clear-symbolic" if dark else "weather-clear-night-symbolic"
        title = "Day mode" if dark else "Dark mode"
        self.theme_button.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
        self.theme_button.set_tooltip_text(self.shortcut_hint("theme", title))
        self.theme_button.get_accessible().set_name(title)

    def toggle_theme(self, *_):
        self.prefs.theme = "day" if self.prefs.theme == "dark" else "dark"
        self.apply_theme()
        if self.pref_save_timer:
            GLib.source_remove(self.pref_save_timer)
        self.save_preferences()

    def object_layout_changed(self, change, forward=True):
        # Single-block corner drags while inactive use the selection history.
        if isinstance(change, ItemChange):
            before, after = change.before, change.after
        elif isinstance(change, GroupChange):
            if len(change.items) != 1 or change.ink:
                for before, after in change.items:
                    if isinstance(after, WebItem):
                        self.calculator.restore_layout(after if forward else before)
                return
            before, after = change.items[0]
        else:
            return
        if isinstance(before, TableItem) and isinstance(after, TableItem):
            if (before.width, before.height) != (after.width, after.height):
                item = after if forward else before
                self.remember_option("table_cell_size", (item.width/len(item.cells[0]),
                                                         item.height/len(item.cells)))
            return
        if not isinstance(before, WebItem) or not isinstance(after, WebItem):
            return
        item = after if forward else before
        if before.crop == after.crop and before.uncropped_size != after.uncropped_size:
            self.remember_option(item.size_preference, item.uncropped_size)
        # An inactive block previews a drag with its snapshot. Reflow on release.
        self.calculator.restore_layout(item)

    def stroke_committed(self):
        self.files.changed()
        page = self.pages[self.index]
        self.object_layout_changed(page.strokes[-1])
        if isinstance(page.strokes[-1], (Park, RestorePark)):
            self.park_tabs.sync()
        page.undo_order.append(next(self.history_order))
        self.clear_redo_history()
        self.refresh_thumbnail(page)

    def clear_redo_history(self):
        self.undone_page_changes.clear()
        for page in self.pages:
            page.redo_strokes.clear()

    def request_thumbnail(self, page):
        return self.thumbnails.request(page)

    def refresh_thumbnail(self, page):
        self.thumbnails.invalidate(page)
        self.page_sidebar.invalidate_thumbnail(page)

    def clear_ink(self):
        if self.board.trash.active:
            return
        self.finish_editors(deselect=True)
        self.board.clear_ink()

    def record_addition(self, pages, position, navigate):
        self.files.changed()
        self.finish_editors()
        previous = self.pages[self.index] if self.pages else None
        self.clear_redo_history()
        self.page_changes.append(PageChange(tuple(pages), tuple(range(position, position + len(pages))),
                                           previous, navigate, next(self.history_order)))
        self.pages[position:position] = pages

    def history_action(self, redo):
        if self.importing or self.pending_page:
            return None
        page_changes = self.undone_page_changes if redo else self.page_changes
        latest = page_changes[-1] if page_changes else None
        order = latest.order if latest else 0
        for page in self.pages:
            if redo and page.redo_strokes:
                candidate = page.redo_strokes[-1][0]
            elif not redo and page.undo_order:
                candidate = page.undo_order[-1]
            else:
                continue
            if candidate > order:
                latest, order = page, candidate
        return latest

    def undo(self):
        self.apply_history(False)

    def redo(self):
        self.apply_history(True)

    def apply_history(self, redo):
        self.finish_editors()
        action = self.history_action(redo)
        if isinstance(action, PageChange):
            self.replay_page_change(action, redo)
        elif action:
            if self.pages[self.index] is action:
                self.replay_edit(action, redo)
                return

            def display(surface):
                self.finish_editors()
                if self.history_action(redo) is action:
                    self.show_page(self.pages.index(action), surface)
                    self.replay_edit(action, redo)
                self.message("")
                self.sync()

            self.render_for_display(action, display)

    def replay_edit(self, page, redo):
        self.files.changed()
        if redo:
            _, change = page.redo_strokes.pop()
            page.strokes.append(change)
            page.undo_order.append(next(self.history_order))
        else:
            change = page.strokes.pop()
            page.undo_order.pop()
            page.redo_strokes.append((next(self.history_order), change))
        self.object_layout_changed(change, redo)
        if isinstance(change, (Park, RestorePark)):
            self.park_tabs.sync()
        if isinstance(change, BackgroundChange):
            self.apply_background(page, change.after if redo else change.before)
        if isinstance(change, OrientationChange):
            self.apply_blank_dimensions(page, change.after if redo else change.before)
        self.board.refresh_ink(change)
        self.refresh_thumbnail(page)
        self.sync()

    def replay_page_change(self, change, redo):
        inserting = redo != change.removed
        members = set(change.pages)
        current = self.pages[self.index] if self.pages else None
        target = change.previous
        if inserting and (change.navigate or target is None):
            target = change.pages[0]
        elif not inserting:
            if change.removed and not self.timers.can_delete_page(change.pages[0]):
                return
            if target not in self.pages:
                target = next((page for page in self.pages if page not in members), None)

        def apply(surface):
            self.finish_editors()
            if self.history_action(redo) is not change:
                self.sync()
                return
            if inserting:
                for position, page in zip(change.positions, change.pages):
                    self.pages.insert(position, page)
            else:
                indexed = [(i, p) for i, p in enumerate(self.pages) if p in members]
                change.positions, change.pages = zip(*indexed)
                self.pages[:] = [p for p in self.pages if p not in members]
                for page in members:
                    self.cache.pop(page, None)
                    self.thumbnails.discard(page)
                change.previous = target

            source, dest = self.page_changes, self.undone_page_changes
            if redo:
                source, dest = dest, source
            dest.append(source.pop())
            self.files.changed()
            change.order = next(self.history_order)
            self.message("")
            if target is None:
                self.index = self.target = 0
                self.board.set_page(None, [])
            elif target is current:
                self.index = self.target = self.pages.index(target)
            else:
                self.show_page(self.pages.index(target), surface)
                return
            self.sync()

        if target is None or target is current:
            apply(None)
        else:
            self.render_for_display(target, apply)

    def sync(self):
        if not hasattr(self, "page_label"):
            return
        if self.calculator:
            self.calculator.reposition()
        if self.code_editor and self.code_editor.active:
            self.code_editor.reposition()
        if self.text_overlay:
            self.text_overlay.reposition()
        if hasattr(self, "park_tabs") and self._tab_page is not self.board._strokes:
            self._tab_page = self.board._strokes
            self.park_tabs.sync()
        loaded = bool(self.pages)
        name = self.pages[self.index].document.name if loaded else ""
        if self.timers:
            self.timers.sync()
        self.files.sync()
        if self.files.path:
            name = self.files.path.name
        self.file_label.set_text(name)
        self.set_title(f"{name} · Lessonboard" if loaded else "Lessonboard")
        self.page_label.set_text(f"Page {self.index + 1} of {len(self.pages)}" if loaded else "")
        self.empty_label.set_visible(not loaded)
        self.pointer_button.set_sensitive(loaded and not self.importing)
        self.pen_button.set_sensitive(loaded)
        self.eraser_button.set_sensitive(loaded)
        self.pages_button.set_sensitive(loaded)
        self.pan_button.set_sensitive(loaded and not self.importing)
        self.line_button.set_sensitive(loaded and not self.importing)
        self.code_button.set_sensitive(loaded and not self.importing)
        self.insert_table_button.set_sensitive(loaded and not self.importing and not self.pending_page)
        for control in (self.calculator_button, self.browser_button):
            control.set_sensitive(loaded and not self.importing and not self.pending_page)
        self.shape_button.set_sensitive(loaded and not self.importing)
        self.text_button.set_sensitive(loaded and not self.importing)
        self.add_page_button.set_sensitive(not self.importing)
        self.zoom_label.set_sensitive(loaded)
        self.fit_button.set_sensitive(loaded)
        self.undo_button.set_sensitive(self.history_action(False) is not None)
        self.clear_button.set_sensitive(loaded and self.board.has_ink())
        self.redo_button.set_sensitive(self.history_action(True) is not None)
        self.present_button.set_sensitive(loaded or self.presenting)
        if self.displayed_zoom != self.board.zoom or self.get_focus() != self.zoom_label:
            self.zoom_label.set_text(self.zoom_text())
            self.displayed_zoom = self.board.zoom
        self.prev_button.set_sensitive(not self.importing and self.target > 0)
        self.next_button.set_sensitive(not self.importing and self.target < len(self.pages) - 1)
        self.zoom_out_button.set_sensitive(loaded and self.board.zoom > self.board.MIN_ZOOM)
        self.zoom_in_button.set_sensitive(loaded and self.board.zoom < self.board.MAX_ZOOM)
        if self.page_sidebar:
            self.page_sidebar.sync()

    def message(self, text, seconds=4):
        if self.notice_timer:
            GLib.source_remove(self.notice_timer)
            self.notice_timer = 0
        self.notice.set_text(text)
        self.notice.set_visible(bool(text))
        if text and seconds:
            def hide():
                self.notice_timer = 0
                self.notice.hide()
                return False
            self.notice_timer = GLib.timeout_add_seconds(seconds, hide)

    def choose_files(self, *, insert=False):
        if self.importing or self.chooser or self.chooser_idle:
            return
        self.finish_editors()
        self.close_tool_menus()
        self.board.cancel_placement()
        # Allow the popover to release its input grab before opening a modal dialog.
        self.chooser_idle = GLib.idle_add(self._show_file_chooser, insert)

    def _show_file_chooser(self, insert):
        self.chooser_idle = 0
        if self.closed or self.importing or self.chooser:
            return GLib.SOURCE_REMOVE
        # A direct GTK dialog also works when the desktop portal is unavailable.
        chooser = Gtk.FileChooserDialog(title=COMMANDS["import_here" if insert else "import"][0],
                                        transient_for=self, modal=True, destroy_with_parent=True,
                                        action=Gtk.FileChooserAction.OPEN)
        chooser.keyboard = TouchKeyboard(chooser, self)
        dialog_button(chooser, "Cancel", Gtk.ResponseType.CANCEL)
        dialog_button(chooser, "Place" if insert else "Add", Gtk.ResponseType.ACCEPT)
        chooser.set_default_response(Gtk.ResponseType.ACCEPT)
        chooser.set_select_multiple(True)
        chooser.connect("key-press-event", cancel_on_escape)
        self.files.restore_folder(chooser)
        formats = Gtk.FileFilter()
        formats.set_name("PDFs and images")
        formats.add_mime_type("application/pdf")
        formats.add_pixbuf_formats()
        chooser.add_filter(formats)
        self.chooser = chooser
        def respond(dialog, response):
            if dialog is not self.chooser:
                return
            files = dialog.get_filenames() if response == Gtk.ResponseType.ACCEPT else []
            self.files.dismiss_chooser(dialog)
            if not files:
                self.board.grab_focus()
                return
            self.files.remember_folder(files[0])
            if insert:
                self.insertion.files(files, choose_position=True)
            else:
                self.import_files(files)
        chooser.connect("response", respond)
        self.files.show_chooser(chooser)
        return GLib.SOURCE_REMOVE

    def on_result(self, future, callback):
        def deliver(done):
            if not self.closed and not done.cancelled():
                callback(done)
            return False
        # The Future retains its callbacks. Pass the result through the idle
        # queue instead of closing over the Future and its full-size surface.
        # A page switch (including removal) waits on this render. Deliver
        # that result before painting the old page again on a busy display.
        priority = GLib.PRIORITY_HIGH_IDLE if future is self.pending_page else GLib.PRIORITY_DEFAULT_IDLE
        future.add_done_callback(lambda done: GLib.idle_add(deliver, done, priority=priority))

    def replace_lesson(self, pages, index, surface):
        self.timers.clear()
        self.cancel_navigation()
        self.cache.clear()
        self.page_changes.clear()
        self.undone_page_changes.clear()
        self.pages = [Page(doc, n, strokes=ops, code_positions=offsets)
                      for doc, n, ops, offsets in pages]
        self.show_page(index, surface)

    def open_project_files(self, paths):
        if not any(str(path).lower().endswith(PROJECT_SUFFIXES) for path in paths):
            return False
        if len(paths) == 1:
            self.files.open(Path(paths[0]).absolute())
        else:
            self.message("Open one Lessonboard project at a time.")
        return True

    def import_files(self, paths):
        if self.open_project_files(paths):
            return
        # The drop/placement navigator already opened each selected PDF.
        sources = [source if isinstance(source, PdfDocument) else Path(source) for source in paths]
        if not sources or self.importing:
            return
        self.cancel_navigation()
        self.importing = True
        self.sync()
        self.message("Adding pages…", seconds=0)
        def read():
            pages, errors, first = [], [], None
            for source in sources:
                try:
                    doc = source if isinstance(source, PdfDocument) else open_document(source)
                    preview = doc.render(0)
                    if first is None:
                        first = preview
                    pages.extend(Page(doc, number) for number in range(doc.count))
                except Exception as error:
                    errors.append(f"{source.name}: {error}")
            return pages, first, errors
        def imported(future):
            self.importing = False
            pages, first, errors = future.result()
            if pages:
                if self.reports and any(isinstance(p.document, PdfDocument) for p in pages):
                    self.reports.note("PDF imported (50+ pages)" if len(pages) >= 50 else "PDF imported")
                position = len(self.pages)
                if not position and self.tool != "pointer":
                    self.select_tool("pointer")
                self.record_addition(pages, position, navigate=True)
                self.show_page(position, first)
            if errors:
                self.message("Couldn’t open " + " · ".join(errors), 8)
            else:
                self.message("")
            self.sync()
        self.on_result(self.executor.submit(read), imported)

    def cancel_navigation(self):
        self.generation += 1
        self.target = self.index
        if self.pending_page:
            self.pending_page.cancel()
            self.pending_page = None

    def insert_blank_page(self, color, *, navigate=True):
        if self.importing:
            return
        width, height = 16, 9
        if self.pages:
            surface = self.cache[self.pages[self.index]]
            width, height = surface.get_width(), surface.get_height()
        document = BlankDocument(width, height, (color.red, color.green, color.blue, color.alpha), self.prefs.page_pattern)
        self.cancel_navigation()
        position = self.index + 1 if self.pages else 0
        self.record_addition([Page(document, 0)], position, navigate)
        self.message("")
        if navigate or len(self.pages) == 1:
            self.show_page(position, document.render(0))
        else:
            self.sync()

    def is_current_page(self, page):
        return bool(self.pages) and self.pages[self.index] is page and not self.importing

    def insert_preview_blank(self, page):
        if self.is_current_page(page):
            self.insert_blank_page(self.page_background, navigate=False)

    def duplicate_selection(self):
        selection = SelectionSnapshot(self.board, duplicate_web=self.calculator.duplicate)
        items = selection.duplicate(self.board)
        if len(items) == 1 and not selection.ink and isinstance(items[0], WebItem):
            self.calculator.open(items[0])

    def duplicate_preview_page(self, page):
        if not self.is_current_page(page):
            return
        self.cancel_navigation()
        self.finish_editors(deselect=True)
        # Start with the visible content in stacking order. Copying old
        # operations would retain the original page's live sessions.
        items = []
        web_blocks = []
        originals = self.board.visible_items()
        ink = tuple(self.board._visible_operations(False))
        order = layer_order(page.strokes, originals, ink)
        for item in originals:
            if isinstance(item, WebItem):
                item = self.calculator.duplicate(item)
                web_blocks.append(item)
            items.append(item)
        strokes = [BoardContent(tuple(items), ink, order)] if items or ink else []
        for group in parked_groups(page.strokes):
            parked = tuple(self.calculator.duplicate(item) if isinstance(item, WebItem) else item
                           for item in group.content.items)
            strokes.append(replace(group, targets=frozenset(), content=replace(group.content, items=parked)))
        duplicate = Page(page.document, page.number, strokes=strokes,
                         code_positions=page.code_positions.copy())
        position = self.index + 1
        self.record_addition([duplicate], position, navigate=True)
        self.message("")
        self.show_page(position, self.cache[page])
        if web_blocks:
            self.select_tool("pointer")
            self.calculator.open(web_blocks[0])

    def reorder_preview_page(self, page, step):
        if not self.is_current_page(page) or step not in (-1, 1):
            return
        dest = self.index + step
        if 0 <= dest < len(self.pages):
            self.cancel_navigation()
            self.pages[self.index], self.pages[dest] = self.pages[dest], page
            self.files.changed()
            self.index = self.target = dest
            if self.timers.cards:
                self.timers.update()
            self.message("")
            self.sync()

    def record_removal(self, page, neighbor):
        # Keep the original insertion and edits in order underneath the removal.
        # Wait for the neighboring page to render before changing any history.
        self.files.changed()
        self.clear_redo_history()
        self.page_changes.append(PageChange((page,), (self.pages.index(page),), neighbor,
                                            True, next(self.history_order), removed=True))
        self.pages.remove(page)
        self.cache.pop(page, None)
        self.thumbnails.discard(page)

    def remove_preview_page(self, page):
        if not self.is_current_page(page) or not self.timers.can_delete_page(page):
            return
        self.finish_editors(deselect=True)
        self.cancel_navigation()
        if len(self.pages) == 1:
            self.record_removal(page, None)
            self.index = self.target = 0
            self.message("")
            self.board.set_page(None, [])
            return
        neighbor = self.index + 1 if self.index + 1 < len(self.pages) else self.index - 1
        self.load_page(self.pages[neighbor], remove=page)

    def toggle_preview_orientation(self, page):
        if not self.is_current_page(page) or not isinstance(page.document, BlankDocument):
            return
        self.cancel_navigation()
        self.finish_editors(deselect=True)
        before = page.document.width, page.document.height
        after = (17, 22) if before[0] > before[1] else (16, 9)
        page.strokes.append(self.board.orientation_change(before, after))
        self.apply_blank_dimensions(page, after)
        self.stroke_committed()
        self.sync()

    def apply_blank_dimensions(self, page, dimensions):
        page.document = BlankDocument(*dimensions, page.document.rgba, page.document.pattern)
        surface = page.document.render(0)
        self.cache[page] = surface
        self.board.set_page(surface, page.strokes, page.document.paint_grid, code_positions=page.code_positions)

    def choose_preview_background(self, page):
        if not self.is_current_page(page) or not isinstance(page.document, BlankDocument):
            return
        self.open_background_picker(Gdk.RGBA(*page.document.rgba),
                                    lambda color: self.change_preview_background(page, color))

    def change_preview_background(self, page, color):
        if not self.is_current_page(page) or not isinstance(page.document, BlankDocument):
            return
        before = page.document.rgba
        after = (color.red, color.green, color.blue, color.alpha)
        if before != after:
            self.apply_background(page, after)
            page.strokes.append(BackgroundChange(before, after))
            self.stroke_committed()
            self.sync()
        else:
            self.remember_background(color)

    def apply_background(self, page, rgb):
        self.remember_background(Gdk.RGBA(*rgb))
        page.document = BlankDocument(page.document.width, page.document.height, rgb, page.document.pattern)
        surface = page.document.render(0)
        self.cache[page] = surface
        self.board.replace_background(surface, page.document.paint_grid)

    def show_page(self, index, surface):
        self.finish_editors(deselect=True)
        self.index = self.target = index
        page = self.pages[index]
        self.cache[page] = surface
        self.cache.move_to_end(page)
        while len(self.cache) > 2:
            self.cache.popitem(last=False)
        blank = isinstance(page.document, BlankDocument)
        self.board.set_page(surface, page.strokes, page.document.paint_grid if blank else None,
                            imported=not blank, code_positions=page.code_positions)
        if self.restore_view:
            self.restore_view = False
            if self.prefs.fullscreen:
                self.fullscreen()
        self.sync()
        if self.reports:
            self.reports.note("Page displayed")

    def move_page(self, delta):
        dest = self.target + delta
        if 0 <= dest < len(self.pages):
            if self.reports:
                self.reports.note("Next page" if delta > 0 else "Previous page")
            self.select_preview_page(self.pages[dest])

    def select_preview_page(self, page):
        if self.importing or page not in self.pages:
            return
        if self.is_current_page(page):
            self.cancel_navigation()
            self.message("")
            self.sync()
        else:
            self.load_page(page)

    def load_page(self, page, *, remove=None):
        self.finish_editors(deselect=True)
        self.cancel_navigation()
        self.target = self.pages.index(page)

        def display(surface):
            if remove is not None:
                self.finish_editors(deselect=True)
                self.record_removal(remove, page)
            self.message("")
            self.show_page(self.pages.index(page), surface)

        self.render_for_display(page, display)

    def render_for_display(self, page, display):
        if page in self.cache:
            display(self.cache[page])
            return
        token = self.generation
        self.message("Opening page…", seconds=0)
        if self.reports:
            self.reports.note("Rendering page")
        self.pending_page = self.executor.submit(page.document.render, page.number)
        self.sync()

        def rendered(future):
            if token != self.generation:
                return
            self.pending_page = None
            try:
                surface = future.result()
            except Exception as error:
                self.message(f"Couldn’t display page: {error}")
                self.target = self.index
                self.sync()
                return
            display(surface)
        self.on_result(self.pending_page, rendered)

    def toggle_maximized(self):
        if self.is_maximized():
            self.unmaximize()
        else:
            self.maximize()

    def toggle_fullscreen(self):
        if self.presenting:
            self.unfullscreen()
        elif self.pages:
            self.fullscreen()

    def toggle_controls(self):
        if self.presenting:
            self.fullscreen_bars.toggle()

    def presentation_layout(self, fullscreen):
        self.finish_editors()
        self.fullscreen_close.set_visible(fullscreen)
        self.fullscreen_bars.layout(fullscreen)
        icon = "view-restore-symbolic" if fullscreen else "view-fullscreen-symbolic"
        title = self.shortcut_hint("fullscreen", "Full screen")
        self.present_button.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
        self.present_button.set_tooltip_text(title)
        self.present_button.get_accessible().set_name(title)

    def window_state(self, widget, event):
        fullscreen = bool(event.new_window_state & Gdk.WindowState.FULLSCREEN)
        if sys.platform == "win32":
            self.window_controls.set_visible(not fullscreen)
            if event.changed_mask & Gdk.WindowState.MAXIMIZED:
                maximized = bool(event.new_window_state & Gdk.WindowState.MAXIMIZED)
                icon = "window-restore-symbolic" if maximized else "window-maximize-symbolic"
                title = "Restore" if maximized else "Maximize"
                self.maximize_button.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
                self.maximize_button.set_tooltip_text(title)
                self.maximize_button.get_accessible().set_name(title)
        if fullscreen != self.presenting:
            self.presenting = fullscreen
            if self.reports:
                self.reports.note("Fullscreen" if fullscreen else "Windowed")
            self.remember_option("fullscreen", fullscreen)
            self.presentation_layout(fullscreen)
            self.sync()
        return False

    def key_release(self, widget, event):
        if self.arrow_key == event.hardware_keycode:
            activate = self.tool == "pen" and self.board.quick_arrow and not self.board.quick_arrow_used
            self.arrow_key = self.board.quick_arrow = None
            if activate:
                self.set_line_style(self.prefs.arrow_style)
                self.select_tool("line")
            return True
        self._held_deletes.pop(event.hardware_keycode, None)
        return False

    def cancel_move(self):
        if self.handle_touch:
            self.handle_touch.interrupt()
        self.park_tabs.cancel()
        if self.timers and self.timers.moving:
            self.timers.moving.cancel_move()
            return
        self.mover.cancel()
        if self.board.trash.active:
            self.calculator._cancel()
            self.text_overlay.cancel_drag()
            self.board._cancel_ink()
            self.board.trash.reset()

    def window_blurred(self, *_):
        self.cancel_move()
        self.arrow_key = self.board.quick_arrow = None
        self._held_deletes.clear()
        return False

    def key_press(self, widget, event):
        if (self.handle_touch or self.park_tabs.press or self.mover.active or self.board.trash.active) and event.keyval == Gdk.KEY_Escape:
            self.cancel_move()
            return True
        if self.timers.settings:
            if event.keyval == Gdk.KEY_Escape:
                self.timers.settings.close()
                return True
            return False
        if self.tables.key(event):
            return True
        if event.keyval == Gdk.KEY_Escape:
            # Dismiss the top menu before changing editors, selection or fullscreen.
            popup = Gtk.grab_get_current()
            if isinstance(popup, Gtk.Popover):
                popup.popdown()
                return True
            for menu in self.tool_menus:
                if menu.get_active():
                    menu.set_active(False)
                    self.board.grab_focus()
                    return True
        action = self.shortcuts.lookup(event)
        if action == "snapshot" and (self.calculator.active or self.code_pin.get_visible()):
            # Bare printable keys still belong to the focused editor.
            editing = (self.calculator.active or self.code_editor.active or self.tables.item
                       or isinstance(self.get_focus(), (Gtk.Editable, Gtk.TextView)))
            if not editing or event.state & Gdk.ModifierType.CONTROL_MASK:
                self.pins.pin()
                return True
        if action in self.files.rows:
            # Never treat an ordinary typed letter as a file command.
            editor = self.calculator.active or self.code_editor.active or isinstance(
                self.get_focus(), (Gtk.Editable, Gtk.TextView))
            if not editor or event.state & Gdk.ModifierType.CONTROL_MASK:
                self.files.run(action)
                return True
        if self.tables.item:
            # Editing a cell owns Delete, typing and clipboard shortcuts.
            if action in ("undo", "redo") and event.state & Gdk.ModifierType.CONTROL_MASK:
                self.apply_history(action == "redo")
                return True
            return False
        if self.calculator.active:
            if event.keyval == Gdk.KEY_Escape:
                self.calculator.finish(select=True)
                return True
            if self.calculator.active.browser and event.state & Gdk.ModifierType.CONTROL_MASK:
                if event.keyval == Gdk.KEY_l:
                    self.calculator.focus_address()
                    return True
                if event.keyval == Gdk.KEY_r:
                    self.calculator.webbar.reload()
                    return True
            # The live page owns typing, arrows, clipboard and undo while editing.
            return False
        if self.code_editor.active:
            if self.code_editor.completion.handle_key(event):
                return True
            if event.keyval == Gdk.KEY_Escape and self.code_editor.completion.visible:
                self.code_editor.completion.popup.hide()
                return True
            if event.keyval == Gdk.KEY_Escape or (
                    event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and
                    event.state & Gdk.ModifierType.CONTROL_MASK):
                self.code_editor.finish()
                self.board.grab_focus()
                return True
            return False
        if event.keyval == Gdk.KEY_Escape and self.board.code_origin:
            self.board._cancel_ink()
            return True
        key = Gdk.keyval_name(event.keyval) or ""
        field = isinstance(self.get_focus(), (Gtk.Editable, Gtk.TextView))
        # Printable custom bindings must remain text inside native editors.
        typing = field and not (Gdk.KEY_F1 <= event.keyval <= Gdk.KEY_F35) and not (
            event.state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.MOD1_MASK | Gdk.ModifierType.SUPER_MASK))
        if action == "help" and not typing:
            self.show_shortcuts()
            return True
        if action == "new_page" and not typing:
            self.add_blank_page()
            return True
        if key == "Escape" and self.board.line_draft:
            self.board._cancel_ink()
            return True
        if key == "Escape" and (self.board.place_at or self.board.placement_press is not None):
            self.board.cancel_placement()
            return True
        if self.board.crop and key in ("Escape", "Return", "KP_Enter"):
            self.board.finish_crop(apply=key != "Escape")
            self.board.grab_focus()
            return True
        if key in ("Delete", "KP_Delete") or action == "clear":
            code = event.hardware_keycode
            repeated = code in self._held_deletes
            # Consume repeats after a page action, even if focus or modifiers change.
            if self._held_deletes.setdefault(code, False):
                return True
            modifiers = event.state & Gtk.accelerator_get_default_mod_mask()
            clear_page = action == "clear"
            if clear_page or (not self.timers.selected and self.page_sidebar.contains_pointer()):
                if (not self.pages or self.importing or self.pending_page is not None
                        or self.target != self.index or self.board.editing_text
                        or isinstance(self.get_focus(), (Gtk.Editable, Gtk.TextView))
                        or self.chooser or self.color_dialog or self.text_controls.color_dialog
                        or Gtk.grab_get_current() or (modifiers and not clear_page)
                        or any(button.get_active() for button in self.tool_menus)):
                    return False
                if not repeated:
                    self._held_deletes[code] = True
                    if clear_page:
                        if self.clear_button.get_sensitive():
                            self.clear_ink()
                    else:
                        self.remove_preview_page(self.pages[self.index])
                return True
        ctrl = bool(event.state & Gdk.ModifierType.CONTROL_MASK)
        editing_zoom = self.get_focus() == self.zoom_label
        if self.text_overlay.owns_focus() and isinstance(self.get_focus(), Gtk.SpinButton):
            spin = self.get_focus()
            if key in ("Escape", "Return", "KP_Enter"):
                spin.update()
                if self.board.editing_text and (key == "Escape" or ctrl):
                    self.text_overlay.finish()
                elif self.board.editing_text:
                    self.text_controls.view.grab_focus()
                else:
                    self.board.grab_focus()
                return True
            return False
        if self.board.editing_text:
            if not typing and action in ("undo", "redo"):
                self.text_overlay.finish()
                if action == "redo":
                    self.redo()
                else:
                    self.undo()
                return True
            if action == "fullscreen" and not typing:
                self.toggle_fullscreen()
                return True
            if key == "Escape":
                self.text_overlay.finish()
                return True
            return False
        plain_board_key = (not editing_zoom and not self.importing
                           and not event.state & Gtk.accelerator_get_default_mod_mask()
                           and not (self.chooser or self.color_dialog or Gtk.grab_get_current())
                           and not self.add_page_button.get_active())
        if (self.tool == "pointer" and plain_board_key and self.timers.selected and not field
                and not isinstance(self.get_focus(), Gtk.Range) and not self.board.crop
                and not self.timers.moving and not self.board._selection.drag):
            if key in ("Delete", "KP_Delete"):
                self._held_deletes[event.hardware_keycode] = True
                for card in tuple(self.timers.selected):
                    self.timers.remove(card)
                self.board.delete_selection()
                return True
            if key == "Escape":
                self.board.clear_selection()
                return True
            if event.keyval in ARROW_STEPS:
                step = ARROW_STEPS[event.keyval]
                self.timers.nudge(*step)
                self.board.nudge_selection(*step)
                return True
        if (plain_board_key and self.board.selected_objects and not field
                and not isinstance(self.get_focus(), Gtk.Range) and not self.board.crop):
            if self.tables.navigate(event.keyval):
                return True
            if event.keyval in ARROW_STEPS:
                self.board.nudge_selection(*ARROW_STEPS[event.keyval])
                return True
        if self.tool == "pointer" and plain_board_key:
            if key in ("Delete", "KP_Delete") and self.board.delete_selection():
                return True
            if key == "Escape" and self.board.table_range is not None:
                self.board.set_table_range(None)
                return True
            if key == "Escape" and self.board.clear_selection():
                return True
        selected = self.board.selected_text
        if selected and not field:
            if key == "Escape":
                self.board.select_text(None)
                self.board.grab_focus()
                return True
            if key in ("Delete", "BackSpace") and not ctrl:
                self.board.commit_text_item(selected, None)
                return True
            if action in ("bold", "italic", "underline"):
                self.text_controls.toggle_style(action)
                return True
        if not typing and (ctrl or not field) and action in ("zoom_in", "zoom_out", "fit"):
            if editing_zoom:
                self.zoom_label.set_text(self.zoom_text())
                self.board.grab_focus()
            if action == "fit":
                self.board.fit()
            else:
                self.board.zoom_step(1 if action == "zoom_in" else -1)
            return True
        if editing_zoom:
            if key == "Escape":
                self.zoom_label.set_text(self.zoom_text())
                self.board.grab_focus()
                return True
            if key in ("Return", "KP_Enter"):
                self.apply_typed_zoom(self.zoom_label)
                return True
            if key in ("Tab", "ISO_Left_Tab") and not self.commit_zoom():
                self.zoom_label.set_text(self.zoom_text())
            return False
        if (self.page_sidebar.opened and key in ("Up", "Down", "KP_Up", "KP_Down")
                and not event.state & Gtk.accelerator_get_default_mod_mask()
                and not any(button.get_active() for button in self.tool_menus)):
            self.page_sidebar.navigate_offset(-1 if key in ("Up", "KP_Up") else 1)
            return True
        if self.pen_button.get_active() or self.eraser_button.get_active():
            focus = self.get_focus()
            if isinstance(focus, Gtk.Editable):
                return False
            if (focus and (focus == self.eraser_mode or focus.is_ancestor(self.eraser_mode))
                    and key in ("Left", "Right", "Up", "Down", "Page_Up", "Page_Down", "Home", "End")):
                return False
            if isinstance(focus, Gtk.Range):
                movement = {
                    "Left": Gtk.ScrollType.STEP_BACKWARD, "Down": Gtk.ScrollType.STEP_BACKWARD,
                    "Right": Gtk.ScrollType.STEP_FORWARD, "Up": Gtk.ScrollType.STEP_FORWARD,
                    "Page_Down": Gtk.ScrollType.PAGE_BACKWARD, "Page_Up": Gtk.ScrollType.PAGE_FORWARD,
                    "Home": Gtk.ScrollType.START, "End": Gtk.ScrollType.END,
                }.get(key)
                if movement is not None:
                    focus.emit("move-slider", movement)
                    return True
        if field:
            return False
        if action in ("larger", "smaller"):
            step = 1 if action == "larger" else -1
            if self.tool in ("pen", "eraser"):
                self.scroll_tool_size(step)
            elif key in ("plus", "minus", "underscore", "equal"):
                self.board.zoom_step(step)
            else:
                return False
        elif action and action.startswith("color") and self.pages:
            self.select_tool("pen")
            self.select_slot(int(action[-1]) - 1)
            self.board.grab_focus()
        elif action == "edit_color" and self.pages:
            self.edit_slot(self.prefs.color_slot)
        elif action in ("paste", "paste_in_place"):
            self.insertion.paste(in_place=action == "paste_in_place")
        elif action == "copy" and self.tool == "pointer":
            return self.insertion.copy_selection()
        elif action == "undo":
            self.undo()
        elif action == "redo":
            self.redo()
        elif action in ("import", "import_here"):
            self.choose_files(insert=action == "import_here")
        elif action in ("timer", "stopwatch"):
            self.open_timer().set_mode(action == "stopwatch")
        elif action == "table" and self.insert_table_button.get_sensitive():
            self.insert_table_button.set_active(True)
        elif action in SHAPES and self.shape_button.get_sensitive():
            self.close_tool_menus()
            self.choose_shape(self.shape_choices[action], action)
        elif action == "group":
            return self.board.group_selection()
        elif action == "ungroup":
            return self.board.ungroup_selection()
        elif action in ("flip_horizontal", "flip_vertical"):
            return self.board.flip_selection(action == "flip_horizontal")
        elif action == "double_arrow" and self.pages:
            self.close_tool_menus()
            self.set_line_style("both")
            self.select_tool("line")
            self.board.grab_focus()
        elif action == "theme":
            self.toggle_theme()
        elif action == "previews" and self.pages:
            self.page_sidebar.toggle()
        elif action in ("calculator", "browser") and self.pages:
            self.calculator.insert(browser=action == "browser")
        elif action == "duplicate_page" and self.pages:
            self.duplicate_preview_page(self.pages[self.index])
        elif action == "bars" and self.presenting:
            self.toggle_controls()
        elif key == "Escape" and self.presenting:
            self.unfullscreen()
        elif action == "fullscreen":
            self.toggle_fullscreen()
        elif action in ("next", "previous"):
            self.move_page(1 if action == "next" else -1)
        elif action in ("line", "arrow") and self.pages:
            if action == "arrow" and self.tool == "pen":
                if self.arrow_key is None:
                    self.arrow_key = event.hardware_keycode
                    self.board.quick_arrow = self.prefs.arrow_style
                    self.board.quick_arrow_used = False
            else:
                self.set_line_style("plain" if action == "line" else self.prefs.arrow_style)
                self.select_tool("line")
            self.board.grab_focus()
        elif action in ("pen", "eraser", "text", "pointer", "shape", "pan", "code") and self.pages:
            self.pen_button.set_active(False)
            self.eraser_button.set_active(False)
            self.select_tool(action)
            self.board.grab_focus()
        else:
            return False
        return True

    def cleanup(self, *_):
        self.closed = True
        self.timers.clear()
        self.pins.cancel()
        self.files.cleanup()
        if self.chooser_idle:
            GLib.source_remove(self.chooser_idle)
        self.calculator.close()
        self.thumbnails.close()
        self.fullscreen_bars.cancel_timers()
        if self.pref_save_timer:
            GLib.source_remove(self.pref_save_timer)
            self.save_preferences()
        self.cancel_navigation()
        if self.notice_timer:
            GLib.source_remove(self.notice_timer)
        self.executor.shutdown(wait=False, cancel_futures=True)


class LessonApp(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.window = None
        self.initial_paths = []

    def do_activate(self):
        if not self.window:
            # The patched JetBrains family is the installed variant on Omarchy.
            Gtk.Settings.get_default().set_property(
                "gtk-font-name", "JetBrains Mono,JetBrainsMono Nerd Font,monospace 9"
            )
            css = Gtk.CssProvider()
            css.load_from_data(CSS + TIMER_CSS)
            Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            self.window = LessonWindow(self)
            # Opening and pruning share a single worker. Give the requested
            # document priority and keep its recovery copy for this launch.
            if _startup:
                splash.dismiss_on_draw(self.window, _startup)
            self.window.import_files(self.initial_paths)
            opening = self.initial_paths[0] if len(self.initial_paths) == 1 else None
            self.window.executor.submit(prune_recovery, self.window.files.directory, opening)
        self.window.present()


if __name__ == "__main__":
    GLib.set_application_name("Lessonboard")
    if sys.platform == "linux":
        # Match Wayland's app ID and X11's window class to the desktop file.
        GLib.set_prgname(APP_ID)
        Gdk.set_program_class("Lessonboard")
        try:
            refresh_registered_icon()
        except (OSError, UnicodeError) as error:
            print(f"Unable to refresh Lessonboard icon: {error}", file=sys.stderr)
    app = LessonApp()
    app.initial_paths = sys.argv[1:]
    from diagnostics import Reports
    from updates import VERSION
    with Reports(Path(GLib.get_user_state_dir()) / "lessonboard", VERSION) as app.reports:
        GLib.timeout_add_seconds(1, app.reports.beat)
        raise SystemExit(app.run(sys.argv[:1]))
