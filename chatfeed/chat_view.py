"""One Cairo/Pango renderer for the Wayland layer and offline preview."""
import preferences as prefs
import math
import time
from dataclasses import dataclass
from zlib import crc32

import cairo
import gi
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo

PALETTE = ['#a89aff', '#6ee3ce', '#ff9eae', '#82c5ff', '#f7c078', '#f59ce0']
GREEN, GOLD, WHITE, MUTED = '#62e5ae', '#ffcb76', '#f5f5fc', '#acafc4'


def tint(name, color):
    if len(color) != 7 or not color.startswith('#'):
        return PALETTE[crc32(name.encode()) % len(PALETTE)]
    try:
        rgb = bytes.fromhex(color[1:])
        if len(rgb) == 3:
            # Keep dark Twitch names readable over a game.
            return '#' + ''.join(f'{round(x + (255-x)*0.46):02x}' for x in rgb)
    except ValueError:
        pass
    return PALETTE[0]


@dataclass
class Message:
    name: str
    text: str
    color: str
    stamp: str
    born: float
    role: str = ''
    mention: bool = False
    reply: str = ''
    login: str = ''
    mid: str = ''

    @property
    def ttl(self):
        return 60 if self.mention else 30


def ink(c, color, alpha=1):
    c.set_source_rgba(*(x / 255 for x in bytes.fromhex(color[1:])), alpha)


def box(c, x, y, width, height, r, color, alpha=1, border=None):
    c.new_sub_path()
    for i, (px, py) in enumerate(((x+width-r, y+r), (x+width-r, y+height-r),
                                   (x+r, y+height-r), (x+r, y+r))):
        c.arc(px, py, r, (i-1)*math.pi/2, i*math.pi/2)
    c.close_path()
    ink(c, color, alpha)
    if border:
        c.fill_preserve()
        ink(c, border, .42)
        c.set_line_width(1)
        c.stroke()
    else:
        c.fill()


def layout(c, text, size, weight='Regular', width=None, lines=1):
    l = PangoCairo.create_layout(c)
    desc = Pango.FontDescription('Open Sans ' + weight)
    desc.set_absolute_size(size*Pango.SCALE)
    l.set_font_description(desc)
    l.set_text(text, -1)
    if width is not None:
        l.set_width(int(width*Pango.SCALE))
        l.set_wrap(Pango.WrapMode.WORD_CHAR)
        l.set_ellipsize(Pango.EllipsizeMode.END)
        l.set_height(-lines)
    return l


def label(c, text, x, y, size, color=WHITE, weight='Regular', width=None, align=0):
    l = layout(c, text, size, weight, width)
    w,h = l.get_pixel_size()
    ink(c, color)
    c.move_to(round(x-w*align),round(y-h/2))
    PangoCairo.show_layout(c,l)
    return w


def dot(c, x, y, r, color, a=1):
    ink(c,color,a)
    c.arc(x,y,r,0,math.tau)
    c.fill()


def symbol(c,kind,x,y,color):
    c.save()
    c.translate(x,y)
    c.set_line_width(1.7)
    c.set_line_cap(cairo.LINE_CAP_ROUND)
    c.set_line_join(cairo.LINE_JOIN_ROUND)
    ink(c,color)
    if kind=='eye':
        c.move_to(-9,0)
        c.curve_to(-4,-8,4,-8,9,0)
        c.curve_to(4,8,-4,8,-9,0)
        c.stroke()
        dot(c,0,0,2.7,color)
    if kind=='chat':
        c.move_to(-8,-8)
        for pt in [(8,-8),(8,5),(0,5),(-5,9),(-5,5),(-8,5)]:
            c.line_to(*pt)
        c.close_path()
        c.stroke()
        for dx in [-3.5,0,3.5]:
            dot(c,dx,-1.5,1,color)
    if kind=='mic':
        box(c,-2.8,-8,5.6,10,2.8,color)
        ink(c,color)
        c.arc(0,-1,6,0,math.pi)
        c.move_to(0,5)
        c.line_to(0,8)
        c.stroke()
        if color!=GREEN:
            c.move_to(-8,-7)
            c.line_to(8,7)
            c.stroke()
    c.restore()


class View:
    def __init__(self, channel, compact=False, config=None):
        self.cfg=prefs.clean(config)
        self.channel, self.compact = channel, compact
        self.width = max(304,self.cfg["width"]-52) if compact else self.cfg["width"]
        self.header = 42 if compact else 50
        self.status = 'Подключение'
        self.viewers = self.muted = self.live = None
        self.messages = []

    @property
    def capacity(self):
        return min(self.cfg['count'],5 if self.compact else 12)

    def ttl(self,msg):
        return self.cfg['mention_seconds'] if msg.mention and self.cfg['highlight'] else self.cfg['seconds']

    def head(self,c):
        w,h=self.width,self.header
        y=h/2
        box(c,1,1,w-2,h-2,14,'#10101f',min(1,self.cfg['opacity']/100+.07),'#787393')
        box(c,12,y-14,28,28,9,self.cfg['accent'])
        symbol(c,'chat',26,y,WHITE)
        online=not self.status
        state=GREEN if online else GOLD
        dot(c,39,y+11,5.5,'#141525')
        dot(c,39,y+11,3.5,state)
        right=w-16
        if online and self.cfg["stats"]:
            count='—' if self.viewers is None else str(self.viewers)
            right-=label(c,count,right,y,14,WHITE,'SemiBold',align=1)
            symbol(c,'eye',right-15,y,MUTED)
            right-=35
            if self.muted is not None:
                box(c,right,y-8,1,16,0,'#47465c')
                symbol(c,'mic',right-20,y,'#ff788e' if self.muted else GREEN)
                right-=39
            if self.live:
                box(c,right-48,y-10,48,20,7,'#f65073',.18)
                label(c,'LIVE',right-24,y,11,'#ff8aa4','Bold',align=.5)
                right-=56
        elif not online:
            right-=label(c,self.status,right,y,12,GOLD,'SemiBold',align=1)
        title = '@'+(self.channel or 'TikTok') if prefs.TIKTOK else '#'+self.channel
        label(c,title,52,y,16,WHITE,'Bold',max(42,right-58))

    def measure(self,c,msg):
        body=layout(c,msg.text,self.cfg['font']-int(self.compact),'Regular',
                    self.width-(32 if self.compact or not self.cfg["avatars"] else 70),2 if self.compact else 4)
        return body,body.get_pixel_size()[1]+41+(19 if msg.reply and self.cfg["replies"] and not self.compact else 0)

    def card(self,c,msg,body,h):
        w=self.width
        color=msg.color
        avatars=not self.compact and self.cfg['avatars']
        x=53 if avatars else 16
        highlighted=msg.mention and self.cfg["highlight"]
        box(c,1,1,w-2,h-2,13,'#251c18' if highlighted else '#11121f',
            min(1,self.cfg["opacity"]/100+(.06 if highlighted else 0)),GOLD if highlighted else '#48485c')
        if highlighted:
            box(c,2,11,3,h-22,1.5,GOLD)
        if avatars:
            dot(c,27,27,16,color,.17)
            label(c,msg.name[:1].upper(),27,27,16,color,'Bold',align=.5)
        stamp=label(c,msg.stamp,w-15,20,11,MUTED,'SemiBold',align=1) if self.cfg['timestamps'] else 0
        role='ДЛЯ ТЕБЯ' if highlighted else msg.role if self.cfg["roles"] else ""
        badge=layout(c,role,10,'Bold').get_pixel_size()[0]+12 if role else 0
        nx=x+label(c,msg.name,x,19,14,color,'Bold',w-x-stamp-badge-36)
        if role:
            col=GOLD if highlighted else GREEN if role=='МОД' else '#c4acff'
            box(c,nx+8,11,badge,17,5,col,.14)
            label(c,role,nx+8+badge/2,19,10,col,'Bold',align=.5)
        y=31
        if msg.reply and self.cfg["replies"] and not self.compact:
            label(c,'↳ '+msg.reply,x,y+7,12,MUTED,'Regular',w-x-15)
            y+=19
        c.move_to(x,y)
        ink(c,WHITE)
        PangoCairo.show_layout(c,body)

    def draw(self,c,now,limit):
        y=self.header+6
        rows=[]
        for msg in reversed(self.messages[-self.capacity:]):
            age=now-msg.born
            if age>=self.ttl(msg):
                continue
            body,h=self.measure(c,msg)
            if y+h>limit:
                break
            rows.append((msg,body,h,age))
            y+=h+6
        c.save()
        if self.cfg['position'].startswith('b'):
            c.translate(0,max(0,limit-y))
        self.head(c)
        pos=self.header+6
        for msg,body,h,age in reversed(rows):
            a=min(1,max(0,age/.17),max(0,(self.ttl(msg)-age)/.65))
            if not self.cfg["animations"]:
                a=1
            c.save()
            c.translate(0,pos+round((1-a)*3))
            if a<1:
                c.push_group()
            self.card(c,msg,body,h)
            if a<1:
                c.pop_group_to_source()
                c.paint_with_alpha(a)
            c.restore()
            pos+=h+6
        c.restore()
        return pos


def demo(view):
    view.status=''
    view.live,view.viewers,view.muted=True,128,False
    if prefs.TIKTOK:
        view.muted=None
        view.channel=view.channel or 'TikTok'
    now=time.monotonic()
    view.messages=[
        Message('neonfox','Какой же чистый клатч!',PALETTE[1],'22:14',now-22,'МОД'),
        Message('sova','Всем привет! Успела на последний раунд?',PALETTE[0],'22:14',now-16,'ВПЕРВЫЕ'),
        Message('pixel_cat',f'@{view.channel} сохрани этот момент, пожалуйста 🔥',PALETTE[2],'22:14',now-9,mention=True),
        Message('orbit','Да, ещё две карты впереди',PALETTE[3],'22:15',now-2,reply='sova · Успела на последний раунд?')]
    if prefs.TIKTOK:
        view.messages[0].role=''
        view.messages[1].role=''
        view.messages[-1].reply=''


def preview(path,compact=False,config=None):
    view=View(prefs.clean(config)["channel"],compact,config)
    view.cfg["position"]="tl"
    demo(view)
    for m in view.messages: m.born=time.monotonic()-1
    surface=cairo.ImageSurface(cairo.FORMAT_ARGB32,view.width*2,1080)
    c=cairo.Context(surface)
    c.scale(2,2)
    height=view.draw(c,time.monotonic(),540)
    out=cairo.ImageSurface(cairo.FORMAT_ARGB32,view.width*2,height*2)
    ctx=cairo.Context(out)
    ctx.set_source_surface(surface)
    ctx.paint()
    out.write_to_png(path)
