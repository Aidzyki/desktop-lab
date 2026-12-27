"""Local OBS WebSocket v5 client for the LIVE control panel."""
import base64
import hashlib
import json
import queue
import threading
import time
from pathlib import Path

from websockets.sync.client import connect


def digest(value):
    return base64.b64encode(hashlib.sha256(value.encode()).digest()).decode()


class OBS(threading.Thread):
    def __init__(self, publish):
        super().__init__(daemon=True)
        self.publish = publish
        self.actions = queue.Queue()
        self.serial = 0

    def request(self, name, **params):
        self.serial += 1
        key = str(self.serial)
        data = dict(requestId=key, requestType=name, requestData=params)
        self.ws.send(json.dumps(dict(op=6, d=data)))
        while True:
            message = json.loads(self.ws.recv(timeout=4))
            reply = message['d']
            if message['op'] == 7 and reply['requestId'] == key:
                if not reply['requestStatus']['result']:
                    return None
                return reply.get('responseData', {})

    def session(self, cfg):
        hello = json.loads(self.ws.recv(timeout=3))['d']
        ident = dict(rpcVersion=1, eventSubscriptions=0)
        auth = hello.get('authentication')
        if auth:
            secret = digest(cfg['server_password'] + auth['salt'])
            ident['authentication'] = digest(secret + auth['challenge'])
        self.ws.send(json.dumps(dict(op=1, d=ident)))
        if json.loads(self.ws.recv(timeout=3))['op'] != 2:
            raise ConnectionError
        sources = self.request('GetSpecialInputs') or {}
        inputs = {k: sources[k] for k in ('mic1','desktop1') if sources.get(k)}
        while True:
            started = time.monotonic()
            scenes = self.request('GetSceneList')
            stream = self.request('GetStreamStatus')
            if not scenes or not stream:
                raise ConnectionError
            active = scenes['currentProgramSceneName']
            names = [s['sceneName'] for s in reversed(scenes['scenes'])]
            audio = {}
            for key, name in inputs.items():
                mute = self.request('GetInputMute', inputName=name)
                if mute is not None:
                    audio[key] = (name, mute['inputMuted'])
            shot = self.request('GetSourceScreenshot', sourceName=active,
                                imageFormat='jpg', imageWidth=640, imageHeight=360,
                                imageCompressionQuality=70)
            self.publish((active, names, stream, audio, (shot or {}).get('imageData')))
            try:
                sent, operation, params = self.actions.get(timeout=max(0, 1-(time.monotonic()-started)))
            except queue.Empty:
                continue
            if time.monotonic()-sent < 2:
                if self.request(operation, **params) is None:
                    self.publish('OBS отклонила команду')

    def run(self):
        path = Path.home()/'.config/obs-studio/plugin_config/obs-websocket/config.json'
        while True:
            try:
                cfg = json.loads(path.read_text())
                if not cfg.get('server_enabled'):
                    self.publish('Включи WebSocket в меню «Инструменты» OBS')
                    time.sleep(4)
                    continue
                port = int(cfg.get('server_port', 4455))
                with connect(f'ws://127.0.0.1:{port}', proxy=None, open_timeout=3,
                             close_timeout=1, max_size=4194304) as ws:
                    self.ws = ws
                    self.session(cfg)
            except Exception as exc:
                self.publish(None)
                if not isinstance(exc, ConnectionRefusedError):
                    print('OBS:', type(exc).__name__)
            self.actions = queue.Queue()
            time.sleep(2)

    def send(self, name, **params):
        self.actions.put((time.monotonic(), name, params))
