"""Compact video observations. All caller-supplied coordinates stay global."""
from __future__ import annotations

import io
import time

from PIL import Image as PILImage

import video
from mcp_stdio import Image, Observation


def box_for(rect, region):
    x, y, w, h = rect
    left, top, width, height = region
    if not (width > 0 and height > 0 and x <= left and y <= top
            and left + width <= x + w and top + height <= y + h):
        raise ValueError("Region must fit inside the captured output")
    return left-x, top-y, left-x+width, top-y+height


def jpeg(data, rect, region, size):
    with PILImage.open(io.BytesIO(data), formats=["JPEG"]) as picture:
        if picture.size != tuple(rect[2:]):
            raise RuntimeError("Image dimensions differ from monitor geometry")
        if region == rect:
            # Decode directly at half, quarter or eighth size where possible.
            picture.draft("RGB", size)
        else:
            picture = picture.crop(box_for(rect, region))
        if picture.size != size:
            picture = picture.resize(size, PILImage.Resampling.BILINEAR)
        result = io.BytesIO()
        picture.save(result, "JPEG", quality=76)
        return Image(result.getvalue(), "jpeg")


def compact(observation: Observation, region=None, max_width=960):
    meta = observation.metadata
    rect = list(meta["rect"])
    target = list(region) if region is not None else rect
    box_for(rect, target)
    width, height = target[2:]
    out_w = min(max_width or width, width)
    out_h = max(1, round(height * out_w / width))
    if target != rect or out_w != width:
        observation.images = [jpeg(img.data, rect, target, (out_w, out_h)) for img in observation.images]
    meta.update(rect=target, image_size=[out_w, out_h],
                units_per_pixel=[width/out_w, height/out_h])
    video.ensure_enabled()
    return observation


def is_light(data, rect, x, y):
    """Sample a small patch in the JPEG decoder's reduced luminance plane."""
    with PILImage.open(io.BytesIO(data), formats=["JPEG"]) as frame:
        if frame.size != tuple(rect[2:]):
            raise RuntimeError("Image dimensions differ from monitor geometry")
        frame.draft("L", (1, 1))
        return frame.getpixel(((x-rect[0])//8, (y-rect[1])//8)) >= 150


def wait_for_pixel(initial, spec):
    """Wait locally. Never send intermediate video frames back to the model."""
    rect = initial["rect"]
    x, y = spec["x"], spec["y"]
    light = spec["state"] == "light"
    armed = not spec["transition"]
    start = time.monotonic()
    deadline = start + spec["timeout_ms"]/1000
    after = 0
    while True:
        video.ensure_enabled()
        meta, frames = video.request(1, 0, after)
        if meta["output"] != initial["output"] or meta["rect"] != rect:
            raise RuntimeError("Video output changed while waiting")
        matched = is_light(frames[0], rect, x, y) == light
        if not matched:
            armed = True
        now = time.monotonic()
        if (armed and matched) or now >= deadline:
            meta.update(wait_result="matched" if armed and matched else "timeout",
                        waited_ms=round((now-start)*1000))
            return meta, frames
        # The app's condition variable blocks until a new frame is available.
        after = time.monotonic_ns()
