#!/bin/sh
set -eu
project_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
/usr/bin/python "$project_dir/server.py" --check
codex mcp add hyprland-screen -- /usr/bin/python "$project_dir/server.py"
printf '\nMCP добавлен. Перезапусти сессию Codex, чтобы появились инструменты экрана.\n'
