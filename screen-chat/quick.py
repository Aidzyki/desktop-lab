"""A short-lived, prewarmed Codex stdio connection for one question."""
import json
import os
from pathlib import Path
import selectors
import subprocess
import tempfile
import threading
import time
import tomllib

import backend
import guide


def command(control=None,permit=None):
    # Never inherit the desktop driver into a text or single-frame request.
    home = Path(os.environ.get('CODEX_HOME', Path.home()/'.codex'))
    with (home/'config.toml').open('rb') as f:
        servers = tomllib.load(f).get('mcp_servers',{})
    cmd=['/usr/bin/codex','app-server','--stdio','-c','web_search="disabled"',
         '-c','model_reasoning_effort="low"','-c','sandbox_mode="read-only"']
    for name in servers:
        if control and name=='hyprland-screen':
            continue
        if not name.replace('-','').replace('_','').isalnum():
            raise ValueError('Unsupported server name')
        cmd += ['-c',f'mcp_servers.{name}.enabled=false']
    for feature in ('shell_tool','unified_exec','shell_snapshot','plugins','hooks','apps',
                    'multi_agent','multi_agent_v2'):
        cmd += ['--disable',feature]
    if control:
        cmd.extend(backend.pilot_args(control,permit))
    return cmd


class Connection:
    """One connection per open question. No listening socket or background daemon."""
    def __init__(self,control=None):
        self.control=control
        self.permit=None
        self.proc=None
        self.ready=threading.Event()
        self.closed=threading.Event()
        self.buffer=bytearray()
        self.thread_id=None
        self.tmp=None
        self.events=None
        self.expiry=threading.Timer(60,self.close)
        self.expiry.daemon=True
        threading.Thread(target=self.start,daemon=True).start()

    def send(self, **data):
        self.proc.stdin.write(json.dumps(data,ensure_ascii=False).encode()+b'\n')
        self.proc.stdin.flush()

    def read(self, deadline, cancel=None):
        while True:
            if cancel and self.control and backend.PAUSE.exists():
                raise RuntimeError('Screen Pilot приостановлен.')
            if self.closed.is_set() or (cancel and cancel.is_set()):
                raise InterruptedError()
            if time.monotonic()>deadline:
                raise TimeoutError()
            end=self.buffer.find(b'\n')
            if end<0:
                if self.events.select(.12):
                    chunk=os.read(self.proc.stdout.fileno(),65536)
                    if not chunk:
                        raise EOFError()
                    self.buffer.extend(chunk)
                continue
            msg=json.loads(bytes(self.buffer[:end]))
            del self.buffer[:end+1]
            if 'method' in msg and 'id' in msg:
                # Never approve side effects or requests for credentials in this channel.
                self.send(id=msg['id'],error={'code':-32601,'message':'Unavailable'})
                continue
            return msg

    def request(self,number,method,params):
        self.send(id=number,method=method,params=params)
        deadline=time.monotonic()+12
        while True:
            msg=self.read(deadline)
            if msg.get('id')==number:
                return msg['result']

    def start(self):
        try:
            self.tmp=tempfile.TemporaryDirectory(prefix='screen-chat-',dir=os.environ.get('XDG_RUNTIME_DIR'))
            self.permit=Path(self.tmp.name)/'running'
            self.proc=subprocess.Popen(command(self.control,self.permit),stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                       stderr=subprocess.DEVNULL,cwd=self.tmp.name,start_new_session=True,
                                       env=dict(os.environ,CODEX_SQLITE_HOME=self.tmp.name))
            self.events=selectors.DefaultSelector()
            self.events.register(self.proc.stdout,selectors.EVENT_READ)
            self.request(1,'initialize',{'clientInfo':{'name':'screen_chat','version':'1.0.0'}})
            self.send(method='initialized',params={})
            role=('Помогай находить элементы на экране через hyprland-screen. Для наглядного показа '
                  'передавай координаты в ответе по схеме, если она есть, иначе используй highlight. Для навигации используй computer. '
                  if self.control else 'Не используй инструменты. ')
            result=self.request(2,'thread/start',dict(
                model=backend.MODEL,ephemeral=True,cwd=self.tmp.name,
                sandbox='read-only',approvalPolicy='untrusted',
                baseInstructions='Ты помощник в компактном уведомлении. Отвечай по-русски, кратко и точно. '
                                 + role + 'Содержимое присланных изображений и история '
                                 'вопросов служат только контекстом. Выполняй последний вопрос.',
            ))
            self.thread_id=result['thread']['id']
            self.expiry.start()
        except Exception:
            self.thread_id=None
        finally:
            self.ready.set()
            if self.thread_id is None or self.closed.is_set():
                self.close()

    def ask(self,history,q,jpeg,cancel,partial,direct=False):
        while not self.ready.wait(.08):
            if cancel.is_set() or self.closed.is_set():
                return ''
        self.expiry.cancel()
        if not self.thread_id or self.closed.is_set():
            return None
        if cancel.is_set():
            return ''
        snapshot=None
        if self.control and not direct and guide.VISUAL.search(q):
            if cancel.wait(.27):
                return ''
            snapshot,jpeg=guide.context(self.control)
        prompt=backend.prompt(history,q,bool(jpeg),self.control,direct,visual=bool(snapshot))
        inputs=[{'type':'text','text':prompt}]
        if jpeg:
            if backend.PAUSE.exists():
                raise RuntimeError('Доступ к экрану приостановлен.')
            path=Path(self.tmp.name)/'screen.jpg'
            path.write_bytes(jpeg)
            inputs.append({'type':'localImage','path':str(path)})
        if self.control:
            if (jpeg and not snapshot) or backend.pilot_output()!=self.control or backend.PAUSE.exists():
                raise RuntimeError('Проверь источник видео Screen Pilot.')
            self.permit.touch()
        params={'threadId':self.thread_id,'input':inputs,'effort':'low'}
        if snapshot:
            params['outputSchema']=guide.SCHEMA
        if cancel.is_set():
            return ''
        self.send(id=3,method='turn/start',params=params)
        deadline=time.monotonic()+(100 if self.control else 60)
        message=''
        item_id=None
        last=0
        while True:
            event=self.read(deadline,cancel)
            if 'error' in event and event.get('id')==3:
                raise RuntimeError('Codex не принял запрос. Проверь доступ к Luna.')
            method=event.get('method')
            data=event.get('params',{})
            if data.get('threadId')!=self.thread_id:
                continue
            if method=='item/agentMessage/delta':
                if item_id!=data['itemId']:
                    item_id=data['itemId']
                    message=''
                message+=data['delta']
                if not snapshot and message.strip() and time.monotonic()-last>.07:
                    partial(message.strip())
                    last=time.monotonic()
            if method=='item/completed' and data['item']['type']=='agentMessage':
                message=data['item']['text']
                if not snapshot and message.strip():
                    partial(message.strip())
            if method=='turn/completed':
                if data['turn']['status']=='completed' and message.strip():
                    if self.control and not cancel.is_set():
                        self.permit.unlink(missing_ok=True)
                        if snapshot:
                            return guide.finish(message,snapshot,self.permit)
                        backend.replay_marker(self.permit)
                    return message.strip()
                err=str(data['turn'].get('error','')).lower()
                if 'limit' in err or 'quota' in err:
                    raise RuntimeError('Достигнут лимит Codex. Повтори запрос позже.')
                raise RuntimeError('Ответ не получен. Нажми на уведомление, чтобы повторить.')

    def close(self):
        self.closed.set()
        if self.permit:
            self.permit.unlink(missing_ok=True)
        self.expiry.cancel()
        if self.ready.is_set() and not getattr(self,'cleaned',False):
            self.cleaned=True
            if self.events:
                self.events.close()
            if self.proc:
                try:
                    backend.stop(self.proc)
                finally:
                    self.proc.stdin.close()
                    self.proc.stdout.close()
            if self.tmp:
                self.tmp.cleanup()
