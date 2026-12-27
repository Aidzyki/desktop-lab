"""Optional Chat Completions client. No key in preferences, argv or diagnostics."""
from __future__ import annotations

import base64
import io
import shutil
import subprocess
import sys
from urllib.parse import urlsplit

import requests

from local import Pause


def endpoint(base):
    base = base.strip().rstrip("/")
    try:
        p = urlsplit(base)
        valid = p.hostname and p.username is None and not p.query and not p.fragment
        local = p.hostname in ("localhost", "127.0.0.1", "::1")
        if valid and (p.scheme == "https" or (p.scheme == "http" and local)):
            return base + "/chat/completions"
    except ValueError:
        pass
    raise Pause("Укажите базовый HTTPS URL или HTTP на localhost, без ключа и параметров.")


class Secrets:
    def __init__(self):
        self.memory = {}

    def get(self, url, key):
        if not key and url in self.memory:
            return self.memory[url]
        if sys.platform == "win32":
            from win_tools import credential
            self.memory[url] = credential(url, key)
            return self.memory[url]
        stored = False
        tool = shutil.which("secret-tool")
        if tool:
            args = ["application", "chess-app", "endpoint", url]
            try:
                if key:
                    proc = subprocess.run([tool, "store", "--label=RoChess API", *args],
                                          input=key, text=True, capture_output=True, timeout=4)
                    stored = proc.returncode == 0
                else:
                    proc = subprocess.run([tool, "lookup", *args], text=True, capture_output=True, timeout=4)
                    if proc.returncode == 0:
                        key = proc.stdout.strip()
                        stored = bool(key)
            except (OSError, subprocess.TimeoutExpired):
                pass
        self.memory[url] = key, stored
        return key, stored


class Client:
    def __init__(self, base, model, key, secrets):
        self.url = endpoint(base)
        self.model = model.strip()
        if not self.model:
            raise Pause("Укажите имя модели.")
        self.key, self.stored = secrets.get(self.url, key.strip())

    def _complete(self, content):
        headers = {"Authorization": "Bearer " + self.key} if self.key else {}
        payload = {"model": self.model, "messages": [{"role": "user", "content": content}],
                   "max_tokens": 24}
        try:
            with requests.Session() as session:
                session.trust_env = False
                response = session.post(self.url, headers=headers, json=payload,
                                        timeout=(3, 8), allow_redirects=False)
            code = response.status_code
            if code != 200:
                error = {400: "Проверьте формат запроса и поддержку изображений.",
                         401: "Не принят ключ API.", 403: "Нет доступа к модели.",
                         404: "Проверьте URL и имя модели.",
                         413: "Фрагмент слишком велик для провайдера.",
                         429: "Исчерпан лимит API. Повторите позже."}
                raise Pause(error.get(code, f"Сервис модели вернул HTTP {code}."))
            answer = response.json()["choices"][0]["message"]["content"]
            if not isinstance(answer, str) or not answer.strip():
                raise ValueError()
            return answer.strip()
        except requests.Timeout:
            raise Pause("Сервис модели не ответил вовремя.") from None
        except (requests.RequestException, UnicodeError):
            raise Pause("Не удалось подключиться к сервису модели.") from None
        except (ValueError, KeyError, IndexError, TypeError):
            raise Pause("Неверный формат ответа Chat Completions.") from None

    def test(self):
        self._complete("Reply OK")
        msg = "Подключено. Проверен текстовый запрос."
        if self.key:
            msg += " Ключ в хранилище." if self.stored else " Ключ только в памяти."
        return msg

    def identify(self, board_crop, candidates, white):
        # The caller supplies only the calibrated chessboard, never a screen.
        if board_crop.width != board_crop.height or not 2 <= len(candidates) <= 8:
            raise Pause("Нет однозначно ограниченного набора кандидатов.")
        stream = io.BytesIO()
        board_crop.thumbnail((768,768))
        board_crop.save(stream, format="PNG")
        data = base64.b64encode(stream.getvalue()).decode("ascii")
        side = "White" if white else "Black"
        answer = self._complete([
            {"type": "text", "text": f"{side} at bottom. Identify the last move from the "
             "highlighted squares and pieces. Reply only with one exact UCI move from "
             + " ".join(candidates) + " or ? if unclear."},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + data}},
        ])
        if answer not in candidates:
            raise Pause("Модель не подтвердила ни один проверенный ход.")
        return answer
