#!/usr/bin/env python3
"""Click-through Twitch or TikTok chat for Hyprland."""
import preferences as prefs
import argparse
import fcntl
import json
import os
import queue
import re
import signal
import socket
import ssl
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

from chat_view import View, Message, tint, demo, preview, cairo, gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import GLib, Gtk, GtkLayerShell as Layer

HOST = "irc.chat.twitch.tv"
ESCAPES = {'s':' ', ':':';', '\\':'\\', 'n':' ', 'r':' '}


def parse(line):
    tags = {}
    if line.startswith('@'):
        raw, _, line = line.partition(' ')
        for pair in raw[1:].split(';'):
            k, _, v = pair.partition('=')
            tags[k] = re.sub(r'\\(.)',lambda m: ESCAPES.get(m[1],m[1]),v)
    prefix = ''
    if line.startswith(':'):
        prefix, _, line = line[1:].partition(' ')
    command, _, text = line.partition(' :')
    return command.partition(' ')[0], prefix.split('!')[0], text, tags


def message(login, text, tags, channel):
    color = tint(login,tags.get('color',''))
    badges = {b.split('/')[0] for b in tags.get('badges','').split(',')}
    role = next((label for key,label in [('broadcaster','АВТОР'),('moderator','МОД'),
                 ('vip','VIP'),('subscriber','САБ'),('founder','САБ')] if key in badges),'')
    if tags.get('first-msg')=='1':
        role='ВПЕРВЫЕ'
    reply_to=tags.get('reply-parent-user-login','')
    reply=''
    if reply_to:
        target=tags.get('reply-parent-display-name') or reply_to
        reply=target+' · '+tags.get('reply-parent-msg-body','')
    mention = login.lower()!=channel and bool(reply_to.lower()==channel or
        re.search(r'(?<!\w)@?'+re.escape(channel)+r'(?!\w)',text,re.I))
    return Message(tags.get('display-name') or login,text,color,time.strftime('%H:%M'),
                   time.monotonic(),role,mention,reply,login.lower(),tags.get('id',''))


def apply(view, event):
    cmd,login,text,tags=event
    channel=view.channel.lower()
    if cmd=='STATUS':
        view.status=text
    elif cmd=='PRIVMSG' and text:
        view.status=''
        msg=message(login,text,tags,channel)
        if msg.mid and any(m.mid==msg.mid for m in view.messages):
            return
        view.messages.append(msg)
        view.messages=view.messages[-view.capacity:]
    elif cmd=='CLEARMSG':
        target=tags.get('target-msg-id')
        if target:
            view.messages=[m for m in view.messages if m.mid!=target]
    elif cmd=='CLEARCHAT':
        view.messages=[m for m in view.messages if text and m.login!=text.lower()]
    elif cmd=='HUD':
        view.live=tags.get('live') if not tags.get('stale') else None
        view.muted=tags.get('mic_muted')
        if 'viewers' in tags:
            view.viewers=tags['viewers']


def irc(channel, emit):
    delay=1
    ctx=ssl.create_default_context()
    while True:
        try:
            with socket.create_connection((HOST,6697),timeout=10) as raw:
                with ctx.wrap_socket(raw,server_hostname=HOST) as conn:
                    conn.settimeout(8)
                    conn.sendall(('CAP REQ :twitch.tv/tags twitch.tv/commands\r\n'
                                  f'NICK justinfan{os.getpid()}\r\nJOIN #{channel}\r\n').encode())
                    buf=b''
                    last=time.monotonic()
                    while True:
                        try:
                            chunk=conn.recv(8192)
                        except socket.timeout:
                            if time.monotonic()-last>330:
                                break
                            continue
                        if not chunk:
                            break
                        last=time.monotonic()
                        buf+=chunk
                        while b'\r\n' in buf:
                            line,buf=buf.split(b'\r\n',1)
                            if line.startswith(b'PING'):
                                conn.sendall(b'PONG'+line[4:]+b'\r\n')
                                continue
                            event=parse(line.decode(errors='replace'))
                            cmd=event[0]
                            if cmd in ('ROOMSTATE','366','JOIN','PRIVMSG'):
                                delay=1
                                if cmd!='PRIVMSG':
                                    emit(('STATUS','','',{}))
                            if cmd in ('PRIVMSG','CLEARMSG','CLEARCHAT'):
                                emit(event)
                            if cmd in ('RECONNECT','464'):
                                raise ConnectionError()
                        if len(buf)>65536:
                            raise ConnectionError()
        except OSError:
            pass
        emit(('STATUS','','Переподключение',{}))
        time.sleep(delay)
        delay=min(delay*2,30)


def telemetry(channel, emit):
    path=Path(os.getenv('XDG_RUNTIME_DIR',f'/run/user/{os.getuid()}'))/'streamhat/events.sock'
    try:
        cfg=json.loads((Path.home()/'.config/streamhat/config.json').read_text())
        primary=(cfg.get('twitch_login') or 'DemoChannel').lower()
    except (OSError,ValueError,AttributeError):
        primary='demochannel'
    next_check=0
    def fallback():
        nonlocal next_check
        if time.monotonic()<next_check:
            return
        next_check=time.monotonic()+25
        count=None
        try:
            req=urllib.request.Request('https://decapi.me/twitch/viewercount/'+channel,
                                       headers={'User-Agent':'chatfeed/2.0'})
            with urllib.request.urlopen(req,timeout=3) as r:
                value=r.read(100).decode().strip()
                if 'offline' in value.lower():
                    count=0
                elif value.isdigit():
                    count=int(value)
        except (OSError,ValueError):
            pass
        emit(('VIEWERS','','',{'viewers':count}))
    while True:
        try:
            with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as s:
                s.settimeout(18)
                s.connect(str(path))
                with s.makefile('rb') as f:
                    while packet:=f.readline(16384):
                        data=json.loads(packet)
                        if not isinstance(data,dict):
                            break
                        if channel!=primary:
                            data.pop('viewers',None)
                            fallback()
                        emit(('HUD','','',data))
        except (OSError,ValueError):
            pass
        emit(('HUD','','',{}))
        fallback()
        time.sleep(5)


class Overlay(Gtk.Window):
    def __init__(self, view, example, control=None):
        self.control=control
        super().__init__()
        self.view=view
        self.set_title('chatfeed-overlay')
        self.set_app_paintable(True)
        self.set_decorated(False)
        self.set_accept_focus(False)
        self.set_focus_on_map(False)
        Layer.init_for_window(self)
        Layer.set_namespace(self,'chatfeed-overlay')
        Layer.set_layer(self,Layer.Layer.OVERLAY)
        Layer.set_keyboard_mode(self,Layer.KeyboardMode.NONE)
        Layer.set_exclusive_zone(self,0)
        self.revision=prefs.revision()
        visual=self.get_screen().get_rgba_visual()
        if visual:
            self.set_visual(visual)
        self.place_view()
        self.connect('realize',self.transparent)
        self.connect('size-allocate',self.transparent)
        self.connect('draw',self.draw)
        self.connect('destroy',Gtk.main_quit)
        self.inbox=queue.Queue(maxsize=128)
        self.active=False
        self.show_all()
        if example:
            demo(view)
            self.queue_draw()
            GLib.timeout_add_seconds(18,Gtk.main_quit)
        elif prefs.TIKTOK:
            self.reader=None
            self.connect('destroy',self.stop_reader)
            self.start_reader()
        else:
            for fn in (irc,telemetry):
                threading.Thread(target=fn,args=(view.channel.lower(),self.emit_event),daemon=True).start()
        GLib.timeout_add(250,self.expire)

    def start_reader(self):
        self.view.status='Загрузка TikTokLive'
        self.queue_draw()
        script=Path(__file__).with_name('tiktok_reader.py')
        try:
            self.reader=subprocess.Popen(
                ['/usr/bin/uv','run','--no-project','--python','3.12','--with',
                 'TikTokLive==7.0.1','python',str(script),self.view.channel.lower()],
                stdout=subprocess.PIPE, start_new_session=True)
        except OSError:
            self.view.status='Ошибка запуска uv'
            self.queue_draw()
            return False
        threading.Thread(target=self.events_from_reader,args=(self.reader,),daemon=True).start()
        return False

    def events_from_reader(self,reader):
        with reader.stdout as stream:
            for line in stream:
                try:
                    event=json.loads(line)
                except ValueError:
                    continue
                if isinstance(event,list) and len(event)==4 and isinstance(event[3],dict):
                    self.emit_event(event)
        reader.wait()
        GLib.idle_add(self.reader_exited,reader)

    def reader_exited(self,reader):
        if reader is self.reader:
            self.reader=None
            self.view.status='Ошибка запуска · 60 с'
            self.queue_draw()
            GLib.timeout_add_seconds(60,self.start_reader)
        return False

    def stop_reader(self,*_):
        if self.reader and self.reader.poll() is None:
            try:
                os.killpg(self.reader.pid,signal.SIGTERM)
            except ProcessLookupError:
                pass
        self.reader=None

    def place_view(self):
        view=self.view
        self.limit=420 if view.compact else 545
        for edge,key in zip((Layer.Edge.TOP,Layer.Edge.BOTTOM,Layer.Edge.LEFT,Layer.Edge.RIGHT),'tblr'):
            anchor=key in view.cfg['position']
            Layer.set_anchor(self,edge,anchor)
            Layer.set_margin(self,edge,view.cfg['margin'] if anchor else 0)
        self.set_size_request(view.width,self.limit)
        self.resize(view.width,self.limit)

    def reload_view(self,compact=None):
        cfg=prefs.load()
        new=View(self.view.channel,cfg['compact'] if compact is None else compact,cfg)
        for k in ('status','viewers','live','muted'):
            setattr(new,k,getattr(self.view,k))
        new.messages=self.view.messages[-new.capacity:]
        self.view=new
        self.place_view()
        self.queue_draw()

    def transparent(self,*_):
        if self.get_window():
            self.get_window().input_shape_combine_region(cairo.Region(),0,0)

    def draw(self,win,c):
        c.set_operator(cairo.OPERATOR_CLEAR)
        c.paint()
        c.set_operator(cairo.OPERATOR_OVER)
        self.view.draw(c,time.monotonic(),self.limit)
        return True

    def emit_event(self,event):
        self.inbox.put(event)
        GLib.idle_add(self.drain)

    def drain(self):
        redraw=False
        while not self.inbox.empty():
            event=self.inbox.get_nowait()
            if event[0]=='VIEWERS':
                self.view.viewers=event[3]['viewers']
            else:
                apply(self.view,event)
            redraw=True
        if redraw:
            self.queue_draw()
            self.animate()
        return False

    def animate(self):
        if self.view.cfg['animations'] and not self.active:
            self.active=True
            GLib.timeout_add(33,self.frame)

    def frame(self):
        now=time.monotonic()
        self.active=any(now-m.born<.18 or self.view.ttl(m)-.65<now-m.born<self.view.ttl(m) for m in self.view.messages)
        self.queue_draw()
        return self.active

    def expire(self):
        revision=prefs.revision()
        if self.control and revision!=self.revision:
            self.revision=revision
            self.reload_view()
        if self.control and self.control.exists():
            try:
                mode=self.control.read_text().strip()
                self.control.unlink(missing_ok=True)
            except OSError:
                mode=''
            if mode=='stop':
                self.destroy()
                return False
            if mode in ('compact','normal'):
                self.reload_view(mode=='compact')
        now=time.monotonic()
        messages=self.view.messages
        if any(now-m.born>=self.view.ttl(m) for m in messages):
            self.view.messages=[m for m in messages if now-m.born<self.view.ttl(m)]
            self.queue_draw()
        if any(now-m.born>=self.view.ttl(m)-.65 for m in self.view.messages):
            self.animate()
        return True


if __name__=='__main__':
    cfg=prefs.load()
    parser=argparse.ArgumentParser()
    parser.add_argument('channel',nargs='?',default=cfg['channel'])
    parser.add_argument('--compact',action='store_true')
    parser.add_argument('--stop',action='store_true')
    parser.add_argument('--demo',action='store_true')
    parser.add_argument('--preview',metavar='PNG')
    args=parser.parse_args()
    args.compact=args.compact or cfg["compact"]
    if prefs.TIKTOK:
        args.channel=args.channel.removeprefix('@')
        if not args.channel and (args.demo or args.preview):
            args.channel='TikTok'
        if not args.channel and args.stop:
            raise SystemExit
        if not args.channel:
            os.execl('/usr/bin/python3','python3',str(Path(__file__).with_name('settings.py')))
    if not prefs.valid_channel(args.channel):
        parser.error('Укажи ник TikTok' if prefs.TIKTOK else 'Укажи логин Twitch без #')
    if args.preview:
        preview(args.preview,args.compact,dict(cfg,channel=args.channel))
    else:
        # Each channel has a single layer. Repeated launches select its size.
        control=None
        if not args.demo:
            runtime=Path(os.getenv('XDG_RUNTIME_DIR',f'/run/user/{os.getuid()}'))
            base=prefs.PREFIX+args.channel.lower()
            control=runtime/(base+'.request')
            lock=(runtime/(base+'.lock')).open('a')
            try:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                tmp=runtime/(base+'.'+str(os.getpid()))
                tmp.write_text('stop' if args.stop else 'compact' if args.compact else 'normal')
                tmp.replace(control)
                raise SystemExit
            if args.stop:
                raise SystemExit
            control.unlink(missing_ok=True)
        window=Overlay(View(args.channel,args.compact,cfg),args.demo,control)
        if prefs.TIKTOK and not args.demo:
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT,signal.SIGTERM,window.destroy)
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT,signal.SIGINT,window.destroy)
        Gtk.main()
