#!/usr/bin/env python3
import datetime
import re
import socket
import ssl
import subprocess
import sys
import time

CHANNEL = (sys.argv[1] if len(sys.argv) > 1 else "DemoChannel").lower()
HOST = "irc.chat.twitch.tv"
PORT = 6697
NICK = "justinfan12345"

RESET = "\033[0m"
DIM = "\033[90m"
BOLD = "\033[1m"
ACCENT = "\033[96m"
WARN = "\033[93m"

seen_users = set()
PING_TRIGGERS = re.compile(r"(\?|что делаем|ку\b|привет|хай|здарова)", re.I)

def notify(title, body):
    try:
        subprocess.Popen(
            ["notify-send", "-a", "chatfeed", "-t", "3500", title, body],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass
    # Лёгкий терминальный звонок (если включён в kitty)
    sys.stdout.write("\a")
    sys.stdout.flush()

def parse_privmsg(line):
    # :user!user@user.tmi.twitch.tv PRIVMSG #chan :message
    m = re.match(r"^:([^!]+)![^ ]+ PRIVMSG #[^ ]+ :(.+)$", line)
    if not m:
        return None
    return m.group(1), m.group(2)

def run_client():
    while True:
        try:
            ctx = ssl.create_default_context()
            with socket.create_connection((HOST, PORT), timeout=10) as raw:
                with ctx.wrap_socket(raw, server_hostname=HOST) as s:
                    s.settimeout(1.0)
                    s.sendall(f"NICK {NICK}\r\n".encode())
                    s.sendall(f"JOIN #{CHANNEL}\r\n".encode())

                    ts = datetime.datetime.now().strftime("%H:%M")
                    print(f"{DIM}[{ts}] connected #{CHANNEL}{RESET}", flush=True)

                    buf = ""
                    while True:
                        try:
                            chunk = s.recv(4096)
                            if not chunk:
                                break
                            buf += chunk.decode("utf-8", errors="replace")
                            while "\r\n" in buf:
                                line, buf = buf.split("\r\n", 1)
                                if line.startswith("PING"):
                                    s.sendall(b"PONG :tmi.twitch.tv\r\n")
                                    continue
                                if " PRIVMSG " in line:
                                    parsed = parse_privmsg(line)
                                    if not parsed:
                                        continue
                                    user, msg = parsed
                                    now_str = datetime.datetime.now().strftime("%H:%M:%S")
                                    first_time = user.lower() not in seen_users
                                    seen_users.add(user.lower())

                                    tag = f" {WARN}[NEW]{RESET}" if first_time else ""
                                    print(
                                        f"{DIM}{now_str}{RESET} {BOLD}{ACCENT}{user}{RESET}{tag}: {msg}",
                                        flush=True,
                                    )
                                    if first_time or PING_TRIGGERS.search(msg):
                                        notify(f"Twitch · {user}", msg[:120])
                        except socket.timeout:
                            continue
        except KeyboardInterrupt:
            break
        except Exception as e:
            ts = datetime.datetime.now().strftime("%H:%M:%S")
            print(f"{DIM}{ts}{RESET} {WARN}reconnect ({e}){RESET}", flush=True)
            time.sleep(3)

if __name__ == "__main__":
    run_client()
