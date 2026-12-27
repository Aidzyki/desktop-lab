#!/usr/bin/python
"""Screen Pilot — local video capture controls for the Hyprland MCP."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor, QFont, QIcon, QImageReader, QPainter, QPainterPath, QPen, QRadialGradient, QShortcut,
)
from PySide6.QtWidgets import (
    QApplication, QComboBox, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

from desktop import bounds, monitors
import motion
from video import RATES, Stream

ICON = str(Path(__file__).with_name("icon.svg"))
STYLE = """
QWidget { background: #101418; color: #f0f3f5; font: 14px 'Adwaita Sans'; }
QLabel#brand { font: bold 22px 'Adwaita Sans'; }
QLabel#small { color: #9daab6; font-size: 13px; }
QLabel#stats { color: #bcc7d0; font: 13px 'Adwaita Mono'; }
QComboBox, QPushButton {
    background: #20272e; border: 1px solid #343e46; border-radius: 9px;
    min-height: 38px; padding: 0 14px; font-weight: 600;
}
QComboBox:hover, QPushButton:hover { background: #2a343b; }
QComboBox:focus, QPushButton:focus { border-color: #69e4c4; }
QComboBox:disabled, QPushButton:disabled { background: #191f23; color: #82909b; }
QComboBox { padding-right: 32px; }
QComboBox::drop-down { width: 0; border: 0; }
QComboBox QAbstractItemView { selection-background-color: #1d5e51; padding: 4px; }
QPushButton#start:enabled { color: #09241f; background: #67ebca; border: none; }
QPushButton#start:hover { background: #9df9e1; }
QPushButton#block { color: #ff9a99; background: #321f25; border-color: #713e46; }
QPushButton#block:hover { background: #562c34; }
QPushButton#toggle { color: #abc0c8; background: transparent; padding: 0;
                      border: none; font-size: 13px; min-height: 22px; }
QPushButton#toggle:hover, QPushButton#toggle:focus { color: #75efd0; }
"""


def label(text, name="small"):
    widget = QLabel(text)
    widget.setObjectName(name)
    widget.setTextFormat(Qt.PlainText)
    return widget


class Selector(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor("#9daab6"), 1.6))
        x, y = self.width()-18, self.height()//2
        p.drawLine(x-4, y-2, x, y+2)
        p.drawLine(x, y+2, x+4, y-2)


class Preview(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumSize(420, 230)
        self.reset("Видео выключено", "Выберите монитор и запустите поток")
        self.symbol = QIcon(ICON).pixmap(64, 64)

    def reset(self, headline, hint):
        self.headline, self.hint = headline, hint
        self.image = self.sequence = None
        self.update()

    def frame(self, sequence, data):
        if sequence == self.sequence:
            return
        buffer = QBuffer()
        buffer.setData(data)
        buffer.open(QIODevice.ReadOnly)
        reader = QImageReader(buffer, b"jpeg")
        size = reader.size()
        if not size.isValid():
            return
        target = self.size() * self.devicePixelRatioF()
        if size.width() > target.width() or size.height() > target.height():
            reader.setScaledSize(size.scaled(target, Qt.KeepAspectRatio))
        image = reader.read()
        if not image.isNull():
            self.sequence, self.image = sequence, image
            self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        clip = QPainterPath()
        clip.addRoundedRect(r, 14, 14)
        p.setClipPath(clip)
        center = r.center()
        if self.image is not None:
            p.fillRect(r, QColor("#06090b"))
            frame = QRectF(self.image.rect())
            frame.setSize(frame.size().scaled(r.size(), Qt.KeepAspectRatio))
            frame.moveCenter(center)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawImage(frame, self.image)
            return
        halo = QRadialGradient(center, 255)
        halo.setColorAt(0, QColor("#173033"))
        halo.setColorAt(1, QColor("#0a0f13"))
        p.fillRect(r, halo)
        p.setPen(QColor("#263840"))
        for x in range(10, self.width(), 20):
            for y in range(10, self.height(), 20):
                p.drawPoint(x, y)
        p.drawPixmap(QPointF(center.x()-32, center.y()-73), self.symbol)
        font = QFont("Adwaita Sans")
        font.setPixelSize(21)
        font.setBold(True)
        p.setFont(font)
        p.setPen(QColor("#eaf3f3"))
        p.drawText(r.translated(0, 21), Qt.AlignCenter, self.headline)
        font.setPixelSize(14)
        font.setBold(False)
        p.setFont(font)
        p.setPen(QColor("#b2c4cd"))
        p.drawText(QRectF(24, center.y()+42, r.width()-48, r.height()/2-46),
                   Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap, self.hint)


class Pilot(QWidget):
    def __init__(self, stream, output=None):
        super().__init__()
        self.stream, self.running = stream, False
        self.setWindowTitle("Screen Pilot")
        self.setWindowIcon(QIcon(ICON))
        self.resize(690, 615)
        column = QVBoxLayout(self)
        column.setContentsMargins(24, 20, 24, 20)
        column.setSpacing(12)

        header = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(self.windowIcon().pixmap(38, 38))
        header.addWidget(logo)
        title = QVBoxLayout()
        title.setSpacing(0)
        title.addWidget(label("Screen Pilot 2.4", "brand"))
        self.access = label("")
        title.addWidget(self.access)
        header.addLayout(title, 1)
        self.lock = QPushButton()
        self.lock.setObjectName("block")
        self.lock.clicked.connect(lambda: self.block(not self.stream.paused()))
        self.lock.setToolTip("Esc блокирует доступ MCP, пока это окно активно.")
        header.addWidget(self.lock)
        self.escape = QShortcut(Qt.Key_Escape, self)
        self.escape.setAutoRepeat(False)
        self.escape.activated.connect(lambda: self.block(True))
        column.addLayout(header)
        column.addSpacing(2)

        self.preview = Preview()
        column.addWidget(self.preview, 1)
        telemetry = QHBoxLayout()
        self.state, self.stats = label(""), label("", "stats")
        telemetry.addWidget(self.state)
        telemetry.addWidget(self.stats, 1)
        self.toggle = QPushButton("Скрыть превью")
        self.toggle.setObjectName("toggle")
        self.toggle.setToolTip("Скройте превью, если окно попадает в кадр. Видео продолжит идти.")
        self.toggle.setCheckable(True)
        self.toggle.toggled.connect(self.toggle_preview)
        telemetry.addWidget(self.toggle)
        column.addLayout(telemetry)

        controls = QHBoxLayout()
        self.outputs = Selector()
        self.outputs.setAccessibleName("Монитор")
        self.rate = Selector()
        self.rate.setAccessibleName("Частота видео")
        for fps in RATES:
            self.rate.addItem(f"{fps} кадр/с", fps)
        self.rate.setCurrentIndex(1)
        self.rate.setToolTip("Захват до 60 кадр/с. Превью обновляется до 30 кадр/с.")
        self.capture = QPushButton()
        self.capture.setObjectName("start")
        self.capture.setMinimumWidth(166)
        self.capture.clicked.connect(self.switch)
        controls.addWidget(self.outputs, 1)
        controls.addWidget(self.rate)
        controls.addWidget(self.capture)
        column.addLayout(controls)
        pointer = QHBoxLayout()
        pointer.addWidget(label("Движение курсора"))
        self.motion = Selector()
        self.motion.setAccessibleName("Движение курсора")
        for mode, name in motion.MODES.items():
            self.motion.addItem(name, mode)
        self.motion.setCurrentIndex(self.motion.findData(motion.mode()))
        self.motion.currentIndexChanged.connect(self.change_motion)
        pointer.addWidget(self.motion)
        self.motion_hint = label("")
        pointer.addWidget(self.motion_hint, 1)
        self.motion_hint.setWordWrap(True)
        self.motion_description()
        column.addLayout(pointer)
        self.help = label("")
        self.help.setWordWrap(True)
        column.addWidget(self.help)
        self.tick = QTimer(self)
        self.tick.timeout.connect(self.refresh)
        self.discover(output)
        app = QApplication.instance()
        app.screenAdded.connect(self.layout_changed)
        app.screenRemoved.connect(self.layout_changed)
        self.controls()
        if output and self.outputs.currentData() and not stream.paused():
            self.switch()

    def motion_description(self):
        self.motion_hint.setText({
            "quick": "Видимый след, до 40 мс к цели.",
            "fast": "Короткое движение к цели, до 85 мс.",
            "smooth": "За курсором легче следить, до 170 мс.",
            "instant": "Указатель сразу перемещается к цели.",
        }[self.motion.currentData()])

    def change_motion(self):
        try:
            motion.set_mode(self.motion.currentData())
        except OSError as exc:
            self.motion.blockSignals(True)
            self.motion.setCurrentIndex(self.motion.findData(motion.mode()))
            self.motion.blockSignals(False)
            QMessageBox.warning(self, "Screen Pilot", f"Не удалось сохранить настройку. {exc}")
        self.motion_description()

    def layout_changed(self):
        if self.running:
            self.stop()
        self.discover()
        self.controls()

    def discover(self, output=None):
        self.outputs.clear()
        try:
            screens = monitors()
            for screen in screens:
                _, _, w, h = bounds(screen)
                self.outputs.addItem(f"{screen['name']}    ·    {w} × {h}", screen)
            if output is not None:
                match = next((i for i, m in enumerate(screens) if m["name"] == output), -1)
                if match == -1:
                    raise ValueError(f"Монитор {output} недоступен")
                self.outputs.setCurrentIndex(match)
            self.preview.reset("Видео выключено", "Выберите монитор и запустите поток")
        except (RuntimeError, ValueError, OSError) as exc:
            self.outputs.clear()
            self.outputs.setPlaceholderText("Нет мониторов")
            self.preview.reset("Нет доступа к экрану", str(exc)[:155])

    def status(self, text, color):
        if self.state.text() != "●  " + text:
            self.state.setText("●  " + text)
            self.state.setStyleSheet(f"font-weight: 600; color: {color}")

    def controls(self):
        paused = self.stream.paused()
        self.lock.setText("Разблокировать MCP" if paused else "Заблокировать всё    Esc")
        self.access.setText("MCP заблокирован" if paused else "Управление через MCP разрешено")
        self.outputs.setEnabled(not self.running)
        self.rate.setEnabled(not self.running)
        self.capture.setEnabled(not paused)
        self.capture.setText("Остановить видео" if self.running else
                             "Запустить видео" if self.outputs.count() else "Найти мониторы")
        self.toggle.setVisible(self.running)
        self.help.setText("Разблокировка разрешит действия MCP. Видео запускается отдельно." if paused else
                          "Буфер видео до 3 с в памяти. Без звука. Остановка видео оставляет MCP включённым.")
        if not self.running:
            self.stats.clear()
            self.status("Заблокировано" if paused else "Поток остановлен", "#ff9a99" if paused else "#9daab6")
            if paused:
                self.preview.reset("Доступ заблокирован", "Видео остановлено, управление отключено")

    def block(self, paused):
        try:
            self.stream.set_paused(paused)
        except (RuntimeError, OSError) as exc:
            self.stop()
            QMessageBox.warning(self, "Screen Pilot", f"Не удалось изменить доступ MCP. {exc}")
            return
        self.stop()

    def switch(self):
        if self.running:
            self.stop()
            return
        if not self.outputs.currentData():
            self.discover()
            self.controls()
            return
        self.discover(self.outputs.currentData()["name"])
        if not self.outputs.currentData():
            self.controls()
            return
        try:
            self.stream.start(self.outputs.currentData(), self.rate.currentData())
        except (RuntimeError, ValueError, OSError) as exc:
            self.stop(str(exc))
            return
        self.running = True
        self.controls()
        self.status("Подключение", "#f0bf72")
        self.preview.reset("Запускаем видео", "Ожидаем первый кадр")
        self.tick.start(1000 // min(30, self.rate.currentData()))

    def stop(self, error=None):
        self.tick.stop()
        self.stream.stop()
        self.running = False
        self.toggle.setChecked(False)
        self.preview.reset("Видео выключено", "Выберите монитор и запустите поток")
        self.controls()
        if error:
            self.preview.reset("Не удалось получить видео", str(error)[:155])
            self.status("Ошибка", "#ff9a99")

    def toggle_preview(self, hidden):
        self.toggle.setText("Показать превью" if hidden else "Скрыть превью")
        if hidden:
            self.preview.reset("Превью скрыто", "Захват видео продолжается")

    def refresh(self):
        stats = self.stream.stats()
        if stats["error"]:
            self.stop(stats["error"])
            return
        age = stats["age_ms"]
        if age is None:
            return
        if age > 1000:
            self.status("Задержка", "#f0bf72")
        else:
            self.status("Видео активно", "#67ebca")
        self.stats.setText(f"  {stats['fps']:.1f} кадр/с    ·    кадр {age} мс назад")
        if not self.toggle.isChecked() and self.isVisible() and not self.isMinimized():
            frame = self.stream.latest()
            if frame:
                self.preview.frame(*frame)

    def closeEvent(self, event):
        self.tick.stop()
        self.stream.close()
        event.accept()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", metavar="OUTPUT", help="сразу запустить видео с выбранного монитора")
    args = parser.parse_args()
    app = QApplication([sys.argv[0]])
    app.setDesktopFileName("screen-pilot")
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    try:
        stream = Stream()
    except (RuntimeError, OSError) as exc:
        QMessageBox.warning(None, "Screen Pilot", str(exc))
        return 1
    window = Pilot(stream, args.start)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
