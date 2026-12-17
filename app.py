from __future__ import annotations

from collections import deque
from datetime import datetime
import os
from pathlib import Path
from queue import Empty, Queue
import struct
import sys
import time

from PySide6.QtCore import QDate, QPointF, QRectF, Qt, QTime, QTimer
from PySide6.QtGui import QActionGroup, QColor, QFont, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QColorDialog, QComboBox,
    QDateEdit, QDialog, QFormLayout, QFrame, QHBoxLayout, QHeaderView, QInputDialog,
    QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QPushButton, QScrollArea,
    QSizePolicy, QSlider, QSpinBox, QStackedWidget, QSystemTrayIcon, QTableWidget, QTableWidgetItem,
    QTimeEdit, QToolButton, QVBoxLayout, QWidget,
)

from appearance import THEME_LABELS, apply_theme
import schedules
from profiles import UNKNOWN, lookup
import settings
from syncleo import (
    BACKLIGHT, CHILD_LOCK, MODES, MODE, NIGHT, PRESETS, PROGRAM, SOUND, START_MODES, TARGET,
    DeviceWorker, Request, cached_endpoint, endpoint_settings, heat_commands, validate_request,
)

APP_NAME = "Polaris Desk"
APP_VERSION = "0.3.1"
GITHUB_PROFILE = "https://github.com/dsm2201"
PAGE_TITLES = ("Чайник", "Свет и звук", "Расписание", "Устройство", "Как подключить", "О программе")
DAYS = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")
ACTIONS = (("Кипячение · 100 °C", 1), ("Нагрев до температуры", 3),
           ("Нагрев с удержанием", 4), ("Кипячение с удержанием", 2), ("IQ-кипячение", 5))
STOP_ACTION = (("Остановить нагрев", 0),)
NIGHT_ACTIONS = (("Включить ночник", 7), ("Выключить ночник", 8))
SCHEDULE_ACTIONS = ACTIONS + STOP_ACTION + NIGHT_ACTIONS
TOGGLE_FEATURES = {"sound": "volume", "backlight": "backlight",
                   "child_lock": "child_lock", "night": "night"}


def schedule_actions(profile):
    heat = tuple((title, mode) for title, mode in ACTIONS if mode in profile.modes)
    return heat + (STOP_ACTION if heat else ()) + (
        NIGHT_ACTIONS if "night" in profile.features else ())


def configure_temperature(spin, profile, mode):
    limits = profile.modes.get(mode)
    adjustable = bool(limits and limits[0] != limits[1])
    if adjustable:
        low, high, step = limits
        spin.setRange(low, high)
        spin.setSingleStep(step)
    spin.setEnabled(adjustable)
    return adjustable
DEVICE_MESSAGES = {
    2: "Проверь чайник и подставку",
    3: "Ошибка термодатчика",
    4: "Ошибка термодатчика",
    5: "Сработала защита от случайного нажатия",
    6: "Рекомендуется сменить воду",
    7: "Вода давно не менялась",
}
WATER_NOTICES = (6, 7)
NAMED_COLORS = ("#49dfc2", "#58a7f6", "#a68bfa", "#ff8eb2", "#ffc17a", "#ebf2ff")
BASE = Path(__file__).resolve().parent


def blocking_error(value):
    return bool(value) and value not in WATER_NOTICES


def label(text="", name=None):
    item = QLabel(text)
    if name:
        item.setObjectName(name)
    return item


def button(text, callback, name=None):
    item = QPushButton(text)
    item.setAutoDefault(False)
    item.clicked.connect(callback)
    if name:
        item.setObjectName(name)
    return item


def panel(name="Card"):
    frame = QFrame()
    frame.setObjectName(name)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(21, 17, 21, 17)
    layout.setSpacing(11)
    return frame, layout


def row(*items, gap=8):
    layout = QHBoxLayout()
    layout.setSpacing(gap)
    for item in items:
        if item is None:
            layout.addStretch()
        elif isinstance(item, QWidget):
            layout.addWidget(item)
        else:
            layout.addLayout(item)
    return layout


def scroll(page):
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(page)
    return area


def app_icon():
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    paint = QPainter(pix)
    paint.setRenderHint(QPainter.RenderHint.Antialiasing)
    paint.setPen(Qt.PenStyle.NoPen)
    paint.setBrush(QColor("#25463f"))
    paint.drawRoundedRect(QRectF(1, 1, 62, 62), 16, 16)
    paint.setPen(QPen(QColor("#a3f6db"), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    paint.drawRoundedRect(QRectF(14, 25, 30, 23), 6, 6)
    paint.drawArc(QRectF(38, 29, 15, 13), -85 * 16, 170 * 16)
    paint.drawLine(QPointF(21, 19), QPointF(21, 14))
    paint.drawLine(QPointF(30, 19), QPointF(30, 11))
    paint.end()
    return QIcon(pix)


class TemperatureChart(QWidget):
    def __init__(self):
        super().__init__()
        self.points = deque(maxlen=150)
        self.setMinimumHeight(115)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def append(self, value):
        now = time.monotonic()
        if self.points and now - self.points[-1][0] < 0.6:
            self.points[-1] = (now, value)
        else:
            self.points.append((now, value))
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self.rect().adjusted(3, 10, -33, -15)
        low, high = 20, 105
        p.setFont(QFont("Segoe UI", 8))
        for value in (25, 50, 75, 100):
            y = r.bottom() - (value - low) * r.height() / (high - low)
            p.setPen(self.palette().color(QPalette.ColorRole.Mid))
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            p.setPen(self.palette().color(QPalette.ColorRole.PlaceholderText))
            p.drawText(r.right() + 6, int(y) + 3, str(value))
        if not self.points:
            p.setPen(self.palette().color(QPalette.ColorRole.PlaceholderText))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, "Ожидаем температуру")
            return
        start = min(self.points[0][0], self.points[-1][0] - 25)
        end = self.points[-1][0]
        path = QPainterPath()
        for index, (instant, temp) in enumerate(self.points):
            x = r.left() + (instant - start) * r.width() / (end - start)
            y = r.bottom() - (max(low, min(high, temp)) - low) * r.height() / (high - low)
            if index:
                path.lineTo(x, y)
            else:
                path.moveTo(x, y)
        if len(self.points) == 1:
            path.lineTo(r.right(), y)
        p.setPen(QPen(self.palette().color(QPalette.ColorRole.Link), 2))
        p.drawPath(path)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.palette().color(QPalette.ColorRole.Link))
        p.drawEllipse(QPointF(x, y), 4, 4)


class ScheduleDialog(QDialog):
    def __init__(self, parent, rule=None):
        super().__init__(parent)
        self.rule = rule or {}
        self.result_rule = None
        self.profile = parent.profile
        self.setWindowTitle("Расписание · Polaris Desk")
        self.setMinimumWidth(440)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)
        layout.addWidget(label("Правило расписания", "CardTitle"))
        form = QFormLayout()
        self.title = QLineEdit(self.rule.get("label", ""))
        self.title.setPlaceholderText("Например, утренний чай")
        self.title.setMaxLength(60)
        form.addRow("Название", self.title)
        self.clock = QTimeEdit(QTime.fromString(self.rule.get("time", "07:30"), "HH:mm"))
        self.clock.setDisplayFormat("HH:mm")
        form.addRow("Время запуска", self.clock)
        self.mode = QComboBox()
        for title, value in schedule_actions(self.profile):
            self.mode.addItem(title, value)
        self.mode.setCurrentIndex(self.mode.findData(self.rule.get("mode", 1)))
        form.addRow("Действие", self.mode)
        self.target = QSpinBox()
        self.target.setRange(30, 100)
        self.target.setSingleStep(5)
        self.target.setSuffix(" °C")
        self.target.setValue(self.rule.get("temperature", 80))
        form.addRow("Температура", self.target)
        self.repeat = QComboBox()
        self.repeat.addItems(["По дням недели", "Один раз"])
        self.repeat.setCurrentIndex(int(bool(self.rule.get("date"))))
        self.when = QDateEdit()
        self.when.setDisplayFormat("dd.MM.yyyy")
        self.when.setCalendarPopup(True)
        self.when.setMinimumDate(QDate.currentDate())
        self.when.setDate(QDate.fromString(self.rule["date"], "yyyy-MM-dd") if self.rule.get("date") else QDate.currentDate())
        form.addRow("Повтор", self.repeat)
        form.addRow("Дата", self.when)
        layout.addLayout(form)
        day_row = QHBoxLayout()
        self.days = []
        for index, day in enumerate(DAYS):
            item = QPushButton(day)
            item.setObjectName("Day")
            item.setCheckable(True)
            item.setAutoDefault(False)
            item.setChecked(index in self.rule.get("days", [0, 1, 2, 3, 4]))
            self.days.append(item)
            day_row.addWidget(item)
        layout.addLayout(day_row)
        self.repeat.currentIndexChanged.connect(self.repeat_changed)
        self.repeat_changed(self.repeat.currentIndex())
        item = label("Polaris Desk должен работать. Для автоматического нагрева оставь в чайнике воду.", "Muted")
        item.setWordWrap(True)
        layout.addWidget(item)
        self.error = label("", "Footer")
        self.error.setProperty("error", True)
        layout.addWidget(self.error)
        layout.addLayout(row(None, button("Отмена", self.reject), button("Сохранить", self.apply, "Primary")))
        self.mode.currentIndexChanged.connect(
            lambda: configure_temperature(self.target, self.profile, self.mode.currentData()))
        self.mode.currentIndexChanged.emit(self.mode.currentIndex())

    def repeat_changed(self, index):
        self.when.setEnabled(index == 1)
        for day in self.days:
            day.setEnabled(index == 0)

    def apply(self):
        try:
            self.result_rule = schedules.make_rule(
                self.title.text(), self.clock.time().toString("HH:mm"),
                [i for i, item in enumerate(self.days) if item.isChecked()],
                self.mode.currentData(), self.target.value(),
                self.when.date().toString("yyyy-MM-dd") if self.repeat.currentIndex() else None,
                self.profile)
        except ValueError as exc:
            self.error.setText(str(exc))
            return
        if self.rule:
            self.result_rule["id"] = self.rule["id"]
            self.result_rule["enabled"] = self.rule["enabled"]
        self.accept()


class MainWindow(QMainWindow):
    def __init__(self, icon):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(icon)
        self.setMinimumSize(780, 560)
        self.resize(1080, 720)
        self.store = settings.load()
        self.theme = self.store.get("theme", "dark")
        if self.theme not in THEME_LABELS:
            self.theme = "dark"
        apply_theme(QApplication.instance(), self.theme)
        self.devices = self.store.setdefault("devices", {})
        self.device = {}
        self.profile = UNKNOWN
        self.rules = []
        self.history = {}
        self.worker = None
        self.events = Queue()
        self.readings = {}
        self.connected = False
        self.connecting = False
        self.quitting = False
        self.tray_hint = False
        self.device_controls = []

        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        shell = QHBoxLayout(root)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        self.pages = QStackedWidget()
        self.pages.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        shell.addWidget(self.build_sidebar())

        body = QVBoxLayout()
        body.setContentsMargins(28, 22, 28, 14)
        body.setSpacing(14)
        shell.addLayout(body, 1)
        heading = QVBoxLayout()
        heading.setSpacing(2)
        self.heading = label("Чайник", "Title")
        self.subheading = label("Polaris IQ Home", "Subtitle")
        heading.addWidget(self.heading)
        heading.addWidget(self.subheading)
        self.badge = label("Поиск устройства", "Badge")
        title_row = row(heading, None, self.badge)
        title_row.setAlignment(self.badge, Qt.AlignmentFlag.AlignVCenter)
        body.addLayout(title_row)
        body.addWidget(self.pages, 1)
        self.footer = label("Подключаемся по локальной сети", "Footer")
        self.footer.setWordWrap(True)
        body.addWidget(self.footer)

        for page in (self.build_dashboard(), self.build_lights(),
                     self.build_schedule(), self.build_device(), self.build_help(), self.build_about()):
            self.pages.addWidget(scroll(page))
        self.tray = self.make_tray(icon)
        self.load_device()
        self.event_timer = QTimer(self)
        self.event_timer.timeout.connect(self.consume_events)
        self.event_timer.start(125)
        self.schedule_timer = QTimer(self)
        self.schedule_timer.timeout.connect(self.tick_schedules)
        self.schedule_timer.start(1000)
        self.render()

    def build_sidebar(self):
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(172)
        nav = QVBoxLayout(sidebar)
        nav.setContentsMargins(14, 23, 12, 16)
        nav.setSpacing(4)
        nav.addWidget(label("Polaris Desk", "Brand"))
        nav.addSpacing(15)
        self.tabs = QButtonGroup(self)
        self.tabs.setExclusive(True)
        for index, title in enumerate(PAGE_TITLES):
            if index == 4:
                nav.addStretch()
            item = QPushButton(title)
            item.setObjectName("Nav")
            item.setAutoDefault(False)
            item.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            item.setCheckable(True)
            item.clicked.connect(lambda _, i=index: self.open_tab(i))
            self.tabs.addButton(item, index)
            nav.addWidget(item)
        self.tabs.button(0).setChecked(True)
        nav.addSpacing(8)
        self.theme_button = QToolButton()
        self.theme_button.setObjectName("Nav")
        self.theme_button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.theme_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.theme_button.setMenu(self.theme_menu(sidebar))
        self.theme_button.setText(f"Тема · {THEME_LABELS[self.theme].lower()}")
        nav.addWidget(self.theme_button)
        return sidebar

    def theme_menu(self, parent):
        menu = QMenu("Тема", parent)
        group = QActionGroup(menu)
        group.setExclusive(True)
        for key, name in THEME_LABELS.items():
            action = menu.addAction(name)
            action.setCheckable(True)
            action.setData(key)
            group.addAction(action)
        menu.aboutToShow.connect(lambda: next(
            action for action in group.actions() if action.data() == self.theme
        ).setChecked(True))
        group.triggered.connect(lambda action: self.set_theme(action.data()))
        return menu

    def set_theme(self, theme):
        if theme == self.theme:
            return
        self.theme = theme
        self.store["theme"] = theme
        apply_theme(QApplication.instance(), theme)
        self.theme_button.setText(f"Тема · {THEME_LABELS[theme].lower()}")
        self.chart.update()
        settings.save(self.store)

    def open_tab(self, index):
        self.pages.setCurrentIndex(index)
        self.tabs.button(index).setChecked(True)
        self.refresh_heading()

    def refresh_heading(self):
        index = self.pages.currentIndex()
        self.heading.setText(PAGE_TITLES[index])
        self.subheading.setText(self.profile.name)
        self.subheading.setVisible(0 <= index < 4)
        self.badge.setVisible(0 <= index < 4)

    def open_from_tray(self, index):
        self.open_tab(index)
        self.reveal()

    def page(self):
        widget = QWidget()
        widget.setObjectName("Page")
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(12)
        return widget, layout

    def build_dashboard(self):
        widget, content = self.page()
        hero, hero_layout = panel("Hero")
        hero_layout.addLayout(row(label("Температура воды", "Eyebrow"), None))
        self.temperature = label("—", "Temp")
        self.temperature.setMinimumWidth(173)
        self.chart = TemperatureChart()
        hero_layout.addLayout(row(self.temperature, self.chart, gap=22))
        self.mode_label = label("Ожидание данных", "Metric")
        self.target_label = label("Цель —", "Muted")
        hero_layout.addLayout(row(self.mode_label, None, self.target_label))
        self.water_notice = label("", "Footer")
        self.water_notice.setWordWrap(True)
        self.water_notice.setProperty("error", True)
        self.water_notice.hide()
        hero_layout.addWidget(self.water_notice)
        content.addWidget(hero)

        controls, control_layout = panel()
        control_layout.addWidget(label("Управление нагревом", "CardTitle"))
        self.boil = button("Кипятить · 100 °C", lambda: self.start_heat(1, 100), "Primary")
        self.stop_button = button("Остановить", self.stop_heat, "Stop")
        control_layout.addLayout(row(self.boil, self.stop_button, None))
        self.heat_mode = QComboBox()
        self.heat_target = QSpinBox()
        self.heat_target.setRange(30, 100)
        self.heat_target.setSingleStep(5)
        self.heat_target.setValue(80)
        self.heat_target.setSuffix(" °C")
        self.heat_target.valueChanged.connect(self.remember_target)
        self.heat_mode.currentIndexChanged.connect(self.render)
        self.heat_start = button("Запустить", lambda: self.start_heat(
            self.heat_mode.currentData(), self.heat_target.value()))
        self.set_target = button("Задать цель", self.set_temperature)
        self.set_target.setToolTip("Передать целевую температуру отдельной командой")
        control_layout.addLayout(row(self.heat_mode, self.heat_target, None))
        control_layout.addLayout(row(self.heat_start, self.set_target, None))
        self.device_controls.extend((self.boil, self.stop_button, self.heat_start, self.set_target))
        content.addWidget(controls)

        presets, preset_layout = panel()
        preset_layout.addWidget(label("Температуры для напитков", "CardTitle"))
        self.preset = QComboBox()
        for name, temperature in PRESETS.items():
            self.preset.addItem(f"{name} · {temperature} °C", temperature)
        self.pick_preset = button("Выбрать", self.select_preset)
        preset_layout.addLayout(row(self.preset, self.pick_preset, None))
        content.addWidget(presets)
        self.next_run = label("", "Muted")
        content.addWidget(self.next_run)
        content.addStretch()
        return widget

    def build_lights(self):
        widget, content = self.page()
        controls, layout = panel()
        layout.addWidget(label("Подсветка", "CardTitle"))
        self.toggles = {}
        for title, key, code in (
            ("Подсветка при нагреве", "backlight", BACKLIGHT),
            ("Ночник в режиме ожидания", "night", NIGHT),
        ):
            self.add_toggle(layout, title, key, code)
        layout.addWidget(label("Цвет ночника"))
        color_row = QHBoxLayout()
        self.colors = []
        for color in NAMED_COLORS:
            swatch = button("", lambda _=False, value=color: self.choose_color(QColor(value)))
            swatch.setFixedSize(30, 30)
            swatch.setAccessibleName(f"Цвет {color}")
            swatch.setToolTip(color)
            swatch.setStyleSheet(
                f"QPushButton:enabled {{background:{color}; padding: 0;}}"
                "QPushButton:enabled:hover {border-color: #121212;}"
                "QPushButton:disabled {padding: 0;}"
            )
            color_row.addWidget(swatch)
            self.colors.append(swatch)
        self.custom_color = button("Свой цвет…", self.open_color)
        color_row.addWidget(self.custom_color)
        color_row.addStretch()
        layout.addLayout(color_row)
        self.color_status = label("Текущий цвет —", "Muted")
        self.brightness = QSlider(Qt.Orientation.Horizontal)
        self.brightness.setRange(1, 100)
        self.brightness.setValue(100)
        self.brightness.setMinimumWidth(150)
        self.brightness.setMaximumWidth(260)
        self.brightness.setToolTip("Изменяет яркость RGB-ночника")
        self.brightness.sliderReleased.connect(self.set_brightness)
        layout.addLayout(row(label("Яркость ночника"), self.brightness, self.color_status, None))
        self.device_controls.extend((*self.colors, self.custom_color, self.brightness))
        content.addWidget(controls)
        options, option_layout = panel()
        option_layout.addWidget(label("Звук и блокировка", "CardTitle"))
        self.add_toggle(option_layout, "Звуковые сигналы", "sound", SOUND)
        self.add_toggle(option_layout, "Защита от детей", "child_lock", CHILD_LOCK)
        content.addWidget(options)
        content.addStretch()
        return widget

    def add_toggle(self, layout, title, key, code):
        item = QPushButton("—")
        item.setObjectName("Toggle")
        item.setCheckable(True)
        item.setAutoDefault(False)
        item.setFixedWidth(126)
        item.clicked.connect(lambda checked: self.switch_clicked(item, title, key, code, checked))
        self.toggles[key] = item
        layout.addLayout(row(label(title), None, item))

    def build_schedule(self):
        widget, content = self.page()
        box, layout = panel()
        self.add_schedule = button("Добавить", self.add_rule, "Primary")
        layout.addLayout(row(label("Расписания Windows", "CardTitle"), None, self.add_schedule))
        explanation = label("Правила выбранного чайника работают и в трее. При переключении правила остальных чайников приостанавливаются.", "Muted")
        explanation.setWordWrap(True)
        layout.addWidget(explanation)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(("Название", "Время", "Дни", "Действие", "Статус"))
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.setMinimumHeight(190)
        self.table.doubleClicked.connect(lambda _: self.edit_rule())
        layout.addWidget(self.table)
        self.schedule_status = label("", "Muted")
        self.schedule_status.setWordWrap(True)
        layout.addWidget(self.schedule_status)
        layout.addLayout(row(button("Изменить", self.edit_rule), button("Вкл. / пауза", self.toggle_rule),
                             button("Удалить", self.delete_rule), None))
        content.addWidget(box)
        content.addStretch()
        return widget

    def build_device(self):
        widget, content = self.page()
        card, layout = panel()
        layout.addWidget(label("Подключение", "CardTitle"))
        self.device_select = QComboBox()
        self.device_select.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.device_select.setMinimumContentsLength(22)
        self.device_select.currentIndexChanged.connect(self.switch_device)
        layout.addWidget(self.device_select)
        layout.addLayout(row(button("Добавить по ссылке…", self.update_share, "Primary"), None))
        self.device_lines = {}
        for title, field in (("Идентификатор", "mac"), ("Тип Syncleo", "type"), ("Локальный адрес", "endpoint"),
                             ("Прошивка", "firmware"), ("Версия оборудования", "hardware"),
                             ("Состояние", "error")):
            value = label("—", "Muted")
            value.setWordWrap(True)
            value.setAlignment(Qt.AlignmentFlag.AlignRight)
            self.device_lines[field] = value
            layout.addLayout(row(label(title), None, value))
        layout.addLayout(row(button("Переподключиться", self.start_worker),
                             button("Как подключить", lambda: self.open_tab(4)), None))
        content.addWidget(card)
        content.addStretch()
        return widget


    def build_help(self):
        widget, content = self.page()
        sections = (
            ("Подключите чайник к Wi-Fi",
             "Поставьте чайник на базу и добавьте его в Polaris IQ Home на телефоне. "
             "Для первичной настройки выберите домашнюю сеть 2,4 ГГц. "
             "Откройте карточку чайника и проверьте, что приложение показывает текущую температуру."),
            ("Скопируйте ссылку из IQ Home",
             "В карточке чайника откройте настройки и выберите «Поделиться устройством». "
             "Нажмите «Копировать ссылку» или воспользуйтесь меню «Поделиться» на телефоне. "
             "Перенесите ссылку на компьютер удобным способом. Ссылка даёт доступ к чайнику, храните её как пароль."),
            ("Добавьте чайник в Polaris Desk",
             "Подключите компьютер к той же локальной сети. Можно использовать Wi-Fi или Ethernet, "
             "если устройства видят друг друга. Откройте «Устройство» → «Добавить по ссылке…», "
             "вставьте ссылку целиком и нажмите OK. Когда появится «В сети», откройте вкладку «Чайник» "
             "и проверьте температуру. Другие чайники добавляются так же."),
            ("Если подключение не получилось",
             "«Чайник пока не найден» — проверьте, что он на включённой базе и виден в IQ Home. "
             "Гостевая сеть и изоляция клиентов могут мешать обнаружению. После проверки нажмите "
             "«Переподключиться». Если поиск mDNS не сработает, Polaris Desk попробует последний "
             "адрес, сохранённый после успешного подключения. Если адрес чайника изменился, "
             "временно подключите компьютер по Wi-Fi и повторите поиск.\n\n"
             "«Чайник отклонил токен» — получите новую ссылку в IQ Home и вставьте её через "
             "«Добавить по ссылке…». Для того же чайника приложение обновит доступ.\n\n"
             "При статусе «только показ состояния» доступны показания. Набор команд зависит от типа устройства."),
        )
        for heading, description in sections:
            card, layout = panel()
            layout.addWidget(label(heading, "CardTitle"))
            paragraph = label(description, "HelpText")
            paragraph.setWordWrap(True)
            paragraph.setTextFormat(Qt.TextFormat.PlainText)
            paragraph.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(paragraph)
            content.addWidget(card)
        content.addLayout(row(button("Открыть настройки подключения", lambda: self.open_tab(3), "Primary"), None))
        content.addStretch()
        return widget

    def build_about(self):
        widget, content = self.page()
        card, layout = panel()
        layout.addWidget(label(f"{APP_NAME} {APP_VERSION}", "CardTitle"))
        description = label("Локальное управление чайниками Polaris IQ Home в Windows.", "HelpText")
        description.setWordWrap(True)
        layout.addWidget(description)
        for title, url in (
            ("GitHub автора · dsm2201", GITHUB_PROFILE),
            ("Syncleo", "https://github.com/samoswall/Syncleo"),
            ("polaris_pwk_1725cgld", "https://github.com/gch1p/polaris_pwk_1725cgld"),
        ):
            link = label(f'<a href="{url}">{title}</a>')
            link.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse |
                                         Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
            link.setOpenExternalLinks(True)
            layout.addWidget(link)
        content.addWidget(card)
        content.addStretch()
        return widget

    def refresh_devices(self):
        self.device_select.blockSignals(True)
        self.device_select.clear()
        for mac, device in self.devices.items():
            name = lookup(device.get("type")).name
            self.device_select.addItem(f"{name} · {mac[-4:].upper()}", mac)
        self.device_select.setCurrentIndex(self.device_select.findData(self.store.get("active")))
        self.device_select.blockSignals(False)

    def switch_device(self, _index):
        mac = self.device_select.currentData()
        if mac and mac != self.store.get("active"):
            self.store["active"] = mac
            settings.save(self.store)
            self.load_device()

    def load_device(self):
        self.devices = self.store["devices"]
        self.device = self.devices.get(self.store.get("active"), {})
        self.rules = self.device.setdefault("schedules", [])
        self.history = self.device.setdefault("last_runs", {})
        self.refresh_devices()
        self.start_worker()

    def configure_profile(self, device_type):
        self.profile = lookup(device_type)
        self.refresh_heading()
        current_mode = self.heat_mode.currentData()
        self.heat_mode.blockSignals(True)
        self.heat_mode.clear()
        for title, mode in ACTIONS:
            if mode in self.profile.modes:
                self.heat_mode.addItem(title, mode)
        for preferred in (current_mode, 3, 1):
            index = self.heat_mode.findData(preferred)
            if index >= 0:
                self.heat_mode.setCurrentIndex(index)
                break
        self.heat_mode.blockSignals(False)
        self.heat_target.blockSignals(True)
        configure_temperature(self.heat_target, self.profile, self.heat_mode.currentData())
        self.heat_target.setValue(self.device.get("target", 80))
        self.heat_target.blockSignals(False)
        self.refresh_rules()

    def remember_target(self, value):
        if self.store.get("active") and self.heat_target.isEnabled():
            self.device["target"] = value
            settings.save(self.store)

    def tell(self, text, error=False):
        self.footer.setText(text)
        self.footer.setProperty("error", error)
        self.footer.style().unpolish(self.footer)
        self.footer.style().polish(self.footer)

    def select_preset(self):
        value = self.preset.currentData()
        mode = 1 if value == 100 else 3
        limits = self.profile.modes.get(mode)
        if limits is None or not limits[0] <= value <= limits[1] or (value - limits[0]) % limits[2]:
            self.tell("Эта температура недоступна для выбранного чайника.", True)
            return
        self.heat_mode.setCurrentIndex(self.heat_mode.findData(mode))
        self.heat_target.setValue(value)
        self.heat_start.setFocus()
        self.tell(f"Выбрано {value} °C. Нажми «Запустить».")

    def start_heat(self, mode, temperature):
        if blocking_error(self.readings.get("error")):
            self.tell("Чайник сообщает об ошибке. Проверь устройство.", True)
            return
        if self.readings.get("child_lock"):
            self.tell("Включена блокировка от детей. Её можно снять в «Свет и звук».", True)
            return
        try:
            commands = heat_commands(self.profile, mode, temperature)
        except ValueError as exc:
            self.tell(str(exc), True)
            return
        self.send(Request(dict((value, title) for title, value in ACTIONS)[mode], commands))

    def set_temperature(self):
        value = self.heat_target.value()
        self.send(Request(f"Цель {value} °C", ((TARGET, struct.pack("<H", value)),)))

    def stop_heat(self):
        self.send(Request("Остановить нагрев", ((MODE, b"\x00"),)))

    def switch_clicked(self, item, title, key, code, checked):
        item.setChecked(bool(self.readings.get(key)))
        self.send(Request(title, ((code, bytes([int(checked)])),)))

    def open_color(self):
        color = QColor(*self.readings.get("color", (73, 223, 194)))
        choice = QColorDialog.getColor(color, self, "Цвет ночника")
        if choice.isValid():
            self.choose_color(choice)

    def set_brightness(self):
        rgb = self.readings.get("color", (73, 223, 194))
        top = max(rgb)
        if not top:
            rgb, top = (255, 255, 255), 255
        bright = self.brightness.value() / 100
        self.choose_color(QColor(*(round(channel / top * bright * 255) for channel in rgb)))

    def choose_color(self, color):
        self.send(Request("Цвет ночника", (
            (NIGHT, b"\x01"), (PROGRAM, bytes([0, color.red(), color.green(), color.blue()])))))

    def send(self, request):
        try:
            if self.connected:
                validate_request(self.profile, request)
        except ValueError as exc:
            self.tell(str(exc), True)
            return False
        if self.connected and self.worker and self.worker.submit(request):
            self.tell(f"{request.label} · отправляем…")
            return True
        self.tell("Чайник сейчас вне сети.", True)
        return False

    def start_worker(self):
        if self.worker:
            self.worker.stop.set()
            self.worker.online.clear()
        self.connected = False
        self.connecting = True
        self.readings.clear()
        self.chart.points.clear()
        self.chart.update()
        self.events = Queue()
        mac = self.store.get("active", "")
        self.configure_profile(self.device.get("type"))
        self.worker = DeviceWorker(mac, settings.get_token(self.device), self.events, self.device.get("type"),
                                   cached_endpoint(self.device.get("endpoint")))
        self.worker.start()
        self.render()

    def update_share(self):
        text, accepted = QInputDialog.getText(
            self, "Подключить чайник", "Ссылка «Поделиться устройством» из IQ Home",
            QLineEdit.EchoMode.Password)
        if not accepted:
            return
        try:
            settings.set_share(self.store, text)
        except (ValueError, OSError) as exc:
            self.tell(str(exc), True)
            return
        self.load_device()

    def consume_events(self):
        changed = False
        while True:
            try:
                kind, data = self.events.get_nowait()
            except Empty:
                break
            if kind == "state":
                old_mode, old_error = self.readings.get("mode"), self.readings.get("error")
                self.readings.update(data)
                if self.connected and data.get("mode") == 0 and old_mode in START_MODES:
                    self.tray.showMessage(APP_NAME, "Нагрев остановлен")
                if data.get("error") in WATER_NOTICES and data["error"] != old_error and self.connected:
                    self.tray.showMessage(APP_NAME, DEVICE_MESSAGES[data["error"]])
                if "temperature" in data:
                    self.chart.append(data["temperature"])
                changed = True
            elif kind == "online":
                self.connected, self.connecting = True, False
                self.readings.update(endpoint=f"{data.ip}:{data.port}", firmware=data.firmware)
                value = endpoint_settings(data)
                if self.device.get("endpoint") != value:
                    self.device["endpoint"] = value
                    settings.save(self.store)
                if self.device.get("type") is None:
                    self.device["type"] = data.device_type
                    settings.save(self.store)
                    self.refresh_devices()
                    self.configure_profile(data.device_type)
                self.tell("Локальная связь установлена" if self.profile.modes
                          else "Локальная связь установлена · только показ состояния")
                changed = True
            elif kind in ("connecting", "offline"):
                self.connected, self.connecting = False, kind == "connecting"
                if kind == "offline":
                    self.readings.clear()
                    self.tell(data, True)
                changed = True
            elif kind == "result":
                request, success, message = data
                self.tell(f"{request.label} · {message}", not success)
                if request.schedule_id and request.schedule_id in self.history:
                    self.history[request.schedule_id]["result"] = message
                    settings.save(self.store)
                    self.refresh_rules()
        if changed:
            self.render()

    def render(self):
        self.badge.setText("●  В сети" if self.connected else "●  Поиск" if self.connecting else "●  Вне сети")
        self.badge.setProperty("online", self.connected)
        self.badge.style().unpolish(self.badge)
        self.badge.style().polish(self.badge)
        for control in self.device_controls:
            control.setEnabled(self.connected)
        ready = self.connected and self.readings.get("mode") is not None
        heat_allowed = ready and not (
            blocking_error(self.readings.get("error")) or self.readings.get("child_lock"))
        self.boil.setEnabled(heat_allowed and 1 in self.profile.modes)
        self.heat_start.setEnabled(heat_allowed and self.heat_mode.currentData() in self.profile.modes)
        self.stop_button.setEnabled(self.connected and bool(self.profile.modes))
        self.heat_mode.setEnabled(bool(self.profile.modes))
        self.pick_preset.setEnabled(bool(self.profile.modes))
        self.heat_target.blockSignals(True)
        target_enabled = configure_temperature(self.heat_target, self.profile, self.heat_mode.currentData())
        self.heat_target.blockSignals(False)
        self.set_target.setEnabled(self.connected and target_enabled)
        self.add_schedule.setEnabled(bool(schedule_actions(self.profile)))
        for control in (*self.colors, self.custom_color, self.brightness):
            control.setEnabled(self.connected and "rgb" in self.profile.features)
        temp = self.readings.get("temperature")
        self.temperature.setText(f"{temp:g}°" if temp is not None and self.connected else "—")
        mode = self.readings.get("mode")
        self.mode_label.setText(
            MODES.get(mode, f"Режим {mode}" if mode is not None else "Ожидание данных")
            if self.connected else "Чайник вне сети" if self.device else "Добавьте чайник")
        target = self.readings.get("target")
        self.target_label.setText(f"Цель  {target:g} °C" if self.connected and target else "Цель  —")
        for key, toggle in self.toggles.items():
            value = self.readings.get(key)
            toggle.setChecked(bool(value))
            toggle.setText("Включено" if value else "Выключено" if value is not None else "—")
            toggle.setEnabled(self.connected and TOGGLE_FEATURES[key] in self.profile.features)
        color = self.readings.get("color")
        if color and not self.brightness.isSliderDown():
            self.brightness.setValue(max(1, round(max(color) / 255 * 100)))
        self.color_status.setText(f"{QColor(*color).name().upper()}" if color else "Цвет —")
        self.device_lines["mac"].setText(self.store.get("active") or "—")
        self.device_lines["type"].setText(str(self.device.get("type") or "—"))
        for field in ("endpoint", "firmware", "hardware"):
            self.device_lines[field].setText(self.readings.get(field) or "—")
        error = self.readings.get("error")
        error_text = DEVICE_MESSAGES.get(error, f"Код ошибки {error}") if error else ("Ошибок нет" if error == 0 else "—")
        self.device_lines["error"].setText(error_text)
        self.water_notice.setText(error_text)
        self.water_notice.setVisible(self.connected and bool(error))
        self.tray.setToolTip(f"{APP_NAME} · {temp:g} °C" if temp is not None and self.connected else APP_NAME)
        self.tray_off.setEnabled(self.stop_button.isEnabled())
        self.tray_boil.setEnabled(self.boil.isEnabled())
        self.refresh_next_rule()

    def make_tray(self, icon):
        tray = QSystemTrayIcon(icon, self)
        menu = QMenu(self)
        menu.addAction("Открыть Polaris Desk", self.reveal)
        menu.addSeparator()
        self.tray_boil = menu.addAction("Кипятить · 100 °C", lambda: self.start_heat(1, 100))
        self.tray_off = menu.addAction("Остановить нагрев", self.stop_heat)
        menu.addSeparator()
        menu.addAction("Как подключить", lambda: self.open_from_tray(4))
        menu.addAction("О программе", lambda: self.open_from_tray(5))
        menu.addMenu(self.theme_menu(menu))
        menu.addSeparator()
        menu.addAction("Выход", self.quit)
        tray.setContextMenu(menu)
        tray.activated.connect(lambda reason: self.reveal() if reason in (
            QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick) else None)
        if QSystemTrayIcon.isSystemTrayAvailable():
            tray.show()
        return tray

    def reveal(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def changeEvent(self, event):
        super().changeEvent(event)
        if (event.type() == event.Type.WindowStateChange and self.isMinimized() and
                hasattr(self, "tray") and self.tray.isVisible()):
            QTimer.singleShot(0, self.hide)

    def closeEvent(self, event):
        if self.quitting or not self.tray.isVisible():
            if self.worker:
                self.worker.stop.set()
            event.accept()
            return
        self.hide()
        event.ignore()
        if not self.tray_hint:
            self.tray.showMessage(APP_NAME, "Приложение осталось в трее. Расписания продолжают работать.")
            self.tray_hint = True

    def quit(self):
        self.quitting = True
        if self.worker:
            self.worker.stop.set()
        self.tray.hide()
        QApplication.instance().quit()

    def selected_rule(self):
        table_row = self.table.currentRow()
        if 0 <= table_row < len(self.rules):
            return self.rules[table_row]
        return None

    def add_rule(self):
        if not schedule_actions(self.profile):
            return
        dialog = ScheduleDialog(self)
        if dialog.exec():
            self.rules.append(dialog.result_rule)
            self.persist_rules()

    def edit_rule(self):
        current = self.selected_rule()
        if current is None:
            self.schedule_status.setText("Выбери расписание в таблице.")
            return
        if not schedule_actions(self.profile):
            self.schedule_status.setText("Для этого типа команды расписания недоступны.")
            return
        dialog = ScheduleDialog(self, current)
        if dialog.exec():
            self.rules[self.rules.index(current)] = dialog.result_rule
            self.persist_rules()

    def toggle_rule(self):
        current = self.selected_rule()
        if current:
            current["enabled"] = not current["enabled"]
            self.persist_rules()

    def delete_rule(self):
        current = self.selected_rule()
        if current:
            self.rules.remove(current)
            self.history.pop(current["id"], None)
            self.persist_rules()

    def persist_rules(self):
        settings.save(self.store)
        self.refresh_rules()

    def refresh_next_rule(self):
        upcoming = schedules.next_rule(self.rules, datetime.now())
        self.next_run.setText(
            f"Ближайшее расписание  ·  {upcoming[0]:%d.%m %H:%M}  ·  {upcoming[1]}" if upcoming else "")

    def refresh_rules(self):
        active = self.selected_rule()
        self.table.setRowCount(len(self.rules))
        for index, rule in enumerate(self.rules):
            prior = self.history.get(rule["id"], {})
            title = dict((mode, title) for title, mode in SCHEDULE_ACTIONS).get(rule["mode"], "Режим")
            if rule["mode"] in (2, 3, 4):
                title += f" · {rule['temperature']} °C"
            state = "Активно" if rule["enabled"] else "На паузе"
            if prior and (rule["enabled"] or rule.get("date")):
                state = prior.get("result") or state
            for column, value in enumerate((rule["label"], rule["time"],
                                           rule.get("date") or ", ".join(DAYS[day] for day in rule["days"]),
                                           title, state)):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                self.table.setItem(index, column, item)
            if active and active["id"] == rule["id"]:
                self.table.selectRow(index)
        self.schedule_status.setText("" if self.rules else "Расписаний пока нет.")
        self.refresh_next_rule()

    def tick_schedules(self):
        due = list(schedules.due_rules(self.rules, self.history, datetime.now()))
        if not due:
            return
        due.sort(key=lambda pair: pair[0]["mode"] != 0)
        groups = set()
        ready = []
        for rule, occurrence in due:
            mode = rule["mode"]
            group = "night" if mode in (schedules.NIGHT_ON, schedules.NIGHT_OFF) else "heat"
            if group in groups:
                result = "Пропущено: совпало с другим правилом"
            elif not self.connected:
                result = "Пропущено: чайник вне сети"
            elif mode in START_MODES and (blocking_error(self.readings.get("error")) or self.readings.get("child_lock")):
                result = "Пропущено: ошибка или блокировка"
            elif mode in START_MODES and self.readings.get("mode") != 0:
                result = "Пропущено: чайник занят или режим неизвестен"
            else:
                try:
                    request = schedules.request_for(rule, self.profile)
                    validate_request(self.profile, request)
                except ValueError as exc:
                    result = f"Пропущено: {exc}"
                else:
                    result = "Передаём команду"
                    ready.append(request)
            groups.add(group)
            if rule.get("date"):
                rule["enabled"] = False
            self.history[rule["id"]] = {"at": occurrence, "result": result}
        settings.save(self.store)
        for request in ready:
            if not self.send(request):
                self.history[request.schedule_id]["result"] = "Пропущено: связь потеряна"
                settings.save(self.store)
        self.refresh_rules()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationVersion(APP_VERSION)
    app.setStyle("Fusion")
    instance = f"PolarisDesk_{os.environ.get('USERNAME', 'user')}"
    client = QLocalSocket()
    client.connectToServer(instance)
    if client.waitForConnected(250):
        client.write(b"show")
        client.waitForBytesWritten(400)
        return 0
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    if not server.listen(instance):
        QMessageBox.warning(None, APP_NAME, "Не удалось открыть приложение в одном экземпляре.")
        return 1
    window = MainWindow(app_icon())

    def activate():
        connection = server.nextPendingConnection()
        if connection is not None:
            connection.disconnectFromServer()
            connection.deleteLater()
        window.reveal()

    server.newConnection.connect(activate)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
