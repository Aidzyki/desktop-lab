"""Exercise actual path scheduling against a virtual clock and pointer."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import desktop
import motion
import server
import video

LAYOUT = [dict(name="A", x=-1200, y=0, width=1200, height=900),
          dict(name="B", x=120, y=20, width=1000, height=900)]


class MotionTest(unittest.TestCase):
    def setUp(self):
        self.clock = 1.0
        self.points = [(-500, 200)]
        self.delay = 0.007
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(motion, "PREFERENCE", directory/"settings"/"mode"))
        self.enterContext(patch.object(video, "PAUSE", directory/"paused"))
        self.enterContext(patch("time.monotonic", side_effect=lambda: self.clock))
        self.enterContext(patch("time.sleep", side_effect=self.advance))
        self.enterContext(patch("desktop.cursor_pos", side_effect=self.read))
        self.enterContext(patch("desktop.move", side_effect=self.move))
        self.enterContext(patch("server.indicate"))
        self.enterContext(patch("desktop.run", side_effect=AssertionError("no real desktop")))

    def read(self):
        self.advance(self.delay)
        return self.points[-1]

    def advance(self, seconds):
        self.clock += seconds

    def move(self, x, y):
        self.advance(self.delay)
        self.points.append((x, y))

    def test_fast_cross_monitor(self):
        motion.glide(LAYOUT, self.points[0], (990, 820), "fast")
        self.assertEqual(self.points[-1], (990, 820))
        self.assertGreater(len(self.points), 4)
        self.assertEqual(self.points, sorted(self.points))
        for x, y in self.points:
            desktop.monitor_at(LAYOUT, x, y)
        self.assertLess(self.clock - 1, 0.16)

    def test_quick_glides_for_repeated_clicks(self):
        targets = [(780,600),(250,600),(250,250),(780,200),(300,500),(900,500)]
        actions = [dict(action="click", x=x, y=y, button="left", count=1) for x,y in targets]
        elapsed = {}
        for speed in ("smooth", "fast", "quick"):
            self.points = [(180,100)]
            start = self.clock
            with patch("desktop.click", side_effect=lambda *args: self.advance(.008)) as click:
                server.perform(actions, LAYOUT, cursor_mode=speed)
            elapsed[speed] = self.clock-start
            self.assertEqual(click.call_count, len(targets))
            self.assertGreater(len(self.points), len(targets)+1)
            self.assertEqual(self.points[-1], targets[-1])
        self.assertLess(elapsed["quick"], elapsed["fast"])
        self.assertLess(elapsed["quick"], elapsed["smooth"]*.65)

    def test_slow_compositor_skips_steps(self):
        self.delay = 0.028
        motion.glide(LAYOUT, self.points[0], (990, 820), "fast")
        self.assertEqual(self.points[-1], (990, 820))
        self.assertLessEqual(len(self.points), 5)

    def test_small_and_instant(self):
        motion.glide(LAYOUT, self.points[-1], (-499, 201), "smooth")
        motion.glide(LAYOUT, self.points[-1], (800, 500), "instant")
        self.assertEqual(self.points[1:], [(-499, 201), (800, 500)])

    def test_click_before_pulse_and_no_sleep_on_arrival(self):
        events = []
        motion.set_mode("smooth")
        with patch("server.indicate", side_effect=lambda m, x, y, **kw: events.append((x,y))), \
                patch("desktop.click", side_effect=lambda *_: events.append("click")), \
                patch("server.guarded_wait") as wait:
            server.perform([dict(action="click", x=990, y=820, button="left", count=1)], LAYOUT)
        self.assertEqual(events[-2:], ["click", (990, 820)])
        self.assertEqual(events[:-2], self.points[:-1])
        self.assertGreater(len(events), 6)
        self.assertLess(self.clock-1, .21)
        wait.assert_not_called()

    def test_explicit_hover(self):
        with patch("desktop.click"), patch("server.guarded_wait") as wait:
            server.perform([dict(action="click", x=-500, y=200, button="left", count=1, hover_ms=42)], LAYOUT)
        wait.assert_called_once_with(42)

    def test_real_user_interruption_before_click(self):
        with patch("desktop.cursor_pos", side_effect=[self.points[-1], self.points[-1], (-1100,5)]), \
                patch("desktop.click") as click:
            with self.assertRaisesRegex(RuntimeError, "manual control"):
                server.perform([dict(action="click", x=900, y=200, button="left", count=1)], LAYOUT)
            click.assert_not_called()

    def test_pause_during_motion(self):
        def stop(x, y):
            self.move(x, y)
            video.PAUSE.touch()
        with patch("desktop.move", side_effect=stop), patch("desktop.click") as click:
            with self.assertRaisesRegex(RuntimeError, "paused"):
                server.perform([dict(action="click", x=900, y=200, button="left", count=1)], LAYOUT)
            click.assert_not_called()
            self.assertEqual(len(self.points), 2)

    def test_setting_and_click(self):
        self.assertEqual(motion.mode(), "fast")
        motion.set_mode("instant")
        with patch("desktop.click") as click:
            server.perform([dict(action="click", x=900, y=200, button="left", count=1)], LAYOUT)
            click.assert_called_once_with("left", 1)
        self.assertEqual(len(self.points), 2)
        self.assertAlmostEqual(self.clock-1, 3*self.delay)
        motion.set_mode("smooth")
        self.assertEqual(motion.mode(), "smooth")
        with self.assertRaises(ValueError):
            motion.set_mode("invalid")

    def batch(self):
        with patch("desktop.monitors", return_value=LAYOUT):
            return server.server.dispatch("tools/call", {"name":"computer", "arguments":{
                "capture":"none", "actions":[dict(action="wait_window", app_class="chrome", timeout_ms=150),
                                             dict(action="hotkey", keys=["CTRL","L"])]}})

    def test_window_timeout_blocks_input(self):
        with patch("desktop.info", return_value={}), patch("desktop.press") as press:
            result = self.batch()
            self.assertTrue(result["isError"])
            self.assertIn("Timed out", result["content"][0]["text"])
            press.assert_not_called()

    def test_window_appears_then_changes(self):
        target = {"class":"Chrome", "address":"0x123"}
        with patch("desktop.info", side_effect=[{}, target, {}]), patch("desktop.press") as press:
            result = self.batch()
            self.assertTrue(result["isError"])
            self.assertIn("Active window changed", result["content"][0]["text"])
            press.assert_not_called()

    def test_window_appears(self):
        target = {"class":"Chrome", "address":"0x123"}
        with patch("desktop.info", side_effect=[{}, target, target]), patch("desktop.press") as press:
            result = self.batch()
            self.assertFalse(result["isError"], result)
            press.assert_called_once_with(["CTRL","L"])
            self.assertLess(self.clock-1, .10)


if __name__ == "__main__":
    unittest.main()
