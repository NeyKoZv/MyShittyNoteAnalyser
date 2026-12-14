from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from MyShittyNoteAnalyser.audio_settings_widget import AudioSettingsWidget
from MyShittyNoteAnalyser.constants import (
    DEFAULT_INSTRUMENT,
    DEFAULT_NOTATION,
    DEFAULT_SAMPLE_RATE,
    INSTRUMENTS,
    MAX_MIDI,
    MIN_MIDI,
    NOISE_THRESHOLD_DB_DEFAULT,
    NOTATION_OPTIONS,
)
from MyShittyNoteAnalyser.formatting import format_duration
from MyShittyNoteAnalyser.instrument_notation import (
    resolve_notation_on_instrument_change,
)
from MyShittyNoteAnalyser.metronome_widget import MetronomeWidget
from MyShittyNoteAnalyser.range_slider import RangeSlider
from MyShittyNoteAnalyser.recorder import DEFAULT_GAIN, GAIN_MAX, GAIN_MIN
from MyShittyNoteAnalyser.theme import repolish, section_separator


class SettingsPanel(QGroupBox):
    """Compact vertical settings panel (scrollable when the window is short)."""

    # ── signals ──────────────────────────────────────────────────
    notation_changed = pyqtSignal(str)
    quantize_changed = pyqtSignal(bool)
    range_changed = pyqtSignal(int, int)
    reset_requested = pyqtSignal()
    record_toggled = pyqtSignal()
    crop_requested = pyqtSignal()
    record_gain_changed = pyqtSignal(float)
    check_mic_requested = pyqtSignal()
    monitor_toggled = pyqtSignal(bool)

    def __init__(self, parent=None):
        super().__init__("Settings", parent)
        self.setObjectName("SettingsPanel")
        self.setFixedWidth(420)

        self.sample_rate: int = DEFAULT_SAMPLE_RATE
        self._record_state_provider = None

        # Shared audio widget (compact label width)
        self._audio = AudioSettingsWidget(label_width=80)

        self._build_ui()

    # ── public access to sub-components ─────────────────────────────

    @property
    def audio(self):
        """Public access to the shared AudioSettingsWidget."""
        return self._audio

    def connect_audio_sync(self, callback) -> None:
        """Wire all audio-relevant setting changes to *callback*."""
        self._instr_cb.currentTextChanged.connect(lambda _: callback())
        self._audio.threshold_changed.connect(lambda _v: callback())
        self._aubio_cb.toggled.connect(lambda _: callback())
        self._continue_cb.toggled.connect(lambda _: callback())

    # ── UI construction ──────────────────────────────────────────────

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 10, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("SettingsContent")
        main_layout = QVBoxLayout(content)
        main_layout.setSpacing(8)
        main_layout.setContentsMargins(8, 8, 8, 8)
        scroll.setWidget(content)
        outer.addWidget(scroll)

        # ── Audio section ───────────────────────────────────────────
        self._add_section_label(main_layout, "🎤  Audio")
        self._audio.setContentsMargins(0, 0, 0, 0)
        main_layout.addWidget(self._audio)
        main_layout.addWidget(section_separator())

        # ── Display section ─────────────────────────────────────────
        self._add_section_label(main_layout, "🎵  Display")

        # Instrument + Notation in one row
        disp_grid = QGridLayout()
        disp_grid.setVerticalSpacing(4)
        disp_grid.setHorizontalSpacing(6)

        disp_grid.addWidget(QLabel("Instrument:"), 0, 0)
        self._instr_cb = QComboBox()
        self._instr_cb.addItems(list(INSTRUMENTS.keys()))
        self._instr_cb.setCurrentText(DEFAULT_INSTRUMENT)
        self._instr_cb.currentTextChanged.connect(self._on_instrument_changed)
        disp_grid.addWidget(self._instr_cb, 0, 1)

        disp_grid.addWidget(QLabel("Notation:"), 1, 0)
        self._notation_cb = QComboBox()
        self._notation_cb.addItems(NOTATION_OPTIONS)
        self._notation_cb.setCurrentText(DEFAULT_NOTATION)
        self._notation_cb.currentTextChanged.connect(self._on_notation_selected)
        disp_grid.addWidget(self._notation_cb, 1, 1)

        main_layout.addLayout(disp_grid)

        # Range slider
        range_label = QLabel("Range:")
        range_label.setStyleSheet("padding-top: 2px;")
        main_layout.addWidget(range_label)
        self._range_slider = RangeSlider()
        self._range_slider.set_range(MIN_MIDI, MAX_MIDI)
        self._range_slider.set_notation(DEFAULT_NOTATION)
        self._range_slider.range_changed.connect(self._on_range_changed)
        main_layout.addWidget(self._range_slider)

        # Quantize
        self._quantize_cb = QCheckBox("Quantize to semitone")
        self._quantize_cb.setChecked(False)
        self._quantize_cb.toggled.connect(self._on_quantize_changed)
        main_layout.addWidget(self._quantize_cb)

        main_layout.addWidget(section_separator())

        # ── Analysis section ────────────────────────────────────────
        self._add_section_label(main_layout, "⚙️  Analysis")
        self._continue_cb = QCheckBox("Continue on silence")
        main_layout.addWidget(self._continue_cb)
        self._aubio_cb = QCheckBox("Use aubio (faster detection)")
        self._aubio_cb.setChecked(True)
        main_layout.addWidget(self._aubio_cb)

        main_layout.addWidget(section_separator())

        # ── Buttons ─────────────────────────────────────────────────
        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(6)
        self._start_btn = QPushButton("▶  Start")
        self._start_btn.setObjectName("StartButton")
        self._start_btn.setMinimumHeight(34)
        self._start_btn.setMinimumWidth(90)
        btn_layout.addWidget(self._start_btn, stretch=2)
        self._reset_btn = QPushButton("↺  Reset")
        self._reset_btn.setMinimumHeight(34)
        self._reset_btn.clicked.connect(self.reset_to_defaults)
        btn_layout.addWidget(self._reset_btn, stretch=1)
        main_layout.addLayout(btn_layout)

        # ── Recording ───────────────────────────────────────────────
        main_layout.addWidget(section_separator())
        self._add_section_label(main_layout, "⏺  Recording")

        rec_layout = QHBoxLayout()
        rec_layout.setSpacing(6)
        self._record_btn = QPushButton("⏺  Record")
        self._record_btn.setObjectName("RecordButton")
        self._record_btn.setProperty("recording", False)
        self._record_btn.setMinimumHeight(32)
        self._record_btn.setToolTip(
            "Capture the microphone input. Analysis keeps working while recording."
        )
        self._record_btn.clicked.connect(self.record_toggled.emit)
        rec_layout.addWidget(self._record_btn, stretch=2)

        self._crop_btn = QPushButton("✂  Crop…")
        self._crop_btn.setMinimumHeight(28)
        self._crop_btn.setToolTip(
            "Trim the start/end of the recording, then save it as WAV or MP3."
        )
        self._crop_btn.clicked.connect(self.crop_requested.emit)
        rec_layout.addWidget(self._crop_btn, stretch=1)
        main_layout.addLayout(rec_layout)

        self._check_mic_btn = QPushButton("🎤  Check microphone")
        self._check_mic_btn.setMinimumHeight(26)
        self._check_mic_btn.setToolTip(
            "Test each input device and switch to the first one that actually "
            "captures a signal — use this when the level shows no signal."
        )
        self._check_mic_btn.clicked.connect(self.check_mic_requested.emit)
        main_layout.addWidget(self._check_mic_btn)

        self._monitor_cb = QCheckBox("🔈  Hear myself (live monitor)")
        self._monitor_cb.setToolTip(
            "Play the microphone back through the speakers as you play. Use it "
            "to confirm the microphone is being heard at all — and how loud it "
            "is. Lower the volume or use headphones if it whistles (feedback)."
        )
        self._monitor_cb.toggled.connect(self.monitor_toggled.emit)
        main_layout.addWidget(self._monitor_cb)

        self._record_status = QLabel("Not recording")
        self._record_status.setStyleSheet("color: #888; font-size: 11px;")
        main_layout.addWidget(self._record_status)

        # Recording gain: headset microphones in particular can capture very
        # quietly, and a take at -40 dBFS is inaudible however good the code is.
        gain_row = QHBoxLayout()
        gain_row.setSpacing(6)
        gain_lbl = QLabel("Rec. gain:")
        gain_lbl.setToolTip(
            "Amplifies the recording for playback and export. The original "
            "capture is kept, so this can be changed at any time."
        )
        gain_row.addWidget(gain_lbl)
        self._gain_slider = QSlider(Qt.Orientation.Horizontal)
        self._gain_slider.setRange(int(GAIN_MIN * 4), int(GAIN_MAX * 4))
        self._gain_slider.setValue(int(DEFAULT_GAIN * 4))
        self._gain_slider.setToolTip("1x to 20x")
        self._gain_slider.valueChanged.connect(self._on_gain_changed)
        gain_row.addWidget(self._gain_slider, stretch=1)
        self._gain_lbl = QLabel("1.0x")
        self._gain_lbl.setMinimumWidth(46)
        gain_row.addWidget(self._gain_lbl)
        main_layout.addLayout(gain_row)

        # Elapsed-time readout while recording
        self._record_timer = QTimer(self)
        self._record_timer.setInterval(200)
        self._record_timer.timeout.connect(self._update_record_status)

        # ── Metronome (self-contained, under Start/Reset) ───────────
        self._metronome = MetronomeWidget()
        main_layout.addWidget(self._metronome)

        main_layout.addStretch()

    def _add_section_label(self, layout, text: str) -> None:
        lbl = QLabel(text)
        lbl.setObjectName("SectionLabel")
        layout.addWidget(lbl)

    # ── signal handlers ──────────────────────────────────────────────

    def _on_notation_selected(self, text: str) -> None:
        self._range_slider.set_notation(text)
        self.notation_changed.emit(text)

    def _on_quantize_changed(self, checked: bool) -> None:
        self.quantize_changed.emit(checked)

    def _on_range_changed(self, low: int, high: int) -> None:
        self.range_changed.emit(low, high)

    def _on_instrument_changed(self, text: str) -> None:
        """Auto-switch notation to the instrument's default (flats/sharps)."""
        default_notation = resolve_notation_on_instrument_change(text)
        self._notation_cb.blockSignals(True)
        self._notation_cb.setCurrentText(default_notation)
        self._notation_cb.blockSignals(False)
        self._range_slider.set_notation(default_notation)
        self.notation_changed.emit(default_notation)

    # ── public API ───────────────────────────────────────────────────

    def reset_to_defaults(self) -> None:
        """Reset all widgets to factory defaults."""
        self._audio.set_threshold_value(NOISE_THRESHOLD_DB_DEFAULT)
        self._audio.build_buffer_options()

        self._instr_cb.blockSignals(True)
        self._instr_cb.setCurrentText(DEFAULT_INSTRUMENT)
        self._instr_cb.blockSignals(False)

        self._notation_cb.blockSignals(True)
        self._notation_cb.setCurrentText(DEFAULT_NOTATION)
        self._notation_cb.blockSignals(False)

        self._quantize_cb.blockSignals(True)
        self._quantize_cb.setChecked(False)
        self._quantize_cb.blockSignals(False)

        self._continue_cb.blockSignals(True)
        self._continue_cb.setChecked(False)
        self._continue_cb.blockSignals(False)

        self._aubio_cb.blockSignals(True)
        self._aubio_cb.setChecked(True)
        self._aubio_cb.blockSignals(False)

        self._range_slider.blockSignals(True)
        self._range_slider.set_range(MIN_MIDI, MAX_MIDI)
        self._range_slider.set_notation(DEFAULT_NOTATION)
        self._range_slider.blockSignals(False)

        self._metronome.reset_to_defaults()

        # Recording gain is a setting too; leave the live-monitor toggle alone
        # because it is a live diagnostic, not a stored preference.
        self.set_gain(DEFAULT_GAIN)
        self.record_gain_changed.emit(DEFAULT_GAIN)

        self.reset_requested.emit()

    def set_sample_rate(self, sr: int) -> None:
        self.sample_rate = sr
        self._audio.set_sample_rate(sr)

    def populate_devices(self, device_list: list[str]) -> None:
        self._audio.populate_devices(device_list)

    # ── getters (used by controller) ─────────────────────────────────

    def get_device(self) -> str:
        return self._audio.get_device()

    def get_threshold(self) -> float:
        return self._audio.get_threshold()

    def get_instrument(self) -> str:
        return self._instr_cb.currentText()

    def get_notation(self) -> str:
        return self._notation_cb.currentText()

    def get_quantize(self) -> bool:
        return self._quantize_cb.isChecked()

    def get_continue(self) -> bool:
        return self._continue_cb.isChecked()

    def get_use_aubio(self) -> bool:
        return self._aubio_cb.isChecked()

    def get_min_midi(self) -> int:
        return self._range_slider.get_low()

    def get_max_midi(self) -> int:
        return self._range_slider.get_high()

    # ── setters ────────────────────────────────────────────────────

    def set_start_stop_callback(self, callback) -> None:
        self._start_btn.clicked.connect(callback)

    def set_button_text(self, text: str) -> None:
        self._start_btn.setText(text)

    def set_rms_level(self, rms: float) -> None:
        self._audio.set_rms_level(rms)

    # ── recording state ────────────────────────────────────────────

    def connect_record_state(self, provider) -> None:
        """Wire a ``provider() -> (is_recording, duration, ac_peak, dc, blocks)``.

        The panel deliberately does not hold the recorder itself; the controller
        supplies the current state whenever the readout refreshes. The AC peak
        (waveform size) and DC level (bias) let a flat capture be told apart
        from a real one, and the block count separates "no audio arriving at
        all" from "a silent microphone".
        """
        self._record_state_provider = provider
        self._update_record_status()

    def set_recording(self, recording: bool) -> None:
        """Reflect the recording state on the button and status label."""
        self._record_btn.setText("⏹  Stop rec" if recording else "⏺  Record")
        self._record_btn.setProperty("recording", recording)
        repolish(self._record_btn)
        self._crop_btn.setEnabled(True)
        if recording:
            self._record_timer.start()
            self._update_record_status()
        else:
            self._record_timer.stop()
            self._update_record_status()

    def set_record_status(self, text: str) -> None:
        self._record_status.setText(text)

    def set_check_mic_busy(self, busy: bool) -> None:
        self._check_mic_btn.setEnabled(not busy)
        self._check_mic_btn.setText("🎤  Testing…" if busy else "🎤  Check microphone")

    def set_device(self, label: str) -> None:
        """Select a microphone by its dropdown label."""
        self._audio.set_device(label)

    def set_monitor_checked(self, checked: bool) -> None:
        """Set the monitor checkbox without re-emitting the toggle signal."""
        self._monitor_cb.blockSignals(True)
        self._monitor_cb.setChecked(checked)
        self._monitor_cb.blockSignals(False)

    # ── recording gain ─────────────────────────────────────────────

    def get_gain(self) -> float:
        """Current recording gain multiplier."""
        return self._gain_slider.value() / 4.0

    def set_gain(self, gain: float) -> None:
        """Set the gain slider without re-emitting the change signal."""
        self._gain_slider.blockSignals(True)
        self._gain_slider.setValue(int(round(gain * 4)))
        self._gain_slider.blockSignals(False)
        self._gain_lbl.setText(f"{self.get_gain():.1f}x")

    def _on_gain_changed(self, _value: int) -> None:
        gain = self.get_gain()
        self._gain_lbl.setText(f"{gain:.1f}x")
        self._gain_lbl.setStyleSheet("color: #ffaa00;" if gain > 8 else "color: #ccc;")
        self.record_gain_changed.emit(gain)

    def _update_record_status(self) -> None:
        recording, duration, ac_peak, dc_level, blocks = self._record_state_provider()
        if recording:
            if blocks == 0:
                # The capture callback has never fired: the audio stream is not
                # delivering anything, which is not the same as a silent mic.
                self._record_status.setText(
                    "● Recording — no audio arriving from the device "
                    "(try Check microphone)"
                )
                self._record_status.setStyleSheet("color: #ffaa00; font-size: 11px;")
                return
            # Without a visible level, a muted microphone is indistinguishable
            # from a broken recorder — and a DC-biased input looks "loud" while
            # containing no waveform at all, so report the AC level.
            level = self._describe_level(ac_peak, dc_level)
            self._record_status.setText(
                f"● Recording {format_duration(duration)} — {level}  (click Stop rec)"
            )
            self._record_status.setStyleSheet(
                "color: #ff6666; font-size: 11px;"
                if ac_peak > 1e-4
                else "color: #ffaa00; font-size: 11px;"
            )
        elif duration > 0:
            self._record_status.setText(
                f"Recorded {format_duration(duration)} "
                f"({self._describe_level(ac_peak, dc_level)}) — ready to crop"
            )
            self._record_status.setStyleSheet(
                "color: #8c8; font-size: 11px;"
                if ac_peak > 1e-4
                else "color: #ffaa00; font-size: 11px;"
            )
        else:
            self._record_status.setText("Not recording")
            self._record_status.setStyleSheet("color: #888; font-size: 11px;")

    @staticmethod
    def _describe_level(ac_peak: float, dc_level: float = 0.0) -> str:
        """Describe the captured *waveform* size, not the raw sample peak."""
        if ac_peak <= 1e-4:
            if abs(dc_level) > 0.01:
                return "flat signal — no waveform (check the microphone)"
            return "no signal — check the microphone"
        if ac_peak < 0.005:
            # A whisper of AC riding on a large bias is inaudible; saying
            # "very quiet" would imply a usable recording exists.
            if abs(dc_level) > 0.01:
                return "flat signal — barely any waveform (check the microphone)"
            return f"very quiet (level {ac_peak:.4f})"
        if ac_peak < 0.02:
            return f"very quiet (level {ac_peak:.3f})"
        if ac_peak > 0.99:
            return f"clipping (level {ac_peak:.2f})"
        return f"level {ac_peak:.2f}"
