"""Small click-through Wayland indicator. GTK runs outside the MCP process."""
from __future__ import annotations

import atexit
from functools import cache
import json
import os
import subprocess
import sys
import threading
import time
from math import hypot, pi

_worker = None
_WIDTH, _HEIGHT = 352, 120


def available() -> bool:
    """Check dependencies without opening a display in the server."""
    if not os.environ.get("WAYLAND_DISPLAY") or os.environ.get("SCREEN_MCP_OVERLAY") == "0":
        return False
    return _dependencies()


@cache
def _dependencies():
    try:
        import gi
        gi.require_foreign("cairo")
        repo = gi.Repository.get_default()
        return ("3.0" in repo.enumerate_versions("Gtk")
                and "0.1" in repo.enumerate_versions("GtkLayerShell"))
    except (ImportError, ValueError):
        return False


def close() -> None:
    global _worker
    child, _worker = _worker, None
    if child is not None:
        child.stdin.close()
        try:
            child.wait(timeout=0.3)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


atexit.register(close)


def show(x: int | None, y: int | None, label: str, duration_ms: int = 650, *,
         origin: tuple[int, int] = (0, 0), output: str | None = None, route=None) -> bool:
    """Queue a short indicator without waiting for GTK. Only pass public labels."""
    global _worker
    if (x is None) != (y is None) or not available():
        return False
    text = " ".join(label[:100].replace("\x00", "").split())
    fields = [x, y, text, max(100, min(10000, duration_ms)), origin, output]
    if route is not None:
        fields.append(route)
    packet = json.dumps(fields)
    data = (packet + "\n").encode("ascii")
    if len(data) > 4096:  # Keep writes atomic on Linux.
        return False
    try:
        if _worker is None or _worker.poll() is not None:
            close()
            _worker = subprocess.Popen(
                [sys.executable, "-B", __file__], stdin=subprocess.PIPE, bufsize=0,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env=dict(os.environ, GDK_BACKEND="wayland", NO_AT_BRIDGE="1"),
            )
            os.set_blocking(_worker.stdin.fileno(), False)
            threading.Thread(target=_worker.wait, daemon=True).start()
        return os.write(_worker.stdin.fileno(), data) == len(data)
    except OSError:
        return False


def _placement(x, y, width, height):
    if x is None:
        return max(0, (width - _WIDTH) // 2), 8, None
    left = max(0, min(width - _WIDTH, x - _WIDTH // 2))
    top = max(0, min(height - _HEIGHT, y - _HEIGHT // 2))
    return left, top, (x - left, y - top)


def _path_box(points, width, height):
    # Reserve the entire route at once. Resizing at each step makes Hyprland
    # animate the layer geometry and the halo can lag behind the pointer.
    xs, ys = zip(*points)
    left, top = max(0, min(xs)-36), max(0, min(ys)-36)
    right, bottom = min(width, max(xs)+36), min(height, max(ys)+36)
    return left, top, max(1, right-left), max(1, bottom-top)


def _trail(cr, points, age):
    """Draw earlier positions for a fraction of a second after arrival."""
    import cairo
    fade = max(0, min(1, (0.45-age)/0.28))
    if not fade or len(points) < 2:
        return
    x, y = points[-1]
    start_x, start_y = points[0]
    if hypot(x-start_x, y-start_y) < 18:
        return
    cr.save()
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.move_to(start_x, start_y)
    for p in points[1:]:
        cr.line_to(*p)
    cr.set_line_width(7)
    cr.set_source_rgba(0.01, 0.05, 0.12, .53 * fade)
    cr.stroke_preserve()
    color = cairo.LinearGradient(start_x, start_y, x, y)
    color.add_color_stop_rgba(0, .08, .52, .97, .12 * fade)
    color.add_color_stop_rgba(.7, .1, .86, 1, .82 * fade)
    color.add_color_stop_rgba(1, .55, 1, 1, fade)
    cr.set_source(color)
    cr.set_line_width(3.5)
    cr.stroke()
    # Keep the actual target visible through the ring.
    cr.set_operator(cairo.OPERATOR_CLEAR)
    cr.arc(x, y, 15, 0, 2*pi)
    cr.fill()
    cr.restore()


def _paint(cr, point, text, trail=(), age=1.0):
    import cairo
    from gi.repository import Pango, PangoCairo

    cr.set_operator(cairo.OPERATOR_CLEAR)
    cr.paint()
    cr.set_operator(cairo.OPERATOR_OVER)
    if point is not None:
        x, y = point
        _trail(cr, trail, age)
        if age < .25 and not text:
            cr.arc(x, y, 19 + 60*age, 0, 2*pi)
            cr.set_source_rgba(.20, .92, 1, .85*(1-age/.25))
            cr.set_line_width(3)
            cr.stroke()
        cr.arc(x, y, 17, 0, 2 * pi)
        cr.set_source_rgba(0.02, 0.07, 0.14, 0.8)
        cr.set_line_width(5)
        cr.stroke_preserve()
        cr.set_source_rgb(0.22, 0.91, 1)
        cr.set_line_width(2.5)
        cr.stroke()
    if not text:
        return
    layout = PangoCairo.create_layout(cr)
    layout.set_font_description(Pango.FontDescription("Sans Semi-Bold 13px"))
    layout.set_ellipsize(Pango.EllipsizeMode.END)
    layout.set_width((_WIDTH - 52) * Pango.SCALE)
    layout.set_text(text, -1)
    w, h = layout.get_pixel_size()
    center = _WIDTH // 2 if point is None else x
    left = max(2, min(_WIDTH - w - 44, center - (w + 42) // 2))
    mid = 24 if point is None else y + (41 if y < _HEIGHT // 2 else -41)
    cr.arc(left + 15, mid, 15, pi / 2, 3 * pi / 2)
    cr.arc(left + w + 27, mid, 15, -pi / 2, pi / 2)
    cr.close_path()
    cr.set_source_rgba(0.035, 0.075, 0.14, 0.95)
    cr.fill_preserve()
    cr.set_source_rgba(0.40, 0.89, 1, 0.75)
    cr.set_line_width(1)
    cr.stroke()
    cr.arc(left + 15, mid, 4, 0, 2 * pi)
    cr.set_source_rgb(0.22, 0.91, 1)
    cr.fill()
    cr.move_to(left + 26, mid - h // 2)
    cr.set_source_rgb(1, 1, 1)
    PangoCairo.show_layout(cr, layout)


def _main():
    import gi
    gi.require_versions({"Gtk": "3.0", "Gdk": "3.0", "GtkLayerShell": "0.1",
                         "Pango": "1.0", "PangoCairo": "1.0"})
    import cairo
    from gi.repository import Gdk, GLib, Gtk, GtkLayerShell as Layer

    if not Gtk.init_check()[0] or not Layer.is_supported():
        return
    display = Gdk.Display.get_default()
    win = Gtk.Window()
    win.set_decorated(False)
    win.set_accept_focus(False)
    win.set_app_paintable(True)
    win.set_visual(win.get_screen().get_rgba_visual())
    win.set_default_size(_WIDTH, _HEIGHT)

    def ignore_input(widget, *_):
        # A layer-shell toplevel needs an empty Wayland input region. The
        # GDK pass-through flag alone only handles hit testing inside GTK.
        widget.input_shape_combine_region(cairo.Region())
        widget.get_window().input_shape_combine_region(cairo.Region(), 0, 0)

    win.connect("realize", ignore_input)
    win.connect("map", ignore_input)
    Layer.init_for_window(win)
    Layer.set_namespace(win, "screen-mcp")
    Layer.set_layer(win, Layer.Layer.OVERLAY)
    Layer.set_keyboard_mode(win, Layer.KeyboardMode.NONE)
    Layer.set_exclusive_zone(win, -1)
    for edge in (Layer.Edge.TOP, Layer.Edge.LEFT):
        Layer.set_anchor(win, edge, True)

    point, label = None, ""
    history = []
    route = None
    trail = []
    arrived = 0
    animation = None
    win.connect("draw", lambda w, cr: _paint(cr, point, label, trail, time.monotonic()-arrived))

    def animate():
        nonlocal animation
        win.queue_draw()
        if not win.get_visible() or time.monotonic() - arrived >= .46:
            animation = None
            return False
        return True
    pending = b""
    timer = GLib.timeout_add_seconds(30, Gtk.main_quit)

    def hide():
        nonlocal timer
        history.clear()
        win.hide()
        timer = GLib.timeout_add_seconds(30, Gtk.main_quit)
        return False

    def receive(fd, flags):
        nonlocal pending, timer, point, label, trail, arrived, animation, route
        chunk = os.read(fd, 8192)
        if not chunk:
            Gtk.main_quit()
            return False
        *lines, pending = (pending + chunk).split(b"\n")
        if not lines:
            return True
        # Keep actual positions, even if several arrived during one display frame.
        packets = [json.loads(line) for line in lines]
        x, y, label, ms, origin, output = packets[-1][:6]
        monitors = [display.get_monitor(i) for i in range(display.get_n_monitors())]
        monitor = next((m for m in monitors if output and m.get_model() == output), None)
        if monitor is None:
            monitor = display.get_monitor_at_point(*(origin if output or x is None else (x, y)))
        if monitor is None:
            return True
        if Layer.get_monitor(win) != monitor:
            history.clear()
            Layer.set_monitor(win, monitor)
        now = time.monotonic()
        if now-arrived > .35:
            history.clear()
        arrived = now
        rect = monitor.get_geometry()
        ox, oy = origin if output else (rect.x, rect.y)
        for packet in packets:
            px, py, title, _, _, name = packet[:6]
            path = packet[6] if len(packet) == 7 else None
            if route != path:
                history.clear()
                route = path
            if title or px is None or name != output:
                history.clear()
                continue
            local = (px-ox, py-oy)
            if not history or history[-1] != local:
                history.append(local)
        del history[:-30]
        if x is not None:
            x, y = x-ox, y-oy
        left, top, point = _placement(x, y, rect.width, rect.height)
        width, height = _WIDTH, _HEIGHT
        if route or len(history) > 1:
            extent = [(a-ox, b-oy) for a,b in route] if route else history
            left, top, width, height = _path_box(extent, rect.width, rect.height)
            point = (x-left, y-top)
        trail = [(px-left, py-top) for px, py in history]
        if point and not label and animation is None:
            animation = GLib.timeout_add(25, animate)
        win.set_size_request(max(1, width), max(1, height))
        win.resize(max(1, width), max(1, height))
        Layer.set_margin(win, Layer.Edge.LEFT, left)
        Layer.set_margin(win, Layer.Edge.TOP, top)
        win.show_all()
        win.queue_draw()
        GLib.source_remove(timer)
        timer = GLib.timeout_add(ms, hide)
        return True

    GLib.io_add_watch(0, GLib.PRIORITY_DEFAULT, GLib.IO_IN | GLib.IO_HUP, receive)
    Gtk.main()


if __name__ == "__main__":
    _main()
