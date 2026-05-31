from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QObject, QThread, QTimer, Signal
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from app.alarm_player import AlarmPlayer
from app.calendar_dialog import CalendarDialog
from app.pet_window import PetWindow
from app.speaker_enroll_dialog import SpeakerEnrollDialog
from app.theme import DEFAULT_THEME_ID, get_theme
from app.tray import TrayController
from calendar_core.event_service import EventService
from calendar_core.reminder_service import ReminderService
from voice.agent import VoiceAgent
from voice.calendar_tool import CalendarToolResult, CalendarToolService
from voice.qwen_realtime import QwenRealtimeVoiceClient
from voice.speaker_verification import SpeakerVerificationService
from voice.weather_service import WeatherService


class WeatherQueryWorker(QObject):
    finished = Signal(str, str)

    def __init__(self, call_id: str, payload: dict, weather_service: WeatherService) -> None:
        super().__init__()
        self.call_id = call_id
        self.payload = payload
        self.weather_service = weather_service

    def run(self) -> None:
        try:
            result = self.weather_service.query(self.payload)
            message = result.message
        except Exception as exc:
            message = f"天气信息获取失败：{exc}"
        self.finished.emit(self.call_id, message)


class AppController(QObject):
    def __init__(
        self,
        app: QApplication,
        root_dir: Path,
        event_service: EventService,
        reminder_service: ReminderService,
        voice_agent: VoiceAgent,
        qwen_voice_client: QwenRealtimeVoiceClient,
        speaker_verification: SpeakerVerificationService,
        weather_service: WeatherService,
    ) -> None:
        super().__init__()
        self.app = app
        self.root_dir = root_dir
        self.event_service = event_service
        self.reminder_service = reminder_service
        self.voice_agent = voice_agent
        self.calendar_tool = CalendarToolService(event_service, voice_agent)
        self.qwen_voice_client = qwen_voice_client
        self.speaker_verification = speaker_verification
        self.weather_service = weather_service
        self.last_candidate_event_ids: list[int] = []
        self.last_user_transcript = ""
        self.assistant_message_visible = False
        self.weather_threads: list[QThread] = []
        self.weather_workers: list[WeatherQueryWorker] = []
        self.alarm_sound_path = root_dir / "assets" / "sounds" / "basic-alarm-ringtone.mp3"
        self.alarm_player = AlarmPlayer(self.alarm_sound_path)
        self.settings_path = root_dir / "data" / "settings.json"
        self.theme_id = self._load_settings().get("theme_id", DEFAULT_THEME_ID)
        self.theme = get_theme(self.theme_id)
        self.qwen_voice_client.set_voice(self.theme.voice)

        self.pet_window = PetWindow(root_dir, self.theme)
        self.tray = TrayController(self.pet_window, self.theme.id)
        self.calendar_dialog = CalendarDialog(event_service, self.pet_window)
        self.calendar_dialog.set_theme(self.theme)

        self.reminder_timer = QTimer(self)
        self.reminder_timer.setInterval(30_000)
        self.reminder_timer.timeout.connect(self._check_reminders)

        self.pet_window.calendar_requested.connect(self.show_calendar)
        self.pet_window.today_requested.connect(self.show_today)
        self.pet_window.upcoming_requested.connect(self.show_upcoming)
        self.pet_window.voice_start_requested.connect(self.start_voice)
        self.pet_window.voice_stop_requested.connect(self.stop_voice)
        self.pet_window.speaker_enroll_requested.connect(self.enroll_speaker)
        self.pet_window.speaker_mode_changed.connect(self.set_speaker_mode_enabled)
        self.pet_window.theme_changed.connect(self.set_theme)
        self.tray.calendar_requested.connect(self.show_calendar)
        self.tray.today_requested.connect(self.show_today)
        self.tray.upcoming_requested.connect(self.show_upcoming)
        self.tray.voice_start_requested.connect(self.start_voice)
        self.tray.voice_stop_requested.connect(self.stop_voice)
        self.tray.speaker_enroll_requested.connect(self.enroll_speaker)
        self.tray.speaker_mode_changed.connect(self.set_speaker_mode_enabled)
        self.tray.theme_changed.connect(self.set_theme)
        self.tray.quit_requested.connect(self.quit)
        self.qwen_voice_client.status_changed.connect(self._handle_voice_status)
        self.qwen_voice_client.transcript_delta.connect(self._handle_transcript_delta)
        self.qwen_voice_client.transcript_completed.connect(self._handle_transcript_completed)
        self.qwen_voice_client.assistant_delta.connect(self._handle_assistant_delta)
        self.qwen_voice_client.assistant_completed.connect(self._handle_assistant_completed)
        self.qwen_voice_client.assistant_audio_finished.connect(self._handle_assistant_audio_finished)
        self.qwen_voice_client.wake_state_changed.connect(self._handle_wake_state_changed)
        self.qwen_voice_client.tool_call_requested.connect(self._handle_tool_call_requested)
        self.qwen_voice_client.error_occurred.connect(self._handle_voice_error)
        self.qwen_voice_client.voice_stop_requested.connect(self.stop_voice)
        self._sync_speaker_mode_ui()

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

    def enroll_speaker(self) -> bool:
        was_streaming = self.qwen_voice_client.streaming
        if was_streaming:
            self.qwen_voice_client.stop()

        dialog = SpeakerEnrollDialog(self.speaker_verification, self.pet_window)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        if accepted:
            self._sync_speaker_mode_ui()
            self.qwen_voice_client.refresh_speaker_filter()
            self.pet_window.show_message("已切换为声纹模式，只识别已录入的声音。", 5000)
        else:
            self._sync_speaker_mode_ui()
        if was_streaming:
            self.start_voice()
        return accepted

    def set_speaker_mode_enabled(self, enabled: bool) -> None:
        try:
            self.speaker_verification.set_enabled(enabled)
        except ValueError as exc:
            self._sync_speaker_mode_ui()
            QMessageBox.information(self.pet_window, "声纹模式", str(exc))
            return

        self._sync_speaker_mode_ui()
        self.qwen_voice_client.refresh_speaker_filter()
        if enabled:
            self.pet_window.show_message("已切换为声纹模式，只识别已录入的声音。", 5000)
        else:
            self.pet_window.show_message("已切换为普通模式，不使用声纹限制。", 5000)

    def _sync_speaker_mode_ui(self) -> None:
        enabled = self.speaker_verification.is_enabled()
        self.pet_window.set_speaker_mode_enabled(enabled)
        self.tray.set_speaker_mode_enabled(enabled)

    def set_theme(self, theme_id: str) -> None:
        self.theme = get_theme(theme_id)
        self.theme_id = self.theme.id
        self.pet_window.set_theme(self.theme)
        self.tray.set_theme_id(self.theme.id)
        self.calendar_dialog.set_theme(self.theme)
        self.qwen_voice_client.set_voice(self.theme.voice)
        self._save_settings({"theme_id": self.theme.id})
        voice_text = f"，音色：{self.theme.voice}" if self.theme.voice else ""
        self.pet_window.show_message(f"已切换形象：{self.theme.label}{voice_text}", 2500)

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
        if due_events:
            self._play_alarm_sound()
        for event in due_events:
            title = "日程提醒"
            text = f"{event.title}\n时间：{event.start_at.strftime('%Y-%m-%d %H:%M')}"
            self.pet_window.set_status("reminding")
            self.pet_window.show_message(text, 10_000)
            QMessageBox.information(self.pet_window, title, text)
            self.pet_window.set_status("idle")

    def _play_alarm_sound(self) -> None:
        self.alarm_player.play()

    def _handle_voice_status(self, message: str) -> None:
        self.assistant_message_visible = False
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
        self.assistant_message_visible = False
        self.pet_window.set_status("listening")
        self.pet_window.show_message(f"听到：{text}", 2500)

    def _handle_transcript_completed(self, transcript: str) -> None:
        self.assistant_message_visible = False
        self.pet_window.set_status("listening")
        self.last_user_transcript = self._strip_voice_triggers(transcript)
        self.pet_window.show_message(f"你说：{transcript}", 4500)

    def _handle_assistant_delta(self, text: str) -> None:
        self.assistant_message_visible = True
        self.pet_window.set_status("speaking")
        self.pet_window.show_message(text, 0)

    def _handle_assistant_completed(self, text: str) -> None:
        self.pet_window.set_status("listening")

    def _handle_assistant_audio_finished(self) -> None:
        self.pet_window.set_status("listening")
        if self.assistant_message_visible:
            self.pet_window.hide_message(1200)
            self.assistant_message_visible = False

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
        if command:
            payload["command"] = command
        if self.last_user_transcript:
            payload["_spoken_text"] = self.last_user_transcript
        payload["context"] = self._calendar_context()

        if str(payload.get("action") or "").strip().lower() == "weather":
            self._run_weather_query(call_id, payload)
            return

        # 所有日历操作（包括打开/关闭窗口）统一交给 CalendarToolService
        result = self.calendar_tool.execute(payload)
        self._apply_calendar_tool_result(result)
        self.qwen_voice_client.submit_tool_result(call_id, result.message)

    def _run_weather_query(self, call_id: str, payload: dict) -> None:
        self.pet_window.set_status("thinking")
        self.pet_window.show_message("正在查询天气...", 0)

        thread = QThread(self)
        worker = WeatherQueryWorker(call_id, dict(payload), self.weather_service)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._handle_weather_query_finished)
        worker.finished.connect(
            lambda _call_id, _message, finished_worker=worker: self._remove_weather_worker(finished_worker)
        )
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(lambda finished_thread=thread: self._remove_weather_thread(finished_thread))
        self.weather_threads.append(thread)
        self.weather_workers.append(worker)
        thread.start()

    def _handle_weather_query_finished(self, call_id: str, message: str) -> None:
        self.qwen_voice_client.submit_tool_result(call_id, message)

    def _remove_weather_thread(self, thread: QThread) -> None:
        try:
            self.weather_threads.remove(thread)
        except ValueError:
            pass

    def _remove_weather_worker(self, worker: WeatherQueryWorker) -> None:
        try:
            self.weather_workers.remove(worker)
        except ValueError:
            pass

    def _apply_calendar_tool_result(self, result: CalendarToolResult) -> None:
        if result.candidate_event_ids:
            self.last_candidate_event_ids = result.candidate_event_ids
        elif result.action in {"query", "delete"}:
            self.last_candidate_event_ids = []

        if result.close_window:
            self.calendar_dialog.hide()
            return

        if result.open_window:
            if result.open_date is not None:
                self.calendar_dialog.show_date(result.open_date)
            else:
                self.show_calendar()
            return

        if result.close_detail:
            closed = self.calendar_dialog.close_event_detail()
            if not closed:
                result_message = "当前没有打开的日程详情。"
                self.pet_window.show_message(result_message, 3500)
            return

        if result.open_detail and result.event_id is not None:
            self.calendar_dialog.open_event_detail(result.event_id)
            return

        if result.action in {"update", "delete"}:
            self.calendar_dialog.refresh_event_detail(result.event_id)

        if result.open_date is not None:
            self.calendar_dialog.show_date(
                result.open_date,
                highlight_event_id=result.event_id if result.action != "delete" else None,
                candidate_event_ids=result.candidate_event_ids,
            )
            return

        if result.event_date is not None:
            self.calendar_dialog.highlight_change(
                result.event_id,
                result.event_date,
                result.action,
                result.candidate_event_ids,
            )
            if self.calendar_dialog.isVisible():
                self.calendar_dialog.raise_()

    def _calendar_context(self) -> dict:
        context: dict = {
            "candidate_event_ids": self.last_candidate_event_ids,
        }
        if self.calendar_dialog.isVisible():
            context["current_date"] = self.calendar_dialog.current_date().isoformat()
            context["current_event_ids"] = self.calendar_dialog.current_event_ids()
            selected_event = self.calendar_dialog.selected_event()
            if selected_event is not None:
                context["selected_event_id"] = selected_event.id
            context["detail_open"] = self.calendar_dialog.is_detail_open()
        return context

    def _strip_voice_triggers(self, command: str) -> str:
        config = getattr(self.qwen_voice_client, "config", None)
        wake_phrase = getattr(config, "wake_phrase", "小红小红")
        sleep_phrase = getattr(config, "sleep_phrase", "回答完毕")
        return command.replace(wake_phrase, "").replace(sleep_phrase, "").strip()

    def _handle_voice_error(self, message: str) -> None:
        self.pet_window.set_status("idle")
        self.pet_window.show_message(f"语音错误：{message}", 9000)

    def _load_settings(self) -> dict:
        try:
            return json.loads(self.settings_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def _save_settings(self, updates: dict) -> None:
        settings = self._load_settings()
        settings.update(updates)
        self.settings_path.parent.mkdir(parents=True, exist_ok=True)
        self.settings_path.write_text(
            json.dumps(settings, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def quit(self) -> None:
        self.qwen_voice_client.stop()
        self.tray.hide()
        self.pet_window.close()
        self.app.quit()
