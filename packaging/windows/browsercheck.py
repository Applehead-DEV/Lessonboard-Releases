"""Run against the packaged browser with a local page and the real GTK loop."""
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
import base64
import math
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
        # Use a local VP9 file for the decode test. It contains a luminance
        # counter at (65%,35%) that changes on every frame of a 30 fps clip.
        clip = Path(__file__).with_name('motion.webm')
        data = base64.b64encode(clip.read_bytes()) if clip.is_file() else b''
        self.wfile.write(b'''<!doctype html><body style="margin:0;background:#112233">
        <style>canvas{display:none}video{position:fixed;inset:0;width:100%%;height:100%%;object-fit:fill}</style>
        <canvas id="c" width="1280" height="720"></canvas><video muted autoplay playsinline></video>
        <script>
        const movie="%s", player=document.querySelector("video");
        if (movie) {
            player.loop=true;
            player.src="data:video/webm;base64,"+movie;
        } else {
        // Pan a detailed texture to exercise PNG compression without generating
        // new noise in JavaScript on every frame.
        const ctx=c.getContext('2d'), texture=document.createElement('canvas');
        texture.width=2*c.width;
        texture.height=c.height;
        const source=texture.getContext('2d'), pixels=source.createImageData(c.width,c.height);
        let seed=1;
        for (let i=0;i<pixels.data.length;i+=4) {
            seed=(Math.imul(seed,1664525)+1013904223)>>>0;
            pixels.data[i]=seed>>>24;
            pixels.data[i+1]=(seed>>>16)&255;
            pixels.data[i+2]=(seed>>>8)&255;
            pixels.data[i+3]=255;
        }
        source.putImageData(pixels,0,0);
        source.putImageData(pixels,c.width,0);
        const stream=c.captureStream(30), track=stream.getVideoTracks()[0];
        document.querySelector('video').srcObject=stream;
        let last=-1;
        function render(now) {
            requestAnimationFrame(render);
            const frame=Math.floor(now*30/1000);
            if (frame===last) return;
            last=frame;
            ctx.drawImage(texture,-((frame*7)%%c.width),0);
            // Large solid swatches survive scaling and video color conversion.
            ctx.fillStyle='rgb('+(32+24*(frame&7))+','+(32+24*((frame>>3)&7))+','+
                          (32+24*((frame>>6)&7))+')';
            ctx.fillRect(768,216,128,72);
            ctx.fillRect(576,324,128,72);
            track.requestFrame();
        }
        requestAnimationFrame(render);
        }
        document.body.onclick=()=>{
            document.body.style.background='#33aa22';
            history.pushState(null,'','/external?q=lesson%%20one&page=2#clicked');
        };
        </script><script src="http://localhost:%d/probe.js"></script>''' % (data, self.server.server_port))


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
        # Zoom changes the viewport. Probe the same source pixels throughout.
        left, top, w, h = item.viewport(board._geometry())[0]
        return round((ox+left+w*u)*scale), round((oy+top+h*v)*scale)

    # The VP9 fixture itself contains pure magenta around the sample point.
    # Use a marker absent from that region in every frame (RGB = COLORREF here).
    ink_pixel = 0xab39ab
    marker = (0xab/255, 0x39/255, 0xab/255)

    def sample(motion, center):
        # Poll the desktop independently of the GTK event loop. A slow PNG
        # decode on the UI thread mustn't set the pace of the measurement.
        dc = user.GetDC(None)
        assert dc
        readings, marks = [], set()
        try:
            while True:
                color = gdi.GetPixel(dc, *motion)
                now = time.perf_counter_ns()
                assert color != 0xffffffff, "Desktop pixel unavailable"
                readings.append((now, color))
                if len(readings) % 8 == 1:
                    mark = gdi.GetPixel(dc, *center)
                    assert mark != 0xffffffff, "Ink pixel unavailable"
                    marks.add(mark)
                if now - readings[0][0] >= 4_000_000_000:
                    return readings, marks
                time.sleep(.006)
        finally:
            user.ReleaseDC(None, dc)

    def measure(label, *, passive=False, ink=False, drawing=False):
        pause(.6)
        captures, uploads = tab.web.captures, tab.web.uploads
        with ThreadPoolExecutor(max_workers=1) as worker:
            future = worker.submit(sample, point(.65, .35), point(.5, .5))
            if drawing:
                assert user.SetCursorPos(*point(.24,.76))
                pause(.035)
                user.mouse_event(2, 0, 0, 0, 0)
                try:
                    start = time.monotonic()
                    while not future.done():
                        elapsed = time.monotonic()-start
                        assert elapsed < 10
                        assert user.SetCursorPos(*point(.24 + elapsed*.13, .76 + .055*math.sin(elapsed*12)))
                        pause(.016)
                finally:
                    user.mouse_event(4, 0, 0, 0, 0)
                pause(.2)
                assert isinstance(board._strokes[-1], Stroke) and len(board._strokes[-1].points)>8
                print("Drawing samples", len(board._strokes[-1].points))
            else:
                wait(future.done)
            readings, marks = future.result()
        start, end = readings[0][0], readings[-1][0]
        seconds = (end-start)/1e9
        paired = list(zip(readings, readings[1:]))
        changes = [t for (_, a), (t, b) in paired if a != b]
        # Count leading and trailing freezes too, including a fully frozen run.
        gaps = [b-a for a, b in zip([start]+changes, changes+[end])]
        poll_gap = max(b-a for (a, _), (b, _) in paired)
        print(f"{path} | {label} | {len(changes)/seconds:.1f} visible changes/s "
              f"({len(changes)} in {seconds:.2f}s), "
              f"{sum(g >= 100_000_000 for g in gaps)} stalls >=100ms, "
              f"longest hold {max(gaps)/1e6:.0f}ms, "
              f"polling {(len(readings)-1)/seconds:.1f} Hz "
              f"(max gap {poll_gap/1e6:.0f}ms), ink {ink_pixel in marks}, "
              f"captures {tab.web.captures-captures}, uploads {tab.web.uploads-uploads}")
        assert len({color for _, color in readings}) >= 3, label
        assert not tab.web.muted and tab.playing, label
        assert editor.active is (None if passive else tab), label
        assert (tab in editor.playback) == passive, label
        if passive:
            assert tab.web.direct == (not force_png), label
            assert bool(tab.web.tick) == force_png, label
            if not force_png:
                assert tab.web.captures == captures, label
        if ink:
            assert marks == {ink_pixel}, (label, marks)
        else:
            assert ink_pixel not in marks, label
        return len(changes) / seconds

    def click(px, py, count=1):
        assert user.SetCursorPos(px, py)
        pause(.08)
        for _ in range(count):
            user.mouse_event(2, 0, 0, 0, 0)
            user.mouse_event(4, 0, 0, 0, 0)
            pause(.06)

    print("Browser", x, y, width, height, "board origin", ox, oy, "scale", scale)
    left, top, pw, ph = board._geometry()

    def pos(u):
        return (x+width*u-left)/pw, (y+height*.5-top)/ph

    print("Local VP9" if Path(__file__).with_name('motion.webm').is_file() else "Canvas stream")
    for force_png, path in ((True, "PNG"), (False, "DirectComposition")):
        tab.web.force_png = force_png
        active_rate = measure("interactive")
        # Let Windows deliver the real gestures before checking the result.
        click(round((ox+6)*scale), round((oy+6)*scale))
        wait(lambda: editor.active is None and tab in editor.playback, seconds=3)
        passive_rate = measure("clicked outside", passive=True)
        window.select_tool("pen")
        board.insert_items([], [Stroke(marker, .015, [pos(.16), pos(.84)])])
        measure("under ink", passive=True, ink=True)
        drawing_rate = measure("drawing", passive=True, ink=True, drawing=True)
        window.undo()
        board.set_zoom(1.25)
        measure("zoomed under ink", passive=True, ink=True)
        board.set_zoom(1)
        window.undo()
        window.select_tool("pointer")
        measure("after undo", passive=True)
        click(*point(.45, .4), count=2)
        wait(lambda: editor.active is tab and tab not in editor.playback, seconds=3)
        measure("reopened")
        if not force_png:
            assert min(passive_rate, drawing_rate) >= active_rate * .75, "Playback slowed after deselection"
    window.pen_button.clicked()
    measure("back to drawing", passive=True)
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
