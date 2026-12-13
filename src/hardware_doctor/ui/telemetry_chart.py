"""Small native Qt line chart; avoids adding a plotting dependency."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from hardware_doctor.core.telemetry import downsample_samples

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget


class TelemetryChart(QWidget):
    def __init__(
        self,
        title: str,
        field: str,
        unit: str,
        line_color: str,
        fixed_range: tuple[float, float] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.title = title
        self.field = field
        self.unit = unit
        self.line_color = QColor(line_color)
        self.fixed_range = fixed_range
        self.samples: list[dict[str, Any]] = []
        self.setMinimumSize(280, 190)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)

    def set_samples(self, samples: list[dict[str, Any]]) -> None:
        # Preserve short peaks/dips while keeping Qt painting responsive during 0.5 s sampling.
        self.samples = downsample_samples(samples, self.field, max_points=2400)
        self.update()

    def _points(self) -> list[tuple[float, float]]:
        points: list[tuple[float, float]] = []
        for sample in self.samples:
            value = sample.get(self.field)
            timestamp = sample.get("timestamp")
            if value is None or timestamp is None:
                continue
            try:
                points.append((float(timestamp), float(value)))
            except (TypeError, ValueError):
                continue
        return points

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt event name
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), QColor("#121e30"))

        title_font = QFont("Segoe UI", 10)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(QColor("#e5e7eb"))
        painter.drawText(16, 24, self.title)

        points = self._points()
        if points:
            latest = points[-1][1]
            painter.setFont(QFont("Segoe UI", 9, QFont.Weight.DemiBold))
            painter.setPen(self.line_color)
            painter.drawText(self.width() - 112, 24, 96, 18, Qt.AlignmentFlag.AlignRight, f"{latest:.1f} {self.unit}")

        plot = QRectF(48, 42, max(80, self.width() - 66), max(75, self.height() - 78))
        grid_pen = QPen(QColor("#2b3b52"), 1, Qt.PenStyle.DotLine)
        painter.setPen(grid_pen)

        if not points:
            for index in range(5):
                y = plot.top() + plot.height() * index / 4
                painter.drawLine(int(plot.left()), int(y), int(plot.right()), int(y))
            painter.setPen(QColor("#8292a8"))
            painter.setFont(QFont("Segoe UI", 9))
            painter.drawText(plot, Qt.AlignmentFlag.AlignCenter, "Ожидает данных датчика\nЗапустите автомониторинг")
            painter.end()
            return

        values = [value for _, value in points]
        if self.fixed_range:
            y_min, y_max = self.fixed_range
        else:
            low, high = min(values), max(values)
            spread = max(high - low, 2.0)
            y_min = max(0.0, low - spread * 0.15)
            y_max = high + spread * 0.15
        if y_max <= y_min:
            y_max = y_min + 1.0

        for index in range(5):
            ratio = index / 4
            y = plot.top() + plot.height() * ratio
            painter.setPen(grid_pen)
            painter.drawLine(int(plot.left()), int(y), int(plot.right()), int(y))
            label_value = y_max - (y_max - y_min) * ratio
            painter.setPen(QColor("#8193ad"))
            painter.setFont(QFont("Segoe UI", 8))
            painter.drawText(2, int(y + 4), 40, 14, Qt.AlignmentFlag.AlignRight, f"{label_value:.0f}")

        start_ts = points[0][0]
        end_ts = points[-1][0]
        duration = max(1.0, end_ts - start_ts)
        path = QPainterPath()
        for index, (timestamp, value) in enumerate(points):
            x_ratio = (timestamp - start_ts) / duration if len(points) > 1 else 1.0
            y_ratio = (value - y_min) / (y_max - y_min)
            x = plot.left() + x_ratio * plot.width()
            y = plot.bottom() - y_ratio * plot.height()
            if index == 0:
                path.moveTo(x, y)
            else:
                path.lineTo(x, y)

        painter.setPen(QPen(self.line_color, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawPath(path)
        if len(points) == 1:
            x = plot.right()
            y = plot.bottom() - (points[0][1] - y_min) / (y_max - y_min) * plot.height()
            painter.setBrush(self.line_color)
            painter.drawEllipse(int(x - 3), int(y - 3), 6, 6)

        painter.setPen(QColor("#8193ad"))
        painter.setFont(QFont("Segoe UI", 8))
        try:
            first_label = datetime.fromtimestamp(start_ts).strftime("%H:%M:%S")
            last_label = datetime.fromtimestamp(end_ts).strftime("%H:%M:%S")
        except (OverflowError, OSError, ValueError):
            first_label, last_label = "—", "—"
        painter.drawText(int(plot.left()), self.height() - 10, first_label)
        painter.drawText(int(plot.right() - 65), self.height() - 10, 65, 14, Qt.AlignmentFlag.AlignRight, last_label)
        painter.end()
