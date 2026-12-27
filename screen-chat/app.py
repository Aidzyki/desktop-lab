#!/usr/bin/python
"""On-demand question bar and passive, draggable notifications for Hyprland."""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import gi
gi.require_versions({'Gtk':'3.0','Gdk':'3.0','GtkLayerShell':'0.1','GdkPixbuf':'2.0'})
from gi.repository import Gtk, Gdk, GLib, Gio, GdkPixbuf, Pango, GtkLayerShell as Layer
import backend
import placement
import quick

BASE = Path(__file__).resolve().parent
H, V = Gtk.Orientation.HORIZONTAL, Gtk.Orientation.VERTICAL


def box(direction=H, gap=0, name=None):
    widget=Gtk.Box(orientation=direction,spacing=gap)
    if name:
        widget.set_name(name)
    return widget


def add(parent, widget, expand=False):
    parent.pack_start(widget,expand,expand,0)
    return widget


def label(text, name, width=0):
    w=Gtk.Label(label=text,xalign=0)
    w.set_name(name)
    if width:
        w.set_max_width_chars(width)
        w.set_line_wrap(True)
        w.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    return w


def button(symbol, tip, fn, name='tool'):
    w=Gtk.Button()
    w.set_name(name)
    w.set_tooltip_text(tip)
    w.get_accessible().set_name(tip)
    w.set_can_focus(False)
    w.add(Gtk.Image.new_from_icon_name(symbol+'-symbolic',Gtk.IconSize.BUTTON))
    w.connect('clicked',lambda *_:fn())
    return w


def scroll(child, minimum, maximum):
    w=Gtk.ScrolledWindow()
    w.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC)
    w.set_min_content_height(minimum)
    w.set_max_content_height(maximum)
    w.set_propagate_natural_height(True)
    w.add(child)
    return w


def active_output():
    display=Gdk.Display.get_default()
    try:
        data=json.loads(subprocess.check_output(['hyprctl','-j','monitors'],timeout=1))
        item=next(m for m in data if m['focused'])
        return display.get_monitor_at_point(item['x']+5,item['y']+5),item['name']
    except (OSError,subprocess.SubprocessError,ValueError,KeyError,StopIteration):
        return display.get_monitor(0),'default'


def layer(app):
    w=Gtk.ApplicationWindow(application=app)
    w.set_title('Screen Chat')
    w.set_decorated(False)
    w.set_resizable(False)
    w.set_visual(w.get_screen().get_rgba_visual())
    Layer.init_for_window(w)
    Layer.set_namespace(w,'screen-chat')
    Layer.set_layer(w,Layer.Layer.OVERLAY)
    Layer.set_exclusive_zone(w,-1)
    Layer.set_keyboard_mode(w,Layer.KeyboardMode.NONE)
    Layer.set_anchor(w,Layer.Edge.TOP,True)
    Layer.set_anchor(w,Layer.Edge.LEFT,True)
    w.connect('size-allocate',app.on_size)
    w.connect('delete-event',lambda *_:app.exit())
    return w


class Chat(Gtk.Application):
    def __init__(self):
        super().__init__(application_id='io.github.desktoplab.ScreenChat',flags=Gio.ApplicationFlags.FLAGS_NONE)
        self.history=[]
        self.task=None
        self.armed=False
        self.guidance=False
        self.acting=False
        self.attachment=None
        self.grip=None
        self.capturing=0
        self.timer=0
        self.connection=None
        self.hover=False
        self.failed=False
        self.reply=''
        self.last=''
        self.elapsed=0

    def do_activate(self):
        if not hasattr(self,'win'):
            self.build()
        if self.task:
            self.cancel()
        elif self.win.get_visible() or self.capturing:
            self.hide()
        else:
            self.edit(active_output())

    def handle(self, child, action=None):
        w=Gtk.EventBox()
        w.add(child)
        w.add_events(Gdk.EventMask.BUTTON_PRESS_MASK|Gdk.EventMask.BUTTON_RELEASE_MASK|
                     Gdk.EventMask.BUTTON1_MOTION_MASK)
        w.connect('button-press-event',self.start_drag)
        w.connect('motion-notify-event',self.drag)
        w.connect('button-release-event',self.stop_drag,action)
        return w

    def logo(self):
        pix=GdkPixbuf.Pixbuf.new_from_file_at_scale(str(BASE/'icon.svg'),23,23,True)
        w=self.handle(Gtk.Image.new_from_pixbuf(pix))
        w.set_tooltip_text('Переместить · правая кнопка для меню')
        w.set_size_request(30,30)
        return w

    def build(self):
        css=Gtk.CssProvider()
        css.load_from_path(str(BASE/'theme.css'))
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(),css,800)
        self.win=layer(self)
        self.note=layer(self)
        self.win.connect('key-press-event',self.key)

        self.menu=Gtk.Menu()
        for title,action in [('Новый диалог   Ctrl + L',self.clear),
                             ('Вернуть наверх',self.reset_position),
                             ('Закрыть Screen Chat',self.exit)]:
            item=Gtk.MenuItem(label=title)
            item.connect('activate',lambda _,fn=action:fn())
            self.menu.append(item)
        self.menu.show_all()
        self.menu.attach_to_widget(self.win,None)

        self.editor=box(V,7,'panel')
        self.win.add(self.editor)
        row=add(self.editor,box(H,5))
        add(row,self.logo())
        field=add(row,Gtk.Overlay(),True)
        field.set_valign(Gtk.Align.CENTER)
        self.entry=Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR,accepts_tab=False)
        self.entry.set_input_hints(Gtk.InputHints.NO_SPELLCHECK)
        self.entry.get_accessible().set_name('Вопрос')
        self.entry.connect('key-press-event',self.key)
        self.buf=self.entry.get_buffer()
        self.placeholder=label('Спроси что-нибудь…','placeholder')
        self.buf.connect('changed',lambda b:self.placeholder.set_visible(not b.get_char_count()))
        input_scroll=scroll(self.entry,22,87)
        input_scroll.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.EXTERNAL)
        field.add(input_scroll)
        field.add_overlay(self.placeholder)
        field.set_overlay_pass_through(self.placeholder,True)
        self.camera=add(row,button('camera-photo','Экран · прикрепить один кадр Screen Pilot',self.capture))
        self.mode=add(row,button('input-mouse','Показать · экран, мышь и клавиатура. Нажми, чтобы отключить.',self.arm,'mode'))
        self.send=add(row,button('go-up','Отправить · Enter',self.submit,'send'))

        add(row,button('window-close','Скрыть · Esc',self.hide))
        self.preview=add(self.editor,box(H,10,'detail'))
        self.picture=add(self.preview,Gtk.Image())
        self.caption=add(self.preview,label('','detail-text',30),True)
        add(self.preview,button('window-close','Убрать кадр',self.remove_frame))
        self.access=add(self.editor,label('','access'))
        self.buf.connect('changed',self.hint)
        self.warning=add(self.editor,label('','warning',49))

        self.previous=add(self.editor,box(H,5,'previous'))
        self.full=label('','full',38)
        self.full.set_selectable(True)
        self.full_scroll=add(self.previous,scroll(self.full,22,155),True)
        add(self.previous,button('edit-copy','Скопировать ответ',self.copy))
        add(self.previous,button('list-add','Новый диалог · Ctrl + L',self.clear))

        self.card=box(H,6,'panel')
        self.note.add(self.card)
        self.note_logo=add(self.card,self.logo())
        self.spinner=add(self.card,Gtk.Spinner())
        self.spinner.set_size_request(24,24)
        self.text=label('','answer',28)
        self.text.set_lines(4)
        self.text.set_ellipsize(Pango.EllipsizeMode.END)
        self.message=add(self.card,self.handle(self.text,self.followup),True)
        self.copy_button=add(self.card,button('edit-copy','Скопировать ответ',self.copy))
        self.close_button=add(self.card,button('window-close','Скрыть подсказку',self.hide))
        self.stop_button=add(self.card,button('media-playback-stop','Остановить · Super + F8',self.cancel,'stop'))
        self.note.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK|Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.note.connect('enter-notify-event',self.pointer,True)
        self.note.connect('leave-notify-event',self.pointer,False)
        self.card.show_all()
        self.editor.show_all()
        self.previous.hide()
        self.preview.hide()
        self.warning.hide()

    def present_layer(self,window):
        self.current=window
        self.grip=None
        Layer.set_monitor(window,self.output)
        window.set_size_request(self.width,-1)
        self.place(self.width,54)
        window.show()
        self.on_size(window,window.get_allocation())

    def place(self,width,height):
        self.x,self.y=placement.clamp(*self.target,width,height,self.geom)
        Layer.set_margin(self.current,Layer.Edge.LEFT,self.x)
        Layer.set_margin(self.current,Layer.Edge.TOP,self.y)

    def on_size(self,window,rect):
        if window is getattr(self,'current',None) and rect.width>1:
            self.place(rect.width,rect.height)

    def start_drag(self,w,e):
        if e.button==3 and not self.task:
            self.menu.popup_at_pointer(e)
            return True
        if e.button==1:
            self.grip=(e.x,e.y,False)
            return True

    def drag(self,w,e):
        if self.grip:
            x,y,moved=self.grip
            if moved or abs(e.x-x)+abs(e.y-y)>4:
                self.grip=(x,y,True)
                self.target=(self.x+e.x-x,self.y+e.y-y)
                self.on_size(self.current,self.current.get_allocation())
                self.target=(self.x,self.y)
        return True

    def stop_drag(self,w,e,action):
        grip,self.grip=self.grip,None
        if not grip:
            return
        if grip[2]:
            self.save()
        elif action:
            action()

    def save(self):
        try:
            placement.store(self.ident,self.target)
        except OSError:
            self.edit()
            self.warn('Позицию не удалось сохранить на диск.')

    def reset_position(self):
        self.target=((self.geom.width-self.width)//2,48)
        self.on_size(self.current,self.current.get_allocation())
        self.save()

    def pointer(self,w,event,inside):
        if event.detail!=Gdk.NotifyType.INFERIOR:
            self.hover=inside
        return False

    def expire(self):
        if self.hover or self.grip or self.menu.get_visible():
            return True
        self.timer=0
        self.note.hide()
        return False

    def remove_timer(self,name):
        if getattr(self,name):
            GLib.source_remove(getattr(self,name))
            setattr(self,name,0)

    def hide(self):
        self.remove_timer('timer')
        self.remove_timer('capturing')
        self.disarm()
        self.win.hide()
        self.note.hide()
        self.hover=False
        self.grip=None

    def edit(self,output=None):
        self.hide()
        if output:
            self.output,self.ident=output
            self.geom=self.output.get_geometry()
            self.width=min(420,self.geom.width-24)
            self.target=placement.position(self.ident,self.geom,self.width)
        self.previous.set_visible(bool(self.reply))
        self.full.set_text(self.reply)
        self.full_scroll.get_vadjustment().set_value(0)
        self.placeholder.set_text('Уточни или задай вопрос…' if self.reply else 'Спроси что-нибудь…')
        self.warn('')
        Layer.set_keyboard_mode(self.win,Layer.KeyboardMode.EXCLUSIVE)
        self.present_layer(self.win)
        self.entry.grab_focus()
        self.configure()

    def followup(self):
        if not self.task:
            self.edit()

    def notify_text(self,text):
        self.hide()
        pending=bool(self.task)
        self.note_logo.set_visible(not pending)
        self.spinner.set_visible(pending)
        self.stop_button.set_visible(pending)
        self.close_button.set_visible(not pending)
        self.copy_button.set_visible(not pending and not self.failed)
        self.text.set_name('error' if self.failed else 'answer')
        self.text.set_text(text)
        if pending:
            self.spinner.start()
            self.message.set_tooltip_text(None)
        else:
            self.spinner.stop()
            self.note_logo.set_tooltip_text(
                f'Luna · {self.first:.1f} с до текста · {self.elapsed:.1f} с всего' if not self.failed
                else 'Переместить · правая кнопка для меню')
            self.timer=GLib.timeout_add_seconds(max(12,min(35,len(text)//10)),self.expire)
        self.present_layer(self.note)

    def key(self,w,e):
        if e.keyval==Gdk.KEY_Escape:
            self.hide()
            return True
        if e.state&Gdk.ModifierType.CONTROL_MASK and e.keyval in (
            Gdk.KEY_l,Gdk.KEY_L,Gdk.KEY_Cyrillic_de,Gdk.KEY_Cyrillic_DE):
            self.clear()
            return True
        if e.keyval in (Gdk.KEY_Return,Gdk.KEY_KP_Enter) and not e.state&Gdk.ModifierType.SHIFT_MASK:
            self.submit(direct=bool(e.state&Gdk.ModifierType.CONTROL_MASK))
            return True
        return False

    def warn(self,text):
        self.warning.set_text(text)
        self.warning.set_visible(bool(text))

    def copy(self):
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(self.reply,-1)

    def clear(self):
        self.history.clear()
        self.reply=''
        self.last=''
        self.failed=False
        self.buf.set_text('')
        self.detach()
        if self.win.get_visible():
            self.full.set_text('')
            self.previous.hide()
            self.placeholder.set_text('Спроси что-нибудь…')
            self.warn('')
            self.configure()
            self.entry.grab_focus()
        else:
            self.edit()

    def remove_frame(self):
        self.detach()
        self.configure()

    def detach(self):
        self.attachment=None
        self.picture.clear()
        self.preview.hide()
        self.camera.set_sensitive(True)

    def capture(self):
        if self.capturing or self.attachment:
            return
        self.hide()
        self.capturing=GLib.timeout_add(300,self.fetch)

    def fetch(self):
        self.capturing=0
        error=''
        try:
            meta,jpeg=backend.frame()
            loader=GdkPixbuf.PixbufLoader.new_with_type('jpeg')
            loader.set_size(72,40)
            loader.write(jpeg)
            loader.close()
            self.picture.set_from_pixbuf(loader.get_pixbuf())
            self.attachment=jpeg
            self.caption.set_text(str(meta['output'])+' · кадр к вопросу')
            self.preview.show()
            self.camera.set_sensitive(False)
        except Exception:
            error='Нет кадра. Проверь видеопоток Screen Pilot.'
        self.edit()
        self.warn(error)
        return False

    def hint(self,*_):
        if self.armed:
            q=self.buf.get_text(*self.buf.get_bounds(),True).lstrip().lower()
            mode='Ctrl + Enter для команды' if q.startswith(('открой','закрой','запусти','open ','close ')) else 'экран, мышь и клавиатура'
            self.access.set_text('Показать  ·  '+self.source+'  ·  '+mode)
        elif self.attachment:
            self.access.set_text('Один кадр  ·  без управления')
        elif self.guidance:
            self.access.set_text('Нет видео Screen Pilot  ·  только текст')
        else:
            self.access.set_text('Только текст  ·  мышь и клавиатура отключены')

    def disarm(self):
        self.armed=False
        self.mode.get_style_context().remove_class('armed')

    def configure(self):
        self.disarm()
        self.source=None
        if self.guidance and not self.attachment:
            try:
                self.source=backend.pilot_output()
            except (RuntimeError,OSError,KeyError,ImportError):
                pass
        self.armed=bool(self.source)
        if self.armed:
            self.mode.get_style_context().add_class('armed')
        self.mode.set_tooltip_text('Отключить управление · вставка меняет буфер обмена'
                                   if self.armed else 'Включить показ и управление через Screen Pilot')
        self.hint()
        if self.connection and self.connection.control!=self.source:
            threading.Thread(target=self.connection.close,daemon=True).start()
            self.connection=None
        if not self.connection or self.connection.closed.is_set():
            self.connection=quick.Connection(self.source)

    def arm(self):
        self.guidance=not self.armed
        if self.attachment:
            self.detach()
        self.warn('')
        self.configure()
        self.entry.grab_focus()

    def submit(self,direct=False):
        if self.task:
            return
        q=self.buf.get_text(*self.buf.get_bounds(),True).strip()
        if not q and not self.attachment:
            self.entry.grab_focus()
            return
        if len(q)>8000:
            self.warn('Сократи вопрос до 8000 символов.')
            return
        q=q or 'Что происходит на экране и что делать дальше?'
        control=None
        if direct and not self.armed:
            self.warn('Для команды включи мышь и видеопоток Screen Pilot.')
            return
        if self.armed:
            try:
                if backend.pilot_output()!=self.source:
                    raise RuntimeError()
            except Exception:
                self.configure()
                self.warn('Видеопоток изменился. Проверь Screen Pilot.')
                return
            control=self.source
            self.disarm()
        self.last=q
        jpeg=self.attachment
        self.buf.set_text('')
        self.detach()
        conn,self.connection=self.connection,None
        self.first=0
        self.started=time.monotonic()
        self.failed=False
        self.task=threading.Event()
        self.acting=bool(control)
        self.notify_text('Screen Pilot  ·  Стоп по Super + F8' if control else 'Думаю…')
        threading.Thread(target=self.worker,args=(self.task,self.history[:],q,jpeg,control,conn,direct),
                         daemon=False).start()

    def partial(self,task,text):
        if task is self.task:
            if not self.first:
                self.first=time.monotonic()-self.started
            self.text.set_text(text)
        return False

    def worker(self,task,history,q,jpeg,control,conn,direct):
        try:
            reply=None
            if not conn or conn.closed.is_set():
                conn=quick.Connection(control)
            if conn.control!=control:
                raise RuntimeError('Изменился режим доступа. Повтори запрос.')
            reply=conn.ask(history,q,jpeg,task,lambda t:GLib.idle_add(self.partial,task,t),direct)
            if reply is None and not task.is_set():
                reply=backend.answer(history,q,jpeg,task,control=control,direct=direct)
            error=''
        except TimeoutError:
            error='Время ожидания истекло. Проверь экран перед повтором.'
            reply=''
        except RuntimeError as exc:
            error=str(exc)
            reply=''
        except Exception:
            error='Не удалось запустить Codex. Проверь установку.'
            reply=''
        finally:
            if not task.is_set():
                GLib.idle_add(self.finish,task,q,reply,error)
            if conn:
                conn.close()

    def finish(self,task,q,reply,error):
        if self.task is not task:
            return False
        self.task=None
        self.acting=False
        self.elapsed=time.monotonic()-self.started
        self.first=self.first or self.elapsed
        self.failed=bool(error)
        if reply:
            self.history=(self.history+[(q,reply)])[-8:]
            self.reply=reply
        else:
            self.buf.set_text(q)
            self.buf.place_cursor(self.buf.get_end_iter())
        self.notify_text(error or reply)
        return False

    def cancel(self):
        if self.task:
            self.task.set()
            text='Управление остановлено' if self.acting else 'Запрос остановлен'
            self.finish(self.task,self.last,'',text)

    def exit(self):
        if self.task:
            self.task.set()
        self.hide()
        if self.connection:
            self.connection.close()
        self.quit()
        return True


if __name__=='__main__':
    os.umask(0o077)
    sys.exit(Chat().run(sys.argv))
