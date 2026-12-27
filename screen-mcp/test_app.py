"""Offscreen UI tests. No real capture, IPC or desktop input."""
import io
import json
import os
import unittest
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PIL import Image
from PySide6.QtCore import Qt, QBuffer, QIODevice, QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from app import Pilot, STYLE
import motion
import server
import video


class AppTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")
        cls.app.setStyleSheet(STYLE)

    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(motion, "PREFERENCE", Path(directory)/"cursor-mode"))
        self.stream = Mock()
        self.stream.paused.return_value = False
        self.stream.set_paused.side_effect = lambda value: setattr(self.stream.paused, "return_value", value)
        self.stream.stats.return_value = dict(fps=19.9, age_ms=32, frames=42, error=None)
        buf = io.BytesIO()
        Image.new("RGB", (1920, 1080), "#006f7f").save(buf, "JPEG")
        self.stream.latest.return_value = 42, buf.getvalue()
        self.screens = [dict(name=name, x=i*1920, y=0, width=1920, height=1080)
                        for i, name in enumerate(("eDP-1", "HDMI-A-1"))]
        self.enterContext(patch("app.monitors", return_value=self.screens))

    def show(self, output=None):
        self.window = Pilot(self.stream, output)
        self.addCleanup(self.window.close)
        self.window.show()
        self.app.processEvents()
        return self.window

    def test_cursor_mode_independent_of_capture(self):
        w = self.show()
        self.assertEqual(w.motion.currentData(), "fast")
        w.motion.setCurrentIndex(w.motion.findData("smooth"))
        self.assertEqual(motion.mode(), "smooth")
        self.assertIn("170", w.motion_hint.text())
        w.motion.setCurrentIndex(w.motion.findData("instant"))
        self.assertEqual(motion.mode(), "instant")
        self.stream.start.assert_not_called()
        self.stream.set_paused.assert_not_called()

    def test_signal_click_on_isolated_widget(self):
        # Render an actual Qt control into the same MJPEG history used by the app.
        # Only Qt's test harness receives a click, never the user's desktop.
        button = QPushButton("Go")
        button.resize(160, 80)
        button.setCheckable(True)
        button.show()
        self.addCleanup(button.close)
        monitor = dict(name="isolated", x=0, y=0, width=160, height=80)
        stream = video.History(monitor)
        def request(*args):
            color = "#00ff00" if stream.total else "#101010"
            button.setStyleSheet(f"background-color: {color}; border: none;")
            self.app.processEvents()
            buf = QBuffer()
            buf.open(QIODevice.WriteOnly)
            self.assertTrue(button.grab().save(buf, "JPEG"))
            stream.push(bytes(buf.data()))
            return stream.snapshot(1)

        position = QPoint(80, 40)
        def click(which, count):
            self.assertEqual((which,count), ("left",1))
            QTest.mouseClick(button, Qt.LeftButton, pos=position)

        with patch("video.request",side_effect=request), patch("desktop.monitors",return_value=[monitor]), \
             patch("desktop.info",return_value={"address":"isolated"}), patch("desktop.run",side_effect=AssertionError), \
             patch("desktop.cursor_pos",return_value=(80,40)), patch("desktop.click",side_effect=click), \
             patch.object(video,"PAUSE",motion.PREFERENCE.parent/"paused"):
            args = dict(expected_window="isolated", signals=[dict(x=28, y=28, rgb=[0,255,0], click=dict(x=80,y=40))])
            result = server.server.dispatch("tools/call",dict(name="video_signals",arguments=args))
        self.assertFalse(result["isError"],result)
        self.assertEqual(json.loads(result["content"][0]["text"])["samples"],1)
        self.assertTrue(button.isChecked())

    def test_game_controls(self):
        w = self.show()
        w.rate.setCurrentIndex(w.rate.findData(60))
        w.motion.setCurrentIndex(w.motion.findData("quick"))
        self.assertEqual(motion.mode(), "quick")
        self.assertIn("40", w.motion_hint.text())
        QTest.mouseClick(w.capture, Qt.LeftButton)
        self.stream.start.assert_called_once_with(self.screens[0], 60)
        self.assertGreaterEqual(w.tick.interval(), 33)
        QTest.keyClick(w, Qt.Key_Escape)
        self.assertFalse(w.running)
        self.assertTrue(self.stream.paused())

    def test_preview_and_controls(self):
        w = self.show()
        self.stream.start.assert_not_called()
        w.outputs.setCurrentIndex(1)
        w.rate.setCurrentIndex(2)
        w.capture.click()
        self.stream.start.assert_called_once_with(self.screens[1], 30)
        w.refresh()
        self.assertEqual(w.preview.sequence, 42)
        self.assertIn("19.9", w.stats.text())
        w.toggle.click()
        w.refresh()
        self.assertIsNone(w.preview.image)
        self.assertTrue(w.running)
        w.capture.click()
        self.assertFalse(w.running)
        self.stream.set_paused.assert_not_called()
        w.close()
        self.stream.close.assert_called_once()

    def test_block_always_stops(self):
        w = self.show("HDMI-A-1")
        self.stream.start.assert_called_once_with(self.screens[1], 20)
        for _ in range(2):
            QTest.keyClick(w, Qt.Key_Escape)
            self.assertTrue(self.stream.paused())
            self.assertFalse(w.running)
            self.assertFalse(w.capture.isEnabled())
        w.lock.click()
        self.assertFalse(self.stream.paused())
        self.assertFalse(w.running)

    def test_blocked_at_launch(self):
        self.stream.paused.return_value = True
        self.assertFalse(self.show("eDP-1").running)
        self.stream.start.assert_not_called()

    def test_missing_output(self):
        self.assertFalse(self.show("fake").running)
        self.stream.start.assert_not_called()

    def test_stream_error(self):
        w = self.show("eDP-1")
        self.stream.stats.return_value["error"] = "test error"
        w.refresh()
        self.assertFalse(w.running)
        self.assertEqual(w.preview.hint, "test error")
        self.stream.stop.assert_called_once()


if __name__ == "__main__":
    unittest.main()
