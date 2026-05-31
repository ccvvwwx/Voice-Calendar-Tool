from __future__ import annotations

import base64
import json
import os
import struct
import sys
import time
from array import array
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QAudioSource, QMediaDevices
from PySide6.QtNetwork import QAbstractSocket, QNetworkRequest
from PySide6.QtWebSockets import QWebSocket

from voice.env import load_dotenv
from voice.speaker_audio_gate import SpeakerAudioGate, SpeakerAudioGateConfig
from voice.speaker_verification import SpeakerVerificationService


@dataclass(frozen=True)
class QwenRealtimeConfig:
    api_key: str
    model: str = "qwen3.5-omni-plus-realtime"
    voice: str = "Tina"
    wake_phrase: str = "小红小红"
    sleep_phrase: str = "回答完毕"
    silence_duration_ms: int = 900
    vad_threshold: float = 0.5
    turn_detection_type: str = "semantic_vad"
    speaker_filter_enabled: bool = True
    speaker_filter_threshold: float | None = None
    speaker_filter_window_ms: int = 1200


class QwenRealtimeVoiceClient(QObject):
    RESPONSE_STALE_SECONDS = 2.5
    RESPONSE_DRAIN_STALE_SECONDS = 4.0
    RESPONSE_MAX_SECONDS = 30.0

    status_changed = Signal(str)
    transcript_delta = Signal(str)
    transcript_completed = Signal(str)
    assistant_delta = Signal(str)
    assistant_completed = Signal(str)
    assistant_audio_finished = Signal()
    wake_state_changed = Signal(bool)
    tool_call_requested = Signal(str, str, str)
    voice_stop_requested = Signal()
    error_occurred = Signal(str)

    def __init__(
        self,
        root_dir: Path,
        speaker_verification: SpeakerVerificationService | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.root_dir = root_dir
        self.speaker_verification = speaker_verification
        self.websocket = QWebSocket()
        self.audio_source: QAudioSource | None = None
        self.audio_io = None
        self.audio_format: QAudioFormat | None = None
        self.output_audio_sink: QAudioSink | None = None
        self.output_audio_io = None
        self.output_audio_format: QAudioFormat | None = None
        self.output_audio_buffer = bytearray()
        self.output_audio_timer = QTimer(self)
        self.output_audio_timer.setInterval(20)
        self.output_audio_timer.timeout.connect(self._drain_output_audio_buffer)
        self.connected = False
        self.streaming = False
        self.awake = False
        self.current_transcript = ""
        self.current_assistant_text = ""
        self.handled_tool_call_ids: set[str] = set()
        self.response_audio_started = False
        self.response_done = False
        self.response_started_at = 0.0
        self.response_audio_last_at = 0.0
        self._response_create_pending = False
        self._any_response_active = False
        self._pending_response_instructions: str | None = None
        self.input_suppressed_until = 0.0
        self.response_recovery_timer = QTimer(self)
        self.response_recovery_timer.setInterval(500)
        self.response_recovery_timer.timeout.connect(self._recover_stale_response_state)
        self.response_recovery_timer.start()
        self.recent_input_pcm = bytearray()
        self.max_recent_input_bytes = 16000 * 2 * 4
        self.voice_stop_requested_by_speech = False
        self.last_wake_rejected_at = 0.0
        self.voice_override: str | None = None
        self.speaker_audio_gate = SpeakerAudioGate(speaker_verification)

        self.websocket.connected.connect(self._handle_connected)
        self.websocket.disconnected.connect(self._handle_disconnected)
        self.websocket.textMessageReceived.connect(self._handle_message)
        self.websocket.errorOccurred.connect(
            lambda error: self.error_occurred.emit(self.websocket.errorString() or str(error))
        )

    def start(self) -> None:
        if self.connected or self.streaming:
            self.status_changed.emit("语音会话已经在运行。")
            return

        config = self._load_config()
        if config is None:
            self.error_occurred.emit(
                "缺少 DASHSCOPE_API_KEY。请在项目 .env 或系统环境变量中配置。"
            )
            return

        url = QUrl(
            "wss://dashscope.aliyuncs.com/api-ws/v1/realtime"
            f"?model={config.model}"
        )
        request = QNetworkRequest(url)
        request.setRawHeader(b"Authorization", f"Bearer {config.api_key}".encode("utf-8"))
        request.setRawHeader(b"User-Agent", b"voice-calendar-pet/0.1")

        self.config = config
        self.voice_stop_requested_by_speech = False
        self.status_changed.emit("正在连接 Qwen Realtime...")
        self.websocket.open(request)

    def stop(self) -> None:
        self._pending_response_instructions = None
        self._stop_audio()
        self._stop_output_audio()
        self.speaker_audio_gate.reset()
        if self.websocket.state() != QAbstractSocket.SocketState.UnconnectedState:
            self.websocket.close()
        self.connected = False
        self.streaming = False
        self.awake = False
        self.voice_stop_requested_by_speech = False
        self.handled_tool_call_ids.clear()
        self.wake_state_changed.emit(False)
        self.status_changed.emit("语音会话已停止。")

    def refresh_speaker_filter(self) -> None:
        config = getattr(self, "config", None)
        if config is None:
            self.speaker_audio_gate.reset()
            return
        self.speaker_audio_gate.configure(self._speaker_audio_gate_config(config))

    def set_voice(self, voice: str | None) -> None:
        normalized_voice = str(voice or "").strip() or None
        self.voice_override = normalized_voice

        config = getattr(self, "config", None)
        if config is None or normalized_voice is None or config.voice == normalized_voice:
            return

        self.config = replace(config, voice=normalized_voice)
        if self.connected:
            self._send_session_update()

    def _load_config(self) -> QwenRealtimeConfig | None:
        load_dotenv(self.root_dir / "qwen-omni-realtime-web-demo" / ".env")
        load_dotenv(self.root_dir / ".env", override=True)

        api_key = os.environ.get("DASHSCOPE_API_KEY", "").strip()
        if not api_key:
            return None

        model = os.environ.get("QWEN_REALTIME_MODEL", "qwen3.5-omni-plus-realtime").strip()
        voice = self.voice_override or os.environ.get("QWEN_OMNI_VOICE", "Tina").strip()
        return QwenRealtimeConfig(
            api_key=api_key,
            model=model,
            voice=voice,
            wake_phrase=os.environ.get("QWEN_WAKE_PHRASE", "小红小红").strip(),
            sleep_phrase=os.environ.get("QWEN_SLEEP_PHRASE", "回答完毕").strip(),
            turn_detection_type=self._env_choice(
                "QWEN_TURN_DETECTION",
                "semantic_vad",
                {"server_vad", "semantic_vad"},
            ),
            speaker_filter_enabled=self._env_bool("QWEN_SPEAKER_FILTER", True),
            speaker_filter_threshold=self._env_float("QWEN_SPEAKER_FILTER_THRESHOLD"),
            speaker_filter_window_ms=self._env_int("QWEN_SPEAKER_FILTER_WINDOW_MS", 1200),
        )

    def _handle_connected(self) -> None:
        self.connected = True
        self.status_changed.emit("已连接 Qwen，正在初始化语音识别...")
        self._send_session_update()

    def _handle_disconnected(self) -> None:
        self._stop_audio()
        self._stop_output_audio()
        self.connected = False
        self.streaming = False
        self.status_changed.emit("Qwen 语音连接已断开。")

    def _send_session_update(self) -> None:
        session = {
            "modalities": ["text", "audio"],
            "input_audio_format": "pcm",
            "output_audio_format": "pcm",
            "voice": self.config.voice,
            "instructions": (
                "你是中文语音日历助手，通过语音管理日历。"
                f"{self._current_datetime_instruction()}"
                "用户说“小红小红”唤醒你，说“回答完毕”进入待命。"
                # ── 通用规则 ──
                "任何日历、提醒、天气、打开/关闭日历窗口的操作，都必须调用 execute_calendar_command 工具。"
                "优先使用结构化字段（action/date/start_at/end_at/title/query 等），无法结构化时才用 command 字段。"
                "拿到工具结果后用自然、简短、口语化的中文语音回复，不要复述技术细节。"
                # ── 创建 (create) ──
                "title 不超过 15 个中文字符；详细背景、人物、地点放 notes。"
                "start_at/end_at 格式 YYYY-MM-DD HH:MM，保留分钟精度；三点半、九点零五等要换算到分钟。"
                "只能安排未来时间，过去日期直接拒绝，不调用 create。"
                "用户给出标题、开始时间，并给出结束时间或持续时长时，直接调用 create 写入日历，不要二次确认。"
                "信息不全才追问；没有 end_at 但有持续时长时填写 duration_minutes，半小时填写 30。"
                "用户没有要求提醒时间时省略 reminder_minutes，系统默认提前 30 分钟响铃。"
                "多个日程一次性用 events 数组批量创建，每项含独立 title、start_at，以及 end_at 或 duration_minutes。"
                # ── 修改 (update) ──
                "“提醒时间调整为提前 X 分钟/小时/天”要理解为修改提醒时间，action=update；换算 reminder_minutes（2小时→120，1天→1440），不要新建日程。"
                "用 target 定位目标；用户说全部/所有/这些/统一调整时设 update_all_matches=true。"
                # ── 删除 (delete) ──
                "无编号时用 target 写入 date/time_hint/query 定位。"
                "删除某天、某周、某月或某个时间段的全部安排时，不要填 event_id；要填 range_start/range_end 或 date，并设 delete_all_matches=true。"
                "批量删除设 delete_all_matches=true；多个明确编号填 event_ids。"
                "“删除未来/接下来的安排”要填 range_start/range_end 并设 delete_all_matches=true。"
                "询问是否继续删除后用户答“是的/确认/继续”必须调工具删除剩余候选。"
                "用户说恢复、撤销、找回刚刚误删的日程时，用 action=restore。"
                # ── 查询 (query/select/detail) ──
                "“今天有什么日程”用 action=query；“看第二个”用 select；“查看详情”用 detail；“关闭详情”用 close_detail。"
                "数量类问题（未来有多少/有几个会议）设 count_only=true，必须查从当前时间起的所有未来日程。"
                "时间范围查询填 range_start/range_end（YYYY-MM-DD），range_end 为用户说的最后一天。"
                "“有什么会议”时 query 只填“会议”，不填完整问句。"
                "不要把“有什么/有哪些/安排/日程”等泛化口语填进 query。"
                # ── 窗口 & 天气 ──
                "“打开日历/显示日程”用 action=open；“关闭日历/隐藏日程”用 action=close。"
                "用户说“把日历翻到/跳到/切到某年某月”时用 action=open，并填写 year/month 或 year_month，不要当成查询或删除。"
                "天气查询用 action=weather，没指定地点时可省略 location。"
            ),
            "turn_detection": {
                "type": self.config.turn_detection_type,
                "threshold": self.config.vad_threshold,
                "prefix_padding_ms": 300,
                "silence_duration_ms": self.config.silence_duration_ms,
            },
            "tools": [
                {
                    "type": "function",
                    "name": "execute_calendar_command",
                    "description": "执行用户的日历管理和天气查询请求。优先传结构化字段，只有无法结构化时才传 command。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action": {
                                "type": "string",
                                "enum": [
                                    "create",
                                    "update",
                                    "delete",
                                    "query",
                                    "select",
                                    "detail",
                                    "close_detail",
                                    "weather",
                                    "restore",
                                    "open",
                                    "close",
                                ],
                                "description": "操作类型：query 列出日程，select 定位日程，detail 打开详情，close_detail 关闭详情，weather 查询天气，restore 恢复最近误删日程，open 打开日历或切换日历页面；调整提醒时间也使用 update。",
                            },
                            "event_id": {
                                "type": "integer",
                                "description": "用户明确说出的日程编号，例如“删除 3”中的 3。没有编号时不要编造。",
                            },
                            "event_ids": {
                                "type": "array",
                                "items": {"type": "integer"},
                                "description": "用户明确要求批量操作多个编号时填写，例如“删除 2、3、5”。",
                            },
                            "delete_all_matches": {
                                "type": "boolean",
                                "description": "仅删除使用。用户说删除多个、全部、所有、这些匹配日程时设为 true，一次删除所有匹配项。",
                            },
                            "update_all_matches": {
                                "type": "boolean",
                                "description": "仅修改使用。用户说把全部、所有、这些、某个时间段内的匹配日程统一调整提醒时间时设为 true。",
                            },
                            "events": {
                                "type": "array",
                                "description": "仅创建使用。用户一次要求添加多个日程时填写，每一项都是一个独立日程对象。",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "title": {
                                            "type": "string",
                                            "description": "简短日程标题，不超过 15 个中文字符。",
                                        },
                                        "notes": {
                                            "type": "string",
                                            "description": "这个日程的详细备注。",
                                        },
                                        "start_at": {
                                            "type": "string",
                                            "description": "开始时间，格式 YYYY-MM-DD HH:MM。",
                                        },
                                        "end_at": {
                                            "type": "string",
                                            "description": "结束时间，格式 YYYY-MM-DD HH:MM。",
                                        },
                                        "duration_minutes": {
                                            "type": "integer",
                                            "description": "用户只说持续时长时填写分钟数。",
                                        },
                                        "reminder_minutes": {
                                            "type": "integer",
                                            "description": "提前提醒分钟数。",
                                        },
                                    },
                                    "required": ["title", "start_at"],
                                },
                            },
                            "title": {
                                "type": "string",
                                "description": "简短日程标题，概括要做什么，不超过 15 个中文字符。详细内容放 notes。",
                            },
                            "notes": {
                                "type": "string",
                                "description": "日程详细备注，保留人物、地点、材料、上下文、用户额外嘱咐等信息。",
                            },
                            "start_at": {
                                "type": "string",
                                "description": "开始时间，格式 YYYY-MM-DD HH:MM，必须保留分钟精度。",
                            },
                            "end_at": {
                                "type": "string",
                                "description": "结束时间，格式 YYYY-MM-DD HH:MM，必须晚于 start_at。用户只说持续时长时可省略并改填 duration_minutes。",
                            },
                            "date": {
                                "type": "string",
                                "description": "查看、定位或打开的日期，格式 YYYY-MM-DD。",
                            },
                            "year": {
                                "type": "integer",
                                "description": "日历页面切换使用的年份，例如“把日历翻到2026年6月”填 2026。",
                            },
                            "month": {
                                "type": "integer",
                                "description": "日历页面切换使用的月份，1 到 12。",
                            },
                            "year_month": {
                                "type": "string",
                                "description": "日历页面切换使用的年月，格式 YYYY-MM 或 YYYY年M月。",
                            },
                            "range_start": {
                                "type": "string",
                                "description": "范围查询开始时间，格式 YYYY-MM-DD 或 YYYY-MM-DD HH:MM。例如“未来一个月”填写当前时间；“下周有哪些日程”填写下周一。",
                            },
                            "range_end": {
                                "type": "string",
                                "description": "范围查询结束时间，格式 YYYY-MM-DD 或 YYYY-MM-DD HH:MM。用户说“未来 10 天/一个月/一年”时计算结束时间；用户说“截至 6 月 8 号”时填写 6 月 8 号。",
                            },
                            "date_range_label": {
                                "type": "string",
                                "description": "范围查询的中文标签，例如“下周”“6月1日到6月7日”。",
                            },
                            "count_only": {
                                "type": "boolean",
                                "description": "仅查询数量时设为 true，例如“未来有多少安排”“接下来有几个会议”。",
                            },
                            "query": {
                                "type": "string",
                                "description": "用于查找日程的描述关键词，可来自标题、备注、人物或地点，例如“团队晨会”“和小王”。",
                            },
                            "location": {
                                "type": "string",
                                "description": "天气查询地点，例如“上海”。用户没说地点时可省略，工具会优先使用 Windows 本机定位，失败后回退 WEATHER_LOCATION。",
                            },
                            "day": {
                                "type": "string",
                                "enum": ["today", "tomorrow"],
                                "description": "天气查询日期：today 今天，tomorrow 明天。也可以直接用 date。",
                            },
                            "time_hint": {
                                "type": "string",
                                "description": "用户描述的具体时间提示，格式 HH:MM，例如 09:05、15:30。",
                            },
                            "ordinal": {
                                "type": "integer",
                                "description": "用户说第几个日程时填写，从 1 开始，例如“第二个”填 2。",
                            },
                            "reminder_minutes": {
                                "type": "integer",
                                "description": "提前提醒分钟数。用户说提前 2 小时填 120，提前 1 天填 1440；用户没有要求时可省略。",
                            },
                            "reminder_value": {
                                "type": "number",
                                "description": "提醒提前量原始数值。优先直接填写 reminder_minutes；只有不确定换算时才和 reminder_unit 一起填写。",
                            },
                            "reminder_unit": {
                                "type": "string",
                                "enum": ["minute", "hour", "day", "分钟", "小时", "天"],
                                "description": "提醒提前量单位。优先直接填写 reminder_minutes；只有不确定换算时才使用。",
                            },
                            "target": {
                                "type": "object",
                                "description": "修改、删除、查询时用于定位目标日程的条件。没有 event_id 时必须尽量填写。",
                                "properties": {
                                    "event_id": {"type": "integer"},
                                    "event_ids": {
                                        "type": "array",
                                        "items": {"type": "integer"},
                                    },
                                    "delete_all_matches": {"type": "boolean"},
                                    "update_all_matches": {"type": "boolean"},
                                    "date": {
                                        "type": "string",
                                        "description": "目标日期，格式 YYYY-MM-DD。",
                                    },
                                    "year": {
                                        "type": "integer",
                                        "description": "目标日历页面年份。",
                                    },
                                    "month": {
                                        "type": "integer",
                                        "description": "目标日历页面月份，1 到 12。",
                                    },
                                    "year_month": {
                                        "type": "string",
                                        "description": "目标日历页面年月，格式 YYYY-MM 或 YYYY年M月。",
                                    },
                                    "range_start": {
                                        "type": "string",
                                        "description": "目标范围开始日期，格式 YYYY-MM-DD。",
                                    },
                                    "range_end": {
                                        "type": "string",
                                        "description": "目标范围结束日期，格式 YYYY-MM-DD。",
                                    },
                                    "time_hint": {
                                        "type": "string",
                                        "description": "目标时间提示，格式 HH:MM。",
                                    },
                                    "ordinal": {
                                        "type": "integer",
                                        "description": "候选列表中的第几个，从 1 开始。",
                                    },
                                    "query": {
                                        "type": "string",
                                        "description": "目标日程描述关键词，用于匹配标题或备注。",
                                    },
                                    "recent": {
                                        "type": "string",
                                        "description": "用户说“刚刚添加的”“最近的”时填 latest。",
                                    },
                                },
                            },
                            "command": {
                                "type": "string",
                                "description": "兼容旧命令的 fallback，例如：添加 明天 9:00 到 10:00 团队晨会。只有无法结构化时才使用。",
                            },
                        },
                        "required": ["action"],
                    },
                }
            ],
            "tool_choice": "auto",
        }
        self._send_event(
            {
                "event_id": f"event_session_update_{int(time.time() * 1000)}",
                "type": "session.update",
                "session": session,
            }
        )

    def _current_datetime_instruction(self) -> str:
        try:
            tz = ZoneInfo("Asia/Shanghai")
        except ZoneInfoNotFoundError:
            tz = timezone(timedelta(hours=8))

        now = datetime.now(tz)
        today = now.date()
        tomorrow = today + timedelta(days=1)
        day_after = today + timedelta(days=2)
        # Next Monday (used for "下周" calculations)
        this_monday = today - timedelta(days=today.weekday())
        next_monday = this_monday + timedelta(days=7)
        weekdays = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
        return (
            f"当前真实日期：{today.year}年{today.month}月{today.day}日 {weekdays[today.weekday()]}。"
            f"明天是 {tomorrow.month}月{tomorrow.day}日，后天是 {day_after.month}月{day_after.day}日。"
            f"下周一是 {next_monday.month}月{next_monday.day}日。"
            f"当前时间 {now.hour:02d}:{now.minute:02d}，时区 Asia/Shanghai（UTC+08:00）。"
            "所有日期计算必须以上述日期为准，不得自行推算。"
        )

    def _start_audio(self) -> None:
        if self.streaming:
            return

        device = QMediaDevices.defaultAudioInput()
        if device.isNull():
            self.error_occurred.emit("没有找到可用麦克风。")
            return

        audio_format = QAudioFormat()
        audio_format.setSampleRate(16000)
        audio_format.setChannelCount(1)
        audio_format.setSampleFormat(QAudioFormat.SampleFormat.Int16)

        if not device.isFormatSupported(audio_format):
            audio_format = device.preferredFormat()
            self.status_changed.emit("麦克风不支持原生 16k PCM，将自动转换音频格式。")

        self.audio_source = QAudioSource(device, audio_format, self)
        self.audio_format = audio_format
        self.audio_source.setBufferSize(3200)
        self.audio_io = self.audio_source.start()
        if self.audio_io is None:
            self.error_occurred.emit("麦克风启动失败。")
            return

        self.audio_io.readyRead.connect(self._send_audio_chunk)
        self.streaming = True
        self.status_changed.emit(f"待命中。请说“{self.config.wake_phrase}”唤醒我。")

    def _stop_audio(self) -> None:
        if self.audio_io is not None:
            try:
                self.audio_io.readyRead.disconnect(self._send_audio_chunk)
            except RuntimeError:
                pass
            self.audio_io = None
        if self.audio_source is not None:
            self.audio_source.stop()
            self.audio_source.deleteLater()
            self.audio_source = None
        self.audio_format = None
        self.speaker_audio_gate.reset()

    def _send_audio_chunk(self) -> None:
        if not self.connected or self.audio_io is None or self.audio_format is None:
            return

        chunk = bytes(self.audio_io.readAll())
        if not chunk:
            return
        pcm = self._to_qwen_pcm(chunk, self.audio_format)
        if self._should_suppress_input_audio():
            self.speaker_audio_gate.reset()
            return

        self._cache_recent_input_audio(pcm)

        for gated_pcm in self.speaker_audio_gate.process(pcm, awake=self.awake):
            self._send_input_audio(gated_pcm)

    def _send_input_audio(self, pcm: bytes) -> None:
        self._send_event(
            {
                "event_id": f"event_audio_{int(time.time() * 1000)}",
                "type": "input_audio_buffer.append",
                "audio": base64.b64encode(pcm).decode("ascii"),
            }
        )

    def _handle_message(self, raw: str) -> None:
        try:
            event = json.loads(raw)
        except json.JSONDecodeError:
            return

        event_type = event.get("type", "")
        if self._should_ignore_input_event(event_type):
            return

        if event_type == "session.updated":
            self.handled_tool_call_ids.clear()
            self.refresh_speaker_filter()
            self._start_output_audio()
            self._start_audio()
        elif event_type == "input_audio_buffer.speech_started":
            self.current_transcript = ""
            self.current_assistant_text = ""
            self._reset_response_state(clear_suppression=False)
            if self.awake:
                self.status_changed.emit("检测到你在说话...")
        elif event_type == "input_audio_buffer.speech_stopped":
            if self.awake:
                self.status_changed.emit("正在识别语音...")
        elif event_type == "conversation.item.input_audio_transcription.delta":
            text = (event.get("text") or "") + (event.get("stash") or "")
            if text:
                if self._contains_voice_stop_phrase(text):
                    self._request_voice_stop()
                    return
                self.current_transcript = text
                state_changed = self._update_wake_state_from_text(text)
                if self.awake and not state_changed:
                    self.transcript_delta.emit(text)
        elif event_type == "conversation.item.input_audio_transcription.completed":
            transcript = event.get("transcript") or self.current_transcript
            transcript = transcript.strip()
            if transcript:
                if self._contains_voice_stop_phrase(transcript):
                    self._request_voice_stop()
                    return
                state_changed = self._update_wake_state_from_text(transcript)
                if self.awake and not self._contains_sleep_phrase(transcript):
                    self.transcript_completed.emit(transcript)
                elif not state_changed and not self._recent_wake_rejected():
                    self.status_changed.emit(f"待命中。请说“{self.config.wake_phrase}”唤醒我。")
        elif event_type == "response.text.delta":
            delta = event.get("delta") or ""
            if delta and self.awake:
                self._any_response_active = True
                self.current_assistant_text += delta
                self.assistant_delta.emit(self.current_assistant_text)
        elif event_type == "response.audio_transcript.delta":
            delta = event.get("delta") or ""
            if delta and self.awake:
                self._any_response_active = True
                self.current_assistant_text += delta
                self.assistant_delta.emit(self.current_assistant_text)
        elif event_type == "response.audio.delta":
            audio = event.get("delta") or event.get("audio") or ""
            if audio and self.awake:
                self._any_response_active = True
                self._mark_response_audio_active()
                self._play_output_audio(base64.b64decode(audio))
        elif event_type == "response.function_call_arguments.done":
            if self.awake:
                self._any_response_active = True
                self._handle_function_call(event)
        elif event_type == "response.output_item.done":
            if self.awake:
                self._any_response_active = True
                self._handle_output_item(event)
        elif event_type == "response.done":
            self.response_done = True
            self._response_create_pending = False
            self._any_response_active = False
            if self.awake and self.current_assistant_text:
                self.assistant_completed.emit(self.current_assistant_text)
            self._maybe_emit_assistant_audio_finished()
            self._flush_pending_response_create()
        elif event_type in {"error", "response.failed"}:
            self._response_create_pending = False
            self._any_response_active = False
            self.error_occurred.emit(event.get("message") or json.dumps(event, ensure_ascii=False))

    def submit_tool_result(self, call_id: str, output: str) -> None:
        # Submit the function call output. Do NOT cancel the active response here:
        # the model is waiting for this tool result as part of its current response.
        self._send_event(
            {
                "type": "conversation.item.create",
                "item": {
                    "type": "function_call_output",
                    "call_id": call_id,
                    "output": output,
                },
            }
        )
        self._queue_response_create(
            (
                "请根据日历工具返回结果，用自然、简短的中文语音回复用户。"
                "不要重复技术细节，不要说你调用了工具。"
            )
        )

    def speak_text(self, text: str) -> None:
        clean_text = str(text or "").strip()
        if not clean_text:
            return
        # Cancel any active response before speaking to avoid
        # "Conversation already has an active response" error.
        self._cancel_active_response()
        self._queue_response_create(
            (
                "请用自然、简短的中文直接回复用户下面这句话，不要添加额外解释："
                f"{clean_text}"
            )
        )

    def _queue_response_create(self, instructions: str) -> None:
        self._pending_response_instructions = instructions
        QTimer.singleShot(80, self._flush_pending_response_create)

    def _flush_pending_response_create(self) -> None:
        if not self._pending_response_instructions:
            return
        if self._response_create_pending or self._any_response_active:
            return
        instructions = self._pending_response_instructions
        self._pending_response_instructions = None
        self._send_response_create(instructions)

    def _send_response_create(self, instructions: str) -> None:
        """Send a response.create event, tracking the active response to avoid conflicts."""
        if self._response_create_pending or self._any_response_active:
            self._pending_response_instructions = instructions
            return

        event_id = f"event_response_create_{int(time.time() * 1000)}"
        self._response_create_pending = True
        self._send_event(
            {
                "event_id": event_id,
                "type": "response.create",
                "response": {
                    "modalities": ["text", "audio"],
                    "instructions": instructions,
                },
            }
        )

    def _cancel_active_response(self) -> None:
        """Cancel the currently active response if one is in flight."""
        self._pending_response_instructions = None
        if self._response_create_pending or self._any_response_active:
            self._send_event(
                {
                    "type": "response.cancel",
                }
            )
        self._response_create_pending = False
        self._any_response_active = False

    def _send_event(self, event: dict) -> None:
        if self.websocket.state() == QAbstractSocket.SocketState.ConnectedState:
            self.websocket.sendTextMessage(json.dumps(event, ensure_ascii=False))

    def _update_wake_state_from_text(self, text: str) -> bool:
        normalized = self._normalize_trigger_text(text)
        if self._contains_sleep_phrase(normalized):
            if self.awake:
                self.awake = False
                self.current_assistant_text = ""
                self.speaker_audio_gate.reset()
                self._stop_output_audio()
                self._start_output_audio()
                self.wake_state_changed.emit(False)
                self.status_changed.emit(f"已进入待命。请说“{self.config.wake_phrase}”再次唤醒。")
                return True
            return False

        if self._contains_wake_phrase(normalized):
            if not self.awake:
                verification = self._verify_wake_speaker()
                if not verification.ok:
                    self.last_wake_rejected_at = time.monotonic()
                    self.status_changed.emit(
                        f"{verification.message}（分数 {verification.score:.2f}，阈值 {verification.threshold:.2f}）"
                    )
                    self.wake_state_changed.emit(False)
                    return True
                self.awake = True
                self.current_assistant_text = ""
                self.speaker_audio_gate.reset()
                self.wake_state_changed.emit(True)
                self.status_changed.emit(f"{verification.message}我在，请说。")
                return True
        return False

    def _verify_wake_speaker(self):
        if self.speaker_verification is None:
            from voice.speaker_verification import SpeakerVerificationResult

            return SpeakerVerificationResult(True, 1.0, 0.0, "未启用声纹验证。")
        config = getattr(self, "config", None)
        threshold = getattr(config, "speaker_filter_threshold", None)
        return self.speaker_verification.verify_wake_audio(
            bytes(self.recent_input_pcm),
            threshold=threshold,
        )

    def _contains_wake_phrase(self, text: str) -> bool:
        return self._normalize_trigger_text(self.config.wake_phrase) in text

    def _contains_sleep_phrase(self, text: str) -> bool:
        return self._normalize_trigger_text(self.config.sleep_phrase) in text

    def _contains_voice_stop_phrase(self, text: str) -> bool:
        normalized = self._normalize_trigger_text(text)
        exact_phrases = {
            "结束会话",
            "关闭会话",
            "停止会话",
            "退出会话",
            "结束对话",
            "关闭对话",
            "停止对话",
            "退出对话",
        }
        if normalized in exact_phrases:
            return True

        contains_phrases = (
            "关闭语音",
            "停止语音",
            "退出语音",
            "结束语音",
            "关闭助手",
            "停止助手",
            "退出助手",
            "结束助手",
            "关闭语音助手",
            "停止语音助手",
            "不要听了",
            "别听了",
            "关闭麦克风",
            "停止监听",
            "结束监听",
        )
        return any(self._normalize_trigger_text(phrase) in normalized for phrase in contains_phrases)

    def _request_voice_stop(self) -> None:
        if self.voice_stop_requested_by_speech:
            return
        self.voice_stop_requested_by_speech = True
        self.status_changed.emit("正在关闭语音会话...")
        self.voice_stop_requested.emit()

    def _recent_wake_rejected(self) -> bool:
        return time.monotonic() - self.last_wake_rejected_at < 3.0

    def _normalize_trigger_text(self, text: str) -> str:
        return "".join(char for char in text if char.isalnum())

    def _env_bool(self, name: str, default: bool) -> bool:
        value = os.environ.get(name)
        if value is None:
            return default
        return value.strip().lower() not in {"0", "false", "no", "off", "关闭"}

    def _env_float(self, name: str) -> float | None:
        value = os.environ.get(name, "").strip()
        if not value:
            return None
        try:
            return float(value)
        except ValueError:
            return None

    def _env_int(self, name: str, default: int) -> int:
        value = os.environ.get(name, "").strip()
        if not value:
            return default
        try:
            return int(value)
        except ValueError:
            return default

    def _env_choice(self, name: str, default: str, choices: set[str]) -> str:
        value = os.environ.get(name, "").strip().lower()
        return value if value in choices else default

    def _speaker_audio_gate_config(self, config: QwenRealtimeConfig) -> SpeakerAudioGateConfig:
        return SpeakerAudioGateConfig(
            enabled=config.speaker_filter_enabled,
            threshold=config.speaker_filter_threshold,
            window_ms=config.speaker_filter_window_ms,
        )

    def _cache_recent_input_audio(self, pcm: bytes) -> None:
        self.recent_input_pcm.extend(pcm)
        if len(self.recent_input_pcm) > self.max_recent_input_bytes:
            del self.recent_input_pcm[: len(self.recent_input_pcm) - self.max_recent_input_bytes]

    def _handle_function_call(self, event: dict) -> None:
        name = str(event.get("name") or "")
        call_id = str(event.get("call_id") or event.get("item_id") or "")
        arguments = event.get("arguments") or "{}"
        if name:
            self._emit_tool_call(name, call_id, str(arguments))

    def _handle_output_item(self, event: dict) -> None:
        item = event.get("item") or {}
        if item.get("type") not in {"function_call", "tool_call"}:
            return
        name = str(item.get("name") or "")
        call_id = str(item.get("call_id") or item.get("id") or "")
        arguments = item.get("arguments") or "{}"
        if name:
            self._emit_tool_call(name, call_id, str(arguments))

    def _emit_tool_call(self, name: str, call_id: str, arguments: str) -> None:
        dedupe_key = call_id or f"{name}:{arguments}"
        if dedupe_key in self.handled_tool_call_ids:
            return
        self.handled_tool_call_ids.add(dedupe_key)
        self.tool_call_requested.emit(name, call_id, arguments)

    def _start_output_audio(self) -> None:
        if self.output_audio_sink is not None:
            return

        device = QMediaDevices.defaultAudioOutput()
        if device.isNull():
            self.error_occurred.emit("没有找到可用音频输出设备。")
            return

        preferred = device.preferredFormat()
        audio_format = QAudioFormat()
        audio_format.setSampleRate(preferred.sampleRate() or 48000)
        audio_format.setChannelCount(preferred.channelCount() or 2)
        audio_format.setSampleFormat(QAudioFormat.SampleFormat.Int16)

        if not device.isFormatSupported(audio_format):
            audio_format.setChannelCount(1)
        if not device.isFormatSupported(audio_format):
            audio_format.setSampleRate(48000)
            audio_format.setChannelCount(2)
        if not device.isFormatSupported(audio_format):
            audio_format = preferred

        self.status_changed.emit(
            f"音频输出格式：{audio_format.sampleRate()}Hz/{audio_format.channelCount()}声道/{audio_format.sampleFormat().name}。"
        )

        self.output_audio_sink = QAudioSink(device, audio_format, self)
        self.output_audio_sink.setBufferSize(self._bytes_per_second(audio_format))
        self.output_audio_format = audio_format
        self.output_audio_io = self.output_audio_sink.start()

    def _stop_output_audio(self) -> None:
        if self.output_audio_sink is not None:
            self.output_audio_sink.stop()
            self.output_audio_sink.deleteLater()
            self.output_audio_sink = None
        self.output_audio_io = None
        self.output_audio_format = None
        self.output_audio_buffer.clear()
        self.output_audio_timer.stop()
        self._reset_response_state(clear_suppression=True)
        self.input_suppressed_until = 0.0

    def _play_output_audio(self, audio: bytes) -> None:
        self._mark_response_audio_active()
        if self.output_audio_io is None:
            self._start_output_audio()
        if self.output_audio_io is not None:
            self.output_audio_buffer.extend(self._to_output_device_audio(audio))
            self.input_suppressed_until = time.monotonic() + 0.8
            if not self.output_audio_timer.isActive():
                self.output_audio_timer.start()

    def _drain_output_audio_buffer(self) -> None:
        if (
            self.output_audio_io is None
            or self.output_audio_sink is None
            or not self.output_audio_buffer
        ):
            if not self.output_audio_buffer and not self._waiting_for_output_device_to_drain():
                self.output_audio_timer.stop()
            self._maybe_emit_assistant_audio_finished()
            return

        bytes_free = self.output_audio_sink.bytesFree()
        if bytes_free <= 0:
            return

        chunk_size = min(bytes_free, len(self.output_audio_buffer))
        written = self.output_audio_io.write(bytes(self.output_audio_buffer[:chunk_size]))
        if written > 0:
            del self.output_audio_buffer[:written]

        if not self.output_audio_buffer:
            self._maybe_emit_assistant_audio_finished()
            if not self._waiting_for_output_device_to_drain():
                self.output_audio_timer.stop()

    def _maybe_emit_assistant_audio_finished(self) -> None:
        if not self.response_done:
            return
        if self.response_audio_started and (
            self.output_audio_buffer or self._waiting_for_output_device_to_drain()
        ):
            if not self.output_audio_timer.isActive():
                self.output_audio_timer.start()
            return

        self._finish_response_audio()

    def _recover_stale_response_state(self) -> None:
        if not self.response_audio_started:
            return

        now = time.monotonic()
        last_audio_at = self.response_audio_last_at or self.response_started_at
        stale_for = now - last_audio_at if last_audio_at else 0.0
        total_for = now - self.response_started_at if self.response_started_at else 0.0
        output_idle = not self.output_audio_buffer and not self._waiting_for_output_device_to_drain()

        if (
            not self.output_audio_buffer
            and stale_for > self.RESPONSE_DRAIN_STALE_SECONDS
        ):
            self._finish_response_audio()
            return

        if output_idle and stale_for > self.RESPONSE_STALE_SECONDS:
            self._finish_response_audio()
            return

        if total_for > self.RESPONSE_MAX_SECONDS:
            self._finish_response_audio()

    def _mark_response_audio_active(self) -> None:
        now = time.monotonic()
        if not self.response_audio_started:
            self.response_started_at = now
        self.response_audio_started = True
        self.response_audio_last_at = now

    def _finish_response_audio(self) -> None:
        self._reset_response_state(clear_suppression=False)
        self.input_suppressed_until = time.monotonic() + 0.8
        self.assistant_audio_finished.emit()

    def _reset_response_state(self, clear_suppression: bool) -> None:
        self.response_done = False
        self.response_audio_started = False
        self.response_started_at = 0.0
        self.response_audio_last_at = 0.0
        self._response_create_pending = False
        self._any_response_active = False
        if clear_suppression:
            self.input_suppressed_until = 0.0

    def _should_suppress_input_audio(self) -> bool:
        if time.monotonic() < self.input_suppressed_until:
            return True
        return self.response_audio_started and (
            not self.response_done
            or bool(self.output_audio_buffer)
            or self._waiting_for_output_device_to_drain()
        )

    def _should_ignore_input_event(self, event_type: str) -> bool:
        if not self._should_suppress_input_audio():
            return False
        return event_type in {
            "input_audio_buffer.speech_started",
            "input_audio_buffer.speech_stopped",
            "conversation.item.input_audio_transcription.delta",
            "conversation.item.input_audio_transcription.completed",
        }

    def _waiting_for_output_device_to_drain(self) -> bool:
        if self.output_audio_sink is None:
            return False
        buffer_size = self.output_audio_sink.bufferSize()
        if buffer_size <= 0:
            return False
        return self.output_audio_sink.bytesFree() < buffer_size - 1024

    def _to_qwen_pcm(self, chunk: bytes, audio_format: QAudioFormat) -> bytes:
        if (
            audio_format.sampleRate() == 16000
            and audio_format.channelCount() == 1
            and audio_format.sampleFormat() == QAudioFormat.SampleFormat.Int16
        ):
            return chunk

        samples = self._decode_samples(chunk, audio_format)
        samples = self._resample_linear(samples, audio_format.sampleRate(), 16000)
        return self._float_samples_to_pcm16(samples)

    def _to_output_device_audio(self, chunk: bytes) -> bytes:
        if self.output_audio_format is None:
            return chunk

        if (
            self.output_audio_format.sampleRate() == 24000
            and self.output_audio_format.channelCount() == 1
            and self.output_audio_format.sampleFormat() == QAudioFormat.SampleFormat.Int16
        ):
            return chunk

        qwen_format = QAudioFormat()
        qwen_format.setSampleRate(24000)
        qwen_format.setChannelCount(1)
        qwen_format.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        samples = self._decode_samples(chunk, qwen_format)
        samples = self._resample_linear(samples, 24000, self.output_audio_format.sampleRate())
        return self._encode_samples(samples, self.output_audio_format)

    def _decode_samples(self, chunk: bytes, audio_format: QAudioFormat) -> list[float]:
        sample_format = audio_format.sampleFormat()
        channels = max(1, audio_format.channelCount())

        if sample_format == QAudioFormat.SampleFormat.UInt8:
            raw = [(value - 128) / 128 for value in chunk]
        elif sample_format == QAudioFormat.SampleFormat.Int16:
            values = array("h")
            values.frombytes(chunk[: len(chunk) - (len(chunk) % 2)])
            if sys.byteorder != "little":
                values.byteswap()
            raw = [max(-1.0, min(1.0, value / 32768)) for value in values]
        elif sample_format == QAudioFormat.SampleFormat.Int32:
            values = array("i")
            values.frombytes(chunk[: len(chunk) - (len(chunk) % 4)])
            if sys.byteorder != "little":
                values.byteswap()
            raw = [max(-1.0, min(1.0, value / 2147483648)) for value in values]
        elif sample_format == QAudioFormat.SampleFormat.Float:
            values = array("f")
            values.frombytes(chunk[: len(chunk) - (len(chunk) % 4)])
            if sys.byteorder != "little":
                values.byteswap()
            raw = [max(-1.0, min(1.0, value)) for value in values]
        else:
            return []

        if channels == 1:
            return raw

        frames = len(raw) // channels
        mono: list[float] = []
        for index in range(frames):
            start = index * channels
            mono.append(sum(raw[start : start + channels]) / channels)
        return mono

    def _resample_linear(
        self,
        samples: list[float],
        source_rate: int,
        target_rate: int,
    ) -> list[float]:
        if not samples or source_rate <= 0 or source_rate == target_rate:
            return samples

        ratio = source_rate / target_rate
        output_length = int(len(samples) / ratio)
        output: list[float] = []
        for index in range(output_length):
            position = index * ratio
            base = int(position)
            fraction = position - base
            next_index = min(base + 1, len(samples) - 1)
            output.append(samples[base] + (samples[next_index] - samples[base]) * fraction)
        return output

    def _float_samples_to_pcm16(self, samples: list[float]) -> bytes:
        return b"".join(
            struct.pack(
                "<h",
                int(max(-1.0, min(1.0, sample)) * (32768 if sample < 0 else 32767)),
            )
            for sample in samples
        )

    def _encode_samples(self, samples: list[float], audio_format: QAudioFormat) -> bytes:
        channels = max(1, audio_format.channelCount())
        sample_format = audio_format.sampleFormat()
        interleaved: list[float] = []
        for sample in samples:
            bounded = max(-1.0, min(1.0, sample))
            interleaved.extend([bounded] * channels)

        if sample_format == QAudioFormat.SampleFormat.UInt8:
            return bytes(int((sample + 1.0) * 127.5) for sample in interleaved)
        if sample_format == QAudioFormat.SampleFormat.Int16:
            return b"".join(
                struct.pack("<h", int(sample * (32768 if sample < 0 else 32767)))
                for sample in interleaved
            )
        if sample_format == QAudioFormat.SampleFormat.Int32:
            return b"".join(
                struct.pack("<i", int(sample * (2147483648 if sample < 0 else 2147483647)))
                for sample in interleaved
            )
        if sample_format == QAudioFormat.SampleFormat.Float:
            return b"".join(struct.pack("<f", sample) for sample in interleaved)
        return self._float_samples_to_pcm16(samples)

    def _bytes_per_second(self, audio_format: QAudioFormat) -> int:
        bytes_per_sample = {
            QAudioFormat.SampleFormat.UInt8: 1,
            QAudioFormat.SampleFormat.Int16: 2,
            QAudioFormat.SampleFormat.Int32: 4,
            QAudioFormat.SampleFormat.Float: 4,
        }.get(audio_format.sampleFormat(), 2)
        return audio_format.sampleRate() * max(1, audio_format.channelCount()) * bytes_per_sample
