from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from app.calendar_dialog import CalendarDialog
from app.pet_window import PetWindow
from app.tray import TrayController
from calendar_core.event_service import EventService
from calendar_core.reminder_service import ReminderService
from voice.agent import VoiceAgent
from voice.qwen_realtime import QwenRealtimeVoiceClient


class AppController(QObject):
    def __init__(
        self,
        app: QApplication,
        root_dir: Path,
        event_service: EventService,
        reminder_service: ReminderService,
        voice_agent: VoiceAgent,
        qwen_voice_client: QwenRealtimeVoiceClient,
    ) -> None:
        super().__init__()
        self.app = app
        self.root_dir = root_dir
        self.event_service = event_service
        self.reminder_service = reminder_service
        self.voice_agent = voice_agent
        self.qwen_voice_client = qwen_voice_client

        self.pet_window = PetWindow(root_dir / "assets" / "pet.png")
        self.tray = TrayController(self.pet_window)
        self.calendar_dialog = CalendarDialog(event_service, self.pet_window)

        self.reminder_timer = QTimer(self)
        self.reminder_timer.setInterval(30_000)
        self.reminder_timer.timeout.connect(self._check_reminders)

        self.pet_window.calendar_requested.connect(self.show_calendar)
        self.pet_window.today_requested.connect(self.show_today)
        self.pet_window.upcoming_requested.connect(self.show_upcoming)
        self.pet_window.voice_start_requested.connect(self.start_voice)
        self.pet_window.voice_stop_requested.connect(self.stop_voice)
        self.tray.calendar_requested.connect(self.show_calendar)
        self.tray.today_requested.connect(self.show_today)
        self.tray.upcoming_requested.connect(self.show_upcoming)
        self.tray.voice_start_requested.connect(self.start_voice)
        self.tray.voice_stop_requested.connect(self.stop_voice)
        self.tray.quit_requested.connect(self.quit)
        self.qwen_voice_client.status_changed.connect(self._handle_voice_status)
        self.qwen_voice_client.transcript_delta.connect(self._handle_transcript_delta)
        self.qwen_voice_client.transcript_completed.connect(self._handle_transcript_completed)
        self.qwen_voice_client.assistant_delta.connect(self._handle_assistant_delta)
        self.qwen_voice_client.assistant_completed.connect(self._handle_assistant_completed)
        self.qwen_voice_client.wake_state_changed.connect(self._handle_wake_state_changed)
        self.qwen_voice_client.tool_call_requested.connect(self._handle_tool_call_requested)
        self.qwen_voice_client.error_occurred.connect(self._handle_voice_error)

    def start(self) -> None:
        self.pet_window.show()
        self.tray.show()
        self.reminder_timer.start()
        self.pet_window.show_message("我在这里。右键可以开始语音或查看日历。", 3500)
        self._check_reminders()

    def start_voice(self) -> None:
        self.pet_window.set_status("listening")
        self.pet_window.show_message("正在启动语音唤醒...", 4000)
        self.qwen_voice_client.start()

    def stop_voice(self) -> None:
        self.qwen_voice_client.stop()
        self.pet_window.set_status("idle")

    def show_calendar(self) -> None:
        self.calendar_dialog.refresh()
        self.calendar_dialog.show_for_today()

    def show_today(self) -> None:
        result = self.voice_agent.handle_text("查看 今天")
        self.pet_window.show_message(result.message, 7000)

    def show_upcoming(self) -> None:
        result = self.voice_agent.handle_text("查看 本周")
        self.pet_window.show_message(result.message, 9000)

    def _check_reminders(self) -> None:
        due_events = self.reminder_service.collect_due_reminders()
        for event in due_events:
            title = "日程提醒"
            text = f"{event.title}\n时间：{event.start_at.strftime('%Y-%m-%d %H:%M')}"
            self.pet_window.set_status("reminding")
            self.pet_window.show_message(text, 10_000)
            QMessageBox.information(self.pet_window, title, text)
            self.pet_window.set_status("idle")

    def _handle_voice_status(self, message: str) -> None:
        if "待命" in message:
            self.pet_window.set_status("idle")
        elif "聆听" in message or "说话" in message or "我在" in message:
            self.pet_window.set_status("listening")
        elif "识别" in message or "连接" in message:
            self.pet_window.set_status("thinking")
        elif "停止" in message or "断开" in message:
            self.pet_window.set_status("idle")
        self.pet_window.show_message(message, 4500)

    def _handle_wake_state_changed(self, awake: bool) -> None:
        self.pet_window.set_status("listening" if awake else "idle")

    def _handle_transcript_delta(self, text: str) -> None:
        self.pet_window.set_status("listening")
        self.pet_window.show_message(f"听到：{text}", 2500)

    def _handle_transcript_completed(self, transcript: str) -> None:
        self.pet_window.set_status("listening")
        self.pet_window.show_message(f"你说：{transcript}", 4500)

    def _handle_assistant_delta(self, text: str) -> None:
        self.pet_window.set_status("speaking")
        self.pet_window.show_message(text, 4500)

    def _handle_assistant_completed(self, _text: str) -> None:
        self.pet_window.set_status("listening")

    def _handle_tool_call_requested(self, name: str, call_id: str, arguments: str) -> None:
        if name != "execute_calendar_command":
            self.qwen_voice_client.submit_tool_result(call_id, f"未知工具：{name}")
            return

        try:
            payload = json.loads(arguments)
        except json.JSONDecodeError:
            payload = {"command": arguments}

        command = str(payload.get("command") or "").strip()
        command = self._strip_voice_triggers(command)
        if not command:
            self.qwen_voice_client.submit_tool_result(call_id, "没有收到可执行的日历命令。")
            return

        calendar_window_result = self._handle_calendar_window_command(command)
        if calendar_window_result is not None:
            self.qwen_voice_client.submit_tool_result(call_id, calendar_window_result)
            return

        result = self.voice_agent.handle_text(command)
        if result.action in {"create", "update", "delete"}:
            self.calendar_dialog.highlight_change(result.event_id, result.event_date, result.action)
            if self.calendar_dialog.isVisible():
                self.calendar_dialog.raise_()
        self.qwen_voice_client.submit_tool_result(call_id, result.message)

    def _handle_calendar_window_command(self, command: str) -> str | None:
        normalized = "".join(char for char in command if char.isalnum())
        open_phrases = (
            "打开日历",
            "显示日历",
            "查看日历",
            "看日历",
            "打开日程",
            "显示日程",
            "打开日程表",
            "显示日程表",
        )
        close_phrases = (
            "关闭日历",
            "关掉日历",
            "隐藏日历",
            "收起日历",
            "关闭日程",
            "隐藏日程",
            "关闭日程表",
            "隐藏日程表",
        )

        if any(phrase in normalized for phrase in open_phrases):
            self.show_calendar()
            return "已打开日历窗口。"

        if any(phrase in normalized for phrase in close_phrases):
            self.calendar_dialog.hide()
            return "已关闭日历窗口。"

        return None

    def _strip_voice_triggers(self, command: str) -> str:
        config = getattr(self.qwen_voice_client, "config", None)
        wake_phrase = getattr(config, "wake_phrase", "小红小红")
        sleep_phrase = getattr(config, "sleep_phrase", "回答完毕")
        return command.replace(wake_phrase, "").replace(sleep_phrase, "").strip()

    def _handle_voice_error(self, message: str) -> None:
        self.pet_window.set_status("idle")
        self.pet_window.show_message(f"语音错误：{message}", 9000)

    def quit(self) -> None:
        self.qwen_voice_client.stop()
        self.tray.hide()
        self.pet_window.close()
        self.app.quit()
