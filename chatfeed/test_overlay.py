import time
import unittest
from chat_overlay import parse,apply,View,cairo,demo


class OverlayTests(unittest.TestCase):
    def setUp(self):
        self.view=View("DemoChannel")

    def receive(self,raw):
        apply(self.view,parse(raw))

    def test_tags(self):
        raw=r"@id=42;color=#010101;badges=moderator/1;display-name=Max;reply-parent-user-login=demochannel;reply-parent-msg-body=ты\sгде? :max!a PRIVMSG #demochannel :в чате"
        self.receive(raw)
        self.receive(raw)
        msg,=self.view.messages
        self.assertTrue(msg.mention)
        self.assertEqual(msg.role,"МОД")
        self.assertIn("ты где?",msg.reply)
        self.assertEqual(msg.ttl,60)
        self.receive("@target-msg-id=42 :tmi.twitch.tv CLEARMSG #demochannel :в чате")
        self.assertFalse(self.view.messages)

    def test_moderation(self):
        self.receive(":a!a PRIVMSG #demochannel :@DemoChannel привет")
        self.receive(":b!b PRIVMSG #demochannel :demochannel2026")
        self.assertTrue(self.view.messages[0].mention)
        self.assertFalse(self.view.messages[1].mention)
        self.receive(":tmi.twitch.tv CLEARCHAT #demochannel :a")
        self.assertEqual(self.view.messages[0].login,"b")
        self.receive(":tmi.twitch.tv CLEARCHAT #demochannel")
        self.assertFalse(self.view.messages)

    def test_sizes(self):
        for compact in [True,False]:
            self.view=View("DemoChannel",compact)
            demo(self.view)
            for i in range(30):
                self.receive("@first-msg=1 :very_long_twitch_username!a PRIVMSG #demochannel :"+"Ж"*500)
            self.assertEqual(len(self.view.messages),5 if compact else 8)
            self.assertEqual(self.view.messages[-1].role,'ВПЕРВЫЕ')
            c=cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32,self.view.width,545))
            self.assertLessEqual(self.view.draw(c,time.monotonic()+1,545),551)
            self.assertEqual(self.view.draw(c,time.monotonic()+65,545),self.view.header+6)

    def test_status(self):
        apply(self.view,('HUD','','',dict(live=True,mic_muted=False,viewers=17)))
        self.assertEqual((self.view.live,self.view.muted,self.view.viewers),(True,False,17))
        apply(self.view,('HUD','','',dict(live=True,stale=True)))
        self.assertIsNone(self.view.live)
