"""Adapted from ../chess-fast/engine.py. One UCI session for perft, FEN and MultiPV."""
from __future__ import annotations

import queue
import random
import re
import subprocess
import threading
import time

from local import Pause, checkpoint, STOCKFISH, NO_WINDOW

MOVE = re.compile(r"[a-h][1-8][a-h][1-8][qrbn]?")
INITIAL = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR"
FILES = "abcdefgh"
SQUARES = tuple(f + r for r in "87654321" for f in FILES)


def placement(fen):
    cells = "".join("."*int(c) if c.isdigit() else c for c in fen.split()[0] if c != "/")
    return dict(zip(SQUARES, cells, strict=True))


def project(board, move):
    """Project only a Stockfish-validated legal move, including special captures."""
    new = board.copy()
    src, dst = move[:2], move[2:4]
    piece = board[src]
    if piece.lower() == "p" and board[dst] == "." and src[0] != dst[0]:
        new[dst[0]+src[1]] = "."
    if piece.lower() == "k" and abs(ord(src[0])-ord(dst[0])) == 2:
        a, b = ("h", "f") if dst[0] == "g" else ("a", "d")
        new[b+src[1]], new[a+src[1]] = board[a+src[1]], "."
    if len(move) == 5:
        piece = move[4].upper() if piece.isupper() else move[4]
    new[src], new[dst] = ".", piece
    return new


def elo_range(options):
    for line in options:
        if line.startswith("option name UCI_Elo "):
            if match := re.search(r"min (\d+) max (\d+)", line):
                return tuple(map(int, match.groups()))
    raise Pause("Stockfish не сообщил диапазон UCI_Elo.")


def probe():
    data = subprocess.run([STOCKFISH], creationflags=NO_WINDOW, input="uci\nquit\n", text=True, capture_output=True,
                          timeout=6, check=True).stdout
    return elo_range(data.splitlines())


class Engine:
    def __init__(self, elo, mistakes, stop):
        self.elo, self.mistakes, self.stop = elo, mistakes, stop
        self.out = queue.Queue()
        self.proc = subprocess.Popen([STOCKFISH], creationflags=NO_WINDOW, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     text=True, bufsize=1)
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        try:
            self.send("uci")
            self.minimum, self.maximum = elo_range(self.until("uciok"))
            self.send("setoption name UCI_LimitStrength value true")
            self.send(f"setoption name UCI_Elo value {min(self.maximum, max(self.minimum, elo))}")
            self.send("setoption name MultiPV value 3")
            self.ready()
        except BaseException:
            self.close()
            raise

    def _read(self):
        for line in self.proc.stdout:
            self.out.put(line.strip())
        self.out.put(None)

    def send(self, command):
        print(command, file=self.proc.stdin, flush=True)

    def until(self, prefix):
        lines = []
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            checkpoint(self.stop)
            try:
                line = self.out.get(timeout=0.05)
            except queue.Empty:
                continue
            if line is None:
                raise Pause("Stockfish завершился.")
            lines.append(line)
            if line.startswith(prefix):
                return lines
        raise Pause("Stockfish не отвечает.")

    def ready(self):
        self.send("isready")
        self.until("readyok")

    def new_game(self, moves=()):
        self.send("ucinewgame")
        self.ready()
        self.history = []
        self._sync()
        for move in moves:
            self.push(move)

    def _position(self):
        moves = " moves " + " ".join(self.history) if self.history else ""
        self.send("position startpos" + moves)

    def _sync(self):
        self._position()
        self.send("d")
        self.fen = self.until("Fen:")[-1][5:]
        self.board = placement(self.fen)
        self.white = self.fen.split()[1] == "w"
        self.send("go perft 1")
        perft = self.until("Nodes searched:")
        self.legal = tuple(line.split(":")[0] for line in perft
                           if line.endswith(": 1") and MOVE.fullmatch(line[:-3]))
        if len(self.legal) != int(perft[-1].split()[-1]):
            raise Pause("Не удалось проверить легальные ходы.")

    def push(self, move):
        if move not in self.legal:
            raise Pause("История содержит нелегальный ход.")
        expected = project(self.board, move)
        self.history.append(move)
        self._sync()
        if self.board != expected:
            raise Pause("Расстановка расходится с FEN движка.")

    def undo_pending(self, move):
        if not self.history or self.history[-1] != move:
            raise Pause("Сверяю историю партии…")
        self.history.pop()
        self._sync()

    def push_san(self, text):
        """Resolve OCR algebraic notation against the current legal UCI list."""
        token = text.lower().rstrip("+#").replace("0","o")
        if token in ("o-o", "o-o-o"):
            rank = "1" if self.white else "8"
            self.push("e"+rank+("g" if token == "o-o" else "c")+rank)
            return
        choices = []
        for move in self.legal:
            src, dst = move[:2], move[2:4]
            piece = self.board[src].lower()
            capture = self.board[dst] != "." or (piece == "p" and src[0] != dst[0])
            suffix = ("x" if capture else "") + dst
            if len(move) == 5:
                suffix += "=" + move[4]
            if piece == "p":
                matches = token == ((src[0] if capture else "") + suffix)
            else:
                matches = any(token == piece + hint + suffix for hint in ("",src[0],src[1],src))
            if matches:
                choices.append(move)
        if len(choices) != 1:
            raise Pause("Не удалось подтвердить запись партии. Укажите полную историю UCI.")
        self.push(choices[0])

    def choose(self):
        number = len(self.history)//2 + 1
        rank = "2" if self.mistakes and number % self.mistakes == 0 else "1"
        start = time.monotonic()
        if self.mistakes and self.elo < self.minimum and random.random() < 1-self.elo/self.minimum:
            move = random.choice(self.legal)
        else:
            self._position()
            self.send("go movetime 100")
            lines = {}
            for line in self.until("bestmove"):
                match = re.search(r"\bmultipv (\d+) .*\bpv (\S+)", line)
                if match:
                    lines[match[1]] = match[2]
            move = lines.get(rank, line.split()[1])
        if move not in self.legal:
            raise Pause("Движок не вернул легальный ход.")
        return move, round((time.monotonic()-start)*1000)

    def close(self):
        try:
            if self.proc.poll() is None:
                self.send("quit")
                self.proc.wait(timeout=1)
        except (BrokenPipeError, subprocess.TimeoutExpired):
            self.proc.kill()
            self.proc.wait()
        self.reader.join(timeout=1)
        self.proc.stdin.close()
        self.proc.stdout.close()
