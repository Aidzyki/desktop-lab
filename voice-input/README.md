# Voice Input

Нажмите горячую клавишу, продиктуйте текст и нажмите ещё раз. Диктовка использует локальную сборку whisper.cpp. Если фокус сменился, результат останется в буфере. Длина записи ограничена тремя минутами.

![Схема голосового ввода](preview.svg)

## Подготовка

Нужны Hyprland, Python 3.11+, NumPy, parec, wl-clipboard, ydotool, CMake и компилятор C++. Скачайте [whisper.cpp v1.8.2](https://github.com/ggml-org/whisper.cpp/tree/v1.8.2). В чистом каталоге исходников whisper.cpp примените патч из этой папки. Он добавляет выбор русского или английского языка и корректирует обработку фрагментов.

```sh
patch -p1 < /path/to/desktop-lab/voice-input/bilingual.patch
cmake -S . -B build-cpu -DBUILD_SHARED_LIBS=OFF -DCMAKE_BUILD_TYPE=Release
cmake --build build-cpu --target whisper-cli -j 4
install -Dm755 build-cpu/bin/whisper-cli ~/.local/share/voice-input/whisper-cpu
```

Для ускорения повторите сборку с `-DGGML_VULKAN=ON` в другом каталоге. Установите второй исполняемый файл как `whisper-vulkan`. Патч распространяется с [лицензией whisper.cpp](LICENSE-whisper.cpp.txt).

В `~/.local/share/voice-input/` положите модели [ggml-large-v3-turbo-q8_0.bin](https://huggingface.co/ggerganov/whisper.cpp/tree/main) и [ggml-silero-v5.1.2.bin](https://huggingface.co/ggml-org/whisper-vad/tree/main). Они не входят в репозиторий.

## Использование

Из каталога Voice Input выполните `install -Dm755 dictation.py ~/.local/bin/voice-input`. Назначьте команду `voice-input` на Super + Alt + Z. Команда `voice-input --check` проверяет полную установку, включая Vulkan. Для CPU можно указать `{"device":"cpu","language":"ru"}` в `~/.config/voice-input/settings.json`.

Звук обрабатывается локально. Текст может попасть в историю системного буфера обмена. Тесты с искусственным аудиосигналом — `python -m unittest test_dictation`.
