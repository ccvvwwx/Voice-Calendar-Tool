from __future__ import annotations

from datetime import datetime, time, timedelta

from PySide6.QtCore import QDate, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QTextCharFormat
from PySide6.QtWidgets import (
    QCalendarWidget,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.event_editor_dialog import EventEditorDialog
from app.theme import AppTheme, get_theme
from calendar_core.event_service import EventService
from calendar_core.models import CalendarEvent


class DayTimelineWidget(QWidget):
    event_selected = Signal(int)
    event_activated = Signal(int)

    HOUR_HEIGHT = 52
    TOP_PADDING = 18
    LEFT_GUTTER = 56
    RIGHT_PADDING = 12
    MIN_EVENT_HEIGHT = 42

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.events: list[CalendarEvent] = []
        self.selected_event_id: int | None = None
        self.highlighted_event_id: int | None = None
        self.candidate_event_ids: set[int] = set()
        self._event_rects: dict[int, QRectF] = {}
        self._theme = get_theme(None)
        self.setMinimumHeight(self.TOP_PADDING * 2 + self.HOUR_HEIGHT * 24)
        self.setMinimumWidth(300)
        self.setMouseTracking(True)

    def set_events(
        self,
        events: list[CalendarEvent],
        selected_event_id: int | None = None,
        highlighted_event_id: int | None = None,
        candidate_event_ids: list[int] | None = None,
    ) -> None:
        self.events = events
        if selected_event_id is not None and any(event.id == selected_event_id for event in events):
            self.selected_event_id = selected_event_id
        elif self.selected_event_id not in {event.id for event in events}:
            self.selected_event_id = None
        self.highlighted_event_id = highlighted_event_id
        self.candidate_event_ids = set(candidate_event_ids or [])
        self.update()

    def set_theme(self, theme: AppTheme) -> None:
        self._theme = theme
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._event_rects.clear()
        self._draw_grid(painter)
        if not self.events:
            painter.setPen(QColor(self._theme.muted))
            painter.drawText(
                QRectF(self.LEFT_GUTTER + 12, self._y_for_minute(8 * 60), self.width() - self.LEFT_GUTTER - 24, 32),
                Qt.AlignmentFlag.AlignCenter,
                "当天没有日程",
            )
            return
        self._draw_events(painter)

    def mousePressEvent(self, event) -> None:
        event_id = self._event_at(event.position())
        if event_id is None:
            self.selected_event_id = None
            self.update()
            return
        self.selected_event_id = event_id
        self.event_selected.emit(event_id)
        self.update()

    def mouseDoubleClickEvent(self, event) -> None:
        event_id = self._event_at(event.position())
        if event_id is not None:
            self.selected_event_id = event_id
            self.event_activated.emit(event_id)
            self.update()

    def _draw_grid(self, painter: QPainter) -> None:
        painter.fillRect(self.rect(), QColor(self._theme.background))
        timeline_left = self.LEFT_GUTTER
        timeline_right = self.width() - self.RIGHT_PADDING
        painter.setPen(QPen(QColor(self._theme.border), 1))
        painter.drawLine(
            QPointF(timeline_left, self.TOP_PADDING),
            QPointF(timeline_left, self._y_for_minute(1440)),
        )

        for hour in range(25):
            y = self._y_for_minute(hour * 60)
            color = QColor(self._theme.border if hour % 3 == 0 else self._theme.surface_alt)
            painter.setPen(QPen(color, 1))
            painter.drawLine(QPointF(timeline_left, y), QPointF(timeline_right, y))
            if hour < 24:
                painter.setPen(QColor(self._theme.muted))
                painter.drawText(8, int(y) + 4, 42, 18, Qt.AlignmentFlag.AlignRight, f"{hour:02d}:00")

    def _draw_events(self, painter: QPainter) -> None:
        layouts = self._event_layouts()
        content_left = self.LEFT_GUTTER + 12
        content_width = max(80.0, self.width() - content_left - self.RIGHT_PADDING)

        for event, start_minute, end_minute, column, column_count in layouts:
            gap = 6
            width = (content_width - gap * (column_count - 1)) / column_count
            x = content_left + column * (width + gap)
            y = self._y_for_minute(start_minute) + 3
            height = max(self.MIN_EVENT_HEIGHT, self._y_for_minute(end_minute) - self._y_for_minute(start_minute) - 6)
            rect = QRectF(x, y, width, height)
            self._event_rects[event.id] = rect

            is_highlighted = event.id == self.highlighted_event_id
            is_selected = event.id == self.selected_event_id
            is_candidate = event.id in self.candidate_event_ids
            fill = QColor(self._theme.event_highlight if is_highlighted else self._theme.event_fill)
            border = QColor(self._theme.border_strong if is_highlighted else self._theme.border)
            if is_candidate:
                fill = QColor(self._theme.surface_alt)
                border = QColor(self._theme.primary_hover)
            if is_selected:
                fill = QColor(self._theme.event_selected)
                border = QColor(self._theme.primary_dark)

            painter.setPen(QPen(border, 2 if is_highlighted or is_selected or is_candidate else 1))
            painter.setBrush(fill)
            painter.drawRoundedRect(rect, 7, 7)

            title_rect = rect.adjusted(8, 6, -8, -24)
            painter.setPen(QColor(self._theme.text))
            font = self.font()
            font.setBold(True)
            painter.setFont(font)
            painter.drawText(title_rect, Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap, event.title)

            font.setBold(False)
            font.setPointSize(max(8, font.pointSize() - 1))
            painter.setFont(font)
            painter.setPen(QColor(self._theme.muted))
            time_text = f"{event.start_at.strftime('%H:%M')} - {self._display_end_at(event).strftime('%H:%M')}"
            painter.drawText(rect.adjusted(8, height - 22, -8, -4), Qt.AlignmentFlag.AlignLeft, time_text)

    def _event_layouts(self) -> list[tuple[CalendarEvent, int, int, int, int]]:
        items: list[tuple[CalendarEvent, int, int]] = []
        for event in sorted(self.events, key=lambda value: (value.start_at, self._display_end_at(value))):
            start_minute = max(0, min(1440, event.start_at.hour * 60 + event.start_at.minute))
            end_at = self._display_end_at(event)
            end_minute = end_at.hour * 60 + end_at.minute
            if end_at.date() > event.start_at.date():
                end_minute = 1440
            end_minute = max(start_minute + 15, min(1440, end_minute))
            items.append((event, start_minute, end_minute))

        layouts: list[tuple[CalendarEvent, int, int, int, int]] = []
        index = 0
        while index < len(items):
            cluster = [items[index]]
            cluster_end = items[index][2]
            index += 1
            while index < len(items) and items[index][1] < cluster_end:
                cluster.append(items[index])
                cluster_end = max(cluster_end, items[index][2])
                index += 1

            active: list[tuple[int, int]] = []
            assigned: list[tuple[CalendarEvent, int, int, int]] = []
            max_columns = 1
            for event, start_minute, end_minute in cluster:
                active = [(column, end) for column, end in active if end > start_minute]
                used_columns = {column for column, _end in active}
                column = 0
                while column in used_columns:
                    column += 1
                active.append((column, end_minute))
                max_columns = max(max_columns, column + 1)
                assigned.append((event, start_minute, end_minute, column))

            layouts.extend(
                (event, start_minute, end_minute, column, max_columns)
                for event, start_minute, end_minute, column in assigned
            )
        return layouts

    def _display_end_at(self, event: CalendarEvent) -> datetime:
        return event.end_at or event.start_at + timedelta(hours=1)

    def _event_at(self, point: QPointF) -> int | None:
        for event_id, rect in sorted(self._event_rects.items(), key=lambda item: item[1].width()):
            if rect.contains(point):
                return event_id
        return None

    def _y_for_minute(self, minute: int) -> float:
        return self.TOP_PADDING + minute / 60 * self.HOUR_HEIGHT


class CalendarDialog(QDialog):
    def __init__(self, event_service: EventService, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.event_service = event_service
        self.selected_event_id: int | None = None
        self.highlighted_event_id: int | None = None
        self.highlighted_date: QDate | None = None
        self.candidate_event_ids: list[int] = []
        self.detail_event_id: int | None = None
        self._theme = get_theme(None)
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

        self.timeline = DayTimelineWidget(self)
        self.timeline.event_selected.connect(self._select_event)
        self.timeline.event_activated.connect(self.open_event_detail)

        self.timeline_scroll = QScrollArea(self)
        self.timeline_scroll.setWidget(self.timeline)
        self.timeline_scroll.setWidgetResizable(True)
        self.timeline_scroll.setFrameShape(QFrame.Shape.NoFrame)

        self.highlight_timer = QTimer(self)
        self.highlight_timer.setSingleShot(True)
        self.highlight_timer.timeout.connect(self._clear_recent_highlight)

        self.detail_panel = QFrame(self)
        self.detail_panel.setObjectName("detailPanel")
        self.detail_panel.hide()

        detail_header = QHBoxLayout()
        detail_header.setContentsMargins(0, 0, 0, 0)
        detail_title = QLabel("日程详情", self.detail_panel)
        detail_title.setObjectName("detailHeader")
        detail_close_button = QPushButton("×", self.detail_panel)
        detail_close_button.setObjectName("detailCloseButton")
        detail_close_button.setFixedSize(28, 28)
        detail_close_button.clicked.connect(self.close_event_detail)
        detail_header.addWidget(detail_title)
        detail_header.addStretch(1)
        detail_header.addWidget(detail_close_button)

        self.detail_title_label = QLabel(self.detail_panel)
        self.detail_title_label.setObjectName("detailTitle")
        self.detail_title_label.setWordWrap(True)

        self.detail_time_label = QLabel(self.detail_panel)
        self.detail_time_label.setObjectName("detailMeta")
        self.detail_reminder_label = QLabel(self.detail_panel)
        self.detail_reminder_label.setObjectName("detailMeta")

        self.detail_notes = QTextEdit(self.detail_panel)
        self.detail_notes.setObjectName("detailNotes")
        self.detail_notes.setReadOnly(True)
        self.detail_notes.setMaximumHeight(96)

        detail_edit_button = QPushButton("编辑", self.detail_panel)
        detail_delete_button = QPushButton("删除", self.detail_panel)
        detail_edit_button.clicked.connect(self._edit_selected_event)
        detail_delete_button.clicked.connect(self._delete_selected_event)

        detail_actions = QHBoxLayout()
        detail_actions.addWidget(detail_edit_button)
        detail_actions.addWidget(detail_delete_button)
        detail_actions.addStretch(1)

        detail_layout = QVBoxLayout(self.detail_panel)
        detail_layout.setContentsMargins(12, 10, 12, 12)
        detail_layout.setSpacing(8)
        detail_layout.addLayout(detail_header)
        detail_layout.addWidget(self.detail_title_label)
        detail_meta_layout = QGridLayout()
        detail_meta_layout.setContentsMargins(0, 0, 0, 0)
        detail_meta_layout.setHorizontalSpacing(10)
        detail_meta_layout.setVerticalSpacing(4)
        detail_meta_layout.addWidget(QLabel("时间", self.detail_panel), 0, 0)
        detail_meta_layout.addWidget(self.detail_time_label, 0, 1)
        detail_meta_layout.addWidget(QLabel("提醒", self.detail_panel), 1, 0)
        detail_meta_layout.addWidget(self.detail_reminder_label, 1, 1)
        detail_layout.addLayout(detail_meta_layout)
        detail_layout.addWidget(self.detail_notes)
        detail_layout.addLayout(detail_actions)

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
        right_layout.addWidget(self.timeline_scroll, 1)
        right_layout.addWidget(self.detail_panel)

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

        self._apply_theme()
        self.refresh()

    def set_theme(self, theme: AppTheme) -> None:
        self._theme = theme
        self.timeline.set_theme(theme)
        self._apply_theme()
        self.refresh()

    def _apply_theme(self) -> None:
        self.setStyleSheet(
            f"""
            QDialog {{
                background: {self._theme.background};
            }}
            QCalendarWidget QWidget {{
                alternate-background-color: {self._theme.surface};
            }}
            QCalendarWidget QToolButton {{
                color: {self._theme.text};
                font-weight: 700;
                padding: 6px;
            }}
            QCalendarWidget QAbstractItemView {{
                selection-background-color: {self._theme.primary};
                selection-color: white;
                font-size: 13px;
            }}
            QLabel#dateTitle {{
                color: {self._theme.text};
                font-size: 18px;
                font-weight: 700;
            }}
            QLabel#eventCount {{
                color: {self._theme.muted};
                font-size: 13px;
            }}
            QLabel#detailHeader {{
                color: {self._theme.muted};
                font-size: 12px;
                font-weight: 700;
            }}
            QLabel#detailTitle {{
                color: {self._theme.text};
                font-size: 17px;
                font-weight: 800;
            }}
            QLabel#detailMeta {{
                color: {self._theme.text};
                font-size: 13px;
                font-weight: 600;
            }}
            QFrame#detailPanel {{
                background: {self._theme.surface};
                border: 1px solid {self._theme.border};
                border-radius: 8px;
            }}
            QTextEdit#detailNotes {{
                background: rgba(255, 255, 255, 210);
                color: {self._theme.text};
                border: 1px solid {self._theme.border};
                border-radius: 6px;
                padding: 6px;
            }}
            QPushButton#detailCloseButton {{
                background: rgba(255, 255, 255, 190);
                color: {self._theme.primary_dark};
                border: 1px solid {self._theme.border_strong};
                border-radius: 6px;
                padding: 0;
                font-size: 17px;
                font-weight: 800;
            }}
            QScrollArea {{
                background: rgba(255, 255, 255, 180);
                border: 1px solid {self._theme.border};
                border-radius: 8px;
            }}
            QPushButton {{
                background: {self._theme.primary};
                color: white;
                border: none;
                border-radius: 6px;
                padding: 7px 14px;
                font-weight: 700;
            }}
            QPushButton:hover {{
                background: {self._theme.primary_hover};
            }}
            """
        )

    def show_for_today(self) -> None:
        self._select_today()
        self.show()
        self.raise_()
        self.activateWindow()

    def show_date(
        self,
        date_value,
        highlight_event_id: int | None = None,
        candidate_event_ids: list[int] | None = None,
    ) -> None:
        qdate = self._to_qdate(date_value)
        self.highlighted_event_id = highlight_event_id
        self.highlighted_date = qdate
        self.candidate_event_ids = candidate_event_ids or []
        if highlight_event_id is not None:
            self.selected_event_id = highlight_event_id
        elif self.candidate_event_ids:
            self.selected_event_id = self.candidate_event_ids[0]
        self.calendar.setSelectedDate(qdate)
        self.refresh()
        self.show()
        self.raise_()
        self.activateWindow()
        self._scroll_to_event_or_workday(self.selected_event_id)
        if highlight_event_id is not None or self.candidate_event_ids:
            self.highlight_timer.start(6500)

    def show_event(self, event_id: int, event_date=None) -> None:
        if event_date is None:
            event = self.event_service.get_event(event_id)
            if event is None:
                return
            event_date = event.start_at.date()
        self.show_date(event_date, highlight_event_id=event_id)

    def open_event_detail(self, event_id: int) -> bool:
        event = self.event_service.get_event(event_id)
        if event is None:
            return False

        self.selected_event_id = event.id
        self.detail_event_id = event.id
        self.show_date(event.start_at.date(), highlight_event_id=event.id)
        self._render_event_detail(event)
        self.detail_panel.show()
        return True

    def close_event_detail(self) -> bool:
        was_visible = self.detail_panel.isVisible()
        self.detail_event_id = None
        self.detail_panel.hide()
        return was_visible

    def refresh_event_detail(self, event_id: int | None = None) -> None:
        if not self.detail_panel.isVisible() or self.detail_event_id is None:
            return
        if event_id is not None and self.detail_event_id != event_id:
            return

        event = self.event_service.get_event(self.detail_event_id)
        if event is None:
            self.close_event_detail()
            return
        self._render_event_detail(event)

    def is_detail_open(self) -> bool:
        return self.detail_panel.isVisible()

    def current_date(self):
        return self.calendar.selectedDate().toPython()

    def current_event_ids(self) -> list[int]:
        return [event.id for event in self.timeline.events]

    def selected_event(self) -> CalendarEvent | None:
        return self._selected_event()

    def _render_event_detail(self, event: CalendarEvent) -> None:
        end_at = event.end_at or event.start_at + timedelta(hours=1)
        self.detail_title_label.setText(event.title)
        self.detail_time_label.setText(
            f"{event.start_at.strftime('%Y-%m-%d %H:%M')} - {end_at.strftime('%H:%M')}"
        )
        self.detail_reminder_label.setText(f"提前 {event.reminder_minutes} 分钟")
        self.detail_notes.setPlainText(event.notes or "无备注")

    def refresh(self) -> None:
        self._highlight_visible_month_events()
        self._refresh_selected_date_events()

    def highlight_change(
        self,
        event_id: int | None,
        event_date,
        action: str | None = None,
        candidate_event_ids: list[int] | None = None,
    ) -> None:
        if event_date is None:
            return

        self.highlighted_event_id = event_id if action != "delete" else None
        self.highlighted_date = QDate(event_date.year, event_date.month, event_date.day)
        self.candidate_event_ids = candidate_event_ids or []
        if action != "delete" and event_id is not None:
            self.selected_event_id = event_id
        elif self.candidate_event_ids:
            self.selected_event_id = self.candidate_event_ids[0]
        self.calendar.setSelectedDate(self.highlighted_date)
        self.refresh()
        self._scroll_to_event_or_workday(event_id or self.selected_event_id)
        self.highlight_timer.start(6500)

    def _select_today(self) -> None:
        self.calendar.setSelectedDate(QDate.currentDate())
        self.refresh()

    def _refresh_selected_date_events(self) -> None:
        selected = self.calendar.selectedDate()
        start = datetime.combine(selected.toPython(), time.min)
        events = self.event_service.events_between(start, start + timedelta(days=1))

        self.date_title.setText(selected.toString("yyyy年M月d日 dddd"))
        self.event_count.setText(f"{len(events)} 个日程")
        self.timeline.set_events(
            events,
            self.selected_event_id,
            self.highlighted_event_id,
            self.candidate_event_ids,
        )
        if events:
            self._scroll_to_event_or_workday(self.selected_event_id or self.highlighted_event_id)

    def _add_event(self) -> None:
        selected = self.calendar.selectedDate().toPython()
        now = datetime.now().replace(second=0, microsecond=0)
        default_start = datetime.combine(selected, time(hour=max(9, now.hour), minute=0))
        dialog = EventEditorDialog(self, default_start_at=default_start)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        title, start_at, end_at, reminder_minutes, notes = dialog.values()
        try:
            event = self.event_service.create_event(
                title=title,
                start_at=start_at,
                end_at=end_at,
                reminder_minutes=reminder_minutes,
                notes=notes,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "无法新增", str(exc))
            return
        self.highlight_change(event.id, event.start_at.date(), "create")

    def _edit_selected_event(self) -> None:
        event = self._selected_event()
        if event is None:
            QMessageBox.information(self, "请选择日程", "请先选择一个要编辑的日程。")
            return

        dialog = EventEditorDialog(self, event=event)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        title, start_at, end_at, reminder_minutes, notes = dialog.values()
        try:
            updated = self.event_service.update_event(
                event_id=event.id,
                title=title,
                start_at=start_at,
                end_at=end_at,
                reminder_minutes=reminder_minutes,
                notes=notes,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "无法保存", str(exc))
            return
        if updated is None:
            QMessageBox.warning(self, "无法保存", "该日程已经不存在。")
            return

        self.highlight_change(updated.id, updated.start_at.date(), "update")
        self.refresh_event_detail(updated.id)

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

        event_date = event.start_at.date()
        self.event_service.delete_event(event.id)
        if self.selected_event_id == event.id:
            self.selected_event_id = None
        self.refresh_event_detail(event.id)
        self.highlight_change(None, event_date, "delete")

    def _selected_event(self) -> CalendarEvent | None:
        if self.selected_event_id is None:
            return None
        return self.event_service.get_event(self.selected_event_id)

    def _select_event(self, event_id: int) -> None:
        self.selected_event_id = event_id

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
            fmt.setForeground(QBrush(QColor(self._theme.primary_dark)))
            fmt.setBackground(QBrush(QColor(self._theme.event_highlight)))
            self.calendar.setDateTextFormat(qdate, fmt)

        if self.highlighted_date is not None:
            highlight_fmt = QTextCharFormat(self.calendar.dateTextFormat(self.highlighted_date))
            highlight_fmt.setFontWeight(QFont.Weight.Bold)
            highlight_fmt.setForeground(QBrush(QColor("#ffffff")))
            highlight_fmt.setBackground(QBrush(QColor(self._theme.primary)))
            self.calendar.setDateTextFormat(self.highlighted_date, highlight_fmt)

        today_fmt = QTextCharFormat(self.calendar.dateTextFormat(today))
        today_fmt.setFontWeight(QFont.Weight.Bold)
        today_fmt.setForeground(QBrush(QColor(self._theme.today)))
        self.calendar.setDateTextFormat(today, today_fmt)

    def _format_event(self, event: CalendarEvent) -> str:
        lines = [
            f"#{event.id}  {event.start_at.strftime('%H:%M')}-{(event.end_at or event.start_at + timedelta(hours=1)).strftime('%H:%M')}  {event.title}",
            f"提醒：提前 {event.reminder_minutes} 分钟",
        ]
        if event.notes:
            lines.append(event.notes)
        return "\n".join(lines)

    def _scroll_to_event_or_workday(self, event_id: int | None) -> None:
        QTimer.singleShot(0, lambda: self._apply_timeline_scroll(event_id))

    def _apply_timeline_scroll(self, event_id: int | None) -> None:
        events_by_id = {event.id: event for event in self.timeline.events}
        event = events_by_id.get(event_id) if event_id is not None else None
        minute = event.start_at.hour * 60 + event.start_at.minute if event else 8 * 60
        target = int(self.timeline._y_for_minute(minute) - 80)
        bar = self.timeline_scroll.verticalScrollBar()
        bar.setValue(max(0, min(target, bar.maximum())))

    def _clear_recent_highlight(self) -> None:
        self.highlighted_event_id = None
        self.highlighted_date = None
        self.candidate_event_ids = []
        self.refresh()

    def _to_qdate(self, value) -> QDate:
        if isinstance(value, QDate):
            return value
        return QDate(value.year, value.month, value.day)
