"""Bounded local decisions on Screen Pilot frames. Uses the same input guards as the desktop tools."""
import io
import time

from PIL import Image, ImageChops

import desktop
import preview
import video


def reduced(data, rect):
    with Image.open(io.BytesIO(data), formats=["JPEG"]) as frame:
        if frame.size != tuple(rect[2:]):
            raise RuntimeError("Image dimensions differ from monitor geometry")
        frame.draft("RGB", (max(1, frame.width // 4), max(1, frame.height // 4)))
        frame.load()
        return frame.copy()


def patch(frame, rect, region):
    left, top, right, bottom = preview.box_for(rect, region)
    crop = frame.crop((left//4, top//4, (right+3)//4, (bottom+3)//4))
    crop.thumbnail((96, 96))
    return crop


def difference(a, b):
    # Maximum channel difference. Suppress small encoder fluctuations.
    r, g, b = ImageChops.difference(a, b).split()
    hist = ImageChops.lighter(ImageChops.lighter(r, g), b).histogram()
    return sum(hist[24:]) * 100 / sum(hist)


def next_frame(initial, after):
    video.ensure_enabled()
    meta, frames = video.request(1, 0, after)
    if meta["output"] != initial["output"] or meta["rect"] != initial["rect"]:
        raise RuntimeError("Video output changed while watching")
    if meta.get("error") or meta.get("age_ms") is None or meta["age_ms"] > 500:
        raise RuntimeError("Video unavailable or stale")
    video.ensure_enabled()
    return meta, frames


def wait_change(initial, before, spec):
    rect = initial["rect"]
    area = spec["region"]
    start = time.monotonic()
    anchor = None
    after = time.monotonic_ns()
    while True:
        meta, frames = next_frame(initial, after)
        after = time.monotonic_ns()
        current = patch(reduced(frames[0], rect), rect, area)
        changed = difference(before, current)
        now = time.monotonic()
        if changed < spec["percent"]:
            anchor = None
        elif anchor is None or difference(anchor, current) >= min(2, spec["percent"]):
            anchor, since = current, now
        matched = anchor is not None and (now - since)*1000 >= spec["stable_ms"]
        if matched or (now - start)*1000 >= spec["timeout_ms"]:
            meta.update(wait_result="matched" if matched else "timeout",
                        waited_ms=round((now-start)*1000), changed_percent=round(changed, 2))
            return meta, frames


def watch(initial, baseline, signals, duration_ms, max_events, expected_window):
    """Observe rising edges. Key responses require explicit per-point mappings."""
    rect = initial["rect"]
    for s in signals:
        if not desktop.contains(rect, s["x"], s["y"]):
            raise ValueError("Signal outside the streaming monitor")
        if s["click"] and s["key"]:
            raise ValueError("Choose either a click or a key")
        if s["click"] and not desktop.contains(rect, s["click"]["x"], s["click"]["y"]):
            raise ValueError("Click outside the streaming monitor")
    armed = any(s["key"] or s["click"] for s in signals)
    if armed and not expected_window:
        raise ValueError("Reactions require expected_window")
    pointer = desktop.cursor_pos() if armed else None
    for s in signals:
        if s["click"] and (s["click"]["x"], s["click"]["y"]) != pointer:
            raise ValueError("Move to the intended click position before watching")

    def guard():
        video.ensure_enabled()
        if armed:
            desktop.check_pointer(pointer)
        if expected_window and desktop.info("activewindow").get("address") != expected_window:
            raise RuntimeError("Active window changed")
        video.ensure_enabled()

    def colors(data):
        frame = reduced(data, rect)
        return [frame.getpixel(((s["x"]-rect[0])//4, (s["y"]-rect[1])//4)) for s in signals]

    def active(index, color):
        s = signals[index]
        target = s["rgb"]
        delta = max(abs(a-b) for a, b in zip(color, target or base[index]))
        return delta <= s["threshold"] if target is not None else delta >= s["threshold"]

    guard()
    base = colors(baseline)
    previous = [active(i, c) for i, c in enumerate(base)]
    start = time.monotonic()
    last = [-1.0] * len(signals)
    events = []
    sampled = 0
    after = time.monotonic_ns()
    try:
        while len(events) < max_events and (time.monotonic()-start)*1000 < duration_ms:
            requested = time.monotonic_ns()
            meta, frames = next_frame(initial, after)
            after = time.monotonic_ns()
            guard()
            sampled += 1
            for i, color in enumerate(colors(frames[0])):
                hit = active(i, color)
                rising, previous[i] = hit and not previous[i], hit
                now = time.monotonic() - start
                if not rising or now-last[i] < 0.08 or now*1000 >= duration_ms:
                    continue
                key = signals[i]["key"]
                click = signals[i]["click"]
                if key or click:
                    guard()
                    if meta["age_ms"] + (time.monotonic_ns()-requested)/1e6 > 150:
                        raise RuntimeError("Frame too old to react")
                    if (time.monotonic()-start)*1000 >= duration_ms:
                        break
                    if click:
                        desktop.click("left", 1)
                    else:
                        desktop.press([key])
                events.append(dict(index=i, ms=round(now*1000), rgb=color, key=key, click=click))
                if click:
                    max_events = len(events)
                last[i] = now
                if len(events) >= max_events:
                    break
    except Exception as exc:
        raise RuntimeError(f"Stopped after {len(events)} events. Inspect before retrying. {exc}") from exc
    return dict(source="video", baseline=base, samples=sampled, events=events,
                elapsed_ms=round((time.monotonic()-start)*1000))
