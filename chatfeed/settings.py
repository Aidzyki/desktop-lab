#!/usr/bin/env python3
import math
import random
import subprocess
import sys
import time
from pathlib import Path

import preferences as prefs
from chat_view import View, demo, cairo, gi, ink, dot

gi.require_version('Gtk','3.0')
from gi.repository import Gtk, Gdk, GLib, Pango

CSS=b"""
window, headerbar {background-image:none;background-color:#13141e;color:#f4f4ff;}
headerbar {border-bottom:1px solid #2c2e3f;box-shadow:none;min-height:54px;}
label, entry, button {font-family:"Open Sans",sans-serif;font-size:14px;color:#f4f4ff;}
.title {font-weight:bold;font-size:18px;}
.section {font-size:12px;font-weight:bold;letter-spacing:1.3px;color:#afa4ff;}
.subtle {color:#aaaec5;font-size:13px;}
.success {color:#72e4b0;font-size:13px;}
.warn {color:#ffb08c;font-size:13px;}
button, entry {background-image:none;background-color:#232536;min-height:31px;
 border:1px solid #383b52;border-radius:9px;box-shadow:none;text-shadow:none;padding:2px 12px;}
button label {font-size:13px;font-weight:600;}
button:hover {background-color:#30334b;}
button:checked,button.selected {background-color:#352e59;border-color:#8773f2;}
button:checked label,button.selected label {color:#ddd6ff;}
button.primary {background-color:#775be3;border-color:#967cff;padding:4px 21px;}
button.primary:hover {background-color:#8a70ef;}
button.flat {background-color:transparent;border-color:transparent;}
button.flat:hover {background-color:#27283c;}
entry:focus {border-color:#9379ff;}
switch {background-image:none;background-color:#35374b;border:0;min-height:24px;min-width:44px;}
switch:checked {background-color:#8266ee;}
switch slider {background-image:none;background-color:#f7f7ff;min-width:18px;min-height:18px;margin:3px;border:0;}
scale {padding:8px;}
scale trough,scale highlight {min-height:5px;border:0;background-color:#36394e;}
scale highlight {background-color:#927bfe;}
scale slider {min-width:14px;min-height:14px;margin:-5px;background-image:none;background-color:#ebe7ff;border:0;}
.value {font-size:13px;font-weight:600;color:#c6bcff;}
separator {background-color:#303144;min-width:1px;min-height:1px;}
.footer {background-color:#191a26;}
.preview {background-color:#191b29;}
"""

def scene(c,w,h,settings,light=False):
    # A contrasting landscape lets you judge the transparency over a game.
    c.save()
    grad=cairo.LinearGradient(0,0,w*.25,h)
    colors=('#5789c6','#ffd5a0','#c081a9') if light else ('#171936','#674f98','#f69590')
    for t,col in zip((0,.55,1),colors):
        grad.add_color_stop_rgb(t,*(v/255 for v in bytes.fromhex(col[1:])))
    c.set_source(grad)
    c.paint()
    rnd=random.Random(41)
    if not light:
        for _ in range(100):
            dot(c,rnd.random()*w,rnd.random()*h*.58,rnd.random()+.3,'#ffffff',rnd.uniform(.25,.75))
    for r,a in [(92,.06),(67,.12),(43,.95)]:
        dot(c,w*.75,h*.42,r,'#ffebc7',a)
    for j,col in enumerate(('#835983','#58466f','#393359','#22233e','#121729')):
        base=h*(.58+j*.105)
        c.move_to(0,h)
        for x in range(0,int(w)+10,8):
            y=base+h*(.09*math.sin(x*.012+j*2)+.03*math.cos(x*.033+2*j))+rnd.uniform(-4,4)
            c.line_to(x,y)
        c.line_to(w,h)
        ink(c,col,.78 if light else .94)
        c.fill()
    v=View(settings['channel'],settings['compact'],settings)
    demo(v)
    now=time.monotonic()
    for msg in v.messages:
        msg.born=now-1
    limit=420 if v.compact else 545
    pad=settings['margin']
    zoom=min(1,(w-8)/(v.width+2*pad),(h-8)/(limit+2*pad))
    x=pad*zoom if 'l' in settings['position'] else w-(v.width+pad)*zoom
    y=pad*zoom if 't' in settings['position'] else h-(limit+pad)*zoom
    c.translate(x,y)
    c.scale(zoom,zoom)
    v.draw(c,now,limit)
    c.restore()
    return round(zoom*100)


def style(widget,name):
    widget.get_style_context().add_class(name)
    return widget


def text(s,cls=None):
    obj=Gtk.Label(label=s,xalign=0)
    return style(obj,cls) if cls else obj


def row(space=10):
    return Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=space)


def column(space=10):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=space)


def put(parent,widget,expand=False):
    parent.pack_start(widget,expand,expand,0)
    return widget


def button(name,action,cls=None):
    btn=Gtk.Button.new_with_label(name)
    if cls:
        style(btn,cls)
    btn.connect('clicked',lambda _:action())
    return btn


def launch(channel,stop=False):
    cmd=[sys.executable,str(Path(__file__).with_name('chat_overlay.py')),channel]
    if stop:
        cmd.append('--stop')
    subprocess.Popen(cmd,start_new_session=True)


class Settings(Gtk.ApplicationWindow):
    def __init__(self,app):
        title='Chatfeed · TikTok' if prefs.TIKTOK else 'Chatfeed'
        super().__init__(application=app,title=title+' · Настройки')
        self.set_icon_name('chatfeed')
        self.set_default_size(978,676)
        self.set_position(Gtk.WindowPosition.CENTER)
        provider=Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(self.get_screen(),provider,Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.saved=prefs.load()
        self.data=self.saved.copy()
        self.inputs={}
        self.resetting=True
        self.active_page=0
        self.header=Gtk.HeaderBar(show_close_button=True)
        self.set_titlebar(self.header)
        self.header.pack_start(Gtk.Image.new_from_icon_name('chatfeed',Gtk.IconSize.LARGE_TOOLBAR))
        self.header.pack_start(text(title,'title'))
        self.state=text('','subtle')
        self.header.pack_end(self.state)
        root=column(0)
        self.add(root)
        body=put(root,row(0),True)
        pane=put(body,column(14))
        pane.set_border_width(22)
        pane.set_size_request(410,-1)
        put(pane,text('НИК В TIKTOK' if prefs.TIKTOK else 'КАНАЛ TWITCH','section'))
        self.channel=put(pane,Gtk.Entry())
        self.channel.set_max_length(26)
        self.channel.set_placeholder_text('@ник' if prefs.TIKTOK else 'Логин канала')
        self.channel.set_text(self.data['channel'])
        prefix='@' if prefs.TIKTOK else '#'
        self.channel.connect('changed',lambda w:self.change('channel',w.get_text().strip().removeprefix(prefix)))
        tabs=put(pane,row(5))
        self.stack=put(pane,Gtk.Stack(),True)
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.tabs=[]
        self.pages=[]
        for i,name in enumerate(['Вид','Сообщения','Экран']):
            self.tabs.append(put(tabs,button(name,lambda i=i:self.select(i)),True))
            page=column(11)
            self.stack.add_named(page,str(i))
            self.pages.append(page)
        a,b,d=self.pages
        self.toggle(a,'compact','Компактный режим')
        self.slider(a,'width','Ширина','пкс')
        self.slider(a,'font','Размер текста','пкс')
        self.slider(a,'opacity','Плотность фона','%')
        self.toggle(a,'avatars','Аватары с инициалами')
        self.toggle(a,'animations','Плавное появление')
        bar=put(a,row())
        put(bar,text('Цвет значка'),True)
        color=put(bar,Gtk.ColorButton())
        color.set_title('Цвет значка чата')
        color.connect('color-set',self.color_changed)
        self.inputs['accent']=color
        self.slider(b,'count','Лимит сообщений','')
        self.slider(b,'seconds','На экране','с')
        self.toggle(b,'highlight','Выделять обращения ко мне')
        self.slider(b,'mention_seconds','Обращения','с')
        self.toggle(b,'timestamps','Время сообщения')
        self.toggle(b,'roles','Метка автора' if prefs.TIKTOK else 'Роли и первые сообщения')
        if not prefs.TIKTOK:
            self.toggle(b,'replies','Цитаты в ответах')
        put(d,text('ПОЛОЖЕНИЕ ЧАТА','section'))
        self.corners={}
        for keys,names in [(('tl','tr'),('↖  Слева сверху','Справа сверху  ↗')),
                           (('bl','br'),('↙  Слева снизу','Справа снизу  ↘'))]:
            bar=put(d,row(6))
            bar.set_homogeneous(True)
            for key,name in zip(keys,names):
                self.corners[key]=put(bar,button(name,lambda k=key:self.change('position',k)),True)
        self.slider(d,'margin','Отступ от края','пкс')
        self.toggle(d,'stats','Зрители и эфир' if prefs.TIKTOK else 'Зрители, эфир и микрофон')
        hint=put(d,text('Чат пропускает клики в игру. В компактном режиме видны до пяти сообщений без аватаров и цитат.','subtle'))
        hint.set_line_wrap(True)
        if prefs.TIKTOK:
            hint.set_text('Чат пропускает клики в игру. При первом запуске потребуется интернет для загрузки TikTokLive.')
        hint.set_max_width_chars(38)
        put(body,Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        aside=put(body,style(column(12),'preview'),True)
        aside.set_border_width(16)
        bar=put(aside,row())
        put(bar,text('ПРЕДПРОСМОТР','section'),True)
        self.scale=put(bar,text('','subtle'))
        self.light=put(bar,Gtk.ToggleButton(label='Светлый фон'))
        self.canvas=put(aside,Gtk.DrawingArea(),True)
        self.canvas.set_size_request(340,310)
        self.canvas.connect('draw',self.draw_preview)
        self.light.connect('toggled',lambda _:self.canvas.queue_draw())
        put(root,Gtk.Separator())
        footer=put(root,style(row(8),'footer'))
        footer.set_border_width(14)
        put(footer,button('Сбросить',lambda:self.populate(prefs.DEFAULT),'flat'))
        self.info=put(footer,text('','subtle'),True)
        self.info.set_ellipsize(Pango.EllipsizeMode.END)
        self.info.set_max_width_chars(36)
        self.run_button=put(footer,button('Открыть чат',self.run_chat))
        self.apply_btn=put(footer,button('Применить',self.commit,'primary'))
        self.connect('delete-event',self.before_close)
        self.select(0)
        self.populate(self.saved)
        self.show_all()
        self.select(0)
        self.status()
        self.timer=GLib.timeout_add(800,self.status)
        self.connect('destroy',lambda *_:GLib.source_remove(self.timer))

    def slider(self,page,key,title,unit):
        bar=put(page,row(6))
        bar.set_size_request(-1,36)
        name=put(bar,text(title))
        name.set_size_request(126,-1)
        scale=put(bar,Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL,*prefs.LIMITS[key],1),True)
        scale.set_draw_value(False)
        value=put(bar,text('','value'))
        value.set_size_request(65,-1)
        value.set_xalign(1)
        def update(w):
            n=round(w.get_value())
            value.set_text(f'{n} {unit}'.strip())
            self.change(key,n)
        scale.connect('value-changed',update)
        self.inputs[key]=scale
        update(scale)

    def toggle(self,page,key,title):
        bar=put(page,row())
        bar.set_size_request(-1,34)
        put(bar,text(title),True)
        switch=put(bar,Gtk.Switch())
        switch.set_valign(Gtk.Align.CENTER)
        switch.connect('notify::active',lambda w,_:self.change(key,w.get_active()))
        self.inputs[key]=switch

    def color_changed(self,w):
        rgba=w.get_rgba()
        self.change('accent','#'+''.join(f'{round(v*255):02x}' for v in (rgba.red,rgba.green,rgba.blue)))

    def select(self,i):
        self.active_page=i
        self.stack.set_visible_child_name(str(i))
        for idx,btn in enumerate(self.tabs):
            self.mark(btn,idx==i)

    @staticmethod
    def mark(btn,on):
        ctx=btn.get_style_context()
        (ctx.add_class if on else ctx.remove_class)('selected')

    def populate(self,data):
        self.resetting=True
        self.data=data.copy()
        self.channel.set_text(data['channel'])
        for k,w in self.inputs.items():
            if k in prefs.LIMITS:
                w.set_value(data[k])
            elif k=='accent':
                color=Gdk.RGBA()
                color.parse(data[k])
                w.set_rgba(color)
            else:
                w.set_active(data[k])
        self.resetting=False
        self.change('position',data['position'])

    def change(self,key,value):
        if self.resetting:
            return
        self.data[key]=value
        for k,b in self.corners.items():
            self.mark(b,k==self.data['position'])
        for k in self.inputs.keys() & {'avatars','replies'}:
            self.inputs[k].set_sensitive(not self.data['compact'])
        self.inputs['mention_seconds'].set_sensitive(self.data['highlight'])
        ok=prefs.valid_channel(self.data['channel'])
        self.apply_btn.set_sensitive(ok and self.data!=self.saved)
        error='Укажи @ник TikTok без пробелов' if prefs.TIKTOK else 'Нужен логин Twitch без пробелов'
        self.info.set_text(('Есть изменения' if self.data!=self.saved else '') if ok else error)
        self.canvas.queue_draw()

    def draw_preview(self,area,c):
        zoom=scene(c,area.get_allocated_width(),area.get_allocated_height(),
                   prefs.clean(self.data),self.light.get_active())
        self.scale.set_text(f'{zoom}%')
        return True

    def status(self):
        active=prefs.running(self.saved['channel'])
        self.state.set_text('●  Чат открыт' if active else 'Чат закрыт')
        self.run_button.set_label('Закрыть чат' if active else 'Открыть чат')
        return True

    def commit(self,start=False):
        if not prefs.valid_channel(self.data['channel']):
            self.channel.grab_focus()
            return False
        old=self.saved['channel']
        try:
            prefs.save(self.data)
            self.saved=self.data.copy()
            if old.lower()!=self.data['channel'].lower() and prefs.running(old):
                launch(old,stop=True)
                start=True
            if start:
                launch(self.data['channel'])
            self.apply_btn.set_sensitive(False)
            self.info.set_text('Настройки сохранены')
            return True
        except OSError as error:
            self.info.set_text(str(error))
            return False

    def run_chat(self):
        if prefs.running(self.saved['channel']):
            launch(self.saved['channel'],stop=True)
        else:
            self.commit(start=True)

    def before_close(self,*_):
        if self.saved==self.data:
            return False
        dlg=Gtk.MessageDialog(transient_for=self,modal=True,text='Сохранить изменения?')
        dlg.add_buttons('Отмена',Gtk.ResponseType.CANCEL,'Не сохранять',Gtk.ResponseType.NO,
                        'Применить',Gtk.ResponseType.YES)
        result=dlg.run()
        dlg.destroy()
        if result==Gtk.ResponseType.YES:
            return not self.commit()
        return result!=Gtk.ResponseType.NO


if __name__=='__main__':
    app=Gtk.Application(application_id='io.chatfeed.TikTokSettings' if prefs.TIKTOK else 'io.chatfeed.Settings')
    def activate(app):
        window=app.get_active_window() or Settings(app)
        window.present()
    app.connect('activate',activate)
    sys.exit(app.run(sys.argv))
