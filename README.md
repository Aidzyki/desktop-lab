![Desktop Lab — рабочий стол и прямой эфир](cover.svg)

# Desktop Lab

Семь проектов для Linux. Здесь можно собрать экранного помощника, продиктовать сообщение, вывести чат поверх игры и следить за трансляцией в OBS. В каждой папке есть инструкция и изображение.

## Как выбрать проект

| Задача | Проект | Стек |
| --- | --- | --- |
| Подключить видеопоток и управление Hyprland к MCP | [Screen Pilot](screen-mcp/) | Python, Qt 6 |
| Спросить, где кнопка, и увидеть метку на экране | [Screen Chat](screen-chat/) | Python, GTK 3, Codex |
| Превратить речь в текст локально | [Voice Input](voice-input/) | Whisper, Vulkan или CPU |
| Вывести чат Twitch или TikTok и управлять сценами OBS | [Chatfeed и TikTok LIVE](chatfeed/) | GTK, Cairo, WebSocket |
| Следить за FPS, пропусками кадров и микрофоном | [Streamhat](streamhat/) | Rust, Python, SSE |
| Использовать подключённый Android в Minecraft | [Scrcpy Phone](scrcpy-phone/) | Java 25, Fabric, scrcpy |
| Разобрать позиции и тестировать серии партий с ботом | [RoChess](chess-app/) | Qt 6, Stockfish, OCR |

## Галерея

| [Screen Pilot](screen-mcp/) | [RoChess](chess-app/) |
| --- | --- |
| ![Панель управления видеопотоком](screen-mcp/preview.png) | ![Параметры шахматного помощника](chess-app/preview.png) |
| [Чат Twitch](chatfeed/) | [Чат TikTok](chatfeed/) |
| ![Пример Twitch](chatfeed/preview.png) | ![Пример TikTok](chatfeed/tiktok.png) |

![Макет экранной подсказки](screen-chat/preview.svg)

В галерее показаны окна с тестовыми данными и макеты интерфейсов. Для знакомства с чатом не нужны аккаунты. Из папки `chatfeed` можно запустить `python chat_overlay.py --demo` после установки зависимостей.

## Перед запуском

Скачайте весь репозиторий. Screen Chat и RoChess импортируют модули из соседней папки `screen-mcp`. Остальные проекты можно использовать по отдельности. Команды в инструкциях рассчитаны на запуск из папки выбранного приложения.

Инструменты проверялись на Arch Linux. Для управления экраном нужен Hyprland. Перед подключением проверьте, что выбран правильный монитор, и закройте окна с конфиденциальными данными. Модели, токены, настройки аккаунтов, ключи трансляций и история чатов в комплект не входят.

## Другие проекты

- [Clipper](https://github.com/Aidzyki/clipper) сохраняет последние моменты игры в виде клипов.
- [AM8 Mixer](https://github.com/Aidzyki/am8-mixer) управляет звуком микрофона в Linux.
- [Nowplaying](https://github.com/Aidzyki/nowplaying) показывает текущий трек поверх трансляции.
