#!/usr/bin/python
"""Verify the actual MCP subprocess using a simulated desktop; never sends real input."""
import base64
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile

from PIL import Image

ROOT = Path(__file__).resolve().parent


def exchange(calls, env):
    messages = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "check", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"}]
    messages.extend({"jsonrpc": "2.0", "id": i, "method": method, "params": params}
                    for i, (method, params) in enumerate(calls, 2))
    result = subprocess.run(["/usr/bin/python", str(ROOT / "server.py")],
                            input="".join(json.dumps(m) + "\n" for m in messages),
                            text=True, capture_output=True, timeout=20, env=env)
    assert result.returncode == 0, result.stderr
    replies = [json.loads(line) for line in result.stdout.splitlines()]
    assert len(replies) == len(messages) - 1, result.stdout
    assert replies[0]["result"]["serverInfo"]["name"] == "hyprland-screen"
    return replies[1:]


with tempfile.TemporaryDirectory(prefix="screen-mcp-test-") as directory:
    temp = Path(directory)
    backend = temp / "backend"
    backend.write_text('''#!/usr/bin/python
import base64,io,json,os,sys
from PIL import Image
name=os.path.basename(sys.argv[0])
with open(os.environ['SCREEN_MCP_TEST_LOG'],'a') as f:
 f.write(json.dumps([name,*sys.argv[1:]])+'\\n')
if name=='hyprctl':
 if sys.argv[1]=='eval':
  import re
  x,y=map(int,re.findall(r'-?[0-9]+',sys.argv[2]))
  with open(os.environ['SCREEN_MCP_TEST_POS'],'w') as f:json.dump(dict(x=x,y=y),f)
  print('ok')
 elif sys.argv[2]=='cursorpos':
  print(open(os.environ['SCREEN_MCP_TEST_POS']).read() if os.path.exists(os.environ['SCREEN_MCP_TEST_POS']) else '{"x":0,"y":0}')
 elif sys.argv[2]=='activewindow': print('{"address":"0x123"}')
 elif sys.argv[2]=='clients': print('[]')
 else: print(json.dumps([{'name':'TEST','x':-100,'y':0,'width':200,'height':100,'scale':1}]))
elif name=='grim':
 image=Image.new('RGB',(8,6),'red');image.save(sys.stdout.buffer,format=sys.argv[sys.argv.index('-t')+1].upper())
elif name=='wl-copy':
 with open(os.environ['SCREEN_MCP_TEST_CLIPBOARD'],'wb') as f:f.write(sys.stdin.buffer.read())
''')
    backend.chmod(0o700)
    for command in ["hyprctl", "grim", "ydotool", "wl-copy"]:
        (temp / command).symlink_to(backend)
    env = dict(os.environ, XDG_RUNTIME_DIR=directory, SCREEN_MCP_OVERLAY="0",
               SCREEN_MCP_TEST_POS=str(temp / "pos"), PATH=str(temp) + ":/usr/bin", SCREEN_MCP_TEST_LOG=str(temp / "log"),
               SCREEN_MCP_TEST_CLIPBOARD=str(temp / "clipboard"))
    calls = [("tools/list", {})]
    calls.extend(("tools/call", {"name": name, "arguments": arguments}) for name, arguments in [
        ("desktop_status", {}), ("screenshot", {"format":"png"}), ("mouse_move", {"x": -10, "y": 20}),
        ("mouse_click", {"x": 30, "y": 40, "button": "right", "count": 2}),
        ("hotkey", {"keys": ["CTRL", "L"]}), ("type_text", {"text": "Привет, брат!"}),
        ("screenshot", {"region":[-10,2,8,6]}), ("windows", {}),
        ("computer", {"capture":"auto","actions":[{"action":"click","x":0,"y":0},
                                 {"action":"scroll","x":10,"y":20,"dy":2},
                                 {"action":"hotkey","keys":["ALT","TAB"]},
                                 {"action":"wait","ms":1}],"settle_ms":0}),
        ("hotkey", {"keys": ["INVALID"]}), ("mouse_click", {"x": 0, "y": 0, "count": 99}),
        ("mouse_move", {"x": "1; touch /tmp/no", "y": 0}),
        ("computer", {"capture":"auto","actions":[{"action":"click","x":0,"y":0},{"action":"hotkey","keys":["INVALID"]}]}),
        ("computer", {"capture":"none","expected_window":"0x456","actions":[{"action":"click","x":0,"y":0}]}),
        ("computer", {"capture":"auto","actions":[{"action":"click","x":0,"y":0,"typo":1}]}),
        ("mouse_click", {"x":100,"y":40}), ("screenshot", {"region":[1,2,0,4]}),
        ("screenshot", {"output":"TEST","region":[1,2,3,4]}),
        ("video_frames", {}), ("highlight", {"x":1,"y":2}),
    ])
    replies = exchange(calls, env)
    assert len(replies[0]["result"]["tools"]) == 15
    status = json.loads(replies[1]["result"]["content"][0]["text"])
    assert status["desktop_access"] and status["screenshot_origin"] == {"x": -100, "y": 0}
    picture = replies[2]["result"]["content"][0]
    assert picture["type"] == "image" and picture["mimeType"] == "image/png"
    assert Image.open(io.BytesIO(base64.b64decode(picture["data"]))).size == (8, 6)
    assert all(not r["result"]["isError"] for r in replies[1:10])
    assert all(r["result"]["isError"] for r in replies[10:])
    assert (temp / "clipboard").read_text() == "Привет, брат!"
    log = [json.loads(line) for line in (temp / "log").read_text().splitlines()]
    assert ["ydotool", "key", "--key-delay", "3", "29:1", "38:1", "38:0", "29:0"] in log
    assert ["ydotool", "click", "--next-delay", "8", "--repeat", "2", "0xC1"] in log
    assert replies[7]["result"]["content"][0]["mimeType"] == "image/jpeg"
    assert json.loads(replies[9]["result"]["content"][0]["text"])["completed"] == 4
    assert replies[9]["result"]["content"][1]["mimeType"] == "image/jpeg"
    assert sum(line[:2] == ["ydotool","click"] for line in log) == 2
    assert ["ydotool", "mousemove", "--wheel", "--", "0", "-2"] in log
    assert ["grim","-s","1","-g","-10,2 8x6","-t","jpeg","-q","85","-c","-"] in log
    print("PASS: MCP stdio, 15 schemas, PNG/JPEG, input, Unicode, guarded batches and errors")
