"""Pin one independent comparison image without leaving the live lesson."""
from gi.repository import Gtk

from pageitems import CodeItem, ImageItem, PageAddition, WebItem
from pincapture import capture_pin, still_from_frame
from pinplacement import fallback, placement
from selection import stroke_box


def _layout(board, item, source, controls=None):
    geometry = board._geometry()
    x, y, w, h = geometry
    vw, vh = board._size()
    left, top = max(0, x), max(0, y)
    bounds = left, top, min(vw, x+w)-left, min(vh, y+h)-top
    obstacles = [obj.rect(geometry) for obj in board.visible_items() if obj is not item]
    for stroke in board._visible_operations():
        if not stroke.eraser:
            a, b, c, d = stroke_box(stroke, geometry)
            if c > a and d > b:
                obstacles.append((a, b, c-a, d-b))
    avoid = obstacles
    if controls and controls.get_mapped():
        box = controls.get_allocation()
        avoid = obstacles + [(box.x, box.y, box.width, box.height)]
    target = placement(source, bounds, avoid)
    if target:
        return target
    # A zoomed block may be wider or taller than the viewport. Keep the
    # copy on the lesson page, even when some of it has to be off screen.
    if source[2] > bounds[2] or source[3] > bounds[3]:
        bounds = geometry
    return fallback(source, bounds, avoid)


def _position(rect, geometry):
    return (rect[0]-geometry[0])/geometry[2], (rect[1]-geometry[1])/geometry[3]


class SnapshotPins:
    def __init__(self, window):
        self.window = window
        self.board = window.board
        self.cancel_capture = None

    def cancel(self):
        if self.cancel_capture:
            self.cancel_capture()
            self.cancel_capture = None

    def button(self):
        button = Gtk.Button.new_from_icon_name("camera-photo-symbolic", Gtk.IconSize.BUTTON)
        button.set_focus_on_click(False)
        button.set_tooltip_text("Pin a snapshot beside this block")
        button.get_accessible().set_name("Pin snapshot")
        button.get_style_context().add_class("pin")
        button.connect("clicked", self.pin)
        return button

    def pin(self, *_):
        w, board, editor = self.window, self.board, self.window.calculator
        if self.cancel_capture or editor.start or w.closed or w.pending_page or w.importing:
            return
        if w.code_editor.active:
            from pincode import live_code_frame
            code = w.code_editor
            frame = live_code_frame(code)
            if frame is None:
                w.message("Couldn’t capture this block. Try again.")
                return
            self._place(code.checkpoint(), frame)
            return
        item = editor.item or board.selected_image or w.selected_code()
        if not isinstance(item, (WebItem, CodeItem)) or item not in board.visible_items():
            return
        if isinstance(item, CodeItem):
            from pincode import code_frame
            self._place(item, code_frame(board, item))
            return
        tab = editor.tabs.get(item.key)
        if not tab or tab.failed or not tab.ready:
            w.message("Open the block and let it finish loading before pinning.")
            return
        if tab is not editor.active and tab not in editor.playback:
            if tab.capturing or not tab.has_frame:
                w.message("Waiting for the image. Try pinning again in a moment.")
                return
            self._place(item, still_from_frame(item.surface, item))
            return

        # Discard a late reply after navigation, a resize or a tab switch.
        state = tab.generation, tab.uri, tab.viewport, editor.active

        def received(surface):
            self.cancel_capture = None
            if (not w.closed and not tab.disposed and not tab.failed and tab.ready
                    and state == (tab.generation, tab.uri, tab.viewport, editor.active)
                    and w.is_current_page(tab.page()) and not editor.start
                    and (editor.item is item or board.selected_image is item)):
                self._place(item, surface)

        self.cancel_capture = lambda: None
        cancel = capture_pin(tab, item, received)
        if self.cancel_capture:
            self.cancel_capture = cancel

    def _place(self, item, surface):
        w, board, editor = self.window, self.board, self.window.calculator
        if surface is None:
            w.message("Couldn’t capture this block. Try again.")
            return
        code = w.code_editor
        editing = code.active and code.original is item
        live = editor.item is item
        controls = editor.controls if live else w.selection_strip
        geometry = board._geometry()
        source = code.rect if editing else item.rect(geometry)
        target = _layout(board, item, source, controls)
        width, height = target[2:]
        pin = ImageItem(surface, _position(target, geometry), width/geometry[2],
                        stretch_y=height*surface.get_width()/(width*surface.get_height()))
        # Native editor widgets would obscure a staggered image. Return to
        # pointer mode in that case so the new top layer is easy to move.
        staggered = (abs(source[0]-target[0]) < width and abs(source[1]-target[1]) < height)
        if staggered:
            if live:
                editor.finish()
            if editing:
                code.finish(focus=True)
            board.insert_items((pin,))
        else:
            board._commit_pointer(PageAddition((pin,), ()), () if live else (item,))
