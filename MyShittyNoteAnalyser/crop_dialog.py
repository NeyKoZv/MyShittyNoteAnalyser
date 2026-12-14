"""Crop dialog: trim the start/end of a recording and export it.

Shows the waveform with draggable handles, plays the selection or the whole
recording, and writes the result to WAV — or MP3 when an encoder is available.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

import numpy as np
import sounddevice as sd
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from MyShittyNoteAnalyser.recorder import (
    Recorder,
    default_filename,
    default_output_dir,
    mp3_availability,
)
from MyShittyNoteAnalyser.waveform_widget import WaveformWidget

_logger = logging.getLogger(__name__)

_PLAYHEAD_INTERVAL_MS = 21  # ~48 fps, smooth enough for a playhead


def _test_tone(seconds: float = 0.7, frequency: float = 440.0) -> np.ndarray:
    """A short audible tone used to identify the output device."""
    t = np.arange(int(44100 * seconds)) / 44100
    wave = 0.35 * np.sin(2 * np.pi * frequency * t)
    # Fade in/out so the test tone does not click.
    fade = int(44100 * 0.02)
    wave[:fade] *= np.linspace(0, 1, fade)
    wave[-fade:] *= np.linspace(1, 0, fade)
    return wave.astype(np.float32)


class _Playback:
    """Non-blocking playback of an in-memory buffer with a frame position.

    Completion is derived from elapsed wall-clock time against the buffer
    length rather than from ``sounddevice`` state. That is deliberate:
    ``sd.get_stream()`` raises before the first ``play()`` and keeps returning
    the *previous* (closed, inactive) stream after ``sd.stop()``, while
    ``sd.play()`` starts asynchronously so ``stream.active`` can still read
    False immediately after it returns. Any of those made playback look
    finished the instant it started, which stopped it before a sound was heard.
    """

    def __init__(self) -> None:
        self._playing = False
        self._buffer: np.ndarray | None = None
        self._rate = 44100
        self._offset_frame = 0
        self._started_at = 0.0

    @property
    def playing(self) -> bool:
        return self._playing

    def play(
        self,
        audio: np.ndarray,
        sample_rate: int,
        offset_frame: int = 0,
        device: int | None = None,
    ) -> None:
        """Play *audio*, reporting positions relative to *offset_frame*."""
        self.stop()
        if audio.size == 0:
            return
        self._buffer = np.ascontiguousarray(audio)
        self._rate = max(1, int(sample_rate))
        self._offset_frame = max(0, int(offset_frame))
        try:
            sd.play(self._buffer, samplerate=self._rate, device=device)
        except Exception as exc:
            self._buffer = None
            raise RuntimeError(f"Could not play audio: {exc}") from exc
        self._started_at = time.monotonic()
        self._playing = True

    def stop(self) -> None:
        if self._playing:
            try:
                sd.stop()
            except Exception:
                _logger.debug("Playback stop failed", exc_info=True)
        self._playing = False
        self._buffer = None

    def elapsed_seconds(self) -> float:
        if not self._playing:
            return 0.0
        return time.monotonic() - self._started_at

    def finished(self) -> bool:
        """True once the buffered audio has had time to play out."""
        if not self._playing or self._buffer is None:
            return True
        duration = self._buffer.shape[0] / self._rate
        # Small grace period: the output stream needs a moment to spin up.
        return self.elapsed_seconds() >= duration + 0.15

    def position_frame(self) -> int:
        """Approximate absolute frame currently being heard."""
        if not self._playing or self._buffer is None:
            return self._offset_frame
        frames = min(self._buffer.shape[0], int(self.elapsed_seconds() * self._rate))
        return self._offset_frame + frames


class CropDialog(QDialog):
    """Waveform cropper for the last recording."""

    def __init__(self, recorder: Recorder, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Crop recording")
        self.setMinimumSize(760, 460)
        self.recorder = recorder
        self._playback = _Playback()

        self._build_ui()
        self._load_audio()

        self._playhead_timer = QTimer(self)
        self._playhead_timer.setInterval(_PLAYHEAD_INTERVAL_MS)
        self._playhead_timer.timeout.connect(self._on_playhead_tick)

    # ── construction ────────────────────────────────────────────────

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)

        self.waveform = WaveformWidget()
        self.waveform.selection_changed.connect(self._on_selection_changed)
        layout.addWidget(self.waveform, stretch=1)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(4)

        grid.addWidget(QLabel("Start (s):"), 0, 0)
        self._start_spin = QDoubleSpinBox()
        self._start_spin.setDecimals(3)
        self._start_spin.setSingleStep(0.05)
        self._start_spin.setRange(0.0, 0.0)
        self._start_spin.valueChanged.connect(self._on_start_spin)
        grid.addWidget(self._start_spin, 0, 1)

        grid.addWidget(QLabel("End (s):"), 1, 0)
        self._end_spin = QDoubleSpinBox()
        self._end_spin.setDecimals(3)
        self._end_spin.setSingleStep(0.05)
        self._end_spin.setRange(0.0, 0.0)
        self._end_spin.valueChanged.connect(self._on_end_spin)
        grid.addWidget(self._end_spin, 1, 1)

        self._length_lbl = QLabel("—")
        self._length_lbl.setStyleSheet("color: #aaa;")
        grid.addWidget(QLabel("Kept:"), 0, 2)
        grid.addWidget(self._length_lbl, 1, 2)

        # ── transport ───────────────────────────────────────────────
        self._play_sel_btn = QPushButton("▶  Play selection")
        self._play_sel_btn.clicked.connect(self._play_selection)
        grid.addWidget(self._play_sel_btn, 0, 3)

        self._play_all_btn = QPushButton("▶  Play all")
        self._play_all_btn.clicked.connect(self._play_all)
        grid.addWidget(self._play_all_btn, 1, 3)

        self._stop_btn = QPushButton("⏹  Stop")
        self._stop_btn.clicked.connect(self._stop_playback)
        grid.addWidget(self._stop_btn, 0, 4)

        self._reset_btn = QPushButton("↺  Select all")
        self._reset_btn.clicked.connect(self.waveform.select_all)
        grid.addWidget(self._reset_btn, 1, 4)

        # Output device: playback follows the system default, but a machine can
        # easily have that pointed at something the user is not listening to.
        grid.addWidget(QLabel("Output:"), 2, 0)
        self._output_cb = QComboBox()
        self._output_cb.setMinimumWidth(200)
        grid.addWidget(self._output_cb, 2, 1, 1, 4)
        self._populate_output_devices()

        layout.addLayout(grid)

        # ── actions ─────────────────────────────────────────────────
        actions = QHBoxLayout()
        actions.addWidget(
            QLabel("Drag the green handles to choose what to keep."), stretch=1
        )

        self._crop_btn = QPushButton("✂  Crop")
        self._crop_btn.setToolTip("Discard everything outside the selection")
        self._crop_btn.clicked.connect(self._apply_crop)
        actions.addWidget(self._crop_btn)

        self._normalize_btn = QPushButton("⇧  Normalize")
        self._normalize_btn.setToolTip(
            "Raise the level so the recording peaks near full scale. The "
            "original capture is kept, so this is reversible."
        )
        self._normalize_btn.clicked.connect(self._normalize)
        actions.addWidget(self._normalize_btn)

        self._reset_gain_btn = QPushButton("1x")
        self._reset_gain_btn.setToolTip("Back to the original captured level")
        self._reset_gain_btn.clicked.connect(self._reset_gain)
        actions.addWidget(self._reset_gain_btn)

        self._test_out_btn = QPushButton("🔊  Test output")
        self._test_out_btn.setToolTip(
            "Play a short tone through the selected output device, to check "
            "where the sound is actually going."
        )
        self._test_out_btn.clicked.connect(self._test_output)
        actions.addWidget(self._test_out_btn)

        self._save_btn = QPushButton("💾  Save as…")
        self._save_btn.clicked.connect(self._save_as)
        actions.addWidget(self._save_btn)

        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        actions.addWidget(close_btn)
        layout.addLayout(actions)

        self._status_lbl = QLabel("")
        self._status_lbl.setStyleSheet("color: #8ac;")
        layout.addWidget(self._status_lbl)

    def refresh(self) -> None:
        """Reload audio from the recorder (e.g. after the stream restarted)."""
        self._stop_playback()
        self._load_audio()

    def _populate_output_devices(self) -> None:
        """Fill the output selector, system default first.

        Mirrors the input list: the Windows sound mapper is dropped (it is a
        passthrough, not a real endpoint) and the audio API is shown, because
        the same output appears once per API and may be silent on some.
        """
        self._output_cb.blockSignals(True)
        self._output_cb.clear()
        try:
            default_out = sd.default.device[1]
        except Exception:
            default_out = -1
        try:
            apis = sd.query_hostapis()
            entries: list[tuple[int, str, int]] = []
            for index, device in enumerate(sd.query_devices()):
                if device["max_output_channels"] <= 0:
                    continue
                name = device["name"]
                lowered = name.lower()
                if "mapper" in lowered or "mappeur" in lowered:
                    continue
                short_api = apis[device["hostapi"]]["name"].replace("Windows ", "")
                suffix = "  (system default)" if index == default_out else ""
                label = f"{name}  [{short_api}]{suffix}"
                entries.append((0 if index == default_out else 1, label, index))
            entries.sort(key=lambda item: item[0])
            for _rank, label, index in entries:
                self._output_cb.addItem(label, index)
        except Exception as exc:
            _logger.warning("Could not list output devices: %s", exc)
        if self._output_cb.count() == 0:
            self._output_cb.addItem("No output device found", None)
        self._output_cb.blockSignals(False)

    def _selected_output_index(self) -> int | None:
        return self._output_cb.currentData()

    def _load_audio(self) -> None:
        audio = self.recorder.frames()
        self.waveform.set_audio(audio, self.recorder.sample_rate)
        duration = self.recorder.duration()
        for spin in (self._start_spin, self._end_spin):
            spin.blockSignals(True)
            spin.setRange(0.0, max(0.001, duration))
            spin.blockSignals(False)
        has_audio = self.waveform.has_audio()
        self._crop_btn.setEnabled(has_audio)
        self._save_btn.setEnabled(has_audio)
        self._play_sel_btn.setEnabled(has_audio)
        self._play_all_btn.setEnabled(has_audio)
        self._reset_btn.setEnabled(has_audio)
        if has_audio:
            self._refresh_spins()
        else:
            self._status_lbl.setText("Nothing recorded yet — press Record first.")

    # ── selection plumbing ──────────────────────────────────────────

    def _refresh_spins(self) -> None:
        """Mirror the waveform selection into the spin boxes and label."""
        rate = self.waveform.sample_rate
        for spin, frame in (
            (self._start_spin, self.waveform.start_frame),
            (self._end_spin, self.waveform.end_frame),
        ):
            spin.blockSignals(True)
            spin.setValue(frame / rate)
            spin.blockSignals(False)
        self._update_length_label()

    def _on_selection_changed(self, start_frame: int, end_frame: int) -> None:
        self._refresh_spins()

    def _on_start_spin(self, value: float) -> None:
        self.waveform.set_selection(
            int(round(value * self.waveform.sample_rate)), self.waveform.end_frame
        )

    def _on_end_spin(self, value: float) -> None:
        self.waveform.set_selection(
            self.waveform.start_frame, int(round(value * self.waveform.sample_rate))
        )

    def _update_length_label(self) -> None:
        start, end = self.waveform.selection_seconds()
        kept = max(0.0, end - start)
        total = self.waveform.total_frames / self.waveform.sample_rate
        self._length_lbl.setText(f"{kept:.3f} s  of {total:.3f} s")
        self._length_lbl.setStyleSheet(
            "color: #8c8;" if kept < total - 1e-9 else "color: #aaa;"
        )

    # ── transport ───────────────────────────────────────────────────

    def _play_selection(self) -> None:
        start, end = self.waveform.start_frame, self.waveform.end_frame
        audio = self.recorder.frames()
        if end <= start or audio.size == 0:
            return
        self._start_playback(audio[start:end], start)

    def _play_all(self) -> None:
        audio = self.recorder.frames()
        if audio.size == 0:
            return
        self._start_playback(audio, 0)

    def _start_playback(self, audio: np.ndarray, offset_frame: int) -> None:
        try:
            self._playback.play(
                audio,
                self.recorder.sample_rate,
                offset_frame,
                device=self._selected_output_index(),
            )
        except RuntimeError as exc:
            self._playhead_timer.stop()
            self.waveform.set_playhead(None)
            self._status_lbl.setText(str(exc))
            QMessageBox.warning(
                self,
                "Cannot play audio",
                f"{exc}\n\nCheck that an output device is connected and that "
                "Windows is not routing audio elsewhere.",
            )
            return
        self._playhead_timer.start()

    def _stop_playback(self) -> None:
        if not self._playback.playing:
            return
        self._playback.stop()
        self._playhead_timer.stop()
        self.waveform.set_playhead(None)

    def _on_playhead_tick(self) -> None:
        if self._playback.finished():
            self._playback.stop()
            self._playhead_timer.stop()
            self.waveform.set_playhead(None)
            return
        self.waveform.set_playhead(self._playback.position_frame())

    # ── actions ─────────────────────────────────────────────────────

    def _normalize(self) -> None:
        """Lift the recording towards full scale and redraw at the new level."""
        if not self.recorder.has_audio():
            return
        self._stop_playback()
        gain, reached = self.recorder.normalize(target=0.9)
        self._load_audio()
        if reached:
            self._status_lbl.setText(
                f"Normalized to {gain:.1f}x — the original capture is unchanged."
            )
        else:
            # Hitting the ceiling means the input really is too quiet; more
            # amplification would only make the noise floor louder.
            self._status_lbl.setText(
                f"Boosted to the maximum {gain:.1f}x (level "
                f"{self.recorder.ac_peak():.2f}). Still quiet — raise the "
                "microphone level in Windows sound settings."
            )

    def _test_output(self) -> None:
        """Play a short tone so the output device can be identified by ear."""
        index = self._selected_output_index()
        label = self._output_cb.currentText()
        if index is None:
            QMessageBox.warning(
                self, "No output device", "No output device is selected."
            )
            return
        try:
            self._playback.play(_test_tone(), 44100, 0, device=index)
        except RuntimeError as exc:
            QMessageBox.warning(
                self,
                "Cannot play test tone",
                f"{exc}\n\nDevice: {label}",
            )
            return
        self._playhead_timer.stop()
        self.waveform.set_playhead(None)
        self._status_lbl.setText(f"Playing a test tone through: {label}")

    def _reset_gain(self) -> None:
        self._stop_playback()
        self.recorder.set_gain(1.0)
        self._load_audio()
        self._status_lbl.setText("Gain reset to the original captured level (1x).")

    def _apply_crop(self) -> None:
        start, end = self.waveform.selection_seconds()
        try:
            self.recorder.crop(start, end)
        except ValueError as exc:
            QMessageBox.warning(self, "Nothing to crop", str(exc))
            return
        self._status_lbl.setText(
            f"Cropped to {self.recorder.duration():.3f} s — save it to keep the change."
        )
        self._load_audio()

    def _save_as(self) -> None:
        if not self.recorder.has_audio():
            QMessageBox.information(self, "Nothing to save", "Record something first.")
            return
        rate = self.recorder.sample_rate
        channels = self.recorder.channels
        suggested = default_output_dir() / default_filename(rate, channels)
        mp3_ok = mp3_availability()
        patterns = "WAV audio (*.wav)" + (";;MP3 audio (*.mp3)" if mp3_ok else "")
        path_str, _ = QFileDialog.getSaveFileName(
            self, "Save recording", str(suggested), patterns
        )
        if not path_str:
            return
        target = Path(path_str)
        if target.suffix.lower() not in {".wav", ".mp3"}:
            target = target.with_suffix(".wav")
        if target.suffix.lower() == ".mp3" and not mp3_ok:
            QMessageBox.warning(
                self,
                "MP3 unavailable",
                "No MP3 encoder was found on this system.\n\n"
                "Install the 'lameenc' package, or put ffmpeg on your PATH, "
                "then restart the app. Saving as WAV instead.",
            )
            target = target.with_suffix(".wav")
        self._export(target)

    def _export(self, target: Path) -> Path | None:
        try:
            written = self.recorder.save(target)
        except Exception as exc:
            _logger.error("Save failed: %s", exc, exc_info=True)
            QMessageBox.critical(self, "Save failed", f"Could not save:\n{exc}")
            return None
        self._status_lbl.setText(f"Saved {written.name}  ({written})")
        return written

    # ── lifecycle ───────────────────────────────────────────────────

    def reject(self) -> None:
        self._stop_playback()
        super().reject()

    def accept(self) -> None:
        self._stop_playback()
        super().accept()
