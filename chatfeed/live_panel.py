"""GTK control panel for OBS, TikTok LIVE Center and Chatfeed."""
import sys
import base64
import os
import subprocess
from pathlib import Path

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango

from live_obs import OBS
import preferences as prefs

CHAT = str(Path(__file__).with_name('chat_overlay.py'))
CENTER = 'https://livecenter.tiktok.com/activity/obs_onboarding'
STYLE = b"""
window, headerbar {background:#111319;color:#f5f6fa; box-shadow:none;}
headerbar {border-bottom:1px solid #2a2d37; min-height:50px;}
label {font-family:"Open Sans",sans-serif; font-size:14px;}
.brand {font-weight:800;font-size:18px;}
.section {font-size:12px;letter-spacing:1px;font-weight:bold;color:#adb3c5;}
.caption {font-size:13px;color:#b1b6c7;}
.hot {color:#ff6382;font-weight:bold;}
.ready {color:#57e0cc;font-weight:bold;}
.card {background:#1b1e27;border-radius:14px;}
.preview {background:#0b0c10;border-radius:10px;}
button {background:#2a2e3a;color:#f5f6fa;border:1px solid #383d4b;
        border-radius:9px;padding:7px 12px;min-height:24px;box-shadow:none;}
button:hover {background:#393e4f;}
button:disabled {opacity:.46;}
button label {font-size:13px;font-weight:600;}
button.primary {background:#e93560;color:white;border-color:#ec4970;}
button.primary:hover {background:#fa476f;}
button.active {background:#133633;color:#73ebdb;border-color:#278d81;}
button.muted {background:#41202d;color:#ff89a1;border-color:#8a394e;}
"""


def style(w, name, on=True):
    ctx = w.get_style_context()
    (ctx.add_class if on else ctx.remove_class)(name)
    return w


def box(vertical=True, gap=10):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL,
                   spacing=gap)


def label(value, cls='caption'):
    w = Gtk.Label(label=value, xalign=0)
    return style(w, cls)


def button(title, action, cls=None):
    w = Gtk.Button(label=title)
    w.connect('clicked', lambda _: action())
    if cls:
        style(w, cls)
    return w


def add(parent, widget, expand=False):
    parent.pack_start(widget, expand, True, 0)
    return widget


def launch(*args):
    subprocess.Popen(args, start_new_session=True, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)


class Panel(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title='TikTok LIVE · Панель эфира')
        self.set_icon_name('video-display')
        provider = Gtk.CssProvider()
        provider.load_from_data(STYLE)
        Gtk.StyleContext.add_provider_for_screen(self.get_screen(),provider,600)
        self.obs = OBS(lambda state: GLib.idle_add(self.render, state))
        self.scenes = {}
        self.inputs = {}
        self.picture = None
        header = Gtk.HeaderBar(show_close_button=True)
        self.set_titlebar(header)
        header.pack_start(Gtk.Image.new_from_icon_name('video-display', Gtk.IconSize.LARGE_TOOLBAR))
        header.pack_start(label('TikTok LIVE', 'brand'))
        self.state = label('Подключение к OBS')
        header.pack_end(self.state)

        root = box(False, 18)
        root.set_border_width(18)
        self.add(root)
        left = add(root, box(True, 14), True)
        top = add(left, box(False))
        add(top, label('ПРЕДПРОСМОТР OBS', 'section'), True)
        self.current = add(top, label(''))
        self.current.set_max_width_chars(26)
        self.current.set_ellipsize(Pango.EllipsizeMode.END)
        self.preview = add(left, style(Gtk.DrawingArea(), 'preview'), True)
        self.preview.set_size_request(510, 290)
        self.preview.connect('draw', self.draw)
        add(left, label('СЦЕНЫ', 'section'))
        self.scene_box = add(left, Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,
                                               max_children_per_line=4, homogeneous=True))
        add(left, label('ЗВУК', 'section'))
        sound = add(left, box(False))
        self.audio = {}
        for key, name in [('mic1','Микрофон'),('desktop1','Звук ПК')]:
            self.audio[key] = (name, add(sound, button(name, lambda k=key:self.mute(k)), True))

        right = add(root,style(box(True, 13), 'card'))
        right.set_border_width(16)
        right.set_size_request(262, -1)
        add(right, label('ЭФИР', 'section'))
        add(right, button('Открыть LIVE Center', lambda:launch(
            '/usr/bin/google-chrome-stable','--app='+CENTER), 'primary'))
        info = add(right,label('Войди в TikTok, задай название эфира и подключи OBS. Чат и статистика доступны в LIVE Center.'))
        info.set_line_wrap(True)
        info.set_max_width_chars(29)
        self.open_obs = add(right,button('Запустить OBS',self.start_obs))
        add(right, Gtk.Separator())
        add(right, label('ЧАТ ПОВЕРХ ИГРЫ','section'))
        self.handle = add(right,label(''))
        self.chat = add(right,button('Открыть чат',self.toggle_chat))
        add(right,button('Настройки чата',lambda:launch(sys.executable, str(Path(__file__).with_name('settings.py')))))
        add(right,Gtk.Box(),True)
        self.render(None)
        self.chat_status()
        self.show_all()
        timer = GLib.timeout_add_seconds(1, self.chat_status)
        self.connect('destroy',lambda *_:GLib.source_remove(timer))
        self.obs.start()

    def start_obs(self):
        self.open_obs.set_sensitive(False)
        launch('/usr/bin/obs')

    def chat_status(self):
        handle = prefs.load()['channel']
        self.handle.set_text('@'+handle if handle else 'Укажи ник для подключения')
        running = prefs.running(handle)
        self.chat.set_label('Закрыть чат' if running else 'Открыть чат' if handle else 'Указать ник')
        style(self.chat,'active',running)
        return True

    def toggle_chat(self):
        if prefs.running(prefs.load()['channel']):
            launch(sys.executable, CHAT, '--stop')
        else:
            launch(sys.executable, CHAT)

    def mute(self, key):
        if key in self.inputs:
            name, muted = self.inputs[key]
            self.obs.send('SetInputMute',inputName=name,inputMuted=not muted)

    def draw(self, area, ctx):
        w,h = area.get_allocated_width(),area.get_allocated_height()
        Gtk.render_background(area.get_style_context(),ctx,0,0,w,h)
        if self.picture:
            pw,ph = self.picture.get_width(),self.picture.get_height()
            zoom = min(w/pw,h/ph)
            ctx.translate((w-pw*zoom)/2,(h-ph*zoom)/2)
            ctx.scale(zoom,zoom)
            Gdk.cairo_set_source_pixbuf(ctx,self.picture,0,0)
            ctx.paint()
        else:
            hint = 'Нет кадра' if self.scenes else 'Здесь появится кадр из OBS'
            layout = area.create_pango_layout(hint)
            tw,th = layout.get_pixel_size()
            Gtk.render_layout(area.get_style_context(),ctx,(w-tw)/2,(h-th)/2,layout)

    def render(self, data):
        active, names, stream, self.inputs, frame = ('',[],{}, {},None)
        if isinstance(data,tuple):
            active,names,stream,self.inputs,frame = data
            duration = int(stream.get('outputDuration',0)//1000)
            status = 'OBS подключена'
            if stream['outputActive']:
                status = f'●  OBS LIVE   {duration//3600:02}:{duration//60%60:02}:{duration%60:02}'
        else:
            status = data or 'Нет связи с OBS'
        self.state.set_text(status)
        style(self.state,'hot',bool(stream.get('outputActive')))
        style(self.state,'ready',bool(stream) and not stream['outputActive'])
        running = bool(stream) or subprocess.run(
            ['/usr/bin/pgrep','-u',str(os.getuid()),'-x','obs'],
            stdout=subprocess.DEVNULL).returncode == 0
        self.open_obs.set_sensitive(not running)
        self.open_obs.set_label('OBS подключена' if stream else
                                'Ожидание WebSocket' if running else 'Запустить OBS')
        self.current.set_text(active)
        if names != list(self.scenes):
            for child in self.scene_box.get_children():
                child.destroy()
            self.scenes.clear()
            for name in names:
                w = button(name,lambda n=name:self.obs.send('SetCurrentProgramScene',sceneName=n))
                w.get_child().set_max_width_chars(15)
                w.get_child().set_ellipsize(Pango.EllipsizeMode.END)
                self.scenes[name] = w
                self.scene_box.add(w)
            self.scene_box.show_all()
        for name,w in self.scenes.items():
            style(w,'active',name==active)
        for key,(title,w) in self.audio.items():
            muted = self.inputs.get(key,(None,None))[1]
            w.set_sensitive(muted is not None)
            w.set_label(title + ('' if muted is None else ' · выкл' if muted else ' · вкл'))
            style(w,'muted',muted is True)
        self.picture = None
        if frame:
            try:
                loader = GdkPixbuf.PixbufLoader()
                loader.write(base64.b64decode(frame.partition(',')[2]))
                loader.close()
                self.picture = loader.get_pixbuf()
            except (GLib.Error, ValueError):
                pass
        self.preview.queue_draw()
        return False

def activate(app):
    window = app.get_active_window() or Panel(app)
    window.present()


if __name__ == '__main__':
    app = Gtk.Application(application_id='io.chatfeed.LivePanel')
    app.connect('activate',activate)
    app.run()
