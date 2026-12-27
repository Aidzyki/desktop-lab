from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch, MagicMock
import time

import preferences as prefs
from settings import Settings, scene, cairo, Gtk, CSS
from chat_view import View, demo
from chat_overlay import Overlay


class PreferencesTests(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        f=patch.object(prefs,'FILE',Path(tmp.name)/'config/settings.json')
        f.start()
        self.addCleanup(f.stop)

    def test_file(self):
        self.assertEqual(prefs.load(),prefs.DEFAULT)
        prefs.save(dict(channel='MyChat',position='br',width=430,stats=False))
        v=prefs.revision()
        self.assertEqual(prefs.load()['channel'],'MyChat')
        prefs.save(dict(prefs.load(),width=2000,font=-5,opacity=4))
        self.assertNotEqual(prefs.revision(),v)
        self.assertEqual(prefs.load()['width'],520)
        self.assertEqual(prefs.load()['font'],12)
        self.assertFalse(prefs.load()['stats'])
        prefs.FILE.write_text('invalid')
        self.assertEqual(prefs.load(),prefs.DEFAULT)
        self.assertFalse(prefs.valid_channel('a b'))

    def test_live_change(self):
        obj=MagicMock()
        obj.view=View('MyChat')
        demo(obj.view)
        prefs.save(dict(position='br',width=500,seconds=10,mention_seconds=85,compact=True))
        Overlay.reload_view(obj)
        view=obj.view
        self.assertTrue(view.compact)
        self.assertEqual(view.width,448)
        self.assertEqual(view.ttl(view.messages[0]),10)
        self.assertEqual(view.ttl(view.messages[2]),85)
        self.assertEqual(view.channel,'MyChat')
        self.assertEqual(view.viewers,128)
        self.assertEqual(view.cfg['position'],'br')
        obj.place_view.assert_called_once()

    def test_preview(self):
        Gtk.CssProvider().load_from_data(CSS)
        buf=cairo.ImageSurface(cairo.FORMAT_ARGB32,435,480)
        for pos in prefs.POSITIONS:
            for compact in (False,True):
                data=dict(prefs.DEFAULT,position=pos,compact=compact,font=24,
                          margin=100,width=320,stats=False,opacity=20)
                self.assertGreater(scene(cairo.Context(buf),435,480,data,compact),0)

    @patch('settings.launch')
    @patch('preferences.running',return_value=True)
    def test_switch(self,active,launch):
        window=MagicMock()
        window.saved=prefs.DEFAULT.copy()
        window.data=dict(window.saved,channel="OtherChannel")
        self.assertTrue(Settings.commit(window))
        self.assertEqual(prefs.load()['channel'],"OtherChannel")
        self.assertEqual(launch.call_count,2)
        launch.assert_any_call('DemoChannel',stop=True)
        launch.assert_any_call('OtherChannel')

    def test_validation(self):
        obj=MagicMock()
        obj.resetting=False
        obj.data=prefs.DEFAULT.copy()
        obj.saved=prefs.DEFAULT.copy()
        obj.corners={}
        Settings.change(obj,'font',18)
        obj.apply_btn.set_sensitive.assert_called_with(True)
        Settings.change(obj,'channel','')
        obj.apply_btn.set_sensitive.assert_called_with(False)
        self.assertFalse(Settings.commit(obj))
        self.assertIsNone(prefs.revision())
