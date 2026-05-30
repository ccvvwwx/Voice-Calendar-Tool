from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from app.theme import AppTheme, get_theme


class AnimatedPetCanvas(QWidget):
    PADDING = 34

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pixmap = QPixmap()
        self._status = "idle"
        self._theme = get_theme(None)
        self._frame = 0
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def set_pixmap(self, pixmap: QPixmap) -> None:
        self._pixmap = pixmap
        self.setFixedSize(
            pixmap.width() + self.PADDING * 2,
            pixmap.height() + self.PADDING * 2,
        )
        self.update()

    def set_status(self, status: str) -> None:
        self._status = status
        self.update()

    def set_theme(self, theme: AppTheme) -> None:
        self._theme = theme
        self.update()

    def sizeHint(self) -> QSize:
        if self._pixmap.isNull():
            return QSize(280 + self.PADDING * 2, 320 + self.PADDING * 2)
        return QSize(
            self._pixmap.width() + self.PADDING * 2,
            self._pixmap.height() + self.PADDING * 2,
        )

    def paintEvent(self, _event) -> None:
        if self._pixmap.isNull():
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        t = self._frame / 30
        center = QPointF(self.width() / 2, self.height() / 2)
        self._draw_status_background(painter, center, t)

        offset_x = 0.0
        offset_y = -2.8 * math.sin(t * 1.8)
        rotation = 1.1 * math.sin(t * 0.9)
        scale_x = 1.0
        scale_y = 1.0 + 0.018 * math.sin(t * 1.8)

        if self._status == "listening":
            rotation = 2.0 * math.sin(t * 1.4)
            offset_y = -4.0 * math.sin(t * 2.2)
        elif self._status == "thinking":
            rotation = 0.6 * math.sin(t * 1.1)
            offset_y = -1.5 * math.sin(t * 1.2)
        elif self._status == "speaking":
            scale_x = 1.0 + 0.012 * math.sin(t * 8)
            scale_y = 1.0 + 0.02 * math.sin(t * 8)
        elif self._status == "reminding":
            offset_x = 5.5 * math.sin(t * 14)
            rotation = 3.0 * math.sin(t * 12)

        painter.save()
        painter.translate(center.x() + offset_x, center.y() + offset_y)
        painter.rotate(rotation)
        painter.scale(scale_x, scale_y)
        target = QRectF(
            -self._pixmap.width() / 2,
            -self._pixmap.height() / 2,
            self._pixmap.width(),
            self._pixmap.height(),
        )
        painter.drawPixmap(target, self._pixmap, QRectF(self._pixmap.rect()))
        painter.restore()

        self._draw_status_foreground(painter, center, t)

    def _tick(self) -> None:
        self._frame = (self._frame + 1) % 100000
        self.update()

    def _draw_status_background(self, painter: QPainter, center: QPointF, t: float) -> None:
        if self._status != "listening":
            return

        max_radius = min(self.width(), self.height()) * 0.42
        for index in range(3):
            progress = (t * 0.8 + index / 3) % 1
            radius = max_radius * (0.72 + progress * 0.28)
            alpha = int(90 * (1 - progress))
            color = QColor(self._theme.primary)
            color.setAlpha(alpha)
            painter.setPen(QPen(color, 3))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(center, radius, radius * 0.92)

    def _draw_status_foreground(self, painter: QPainter, center: QPointF, t: float) -> None:
        if self._status == "thinking":
            self._draw_thinking_dots(painter, center, t)
        elif self._status == "speaking":
            self._draw_speaking_waves(painter, center, t)
        elif self._status == "reminding":
            self._draw_reminder_badge(painter)

    def _draw_thinking_dots(self, painter: QPainter, center: QPointF, t: float) -> None:
        base_y = self.PADDING * 0.7
        start_x = center.x() - 18
        for index in range(3):
            phase = t * 4 + index * 0.9
            radius = 4 + 2.2 * (0.5 + 0.5 * math.sin(phase))
            alpha = 150 + int(80 * (0.5 + 0.5 * math.sin(phase)))
            painter.setPen(Qt.PenStyle.NoPen)
            color = QColor(self._theme.primary)
            color.setAlpha(alpha)
            painter.setBrush(color)
            painter.drawEllipse(QPointF(start_x + index * 18, base_y), radius, radius)

    def _draw_speaking_waves(self, painter: QPainter, center: QPointF, t: float) -> None:
        origin = QPointF(center.x() + self._pixmap.width() * 0.34, center.y() - 16)
        for index in range(3):
            radius = 15 + index * 12 + 3 * math.sin(t * 6 + index)
            alpha = 190 - index * 45
            color = QColor(self._theme.primary)
            color.setAlpha(alpha)
            painter.setPen(QPen(color, 4))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            rect = QRectF(origin.x() - radius, origin.y() - radius, radius * 2, radius * 2)
            painter.drawArc(rect, -45 * 16, 90 * 16)

    def _draw_reminder_badge(self, painter: QPainter) -> None:
        badge_rect = QRectF(self.width() - 58, 18, 34, 34)
        painter.setPen(QPen(QColor(255, 255, 255, 230), 3))
        color = QColor(self._theme.primary_hover)
        color.setAlpha(230)
        painter.setBrush(color)
        painter.drawEllipse(badge_rect)
        painter.setPen(QPen(QColor(255, 255, 255), 3))
        painter.drawLine(
            QPointF(badge_rect.center().x(), badge_rect.top() + 8),
            QPointF(badge_rect.center().x(), badge_rect.bottom() - 12),
        )
        painter.drawPoint(QPointF(badge_rect.center().x(), badge_rect.bottom() - 7))
