"""Persistent OBS v5 transport. Only metrics go to the local parent over stdout."""
import base64
import hashlib
import json
import time
from pathlib import Path
import websocket


def digest(text):
    return base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()


def listen():
    cfg = json.loads((Path.home()/".config/streamhat/config.json").read_text())
    host, port = cfg.get("obs_host", "127.0.0.1"), cfg.get("obs_port", 4455)
    ws = websocket.create_connection(f"ws://{host}:{port}", timeout=3)
    try:
        auth = json.loads(ws.recv())["d"].get("authentication")
        ident = {"rpcVersion": 1, "eventSubscriptions": 64}
        if auth:
            secret = digest(cfg.get("obs_password", "") + auth["salt"])
            ident["authentication"] = digest(secret + auth["challenge"])
        ws.send(json.dumps({"op": 1, "d": ident}))
        if json.loads(ws.recv())["op"] != 2:
            return
        data = {"obs_proc": True, "stale": False}
        deadline = 0
        last_stats = time.monotonic()
        while True:
            now = time.monotonic()
            if now - last_stats > 5:
                return
            if now >= deadline:
                for request in ("GetStats", "GetStreamStatus"):
                    ws.send(json.dumps({"op":6,"d":{"requestType":request,"requestId":request}}))
                deadline = now + 1
            ws.settimeout(max(.05, deadline - time.monotonic()))
            try:
                msg = json.loads(ws.recv())
            except websocket.WebSocketTimeoutException:
                continue
            d = msg["d"]
            if msg["op"] == 5 and d.get("eventType") == "StreamStateChanged":
                data["live"] = d["eventData"]["outputActive"]
            elif msg["op"] == 7 and d["requestStatus"]["result"]:
                v = d["responseData"]
                if d["requestId"] == "GetStats":
                    last_stats = time.monotonic()
                    data.update(fps=round(v["activeFps"],1),render=v["renderSkippedFrames"],
                                skipped=v["outputSkippedFrames"])
                elif d["requestId"] == "GetStreamStatus":
                    data.update(live=v["outputActive"], dropped=v.get("outputSkippedFrames"))
            else:
                continue
            print(json.dumps(data),flush=True)
    finally:
        ws.close()


if __name__ == "__main__":
    while True:
        try:
            listen()
        except (OSError, ValueError, KeyError, websocket.WebSocketException):
            pass
        print(json.dumps(dict(obs_proc=False,live=False,stale=True,fps=None,dropped=None,render=None,skipped=None)),flush=True)
        time.sleep(2)
