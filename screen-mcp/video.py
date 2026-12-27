"""Screen Pilot. Live MJPEG in RAM, with a read-only, user-local frame socket."""
from __future__ import annotations

from collections import deque
import fcntl
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import threading
import time

from desktop import bounds

ROOT = Path(os.environ["XDG_RUNTIME_DIR"]) / "screen-pilot"
SOCKET = ROOT / "frames.sock"
PAUSE = ROOT / "paused"
MAX_FRAME = 12 * 1024 * 1024
RATES = (10, 20, 30, 60)
MAX_RING = 64 * 1024 * 1024


def ensure_enabled():
    if PAUSE.exists():
        raise RuntimeError("Desktop access paused by user. Resume in Screen Pilot")


def recorder(monitor, fps, fd):
    # A dedicated fd keeps status messages out of the MJPEG bitstream.
    _, _, width, height = bounds(monitor)
    # Select the first sample in each time slot. The fps filter buffers a future
    # frame, and codec frame threading adds a further frame of latency.
    select = f"select='isnan(prev_selected_t)+gt(floor(t*{fps}),floor(prev_selected_t*{fps}))'"
    return ["wf-recorder", "-o", monitor["name"], "-D", "--no-dmabuf",
            "-F", f"{select},scale={width}:{height}:flags=fast_bilinear",
            "-c", "mjpeg", "-x", "yuvj444p", "-p", "threads=2",
            "-p", "thread_type=slice", "-p", "qmin=3", "-p", "qmax=5", "-m", "mjpeg", "-f", f"pipe:{fd}"]


def frames(reader):
    """Parse the encoder's elementary MJPEG stream across arbitrary pipe reads."""
    buf = bytearray()
    offset = 0
    while chunk := reader.read(131072):
        buf.extend(chunk)
        while True:
            end = buf.find(b"\xff\xd9", offset)
            if end < 0:
                if len(buf) > MAX_FRAME:
                    raise RuntimeError("Слишком большой кадр MJPEG")
                offset = max(0, len(buf)-1)
                break
            if end + 2 > MAX_FRAME or not buf.startswith(b"\xff\xd8"):
                raise RuntimeError("Повреждён видеопоток MJPEG")
            yield bytes(buf[:end+2])
            del buf[:end+2]
            offset = 0


class History:
    def __init__(self, monitor=None):
        self.monitor = monitor
        self.items = deque()
        self.total = self.size = 0
        self.error = None
        self.started = time.monotonic()
        self.lock = threading.Condition()

    def push(self, data):
        with self.lock:
            now = time.monotonic()
            self.total += 1
            self.size += len(data)
            self.items.append((now, data))
            self.lock.notify_all()
            while self.size > MAX_RING or self.items[0][0] < now-3 or len(self.items) > 181:
                self.size -= len(self.items.popleft()[1])

    def snapshot(self, count=0, span_ms=0, after=0):
        with self.lock:
            if count and not self.monitor:
                raise RuntimeError("No active video stream")
            if after and not self.lock.wait_for(
                lambda: self.items and self.items[-1][0] >= after, timeout=0.22
            ):
                raise RuntimeError("No fresh frame after input")
            recent = list(self.items)
            now = time.monotonic()
            age = round((now-recent[-1][0])*1000) if recent else None
            error = self.error
            if self.monitor and (age is None or age > 3000) and now-self.started > 3:
                error = error or "Нет свежих кадров от wf-recorder"
            fps = 0
            if len(recent) > 1:
                fps = round((len(recent)-1)/max(0.001, recent[-1][0]-recent[0][0]), 1)
            meta = dict(frames=self.total, age_ms=age, fps=fps, error=error, output=None)
            if self.monitor:
                meta.update(output=self.monitor["name"], rect=list(bounds(self.monitor)))
            if not count:
                return meta, []
            if error or age is None or age > 500:
                raise RuntimeError(error or "Video unavailable or stale")
            start = max(recent[0][0], recent[-1][0]-span_ms/1000)
            chosen = []
            for i in reversed(range(count)):
                target = recent[-1][0] - (recent[-1][0]-start)*i/max(count-1, 1)
                item = min(recent, key=lambda v: abs(v[0]-target))
                if not chosen or chosen[-1][0] != item[0]:
                    chosen.append(item)
            meta["ages_ms"] = [round((now-t)*1000) for t, _ in chosen]
            return meta, [data for _, data in chosen]


class Stream:
    def __init__(self):
        ROOT.mkdir(mode=0o700, exist_ok=True)
        if ROOT.stat().st_uid != os.getuid() or ROOT.stat().st_mode & 0o077:
            raise RuntimeError("Нужен личный каталог Screen Pilot с правами 0700")
        self.guard = (ROOT / "app.lock").open("a")
        try:
            fcntl.flock(self.guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.guard.close()
            raise RuntimeError("Screen Pilot уже запущен") from None
        SOCKET.unlink(missing_ok=True)
        self.listener = socket.socket(socket.AF_UNIX)
        try:
            self.listener.bind(str(SOCKET))
            self.listener.listen(4)
        except OSError:
            self.listener.close()
            self.guard.close()
            raise
        self.listener.settimeout(0.25)
        self.process = None
        self.history = History()
        self.closed = threading.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        while not self.closed.is_set():
            try:
                conn, _ = self.listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            with conn:
                conn.settimeout(0.7)
                try:
                    self._reply(conn)
                except (OSError, ValueError, RuntimeError) as exc:
                    try:
                        conn.sendall(json.dumps({"error": str(exc)}).encode()+b"\n")
                    except OSError:
                        pass

    def _reply(self, conn):
        with conn.makefile("rb") as reader:
            count, span, after_ns = map(int, reader.readline(64).split())
        if not 0 <= count <= 6 or not 0 <= span <= 3000:
            raise ValueError("Invalid video request")
        ensure_enabled()
        history = self.history
        meta, data = history.snapshot(count, span, after_ns / 1e9)
        meta["sizes"] = [len(d) for d in data]
        conn.sendall(json.dumps(meta).encode()+b"\n")
        for d in data:
            ensure_enabled()
            if history is not self.history:
                return
            conn.sendall(d)

    def start(self, monitor, fps):
        ensure_enabled()
        if fps not in RATES:
            raise ValueError("Expected 10, 20, 30 or 60 fps")
        self.stop()
        history = self.history = History(monitor)
        read_fd, write_fd = os.pipe()
        try:
            self.process = subprocess.Popen(
                recorder(monitor, fps, write_fd), pass_fds=(write_fd,),
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        except Exception:
            os.close(read_fd)
            self.history = History()
            raise
        finally:
            os.close(write_fd)
        threading.Thread(target=self._read, args=(history, self.process, read_fd), daemon=True).start()

    @staticmethod
    def _read(history, proc, fd):
        errors = deque(maxlen=3)

        def drain():
            with proc.stderr:
                for line in proc.stderr:
                    errors.append(line.decode(errors="replace").strip()[:180])

        logger = threading.Thread(target=drain, daemon=True)
        logger.start()
        try:
            with os.fdopen(fd, "rb", buffering=0) as reader:
                for frame in frames(reader):
                    history.push(frame)
            logger.join(0.2)
            history.error = "wf-recorder: " + (errors[-1] if errors else "Поток завершён")
        except (OSError, RuntimeError) as exc:
            history.error = str(exc)
            proc.terminate()

    def latest(self):
        h = self.history
        with h.lock:
            return (h.total, h.items[-1][1]) if h.items else None

    def stats(self):
        return self.history.snapshot()[0]

    def paused(self):
        return PAUSE.exists()

    def set_paused(self, value):
        if value:
            PAUSE.touch(mode=0o600)
            self.stop()
        else:
            PAUSE.unlink(missing_ok=True)

    def stop(self):
        proc, self.process = self.process, None
        self.history = History()
        if proc is not None:
            proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=0.45)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()

    def close(self):
        if self.closed.is_set():
            return
        self.closed.set()
        self.listener.close()
        self.stop()
        SOCKET.unlink(missing_ok=True)
        self.guard.close()


def request(count=0, span_ms=0, after_ns=0):
    """Read metadata or sample recent frames from the active GUI."""
    ensure_enabled()
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(1.5)
        sock.connect(str(SOCKET))
        sock.sendall(f"{count} {span_ms} {after_ns}\n".encode())
        with sock.makefile("rb") as reader:
            meta = json.loads(reader.readline(4096))
            sizes = meta.pop("sizes", [])
            if "frames" not in meta or (count and not sizes) or len(sizes) > count:
                raise RuntimeError(meta.get("error") or "No video frames")
            data = []
            for n in sizes:
                if not 0 < n <= MAX_FRAME:
                    raise ValueError("Invalid frame size")
                frame = reader.read(n)
                if len(frame) != n:
                    raise RuntimeError("Video stream interrupted")
                data.append(frame)
            return meta, data
