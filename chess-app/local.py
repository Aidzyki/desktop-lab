"""Local preferences and the selected Hyprland output. No desktop-wide capture."""
from dataclasses import dataclass
from pathlib import Path
import io
import json
import os
import socket
import subprocess
import sys
from device import Pause, Stopped, checkpoint, SelectedScreen, settings_io

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
PREFS = Path.home() / ".config" / "rochess" / "preferences.json"
STOCKFISH, TESSERACT, NO_WINDOW = "stockfish", "tesseract", 0
preferences, save_preferences = settings_io(PREFS, dict(elo=1300,monitor="",mistake_every=0,response_seconds=0))
sys.path.insert(0, str(ROOT / "screen-mcp"))
import server as desktop  # Uses the same session discovery, coordinates and input as MCP.
sys.path.pop(0)


def ensure_mouse(stop):
    """Start the installed user unit on demand. Probe without injecting an event."""
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
    path = os.environ.get("YDOTOOL_SOCKET") or str(runtime / ".ydotool_socket")

    def available():
        checkpoint(stop)
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as client:
                client.connect(path)
            return True
        except OSError:
            return False

    if available():
        return
    try:
        subprocess.run(["systemctl", "--user", "start", "ydotool.service"],
                       capture_output=True, check=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        raise Pause("Не удалось запустить ydotool.service в пользовательской сессии.") from None
    for _ in range(30):
        if available():
            checkpoint(stop, .35)
            return
        checkpoint(stop, .1)
    raise Pause("Нет подключения к ydotoold. Проверьте доступ к /dev/uinput и YDOTOOL_SOCKET.")


@dataclass(frozen=True)
class Output:
    name: str
    x: int
    y: int
    width: int
    height: int
    scale: float
    transform: int

    @classmethod
    def parse(cls, m):
        w, h = m["width"], m["height"]
        if m["transform"] % 2:
            w, h = h, w
        s = m["scale"]
        return cls(m["name"], m["x"], m["y"], round(w/s), round(h/s), s, m["transform"])


def outputs():
    state = desktop.desktop_status()
    if not state["desktop_access"]:
        raise Pause("Нет доступа к Hyprland. Запустите приложение из терминала сессии.")
    return {m["name"]: Output.parse(m) for m in state["monitors"]
            if m.get("name") and not m.get("disabled") and m.get("dpmsStatus", True)}


class Screen(SelectedScreen):
    def current(self):
        return outputs().get(self.output.name)

    def grab(self):
        self.check(before_capture=True)
        # PPM avoids PNG compression in the move loop. Never retry without -o.
        self.seen = False
        data = desktop.d.run("grim", "-s", "1", "-o", self.output.name, "-t", "ppm", "-")
        checkpoint(self.stop)
        im = Image.open(io.BytesIO(data)).convert("RGB")
        if abs(im.width-self.output.width) > 1 or abs(im.height-self.output.height) > 1:
            raise Pause("Размер снимка не совпадает с монитором.")
        self.seen = True
        return im

    def _move(self, x, y):
        # A compositor warp alone can leave the in-game pointer at its old
        # position until the first button press. Generate a motion event too.
        desktop.mouse_move(x, y)
        checkpoint(self.stop, .02)
        desktop.d.run("ydotool", "mousemove", "-x", "1", "-y", "0")

    def click(self, point, button=False):
        self.check()
        x, y = map(round, point)
        o = self.output
        if not self.seen or not (0 <= x < o.width-1 and 0 <= y < o.height):
            raise Pause("Нет проверенного снимка или цель вне монитора.")
        gx, gy = o.x+x, o.y+y
        try:
            self._move(gx, gy)
            checkpoint(self.stop, .20 if button else .07)
            self.check()
            pos = json.loads(desktop.d.run("hyprctl", "-j", "cursorpos"))
            if abs(pos["x"]-gx) > 6 or abs(pos["y"]-gy) > 6:
                raise Pause("Курсор сместился. Сверяю экран…")
            checkpoint(self.stop)
            desktop.d.run("ydotool", "click", "--next-delay", "55", "0xC0")
        except RuntimeError as exc:
            if "connect socket" not in str(exc):
                raise
            self.seen = False
            ensure_mouse(self.stop)
            raise Pause("Ввод мыши восстановлен. Обновляю снимок…") from None

    def park(self, area):
        """Move the in-game custom pointer out of the piece image after input."""
        self.check()
        x, y, n = area
        if x >= 12:
            self._move(self.output.x+x-10, self.output.y+y+n//2)
