"""No connection to the real display or input devices."""
import json
import os
import unittest
from unittest.mock import patch

import overlay


class OverlayTests(unittest.TestCase):
    def test_path_box(self):
        self.assertEqual(overlay._path_box([(10,20), (900,20)], 1920,1080), (0,0,936,56))
        self.assertEqual(overlay._path_box([(100,20), (-300,100)], 1920,1080), (0,0,136,136))
        self.assertEqual(overlay._path_box([(1919,1079), (1919,1079)], 1920,1080), (1883,1043,37,37))

    def test_placement(self):
        for x, y in [(0, 0), (1919, 0), (0, 1079), (1919, 1079), (960, 540)]:
            left, top, (px, py) = overlay._placement(x, y, 1920, 1080)
            self.assertEqual((left + px, top + py), (x, y))
            self.assertTrue(0 <= left <= 1920 - overlay._WIDTH)
            self.assertTrue(0 <= top <= 1080 - overlay._HEIGHT)
        left, _, point = overlay._placement(None, None, 1920, 1080)
        self.assertEqual(left + overlay._WIDTH // 2, 960)
        self.assertIsNone(point)

    @patch.dict(os.environ, SCREEN_MCP_OVERLAY="0")
    @patch("overlay.subprocess.Popen")
    def test_disabled(self, popen):
        self.assertFalse(overlay.show(1, 2, "Клик"))
        popen.assert_not_called()

    @patch("overlay.available", return_value=True)
    @patch("overlay.subprocess.Popen")
    def test_worker_pipe(self, popen, available):
        read_fd, write_fd = os.pipe()
        self.addCleanup(os.close, read_fd)
        os.set_blocking(read_fd, False)
        child = popen.return_value
        child.stdin = os.fdopen(write_fd, "wb", buffering=0)
        child.poll.return_value = None
        self.addCleanup(overlay.close)
        self.assertTrue(overlay.show(-40, 0, "X\nЯ", 99999, origin=(-1920, 0), output="DP-1"))
        self.assertTrue(overlay.show(None, None, "Клавиши"))
        popen.assert_called_once()
        lines = os.read(read_fd, 4096).splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[0]), [-40, 0, "X Я", 10000, [-1920, 0], "DP-1"])
        overlay.close()
        self.assertTrue(child.stdin.closed)

    @unittest.skipUnless(overlay._dependencies(), "GTK overlay dependencies unavailable")
    def test_offscreen_render(self):
        import gi
        import cairo
        gi.require_versions({"Pango": "1.0", "PangoCairo": "1.0"})
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, overlay._WIDTH, overlay._HEIGHT)
        ctx = cairo.Context(surface)
        overlay._paint(ctx, (176, 60), "Клик")
        surface.flush()
        data = surface.get_data()
        offset = surface.get_stride() * 60 + 176 * 4
        self.assertFalse(any(data[offset:offset + 4]))  # Center stays transparent.
        self.assertTrue(any(data[offset + 64:offset + 72]))  # Halo.
        path = [(26, 60), (100, 60), (176, 60)]
        overlay._paint(ctx, path[-1], "", path, age=.1)
        surface.flush()
        self.assertFalse(any(data[offset:offset + 4]))
        self.assertTrue(any(data[offset-304:offset-300]))
        overlay._paint(ctx, path[-1], "", path, age=.5)
        surface.flush()
        self.assertFalse(any(data[offset-304:offset-300]))
        overlay._paint(ctx, None, "Клавиши")
        surface.flush()
        self.assertTrue(any(data[:surface.get_stride() * 40]))
        self.assertFalse(any(data[surface.get_stride() * 45:]))


if __name__ == "__main__":
    unittest.main()
