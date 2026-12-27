"""Local Hyprland I/O. No desktop history or screenshot files."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import socket
import subprocess
import time

from mcp_stdio import Image


def discover_session() -> None:
    """MCP hosts may filter desktop variables from their child environment."""
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
    os.environ.setdefault("XDG_RUNTIME_DIR", str(runtime))
    os.environ.setdefault("XDG_SESSION_TYPE", "wayland")
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        instances = [p for p in (runtime / "hypr").glob("*") if (p / ".socket.sock").is_socket()]
        if len(instances) == 1:
            os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = instances[0].name
    if not os.environ.get("WAYLAND_DISPLAY"):
        displays = [p for p in runtime.glob("wayland-*") if p.is_socket()]
        if len(displays) == 1:
            os.environ["WAYLAND_DISPLAY"] = displays[0].name
    if not os.environ.get("YDOTOOL_SOCKET") and (runtime / ".ydotool_socket").is_socket():
        os.environ["YDOTOOL_SOCKET"] = str(runtime / ".ydotool_socket")


discover_session()


def run(*args: str, data: bytes | None = None, timeout: float = 3) -> bytes:
    # Never pass the MCP stream to helpers. The clipboard owner may stay alive.
    options = (dict(stdin=subprocess.DEVNULL, capture_output=True) if data is None
               else dict(input=data, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    try:
        result = subprocess.run(args, timeout=timeout, **options)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"Cannot run {args[0]}: {exc}") from exc
    if result.returncode:
        detail = (result.stderr or result.stdout or b"").decode(errors="replace").strip()
        raise RuntimeError(f"{args[0]} failed ({result.returncode}): {detail[:500]}")
    return result.stdout or b""


def info(kind):
    # Only query read-only endpoints directly. Never replay an input on IPC failure.
    signature = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    if signature and kind in {"cursorpos", "activewindow", "monitors", "clients"}:
        path = Path(os.environ["XDG_RUNTIME_DIR"]) / "hypr" / signature / ".socket.sock"
        if path.is_socket():
            try:
                with socket.socket(socket.AF_UNIX) as sock:
                    sock.settimeout(.15)
                    sock.connect(str(path))
                    sock.sendall(f"j/{kind}".encode("ascii"))
                    buf = bytearray()
                    while len(buf) < 2**21:
                        chunk = sock.recv(65536)
                        if not chunk:
                            return json.loads(buf)
                        buf.extend(chunk)
                        if chunk.rstrip().endswith((b"}", b"]")):
                            try:
                                return json.loads(buf)
                            except ValueError:
                                pass
            except (OSError, ValueError):
                pass
    return json.loads(run("hyprctl", "-j", kind))


def monitors():
    enabled = [m for m in info("monitors") if not m.get("disabled")]
    if not enabled:
        raise RuntimeError("No enabled monitors")
    return enabled


def bounds(m):
    w, h = m["width"], m["height"]
    if m.get("transform", 0) % 2:
        w, h = h, w
    scale = m.get("scale", 1)
    return m["x"], m["y"], round(w / scale), round(h / scale)


def contains(rect, x, y):
    left, top, w, h = rect
    return left <= x < left + w and top <= y < top + h


def monitor_at(layout, x, y):
    for m in layout:
        if contains(bounds(m), x, y):
            return m
    raise ValueError(f"Point ({x}, {y}) is outside the enabled monitors")


def focused(layout):
    return next((m for m in layout if m.get("focused")), layout[0])


def desktop_rect(layout):
    rects = [bounds(m) for m in layout]
    x, y = min(r[0] for r in rects), min(r[1] for r in rects)
    return x, y, max(r[0]+r[2] for r in rects)-x, max(r[1]+r[3] for r in rects)-y


def selection(layout, output=None, region=None):
    if output is not None and region is not None:
        raise ValueError("Specify output or region, not both")
    if output is not None:
        for m in layout:
            if m["name"] == output:
                return ["-o", output], bounds(m)
        raise ValueError(f"Unknown or disabled monitor: {output}")
    if region is None:
        return [], desktop_rect(layout)
    x, y, w, h = region
    if w <= 0 or h <= 0 or w * h > 33_554_432:
        raise ValueError("Expected a positive region of up to 32 megapixels")
    if not any(left < x+w and top < y+h and x < left+width and y < top+height
               for left, top, width, height in map(bounds, layout)):
        raise ValueError("Region does not intersect a monitor")
    dx, dy, dw, dh = desktop_rect(layout)
    if not (dx <= x and dy <= y and x+w <= dx+dw and y+h <= dy+dh):
        raise ValueError("Region extends beyond the desktop")
    return ["-g", f"{x},{y} {w}x{h}"], tuple(region)


def capture(options, fmt="jpeg", quality=85, cursor=True, scale="1"):
    encoding = ["-t", "jpeg", "-q", str(quality)] if fmt == "jpeg" else ["-t", "png", "-l", "1"]
    data = run("grim", "-s", scale, *options, *encoding, *(["-c"] if cursor else []), "-", timeout=6)
    # grim already encodes the image. Check framing without decoding or recompressing.
    valid = (data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9") if fmt == "jpeg" else
             data.startswith(b"\x89PNG\r\n\x1a\n") and data.endswith(b"IEND\xaeB`\x82"))
    if not valid:
        raise RuntimeError(f"grim returned an incomplete {fmt} frame")
    return Image(data=data, format=fmt)


def move(x, y):
    output = run("hyprctl", "eval", f"hl.dispatch(hl.dsp.cursor.move({{x={x}, y={y}}}))")
    if output.strip().lower() not in (b"", b"ok", b"nil", b"null"):
        raise RuntimeError(f"Hyprland response: {output.decode(errors='replace')[:300]}")


def cursor_pos():
    pos = info("cursorpos")
    return pos["x"], pos["y"]


def check_pointer(expected):
    actual = cursor_pos()
    if any(abs(a-b) > 3 for a, b in zip(expected, actual)):
        raise RuntimeError("Pointer moved unexpectedly. Stopped for manual control")


KEYS = {
    "CTRL": 29, "CONTROL": 29, "SHIFT": 42, "ALT": 56, "SUPER": 125,
    "META": 125, "ENTER": 28, "RETURN": 28, "ESC": 1, "ESCAPE": 1,
    "TAB": 15, "SPACE": 57, "BACKSPACE": 14, "DELETE": 111,
    "LEFT": 105, "RIGHT": 106, "UP": 103, "DOWN": 108,
    "HOME": 102, "END": 107, "PAGEUP": 104, "PAGEDOWN": 109, "INSERT": 110,
    "-": 12, "=": 13, "[": 26, "]": 27, ";": 39, "'": 40, "`": 41,
    "\\": 43, ",": 51, ".": 52, "/": 53, "PRINT": 99,
}
for chars, codes in [
    ("1234567890", range(2, 12)), ("QWERTYUIOP", range(16, 26)),
    ("ASDFGHJKL", range(30, 39)), ("ZXCVBNM", range(44, 51)),
]:
    KEYS.update(zip(chars, codes))
KEYS.update({f"F{i}": code for i, code in enumerate([*range(59, 69), 87, 88], 1)})


def codes(keys):
    try:
        values = [KEYS[k.upper()] for k in keys]
    except KeyError:
        raise ValueError("Unknown key. Use letters, digits, F1-F12, modifiers or navigation keys") from None
    if len(set(values)) != len(values):
        raise ValueError("A key cannot occur twice in a chord")
    return values


def press(keys):
    values = codes(keys)
    run("ydotool", "key", "--key-delay", "3", *[f"{c}:1" for c in values],
        *[f"{c}:0" for c in reversed(values)])


def paste(text):
    run("wl-copy", "--type", "text/plain;charset=utf-8", data=text.encode())
    press(["CTRL", "V"])


def click(button, count):
    run("ydotool", "click", "--next-delay", "8", "--repeat", str(count),
        {"left": "0xC0", "right": "0xC1", "middle": "0xC2"}[button])


def scroll(dx, dy):
    run("ydotool", "mousemove", "--wheel", "--", str(dx), str(-dy))


def drag(x, y, end_x, end_y, duration_ms, ensure_enabled):
    return stroke([(x, y), (end_x, end_y)], duration_ms, ensure_enabled)


def stroke(points, duration_ms, guard):
    """Sample straight segments by distance and always visit the specified vertices."""
    lengths = [math.dist(a, b) for a, b in zip(points, points[1:])]
    total = sum(lengths)
    last = points[0]
    try:
        run("ydotool", "click", "--next-delay", "8", "0x40")
        start = time.monotonic()
        if not total:
            while (remaining := start + duration_ms/1000 - time.monotonic()) > 0:
                time.sleep(min(.035, remaining))
                guard()
                check_pointer(last)
            return
        offset = 0
        for a, b, length in zip(points, points[1:], lengths):
            if not length:
                continue
            period = duration_ms * length / total / 1000
            steps = max(1, round(period * 90))
            for i in range(1, steps+1):
                at = start + offset + period * i / steps
                remaining = at - time.monotonic()
                if remaining < 0 and i < steps:
                    continue
                if remaining > 0:
                    time.sleep(remaining)
                guard()
                check_pointer(last)
                last = tuple(round(x+(y-x)*i/steps) for x, y in zip(a, b))
                move(*last)
            offset += period
    finally:
        run("ydotool", "click", "--next-delay", "8", "0x80")


def hold(keys, duration_ms, guard):
    values = codes(keys)
    try:
        run("ydotool", "key", "--key-delay", "1", *[f"{c}:1" for c in values])
        end = time.monotonic() + duration_ms/1000
        while (remaining := end-time.monotonic()) > 0:
            time.sleep(min(.035, remaining))
            guard()
    finally:
        run("ydotool", "key", "--key-delay", "1", *[f"{c}:0" for c in reversed(values)])
