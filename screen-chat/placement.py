"""Keep only the last user-selected position for each output."""
import json
import os
from pathlib import Path
import tempfile

CONFIG = Path(os.environ.get('XDG_CONFIG_HOME',Path.home()/'.config'))/'screen-chat'/'position.json'


def clamp(x, y, width, height, screen):
    return (max(0, min(int(x), screen.width-width)),
            max(0, min(int(y), screen.height-height)))


def position(output, screen, width, path=CONFIG):
    try:
        x, y = json.loads(path.read_text())[output]
        if type(x) is int and type(y) is int:
            return x, y
    except (OSError, KeyError, TypeError, ValueError):
        pass
    return (screen.width-width)//2, 48


def store(output, coords, path=CONFIG):
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    try:
        data=json.loads(path.read_text())
        if not isinstance(data,dict):
            data={}
    except (OSError, ValueError):
        data={}
    data[output]=coords
    with tempfile.NamedTemporaryFile(dir=path.parent,mode='w',delete=False) as temp:
        json.dump(data,temp)
    os.replace(temp.name,path)
