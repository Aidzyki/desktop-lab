"""Observation size, coordinates, guarded waits. No interactive desktop required."""
import base64
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image as PILImage

import desktop
import preview
import server
import video

SCREEN = dict(name="TEST", x=1920, y=-120, width=1920, height=1080)
RECT = list(desktop.bounds(SCREEN))
WAIT = dict(x=3500, y=840, state="light", transition=True, timeout_ms=300)


def frame(light):
    image = PILImage.new("RGB", (1920, 1080), "#18202b")
    if light:
        image.paste("white", (1500, 900, 1620, 1020))
    data = io.BytesIO()
    image.save(data, "JPEG")
    return data.getvalue()


def response(*frames):
    return dict(output="TEST", rect=RECT.copy(), frames=42, age_ms=12), list(frames)


class TestPreview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dark = frame(False)
        cls.light = frame(True)

    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(video, "PAUSE", Path(directory)/"paused"))
        self.enterContext(patch("desktop.monitors", return_value=[SCREEN]))
        self.request = self.enterContext(patch("video.request"))
        self.run = self.enterContext(patch("desktop.run", side_effect=AssertionError("Unexpected input")))

    def call(self, name="video_frames", error=False, **args):
        reply = server.server.dispatch("tools/call", dict(name=name, arguments=args))
        content = reply["content"]
        self.assertEqual(reply["isError"], error, content[0]["text"])
        if error:
            return content[0]["text"]
        return json.loads(content[0]["text"]), [base64.b64decode(c["data"]) for c in content[1:]]

    def test_default_size_and_native_passthrough(self):
        self.request.side_effect = [response(self.light), response(self.light)]
        meta, images = self.call()
        self.assertEqual(meta["image_size"], [960, 540])
        self.assertEqual(meta["units_per_pixel"], [2, 2])
        self.assertEqual(meta["rect"], RECT)
        self.assertEqual(PILImage.open(io.BytesIO(images[0])).size, (960, 540))
        self.assertEqual(self.call(max_width=0)[1], [self.light])

    def test_global_crop_multiple_frames(self):
        self.request.return_value = response(self.dark, self.light)
        region = [3380, 700, 240, 240]
        meta, images = self.call(count=2, region=region, max_width=120)
        self.assertEqual(meta["rect"], region)
        self.assertEqual(meta["units_per_pixel"], [2, 2])
        pixels = [PILImage.open(io.BytesIO(img)).getpixel((60, 60))[0] for img in images]
        self.assertLess(pixels[0], 40)
        self.assertGreater(pixels[1], 230)

    def test_transition_wait_only_one_image_and_one_action_batch(self):
        self.request.side_effect = [response(), response(self.light), response(self.dark), response(self.light)]
        with patch("server.perform") as perform:
            meta, images = self.call("computer", actions=[
                dict(action="click", x=2000, y=20, hover_ms=40),
                dict(action="click", x=2250, y=20, hover_ms=40)
            ], wait_for=WAIT, settle_ms=0, max_width=0)
        perform.assert_called_once()
        self.assertEqual(meta["completed"], 2)
        self.assertEqual(meta["wait_result"], "matched")
        self.assertEqual(images, [self.light])
        self.assertEqual(len(self.request.call_args_list[0].args), 0)
        self.assertGreater(self.request.call_args_list[-1].args[2], 0)

    def test_wait_without_input_and_settle(self):
        self.request.side_effect = [response(), response(self.dark), response(self.light)]
        meta, images = self.call("computer", actions=[], settle_ms=1, max_width=0,
                                 wait_for=dict(x=1930, y=-80, state="dark"))
        self.assertEqual(meta["completed"], 0)
        self.assertEqual(images, [self.light])
        self.run.assert_not_called()

    def test_timeout_returns_last_frame(self):
        self.request.side_effect = [response(), response(self.light)]
        with patch("preview.time.monotonic", side_effect=[10.0, 10.4]):
            meta, images = self.call("computer", actions=[], wait_for=WAIT, max_width=0)
        self.assertEqual(meta["wait_result"], "timeout")
        self.assertEqual(images, [self.light])

    def test_invalid_wait_and_crop_never_send_input(self):
        self.request.side_effect = lambda *args: response()
        with patch("server.perform") as perform:
            for params in (dict(wait_for=dict(WAIT, x=1919)), dict(wait_for=WAIT, capture="none"),
                           dict(region=[1920, 0, 0, 10]), dict(region=[3800, 0, 100, 10])):
                self.call("computer", error=True, actions=[dict(action="click", x=2000, y=1)], **params)
            perform.assert_not_called()

    def test_changed_output_does_not_replay(self):
        other, images = response(self.light)
        other["output"] = "OTHER"
        self.request.side_effect = [response(), (other, images)]
        with patch("server.perform") as perform:
            msg = self.call("computer", error=True, actions=[dict(action="click", x=2000, y=1)],
                            wait_for=WAIT)
            perform.assert_called_once()
            self.assertIn("Do not repeat input", msg)

    def test_wrong_size_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "dimensions"):
            preview.is_light(self.light, [0, 0, 10, 10], 1, 1)

    def test_camera_stopped_before_input(self):
        self.request.return_value = (dict(output=None, age_ms=None), [])
        with patch("server.perform") as perform:
            self.call("computer", error=True, capture="video", actions=[dict(action="hotkey", keys=["X"])])
            perform.assert_not_called()


if __name__ == "__main__":
    unittest.main()
