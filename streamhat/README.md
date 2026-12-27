# Streamhat

Локальный док OBS показывает, идёт ли эфир, сколько кадров пропущено, сколько зрителей подключено и выключен ли микрофон. Rust-процесс рассылает изменения по Unix-сокету и через Server-Sent Events.

![Панель с демонстрационными показателями](preview.svg)

## Запуск

Нужны Cargo, Python 3 с пакетом `websocket-client`, pactl, curl и OBS с WebSocket v5. Создайте приватный файл настроек вне репозитория.

```sh
mkdir -p ~/.config/streamhat
touch ~/.config/streamhat/config.json
chmod 600 ~/.config/streamhat/config.json
```

Впишите свои параметры в этот файл. Используйте локальный сервер OBS. В примере поля для пароля и имени канала пусты.

```json
{"obs_host":"127.0.0.1","obs_port":4455,"obs_password":"","twitch_login":""}
```

```sh
cargo run --locked --release -- daemon
```

Добавьте `http://127.0.0.1:18765/` как пользовательский док браузера в OBS. В отдельном терминале выполните `cargo run --locked --release -- --json` для получения состояния. Сборка запоминает путь к соседнему `obs_bridge.py`. Если каталог перемещён, пересоберите проект.

При указанном Twitch-логине счётчик запрашивает decapi.me. Статус клиппера определяется по сокету `clipper-gsr.sock`. Для теста используйте `cargo test --locked`.
