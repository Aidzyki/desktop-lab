# Chatfeed и TikTok LIVE

Полупрозрачный чат для Hyprland. Сообщения появляются поверх игры, пропускают клики и исчезают по таймеру. В настройках можно выбрать угол экрана, размер текста, длительность показа и цвет упоминаний.

| Twitch | TikTok |
| --- | --- |
| ![Пример сообщений Twitch](preview.png) | ![Пример сообщений TikTok](tiktok.png) |

Изображения сгенерированы штатным рендерером Chatfeed на вымышленных сообщениях.

## Чат

Нужны Python 3.11+, GTK 3, PyGObject, gtk-layer-shell, Cairo и Pango. Twitch подключается к публичному чату. Для зрительской статистики могут использоваться Streamhat и decapi.me. Для TikTok нужен uv в `/usr/bin/uv`. Обработчик загружает TikTokLive 7.0.1 в отдельное окружение Python 3.12.

```sh
python chat_overlay.py --demo
python settings.py
python chat_overlay.py channel_name
python chat_overlay.py channel_name --stop
```

Для TikTok задайте платформу перед запуском. Настройки каналов хранятся раздельно в `~/.config/chatfeed/`.

```sh
CHATFEED_PLATFORM=tiktok python settings.py
CHATFEED_PLATFORM=tiktok python chat_overlay.py channel_name
```

## Панель TikTok LIVE

```sh
CHATFEED_PLATFORM=tiktok python live_panel.py
```

Панель показывает предпросмотр, переключает сцены и управляет микрофоном в запущенной OBS. Для соединения нужен пакет Python `websockets` с синхронным клиентом и WebSocket v5 в OBS. Приложение читает локальную конфигурацию OBS из стандартного каталога Linux. Не публикуйте её. Кнопка LIVE Center использует Google Chrome. Для выхода в эфир нужны собственная учётная запись и доступ к трансляциям.

Проверка отрисовки без подключения — `python chat_overlay.py --preview demo.png`. Тесты — `python -m unittest`.
