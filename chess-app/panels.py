"""Local OCR of RoChess controls, opponent panel and end-of-game messages."""
from dataclasses import dataclass
import os
import re
import subprocess
import numpy as np
from PIL import Image, ImageOps

from local import Pause, TESSERACT, NO_WINDOW


def ocr(image, psm=11, whitelist=""):
    cmd = [TESSERACT, "stdin", "stdout", "-l", "eng", "--psm", str(psm)]
    if whitelist:
        cmd += ["-c", "tessedit_char_whitelist=" + whitelist]
    im = image.convert("L")
    pgm = f"P5\n{im.width} {im.height}\n255\n".encode() + im.tobytes()
    try:
        data = subprocess.run(cmd + ["tsv"], input=pgm, capture_output=True, timeout=5, creationflags=NO_WINDOW,
                              env={**os.environ, "OMP_THREAD_LIMIT": "1"}, check=True)
    except (OSError, subprocess.SubprocessError):
        raise Pause("Проверьте Tesseract и английский языковой пакет.") from None
    words = []
    for line in data.stdout.decode(errors="replace").splitlines()[1:]:
        row = line.split("\t", 11)
        if len(row) != 12 or row[0] != "5" or not row[-1].strip():
            continue
        x, y, w, h = map(int, row[6:10])
        words.append((row[-1].lower(), x+w/2, y+h/2, float(row[10])))
    return words


def coordinate_side(im, area):
    """Read visible file/rank labels. Missing labels leave orientation to the pieces."""
    x, y, size = area
    step = size / 8
    # RoChess puts ranks in the top-left corner of each first-file cell.
    # Normalise the alternating polarity before reading them as one line.
    line = Image.new("L", (640, 100), 255)
    for i in range(8):
        a, b = x + step*.015, y + i*step + step*.032
        patch = im.crop((round(a), round(b), round(a+step*.15), round(b+step*.20)))
        patch = ImageOps.autocontrast(patch.convert("L").resize((57,72)))
        if patch.getpixel((53,65)) < 120:
            patch = ImageOps.invert(patch)
        line.paste(patch, (80*i+8,10))
    digits = "".join(w for w,*_ in ocr(line,7,"12345678"))
    scores = [sum(a+b in order for a,b in zip(digits,digits[1:]))
              for order in ("87654321","12345678")]
    return scores[0] > scores[1] if abs(scores[0]-scores[1]) >= 3 else None


def outcome(text, white):
    """Only a UI verdict or an explicit winner/reason can decide a result."""
    s = " " + re.sub("[^a-z0-9]+", " ", text.lower()).strip() + " "
    answers = set()
    if re.search(r"\b(aborted|cancelled|canceled|voided|no contest)\b", s):
        answers.add("cancel")
    if s.strip() == "draw" or re.search(r"\b(stalemate|drawn|you drew|game draw|draw by|is a draw|game tied|insufficient material|threefold repetition|50 move rule)\b", s):
        answers.add("draw")
    if re.search(r"\b(you (won|win)|victory|opponent (has )?(resigned|timed out|ran out of time))\b", s):
        answers.add("win")
    if re.search(r"\b(you (lost|lose|resigned|timed out|ran out of time)|defeat)\b", s):
        answers.add("loss")
    if white is not None:
        for color in ("white", "black"):
            wins = re.search(rf"\b{color} (wins|won|victory)\b", s)
            loses = re.search(rf"\b{color} (has )?(resigned|timed out|ran out of time|was checkmated)\b", s)
            for found, victor in ((wins, True), (loses, False)):
                if found:
                    answers.add("win" if ((color == "white") == white) == victor else "loss")
    return next(iter(answers)) if len(answers) == 1 else None


@dataclass
class Panel:
    playing: bool = False
    searching: bool = False
    play: tuple | None = None
    again: tuple | None = None
    result: str | None = None
    ended: bool = False
    turn: bool | None = None


def match_button(im, area):
    """Isolate the wide blue matchmaking control above the daily variant."""
    x, y, n = area
    left = max(0, x-round(.49*n))
    top = y+round(.135*n)
    if x-left < .24*n:
        return None
    rgb = np.asarray(im.crop((left, top, x, y+round(.55*n))).convert("RGB"), dtype=np.int16)
    r,g,b = rgb.transpose(2,0,1)
    blue = (b-r>60) & (b-g>25) & (b>125)
    rows = np.flatnonzero(blue.sum(axis=1) > .23*n)
    if not len(rows):
        return None
    hits = []
    for run in np.split(rows, np.flatnonzero(np.diff(rows)>3)+1):
        h = run[-1]-run[0]+1
        if not .035*n < h < .10*n:
            continue
        cols = np.flatnonzero(blue[run].mean(axis=0)>.55)
        if len(cols) < .23*n:
            continue
        x1, x2 = int(left+cols[0]), int(left+cols[-1]+1)
        y1, y2 = int(top+run[0]), int(top+run[-1]+1)
        label = im.crop((x1,y1,x2,y2)).convert("L")
        label = label.point(lambda v: 0 if v > 190 else 255)
        label = label.resize((round(label.width*140/label.height),140))
        text = " ".join(w for w,*_ in ocr(label,7))
        if re.search(r"\bfind (?:a )?match\b",text):
            hits.append(((x1+x2)/2,(y1+y2)/2))
    return hits[0] if len(hits)==1 else None


def inspect(im, area, white=None, *, controls_only=False):
    x, y, n = area
    if not controls_only:
        words = [(w.strip("!?.,:|()[]"), a, b+y, conf)
                 for w, a, b, conf in ocr(im.crop((0, y, im.width, y+n)))]
        header = " ".join(w for w, a, b, _ in words if a < x and b < y+n*.115)
        panel = parse(words, area, header, white)
        if panel.ended or panel.searching or panel.playing or panel.play:
            return panel
        if any(a < x and w in ("new","blitz","rapid","bullet","match") for w,a,_,_ in words):
            panel.play = match_button(im,area)
            if panel.play:
                return panel
    # Chessmen and the grid can distort Tesseract's layout analysis. Read both
    # sidebars together without the board, restoring each word's true x offset.
    gap = 20
    strips = Image.new("L", (im.width-n+gap, n), 35)
    strips.paste(im.crop((0, y, x, y+n)), (0, 0))
    strips.paste(im.crop((x+n, y, im.width, y+n)), (x+gap, 0))
    words = [(w.strip("!?.,:|()[]"), a if a < x else a+n-gap, b+y, conf)
             for w,a,b,conf in ocr(strips) if a < x or a >= x+gap]
    header = " ".join(w for w,a,b,_ in words if a < x and b < y+n*.115)
    return parse(words, area, header, white)


def parse(words, area, header, white=None):
    """Match lobby, queue and game independently. 'Opponent' is a placeholder."""
    x,y,n = area
    left = " ".join(w for w, a, _, _ in words if a < x)
    right = " ".join(w for w, a, b, _ in words if a > x+n and b < y+n*.13)
    searching = bool(re.search(r"\b(searching|finding|matchmaking|looking for|waiting for "
                               r"(?:an? )?(opponent|player|match)|search for|cancel search|in queue)\b", left))
    versus = re.search(r"\bvs\.?\s+([\w-]+)", header)
    controls = bool(re.search(r"\b(resign|abort|undo|hint|offer draw|draw offer)\b", left))
    clock = bool(re.search(r"\b\d{1,2}:\d{2}\b",right))
    rating = bool(re.search(r"(?<![\w:])\d{2,5}\??(?![\w:])", right))
    names = set(re.findall(r"[\w-]*[a-z][\w-]*",right))
    names -= {"opponent","rating","elo","level","black","white","time","player","waiting",
              "searching","for","vs","your","turn","online","rapid","blitz","bullet"}
    same_name = bool(versus and versus[1] in names)
    populated = bool(names and (same_name or rating or clock) and "opponent" not in right.split())
    opponent = populated and (controls or (same_name and (rating or clock)))
    picker = bool(re.search(r"\b(play bots|play online|play chess|play a friend|new game|"
                            r"quick play|play now|online play|find match|play vs)\b", header))
    settings = bool(re.search(r"\b(rated|unrated|ranked|casual|rapid|bullet|blitz|classical|"
                              r"time control|custom|online|standard|unranked)\b",left))
    lobby = not controls and not populated and (picker or settings or
            ("play" in header and "opponent" in right))
    buttons, repeats, matches = [], [], []
    for w, a, b, conf in words:
        if conf < 40:
            continue
        if lobby and w == "find" and a < x and b > y+n*.12:
            nearby = [(c,d) for t,c,d,p in words if t == "match" and p >= 40
                      and 0 < c-a < .18*n and c < x and abs(d-b) < n*.02]
            if len(nearby) == 1:
                matches.append(((a+nearby[0][0])/2,b))
        elif w == "play":
            after = [(c,d) for t,c,d,p in words if t == "again" and p >= 40
                     and 0 < c-a < n*.2 and abs(d-b) < n*.035]
            if after:
                c, d = after[0]
                repeats.append(((a+c)/2, (b+d)/2))
            elif lobby and a < x and b > y+n*.60 and conf >= 45:
                if not any(0 < c-a < n*.18 and abs(d-b) < n*.025 and
                           (t.isdigit() or t in ("bots","friend","friends","games"))
                           for t,c,d,_ in words):
                    buttons.append((a,b))
        elif w == "playagain" and conf >= 50:
            repeats.append((a,b))
        elif lobby and a < x and b > y+n*.60 and w in ("find","start","search"):
            adjacent = [(c,d) for t,c,d,p in words if t in ("match","game","playing")
                        and p >= 40 and 0 < c-a < n*.18 and abs(d-b) < n*.03]
            if len(adjacent) == 1:
                buttons.append(((a+adjacent[0][0])/2,b))
    if matches:
        buttons = matches
    elif "daily variant" in left or "atomic" in left or ("new" in header and "players" in header):
        buttons = []
    play = buttons[0] if len(buttons) == 1 and not repeats and not searching else None
    again = repeats[0] if len(repeats) == 1 and not searching else None
    # Exclude both nameplates, usernames and navigation from the verdict.
    text = " ".join(w for w,a,b,_ in words if x <= a <= x+n or y+n*.09 < b < y+n*.92)
    result = outcome(text, white)
    if not result and again and re.search(r"\bdraw\b", text) and not re.search(r"(offer|accept|decline) draw", text):
        result = "draw"
    ended = bool(result or repeats or re.search(r"\b(checkmate|game over|resignation|won on time)\b",text))
    turn = True if "your turn" in text else False if re.search(r"(?:opponent|bot)(?:'s|s)? turn",text) else None
    return Panel(bool(opponent and not searching and not ended and not lobby), searching,
                 play, again, result, ended, turn)


def move_list(im, area):
    """Read the three columns of a fully visible, unscrolled RoChess move list."""
    x, y, n = area
    if x + 1.29*n > im.width:
        return []
    columns = []
    for l, r in ((.032,.084), (.084,.153), (.218,.283)):
        box = (x+n+round(l*n), y+round(.098*n), x+n+round(r*n), y+round(.90*n))
        # Separate move text from the dim move timers. The last ply has a
        # slightly lighter background than the preceding rows.
        strip = im.crop(box).convert("L").point(lambda p: 255 if p >= 123 else 0)
        ink = strip.getbbox()
        if ink is None:
            columns.append([])
            continue
        strip = ImageOps.invert(strip.crop((0,0,strip.width,ink[3]+4)))
        scale = max(2, round(3600/n))
        strip = ImageOps.expand(strip.resize((strip.width*scale,strip.height*scale)),10,255)
        words = ocr(strip,6,"0123456789abcdefghxBNRQK-O=+#.")
        columns.append([(w,cy/scale) for w,_,cy,_ in words])
    numbers, first, second = columns
    if not numbers or len(numbers) != len(first) or len(first)-len(second) not in (0,1):
        return []
    result = []
    for i,(number,cy) in enumerate(numbers):
        if number.rstrip(".") != str(i+1):
            return []
        for column in (first,second):
            if i < len(column):
                word, line = column[i]
                if abs(cy-line) > n*.009:
                    return []
                result.append(word)
    return result
