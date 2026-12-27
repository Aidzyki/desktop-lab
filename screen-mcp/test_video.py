"""Offline video and input tests. No Wayland connection or real events."""
import base64
import io
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image

import desktop
import server
import video


MONITOR = dict(name="TEST", x=-100, y=0, width=100, height=60)


class VideoTest(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(video, "PAUSE", Path(directory) / "paused"))
        self.stream = video.Stream.__new__(video.Stream)
        self.stream.process = None
        self.stream.history = video.History(MONITOR)

    def test_ring_limits_and_timing(self):
        h = self.stream.history
        with patch("video.time.monotonic", return_value=100) as now:
            for i in range(101):
                now.return_value = 100+i/20
                h.push(bytes([i]))
            meta, data = h.snapshot(3, 3000)
            self.assertEqual(meta["ages_ms"], [3000, 1500, 0])
            self.assertEqual(data, [bytes([i]) for i in (40, 70, 100)])
            self.assertEqual(h.size, 61)
            now.return_value += 0.6
            with self.assertRaisesRegex(RuntimeError, "stale"):
                h.snapshot(1)
        with patch("video.MAX_RING", 4):
            h.push(b"last")
            self.assertEqual(h.size, 4)

    def test_partial_reads(self):
        data = b"\xff\xd8data\xff\xd9"
        reader = MagicMock()
        reader.read.side_effect = [data[:-1], data[-1:] + data, b""]
        self.assertEqual(list(video.frames(reader)), [data, data])

    def test_new_frame_after_action(self):
        history = self.stream.history
        history.push(b"old")
        after = time.monotonic()
        timer = threading.Timer(0.025, history.push, [b"new"])
        timer.start()
        self.addCleanup(timer.join)
        self.assertEqual(history.snapshot(1, after=after)[1], [b"new"])

    def test_frame_protocol_to_mcp(self):
        buffer = io.BytesIO()
        Image.new("RGB", (100, 60), "blue").save(buffer, "JPEG")
        h = self.stream.history
        h.push(buffer.getvalue())
        h.push(buffer.getvalue())
        # Run the real request and reply handlers over in-memory byte streams.
        sock = MagicMock()
        sock.__enter__.return_value = sock

        def reply(request):
            conn = MagicMock()
            data = io.BytesIO()
            conn.makefile.return_value = io.BytesIO(request)
            conn.sendall.side_effect = data.write
            self.stream._reply(conn)
            data.seek(0)
            sock.makefile.return_value = data

        sock.sendall.side_effect = reply
        with patch("video.socket.socket", return_value=sock), patch("desktop.monitors", return_value=[MONITOR]):
            result = server.server.dispatch("tools/call", {"name":"video_frames", "arguments":{"count":2}})
            self.assertFalse(result["isError"], result)
            meta, first, last = result["content"]
            self.assertEqual(json.loads(meta["text"])["rect"], [-100, 0, 100, 60])
            self.assertEqual(base64.b64decode(first["data"]), buffer.getvalue())
            self.assertEqual(last["mimeType"], "image/jpeg")
            with self.assertRaisesRegex(RuntimeError, "geometry"):
                server.live(1, 0, [dict(MONITOR, x=0)])

    def test_block_clears_video_and_prevents_input(self):
        self.stream.history.push(b"test")
        self.stream.set_paused(True)
        self.assertIsNone(self.stream.latest())
        with patch("desktop.run") as run:
            for name, args in [("screenshot", {}), ("hotkey", {"keys":["ENTER"]}),
                               ("video_frames", {}), ("windows", {}), ("ui_elements", {})]:
                result = server.server.dispatch("tools/call", {"name":name, "arguments":args})
                self.assertTrue(result["isError"])
                self.assertIn("paused", result["content"][0]["text"])
            run.assert_not_called()
        self.stream.set_paused(False)
        video.ensure_enabled()

    def test_mouse_takeover(self):
        with patch("desktop.cursor_pos", side_effect=[(2,2),(20,20)]), patch("desktop.press") as press:
            with self.assertRaisesRegex(RuntimeError, "manual control"):
                server.perform([dict(action="wait", ms=1), dict(action="hotkey", keys=["A"])], [MONITOR])
            press.assert_not_called()

    def test_drag_releases_on_pause(self):
        with patch("desktop.run") as run, patch("desktop.time.sleep"):
            with self.assertRaisesRegex(RuntimeError, "paused"):
                desktop.drag(1, 2, 4, 5, 100, MagicMock(side_effect=RuntimeError("paused")))
            self.assertEqual([c.args[-1] for c in run.call_args_list], ["0x40", "0x80"])

    def test_rotated_display(self):
        self.assertEqual(desktop.bounds(dict(MONITOR, scale=2, transform=1)), (-100, 0, 30, 50))


if __name__ == "__main__":
    unittest.main()
