"""Shared monitor safety checks and local settings for both desktops."""
import json
import os
import tempfile
from threading import Event


class Pause(Exception):
    """A recoverable uncertainty. The worker must stop sending input."""


class Stopped(Exception):
    pass


def checkpoint(stop: Event, delay=0.0):
    if stop.wait(delay):
        raise Stopped()


def settings_io(default_path, defaults=None):
    def preferences(path=default_path):
        if defaults is not None and not path.exists():
            return defaults.copy()
        data = json.loads(path.read_text(encoding="utf-8"))
        if not (200 <= data["elo"] <= 3200 and data["mistake_every"] >= 0
                and isinstance(data["monitor"], str)):
            raise ValueError("Проверьте preferences.json")
        return data

    def save_preferences(elo, monitor, mistakes, path=default_path, *, response_seconds=None):
        data = preferences(path)
        data.update(elo=elo, monitor=monitor, mistake_every=mistakes)
        if response_seconds is not None:
            data["response_seconds"] = response_seconds
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(f.name, path)

    return preferences, save_preferences


class SelectedScreen:
    def __init__(self, output, stop: Event):
        self.output = output
        self.stop = stop
        self.seen = False

    def check(self, *, before_capture=False):
        checkpoint(self.stop)
        current = self.current()
        if not self.output.name or current is None:
            self.seen = False
            raise Pause("Ожидание выбранного монитора…")
        if self.output != current:
            self.seen = False
            if not before_capture:
                raise Pause("Изменился монитор. Обновляю область…")
            self.output = current
        checkpoint(self.stop)
