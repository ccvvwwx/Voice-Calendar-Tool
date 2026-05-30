from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QTimer
from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)

from voice.speaker_verification import SpeakerVerificationService


@dataclass(frozen=True)
class SpeakerEnrollStep:
    title: str
    phrase: str
    hint: str


class SpeakerEnrollDialog(QDialog):
    RECORD_MS = 6500
    RECORD_SECONDS_TEXT = "6.5"
    STEPS = (
        SpeakerEnrollStep(
            title="1. 唤醒句",
            phrase="小红小红，帮我管理今天的日程。",
            hint="按平时唤醒助手的距离和音量朗读，保持自然语速。",
        ),
        SpeakerEnrollStep(
            title="2. 查询日程",
            phrase="今天下午三点有一个项目会议，结束后提醒我整理会议纪要。",
            hint="这段覆盖较长句子和连续表达，不要刻意贴近麦克风。",
        ),
        SpeakerEnrollStep(
            title="3. 添加会议",
            phrase="明天上午九点添加一个需求评审，提前十分钟提醒我。",
            hint="这段覆盖时间、命令和会议类词汇，按正常说话方式朗读。",
        ),
        SpeakerEnrollStep(
            title="4. 自然说话",
            phrase="现在我正在测试语音助手，希望它只识别我的声音，不要被旁边的人打扰。",
            hint="这段用于补充自然音色特征，录制时避免背景人声。",
        ),
    )

    def __init__(
        self,
        speaker_verification: SpeakerVerificationService,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.speaker_verification = speaker_verification
        self.audio_source: QAudioSource | None = None
        self.audio_io = None
        self.current_buffer = bytearray()
        self.segments: list[bytes] = []

        self.setWindowTitle("录入声纹")
        self.resize(480, 360)

        title = QLabel("录入声纹", self)
        title.setObjectName("title")
        self.step_label = QLabel(self)
        self.step_label.setObjectName("step")
        self.phrase_label = QLabel(self)
        self.phrase_label.setObjectName("phrase")
        self.phrase_label.setWordWrap(True)
        self.hint_label = QLabel(self)
        self.hint_label.setObjectName("hint")
        self.hint_label.setWordWrap(True)
        self.status_label = QLabel(self)
        self.status_label.setObjectName("status")
        self.status_label.setWordWrap(True)

        self.progress = QProgressBar(self)
        self.progress.setRange(0, len(self.STEPS))
        self.progress.setValue(0)

        self.record_button = QPushButton("开始录制", self)
        self.reset_button = QPushButton("重录", self)
        self.close_button = QPushButton("关闭", self)
        self.record_button.clicked.connect(self._record_next_segment)
        self.reset_button.clicked.connect(self._reset)
        self.close_button.clicked.connect(self.reject)

        buttons = QHBoxLayout()
        buttons.addWidget(self.record_button)
        buttons.addWidget(self.reset_button)
        buttons.addStretch(1)
        buttons.addWidget(self.close_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)
        layout.addWidget(title)
        layout.addWidget(self.step_label)
        layout.addWidget(self.phrase_label)
        layout.addWidget(self.hint_label)
        layout.addWidget(self.status_label)
        layout.addWidget(self.progress)
        layout.addLayout(buttons)
        self._show_current_step()

        self.record_timer = QTimer(self)
        self.record_timer.setSingleShot(True)
        self.record_timer.timeout.connect(self._finish_current_segment)

        self.setStyleSheet(
            """
            QDialog {
                background: #fff8fb;
            }
            QLabel#title {
                color: #4f3340;
                font-size: 20px;
                font-weight: 800;
            }
            QLabel#step {
                color: #b5165a;
                font-size: 14px;
                font-weight: 800;
            }
            QLabel#phrase {
                color: #4f3340;
                background: rgba(255, 240, 246, 230);
                border: 1px solid rgba(235, 128, 168, 180);
                border-radius: 8px;
                padding: 10px;
                font-size: 15px;
                font-weight: 700;
            }
            QLabel#hint {
                color: #5e4350;
                background: rgba(255, 255, 255, 170);
                border: 1px solid rgba(235, 128, 168, 110);
                border-radius: 8px;
                padding: 8px;
                font-size: 13px;
            }
            QLabel#status {
                color: #8a5a6d;
                font-size: 13px;
            }
            QProgressBar {
                border: 1px solid rgba(235, 128, 168, 180);
                border-radius: 6px;
                background: rgba(255, 255, 255, 210);
                color: #4f3340;
                text-align: center;
                height: 20px;
            }
            QProgressBar::chunk {
                background: #ef7fa8;
                border-radius: 5px;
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

    def reject(self) -> None:
        self._stop_recording()
        super().reject()

    def _record_next_segment(self) -> None:
        if len(self.segments) >= len(self.STEPS):
            self._save_profile()
            return

        device = QMediaDevices.defaultAudioInput()
        if device.isNull():
            QMessageBox.warning(self, "无法录音", "没有找到可用麦克风。")
            return

        audio_format = QAudioFormat()
        audio_format.setSampleRate(16000)
        audio_format.setChannelCount(1)
        audio_format.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not device.isFormatSupported(audio_format):
            QMessageBox.warning(self, "无法录音", "当前麦克风不支持 16k 单声道 PCM 录入。")
            return

        self.current_buffer.clear()
        self.audio_source = QAudioSource(device, audio_format, self)
        self.audio_source.setBufferSize(3200)
        self.audio_io = self.audio_source.start()
        if self.audio_io is None:
            QMessageBox.warning(self, "无法录音", "麦克风启动失败。")
            self.audio_source = None
            return

        self.audio_io.readyRead.connect(self._read_audio)
        self.record_button.setEnabled(False)
        self.status_label.setText(
            f"正在录制第 {len(self.segments) + 1}/{len(self.STEPS)} 段，请完整朗读当前模板。"
        )
        self.record_timer.start(self.RECORD_MS)

    def _read_audio(self) -> None:
        if self.audio_io is not None:
            self.current_buffer.extend(bytes(self.audio_io.readAll()))

    def _finish_current_segment(self) -> None:
        self._stop_recording()
        min_bytes = (
            SpeakerVerificationService.SAMPLE_RATE
            * SpeakerVerificationService.SAMPLE_WIDTH_BYTES
            * SpeakerVerificationService.MIN_SEGMENT_SECONDS
        )
        if len(self.current_buffer) < min_bytes:
            QMessageBox.warning(self, "录音太短", "没有录到足够的声音，请重录这一段。")
            self.record_button.setEnabled(True)
            return

        self.segments.append(bytes(self.current_buffer))
        self.progress.setValue(len(self.segments))
        if len(self.segments) >= len(self.STEPS):
            self._save_profile()
            return

        self._show_current_step()
        self.record_button.setText("录制下一段")
        self.record_button.setEnabled(True)

    def _save_profile(self) -> None:
        result = self.speaker_verification.enroll_from_pcm_segments(self.segments)
        if not result.ok:
            QMessageBox.warning(self, "录入失败", result.message)
            self.record_button.setEnabled(True)
            return
        QMessageBox.information(self, "录入完成", result.message)
        self.accept()

    def _reset(self) -> None:
        self._stop_recording()
        self.segments.clear()
        self.current_buffer.clear()
        self.progress.setValue(0)
        self.record_button.setText("开始录制")
        self.record_button.setEnabled(True)
        self._show_current_step()

    def _show_current_step(self) -> None:
        step_index = min(len(self.segments), len(self.STEPS) - 1)
        step = self.STEPS[step_index]
        self.step_label.setText(step.title)
        self.phrase_label.setText(f"请朗读：{step.phrase}")
        self.hint_label.setText(step.hint)
        self.status_label.setText(
            f"准备录入第 {step_index + 1}/{len(self.STEPS)} 段，每段约 {self.RECORD_SECONDS_TEXT} 秒。"
        )

    def _stop_recording(self) -> None:
        self.record_timer.stop()
        if self.audio_io is not None:
            try:
                self.audio_io.readyRead.disconnect(self._read_audio)
            except RuntimeError:
                pass
            self.audio_io = None
        if self.audio_source is not None:
            self.audio_source.stop()
            self.audio_source.deleteLater()
            self.audio_source = None
