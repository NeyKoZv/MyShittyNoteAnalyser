import logging
import threading
from pathlib import Path

import sounddevice as sd
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QWidget,
)

from MyShittyNoteAnalyser.audio_stream_manager import AudioStreamManager
from MyShittyNoteAnalyser.constants import APP_GEOMETRY
from MyShittyNoteAnalyser.crop_dialog import CropDialog
from MyShittyNoteAnalyser.history_panel import HistoryPanel
from MyShittyNoteAnalyser.panel_coordinator import PanelCoordinator
from MyShittyNoteAnalyser.settings_panel import SettingsPanel
from MyShittyNoteAnalyser.types import NoteHistoryEntry

_logger = logging.getLogger(__name__)


class NoteAnalyzerApp(QMainWindow):
    """Main application — left column (settings), right column (history full height)."""

    def __init__(self):
        super().__init__()

        self.setWindowTitle("Note Analyzer")
        self.setMinimumSize(880, 600)

        screen = self.screen().availableGeometry()
        try:
            w_s, h_s = APP_GEOMETRY.split("x")
            self.resize(int(w_s), int(h_s))
        except Exception:
            self.resize(950, int(screen.height() * 0.9))

        central = QWidget()
        central.setObjectName("CentralWidget")
        self.setCentralWidget(central)
        main_layout = QHBoxLayout(central)
        main_layout.setContentsMargins(10, 10, 10, 10)
        main_layout.setSpacing(10)

        # ── managers ──────────────────────────────────────────────
        self.audio = AudioStreamManager()
        self.coordinator = None  # created after panels exist
        self.crop_dialog: CropDialog | None = None

        # ── build UI ──────────────────────────────────────────────
        self._create_panels(main_layout)

        # ── wire audio manager callbacks ──────────────────────────
        self.audio.on_rms = self._on_audio_rms
        self.audio.on_pitch = self._on_audio_pitch
        self.audio.on_history_updated = self._on_audio_history
        self.audio.on_error = self._on_audio_error

        # ── populate devices & start ──────────────────────────────
        self._populate_devices()
        QTimer.singleShot(0, self._request_mic_permission)
        QTimer.singleShot(500, self._start_rms_only)

        # ── wire panel signals ────────────────────────────────────
        self._wire_panel_signals()

        # Push initial settings to the history panel
        self.history_panel.set_notation(self.settings_panel.get_notation())
        self.history_panel.set_quantize(self.settings_panel.get_quantize())
        self.history_panel.set_range(
            self.settings_panel.get_min_midi(), self.settings_panel.get_max_midi()
        )

    # ── layout ───────────────────────────────────────────────────

    def _create_panels(self, main_layout: QHBoxLayout) -> None:
        """Two-column layout: left (settings), right (history)."""

        # ── Left column: Settings ───────────────────────────────
        self.settings_panel = SettingsPanel()
        main_layout.addWidget(self.settings_panel, stretch=0)

        # ── Right column: History (full height) ─────────────────
        self.history_panel = HistoryPanel()
        main_layout.addWidget(self.history_panel, stretch=1)

        # ── Create coordinator ──────────────────────────────────
        self.coordinator = PanelCoordinator(self.settings_panel, self.history_panel)

    # ── signal wiring ────────────────────────────────────────────

    def _wire_panel_signals(self) -> None:
        """Connect panel signals to coordinator / controller methods."""
        sp = self.settings_panel

        sp.set_start_stop_callback(self._toggle_analysis)
        sp.audio.buffer_changed.connect(self._on_buffer_changed)
        sp.audio.device_changed.connect(self._on_device_changed)
        sp.notation_changed.connect(self.coordinator.propagate_notation)
        sp.quantize_changed.connect(self.coordinator.propagate_quantize)
        sp.range_changed.connect(self.coordinator.propagate_range)
        sp.reset_requested.connect(self.coordinator.propagate_reset)

        sp.connect_audio_sync(self._sync_audio_settings)

        sp.record_toggled.connect(self._toggle_recording)
        sp.crop_requested.connect(self._open_crop_dialog)
        sp.record_gain_changed.connect(self._on_record_gain_changed)
        sp.check_mic_requested.connect(self._check_microphone)
        sp.monitor_toggled.connect(self._on_monitor_toggled)
        sp.connect_record_state(
            lambda: (
                self.audio.is_recording,
                self.audio.recorder.duration(),
                self.audio.recorder.ac_peak(),
                self.audio.recorder.mean_level(),
                self.audio.blocks_captured,
            )
        )

        self.history_panel.set_clear_callback(self._on_clear_history)

    # ── audio manager callbacks ──────────────────────────────────

    def _on_audio_rms(self, rms: float) -> None:
        self.coordinator.update_rms(rms)

    def _on_audio_pitch(self, midi: float | None, cents: float | None) -> None:
        self.coordinator.update_current_note(midi, cents)

    def _on_audio_history(self, history_copy: list[NoteHistoryEntry]) -> None:
        self.coordinator.update_history(history_copy)

    def _on_audio_error(self, msg: str) -> None:
        _logger.error("Audio error: %s", msg)

    # ── audio lifecycle ──────────────────────────────────────────

    def _start_rms_only(self) -> None:
        try:
            device_idx = self._get_device_index()
            self.audio.start_stream(
                device_idx, self.audio.current_block_size, self.audio.sample_rate
            )
            self.settings_panel.set_button_text("▶  Start")
        except Exception as e:
            _logger.error("Failed to start audio: %s", e)

    def _toggle_analysis(self) -> None:
        if self.audio.full_analysis_active:
            self._disable_full_analysis()
        else:
            self._enable_full_analysis()

    def _enable_full_analysis(self) -> None:
        if not self.audio.is_running:
            self._start_rms_only()
        # Starting the stream can fail (no device, mic busy): stay IDLE rather
        # than attempting the RMS_ONLY → FULL_ANALYSIS transition from IDLE.
        if not self.audio.is_running:
            return
        self.audio.enable_full_analysis()
        self._sync_audio_settings()
        self.settings_panel.set_button_text("⏹  Stop")

    def _disable_full_analysis(self) -> None:
        self.audio.disable_full_analysis()
        self.settings_panel.set_button_text("▶  Start")

    def _sync_audio_settings(self) -> None:
        self.audio.noise_threshold = self.settings_panel.get_threshold()
        self.audio.instrument_name = self.settings_panel.get_instrument()
        self.audio.use_aubio = self.settings_panel.get_use_aubio()
        self.audio.continue_on_silence = self.settings_panel.get_continue()

    # ── device management ────────────────────────────────────────

    def _populate_devices(self) -> None:
        names = self.audio.enumerate_devices()
        self.settings_panel.populate_devices(names)
        self._on_device_changed()

    def _get_device_index(self) -> int:
        selected = self.settings_panel.get_device()
        return self.audio.get_device_index(selected)

    def _on_device_changed(self) -> None:
        device_idx = self._get_device_index()
        sr = self.audio.query_sample_rate(device_idx)
        self.audio.sample_rate = int(sr)
        self.settings_panel.set_sample_rate(self.audio.sample_rate)
        if self.audio.is_running:
            self._restart_audio_stream()

    def _on_buffer_changed(self, new_block_size: int) -> None:
        self.audio.current_block_size = int(new_block_size)
        if self.audio.is_running:
            self._restart_audio_stream()

    def _restart_audio_stream(self) -> None:
        device_idx = self._get_device_index()
        self.audio.restart_stream(
            device_idx, self.audio.current_block_size, self.audio.sample_rate
        )
        self._sync_audio_settings()
        if self.audio.full_analysis_active:
            self.settings_panel.set_button_text("⏹  Stop")
        else:
            self.settings_panel.set_button_text("▶  Start")
        # The stream may now have a different sample rate, so anything already
        # captured belongs to a different timeline.
        if self.crop_dialog is not None:
            self.crop_dialog.refresh()

    def _request_mic_permission(self) -> None:
        """Open and immediately close a stream to trigger the OS mic prompt."""

        def _probe() -> None:
            try:
                probe = sd.InputStream(
                    device=self._get_device_index(),
                    channels=1,
                    samplerate=self.audio.sample_rate,
                    blocksize=512,
                )
                probe.start()
                probe.stop()
                probe.close()
            except Exception as e:
                # Expected when no permission/device is available — the real
                # stream start reports the actionable error.
                _logger.debug("Microphone permission probe failed: %s", e)

        threading.Thread(target=_probe, daemon=True).start()

    # ── history ─────────────────────────────────────────────────

    def _on_clear_history(self) -> None:
        self.audio.clear_history()

    # ── recording ───────────────────────────────────────────────

    def _toggle_recording(self) -> None:
        if self.audio.is_recording:
            self.audio.stop_recording()
            # Lift a very quiet take to an audible level automatically; a
            # normal take is left exactly as captured.
            gain = self.audio.recorder.auto_normalize()
            self.settings_panel.set_gain(gain)
            self.settings_panel.set_recording(False)
            return
        if not self.audio.is_running:
            # Recording is fed by the capture callback, so the stream has to be
            # running first — start it exactly like the analysis button does.
            self._start_rms_only()
        try:
            self._on_record_gain_changed(self.settings_panel.get_gain())
            self.audio.start_recording()
        except Exception as exc:
            _logger.error("Cannot record: %s", exc)
            QMessageBox.warning(
                self,
                "Cannot record",
                f"{exc}\n\nTry picking a different microphone in the Audio "
                "section, then press Record again.",
            )
            self.settings_panel.set_recording(False)
            return
        self.settings_panel.set_recording(True)

    def _on_monitor_toggled(self, enabled: bool) -> None:
        """Route the microphone to the speakers while enabled."""
        if enabled and not self.audio.is_running:
            self._start_rms_only()
        try:
            self.audio.set_monitor(enabled, gain=self.settings_panel.get_gain())
        except RuntimeError as exc:
            self.settings_panel.set_record_status(str(exc))
            QMessageBox.warning(
                self,
                "Cannot start live monitor",
                f"{exc}\n\nThe output device may be in use by another application.",
            )
            # Reflect the failure on the checkbox without re-entering this slot.
            self.settings_panel.set_monitor_checked(False)
            return
        if enabled:
            self.settings_panel.set_record_status(
                "Live monitor on — you should hear yourself. Turn it off if it "
                "whistles (feedback)."
            )
        else:
            self.settings_panel.set_record_status("Live monitor off.")

    def _on_record_gain_changed(self, gain: float) -> None:
        self.audio.recorder.set_gain(gain)

    def _write_capture_report(self) -> Path:
        """Write the capture diagnostics next to the project.

        Reached when Crop is opened with nothing recorded. Logging is not
        configured by default, so this turns a silent failure into evidence.
        """
        from MyShittyNoteAnalyser.recorder import default_output_dir

        lines = ["MyShittyNoteAnalyser capture report", ""]
        report = self.audio.diagnostics()
        for key, value in report.items():
            lines.append(f"{key:20s} {value}")
        lines.append("")
        lines.append("selected device label:")
        lines.append(f"  {self.settings_panel.get_device()}")
        lines.append("")

        # Name the likely cause, because "stream open but silent" is the one
        # symptom that looks exactly like a muted microphone.
        blocks = report.get("blocks_captured", 0)
        level = report.get("recorded_ac_peak", 0.0)
        if blocks and level < 1e-4:
            lines.append("diagnosis: the stream opened and delivered silence.")
            lines.append("  Neither the device nor the app failed -- something")
            lines.append("  upstream is withholding the audio. In order of")
            lines.append("  likelihood:")
            lines.append("    1. security software blocking microphone access")
            lines.append("       (Kaspersky and similar keep a per-application")
            lines.append("       allow-list; check its reports for a blocked")
            lines.append("       'microphone access' event naming this process)")
            lines.append("    2. Windows microphone muted for this app")
            lines.append("       (Settings > Privacy & security > Microphone)")
            lines.append("    3. a physical mute switch on the headset or cable")
            lines.append("")
        elif not blocks:
            lines.append("diagnosis: the capture callback never ran. The audio")
            lines.append("  stream did not start -- check the device exists and")
            lines.append("  is not exclusively held by another application.")
            lines.append("")

        lines.append("recent recording events (oldest first):")
        for event in self.audio.recorder.events():
            lines.append(f"  {event}")
        try:
            path = default_output_dir().parent / "capture_report.txt"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("\n".join(lines), encoding="utf-8")
            return path
        except Exception as exc:  # never let diagnostics break the UI
            _logger.error("Could not write capture report: %s", exc)
            return Path("(could not write report)")

    def _check_microphone(self) -> None:
        """Probe every candidate input and switch to one that captures sound.

        The current stream is stopped first: probing opens its own stream, and
        a device already held by the main stream cannot be opened again.
        """
        was_full = self.audio.full_analysis_active
        was_running = self.audio.is_running
        self.audio.stop_stream()
        self.settings_panel.set_button_text("▶  Start")
        self.settings_panel.set_recording(False)
        self.settings_panel.set_check_mic_busy(True)
        self.settings_panel.set_record_status("Testing input devices…")
        QApplication.processEvents()

        found: tuple[int, str] | None = None
        try:
            found = self.audio.find_working_device()
        except Exception as exc:
            _logger.error("Microphone check failed: %s", exc, exc_info=True)
        finally:
            self.settings_panel.set_check_mic_busy(False)

        if found is None:
            self.settings_panel.set_record_status(
                "No device captured any signal — check the microphone is "
                "plugged in, unmuted, and allowed in Windows privacy settings."
            )
            QMessageBox.warning(
                self,
                "No working microphone found",
                "None of the input devices captured a signal.\n\n"
                "Check that:\n"
                "• the microphone is not muted (many headsets have a physical "
                "mute button or a mute switch on the cable),\n"
                "• Windows Settings → Privacy & security → Microphone allows "
                "desktop apps,\n"
                "• Windows Sound settings show the input level moving.",
            )
        else:
            index, label = found
            self.settings_panel.set_device(label)
            self.audio.sample_rate = self.audio.query_sample_rate(index)
            self.settings_panel.set_sample_rate(self.audio.sample_rate)
            self.settings_panel.set_record_status(
                f"Using {label} — it captured a signal."
            )
            _logger.info("Switched to input device %r (index %s)", label, index)

        # Put the stream back the way it was, on the (possibly new) device.
        if was_running:
            self._start_rms_only()
            if was_full:
                self.audio.enable_full_analysis()
                self.settings_panel.set_button_text("⏹  Stop")

    def _open_crop_dialog(self) -> None:
        if not self.audio.recorder.has_audio():
            # Write the capture state somewhere it can actually be inspected:
            # logging is not configured by default, so a silent failure here
            # would otherwise leave no trace at all.
            report = self._write_capture_report()
            _logger.warning("Crop opened with nothing recorded; report at %s", report)
            QMessageBox.information(
                self,
                "Nothing recorded",
                "Press Record, capture something, then Stop rec before cropping."
                f"\n\nA diagnostic report was written to:\n{report}",
            )
            return
        if self.audio.is_recording:
            self.audio.stop_recording()
            self.settings_panel.set_recording(False)

        # Non-modal: recording and analysis keep running while cropping.
        if self.crop_dialog is not None:
            self.crop_dialog.close()
        self.crop_dialog = CropDialog(self.audio.recorder, self)
        self.crop_dialog.finished.connect(self._on_crop_dialog_closed)
        self.crop_dialog.show()

    def _on_crop_dialog_closed(self, _result: int) -> None:
        self.crop_dialog = None
        # Re-enable the Crop button and refresh the status line.
        self.settings_panel.set_recording(self.audio.is_recording)

    # ── shutdown ─────────────────────────────────────────────────

    def closeEvent(self, event):
        if self.crop_dialog is not None:
            self.crop_dialog.close()
            self.crop_dialog = None
        self.audio.stop_stream()
        event.accept()
