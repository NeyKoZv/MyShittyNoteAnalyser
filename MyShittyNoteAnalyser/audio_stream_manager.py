"""
Audio stream manager — owns the sounddevice InputStream lifecycle,
background processing thread, GUI coalescing, and note history.

Extracted from gui.py as part of Phase 3 refactoring.
"""

import contextlib
import logging
import math
import queue
import threading
import time
from collections import deque

import numpy as np
import sounddevice as sd
from PyQt6.QtCore import QObject, pyqtSignal

from MyShittyNoteAnalyser.app_state import AppState, validate_transition
from MyShittyNoteAnalyser.constants import (
    DEFAULT_BLOCK_SIZE,
    DEFAULT_SAMPLE_RATE,
    INSTRUMENTS,
    NOISE_THRESHOLD_DB_DEFAULT,
    NOTE_HISTORY_MAXLEN,
)
from MyShittyNoteAnalyser.pitch_detector import detect_pitch, freq_to_midi
from MyShittyNoteAnalyser.recorder import Recorder
from MyShittyNoteAnalyser.types import NoteHistoryEntry

_logger = logging.getLogger(__name__)


class AudioStreamManager(QObject):
    """Manages audio capture, pitch detection, and GUI coalescing.

    Inherits from QObject and uses a pyqtSignal for cross-thread
    dispatch from the processing thread to the main event loop.

    The manager does NOT know about UI panels. It communicates results
    via callbacks set by the controller:

        manager.on_rms = fn(rms: float)
        manager.on_pitch = fn(midi: float | None, cents: float | None)
        manager.on_history_updated = fn(history: list)
        manager.on_error = fn(msg: str)
    """

    # Signal for cross-thread dispatch from daemon thread → main loop
    _update_ready = pyqtSignal()

    def __init__(self):
        super().__init__()
        self._update_ready.connect(self._perform_gui_update)
        # ── audio parameters ────────────────────────────────────
        self.sample_rate: int = DEFAULT_SAMPLE_RATE
        self.current_block_size: int = DEFAULT_BLOCK_SIZE

        # ── state ───────────────────────────────────────────────
        self.state: AppState = AppState.IDLE
        self.is_running: bool = False
        self._full_analysis: bool = False
        # Bounded on purpose: the audio callback must never block, and an
        # unbounded queue would grow without limit if pitch detection falls
        # behind. Analysis blocks are droppable; recorded audio is not, and the
        # recorder is fed before this queue.
        self.audio_queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=32)
        self.stream: sd.InputStream | None = None
        self.processing_thread: threading.Thread | None = None

        # ── pitch detection settings (updated externally) ──────
        self.noise_threshold: float = float(NOISE_THRESHOLD_DB_DEFAULT)
        self.instrument_name: str = "Concert (C)"
        self.use_aubio: bool = True
        self.continue_on_silence: bool = False

        # Thread-safe note history
        self.note_history: deque[NoteHistoryEntry] = deque(maxlen=NOTE_HISTORY_MAXLEN)
        self._history_lock = threading.Lock()

        # GUI coalescing — lock protects update_pending + pending_* values
        # so that the audio thread and main thread never race on reads/writes.
        self._coalesce_lock = threading.Lock()
        self.update_pending: bool = False
        self.pending_midi: float | None = None
        self.pending_cents: float | None = None
        self.pending_rms: float | None = None

        # Device name → index lookup
        self._device_name_to_index: dict[str, int] = {}

        # ── recording ───────────────────────────────────────────
        self.recorder = Recorder()

        # ── live monitoring ─────────────────────────────────────
        self._monitoring = False
        self._monitor_gain = 3.0
        self._monitor_stream: sd.OutputStream | None = None
        self._monitor_queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=8)

        # ── capture diagnostics ─────────────────────────────────
        self.blocks_captured: int = 0
        self.callback_errors: int = 0
        self.analysis_dropped: int = 0
        self._current_device_index: int | None = None

        # ── callbacks (set by controller) ───────────────────────
        self.on_rms = None  # fn(rms: float)
        self.on_pitch = None  # fn(midi: float | None, cents: float | None)
        self.on_history_updated = None  # fn(history: list)
        self.on_error = None  # fn(msg: str)

    # ── device management ───────────────────────────────────────

    @staticmethod
    def _is_passthrough(name: str) -> bool:
        """True for Windows "sound mapper" entries.

        These are routing pseudo-devices, not microphones. They clutter the
        list and, when picked, capture through whatever Windows happens to map
        — which is how a silent input can be selected while a working
        microphone sits right below it in the list.
        """
        lowered = name.lower()
        return "mapper" in lowered or "mappeur" in lowered

    def enumerate_devices(self) -> list[str]:
        """Input device labels for the dropdown, best candidate first.

        Real microphones come before loopback/headset entries, the system
        default input is listed first, and the Windows sound mapper is dropped.
        The Windows audio API is included in the label because the same
        physical microphone appears once per API with very different capture
        behaviour, so the choice is otherwise impossible to tell apart.
        """
        devices = sd.query_devices()
        apis = sd.query_hostapis()
        try:
            default_input = sd.default.device[0]
        except Exception:
            default_input = None

        self._device_name_to_index.clear()
        entries: list[tuple[int, str]] = []
        for i, dev in enumerate(devices):
            if dev["max_input_channels"] <= 0:
                continue
            name = dev["name"]
            if self._is_passthrough(name):
                _logger.debug("Skipping passthrough device %r", name)
                continue
            api_name = apis[dev["hostapi"]]["name"]
            # "Windows WASAPI" -> "WASAPI"
            short_api = api_name.replace("Windows ", "")
            label = f"{name}  [{short_api}]"
            if label in self._device_name_to_index:
                # Same name and API: never overwrite an existing mapping, or a
                # stale index would silently point at the wrong device.
                continue
            self._device_name_to_index[label] = i
            # Rank: the system default first, then real capture devices, and
            # headphone/loopback style endpoints last.
            is_loopback = "casque" in name.lower() or "headphone" in name.lower()
            rank = 0 if i == default_input else (2 if is_loopback else 1)
            entries.append((rank, label))

        entries.sort(key=lambda item: item[0])
        return [label for _, label in entries]

    def get_device_index(self, selected_name: str | None = None) -> int:
        """Resolve a device name to an index. Falls back to system default."""
        if selected_name is not None:
            idx = self._device_name_to_index.get(selected_name)
            if idx is not None:
                return idx
        device = sd.default.device
        return device[0] if isinstance(device, tuple) else device

    def probe_device(self, device_idx: int, duration: float = 0.6) -> float:
        """Measure the waveform level of *device_idx*; returns the AC peak.

        Used to tell a working microphone from a silent one. Opens its own
        short stream, so it must not be called while the main stream is open on
        the same device.
        """
        import numpy as np  # local: keeps module import light

        collected: list[np.ndarray] = []

        def callback(indata, frames, time_info, status) -> None:
            collected.append(indata.copy())

        try:
            with sd.InputStream(
                device=device_idx,
                channels=1,
                samplerate=self.sample_rate,
                blocksize=DEFAULT_BLOCK_SIZE,
                callback=callback,
            ):
                time.sleep(duration)
        except Exception as exc:
            _logger.warning("Probe of device %s failed: %s", device_idx, exc)
            return -1.0
        if not collected:
            return -1.0
        audio = np.concatenate(collected, axis=0).astype(np.float64).reshape(-1)
        if audio.size == 0:
            return 0.0
        return float(np.max(np.abs(audio - audio.mean())))

    def find_working_device(self) -> tuple[int, str] | None:
        """Probe every candidate and return the first that captures a signal.

        Returns ``(index, label)`` or ``None`` when every candidate is silent —
        which means the problem is the microphone or Windows, not the choice.
        """
        candidates = list(self._device_name_to_index.items())
        for label, index in candidates:
            level = self.probe_device(index)
            if level > 0.005:
                _logger.info("Device %r captured level %.4f", label, level)
                return index, label
            _logger.debug("Device %r measured %.4f (too quiet)", label, level)
        return None

    def query_sample_rate(self, device_idx: int) -> int:
        """Get the default sample rate for a device."""
        try:
            dev_info = sd.query_devices(device_idx)
            return int(dev_info.get("default_samplerate", DEFAULT_SAMPLE_RATE))
        except Exception:
            return DEFAULT_SAMPLE_RATE

    # ── stream lifecycle ────────────────────────────────────────

    def start_stream(self, device_idx: int, block_size: int, sample_rate: int) -> None:
        """Start RMS-only streaming (no pitch detection)."""
        if self.is_running:
            return

        validate_transition(self.state, AppState.RMS_ONLY)

        self.sample_rate = sample_rate
        self.current_block_size = block_size
        self._current_device_index = device_idx
        self.blocks_captured = 0
        self.callback_errors = 0

        try:
            self.stream = sd.InputStream(
                device=device_idx,
                channels=1,
                samplerate=sample_rate,
                blocksize=block_size,
                callback=self._audio_callback,
            )
            self.stream.start()
            self.is_running = True
            self.state = AppState.RMS_ONLY
            self.processing_thread = threading.Thread(
                target=self._process_audio, daemon=True
            )
            self.processing_thread.start()
        except Exception as e:
            # The stream object exists as soon as the constructor succeeds, so a
            # failed start would otherwise leak the device handle and leave the
            # manager pointing at a dead stream.
            self._close_stream()
            self.state = AppState.IDLE
            if self.on_error:
                self.on_error(str(e))
            raise

    def _close_stream(self) -> None:
        """Close and forget the input stream, if there is one."""
        stream = self.stream
        self.stream = None
        if stream is not None:
            with contextlib.suppress(Exception):
                stream.stop()
            with contextlib.suppress(Exception):
                stream.close()

    def stop_stream(self) -> None:
        """Stop the audio stream and processing thread.

        Any in-progress recording is stopped but *kept*, so it can still be
        cropped and saved afterwards.
        """
        self.is_running = False
        self._full_analysis = False
        self.recorder.stop()
        self._monitoring = False
        self._close_monitor_stream()
        self.update_pending = False
        self.pending_midi = None
        self.pending_cents = None
        self.pending_rms = None
        self.state = AppState.IDLE

        self._close_stream()

        # Drain queue (break on Empty — no TOCTOU between check and get)
        while True:
            try:
                self.audio_queue.get_nowait()
            except queue.Empty:
                break

    def restart_stream(
        self, device_idx: int, block_size: int, sample_rate: int
    ) -> None:
        """Restart preserving the current analysis, recording and monitor state."""
        was_full = self._full_analysis
        was_recording = self.recorder.is_recording
        was_monitoring = self._monitoring
        monitor_gain = self._monitor_gain
        self.stop_stream()
        self.start_stream(device_idx, block_size, sample_rate)
        if was_full:
            self.enable_full_analysis()
        if was_recording:
            self.start_recording()
        if was_monitoring:
            self.set_monitor(True, gain=monitor_gain)

    def enable_full_analysis(self) -> None:
        """Enable pitch detection + history recording."""
        if self.state == AppState.FULL_ANALYSIS:
            return  # already active — idempotent
        validate_transition(self.state, AppState.FULL_ANALYSIS)
        self._full_analysis = True
        self.state = AppState.FULL_ANALYSIS

    def disable_full_analysis(self) -> None:
        """Disable pitch detection; stream keeps running RMS-only."""
        if self.state == AppState.RMS_ONLY:
            return  # already RMS-only — idempotent
        validate_transition(self.state, AppState.RMS_ONLY)
        self._full_analysis = False
        self.update_pending = False
        self.pending_midi = None
        self.pending_cents = None
        self.pending_rms = None
        self.state = AppState.RMS_ONLY

    @property
    def full_analysis_active(self) -> bool:
        return self._full_analysis

    # ── audio callback (called from PortAudio thread) ───────────

    def _audio_callback(self, indata, frames, time_info, status) -> None:
        # Counted first: if this stays at zero the input stream is not running at
        # all, which is a completely different problem from a silent microphone.
        self.blocks_captured += 1
        if status:
            _logger.warning("Audio status: %s", status)

        # Recorder first, and guarded. This used to run after the monitor and the
        # analysis queue, so any exception above it silently stopped recording
        # while live monitoring kept working — exactly the "I can hear myself but
        # the recording is empty" symptom.
        try:
            self.recorder.append(indata)
        except Exception as exc:
            self.callback_errors += 1
            _logger.error("Recording append failed: %s", exc, exc_info=True)

        if self._monitoring:
            # Hand the block to the persistent monitor stream. Never block here:
            # the queue is deliberately small and a full queue drops the block,
            # because falling behind is worse than a gap in the monitor.
            with contextlib.suppress(queue.Full):
                self._monitor_queue.put_nowait(
                    np.clip(indata * self._monitor_gain, -1.0, 1.0)
                )

        try:
            # Never block the audio thread: if analysis is behind, drop the
            # block. The display yields a frame; the recording does not.
            self.audio_queue.put_nowait(indata.copy())
        except queue.Full:
            self.analysis_dropped += 1
        except Exception as exc:
            self.callback_errors += 1
            _logger.error("Analysis queue failed: %s", exc, exc_info=True)

    def diagnostics(self) -> dict[str, object]:
        """A snapshot of the capture path, for troubleshooting."""
        return {
            "is_running": self.is_running,
            "state": self.state.value,
            "blocks_captured": self.blocks_captured,
            "callback_errors": self.callback_errors,
            "analysis_dropped": self.analysis_dropped,
            "device": self._current_device_index,
            "sample_rate": self.sample_rate,
            "block_size": self.current_block_size,
            "stream_channels": self._capture_channels,
            "monitoring": self.monitoring,
            "recording": self.recorder.is_recording,
            "recorded_frames": self.recorder.frame_count,
            "recorded_seconds": round(self.recorder.duration(), 3),
            "recorded_ac_peak": round(self.recorder.ac_peak(), 6),
            "recorded_gain": self.recorder.gain,
            "analysis_queue": self.audio_queue.qsize(),
        }

    # ── live monitoring ─────────────────────────────────────────

    def set_monitor(self, enabled: bool, gain: float = 3.0) -> None:
        """Route the microphone to the speakers so you can hear yourself live.

        The clearest way to tell "the microphone is not being heard" apart from
        "the playback is not being heard", and to hear directly how quiet the
        input is. Feedback is possible when the speakers are loud, so this is
        off by default and driven by an explicit toggle.

        Uses a persistent output stream fed from a queue rather than one
        ``sd.play()`` per captured block: the input callback runs every ~46 ms,
        and reopening an output stream that often would glitch badly.
        """
        self._monitor_gain = max(1.0, float(gain))
        if not enabled:
            self._monitoring = False
            self._close_monitor_stream()
            return

        self._close_monitor_stream()  # start from a clean, empty queue
        try:
            self._monitor_stream = sd.OutputStream(
                samplerate=self.sample_rate,
                channels=1,
                blocksize=self.current_block_size,
                callback=self._monitor_output_callback,
            )
            self._monitor_stream.start()
        except Exception as exc:
            self._monitor_stream = None
            self._monitoring = False
            _logger.error("Could not start live monitor: %s", exc)
            raise RuntimeError(f"Could not start live monitoring: {exc}") from exc
        self._monitoring = True

    def _monitor_output_callback(self, outdata, frames, time_info, status) -> None:
        """Feed the speakers from the monitor queue (called by PortAudio)."""
        try:
            block = self._monitor_queue.get_nowait()
        except queue.Empty:
            outdata.fill(0)  # underrun: silence rather than a repeat
            return
        flat = block.reshape(-1, 1)
        if len(flat) >= frames:
            outdata[:] = flat[:frames]
        else:
            outdata[: len(flat)] = flat
            outdata[len(flat) :] = 0.0

    def _close_monitor_stream(self) -> None:
        stream = self._monitor_stream
        self._monitor_stream = None
        if stream is not None:
            with contextlib.suppress(Exception):
                stream.stop()
            with contextlib.suppress(Exception):
                stream.close()
        # Drop anything still queued so monitoring never plays stale audio.
        while True:
            try:
                self._monitor_queue.get_nowait()
            except queue.Empty:
                break

    @property
    def monitoring(self) -> bool:
        return self._monitoring

    # ── recording ───────────────────────────────────────────────

    def start_recording(self) -> None:
        """Begin capturing the incoming audio.

        Raises ``RuntimeError`` when the stream is not running, because no
        callback would fire and the recording would silently stay empty.
        """
        if not self.is_running:
            raise RuntimeError(
                "The audio stream is not running, so recording would capture "
                "nothing. Start the audio first."
            )
        self.recorder.start(self.sample_rate, self._capture_channels)

    def stop_recording(self) -> None:
        self.recorder.stop()

    @property
    def is_recording(self) -> bool:
        return self.recorder.is_recording

    @property
    def _capture_channels(self) -> int:
        """Channel count of the open input stream (defaults to mono)."""
        stream = self.stream
        if stream is not None:
            try:
                return int(stream.channels)
            except Exception:
                _logger.debug("Could not read stream channel count", exc_info=True)
        return 1

    # ── background processing thread ────────────────────────────

    def _process_audio(self) -> None:
        """Main processing loop: RMS → pitch detection → GUI coalescing."""
        while self.is_running:
            try:
                data = self.audio_queue.get(timeout=0.1)
            except queue.Empty:
                continue

            try:
                audio = data.flatten()
                rms = float(np.sqrt(np.mean(audio**2)))

                # Always report RMS
                self._schedule_gui_update(rms=rms)

                if not self._full_analysis:
                    continue

                rms_db = 20.0 * math.log10(max(rms, 1e-10))
                if rms_db < self.noise_threshold:
                    if self.continue_on_silence:
                        with self._history_lock:
                            self.note_history.append(None)
                    continue

                freq = detect_pitch(
                    audio,
                    self.sample_rate,
                    self.current_block_size,
                    use_aubio=self.use_aubio,
                )
                if freq is None:
                    continue

                midi = freq_to_midi(freq)
                if midi is None:
                    continue

                offset = INSTRUMENTS.get(self.instrument_name, 0)
                midi_written = midi + offset
                midi_rounded = round(midi_written)
                cents = (midi_written - midi_rounded) * 100

                with self._history_lock:
                    self.note_history.append((midi_written, cents))

                self._schedule_gui_update(midi=midi_written, cents=cents, rms=rms)
            except Exception as e:
                # Keep the thread alive: a single malformed frame must not
                # terminate the processing loop.
                _logger.error("Audio processing error: %s", e, exc_info=True)

    # ── GUI coalescing ──────────────────────────────────────────

    def _schedule_gui_update(
        self,
        midi: float | None = None,
        cents: float | None = None,
        rms: float | None = None,
    ) -> None:
        """Coalesce rapid updates into a single Qt event-loop tick.

        The coalescing block is guarded by a threading.Lock so that the
        check-and-set of update_pending + pending_* values is atomic
        across the audio and main threads.
        """
        with self._coalesce_lock:
            if self.update_pending:
                if midi is not None:
                    self.pending_midi = midi
                if cents is not None:
                    self.pending_cents = cents
                if rms is not None:
                    self.pending_rms = rms
                return
            self.pending_midi = midi
            self.pending_cents = cents
            self.pending_rms = rms
            self.update_pending = True
        self._update_ready.emit()  # cross-thread: queues on main event loop

    def _perform_gui_update(self) -> None:
        """Deliver coalesced data to the controller via callbacks."""
        with self._coalesce_lock:
            self.update_pending = False
            midi = self.pending_midi
            cents = self.pending_cents
            rms = self.pending_rms
            self.pending_midi = None
            self.pending_cents = None
            self.pending_rms = None

        # RMS callback
        if rms is not None and self.on_rms:
            self.on_rms(rms)

        # Pitch callback (midi + cents, or None for silence)
        if self.on_pitch:
            self.on_pitch(midi, cents)

        # History callback
        if self.on_history_updated:
            with self._history_lock:
                history_copy = list(self.note_history)
            self.on_history_updated(history_copy)

    # ── history management ──────────────────────────────────────

    def clear_history(self) -> None:
        with self._history_lock:
            self.note_history.clear()
