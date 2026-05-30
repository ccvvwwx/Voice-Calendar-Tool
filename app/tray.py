from __future__ import annotations

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import QMenu, QSystemTrayIcon, QWidget


class TrayController(QObject):
    voice_start_requested = Signal()
    voice_stop_requested = Signal()
    calendar_requested = Signal()
    today_requested = Signal()
    upcoming_requested = Signal()
    speaker_enroll_requested = Signal()
    quit_requested = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.parent_window = parent
        self.tray = QSystemTrayIcon(parent)
        icon = parent.windowIcon()
        if icon.isNull():
            icon = QIcon()
        self.tray.setIcon(icon)
        self.tray.setToolTip("语音日历助手")
        self.tray.activated.connect(self._handle_activated)

        menu = QMenu(parent)
        show_action = QAction("显示", parent)
        voice_start_action = QAction("开始语音", parent)
        voice_stop_action = QAction("停止语音", parent)
        speaker_enroll_action = QAction("录入声纹", parent)
        calendar_action = QAction("查看日历", parent)
        today_action = QAction("查看今天", parent)
        upcoming_action = QAction("查看本周", parent)
        quit_action = QAction("退出", parent)

        show_action.triggered.connect(self.parent_window.show)
        voice_start_action.triggered.connect(self.voice_start_requested.emit)
        voice_stop_action.triggered.connect(self.voice_stop_requested.emit)
        speaker_enroll_action.triggered.connect(self.speaker_enroll_requested.emit)
        calendar_action.triggered.connect(self.calendar_requested.emit)
        today_action.triggered.connect(self.today_requested.emit)
        upcoming_action.triggered.connect(self.upcoming_requested.emit)
        quit_action.triggered.connect(self.quit_requested.emit)

        menu.addAction(show_action)
        menu.addSeparator()
        menu.addAction(voice_start_action)
        menu.addAction(voice_stop_action)
        menu.addAction(speaker_enroll_action)
        menu.addSeparator()
        menu.addAction(calendar_action)
        menu.addAction(today_action)
        menu.addAction(upcoming_action)
        menu.addSeparator()
        menu.addAction(quit_action)
        self.tray.setContextMenu(menu)

    def show(self) -> None:
        self.tray.show()

    def hide(self) -> None:
        self.tray.hide()

    def _handle_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            if self.parent_window.isVisible():
                self.parent_window.hide()
            else:
                self.parent_window.show()
                self.parent_window.raise_()
