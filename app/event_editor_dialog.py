from __future__ import annotations

from datetime import datetime, timedelta

from PySide6.QtCore import QDateTime
from PySide6.QtWidgets import (
    QDateTimeEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLineEdit,
    QMessageBox,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from calendar_core.models import CalendarEvent


class EventEditorDialog(QDialog):
    def __init__(
        self,
        parent: QWidget | None = None,
        event: CalendarEvent | None = None,
        default_start_at: datetime | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("编辑日程" if event else "新增日程")
        self.resize(420, 300)

        self.title_input = QLineEdit(self)
        self.title_input.setPlaceholderText("例如：团队晨会")

        self.start_input = QDateTimeEdit(self)
        self.start_input.setCalendarPopup(True)
        self.start_input.setDisplayFormat("yyyy-MM-dd HH:mm")
        self.start_input.dateTimeChanged.connect(self._keep_end_after_start)

        self.end_input = QDateTimeEdit(self)
        self.end_input.setCalendarPopup(True)
        self.end_input.setDisplayFormat("yyyy-MM-dd HH:mm")

        self.reminder_input = QSpinBox(self)
        self.reminder_input.setRange(0, 10080)
        self.reminder_input.setSuffix(" 分钟")

        self.notes_input = QTextEdit(self)
        self.notes_input.setPlaceholderText("备注，可选")

        form = QFormLayout()
        form.addRow("标题", self.title_input)
        form.addRow("开始时间", self.start_input)
        form.addRow("结束时间", self.end_input)
        form.addRow("提前提醒", self.reminder_input)
        form.addRow("备注", self.notes_input)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

        self._load_values(event, default_start_at)

    def values(self) -> tuple[str, datetime, datetime, int, str]:
        return (
            self.title_input.text().strip(),
            self.start_input.dateTime().toPython(),
            self.end_input.dateTime().toPython(),
            self.reminder_input.value(),
            self.notes_input.toPlainText().strip(),
        )

    def _load_values(
        self,
        event: CalendarEvent | None,
        default_start_at: datetime | None,
    ) -> None:
        if event:
            self.title_input.setText(event.title)
            self.start_input.setDateTime(QDateTime(event.start_at))
            self.end_input.setDateTime(QDateTime(event.end_at or event.start_at + timedelta(hours=1)))
            self.reminder_input.setValue(event.reminder_minutes)
            self.notes_input.setPlainText(event.notes)
            return

        start_at = default_start_at or datetime.now().replace(second=0, microsecond=0)
        self.start_input.setDateTime(QDateTime(start_at))
        self.end_input.setDateTime(QDateTime(start_at + timedelta(hours=1)))
        self.reminder_input.setValue(30)

    def _accept_if_valid(self) -> None:
        if not self.title_input.text().strip():
            QMessageBox.warning(self, "缺少标题", "请输入日程标题。")
            self.title_input.setFocus()
            return
        if self.end_input.dateTime().toPython() <= self.start_input.dateTime().toPython():
            QMessageBox.warning(self, "时间不正确", "结束时间需要晚于开始时间。")
            self.end_input.setFocus()
            return
        self.accept()

    def _keep_end_after_start(self, *_args) -> None:
        start_at = self.start_input.dateTime().toPython()
        if self.end_input.dateTime().toPython() <= start_at:
            self.end_input.setDateTime(QDateTime(start_at + timedelta(hours=1)))
