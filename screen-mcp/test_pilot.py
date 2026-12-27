"""Exercise MCP 2.4 with synthetic video and an isolated input backend."""
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock

from PIL import Image

import desktop
import motion
import server
import video

MONITOR = dict(name="A", x=-128, y=40, width=128, height=96)
RECT = list(desktop.bounds(MONITOR))
POINT = dict(x=-110, y=50)
CLICK = dict(action="click", **POINT)
CHANGE = dict(state="changed", region=[-128,40,64,96], stable_ms=0, timeout_ms=100)


def jpeg(picture):
    data = io.BytesIO()
    picture.save(data, "JPEG", quality=92)
    return data.getvalue()


def sample(color, right="black", **meta):
    frame = Image.new("RGB", (128,96), color)
    frame.paste(right, (64,0,128,96))
    return dict(dict(output="A", age_ms=1, rect=RECT, frames=1), **meta), [jpeg(frame)]


class PilotTest(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(video, "PAUSE", Path(directory)/"paused"))
        self.enterContext(patch("desktop.monitors", return_value=[MONITOR]))
        self.request = self.enterContext(patch("video.request", return_value=sample("black")))
        self.run = self.enterContext(patch("desktop.run"))
        self.enterContext(patch("server.indicate"))
        self.enterContext(patch("desktop.cursor_pos", return_value=(-110,50)))
        self.info = self.enterContext(patch("desktop.info", return_value=dict(address="w")))

    def call(self, name="computer", error=False, **args):
        reply = server.server.dispatch("tools/call", dict(name=name, arguments=args))
        msg = reply["content"][0]["text"]
        self.assertEqual(reply["isError"], error, msg)
        return msg if error else json.loads(msg)

    def test_default_never_falls_back_to_grim(self):
        self.request.side_effect = FileNotFoundError()
        self.call(error=True, actions=[CLICK])
        self.run.assert_not_called()

    def test_change_in_area_once(self):
        self.request.side_effect = [sample("black"),sample("black","white"),sample("red")]
        meta = self.call(actions=[CLICK], wait_for=CHANGE, settle_ms=0)
        self.assertEqual(meta["wait_result"], "matched")
        self.assertEqual(meta["changed_percent"], 100)
        self.assertGreaterEqual(meta["total_ms"],meta["input_ms"])
        self.assertEqual(self.request.call_count,3)
        self.run.assert_called_once()

    def test_stability_resets(self):
        self.request.side_effect = [sample(c) for c in ("black","white","red","black","white","white")]
        with patch("vision.time.monotonic", side_effect=(0,.01,.02,.03,.05,.09)):
            meta = self.call(actions=[], wait_for=dict(CHANGE,stable_ms=20), settle_ms=0)
        self.assertEqual(meta["waited_ms"],90)

    def test_timeout(self):
        with patch("vision.time.monotonic",side_effect=(0,.12)):
            meta = self.call(actions=[], wait_for=CHANGE)
        self.assertEqual(meta["wait_result"],"timeout")
        self.run.assert_not_called()

    def test_bad_area_has_no_input(self):
        self.call(error=True, actions=[CLICK], wait_for=dict(CHANGE,region=[0,40,12,12]))
        self.run.assert_not_called()

    def test_output_switch_after_input(self):
        self.request.side_effect = [sample("black"),sample("red",output="other")]
        self.assertIn("Do not repeat",self.call(error=True,actions=[CLICK],wait_for=CHANGE))
        self.run.assert_called_once()

    def test_signals_in_order(self):
        self.request.side_effect = [sample("black"),sample("black","red"),sample("black","red"),sample("white","red")]
        result = self.call("video_signals",signals=[POINT,dict(x=-12,y=52,rgb=[255,0,0])],max_events=2)
        self.assertEqual([e["index"] for e in result["events"]],[1,0])
        self.run.assert_not_called()

    def test_click_only_once_at_parked_pointer(self):
        args = dict(signals=[dict(POINT, click=POINT)], expected_window="w")
        self.request.side_effect = [sample("black"), sample("white")]
        result = self.call("video_signals", **args)
        self.assertEqual(result["events"][0]["click"], POINT)
        self.run.assert_called_once_with("ydotool","click","--next-delay","8","--repeat","1","0xC0")
        self.run.reset_mock()
        self.request.side_effect = None
        for bad in [dict(POINT, click=dict(POINT, x=-70)), dict(POINT, click=POINT, key="A")]:
            self.call("video_signals", error=True, signals=[bad], expected_window="w")
        self.run.assert_not_called()

    def test_no_key_on_initial_match(self):
        self.request.side_effect = [sample("white"),sample("white"),sample("red"),sample("white")]
        result = self.call("video_signals",signals=[dict(POINT,key="D",rgb=[255,255,255])],
                           expected_window="w",max_events=1)
        self.assertEqual(result["samples"],3)
        self.run.assert_called_once_with("ydotool","key","--key-delay","3","32:1","32:0")

    def test_keys_require_guard(self):
        for spec in [dict(POINT,key="A"),dict(POINT,key="CTRL"),dict(POINT,x=0),dict(POINT,rgb=[1,2])]:
            self.call("video_signals",error=True,signals=[spec])
        self.run.assert_not_called()

    def test_signals_abort_on_focus_or_stale(self):
        for last, frame in (("elsewhere",sample("white")),("w",sample("white",age_ms=199))):
            self.info.side_effect = [dict(address=w) for w in ("w","w",last)]
            self.request.side_effect = [sample("black"),frame]
            self.call("video_signals",error=True,signals=[dict(POINT,key="SPACE")], expected_window="w")
        self.run.assert_not_called()

    def test_signals_abort_on_manual_control(self):
        self.request.side_effect = [sample("black"),sample("white")]
        with patch("desktop.cursor_pos",side_effect=[(-110,50),(-110,50),(-100,50)]):
            msg = self.call("video_signals",error=True,signals=[dict(POINT,key="A")],expected_window="w")
        self.assertIn("manual control",msg)
        self.run.assert_not_called()

    def test_path_and_timed_keys(self):
        position = [(-110,50)]
        def move(x,y):
            position.append((x,y))
        with patch("desktop.move",side_effect=move),patch("desktop.cursor_pos",side_effect=lambda:position[-1]):
            result = self.call(actions=[dict(action="stroke",**POINT,points=[dict(x=-85,y=50),
                                dict(x=-85,y=90),POINT],duration_ms=65),
                                dict(action="hold",keys=["W","A"],duration_ms=25)],cursor_mode="quick")
        self.assertEqual(result["completed"],2)
        self.assertIn((-85,50),position)
        self.assertIn((-85,90),position)
        self.assertEqual(position[-1],position[0])
        self.assertEqual([c.args[-1] for c in self.run.call_args_list],["0x40","0x80","30:1","17:0"])

    def test_release_gestures_on_focus_loss(self):
        for step, guard_calls, release in [(dict(action="hold",keys=["W"],duration_ms=50),1,"17:0"),
                                          (dict(action="stroke",**POINT,points=[dict(x=-50,y=80)]),2,"0x80")]:
            self.info.side_effect = [dict(address="w")]*guard_calls+[dict(address="other")]
            msg=self.call(error=True,actions=[step],expected_window="w")
            self.assertIn("window changed",msg)
            self.assertEqual(self.run.call_args.args[-1],release)

    def test_preflight_strokes_and_time_limits(self):
        for step in [dict(action="stroke",**POINT,points=[dict(x=0,y=50)]),
                     dict(action="hold",keys=["bad"],duration_ms=30)]:
            self.call(error=True,actions=[CLICK,step])
        self.call(error=True, actions=[dict(action="hold",keys=["W"],duration_ms=2600)]*2)
        self.run.assert_not_called()

    def test_mode_and_fps(self):
        self.assertLess(motion.travel_ms(100,"quick"),motion.travel_ms(100,"fast"))
        self.assertEqual(motion.travel_ms(2000,"quick"),40)
        self.assertIn(60,video.RATES)
        self.assertIn("t*60", " ".join(video.recorder(MONITOR,60,42)))

    def test_playback_metadata(self):
        device=dict(index=3,state="RUNNING",description="out",volume=dict(left=dict(value_percent="80%")),mute=False)
        stream=dict(properties={"application.name":"Browser"},corked=False,sink=3,mute=True)
        with patch("audio_status.subprocess.check_output",side_effect=[json.dumps([device]),json.dumps([stream])]):
            result=self.call("audio_status_for_app",app="brow")
        self.assertFalse(result["measured_signal"])
        self.assertEqual(result["streams"][0]["output"]["levels"],["80%"])
        self.assertTrue(result["streams"][0]["muted"])

    def test_pause(self):
        video.PAUSE.touch()
        for name,args in [("audio_status_for_app",{}),("video_signals",dict(signals=[POINT])),
                          ("tile_rotations",dict(region=RECT))]:
            self.assertIn("paused",self.call(name,error=True,**args))
        self.run.assert_not_called()
        self.request.assert_not_called()

    def test_ocr_from_video(self):
        self.info.return_value = dict(pid=1,at=RECT[:2],size=RECT[2:],address="w")
        with patch("elements.capabilities",return_value=dict(atspi=False,ocr=True,languages=["eng"])), \
             patch("elements.subprocess.check_output",return_value=b"header") as process:
            self.call("ui_elements",mode="ocr")
        process.assert_called_once()
        self.assertEqual(process.call_args.args[0][0],"tesseract")
        self.assertTrue(process.call_args.kwargs["input"].startswith(b"\xff\xd8"))

    def test_rotation_puzzle(self):
        turns = [1,0,3,3,2,3,0,2,1]
        frame = Image.new("RGB",(128,96),"white")
        for i,t in enumerate(turns):
            tile = Image.new("RGB",(28,28))
            u, v = i%3*28, i//3*28
            tile.putdata([((x+u)*3,(y+v)*3,90) for y in range(28) for x in range(28)])
            frame.paste(tile.rotate(90*t),(i%3*31,i//3*31))
        self.request.return_value = sample("black")[0],[jpeg(frame)]
        result = self.call("tile_rotations",region=[-128,40,90,90],gap=3)
        self.assertEqual(result["centers"][0],[-114,54])
        self.assertEqual(result["clockwise_turns"],turns)
        self.call("tile_rotations",error=True,region=RECT)
        self.run.assert_not_called()


class HyprTest(unittest.TestCase):
    def test_ipc_and_fallback(self):
        sock = MagicMock()
        with patch.dict(os.environ,HYPRLAND_INSTANCE_SIGNATURE="test"),patch("desktop.run",return_value=b"{}") as run, \
             patch("pathlib.Path.is_socket",return_value=True),patch("socket.socket") as factory:
            factory.return_value.__enter__.return_value = sock
            sock.recv.side_effect = [b'{"x":2,',b'"y":1}',b'']
            self.assertEqual(desktop.cursor_pos(),(2,1))
            sock.sendall.assert_called_once_with(b"j/cursorpos")
            run.assert_not_called()
            sock.connect.side_effect = OSError()
            desktop.info("activewindow")
            run.assert_called_once_with("hyprctl","-j","activewindow")
