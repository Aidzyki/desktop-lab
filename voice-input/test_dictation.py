import fcntl
import io
import os
from pathlib import Path
import subprocess as sp
import tempfile
import unittest
from unittest.mock import patch
import wave
import numpy as np
import dictation as d


class DictationTest(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(language="auto", device="cpu", vocabulary=[], replace={"ютуб":"YouTube"})
        self.pcm = (np.sin(np.arange(16000)/5)*2000).astype("<i2").tobytes()
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ("CPU", "VAD", "MODEL"):
            asset = self.directory/name
            asset.touch()
            self.enterContext(patch.object(d,name,asset))
        self.enterContext(patch.dict(os.environ,XDG_RUNTIME_DIR=str(self.directory)))
        self.notify = self.enterContext(patch("dictation.notify"))
        self.enterContext(patch("dictation.time.sleep"))
        self.window = dict(address="0x0123", **{"class":"kitty"})

    def test_levels_and_padding(self):
        with wave.open(io.BytesIO(d.prepare(self.pcm))) as f:
            self.assertEqual(f.getparams()[:4],(1,2,16000,24000))
            frames = np.frombuffer(f.readframes(24000),dtype="<i2")
            self.assertEqual(abs(frames[:4000]).max(),0)
            self.assertGreater(abs(frames).max(),14000)
            self.assertLessEqual(abs(frames).max(),28501)

    def test_silence(self):
        with patch("dictation.sp.run") as run:
            for pcm in (b"",b"\x00"*64000,b"\x05\x00"*16000):
                self.assertEqual(d.recognize(pcm,self.cfg),"")
            run.assert_not_called()

    def test_auto_no_translation_and_fallback(self):
        success = sp.CompletedProcess([],0,"  Открой Ютуб!   Hello.".encode(),b"")
        with patch("dictation.engines",return_value=(d.GPU,d.CPU)),patch("dictation.sp.run",
                side_effect=[sp.CalledProcessError(1,[]),success]) as run:
            self.assertEqual(d.recognize(self.pcm,self.cfg),"Открой YouTube! Hello.")
        self.assertEqual(run.call_count,2)
        for call in run.call_args_list:
            args = call.args[0]
            self.assertEqual(args[args.index("-l")+1],"auto")
            self.assertNotIn("-tr",args)
            self.assertIn("--vad",args)
            self.assertTrue(call.kwargs["input"].startswith(b"RIFF"))

    def test_paste_in_terminal(self):
        with patch("dictation.active_window",return_value=self.window),patch("dictation.sp.run",
               return_value=sp.CompletedProcess([],0,b"ok")) as run:
            d.paste("Привет, GitHub",self.window)
        self.assertEqual(run.call_count,2)
        self.assertEqual(run.call_args_list[0].kwargs["input"],"Привет, GitHub".encode())
        self.assertIn("CTRL SHIFT",run.call_args.args[0][2])

    def test_other_window_clipboard_only(self):
        with patch("dictation.active_window",return_value={"address":"other"}),patch("dictation.sp.run") as run:
            d.paste("text",self.window)
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0],["wl-copy"])

    def test_second_press_signals_stop(self):
        with (self.directory/"voice-input.lock").open("a+") as f, patch("dictation.record") as rec:
            fcntl.flock(f,fcntl.LOCK_EX)
            d.toggle(self.cfg)
            self.assertTrue((self.directory/"voice-input.stop").exists())
            d.toggle(self.cfg)
            rec.assert_not_called()
            self.notify.assert_called_once()

    def test_one_recording_one_paste(self):
        with patch("dictation.active_window",return_value=self.window),patch("dictation.record",
                return_value=self.pcm) as rec,patch("dictation.recognize",return_value="Test"),patch("dictation.paste") as paste:
            d.toggle(self.cfg)
            rec.assert_called_once()
            paste.assert_called_once_with("Test",self.window)
        self.assertFalse((self.directory/"voice-input.stop").exists())

    def test_no_paste_on_failure(self):
        with patch("dictation.active_window",return_value=self.window),patch("dictation.record",
                side_effect=RuntimeError),patch("dictation.paste") as paste:
            self.assertRaises(RuntimeError,d.toggle,self.cfg)
            paste.assert_not_called()
        self.assertFalse((self.directory/"voice-input.stop").exists())

    def test_aliases_only_whole_words(self):
        self.assertEqual(d.clean("Ютуб, ютубер и YouTube",self.cfg),"YouTube, ютубер и YouTube")


if __name__ == "__main__":
    unittest.main()
