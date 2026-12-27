"""Find the checkerboard, learn this theme locally and verify legal placements."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PIL import Image

from engine import SQUARES, project
from local import Pause


def _lines(profile, min_step, max_step):
    # Hough-like vote for seven equally spaced inner edges. Include the outer
    # pair in the score, but allow borders with the same colour as the board.
    peaks = np.where((profile[1:-1] >= profile[2:]) &
                     (profile[1:-1] > profile[:-2]))[0] + 1
    peaks = peaks[np.argsort(profile[peaks])[-75:]]
    if len(peaks) < 5:
        return []
    first, last = np.meshgrid(peaks, peaks)
    step = (last-first)/6
    ok = ((step >= min_step) & (step <= max_step) &
          (first-step >= -2) & (last+step <= len(profile)+2))
    step, start = step[ok], first[ok]-step[ok]
    smooth = np.maximum.reduce([np.roll(profile, i) for i in (-2,-1,0,1,2)])
    ix = np.rint(start[:,None]+step[:,None]*np.arange(9)).astype(int)
    scores = smooth[ix.clip(0, len(profile)-1)]
    quality = scores.mean(axis=1) + np.percentile(scores, 25, axis=1)
    quality += .4 * profile[ix[:,1:-1].clip(0, len(profile)-1)].mean(axis=1)
    return [(start[i], step[i], quality[i]) for i in np.argsort(-quality)[:30]]


def detect(im, *, allow_overlay=False):
    arr = np.asarray(im.convert("L"), dtype=np.int16)
    bound = min(im.size)
    axes = []
    for axis in (1, 0):
        edges = np.abs(np.diff(arr, axis=axis)) > 14
        profile = np.r_[0, edges.sum(axis=1-axis)]
        axes.append(_lines(profile, 24, bound/8+.5))
    # Filter all possible grids together. Running the full piece classifier
    # hundreds of times on menus or a partially covered board blocked the loop.
    guesses = {}
    for x, dx, a in axes[0]:
        for y, dy, b in axes[1]:
            if abs(dx-dy) > 1.2:
                continue
            n = min(bound, round(4*(dx+dy)))
            area = max(0, min(im.width-n, round(x))), max(0, min(im.height-n, round(y))), n
            guesses[area] = max(guesses.get(area, 0), (a+b)*n)
    if not guesses:
        return None
    ordered = sorted(guesses, key=guesses.get, reverse=True)
    xx, yy, sizes = np.array(ordered).T
    rows, cols = np.indices((8,8)).reshape(2,64)
    px = (xx[:,None]+(cols+.105)*sizes[:,None]/8).astype(int)
    py = (yy[:,None]+(rows+.105)*sizes[:,None]/8).astype(int)
    samples = arr[py,px]
    even = (rows+cols)%2 == 0
    c0 = np.median(samples[:,even], axis=1)
    c1 = np.median(samples[:,~even], axis=1)
    expected = np.where(even, c0[:,None], c1[:,None])
    matches = (abs(samples-expected)<18).sum(axis=1)
    plausible = (abs(c0-c1) > 14) & (matches >= (37 if allow_overlay else 45))
    partial = None
    for i in np.flatnonzero(plausible)[:6]:
        area = ordered[i]
        scan = sample(im, area)
        if scan.grid:
            return area
        if partial is None and allow_overlay:
            # Results can obscure the middle ranks. The outer ring must still
            # be checkered, and input always requires a separate panel check.
            border = (rows == 0) | (cols == 0) | (rows == 7) | (cols == 7)
            if np.count_nonzero(abs(samples[i,border]-expected[i,border]) < 18) >= 24:
                partial = area
    return partial


def cell(area, square, white):
    x, y, n = area
    i = SQUARES.index(square)
    if not white:
        i = 63-i
    return x+(i%8+.5)*n/8, y+(i//8+.5)*n/8


@dataclass
class Scan:
    grid: bool
    marked: set[int]
    occupied: np.ndarray
    tone: np.ndarray
    features: np.ndarray

    def indices(self, white):
        return SQUARES if white else SQUARES[::-1]

    def highlights(self, white):
        return {self.indices(white)[i] for i in self.marked}


def sample(im, area):
    x, y, n = area
    if n < 192 or min(x,y) < 0 or x+n > im.width or y+n > im.height:
        raise Pause("Область должна содержать все 64 клетки.")
    rgb = im.crop((x, y, x+n, y+n)).resize((320,320), Image.Resampling.BILINEAR)
    cells = np.asarray(rgb, dtype=np.float32).reshape(8,40,8,40,3).transpose(0,2,1,3,4).reshape(64,40,40,3)
    u, v = np.indices((40,40))
    corner = (np.abs(u-19.5)>14) & (np.abs(v-19.5)>14) & (np.abs(u-19.5)<19) & (np.abs(v-19.5)<19)
    bg = np.median(cells[:,corner], axis=1)
    parity = np.indices((8,8)).sum(axis=0).ravel()%2
    colors = np.array([np.median(bg[parity==k], axis=0) for k in (0,1)])
    distance = np.max(abs(bg-colors[parity]), axis=1)
    marked = set(np.flatnonzero(distance > 21).tolist())
    grid = bool(np.max(abs(colors[0]-colors[1])) > 18 and len(marked) <= 8)
    # Exclude the four coordinate labels. Soft foreground mask makes a change
    # of square colour largely irrelevant, including the last-move highlight.
    pix = cells[:,4:36,4:36]
    delta = np.max(abs(pix-bg[:,None,None,:]), axis=3)
    alpha = ((delta-15)/30).clip(0,1)
    alpha[:,(abs(u[:32,:32]-15.5)>11) & (abs(v[:32,:32]-15.5)>11)] = 0
    gray = pix.mean(axis=3)
    # White pieces on a pale square can have almost no contrast inside their
    # outline. Recover the enclosed pixels bounded on all four sides.
    mask = alpha > .72
    inside = (np.maximum.accumulate(mask, axis=1) &
              np.maximum.accumulate(mask[:,::-1],axis=1)[:,::-1] &
              np.maximum.accumulate(mask, axis=2) &
              np.maximum.accumulate(mask[:,:,::-1],axis=2)[:,:,::-1])
    alpha[inside] = 1.
    occupied = alpha.mean(axis=(1,2)) > .067
    tone = (gray[:,9:25,9:23]).mean(axis=(1,2))
    # Compare blurred light/dark shapes, with a smaller term for the silhouette.
    value = np.stack([alpha*(gray-128)/128, alpha*.36], axis=3)
    features = value.reshape(64,16,2,16,2,2).mean(axis=(2,4)).reshape(64,-1)
    return Scan(grid, marked, occupied, tone, features)


def occupancy(board, order):
    return np.array([board[s] != "." for s in order])


def white_below(scan, board, labels):
    order = np.array([board[s] for s in SQUARES])
    votes = []
    for white in (True, False):
        values = scan.tone if white else scan.tone[::-1]
        ow = np.isin(order, list("PNBRQK"))
        ob = np.isin(order, list("pnbrqk"))
        if np.median(values[ow])-np.median(values[ob]) > 26:
            votes.append(white)
    if len(votes) != 1 or (labels is not None and votes[0] != labels):
        raise Pause("Не совпадают цвет фигур и координаты. Проверьте область.")
    return votes[0]


@dataclass
class Reading:
    # For each square, the set of locally plausible symbols (usually one).
    allowed: dict[str, set[str]]
    marks: set[str]

    def fits(self, board):
        return all(piece in self.allowed[square] for square, piece in board.items())

    def candidates(self, board, legal):
        matches = [move for move in legal if self.fits(project(board, move))]
        if len(self.marks) >= 2:
            supported = [m for m in matches if {m[:2], m[2:4]} <= self.marks]
            if supported or len(self.marks) == 2:
                return supported
        return matches


class Theme:
    """Learn from the initial position or a verified UCI replay."""
    def __init__(self, scan, board, white, replay=False):
        if not scan.grid:
            raise Pause("Сетка доски не распознана.")
        order = scan.indices(white)
        if not np.array_equal(scan.occupied, occupancy(board, order)):
            raise Pause("Расстановка не совпадает с начальной.")
        self.templates = {}
        for i, sq in enumerate(order):
            if board[sq] != ".":
                self.templates.setdefault(board[sq], []).append(scan.features[i])
        if replay:
            # Check the colour of every occupied cell independently of shape.
            light = [scan.tone[i] for i,s in enumerate(order) if board[s].isupper()]
            dark = [scan.tone[i] for i,s in enumerate(order) if board[s].islower()]
            if min(light) <= max(dark)+10:
                raise Pause("Цвета фигур не совпадают с записью партии.")
        elif len(self.templates) != 12:
            raise Pause("Нужна начальная позиция для образцов фигур.")
        # Reject badly aligned boards and unrelated chess positions.
        for name, examples in self.templates.items():
            vectors = np.array(examples)
            if np.max(abs(vectors-vectors.mean(axis=0)).mean(axis=1)) > .105:
                raise Pause("Фигуры не совпадают с образцами. Уточните границы доски.")
        self.symbols = np.array(list(self.templates))
        self.starts = np.cumsum([0] + [len(v) for v in self.templates.values()][:-1])
        self.refs = np.concatenate(list(self.templates.values()))
        if not self.read(scan, white).fits(board):
            raise Pause("Не удалось проверить образцы фигур.")

    def read(self, scan, white):
        if not scan.grid:
            raise Pause("Сетка изменилась или доска перекрыта.")
        order = scan.indices(white)
        allowed = {sq: {"."} for sq in order}
        indices = np.flatnonzero(scan.occupied)
        # Compare against all examples in one batch per occupied square,
        # then reduce the examples of each symbol to its nearest distance.
        for i in indices:
            distances = np.abs(self.refs - scan.features[i]).mean(axis=1)
            scores = np.minimum.reduceat(distances, self.starts)
            threshold = min(.125, scores.min()*1.13+.003)
            allowed[order[i]] = set(self.symbols[scores <= threshold].tolist())
        return Reading(allowed, scan.highlights(white))


def attach(engine, scan, labels=None, theme=None):
    """Check both orientations against history, including one unobserved reply."""
    if not scan.grid:
        raise Pause("Проверьте границы доски и отсутствие перекрытий.")
    choices = []
    for white in (True, False):
        if labels is not None and white != labels:
            continue
        order = scan.indices(white)
        marks = scan.highlights(white)
        reading = theme.read(scan, white) if theme else None
        for move in (None, *engine.legal):
            board = project(engine.board, move) if move else engine.board
            if not np.array_equal(scan.occupied, occupancy(board, order)):
                continue
            last = move or (engine.history[-1] if engine.history else None)
            if last and len(marks) == 2 and marks != {last[:2],last[2:4]}:
                continue
            if reading and not reading.fits(board):
                continue
            if not theme:
                if engine.history and move:
                    continue
                try:
                    if white != white_below(scan, board, labels):
                        continue
                except Pause:
                    continue
            choices.append((white, move, board))
    if len(choices) != 1:
        raise Pause("Позиция или очередь хода неясна. Уточните область или укажите историю UCI.")
    white, move, board = choices[0]
    theme = theme or Theme(scan, board, white, replay=bool(engine.history))
    if move:
        engine.push(move)
    return white, theme


def opening(engine, scan, labels=None, theme=None):
    """Also recognise an already played first full move from a fresh launch."""
    try:
        return attach(engine, scan, labels, theme)
    except Pause:
        if engine.history or not scan.grid or scan.occupied.sum() != 32:
            raise
    white = white_below(scan, engine.board, labels)
    order = scan.indices(white)
    occupied = {sq for i, sq in enumerate(order) if scan.occupied[i]}
    # After 1...Black, the white starting ranks reveal the first source.
    # Reject ambiguity instead of guessing any lost castling/EP history.
    src = [sq for sq,p in engine.board.items() if p.isupper() and sq not in occupied]
    first = [m for m in engine.legal if m[:2] in src and m[2:4] in occupied]
    if len(first) != 1 or len(src) != 1:
        raise Pause("Для этой позиции нужна история UCI.")
    engine.push(first[0])
    choices = []
    for m in engine.legal:
        board = project(engine.board, m)
        if np.array_equal(scan.occupied, occupancy(board, order)):
            if len(scan.marked) == 2 and {m[:2],m[2:4]} != scan.highlights(white):
                continue
            choices.append((m, board))
    if len(choices) != 1:
        raise Pause("Не удалось подтвердить первый ход соперника.")
    reply, board = choices[0]
    theme = theme or Theme(scan, board, white)
    if not theme.read(scan, white).fits(board):
        raise Pause("Положение фигур не соответствует истории.")
    engine.push(reply)
    return white, theme


def promotion_option(reading, move, white):
    """Only click a recognisable four-piece chooser in the promotion file."""
    dst = move[2:4]
    ranks = "8765" if dst[1] == "8" else "1234"
    options = {}
    for rank in ranks:
        sq = dst[0]+rank
        names = reading.allowed[sq]
        if len(names) != 1:
            return None
        name = next(iter(names))
        if name.isupper() != white or name.lower() not in "qrbn":
            return None
        options[name.lower()] = sq
    if len(options) == 4:
        return options[move[4]]
