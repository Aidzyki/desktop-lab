"""Short, time-based pointer paths shared by all MCP pointer actions."""
from __future__ import annotations

import math
import os
from pathlib import Path
import tempfile
import time

import desktop as d
import video

PREFERENCE = Path.home() / ".config" / "screen-pilot" / "cursor-mode"
MODES = {"fast": "Быстро", "quick": "Игра", "smooth": "Плавно", "instant": "Мгновенно"}


def mode():
    try:
        value = PREFERENCE.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return "fast"
    return value if value in MODES else "fast"


def set_mode(value):
    if value not in MODES:
        raise ValueError("Unknown cursor mode")
    PREFERENCE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    f = tempfile.NamedTemporaryFile(dir=PREFERENCE.parent, delete=False)
    try:
        with f:
            f.write(value.encode("ascii"))
        os.replace(f.name, PREFERENCE)
    finally:
        Path(f.name).unlink(missing_ok=True)


def travel_ms(distance, speed):
    if distance < 12 or speed == "instant":
        return 0
    if speed == "quick":
        return min(40, 15 + distance * 0.023)
    if speed == "smooth":
        return min(170, 52 + distance * 0.09)
    return min(85, 24 + distance * 0.051)


def glide(layout, start, target, speed, on_point=None):
    """Skip expired steps if compositor calls run slowly. Never press buttons."""
    duration = travel_ms(math.dist(start, target), speed) / 1000
    if not duration:
        video.ensure_enabled()
        if start != target:
            d.move(*target)
        return

    monitors = [d.bounds(m) for m in layout]
    if on_point:
        on_point(start)
    last = start
    begin = time.monotonic()
    # Cap the event rate even on very fast compositors. Use time instead of a
    # fixed number of subprocesses so that slow frames don't queue up.
    interval = 1 / 90
    while last != target:
        elapsed = time.monotonic() - begin
        t = min(1.0, (elapsed + interval) / duration)
        u = t*t*(3 - 2*t)
        point = tuple(round(a + (b-a)*u) for a, b in zip(start, target))
        if point != last and any(d.contains(rect, *point) for rect in monitors):
            video.ensure_enabled()
            d.check_pointer(last)
            video.ensure_enabled()
            d.move(*point)
            last = point
            if on_point and point != target:
                on_point(point)
        if t >= 1:
            if last != target:
                raise RuntimeError("Target monitor unavailable")
            return
        remaining = begin + elapsed + interval - time.monotonic()
        if remaining > 0:
            time.sleep(remaining)
