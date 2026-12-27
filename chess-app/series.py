"""Stop-aware game loop. An uncertain screen blocks input, never the next read."""
from __future__ import annotations

from dataclasses import dataclass
import time

from PIL import ImageChops

from engine import Engine
from local import Pause, checkpoint
import panels
from board_vision import opening, sample, cell, detect, promotion_option


@dataclass
class Score:
    target: int
    win: int = 0
    loss: int = 0
    draw: int = 0

    @property
    def played(self):
        return self.win + self.loss + self.draw

    def record(self, result):
        if result in ("win", "loss", "draw"):
            setattr(self, result, getattr(self, result) + 1)

    def report(self):
        return (f"Задано {self.target}   ·   Сыграно {self.played}   ·   "
                f"Побед {self.win}   ·   Поражений {self.loss}   ·   Ничьих {self.draw}")


def crop_board(im, area):
    x, y, n = area
    return im.crop((x, y, x+n, y+n))


def changed(im, fresh, point, radius):
    a, b = map(round, point)
    box = (a-radius, b-radius, a+radius, b+radius)
    diff = ImageChops.difference(im.crop(box), fresh.crop(box)).convert("L")
    return sum(diff.histogram()[30:]) > .04*diff.width*diff.height


def anchors(im, area):
    """Fingerprint the player name, game header and controls, excluding move history."""
    x, y, n = area
    left = max(0, x-round(.45*n))
    right = min(im.width, x+round(1.4*n))
    h = round(.09*n)
    boxes = [(left, y, x, y+h), (left, y+n-h, x, y+n), (x+n, y, right, y+h)]
    return tuple(im.crop(box).resize((96, 20)).convert("L").tobytes() for box in boxes)


class Series:
    def __init__(self, screen, area, count, elo, mistakes, notify, history=(), model=None, theme=None,
                 *, response_seconds=0):
        self.screen, self.stop, self.area = screen, screen.stop, area
        self.notify = notify
        self.score = Score(count)
        self.elo, self.mistakes = elo, mistakes
        self.response_seconds = response_seconds
        self.reply_at = 0
        self.planned_move = None
        self.proposal_time = 0
        self.history = history
        self.theme = theme
        self.model = model
        self.phase = "entry"
        self.white = None
        self.pending = self.before = self.retry = None
        self.picker_sent = False
        self.retried = False
        self.last_status = None
        self.last_panel = 0
        self.trusted = None
        self.deadline = 0
        self.uncertain = 0
        self.proposal = None
        self.last_button = None
        self.last_request = None
        self.last_find = self.last_replay = -100.
        self.preview_area = None
        self.preview_time = 0

    def status(self, text):
        if self.last_status != text:
            self.notify("status", text)
            self.last_status = text

    def run(self):
        self.status("Подключение к Stockfish…")
        self.engine = Engine(self.elo, self.mistakes, self.stop)
        failures = 0
        try:
            while self.score.played < self.score.target:
                checkpoint(self.stop)
                try:
                    try:
                        frame = self.screen.grab()
                    except RuntimeError as err:
                        raise Pause("Нет снимка. Повторяю захват выбранного монитора…") from err
                    self.step(frame)
                except Pause as err:
                    if self.engine.proc.poll() is not None:
                        raise
                    failures += 1
                    self.trusted = self.proposal = None
                    self.status(str(err))
                    # Retry from fresh pixels. Keep the same process, score and history.
                    checkpoint(self.stop, min(.85, .14 * failures))
                    continue
                failures = 0
                delay = .045 if self.proposal or self.pending else .125
                if self.score.played < self.score.target:
                    checkpoint(self.stop, delay)
        finally:
            self.engine.close()

    def locate(self, im):
        """Reacquire only on the selected output. Never use a previous window's clicks."""
        if time.monotonic() - self.last_find < .65:
            return False
        self.last_find = time.monotonic()
        area = detect(im, allow_overlay=self.phase != "active")
        if area is None or area == self.area:
            return False
        if self.phase == "active":
            r = self.theme.read(sample(im, area), self.white)
            if not (r.fits(self.engine.board) or r.candidates(self.engine.board, self.engine.legal)
                    or (self.before and r.fits(self.before))):
                return False
        self.area = area
        self.trusted = self.proposal = None
        self.uncertain = 0
        return True

    def preview(self, im):
        if self.area != self.preview_area or time.monotonic() - self.preview_time > .8:
            self.preview_time = time.monotonic()
            self.preview_area = self.area
            self.notify("tracking", (im, self.area))

    def button(self, im, point, kind):
        # Suppress repeated frames of the old button while the server transitions.
        now = time.monotonic()
        if self.last_button == kind and now < self.deadline:
            return
        fresh = self.screen.grab()
        if changed(im, fresh, point, max(12, self.area[2]//24)):
            raise Pause("Кнопка перемещается. Жду стабильный кадр…")
        self.screen.click(point, button=True)
        self.last_button = kind
        self.phase = "transition"
        self.deadline = time.monotonic()+5
        self.screen.park(self.area)
        self.status("Ожидание соперника…")
        self.uncertain = 0

    def enter(self, im):
        if self.phase == "entry" or self.phase == "transition":
            if not sample(im, self.area).grid:
                self.locate(im)
        self.preview(im)
        panel = panels.inspect(im, self.area)
        if panel.searching:
            self.phase = "transition"
            self.last_button = None
            self.status("Идёт поиск соперника…")
            return
        if panel.again and (self.phase != "entry" or panel.result):
            self.history = ()
            self.button(im, panel.again, "again")
            return
        if panel.play and not panel.ended:
            if self.last_button == "play" and time.monotonic() < self.deadline:
                return
            # Only start matchmaking from a real chessboard in its starting position.
            self.engine.new_game()
            scan = sample(im, self.area)
            _, self.theme = opening(self.engine, scan, panels.coordinate_side(im, self.area))
            if self.engine.history:
                raise Pause("Жду начальную позицию на экране выбора игры…")
            self.history = ()
            self.button(im, panel.play, "play")
            return
        if panel.playing:
            self.attach(im, panel)
            return
        self.uncertain += 1
        if self.uncertain > 1:
            self.locate(im)
        if self.phase == "again":
            self.status("Ожидание Play Again…")
        else:
            self.status("Жду кнопку игры или панель соперника…")

    def attach(self, im, panel):
        observed = time.monotonic()
        scan = sample(im, self.area)
        if not scan.grid:
            raise Pause("Жду появления доски…")
        labels = panels.coordinate_side(im, self.area)
        self.engine.new_game(self.history)
        # A freshly paired game has no history. Don't OCR decorative icons/timers
        # as SAN. For an existing game prefer a complete, legal scoresheet.
        if self.phase == "entry" and not self.history:
            tokens = panels.move_list(im, self.area)
            if tokens:
                try:
                    for token in tokens:
                        self.engine.push_san(token)
                except Pause:
                    self.engine.new_game()
        try:
            side, theme = opening(self.engine, scan, labels, self.theme)
        except Pause:
            if self.history or not self.engine.history:
                raise
            self.engine.new_game()
            side, theme = opening(self.engine, scan, labels, self.theme)
        self.white, self.theme = side, theme
        self.validate_turn(panel)
        self.phase = "active"
        self.schedule_reply(observed)
        self.history = ()
        self.last_button = self.last_request = None
        self.remember(im, panel)
        self.pending = self.before = self.retry = self.proposal = None
        self.retried = False
        self.uncertain = 0
        self.status("Играю белыми" if side else "Играю чёрными")

    def validate_turn(self, panel):
        if panel.turn is not None and panel.turn != (self.engine.white == self.white):
            raise Pause("Сверяю очередь хода с доской…")

    def remember(self, im, panel):
        self.last_panel = time.monotonic()
        self.trusted = anchors(im, self.area) if panel.turn is None else None

    def verdict(self, im, panel):
        self.status("Читаю результат партии…")
        if not panel.result:
            return
        checkpoint(self.stop, .12)
        fresh = self.screen.grab()
        other = panels.inspect(fresh, self.area, self.white)
        if other.result != panel.result:
            raise Pause("Жду окончательного результата партии…")
        self.score.record(panel.result)
        self.phase = "again"
        self.trusted = self.last_button = None
        self.deadline = 0
        self.uncertain = 0
        self.white = None
        self.pending = self.before = self.proposal = None
        if self.score.played < self.score.target:
            self.status(f"Сыграно {self.score.played} из {self.score.target}. Ожидание Play Again…")

    def read(self, im):
        return self.theme.read(sample(im, self.area), self.white)

    def verify_panel(self, im):
        # The unchanged panel was already read during attachment. Results that
        # cover the board go directly to reconcile(), bypassing this cache.
        if (self.trusted and not self.uncertain and self.engine.legal
                and time.monotonic()-self.last_panel < 3
                and self.trusted == anchors(im, self.area)):
            return True
        fast = bool(self.engine.legal and not self.uncertain)
        p = panels.inspect(im, self.area, self.white, controls_only=fast)
        if fast and not p.playing and not p.searching and not p.ended:
            p = panels.inspect(im, self.area, self.white)
        if p.ended:
            self.verdict(im, p)
            return False
        if not p.playing:
            self.trusted = None
            self.last_panel = 0
            self.status("Жду панель соперника…")
            return False
        self.validate_turn(p)
        self.remember(im, p)
        return True

    def schedule_reply(self, observed):
        self.planned_move = None
        self.reply_at = observed + self.response_seconds

    def play(self, im):
        # Keep polling the board while the timer runs, including game-over screens.
        if self.planned_move is None:
            self.planned_move = self.retry or self.engine.choose()[0]
        remaining = self.reply_at - time.monotonic()
        if remaining > 0 and not self.retry:
            self.status(f"До хода {remaining:.1f} с".replace(".", ","))
            return
        self.status("Свой ход…")
        move = self.planned_move
        fresh = self.screen.grab()
        if not self.read(fresh).fits(self.engine.board):
            raise Pause("Сверяю изменившуюся позицию…")
        if anchors(im, self.area) != anchors(fresh, self.area):
            if not self.verify_panel(fresh):
                return
        self.screen.click(cell(self.area, move[:2], self.white))
        checkpoint(self.stop, .06)
        self.screen.click(cell(self.area, move[2:4], self.white))
        self.pending = move
        self.planned_move = None
        self.before = self.engine.board
        self.retried = self.retry is not None
        self.retry = None
        self.picker_sent = False
        self.engine.push(move)
        self.screen.park(self.area)
        self.deadline = time.monotonic()+1.6
        self.status("Ожидание ответа…")

    def replay_missing(self, im, reading, panel):
        """Recover missed plies only if the scoresheet extends our known game."""
        if not panel.playing or not reading or time.monotonic()-self.last_replay < 3:
            return False
        self.last_replay = time.monotonic()
        tokens = panels.move_list(im, self.area)
        engine = self.engine
        previous = engine.history.copy()
        if len(tokens) <= len(previous):
            return False
        accepted = False
        try:
            engine.new_game()
            for i, token in enumerate(tokens):
                engine.push_san(token)
                if i < len(previous) and engine.history[i] != previous[i]:
                    return False
            last = engine.history[-1]
            if len(reading.marks) == 2 and reading.marks != {last[:2],last[2:4]}:
                return False
            self.validate_turn(panel)
            if not reading.fits(engine.board) or not self.read(self.screen.grab()).fits(engine.board):
                return False
            accepted = True
            self.schedule_reply(self.last_replay)
            self.pending = self.before = self.retry = self.proposal = self.trusted = None
            self.uncertain = 0
            self.status("Позиция восстановлена.")
            return True
        finally:
            if not accepted and not self.stop.is_set():
                engine.new_game(previous)

    def reconcile(self, im, reading):
        """The opponent may already have replied before the first post-click frame."""
        engine = self.engine
        candidates = reading.candidates(engine.board, engine.legal) if reading else []
        if self.pending and len(self.pending) == 5 and reading and not self.picker_sent:
            option = promotion_option(reading, self.pending, self.white)
            if option:
                fresh = self.screen.grab()
                if promotion_option(self.read(fresh), self.pending, self.white) == option:
                    self.screen.click(cell(self.area, option, self.white))
                    self.picker_sent = True
                    self.screen.park(self.area)
                return
        if candidates and engine.white != self.white:
            signature = (tuple(candidates), frozenset(reading.marks))
            if self.proposal != signature:
                self.proposal = signature
                self.proposal_time = time.monotonic()
                return
            if len(candidates) == 1:
                move = candidates[0]
            elif self.model and self.last_request != (engine.fen, signature):
                checkpoint(self.stop)
                self.last_request = (engine.fen, signature)
                self.status("Уточнение фрагмента доски…")
                move = self.model.identify(crop_board(im, self.area), candidates, self.white)
                current = self.read(self.screen.grab())
                if move not in candidates or move not in current.candidates(engine.board, engine.legal):
                    raise Pause("Сверяю ответ модели с текущей доской…")
            else:
                raise Pause("Различаю несколько вариантов. Жду более чёткий кадр…")
            engine.push(move)
            self.schedule_reply(self.proposal_time)
            self.pending = self.before = self.proposal = None
            self.uncertain = 0
            return
        self.proposal = None
        self.uncertain += 1
        if self.uncertain >= 3 or (not reading and self.uncertain == 1):
            if self.uncertain >= 3 and self.locate(im):
                self.preview(im)
                return
            if self.pending and reading and time.monotonic() < self.deadline:
                return
            panel = panels.inspect(im, self.area, self.white)
            if panel.ended:
                self.verdict(im, panel)
                return
            if self.uncertain < 3:
                return
            # A lost click must not leave Stockfish one ply ahead. Only repeat
            # once, after two identical pre-move positions and a live panel.
            if (self.pending and not self.retried and self.before and reading
                    and reading.fits(self.before) and panel.playing and panel.turn is not False
                    and self.read(self.screen.grab()).fits(self.before)):
                self.engine.undo_pending(self.pending)
                self.retry = self.pending
                self.pending = self.before = self.trusted = None
                self.uncertain = 0
                return
            if self.replay_missing(im, reading, panel):
                return
            raise Pause("Восстанавливаю позицию по новым кадрам…")

    def step(self, im):
        checkpoint(self.stop)
        if self.score.played >= self.score.target:
            return
        if self.area is None or self.area[0]+self.area[2] > im.width or self.area[1]+self.area[2] > im.height:
            if not self.locate(im):
                raise Pause("Ищу доску RoChess на выбранном мониторе…")
        if self.phase != "active":
            self.enter(im)
            return
        self.preview(im)
        try:
            reading = self.read(im)
        except Pause:
            reading = None
        if not reading or not reading.fits(self.engine.board):
            self.reconcile(im, reading)
            return
        self.pending = self.before = self.proposal = None
        own_turn = self.white == self.engine.white
        if own_turn or time.monotonic()-self.last_panel > 2 or not self.engine.legal or self.uncertain:
            if not self.verify_panel(im):
                return
        self.uncertain = 0
        if not self.engine.legal:
            self.status("Ожидание итога в RoChess…")
        elif own_turn:
            self.play(im)
        else:
            self.status("Ожидание хода соперника…")
