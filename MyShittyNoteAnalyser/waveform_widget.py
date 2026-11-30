"""Waveform display with draggable crop handles.

Renders a peak envelope (fast even for long recordings) and lets the user drag
the start/end markers to choose which part of the recording to keep.
"""

from __future__ import annotations

import numpy as np
from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import QSizePolicy, QWidget

from MyShittyNoteAnalyser.formatting import format_duration

# ── appearance ──────────────────────────────────────────────────────
COLOR_BG = "#161616"
COLOR_WAVE = "#4a90c4"
COLOR_WAVE_DIM = "#39424a"
COLOR_SELECTION = "#2f7d4f"
COLOR_HANDLE = "#00ff88"
COLOR_PLAYHEAD = "#ffffff"
COLOR_TEXT = "#dddddd"

MARGIN_TOP = 14
MARGIN_BOTTOM = 18  # room for the time ruler
HANDLE_GRAB_PX = 10
MIN_SELECTION_FRAMES = 1


class WaveformWidget(QWidget):
    """Shows a waveform and two draggable crop handles (start and end).

    Positions are kept as *frame* indices so they map exactly onto the audio
    samples; the widget only converts to pixels when painting.
    """

    selection_changed = pyqtSignal(int, int)  # start_frame, end_frame
    seeked = pyqtSignal(int)  # frame index the user clicked

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(150)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)

        self._audio: np.ndarray | None = None  # (frames, channels) float32
        self._envelope: np.ndarray | None = None  # (columns, 2) min/max
        self._sample_rate = 44100
        self._total_frames = 0
        self._start_frame = 0
        self._end_frame = 0
        self._playhead: int | None = None
        self._dragging: str | None = None  # "start" or "end"
        self._drag_offset = 0.0

    # ── data ────────────────────────────────────────────────────────

    def set_audio(self, audio: np.ndarray, sample_rate: int) -> None:
        """Load audio (``(frames, channels)`` or 1-D) and reset the crop."""
        arr = np.asarray(audio, dtype=np.float32)
        if arr.ndim == 1:
            arr = arr.reshape(-1, 1)
        self._audio = arr
        self._sample_rate = max(1, int(sample_rate))
        self._total_frames = int(arr.shape[0])
        self._start_frame = 0
        self._end_frame = self._total_frames
        self._playhead = None
        self._drag_offset = 0
        self._rebuild_envelope()
        self.selection_changed.emit(self._start_frame, self._end_frame)
        self.update()

    def clear(self) -> None:
        self._audio = None
        self._envelope = None
        self._total_frames = 0
        self._start_frame = 0
        self._end_frame = 0
        self._playhead = None
        self.update()

    def _rebuild_envelope(self) -> None:
        """Pre-compute a fixed-width per-column min/max envelope.

        The column count depends only on the widget width, so painting can map
        column *i* to a frame range without recomputing anything.
        """
        if self._audio is None or self._audio.size == 0:
            self._envelope = None
            return
        columns = max(1, int(self.width()) - 2)
        # Subtract each channel's mean before measuring. Microphone inputs often
        # carry a DC bias, and without this the whole waveform collapses onto the
        # centre line, making real audio look like a flat recording. This is
        # display-only; the stored audio is never modified.
        centred = self._audio - self._audio.mean(axis=0, keepdims=True)
        mono = (
            centred if centred.shape[1] == 1 else centred.mean(axis=1, keepdims=True)
        )[:, 0]
        frames = int(mono.shape[0])
        edges = np.linspace(0, frames, columns + 1).astype(np.int64)
        envelope = np.empty((columns, 2), dtype=np.float32)
        if frames < columns:
            # Short recording: each sample owns one column, the rest sit at
            # zero so the waveform still spans the full widget width.
            for i in range(columns):
                if i < frames:
                    envelope[i, 0] = envelope[i, 1] = mono[i]
                else:
                    envelope[i, 0] = envelope[i, 1] = 0.0
        else:
            for i in range(columns):
                lo = edges[i]
                hi = max(lo + 1, edges[i + 1])
                segment = mono[lo:hi]
                envelope[i, 0] = segment.min()
                envelope[i, 1] = segment.max()
        self._envelope = envelope

    # ── state access ────────────────────────────────────────────────

    @property
    def total_frames(self) -> int:
        return self._total_frames

    @property
    def start_frame(self) -> int:
        return self._start_frame

    @property
    def end_frame(self) -> int:
        return self._end_frame

    @property
    def sample_rate(self) -> int:
        return self._sample_rate

    def has_audio(self) -> bool:
        return self._audio is not None and self._total_frames > 0

    def set_selection(self, start_frame: int, end_frame: int) -> None:
        """Set the crop selection, clamped to the recording."""
        start = max(0, min(int(start_frame), self._total_frames))
        end = max(0, min(int(end_frame), self._total_frames))
        if end - start < MIN_SELECTION_FRAMES:
            return
        self._start_frame, self._end_frame = start, end
        self.selection_changed.emit(start, end)
        self.update()

    def select_all(self) -> None:
        self.set_selection(0, self._total_frames)

    def set_playhead(self, frame: int | None) -> None:
        self._playhead = frame
        self.update()

    def selection_seconds(self) -> tuple[float, float]:
        return (
            self._start_frame / self._sample_rate,
            self._end_frame / self._sample_rate,
        )

    # ── geometry ────────────────────────────────────────────────────

    def _plot_rect(self) -> QRectF:
        return QRectF(1, MARGIN_TOP, max(1, self.width() - 2), self._plot_height())

    def _plot_height(self) -> int:
        return max(10, self.height() - MARGIN_TOP - MARGIN_BOTTOM)

    def _frame_to_x(self, frame: int) -> float:
        rect = self._plot_rect()
        if self._total_frames <= 0:
            return rect.left()
        frac = frame / self._total_frames
        return rect.left() + frac * rect.width()

    def _x_to_frame(self, x: float) -> int:
        rect = self._plot_rect()
        if rect.width() <= 0 or self._total_frames <= 0:
            return 0
        frac = (x - rect.left()) / rect.width()
        return int(round(max(0.0, min(1.0, frac)) * self._total_frames))

    # ── mouse ───────────────────────────────────────────────────────

    def mousePressEvent(self, event):
        if not self.has_audio():
            return
        x = event.position().x()
        start_x = self._frame_to_x(self._start_frame)
        end_x = self._frame_to_x(self._end_frame)
        d_start = abs(x - start_x)
        d_end = abs(x - end_x)

        if d_start <= HANDLE_GRAB_PX and d_start <= d_end:
            self._dragging = "start"
            self._drag_offset = x - start_x
        elif d_end <= HANDLE_GRAB_PX:
            self._dragging = "end"
            self._drag_offset = x - end_x
        else:
            # Clicking inside moves the nearest handle; clicking the ruler seeks.
            if event.position().y() > MARGIN_TOP + self._plot_height():
                self.seeked.emit(self._x_to_frame(x))
                return
            self._dragging = "start" if d_start < d_end else "end"
            self._drag_offset = 0
            self._move_handle(self._x_to_frame(x))
        self.update()

    def mouseMoveEvent(self, event):
        if not self.has_audio():
            return
        x = event.position().x()
        if self._dragging:
            self._move_handle(self._x_to_frame(x - self._drag_offset))
        else:
            # Cursor feedback for grabbable handles.
            near = min(
                abs(x - self._frame_to_x(self._start_frame)),
                abs(x - self._frame_to_x(self._end_frame)),
            )
            self.setCursor(
                Qt.CursorShape.SizeHorCursor
                if near <= HANDLE_GRAB_PX
                else Qt.CursorShape.ArrowCursor
            )

    def mouseReleaseEvent(self, event):
        self._dragging = None

    def resizeEvent(self, event):
        # Column count follows the widget width, so refresh the envelope.
        super().resizeEvent(event)
        if self._audio is not None:
            self._rebuild_envelope()

    def _move_handle(self, frame: int) -> None:
        if self._dragging == "start":
            self._start_frame = max(
                0, min(frame, self._end_frame - MIN_SELECTION_FRAMES)
            )
        elif self._dragging == "end":
            self._end_frame = min(
                self._total_frames, max(frame, self._start_frame + MIN_SELECTION_FRAMES)
            )
        self.selection_changed.emit(self._start_frame, self._end_frame)
        self.update()

    def wheelEvent(self, event):
        """Nudge the nearest crop handle with the wheel for fine adjustment."""
        if not self.has_audio():
            return
        step = max(1, int(self._sample_rate * 0.01))  # 10 ms
        direction = 1 if event.angleDelta().y() > 0 else -1
        previous = self._dragging
        # Adjust whichever handle is nearer to the cursor.
        cursor = self._x_to_frame(event.position().x())
        near_start = abs(cursor - self._start_frame) <= abs(cursor - self._end_frame)
        self._dragging = "start" if near_start else "end"
        self._move_handle(
            (self._start_frame if near_start else self._end_frame) + direction * step
        )
        self._dragging = previous
        event.accept()

    # ── paint ───────────────────────────────────────────────────────

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(COLOR_BG))
        rect = self._plot_rect()

        if not self.has_audio() or self._envelope is None:
            p.setPen(QColor(COLOR_TEXT))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No recording loaded")
            p.end()
            return

        envelope = self._envelope
        columns = envelope.shape[0]
        mid_y = rect.center().y()
        half_h = rect.height() / 2 - 2
        start_x = self._frame_to_x(self._start_frame)
        end_x = self._frame_to_x(self._end_frame)

        # Selection shading first, so the waveform sits on top of it.
        p.fillRect(
            QRectF(start_x, rect.top(), max(0.0, end_x - start_x), rect.height()),
            QColor(COLOR_SELECTION).darker(180),
        )

        # Waveform columns.
        pen = QPen()
        scale = rect.width() / max(1, columns)
        for i in range(columns):
            x = rect.left() + i * scale
            lo, hi = float(envelope[i, 0]), float(envelope[i, 1])
            in_selection = start_x <= x <= end_x
            pen.setColor(QColor(COLOR_WAVE if in_selection else COLOR_WAVE_DIM))
            pen.setWidth(1)
            p.setPen(pen)
            p.drawLine(
                QPointF(x, mid_y - hi * half_h),
                QPointF(x, mid_y - lo * half_h),
            )

        # Dim the discarded regions so the kept part is obvious.
        for left, right in ((rect.left(), start_x), (end_x, rect.right())):
            if right - left > 0:
                p.fillRect(
                    QRectF(left, rect.top(), right - left, rect.height()),
                    QColor(0, 0, 0, 110),
                )

        # Handles.
        for x, label in ((start_x, "start"), (end_x, "end")):
            p.setPen(QPen(QColor(COLOR_HANDLE), 2))
            p.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
            p.setBrush(QColor(COLOR_HANDLE))
            p.setPen(Qt.PenStyle.NoPen)
            flag_h = 11
            if label == "start":
                p.drawRect(QRectF(x, rect.top(), 7, flag_h))
            else:
                p.drawRect(QRectF(x - 7, rect.top(), 7, flag_h))

        # Playhead.
        if self._playhead is not None and self._total_frames > 0:
            px = self._frame_to_x(self._playhead)
            p.setPen(QPen(QColor(COLOR_PLAYHEAD), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(px, rect.top()), QPointF(px, rect.bottom()))

        # Time ruler.
        p.setFont(QFont("Helvetica", 8))
        p.setPen(QColor(COLOR_TEXT))
        ruler_y = rect.bottom() + 13
        for frame in (0, self._total_frames):
            x = self._frame_to_x(frame)
            text = format_duration(frame / self._sample_rate)
            width = 60
            if frame == 0:
                p.drawText(
                    QRectF(x, ruler_y - 11, width, 12),
                    Qt.AlignmentFlag.AlignLeft,
                    text,
                )
            else:
                p.drawText(
                    QRectF(x - width, ruler_y - 11, width, 12),
                    Qt.AlignmentFlag.AlignRight,
                    text,
                )
        p.drawText(
            QRectF(rect.left(), ruler_y - 11, rect.width(), 12),
            Qt.AlignmentFlag.AlignCenter,
            "keep "
            + format_duration(
                (self._end_frame - self._start_frame) / self._sample_rate
            ),
        )
        p.end()
