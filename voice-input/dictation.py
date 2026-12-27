#!/usr/bin/python3
"""Local Hyprland dictation. User audio flows only through memory and pipes."""
import argparse
import fcntl
import io
import json
import math
import os
from pathlib import Path
import re
import resource
import select
import subprocess as sp
import sys
import time
import wave

DATA = Path.home() / ".local/share/voice-input"
CONFIG = Path.home() / ".config/voice-input/settings.json"
MODEL = DATA / "ggml-large-v3-turbo-q8_0.bin"
VAD = DATA / "ggml-silero-v5.1.2.bin"
CPU = DATA / "whisper-cpu"
GPU = DATA / "whisper-vulkan"
RATE = 16000
LIMIT = 180


def settings():
    cfg = {"language": "auto", "device": "auto", "vocabulary": [], "replace": {}}
    if CONFIG.exists():
        custom = json.loads(CONFIG.read_text(encoding="utf-8"))
        if not isinstance(custom, dict):
            raise ValueError("Ожидается объект настроек")
        cfg.update(custom)
    if (cfg["language"] not in ("auto", "ru", "en") or cfg["device"] not in ("auto", "cpu")
            or not isinstance(cfg["vocabulary"], list)
            or not all(isinstance(s, str) for s in cfg["vocabulary"])
            or not isinstance(cfg["replace"], dict)
            or not all(isinstance(k, str) and k and isinstance(v, str) for k,v in cfg["replace"].items())):
        raise RuntimeError("Проверь настройки в " + str(CONFIG))
    return cfg


def record(stop):
    cmd = ["parec", "--raw", "--format=s16le", "--rate=16000", "--channels=1",
           "--latency-msec=40", "--client-name=Voice Input"]
    pcm = bytearray()
    with sp.Popen(cmd, stdout=sp.PIPE, bufsize=0) as mic:
        try:
            start = last = time.monotonic()
            while not stop.exists() and time.monotonic() - start < LIMIT:
                if not select.select([mic.stdout], [], [], .05)[0]:
                    if time.monotonic() - last > 5:
                        raise RuntimeError("Нет сигнала от микрофона. Проверь устройство ввода.")
                    continue
                chunk = mic.stdout.read(8192)
                if not chunk:
                    raise RuntimeError("Запись прервалась. Проверь микрофон и PipeWire.")
                last = time.monotonic()
                if not pcm:
                    notify("Говори. Win+Alt+Z — закончить и вставить. Лимит 3 минуты.")
                pcm.extend(chunk)
        finally:
            mic.terminate()
            try:
                mic.wait(timeout=1)
            except sp.TimeoutExpired:
                mic.kill()
    return pcm[:len(pcm)//2*2]


def prepare(pcm):
    if len(pcm) < RATE * .20:
        return b""
    import numpy as np
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
    samples -= samples.mean()
    peak = np.max(np.abs(samples))
    if peak < 25:
        return b""
    # Limit gain for quiet sources so that idle background noise stays quiet.
    samples *= min(8.0, 28500.0 / float(peak))
    silence = b"\0" * (RATE // 2)
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setparams((1, 2, RATE, 0, "NONE", ""))
        f.writeframes(silence + samples.astype("<i2").tobytes() + silence)
    return out.getvalue()


def clean(text, cfg):
    text = " ".join(text.split())
    for alias, name in cfg["replace"].items():
        text = re.sub(r"(?<!\w)" + re.escape(alias) + r"(?!\w)", lambda _: name, text, flags=re.I)
    return text


def engines(cfg):
    if cfg["device"] == "auto" and GPU.is_file() and (Path("/dev/nvidia0").exists()
                                                       or any(Path("/dev/dri").glob("renderD*"))):
        yield GPU
    yield CPU


def recognize(pcm, cfg, diagnostic=False):
    wav = prepare(pcm)
    if not wav:
        return ""
    seconds = len(pcm) / (RATE*2)
    args = ["-m", str(MODEL), "-t", "6", "-l", cfg["language"], "-bs", "5", "-fa", "-sns",
            "--vad", "-vm", str(VAD), "-vt", "0.35", "-vspd", "120", "-vsd", "600",
            "-vp", "200", "-vo", "0", "-otxt", "-of", "-", "-f", "-"]
    if seconds < 25:
        args.append("-nt")
    if cfg["vocabulary"]:
        args += ["--prompt", ", ".join(cfg["vocabulary"])[:320]]
    for engine in engines(cfg):
        env = dict(os.environ, VOICE_RU_EN="1", OMP_NUM_THREADS="6")
        options = args.copy()
        if engine == GPU:
            nvidia = Path("/usr/share/vulkan/icd.d/nvidia_icd.json")
            if nvidia.exists() and Path("/dev/nvidia0").exists():
                env["VK_DRIVER_FILES"] = str(nvidia)
        elif seconds < 23:
            context = max(448, math.ceil((seconds+4)*50/64)*64)
            options += ["-ac", str(context)]
        start = time.monotonic()
        try:
            r = sp.run([str(engine), *options], input=wav, capture_output=True, env=env,
                       timeout=90+seconds*3, check=True)
        except (OSError, sp.SubprocessError) as exc:
            if diagnostic:
                print(engine.name, type(exc).__name__, getattr(exc, "returncode", ""), file=sys.stderr)
            continue
        if diagnostic:
            print(engine.name, round(time.monotonic()-start, 2), "s", file=sys.stderr)
            for line in r.stderr.decode(errors="replace").splitlines():
                if "auto-detected language" in line or "using " in line and "device" in line:
                    print(line, file=sys.stderr)
        transcript = r.stdout.decode()
        # Suppress a literal echo of the entire vocabulary on empty/noisy input.
        if cfg["vocabulary"] and transcript.strip() == ", ".join(cfg["vocabulary"])[:320]:
            return ""
        return clean(transcript, cfg)
    raise RuntimeError("Whisper не смог обработать запись. Проверь установку через voice-input --check.")


def notify(message, icon=1):
    print(message, file=sys.stderr)
    try:
        sp.run(["hyprctl", "notify", str(icon), "4000", "0", message],
               timeout=2, stdout=sp.DEVNULL)
    except (OSError, sp.TimeoutExpired):
        pass


def active_window():
    try:
        return json.loads(sp.check_output(["hyprctl", "-j", "activewindow"], timeout=2))
    except (sp.SubprocessError, ValueError):
        return {}


def paste(text, target):
    if not text:
        notify("Не расслышал речь. Проверь микрофон и попробуй ещё раз.", 0)
        return
    sp.run(["wl-copy"], input=text.encode(), check=True, timeout=3)
    time.sleep(0.15)
    address = target.get("address")
    if address and active_window().get("address") == address:
        terminal = target.get("class", "").lower() in {
            "kitty", "foot", "alacritty", "org.wezfurlong.wezterm", "com.mitchellh.ghostty"
        }
        mods = "CTRL SHIFT" if terminal else "CTRL"
        cmd = f'hl.dsp.send_shortcut({{mods="{mods}",key="code:55",window="address:{address}"}})'
        result = sp.run(["hyprctl", "dispatch", cmd], capture_output=True, timeout=2)
        if result.returncode == 0 and result.stdout.strip() in (b"", b"ok"):
            notify("Диктовка завершена. Текст в буфере обмена.", 5)
            return
    notify("Текст скопирован. Вставь его вручную.", 0)


def verify():
    import hashlib
    import shutil
    for path, expected in [(MODEL,"317eb69c11673c9de1e1f0d459b253999804ec71ac4c23c17ecf5fbe24e259a1"),
                           (VAD,"29940d98d42b91fbd05ce489f3ecf7c72f0a42f027e4875919a28fb4c04ea2cf")]:
        with path.open("rb") as f:
            if hashlib.file_digest(f,"sha256").hexdigest() != expected:
                raise RuntimeError(f"Повреждён файл {path.name}")
        print(path.name, "OK")
    for cmd in ("parec","hyprctl","wl-copy",str(CPU),str(GPU)):
        if not shutil.which(cmd):
            raise RuntimeError(f"Не найдено {cmd}")
    import numpy
    print("NumPy", numpy.__version__, "OK")


def toggle(cfg):
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    stop = runtime / "voice-input.stop"
    with (runtime / "voice-input.lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if stop.exists():
                notify("Обрабатываю предыдущую диктовку. Секунду.")
            else:
                stop.touch()
            return
        stop.unlink(missing_ok=True)
        if not (MODEL.is_file() and VAD.is_file() and CPU.is_file()):
            raise RuntimeError("Не найдены файлы Whisper. Проверь voice-input --check.")
        target = active_window()
        try:
            pcm = record(stop)
            stop.touch()
            notify("Запись остановлена. Распознаю речь локально…")
            paste(recognize(pcm,cfg), target)
        finally:
            stop.unlink(missing_ok=True)


def main():
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0,0))
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="проверить установку без включения микрофона")
    mode.add_argument("--file", type=Path, help="распознать WAV 16 кГц, 16 бит, моно без вставки")
    parser.add_argument("--language", choices=["ru","en","auto"])
    parser.add_argument("--cpu", action="store_true")
    args = parser.parse_args()
    cfg = settings()
    if args.language:
        cfg["language"] = args.language
    if args.cpu:
        cfg["device"] = "cpu"
    if args.check:
        verify()
        print("Whisper large-v3-turbo Q8 |", cfg["language"], "|", next(engines(cfg)).name)
    elif args.file:
        with wave.open(str(args.file)) as f:
            if f.getparams()[:3] != (1,2,RATE) or f.getnframes() > RATE*LIMIT:
                raise RuntimeError("Нужен WAV 16 кГц, 16 бит, моно до 3 минут.")
            pcm = f.readframes(f.getnframes())
        print(recognize(pcm,cfg,True))
    else:
        toggle(cfg)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, OSError, sp.SubprocessError, wave.Error) as exc:
        if len(sys.argv) > 1:
            print(str(exc), file=sys.stderr)
        else:
            notify(str(exc) if isinstance(exc, RuntimeError) else
                   "Ошибка диктовки. Для диагностики запусти voice-input --check.", 3)
        sys.exit(1)
