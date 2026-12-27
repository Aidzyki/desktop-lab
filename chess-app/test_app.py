"""Offline integration and regression tests. Never send desktop input or HTTP."""
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch, Mock, call

from PIL import Image, ImageDraw, ImageFont
import requests

from engine import INITIAL, SQUARES, Engine, placement, project, probe
from local import Output, Screen, Pause, Stopped, preferences, save_preferences, ensure_mouse
import panels
from provider import Client, Secrets
from series import Score, Series
from board_vision import Theme, Reading, attach, cell, detect, opening, promotion_option, sample

AREA = 315, 65, 640
START = placement(INITIAL)
OUT = Output("HDMI-A-1", -1280, 40, 1280, 760, 1, 0)


def render(board=START, white=True, marks=(), mode="active"):
    """A synthetic checkerboard with contrasting test tokens and English panels."""
    im = Image.new("RGB", (1280,760), "#202226")
    p = ImageDraw.Draw(im)
    def text(x,y,s,size=20):
        font = ImageFont.truetype("/usr/share/fonts/gnu-free/FreeSansBold.otf",size)
        p.text((x,y),s,font=font,fill="white",anchor="mm")
    for i,sq in enumerate(SQUARES if white else SQUARES[::-1]):
        x,y = 315+80*(i%8),65+80*(i//8)
        bg = "#8687cc" if sq in marks else ("#6382a2","#e0eaf6")[(i+i//8)%2]
        p.rectangle((x,y,x+79,y+79),fill=bg)
        if board[sq]==".":
            continue
        t = "pnbrqk".index(board[sq].lower())
        color = "#fafafa" if board[sq].isupper() else "#303030"
        p.rectangle((x+18,y+28,x+61,y+65),fill=color,outline="#080808",width=3)
        p.rectangle((x+13+6*t,y+10,x+25+6*t,y+34),fill=color,outline="#080808",width=2)
    if mode == "online-lobby":
        text(140,90,"Play Online")
        text(1050,90,"Opponent")
        text(145,190,"Blitz")
        text(145,663,"Play",28)
    elif mode in ("online", "queue"):
        text(150,90,"Blitz")
        text(1080,90,"Raven 1420")
        text(1080,130,"03:00")
        text(210,660,"Resign")
        if mode == "queue":
            text(160,300,"Searching")
    elif mode == "lobby":
        text(136,90,"Play Bots")
        text(1050,90,"Opponent")
        text(145,663,"Play",28)
    else:
        text(150,90,"vs Vortex")
        text(1080,90,"Vortex 2800")
        text(100,660,"Hint")
        text(220,660,"Undo")
        text(180,220,"Play 6 games")
    if mode == "search":
        text(160,300,"Searching")
    if mode not in ("active","lobby","search","online","queue","online-lobby"):
        p.rectangle((417,200,845,520),fill="#292b2e")
        text(630,280,mode,36)
        text(630,445,"Play Again",28)
    return im


class SyntheticScreen:
    def __init__(self, im):
        self.im = im
        self.stop = threading.Event()
        self.clicked = []

    def grab(self):
        return self.im

    def click(self, point, button=False):
        self.clicked.append((point,button))

    def park(self,area):
        pass


class StockfishTests(unittest.TestCase):
    def setUp(self):
        self.e = Engine(3200,0,threading.Event())
        self.addCleanup(self.e.close)
        self.e.new_game()

    def test_limits_and_reuse(self):
        self.assertEqual(probe(),(self.e.minimum,self.e.maximum))
        pid = self.e.proc.pid
        self.assertEqual(len(self.e.legal),20)
        with self.assertRaises(Pause):
            self.e.push("e2e5")
        for _ in range(2):
            self.e.new_game()
            move, ms = self.e.choose()
            self.assertIn(move,self.e.legal)
            self.assertGreater(ms,0)
            self.assertEqual(pid,self.e.proc.pid)

    def test_san_replay(self):
        for token in ("e4", "e5", "Nf3", "Nc6", "Bc4", "Nf6", "O-O"):
            self.e.push_san(token)
        self.assertEqual(self.e.history[-1], "e1g1")
        self.e.push_san("Nxe4")
        self.assertEqual(self.e.history[-1], "f6e4")
        with self.assertRaises(Pause):
            self.e.push_san("garbage")
        scan = sample(render(self.e.board, True, ["f6","e4"]), AREA)
        self.assertTrue(opening(self.e,scan,True)[0])

    def test_special_moves(self):
        theme = Theme(sample(render(),AREA), START, True)
        for line in ("e2e4 e7e5 g1f3 b8c6 f1c4 g8f6 e1g1",
                     "e2e4 a7a6 e4e5 d7d5 e5d6",
                     "a2a4 h7h5 a4a5 h5h4 a5a6 h4h3 a6b7 h3g2 b7a8n"):
            moves = line.split()
            self.e.new_game(moves[:-1])
            m = moves[-1]
            after = project(self.e.board,m)
            im = render(after,False,[m[:2],m[2:4]])
            r = theme.read(sample(im,AREA),False)
            self.assertEqual(r.candidates(self.e.board,self.e.legal),[m])
            self.e.push(m)
            self.assertEqual(after,self.e.board)
        r = Reading(dict(zip(["b8","b7","b6","b5"],[{"Q"},{"R"},{"B"},{"N"}])),set())
        self.assertEqual(promotion_option(r,"b7b8n",True),"b5")
        r.allowed["b7"] = {"Q","R"}
        self.assertIsNone(promotion_option(r,"b7b8n",True))

    def test_opening_and_turn(self):
        after = project(project(START,"c2c3"),"e7e5")
        for white in (True,False):
            self.e.new_game()
            scan = sample(render(after,white,["e7","e5"]),AREA)
            side,theme = opening(self.e,scan,white)
            self.assertEqual(side,white)
            self.assertTrue(self.e.white)
            self.assertEqual(self.e.history,["c2c3","e7e5"])
            self.assertEqual(self.e.board,after)
            self.e.new_game(["c2c3","e7e5"])
            with self.assertRaises(Pause):
                attach(self.e,scan,not white,theme)
            self.assertEqual(attach(self.e,scan,white,theme)[0],white)
        self.e.new_game()
        w,theme = opening(self.e,sample(render(project(START,"e2e4"),False),AREA))
        self.assertFalse(w)
        self.assertFalse(self.e.white)

    def test_response_timer(self):
        screen = SyntheticScreen(render())
        series = Series(screen, AREA, 1, 3200, 0, Mock(), response_seconds=2.5)
        series.engine = self.e
        series.step(screen.im)
        self.assertEqual(series.phase, "active")
        series.schedule_reply(100)
        with patch.object(self.e, "choose", return_value=("e2e4", 100)) as choose:
            with patch("series.time.monotonic", return_value=102.49):
                series.play(screen.im)
                series.play(screen.im)
                self.assertEqual(screen.clicked, [])
            with patch("series.time.monotonic", return_value=102.5):
                series.play(screen.im)
            choose.assert_called_once()
        self.assertEqual(len(screen.clicked), 2)
        self.assertEqual(self.e.history, ["e2e4"])

    def test_ui_flow(self):
        # Real OCR, UCI process and vision. Feed the normal event loop snapshots.
        screen = SyntheticScreen(render(mode="lobby"))
        s = Series(screen,AREA,2,3200,0,Mock())
        s.engine = self.e
        def advance(frame):
            screen.im = frame
            s.step(frame)
        advance(screen.im)
        self.assertEqual(len(screen.clicked),1)
        self.assertTrue(screen.clicked[0][1])
        advance(render(mode="search"))
        self.assertEqual(s.phase,"transition")
        advance(render())
        self.assertEqual(s.phase,"active")
        advance(render())
        self.assertEqual(len(screen.clicked),3)
        # Show a fast reply before the first screen after the two clicks.
        reply = self.e.legal[0]
        after = project(self.e.board,reply)
        im = render(after,True,(reply[:2],reply[2:]))
        advance(im)
        advance(im)
        self.assertEqual(self.e.board,after)
        result = render(mode="You Won!")
        for _ in range(3):
            advance(result)
        self.assertEqual(s.score.win,1)
        self.assertEqual(len(screen.clicked),4)
        advance(render(white=False))
        advance(render(white=False))
        self.assertEqual(len(screen.clicked),4)
        self.assertFalse(s.white)
        advance(render(white=False,mode="Draw"))
        advance(screen.im)
        self.assertEqual(s.score,Score(2,1,0,1))
        self.assertEqual(len(screen.clicked),4)

    def test_abort_and_pause(self):
        screen = SyntheticScreen(render())
        s = Series(screen,AREA,1,3200,0,Mock())
        s.engine = self.e
        with patch("panels.inspect",return_value=panels.Panel(playing=True)):
            s.step(screen.im)
            for i in range(2):
                s.step(Image.new("RGB",screen.im.size))
            with self.assertRaises(Pause):
                s.step(Image.new("RGB",screen.im.size))
        self.assertFalse(screen.clicked)
        p = panels.Panel(ended=True,result="cancel",again=(200,300))
        with patch("panels.inspect",return_value=p):
            s.step(screen.im)
            self.assertEqual(s.score.played,0)
            s.step(screen.im)
            self.assertEqual(screen.clicked,[((200,300),True)])
            s.step(screen.im)
            self.assertEqual(len(screen.clicked),1)
        screen.stop.set()
        with self.assertRaises(Stopped):
            s.step(screen.im)


    def test_stop_while_retrying(self):
        screen = SyntheticScreen(render())
        events = []
        def notify(kind, message):
            events.append(kind)
            if message == "test":
                screen.stop.set()
        s = Series(screen,AREA,2,3200,0,notify)
        s.score.record("draw")
        with patch("panels.inspect",side_effect=Pause("test")):
            with self.assertRaises(Stopped):
                s.run()
        self.assertNotIn("pause",events)
        self.assertIsNotNone(s.engine.proc.poll())
        self.assertEqual(s.score,Score(2,0,0,1))
        self.assertFalse(screen.clicked)

    def test_ambiguous_no_click(self):
        screen = SyntheticScreen(render(white=False))
        s = Series(screen,AREA,2,3200,0,Mock())
        s.engine = self.e
        s.white = False
        reading = Mock()
        reading.candidates.return_value = ["d2d4","e2e4"]
        reading.marks = set()
        s.reconcile(screen.im,reading)
        with self.assertRaises(Pause):
            s.reconcile(screen.im,reading)
        self.assertFalse(screen.clicked)
        self.assertFalse(self.e.history)

    def test_ordinary_play_auto_detect(self):
        screen = SyntheticScreen(render(mode="online-lobby"))
        s = Series(screen,None,1,3200,0,Mock())
        s.engine = self.e
        def show(mode):
            screen.im = render(mode=mode)
            s.step(screen.im)
        s.step(screen.im)
        self.assertEqual(s.area,AREA)
        self.assertEqual(len(screen.clicked),1)
        show("online-lobby")
        self.assertEqual(len(screen.clicked),1)
        show("queue")
        self.assertEqual(s.phase,"transition")
        show("online")
        self.assertEqual(s.phase,"active")
        with patch("panels.inspect",side_effect=AssertionError("unnecessary OCR")):
            show("online")
        self.assertEqual(len(screen.clicked),3)
        self.assertEqual(len(self.e.history),1)

    def test_start_from_existing_result(self):
        screen = SyntheticScreen(render(mode="You Won!"))
        s = Series(screen,None,1,3200,0,Mock())
        s.engine = self.e
        s.step(screen.im)
        s.step(screen.im)
        self.assertEqual(s.score.played,0)
        self.assertEqual(s.phase,"transition")
        self.assertEqual(len(screen.clicked),1)
        screen.im = render(mode="online")
        s.step(screen.im)
        self.assertEqual(s.phase,"active")

    def test_replay_after_gap(self):
        screen = SyntheticScreen(render())
        s = Series(screen,AREA,1,3200,0,Mock())
        s.engine = self.e
        panel = panels.Panel(playing=True)
        with patch("panels.inspect",return_value=panel):
            s.step(screen.im)
        self.e.push("e2e4")
        after = project(project(self.e.board,"e7e5"),"g1f3")
        screen.im = render(after,marks=("g1","f3"))
        reading = s.read(screen.im)
        with patch("panels.move_list",return_value=["d4","d5","Nf3"]):
            self.assertFalse(s.replay_missing(screen.im,reading,panel))
        self.assertEqual(self.e.history,["e2e4"])
        s.last_replay = -100
        with patch("panels.move_list",return_value=["e4","e5","Nf3"]):
            self.assertTrue(s.replay_missing(screen.im,reading,panel))
        self.assertEqual(self.e.history,["e2e4","e7e5","g1f3"])
        self.assertFalse(screen.clicked)

    def test_missed_click_retry(self):
        screen = SyntheticScreen(render())
        s = Series(screen,AREA,1,3200,0,Mock())
        s.engine = self.e
        with patch("panels.inspect",return_value=panels.Panel(playing=True)):
            s.step(screen.im)
            s.step(screen.im)
            sent = s.pending
            s.deadline = 0
            for _ in range(3):
                s.step(screen.im)
            self.assertEqual(self.e.history,[])
            self.assertEqual(s.retry,sent)
            s.step(screen.im)
            self.assertEqual(screen.clicked[:2],screen.clicked[2:])
            self.assertEqual(self.e.history,[sent])
            s.deadline = 0
            for _ in range(2):
                s.step(screen.im)
            with self.assertRaises(Pause):
                s.step(screen.im)
            self.assertEqual(len(screen.clicked),4)
            screen.im = render(self.e.board,marks=(sent[:2],sent[2:]))
            s.step(screen.im)
            self.assertIsNone(s.pending)
            self.assertEqual(len(screen.clicked),4)

    def test_reacquire_shifted_board(self):
        screen = SyntheticScreen(render())
        s = Series(screen,AREA,1,3200,0,Mock())
        s.engine = self.e
        with patch("panels.inspect",return_value=panels.Panel(playing=True)):
            s.step(screen.im)
            moved = Image.new("RGB",screen.im.size)
            moved.paste(screen.im,(-120,0))
            screen.im = moved
            for _ in range(3):
                s.step(moved)
            self.assertEqual(s.area,(AREA[0]-120,*AREA[1:]))
            self.assertEqual(screen.clicked,[])
            s.step(moved)
            self.assertEqual(screen.clicked[0][0],cell(s.area,s.pending[:2],True))

    def test_auto_recover_without_input(self):
        screen = SyntheticScreen(render(mode="online"))
        notices = []
        def notify(kind, msg):
            notices.append(kind)
            if msg == "Ожидание ответа…":
                screen.stop.set()
        s = Series(screen,None,1,3200,0,notify)
        with patch("panels.inspect",side_effect=[Pause("transient"),panels.Panel(playing=True)]):
            with self.assertRaises(Stopped):
                s.run()
        self.assertEqual(len(screen.clicked),2)
        self.assertNotIn("pause",notices)

    def test_different_verdict(self):
        screen = SyntheticScreen(render())
        s = Series(screen,AREA,2,3200,0,Mock())
        with patch("panels.inspect",return_value=panels.Panel(result="loss")):
            with self.assertRaises(Pause):
                s.verdict(screen.im,panels.Panel(result="win"))
        self.assertEqual(s.score.played,0)
        self.assertFalse(screen.clicked)


class RecognitionTests(unittest.TestCase):
    def test_player_lobby_with_daily_variant(self):
        words = [("new",180,147,90),("players",370,147,90),("blitz",323,223,90),
                 ("opponent",1610,147,90),("find",287,358,90),("a",317,359,90),
                 ("match",357,358,90),("atomic",192,463,90),("play",248,539,90)]
        area = (528,115,944)
        self.assertEqual(panels.parse(words,area,"new players").play,(322,358))
        self.assertIsNone(panels.parse(words[0:4]+words[7:],area,"new players").play)
        words.append(("searching",235,400,90))
        self.assertIsNone(panels.parse(words,area,"new players").play)

    def test_detector_and_coords(self):
        self.assertEqual(detect(render()),AREA)
        self.assertIsNone(detect(Image.new("RGB",(1280,760))))
        self.assertEqual(cell(AREA,"a8",True),cell(AREA,"h1",False))
        self.assertEqual(cell(AREA,"a8",True),(355,105))

    def test_verdict(self):
        for s,ans in [("You Won!","win"),("You Lost by resignation","loss"),
                      ("White wins by checkmate","win"),("Black won on time","loss"),
                      ("Checkmate",None),("Opponent resigned","win"),
                      ("You ran out of time","loss"),("Aborted","cancel"),
                      ("Draw by agreement","draw"),("Offer draw",None),
                      ("White wins Black wins",None),("Play Again",None)]:
            self.assertEqual(panels.outcome(s,True),ans,s)


class DesktopTests(unittest.TestCase):
    @patch("local.outputs",return_value={OUT.name: OUT})
    @patch("local.desktop")
    def test_only_named_and_offset(self, desktop, outputs):
        screen = Screen(OUT,threading.Event())
        buf = io.BytesIO()
        render().save(buf,"PPM")
        desktop.d.run.return_value = buf.getvalue()
        screen.grab()
        desktop.d.run.assert_called_once_with("grim","-s","1","-o",OUT.name,"-t","ppm","-")
        desktop.d.run.reset_mock()
        desktop.d.run.side_effect = [b"", b'{"x":-1139,"y":70}', b""]
        screen.click((140,30),button=True)
        desktop.mouse_move.assert_called_once_with(-1140,70)
        self.assertEqual(desktop.d.run.call_args_list, [
            call("ydotool","mousemove","-x","1","-y","0"),
            call("hyprctl","-j","cursorpos"),
            call("ydotool","click","--next-delay","55","0xC0")])
        desktop.d.run.reset_mock()
        desktop.d.run.side_effect = RuntimeError()
        with self.assertRaises(RuntimeError):
            screen.grab()
        self.assertEqual(desktop.d.run.call_count,1)
        outputs.return_value = {}
        with self.assertRaises(Pause):
            screen.grab()
        self.assertEqual(desktop.d.run.call_count,1)

    @patch("local.outputs",return_value={OUT.name: OUT})
    @patch("local.desktop")
    def test_stop_during_hover(self, desktop, outputs):
        screen = Screen(OUT,threading.Event())
        screen.seen = True
        desktop.mouse_move.side_effect = lambda *a: screen.stop.set()
        with self.assertRaises(Stopped):
            screen.click((12,34),True)
        with self.assertRaises(Stopped):
            screen.grab()
        desktop.mouse_click.assert_not_called()
        desktop.d.run.assert_not_called()

    @patch("local.subprocess.run")
    @patch("local.socket.socket")
    def test_start_missing_mouse_service(self, sock, run):
        connect = sock.return_value.__enter__.return_value.connect
        connect.side_effect = [FileNotFoundError(), None, None]
        ensure_mouse(threading.Event())
        ensure_mouse(threading.Event())
        run.assert_called_once_with(["systemctl","--user","start","ydotool.service"],
                                    capture_output=True, check=True, timeout=5)

    @patch("local.outputs",return_value={OUT.name: OUT})
    @patch("local.desktop")
    def test_moved_pointer_does_not_click(self, desktop, outputs):
        screen = Screen(OUT,threading.Event())
        screen.seen = True
        desktop.d.run.side_effect = [b"", b'{"x":200,"y":60}']
        with self.assertRaises(Pause):
            screen.click((140,30))
        self.assertEqual(desktop.d.run.call_count,2)

    def test_prefs(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d)/"preferences.json"
            f.write_text(json.dumps(dict(elo=3200,mistake_every=0,monitor="one",extra=True)))
            save_preferences(2500,"two",0,f,response_seconds=1.7)
            save_preferences(2500,"two",0,f)
            self.assertEqual(preferences(f),dict(elo=2500,mistake_every=0,monitor="two",
                                                 extra=True,response_seconds=1.7))


@patch("provider.shutil.which",return_value=None)
class ProviderTests(unittest.TestCase):
    @patch("requests.Session.post")
    def test_http(self,post,_):
        secrets = Secrets()
        api = Client("http://localhost:8000/v1","test","sample-key",secrets)
        post.return_value.status_code = 429
        with self.assertRaisesRegex(Pause,"лимит"):
            api.test()
        post.side_effect = requests.Timeout()
        with self.assertRaisesRegex(Pause,"вовремя"):
            api.test()
        post.side_effect = None
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"choices":[{"message":{"content":"e7e5"}}]}
        self.assertIn("памяти",api.test())
        self.assertNotIn("image_url",str(post.call_args.kwargs["json"]))
        self.assertFalse(post.call_args.kwargs["allow_redirects"])
        crop = render().crop((315,65,955,705))
        self.assertEqual(api.identify(crop,["e7e5","e7e6"],True),"e7e5")
        with self.assertRaises(Pause):
            api.identify(crop,["d7d5","d7d6"],True)
        self.assertNotIn("sample-key",str(post.call_args.kwargs["json"]))
        self.assertEqual(secrets.get("https://elsewhere.example",""),("",False))

    @patch("provider.subprocess.run")
    def test_key_never_on_command_line(self,run,which):
        which.return_value = "secret-tool"
        run.return_value.returncode = 0
        client = Client("https://example.invalid/v1","vision","test-key",Secrets())
        self.assertTrue(client.stored)
        self.assertEqual(run.call_args.kwargs["input"],"test-key")
        self.assertNotIn("test-key",str(run.call_args.args))

    def test_url(self,_):
        with self.assertRaises(Pause):
            Client("http://elsewhere.example","x","",Secrets())
