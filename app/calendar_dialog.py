from __future__ import annotations

from datetime import datetime, time, timedelta

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QTextCharFormat
from PySide6.QtWidgets import (
    QCalendarWidget,
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from app.event_editor_dialog import EventEditorDialog
from calendar_core.event_service import EventService
from calendar_core.models import CalendarEvent


class CalendarDialog(QDialog):
    def __init__(self, event_service: EventService, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.event_service = event_service
        self.setWindowTitle("日历")
        self.resize(760, 500)

        self.calendar = QCalendarWidget(self)
        self.calendar.setGridVisible(True)
        self.calendar.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
        self.calendar.selectionChanged.connect(self._refresh_selected_date_events)
        self.calendar.currentPageChanged.connect(lambda _year, _month: self.refresh())

        self.date_title = QLabel(self)
        self.date_title.setObjectName("dateTitle")

        self.event_count = QLabel(self)
        self.event_count.setObjectName("eventCount")

        self.event_list = QListWidget(self)
        self.event_list.setAlternatingRowColors(True)
        self.event_list.itemDoubleClicked.connect(lambda _item: self._edit_selected_event())

        add_button = QPushButton("新增", self)
        edit_button = QPushButton("编辑", self)
        delete_button = QPushButton("删除", self)
        today_button = QPushButton("今天", self)
        refresh_button = QPushButton("刷新", self)
        add_button.clicked.connect(self._add_event)
        edit_button.clicked.connect(self._edit_selected_event)
        delete_button.clicked.connect(self._delete_selected_event)
        today_button.clicked.connect(self._select_today)
        refresh_button.clicked.connect(self.refresh)

        right_panel = QWidget(self)
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(16, 12, 16, 12)
        right_layout.setSpacing(10)
        right_layout.addWidget(self.date_title)
        right_layout.addWidget(self.event_count)
        right_layout.addWidget(self.event_list, 1)

        button_row = QHBoxLayout()
        button_row.addWidget(add_button)
        button_row.addWidget(edit_button)
        button_row.addWidget(delete_button)
        button_row.addStretch(1)
        button_row.addWidget(today_button)
        button_row.addWidget(refresh_button)
        right_layout.addLayout(button_row)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.addWidget(self.calendar)
        splitter.addWidget(right_panel)
        splitter.setSizes([430, 330])

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.addWidget(splitter)

        self.setStyleSheet(
            """
            QDialog {
                background: #fff8fb;
            }
            QCalendarWidget QWidget {
                alternate-background-color: #fff0f6;
            }
            QCalendarWidget QToolButton {
                color: #4f3340;
                font-weight: 700;
                padding: 6px;
            }
            QCalendarWidget QAbstractItemView {
                selection-background-color: #ef7fa8;
                selection-color: white;
                font-size: 13px;
            }
            QLabel#dateTitle {
                color: #4f3340;
                font-size: 18px;
                font-weight: 700;
            }
            QLabel#eventCount {
                color: #8a5a6d;
                font-size: 13px;
            }
            QListWidget {
                background: rgba(255, 255, 255, 220);
                border: 1px solid rgba(235, 128, 168, 180);
                border-radius: 8px;
                padding: 6px;
                color: #4f3340;
            }
            QListWidget::item {
                padding: 8px;
            }
            QPushButton {
                background: #ef7fa8;
                color: white;
                border: none;
                border-radius: 6px;
                padding: 7px 14px;
                font-weight: 700;
            }
            QPushButton:hover {
                background: #e56c99;
            }
            """
        )
        self.refresh()

    def show_for_today(self) -> None:
        self._select_today()
        self.show()
        self.raise_()
        self.activateWindow()

    def refresh(self) -> None:
        self._highlight_visible_month_events()
        self._refresh_selected_date_events()

    def _select_today(self) -> None:
        self.calendar.setSelectedDate(QDate.currentDate())
        self.refresh()

    def _refresh_selected_date_events(self) -> None:
        selected = self.calendar.selectedDate()
        start = datetime.combine(selected.toPython(), time.min)
        events = self.event_service.events_between(start, start + timedelta(days=1))

        self.date_title.setText(selected.toString("yyyy年M月d日 dddd"))
        self.event_count.setText(f"{len(events)} 个日程")
        self.event_list.clear()

        if not events:
            item = QListWidgetItem("当天没有日程")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.event_list.addItem(item)
            return

        for event in events:
            item = QListWidgetItem(self._format_event(event))
            item.setData(Qt.ItemDataRole.UserRole, event.id)
            self.event_list.addItem(item)

    def _add_event(self) -> None:
        selected = self.calendar.selectedDate().toPython()
        now = datetime.now().replace(second=0, microsecond=0)
        default_start = datetime.combine(selected, time(hour=max(9, now.hour), minute=0))
        dialog = EventEditorDialog(self, default_start_at=default_start)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        title, start_at, reminder_minutes, notes = dialog.values()
        try:
            self.event_service.create_event(
                title=title,
                start_at=start_at,
                reminder_minutes=reminder_minutes,
                notes=notes,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "无法新增", str(exc))
            return
        self.calendar.setSelectedDate(QDate(start_at.year, start_at.month, start_at.day))
        self.refresh()

    def _edit_selected_event(self) -> None:
        event = self._selected_event()
        if event is None:
            QMessageBox.information(self, "请选择日程", "请先选择一个要编辑的日程。")
            return

        dialog = EventEditorDialog(self, event=event)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        title, start_at, reminder_minutes, notes = dialog.values()
        try:
            updated = self.event_service.update_event(
                event_id=event.id,
                title=title,
                start_at=start_at,
                reminder_minutes=reminder_minutes,
                notes=notes,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "无法保存", str(exc))
            return
        if updated is None:
            QMessageBox.warning(self, "无法保存", "该日程已经不存在。")
            return

        self.calendar.setSelectedDate(QDate(start_at.year, start_at.month, start_at.day))
        self.refresh()

    def _delete_selected_event(self) -> None:
        event = self._selected_event()
        if event is None:
            QMessageBox.information(self, "请选择日程", "请先选择一个要删除的日程。")
            return

        confirmed = QMessageBox.question(
            self,
            "删除日程",
            f"确定删除“{event.title}”吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirmed != QMessageBox.StandardButton.Yes:
            return

        self.event_service.delete_event(event.id)
        self.refresh()

    def _selected_event(self) -> CalendarEvent | None:
        item = self.event_list.currentItem()
        if item is None:
            return None
        event_id = item.data(Qt.ItemDataRole.UserRole)
        if event_id is None:
            return None
        return self.event_service.get_event(int(event_id))

    def _highlight_visible_month_events(self) -> None:
        self.calendar.setDateTextFormat(QDate(), QTextCharFormat())

        year = self.calendar.yearShown()
        month = self.calendar.monthShown()
        start_date = QDate(year, month, 1).toPython()
        next_month = QDate(year, month, 1).addMonths(1).toPython()
        start = datetime.combine(start_date, time.min)
        end = datetime.combine(next_month, time.min)

        event_dates = {event.start_at.date() for event in self.event_service.events_between(start, end)}
        today = QDate.currentDate()
        for event_date in event_dates:
            qdate = QDate(event_date.year, event_date.month, event_date.day)
            fmt = QTextCharFormat()
            fmt.setFontWeight(QFont.Weight.Bold)
            fmt.setForeground(QBrush(QColor("#b5165a")))
            fmt.setBackground(QBrush(QColor("#ffe3ee")))
            self.calendar.setDateTextFormat(qdate, fmt)

        today_fmt = QTextCharFormat(self.calendar.dateTextFormat(today))
        today_fmt.setFontWeight(QFont.Weight.Bold)
        today_fmt.setForeground(QBrush(QColor("#0f766e")))
        self.calendar.setDateTextFormat(today, today_fmt)

    def _format_event(self, event: CalendarEvent) -> str:
        lines = [
            f"#{event.id}  {event.start_at.strftime('%H:%M')}  {event.title}",
            f"提醒：提前 {event.reminder_minutes} 分钟",
        ]
        if event.notes:
            lines.append(event.notes)
        return "\n".join(lines)
