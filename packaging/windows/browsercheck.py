"""Run against the packaged browser with a local page and the real GTK loop."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
import sys
import time

root = Path(sys.argv[1])
sys.path.insert(0, str(root / 'runtime/app'))
import start
start.configure()
from lessonboard import LessonWindow, Gtk, Gdk
import calculator


class LocalLesson(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith('/external'):
            self.server.external = self.path
            self.send_response(200)
            self.send_header('Content-Type', 'text/plain')
            self.end_headers()
            self.wfile.write(b'Lessonboard external browser test')
            return
        if self.path == '/probe.js':
            self.server.probes += 1
            self.send_response(200)
            self.send_header('Content-Type', 'application/javascript')
            self.end_headers()
            return
        self.send_response(200)
        self.send_header('Content-Type', 'text/html')
        self.end_headers()
        self.wfile.write(b'''<!doctype html><body style="margin:0;background:#112233">
        <style>canvas{display:none}video{position:fixed;inset:0;width:100%%;height:100%%;object-fit:fill}</style>
        <canvas id="c" width="300" height="160"></canvas><video muted autoplay playsinline></video>
        <script>
        const ctx=c.getContext('2d');
        let i=0;
        setInterval(()=>{ctx.fillStyle='hsl('+(i+=15)+' 85%% 50%%)';ctx.fillRect(0,0,300,160)},60);
        document.querySelector('video').srcObject=c.captureStream(12);
        document.body.onclick=()=>{
            document.body.style.background='#33aa22';
            history.pushState(null,'','/external?q=lesson%%20one&page=2#clicked');
        };
        </script><script src="http://localhost:%d/probe.js"></script>''' % self.server.server_port)


def wait(condition, seconds=20):
    start = time.monotonic()
    while not condition():
        if time.monotonic() - start > seconds:
            raise TimeoutError('WebView2 test timed out')
        Gtk.main_iteration_do(False)
        time.sleep(.002)


def pause(seconds):
    until = time.monotonic()+seconds
    wait(lambda: time.monotonic() >= until)


def check_playback(window, tab):
    """Test the displayed video. A changing capture buffer alone can hide a frozen window."""
    import ctypes
    from ctypes import wintypes
    from canvas import Stroke
    user, gdi = ctypes.windll.user32, ctypes.windll.gdi32
    user.GetDC.restype = wintypes.HDC
    user.ReleaseDC.argtypes = (wintypes.HWND, wintypes.HDC)
    gdi.GetPixel.argtypes = (wintypes.HDC, ctypes.c_int, ctypes.c_int)
    gdi.GetPixel.restype = wintypes.COLORREF
    window.present()
    window.set_keep_above(True)
    pause(.4)
    board, editor = window.board, window.calculator
    item = editor.item
    x, y, width, height = item.viewport(board._geometry())[0]
    _, ox, oy = board.get_window().get_origin()
    scale = board.get_scale_factor()

    def point(u, v):
        return round((ox+x+width*u)*scale), round((oy+y+height*v)*scale)

    def sample(u, v):
        dc = user.GetDC(None)
        try:
            return gdi.GetPixel(dc, *point(u, v))
        finally:
            user.ReleaseDC(None, dc)

    def moving(label):
        pause(.35)
        colors = set()
        marks = []
        for _ in range(12):
            colors.add(sample(.65, .35))
            marks.append(sample(.5, .5))
            pause(.11)
        print(label, "visible video colors", len(colors), [hex(c) for c in sorted(colors)[:4]],
              "playing", tab.playing, "passive", tab in editor.playback)
        assert len(colors) >= 3, label
        assert not tab.web.muted and tab.playing
        return marks

    def click(px, py, count=1):
        assert user.SetCursorPos(px, py)
        pause(.08)
        for _ in range(count):
            user.mouse_event(2, 0, 0, 0, 0)
            user.mouse_event(4, 0, 0, 0, 0)
            pause(.06)

    print("Browser", x, y, width, height, "board origin", ox, oy, "scale", scale)
    moving("Interactive")
    # Windows queues mouse input. Pump GTK until each gesture takes effect
    # without sending another click or changing the editor state ourselves.
    assert editor.active is tab
    click(round((ox+6)*scale), round((oy+6)*scale))
    wait(lambda: editor.active is None and tab in editor.playback, seconds=3)
    moving("Clicked outside")
    window.select_tool("pen")
    left, top, pw, ph = board._geometry()

    def pos(u):
        return (x+width*u-left)/pw, (y+height*.5-top)/ph

    board.insert_items([], [Stroke((1, 0, 1), .015, [pos(.16), pos(.84)])])
    assert set(moving("Under ink")) == {0xff00ff}
    assert tab.web.tick
    board.set_zoom(1.25)
    assert set(moving("Zoomed under ink")) == {0xff00ff}
    board.set_zoom(1)
    window.undo()
    window.select_tool("pointer")
    pause(.2)
    assert editor.active is None and tab in editor.playback
    click(*point(.45, .4), count=2)
    wait(lambda: editor.active is tab and tab not in editor.playback, seconds=3)
    print("Reopened", editor.active is tab)
    moving("After double click")
    window.pen_button.clicked()
    assert 0xff00ff not in moving("Back to drawing")
    assert tab in editor.playback
    assert tab.web.tick
    window.set_keep_above(False)


server = ThreadingHTTPServer(('127.0.0.1', 0), LocalLesson)
server.probes = 0
server.external = None
Thread(target=server.serve_forever, daemon=True).start()
calculator.HOME = f'http://127.0.0.1:{server.server_port}/'
w = LessonWindow(None)
w.add_blank_page()
pause(.4)
assert w.calculator._ensure_engine()
engine = w.calculator.engine
assert engine.blocks('https://ads.ad.doubleclick.net/file.js')
assert not engine.blocks('https://example.org/?ad.doubleclick.net')
engine.hosts = engine.hosts | {'localhost'}
w.browser_button.clicked()
editor = w.calculator
tab = editor.active
assert tab, w.notice.get_text()
wait(lambda: tab.ready or tab.failed, 45)
assert tab.ready, tab.error_label.get_text()
wait(lambda: tab.web.progress() == 1 and tab.playing)
assert tab.filtering and not server.probes
editor.webbar.shield.set_active(False)
wait(lambda: server.probes == 1 and tab.web.progress() == 1 and tab.playing)
tab.playing = False
editor.webbar.shield.set_active(True)
wait(lambda: tab.filtering and tab.ready and tab.playing)
assert server.probes == 1
print('WebView2 blocked the test script on first navigation and respected both switch positions')
wait(lambda: tab.playing)
frames = []
tab.web.snapshot(frames.append)
wait(lambda: frames)
assert frames[0] and frames[0].get_width() > 100
print('Captured',frames[0].get_width(),frames[0].get_height())
for kind in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.BUTTON_RELEASE):
    event = Gdk.Event.new(kind)
    event.window = tab.view.get_window()
    event.button = 1
    event.x = event.y = 35.
    tab.view.event(event)
assert tab.interacted
wait(lambda: tab.uri.endswith('#clicked'))
print('Click changed the page')
# pushState changes the displayed URL without requesting it. Only the
# external browser should fetch this path, and fragments stay client-side.
assert server.external is None
editor.webbar.external.clicked()
wait(lambda: server.external is not None, 30)
assert server.external == '/external?q=lesson%20one&page=2', server.external
print('Windows default browser requested the current URL with its full query')
check_playback(w, tab)
w.add_blank_page()
pause(.5)
assert tab.web.muted
wait(lambda: not tab.web.tick)
print('Muted on page change')
w.calculator_button.clicked()
calc = editor.active
assert calc and not calc.browser and not calc.web.filtering
assert not calc.allows_navigation(calculator.HOME)
wait(lambda: calc.ready or calc.failed, 40)
if calc.ready:
    pause(2)
    graph = []
    calc.web.snapshot(graph.append)
    wait(lambda: graph)
    assert graph[0] and len(set(bytes(graph[0].get_data()))) > 8
    print('Loaded and captured', calc.uri)
else:
    print('::warning::Live Desmos could not be verified on the runner')
w.destroy()
server.shutdown()
