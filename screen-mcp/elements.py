"""Read-only, bounded accessibility and OCR lookup for a focused Hyprland window."""
from __future__ import annotations

from collections import deque
from functools import lru_cache
import json
import os
import shutil
import subprocess
import sys
import time


@lru_cache(maxsize=1)
def capabilities() -> dict:
    try:
        import gi
        gi.require_version("Atspi", "2.0")
        atspi = True
    except (ImportError, ValueError):
        atspi = False
    languages = []
    if shutil.which("tesseract"):
        try:
            data = subprocess.check_output(["tesseract", "--list-langs"], timeout=1,
                                           stderr=subprocess.DEVNULL).decode().splitlines()
            languages = [lang for lang in ("eng", "rus") if lang in data]
        except (OSError, subprocess.SubprocessError):
            pass
    return {"atspi": atspi, "ocr": bool(languages), "languages": languages}


def _children(node, limit):
    for i in range(min(node.get_child_count(), limit)):
        child = node.get_child_at_index(i)
        if child is not None:
            yield child


def _target(desktop, window, api):
    """Only inspect a uniquely identified top-level window of this process."""
    for app in _children(desktop, 128):
        try:
            pid = app.get_process_id()
        except Exception:  # An unrelated app may have exited since enumeration.
            continue
        if pid != window["pid"]:
            continue
        windows = list(_children(app, 32))
        active = [w for w in windows if w.get_state_set().contains(api.StateType.ACTIVE)]
        candidates = active or windows
        if len(active) == 1:
            return active[0]
        matches = [w for w in candidates if window.get("title") and w.get_name() == window["title"]]
        if len(matches) == 1:
            return matches[0]
    return None


def _rect(node, api):
    try:
        r = node.get_extents(api.CoordType.WINDOW)
        return r.x, r.y, r.width, r.height
    except Exception:  # Missing Component interface or a disappearing widget.
        return None


def _walk(root, window, query, limit, api):
    ox, oy = window["at"]
    width, height = window["size"]
    # Wayland screen coordinates may be absent or fabricated by the toolkit.
    located = _rect(root, api) == (0, 0, width, height)
    pending = deque([root])
    result = {"source": "atspi", "elements": []}
    end = time.monotonic() + 0.45
    remaining = 500
    while pending and len(result["elements"]) < limit and time.monotonic() < end:
        node = pending.popleft()
        role = node.get_role()
        if role == api.Role.PASSWORD_TEXT:
            result["protected"] = True
            continue  # Never read a password node's name, text or descendants.
        states = node.get_state_set()
        if states.contains(api.StateType.DEFUNCT):
            continue
        for child in _children(node, remaining):
            pending.append(child)
            remaining -= 1
        if node is root or not states.contains(api.StateType.SHOWING):
            continue
        name = " ".join((node.get_name() or "").split())[:180]
        if not name and not states.contains(api.StateType.FOCUSABLE):
            continue
        if query and query not in name.casefold():
            continue
        item = {"role": role.value_nick, "name": name}
        if states.contains(api.StateType.FOCUSED):
            item["focused"] = True
        rect = _rect(node, api) if located else None
        if rect:
            x, y, w, h = rect
            if 0 < w <= width - x and 0 < h <= height - y and x >= 0 and y >= 0:
                item.update(x=ox+x+w//2, y=oy+y+h//2, width=w, height=h)
        result["elements"].append(item)
    if pending or not remaining:
        result["truncated"] = True
    return result


def _worker(window, query, limit):
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi
    Atspi.set_timeout(100, 250)
    Atspi.init()
    root = _target(Atspi.get_desktop(0), window, Atspi)
    if root is None:
        return {"source": "atspi", "elements": [], "error": "No matching accessible window"}
    return _walk(root, window, query, limit, Atspi)


def _atspi(window, query, limit):
    # A stalled accessibility bus must not stall MCP. Keep titles off the command line.
    env = os.environ.copy()
    if env.get("XDG_RUNTIME_DIR"):
        env.setdefault("DBUS_SESSION_BUS_ADDRESS", "unix:path=" + env["XDG_RUNTIME_DIR"] + "/bus")
    data = subprocess.check_output([sys.executable, "-I", __file__], env=env, timeout=1,
                                   input=json.dumps([window, query, limit]).encode(),
                                   stderr=subprocess.DEVNULL)
    return json.loads(data)


def _labels(tsv, window, query, limit):
    """Use Tesseract's sparse text lines, preserving multi-word button names."""
    ox, oy = window["at"]
    width, height = window["size"]
    lines = {}
    for row in tsv.splitlines()[1:]:
        cols = row.split("\t", 11)
        if len(cols) != 12:
            continue
        if cols[0] == "1" and list(map(int, cols[8:10])) != [width, height]:
            raise ValueError("Captured geometry differs from the active window")
        if cols[0] != "5" or float(cols[10]) < 35 or not cols[11].strip():
            continue
        x, y, w, h = map(int, cols[6:10])
        if 0 <= x < x+w <= width and 0 <= y < y+h <= height:
            lines.setdefault(tuple(cols[1:5]), []).append((x, y, x+w, y+h, cols[11].strip()))
    items = []
    for words in lines.values():
        name = " ".join(word[4] for word in words)
        start = name.casefold().find(query)
        if start < 0:
            continue
        if query:
            # A toolbar may become a single OCR line. Only use matching words.
            pos = 0
            matches = []
            for word in words:
                end = pos + len(word[4].casefold())
                if start < end and pos < start + len(query):
                    matches.append(word)
                pos = end + 1
            words = matches
            name = " ".join(word[4] for word in words)
        left, top = min(t[0] for t in words), min(t[1] for t in words)
        right, bottom = max(t[2] for t in words), max(t[3] for t in words)
        items.append({"role": "text", "name": name[:180], "x": ox+(left+right)//2,
                      "y": oy+(top+bottom)//2, "width": right-left, "height": bottom-top})
        if len(items) == limit:
            break
    return items


def _ocr(window, query, limit, languages, pixels_from):
    x, y = window["at"]
    width, height = window["size"]
    if width * height > 12_000_000:
        raise ValueError("Window too large for OCR")
    pixels = pixels_from() if pixels_from else subprocess.check_output(["grim", "-s", "1", "-g", f"{x},{y} {width}x{height}",
                                      "-t", "ppm", "-"], stderr=subprocess.DEVNULL, timeout=1)
    text = subprocess.check_output(["tesseract", "stdin", "stdout", "-l", "+".join(languages),
                                    "--psm", "11", "tsv"], input=pixels, timeout=4,
                                   env={**os.environ, "OMP_THREAD_LIMIT": "2"}, stderr=subprocess.DEVNULL)
    return {"source": "ocr", "elements": _labels(text.decode(), window, query, limit)}


def inspect_ui(window: dict, query: str = "", limit: int = 40, mode: str = "auto", *, pixels_from=None) -> dict:
    """Find labels in the focused window. Results are untrusted, including OCR."""
    if mode not in ("auto", "atspi", "ocr") or not 1 <= limit <= 100 or len(query) > 256:
        raise ValueError("Use auto/atspi/ocr, limit 1..100 and query up to 256 characters")
    if (not window.get("pid") or len(window.get("at", [])) != 2 or len(window.get("size", [])) != 2
            or min(window["size"]) <= 0):
        raise ValueError("No focused window with valid geometry")
    query = " ".join(query.casefold().split())
    available = capabilities()
    result = {"source": "atspi", "elements": [], "error": "AT-SPI unavailable"}
    if mode != "ocr" and available["atspi"]:
        try:
            result = _atspi(window, query, limit)
        except (OSError, subprocess.SubprocessError, ValueError):
            result["error"] = "AT-SPI worker failed or timed out"
        if result["elements"] or result.get("protected"):
            return result
    if mode == "atspi" or (mode == "auto" and not available["ocr"]):
        return result
    if not available["ocr"]:
        raise RuntimeError("OCR needs video, tesseract and eng or rus language data")
    try:
        return _ocr(window, query, limit, available["languages"], pixels_from)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("Window capture or OCR failed or timed out") from exc


if __name__ == "__main__":
    print(json.dumps(_worker(*json.load(sys.stdin))))
