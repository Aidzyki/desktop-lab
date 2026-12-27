"""Shared preferences for Chatfeed and its live preview."""
import fcntl
import json
import os
import re
import tempfile
from pathlib import Path

TIKTOK = os.environ.get('CHATFEED_PLATFORM') == 'tiktok'
PREFIX = 'chatfeed-tiktok-' if TIKTOK else 'chatfeed-'
FILE = Path.home()/'.config/chatfeed'/('tiktok.json' if TIKTOK else 'settings.json')
DEFAULT = dict(channel='DemoChannel', compact=False, position='tl', margin=18,
               width=370, font=15, opacity=88, count=8, seconds=30,
               mention_seconds=60, accent='#7555df', timestamps=True,
               roles=True, highlight=True, replies=True, stats=True,
               animations=True, avatars=True)
LIMITS = dict(margin=(0,100), width=(320,520), font=(12,24), opacity=(20,100),
              count=(1,12), seconds=(5,120), mention_seconds=(5,180))
POSITIONS = ('tl','tr','bl','br')
if TIKTOK:
    DEFAULT.update(channel='',accent='#e33b64',width=351,font=14,opacity=63,replies=False)


def valid_channel(s):
    if TIKTOK:
        return isinstance(s,str) and bool(re.fullmatch(r'[a-zA-Z0-9_.]{1,24}(?<!\.)',s))
    return isinstance(s,str) and bool(re.fullmatch('[a-zA-Z0-9_]{1,25}',s))


def clean(raw):
    out = DEFAULT.copy()
    if not isinstance(raw,dict):
        return out
    for key,value in raw.items():
        if key in LIMITS and type(value) is int:
            low,high = LIMITS[key]
            out[key] = max(low,min(high,value))
        elif type(DEFAULT.get(key)) is bool and type(value) is bool:
            out[key] = value
        elif key=='channel' and valid_channel(value):
            out[key]=value
        elif key=='position' and value in POSITIONS:
            out[key]=value
        elif key=='accent' and isinstance(value,str) and re.fullmatch('#[a-fA-F0-9]{6}',value):
            out[key]=value
    return out


def load():
    try:
        return clean(json.loads(FILE.read_text()))
    except (OSError, ValueError):
        return DEFAULT.copy()


def save(data):
    FILE.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile('w',dir=FILE.parent,delete=False) as f:
        json.dump(clean(data),f,indent=2)
        f.write('\n')
    os.replace(f.name,FILE)


def revision():
    try:
        s=FILE.stat()
        return (s.st_ino,s.st_mtime_ns)
    except OSError:
        return None


def running(channel):
    if not valid_channel(channel):
        return False
    rt=Path(os.getenv('XDG_RUNTIME_DIR',f'/run/user/{os.getuid()}'))
    try:
        with (rt/(PREFIX+channel.lower()+'.lock')).open('r') as f:
            fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except OSError:
        pass
    return False
