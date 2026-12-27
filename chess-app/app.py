#!/usr/bin/env python3
"""Single-window RoChess assistant for Hyprland and Windows."""
import subprocess
import sys
import threading

from PIL.ImageQt import ImageQt
from PySide6.QtCore import Qt, QRectF, Signal, QLocale
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QFont, QIcon
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QSpinBox, QDoubleSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from engine import probe
from local import Pause, Screen, Stopped, ensure_mouse, outputs, preferences, save_preferences
from provider import Client, Secrets
from series import Series
from board_vision import detect


STYLE = """
QWidget { background: #171819; color: #f1f1f1; font-size: 14px; }
QLabel#title { font-size: 26px; font-weight: 650; }
QLabel#muted { color: #acadaf; font-size: 13px; }
QLabel#status { font-size: 15px; font-weight: 550; }
QTabWidget::pane { border: 0; border-top: 1px solid #353638; }
QTabBar::tab { color: #aaa; border: 0; padding: 11px 22px; }
QTabBar::tab:selected { color: #fff; border-bottom: 2px solid #e6e6e6; }
QLineEdit, QAbstractSpinBox, QComboBox, QPushButton {
    background: #242527; border: 1px solid #3b3c3f; border-radius: 7px;
    min-height: 22px; padding: 6px 10px; selection-background-color: #626366;
}
QComboBox QAbstractItemView { selection-background-color: #414244; }
QLineEdit:focus, QAbstractSpinBox:focus, QComboBox:focus { border-color: #a1a2a6; }
QPushButton { font-weight: 550; }
QPushButton:hover { background: #363739; }
QPushButton#primary { background: #eee; color: #151515; border-color: #eee; }
QPushButton#primary:hover { background: #fff; }
QPushButton:disabled, QPushButton#primary:disabled, QAbstractSpinBox:disabled, QComboBox:disabled,
QLineEdit:disabled { color: #848588; background: #212224; border-color: #303134; }
QCheckBox { spacing: 8px; }
QCheckBox::indicator { width: 16px; height: 16px; border: 1px solid #757679; border-radius: 4px; }
QCheckBox::indicator:checked { background: #eee; border: 4px solid #515255; width: 10px; height: 10px; }
"""


def label(text, style="muted"):
    obj = QLabel(text)
    obj.setObjectName(style)
    obj.setTextFormat(Qt.PlainText)
    obj.setWordWrap(True)
    return obj


def number(minimum, maximum, value):
    field = QSpinBox()
    field.setRange(minimum, maximum)
    field.setValue(value)
    field.setMinimumWidth(78)
    field.setKeyboardTracking(False)
    return field


def row(*widgets):
    layout = QHBoxLayout()
    layout.setSpacing(10)
    for widget in widgets:
        layout.addWidget(widget)
    return layout


class Preview(QWidget):
    selected = Signal(int, int, int)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(355, 210)
        self.image = self.area = self.origin = None
        self.setCursor(Qt.CrossCursor)

    def frame(self):
        w,h = self.image.width(), self.image.height()
        f = min(self.width()/w, self.height()/h)
        return f, (self.width()-w*f)/2, (self.height()-h*f)/2

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#101112"))
        if not self.image:
            p.setPen(QColor("#aaa"))
            p.drawText(self.rect(), Qt.AlignCenter, "Доска определится автоматически\nпосле нажатия «Начать»")
            return
        f, dx, dy = self.frame()
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawPixmap(QRectF(dx,dy,self.image.width()*f,self.image.height()*f),
                     self.image, QRectF(self.image.rect()))
        if self.area:
            x,y,n = self.area
            box = QRectF(dx+x*f, dy+y*f, n*f,n*f)
            p.setPen(QPen(Qt.black, 3))
            p.drawRect(box)
            p.setPen(QPen(Qt.white, 1.2))
            p.drawRect(box)
            for a in (box.left(),box.right()):
                for b in (box.top(),box.bottom()):
                    p.fillRect(QRectF(a-3,b-3,6,6), Qt.white)

    def local(self, event):
        f,dx,dy = self.frame()
        x, y = event.position().toTuple()
        return (min(self.image.width(), max(0, round((x-dx)/f))),
                min(self.image.height(), max(0, round((y-dy)/f))))

    def mousePressEvent(self, event):
        if self.image:
            self.origin = self.local(event)

    def mouseMoveEvent(self, event):
        if self.origin and self.image:
            a,b = self.origin
            x,y = self.local(event)
            n = min(abs(x-a),abs(y-b))
            if n >= 192:
                self.selected.emit(a if x>a else a-n, b if y>b else b-n, n)

    def mouseReleaseEvent(self, event):
        self.origin = None


class Window(QWidget):
    notice = Signal(str, object)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("RoChess · Автоигра")
        self.resize(885, 675)
        self.setMinimumWidth(765)
        self.setStyleSheet(STYLE)
        self.settings = preferences()
        self.secrets = Secrets()
        self.job = self.session = self.frame = None
        self.busy = False
        self.notice.connect(self.receive)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26,21,26,21)
        layout.setSpacing(12)
        heading = row(label("RoChess", "title"),label("Автоигра"))
        heading.addStretch()
        layout.addLayout(heading)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs,1)
        self.game_tab()
        self.api_tab()
        self.status = label("Откройте RoChess и нажмите «Начать».", "status")
        self.status.setMinimumHeight(40)
        self.report = label("")
        self.report.hide()
        self.start = QPushButton("Начать")
        self.start.setObjectName("primary")
        self.start.clicked.connect(self.begin)
        self.stop = QPushButton("Стоп")
        self.stop.clicked.connect(self.cancel)
        for button in (self.stop,self.start):
            button.setMinimumSize(128,28)
        actions = row(self.status, self.start, self.stop)
        actions.setStretch(0,1)
        layout.addLayout(actions)
        layout.addWidget(self.report)
        self.refresh()
        try:
            self.bounds = probe()
            self.elo.valueChanged.connect(self.strength)
            self.mistakes.valueChanged.connect(self.strength)
            self.strength()
        except (Pause, OSError, subprocess.SubprocessError):
            self.range.setText("Проверьте установку Stockfish.")
        self.controls()

    def game_tab(self):
        page = QWidget()
        self.tabs.addTab(page, "Игра")
        split = QHBoxLayout(page)
        split.setContentsMargins(0,20,0,10)
        split.setSpacing(26)
        side = QVBoxLayout()
        side.setSpacing(9)
        self.elo = number(200,3200,self.settings["elo"])
        self.elo.setSingleStep(50)
        self.count = number(1,999,2)
        self.response = QDoubleSpinBox()
        self.response.setLocale(QLocale("ru_RU"))
        self.response.setDecimals(1)
        self.response.setRange(0, 60)
        self.response.setSingleStep(.1)
        self.response.setSuffix(" с")
        self.response.setSpecialValueText("Сразу")
        self.response.setValue(self.settings.get("response_seconds", 0))
        self.response.setToolTip("Минимальное время от обнаружения своего хода до ввода. "
                                 "Ноль отключает ожидание.")
        self.mistakes = number(0,999,self.settings["mistake_every"])
        self.mistakes.setSpecialValueText("Откл.")
        form = QFormLayout()
        form.setVerticalSpacing(10)
        form.addRow("Эло", self.elo)
        form.addRow("Партий", self.count)
        form.addRow("Время ответа", self.response)
        form.addRow("Неточность раз в", self.mistakes)
        self.mistakes.setToolTip("Каждый N-й свой ход. Ноль отключает неточности.")
        side.addLayout(form)
        self.range = label("")
        self.range.setFixedWidth(245)
        self.range.setMinimumHeight(54)
        side.addWidget(self.range)
        side.addSpacing(5)
        side.addWidget(QLabel("Монитор"))
        self.monitor = QComboBox()
        self.monitor.setMinimumWidth(127)
        self.monitor.currentTextChanged.connect(self.reset_view)
        refresh = QPushButton("Обновить")
        refresh.clicked.connect(self.refresh)
        side.addLayout(row(self.monitor,refresh))
        self.capture = QPushButton("Предпросмотр")
        self.capture.clicked.connect(self.preview)
        side.addWidget(self.capture)
        side.addStretch()
        self.history = QLineEdit()
        self.history.setPlaceholderText("Например, e2e4 e7e5")
        side.addWidget(label("История UCI · необязательно"))
        side.addWidget(self.history)
        split.addLayout(side)
        main = QVBoxLayout()
        main.setSpacing(10)
        main.addWidget(QLabel("Область доски"))
        self.canvas = Preview()
        self.canvas.selected.connect(self.set_area)
        main.addWidget(self.canvas,1)
        self.fields = [number(0,20000,0),number(0,20000,0),number(192,20000,192)]
        for f in self.fields:
            f.valueChanged.connect(self.adjust)
        main.addLayout(row(QLabel("X"),self.fields[0],QLabel("Y"),self.fields[1],
                           QLabel("Сторона"),self.fields[2]))
        main.addWidget(label("Можно уточнить границы мышью до запуска. Во время игры область отслеживается автоматически."))
        split.addLayout(main,1)

    def api_tab(self):
        page = QWidget()
        self.tabs.addTab(page, "Модель")
        v = QVBoxLayout(page)
        v.setContentsMargins(0,22,0,0)
        v.setSpacing(15)
        v.addWidget(label("Подключение необязательно. Ходы выбирает локальный Stockfish.", "status"))
        self.url,self.model,self.key = QLineEdit(),QLineEdit(),QLineEdit()
        self.url.setPlaceholderText("http://localhost:8000/v1")
        self.model.setPlaceholderText("Имя модели у провайдера")
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setPlaceholderText("Можно оставить пустым")
        self.url.textChanged.connect(self.key.clear)
        form = QFormLayout()
        form.setVerticalSpacing(10)
        for name, edit in zip(("Базовый URL","Модель","API-ключ"),(self.url,self.model,self.key)):
            form.addRow(name,edit)
        v.addLayout(form)
        self.enable = QCheckBox("Отправлять фрагмент доски при неоднозначном ходе")
        v.addWidget(self.enable)
        v.addWidget(label("Нужна модель с поддержкой изображений. Проверка подключения отправит только текст. "
                          "Ключ хранится в системном хранилище. Если оно недоступно, ключ остаётся в памяти до закрытия окна."))
        self.test = QPushButton("Проверить подключение")
        self.test.clicked.connect(self.test_api)
        v.addWidget(self.test,0,Qt.AlignLeft)
        v.addStretch()

    def strength(self):
        lo,hi = self.bounds
        v = self.elo.value()
        msg = f"Stockfish поддерживает {lo}–{hi}."
        if v < lo or v > hi:
            val = min(hi,max(lo,v))
            msg += f"\n{v} приблизительно. В движке {val}."
            if v < lo and self.mistakes.value():
                msg += " Возможны случайные ходы."
        else:
            msg += "\nЗа границами сила приблизительна."
        self.range.setText(msg)

    def controls(self):
        self.tabs.setEnabled(not self.busy)
        self.capture.setEnabled(bool(self.monitor.currentText()))
        ready = bool(self.monitor.currentText()) and hasattr(self, "bounds")
        self.start.setEnabled(not self.busy and ready)
        self.stop.setEnabled(self.busy and self.job is not None and not self.job.is_set())
        for f in self.fields:
            f.setEnabled(self.frame is not None)

    def reset_view(self):
        self.frame = self.canvas.image = self.canvas.area = None
        self.canvas.update()
        self.controls()

    def refresh(self):
        wanted = self.monitor.currentText() or self.settings["monitor"]
        self.monitor.clear()
        self.reset_view()
        try:
            self.outputs = outputs()
            self.monitor.addItems(list(self.outputs))
            if not wanted and self.outputs:
                wanted = next(iter(self.outputs))
            self.monitor.setCurrentIndex(self.monitor.findText(wanted))
            if wanted not in self.outputs:
                self.status.setText("Выберите доступный монитор.")
            else:
                self.status.setText("Откройте игру или выберите режим в RoChess и нажмите «Начать».")
        except (Pause, RuntimeError) as err:
            self.status.setText(str(err))

    def valid_area(self):
        x,y,n = (f.value() for f in self.fields)
        return x+n <= self.frame.width and y+n <= self.frame.height

    def adjust(self):
        self.canvas.area = tuple(f.value() for f in self.fields)
        self.canvas.update()
        self.controls()

    def set_area(self, x,y,n):
        for f,value in zip(self.fields,(x,y,n)):
            f.setValue(value)
        self.adjust()

    def launch(self, target):
        self.job = threading.Event()
        self.busy = True
        self.controls()
        def worker():
            try:
                target()
            except Stopped:
                self.notice.emit("status", "Остановлено.")
            except Pause as err:
                self.notice.emit("status",str(err))
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as err:
                self.notice.emit("status",f"Проверьте зависимости и доступ к сессии ({type(err).__name__}).")
            except Exception as err:
                self.notice.emit("status",f"Ошибка приложения ({type(err).__name__}).")
            finally:
                self.notice.emit("done",None)
        threading.Thread(target=worker,daemon=True).start()

    def preview(self):
        self.reset_view()
        self.out = self.outputs[self.monitor.currentText()]
        self.status.setText("Получение снимка…")
        def task():
            im = Screen(self.out,self.job).grab()
            self.notice.emit("frame", (im,detect(im)))
        self.launch(task)

    def api_values(self):
        return self.url.text(), self.model.text(), self.key.text(), self.secrets

    def test_api(self):
        values = self.api_values()
        self.status.setText("Проверка подключения…")
        def task():
            msg = Client(*values).test()
            if not self.job.is_set():
                self.notice.emit("status",msg)
        self.launch(task)

    def begin(self):
        self.out = self.outputs[self.monitor.currentText()]
        area = self.canvas.area if self.frame is not None and self.valid_area() else None
        count, elo, mistakes = self.count.value(),self.elo.value(),self.mistakes.value()
        seconds = self.response.value()
        history = self.history.text().lower().split()
        api = self.api_values() if self.enable.isChecked() else None
        self.status.setText("Подготовка серии…")
        self.report.hide()
        self.tabs.setCurrentIndex(0)
        def task():
            client = Client(*api) if api else None
            ensure_mouse(self.job)
            screen = Screen(self.out,self.job)
            save_preferences(elo,self.out.name,mistakes,response_seconds=seconds)
            self.session = Series(screen,area,count,elo,mistakes,self.notice.emit,history,client,
                                  response_seconds=seconds)
            self.session.run()
            self.notice.emit("status","Серия завершена.")
        self.launch(task)

    def cancel(self):
        if self.job:
            self.job.set()
            self.status.setText("Остановка…")
            self.controls()

    def receive(self, kind, data):
        if kind == "done":
            if self.session:
                self.report.setText(self.session.score.report())
                self.report.show()
                self.session = None
                self.history.clear()
                self.reset_view()
            if self.job.is_set():
                self.status.setText("Остановлено.")
            self.busy = False
            self.job = None
            self.controls()
        elif self.job is not None and not self.job.is_set():
            if kind == "status":
                self.status.setText(data)
            elif kind in ("frame", "tracking"):
                self.frame, area = data
                self.canvas.image = QPixmap.fromImage(ImageQt(self.frame))
                sz = min(self.frame.size)
                self.set_area(*(area or ((self.frame.width-sz)//2, (self.frame.height-sz)//2, sz)))
                if kind == "frame":
                    self.status.setText("Доска найдена." if area else
                                        "Ищу доску при запуске. Можно выделить область вручную.")

    def closeEvent(self,event):
        self.cancel()
        event.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    app.setStyle("Fusion")
    app.setDesktopFileName("rochess-autoplay")
    if sys.platform != "win32":
        app.setWindowIcon(QIcon("/usr/share/icons/Papirus-Dark/128x128/apps/chess.svg"))
    app.setFont(QFont("Segoe UI" if sys.platform == "win32" else "Adwaita Sans", 10))
    app.setApplicationName("RoChess")
    window = Window()
    window.show()
    sys.exit(app.exec())
