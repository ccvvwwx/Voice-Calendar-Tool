from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QIcon, QMouseEvent, QPainter, QPainterPath, QPen, QPixmap, QWheelEvent
from PySide6.QtWidgets import QLabel, QMenu, QVBoxLayout, QWidget

from app.animated_pet_canvas import AnimatedPetCanvas
from app.theme import AppTheme, THEMES, get_theme


class PetWindow(QWidget):
    BASE_IMAGE_WIDTH = 280
    BASE_IMAGE_HEIGHT = 320
    MIN_SCALE = 0.55
    MAX_SCALE = 1.8
    SCALE_STEP = 0.1

    calendar_requested = Signal()
    today_requested = Signal()
    upcoming_requested = Signal()
    voice_start_requested = Signal()
    voice_stop_requested = Signal()
    speaker_enroll_requested = Signal()
    speaker_mode_changed = Signal(bool)
    theme_changed = Signal(str)

    def __init__(self, root_dir: Path, theme: AppTheme | None = None) -> None:
        super().__init__()
        self.root_dir = root_dir
        self._theme = theme or get_theme(None)
        self.image_path = self._theme.image_file(root_dir)
        self._drag_position: QPoint | None = None
        self._status = "idle"
        self._scale = 1.0
        self._speaker_mode_enabled = False

        self.setWindowTitle("语音日历助手")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)

        self.bubble = QLabel(self)
        self.bubble.setWordWrap(True)
        self.bubble.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.bubble.hide()

        self._base_pixmap = self._load_pixmap()
        self.setWindowIcon(QIcon(self._base_pixmap))

        self.pet_canvas = AnimatedPetCanvas(self)
        self.pet_canvas.set_theme(self._theme)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        layout.addWidget(self.bubble)
        layout.addWidget(self.pet_canvas, alignment=Qt.AlignmentFlag.AlignCenter)

        self.hide_bubble_timer = QTimer(self)
        self.hide_bubble_timer.setSingleShot(True)
        self.hide_bubble_timer.timeout.connect(self.bubble.hide)

        self._apply_scale()
        self._apply_theme_style()
        self.move(1200, 580)

    def set_status(self, status: str) -> None:
        self._status = status
        if status == "listening":
            self.setWindowOpacity(0.96)
        elif status == "thinking":
            self.setWindowOpacity(0.9)
        elif status == "reminding":
            self.setWindowOpacity(1.0)
        else:
            self.setWindowOpacity(0.94)
        self.pet_canvas.set_status(status)

    def show_message(self, message: str, duration_ms: int = 5000) -> None:
        self.bubble.setText(message)
        self.bubble.show()
        if duration_ms <= 0:
            self.hide_bubble_timer.stop()
            return
        self.hide_bubble_timer.start(duration_ms)

    def hide_message(self, delay_ms: int = 0) -> None:
        if delay_ms <= 0:
            self.hide_bubble_timer.stop()
            self.bubble.hide()
            return
        self.hide_bubble_timer.start(delay_ms)

    def set_speaker_mode_enabled(self, enabled: bool) -> None:
        self._speaker_mode_enabled = enabled

    def set_theme(self, theme: AppTheme) -> None:
        self._theme = theme
        self.image_path = theme.image_file(self.root_dir)
        self._base_pixmap = self._load_pixmap()
        self.setWindowIcon(QIcon(self._base_pixmap))
        self.pet_canvas.set_theme(theme)
        self._apply_theme_style()
        self._apply_scale()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_position = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if event.buttons() & Qt.MouseButton.LeftButton and self._drag_position is not None:
            self.move(event.globalPosition().toPoint() - self._drag_position)
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._drag_position = None
        event.accept()

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta == 0:
            event.ignore()
            return

        direction = 1 if delta > 0 else -1
        self._set_scale(self._scale + direction * self.SCALE_STEP)
        event.accept()

    def _show_context_menu(self, position: QPoint) -> None:
        menu = QMenu(self)
        voice_start_action = QAction("开始语音", self)
        voice_stop_action = QAction("停止语音", self)
        speaker_enroll_action = QAction("录入声纹", self)
        speaker_mode_action = QAction("声纹模式（仅本人）", self)
        speaker_mode_action.setCheckable(True)
        speaker_mode_action.setChecked(self._speaker_mode_enabled)
        theme_menu = QMenu("形象替换", self)
        theme_group = QActionGroup(menu)
        theme_group.setExclusive(True)
        for theme_id, theme in THEMES.items():
            theme_action = QAction(theme.label, theme_group)
            theme_action.setCheckable(True)
            theme_action.setChecked(theme_id == self._theme.id)
            theme_action.triggered.connect(
                lambda _checked=False, selected=theme_id: self.theme_changed.emit(selected)
            )
            theme_menu.addAction(theme_action)
        calendar_action = QAction("查看日历", self)
        today_action = QAction("查看今天", self)
        upcoming_action = QAction("查看本周", self)
        reset_size_action = QAction("恢复大小", self)
        hide_action = QAction("隐藏", self)

        voice_start_action.triggered.connect(self.voice_start_requested.emit)
        voice_stop_action.triggered.connect(self.voice_stop_requested.emit)
        speaker_enroll_action.triggered.connect(self.speaker_enroll_requested.emit)
        speaker_mode_action.toggled.connect(self.speaker_mode_changed.emit)
        calendar_action.triggered.connect(self.calendar_requested.emit)
        today_action.triggered.connect(self.today_requested.emit)
        upcoming_action.triggered.connect(self.upcoming_requested.emit)
        reset_size_action.triggered.connect(lambda: self._set_scale(1.0))
        hide_action.triggered.connect(self.hide)

        menu.addAction(voice_start_action)
        menu.addAction(voice_stop_action)
        menu.addAction(speaker_enroll_action)
        menu.addAction(speaker_mode_action)
        menu.addMenu(theme_menu)
        menu.addSeparator()
        menu.addAction(calendar_action)
        menu.addAction(today_action)
        menu.addAction(upcoming_action)
        menu.addSeparator()
        menu.addAction(reset_size_action)
        menu.addSeparator()
        menu.addAction(hide_action)
        menu.exec(self.mapToGlobal(position))

    def _set_scale(self, scale: float) -> None:
        bounded_scale = max(self.MIN_SCALE, min(self.MAX_SCALE, scale))
        if abs(bounded_scale - self._scale) < 0.001:
            return
        self._scale = bounded_scale
        self._apply_scale()

    def _apply_scale(self) -> None:
        target_width = int(self.BASE_IMAGE_WIDTH * self._scale)
        target_height = int(self.BASE_IMAGE_HEIGHT * self._scale)
        pixmap = self._base_pixmap.scaled(
            target_width,
            target_height,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.pet_canvas.set_pixmap(pixmap)
        self.bubble.setMaximumWidth(max(180, target_width))
        self.adjustSize()

    def _apply_theme_style(self) -> None:
        self.bubble.setStyleSheet(
            f"""
            QLabel {{
                color: {self._theme.text};
                background: rgba(255, 255, 255, 235);
                border: 1px solid {self._theme.border_strong};
                border-radius: 10px;
                padding: 8px 10px;
                font-size: 13px;
                font-weight: 600;
            }}
            """
        )

    def _load_pixmap(self) -> QPixmap:
        if self.image_path.exists():
            pixmap = QPixmap(str(self.image_path))
            if not pixmap.isNull():
                return pixmap.scaled(
                    self.BASE_IMAGE_WIDTH,
                    self.BASE_IMAGE_HEIGHT,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
        return self._fallback_pixmap()

    def _fallback_pixmap(self) -> QPixmap:
        pixmap = QPixmap(self.BASE_IMAGE_WIDTH, self.BASE_IMAGE_HEIGHT)
        pixmap.fill(Qt.GlobalColor.transparent)

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        body = QPainterPath()
        body.addRoundedRect(70, 80, 140, 185, 28, 28)
        painter.fillPath(body, QColor(255, 212, 228))
        painter.setPen(QPen(QColor(224, 108, 154), 4))
        painter.drawPath(body)

        painter.setBrush(QColor(255, 239, 246))
        painter.drawEllipse(78, 30, 124, 116)
        painter.setPen(QPen(QColor(224, 108, 154), 5))
        painter.drawArc(72, 24, 136, 126, 0, 16 * 360)

        painter.setBrush(QColor(80, 52, 64))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(108, 74, 16, 22)
        painter.drawEllipse(156, 74, 16, 22)
        painter.setBrush(QColor(255, 123, 166))
        painter.drawEllipse(112, 79, 8, 10)
        painter.drawEllipse(160, 79, 8, 10)

        painter.setPen(QPen(QColor(128, 68, 88), 3))
        painter.drawArc(123, 94, 34, 24, 200 * 16, 140 * 16)

        painter.setBrush(QColor(255, 252, 254))
        painter.setPen(QPen(QColor(224, 108, 154), 4))
        painter.drawRoundedRect(56, 150, 168, 90, 12, 12)
        painter.fillRect(56, 150, 168, 26, QColor(244, 127, 168))
        painter.setPen(QPen(QColor(255, 255, 255), 2))
        painter.drawText(104, 169, "CALENDAR")

        painter.setPen(QPen(QColor(148, 92, 112), 1))
        for row in range(1, 4):
            y = 176 + row * 16
            painter.drawLine(66, y, 214, y)
        for col in range(1, 5):
            x = 66 + col * 30
            painter.drawLine(x, 182, x, 232)

        painter.setPen(QPen(QColor(115, 81, 96), 2))
        day = 1
        for row in range(3):
            for col in range(5):
                painter.drawText(76 + col * 30, 198 + row * 16, str(day))
                day += 1

        painter.end()
        return pixmap
