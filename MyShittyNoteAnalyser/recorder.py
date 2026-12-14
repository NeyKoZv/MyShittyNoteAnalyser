"""Recording buffer, crop maths, and WAV/MP3 export.

The :class:`Recorder` accumulates the audio chunks delivered by the capture
stream and can crop them to a start/end position before writing a file. All
audio is held in memory as ``float32`` with shape ``(frames, channels)``.

WAV export uses only the standard library. MP3 export is optional and is
reported as unavailable when no encoder can be found on this machine — see
:func:`mp3_encoder`.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import threading
import wave
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

_logger = logging.getLogger(__name__)

DEFAULT_SAMPLE_RATE = 44100

# Guard rail so a forgotten recording cannot exhaust memory: ~30 minutes of
# stereo audio at 44.1 kHz (float32) is roughly 640 MB, so cap well below that.
MAX_RECORDING_FRAMES = DEFAULT_SAMPLE_RATE * 60 * 30

# ── gain ────────────────────────────────────────────────────────────
# Applied to the stored audio on read (never baked into the buffer), so the
# capture stays lossless and the level can be adjusted afterwards.
GAIN_MIN = 1.0
GAIN_MAX = 20.0  # about +26 dB; beyond this only the noise floor grows
DEFAULT_GAIN = 1.0

# Peak a quiet take is lifted to by auto-normalisation: about -6 dBFS, which
# leaves headroom while making the result clearly audible.
AUTO_NORMALIZE_TARGET = 0.5
# Takes quieter than this are candidates for auto-normalisation.
AUTO_NORMALIZE_THRESHOLD = 0.05
# Auto-normalisation never amplifies beyond this, so room noise is not blown up
# into a wall of hiss.
AUTO_NORMALIZE_MAX_GAIN = 12.0

# Directories to search for an MP3 encoder executable.
_FFMPEG_NAMES = ("ffmpeg", "avconv")


# ── encoding capability ─────────────────────────────────────────────


@dataclass(frozen=True)
class Mp3Encoder:
    """How MP3 export can be performed on this machine."""

    kind: str  # "lameenc", "pydub", or "ffmpeg"
    detail: str


def _importable(module: str) -> bool:
    try:
        __import__(module)
    except Exception:
        return False
    return True


def mp3_encoder() -> Mp3Encoder | None:
    """Return the available MP3 encoder, or ``None`` when there is none.

    Checked in order of preference: ``lameenc`` (small and dependency-free),
    ``pydub`` (needs an ffmpeg binary at runtime), then a plain ``ffmpeg``
    executable. Callers are expected to hide or disable MP3 export when this
    returns ``None`` rather than failing at save time.
    """
    if _importable("lameenc"):
        return Mp3Encoder("lameenc", "lameenc python package")
    if _importable("pydub"):
        for name in _FFMPEG_NAMES:
            path = shutil.which(name)
            if path:
                return Mp3Encoder("pydub", f"pydub + {path}")
        _logger.debug("pydub is installed but no ffmpeg binary was found")
        return None
    for name in _FFMPEG_NAMES:
        path = shutil.which(name)
        if path:
            return Mp3Encoder("ffmpeg", path)
    return None


def mp3_availability() -> bool:
    """Whether MP3 export is possible right now."""
    return mp3_encoder() is not None


# ── helpers ─────────────────────────────────────────────────────────


def to_float_2d(audio: np.ndarray) -> np.ndarray:
    """Normalise audio to a 2-D ``(frames, channels)`` float32 array.

    Always copies. The audio callback passes PortAudio's own ``indata`` buffer,
    which is only valid for the duration of that callback and is reused for the
    next one — storing it without a copy left every recorded chunk holding the
    final block, so a recording replayed as a short buzzing loop.
    """
    arr = np.array(audio, dtype=np.float32, copy=True)
    if arr.ndim == 1:
        return arr.reshape(-1, 1)
    if arr.ndim == 2:
        return arr
    raise ValueError(f"expected 1-D or 2-D audio, got shape {arr.shape}")


def to_int16(audio: np.ndarray) -> np.ndarray:
    """Convert float audio in ``[-1, 1]`` to clipped int16 samples."""
    return (np.clip(audio, -1.0, 1.0) * 32767.0).astype(np.int16)


def default_output_dir() -> Path:
    """Default folder for recordings: ``recordings/`` beside the project.

    ``__file__`` lives in ``<root>/MyShittyNoteAnalyser/``, so the project
    root is its parent. A frozen/installed layout just falls back to the
    current working directory.
    """
    root = Path(__file__).resolve().parent
    if root.name == "MyShittyNoteAnalyser":
        root = root.parent
    return root / "recordings"


def default_filename(sample_rate: int, channels: int) -> str:
    """Timestamped filename for a new recording."""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return f"recording_{stamp}_{sample_rate}Hz_{channels}ch.wav"


# ── recorder ────────────────────────────────────────────────────────


class Recorder:
    """Accumulates captured audio and crops it to a start/end position.

    Thread safety: :meth:`append` is called from the PortAudio callback thread
    while the GUI thread reads frames or performs a crop, so both paths take
    ``_lock``. The lock is only ever held for a buffer append/slice, never
    across I/O or playback.
    """

    def __init__(self) -> None:
        self._chunks: list[np.ndarray] = []
        self._frames: int = 0
        self._lock = threading.Lock()
        self._recording = False
        self._sample_rate = DEFAULT_SAMPLE_RATE
        self._peak = 0.0
        self._gain = DEFAULT_GAIN
        self.channels = 1
        self.truncated = False
        # Running per-channel statistics, kept incremental so the level readouts
        # stay O(1) even for a long recording. raw_ac_peak is derived exactly
        # from these: max|x - mean| is reached at either the min or the max.
        self._chan_sum = np.zeros(1, dtype=np.float64)
        self._chan_min = np.full(1, np.inf, dtype=np.float64)
        self._chan_max = np.full(1, -np.inf, dtype=np.float64)
        # Small rolling log of lifecycle events, surfaced in the capture report
        # written when Crop is opened with nothing recorded.
        self._events: deque[str] = deque(maxlen=40)

    def _log_event(self, message: str) -> None:
        self._events.append(f"{datetime.now().strftime('%H:%M:%S.%f')[:-3]}  {message}")

    def events(self) -> list[str]:
        """Recent lifecycle events, oldest first."""
        return list(self._events)

    # ── state ───────────────────────────────────────────────────────

    @property
    def is_recording(self) -> bool:
        return self._recording

    @property
    def sample_rate(self) -> int:
        return self._sample_rate

    @property
    def frame_count(self) -> int:
        with self._lock:
            return self._frames

    def has_audio(self) -> bool:
        return self.frame_count > 0

    def peak(self) -> float:
        """Highest absolute sample as played/exported, including gain.

        Clamped to 1.0 because gain is applied with clipping — this reports what
        actually reaches the output, not an unrealisable value. Note it includes
        any DC bias, so a constant capture still reports a high peak; use
        :meth:`ac_peak` to judge whether there is a real signal.
        """
        return min(1.0, self._peak * self._gain)

    def ac_peak(self) -> float:
        """Largest deviation from the mean, with gain applied.

        A capture with a DC bias (muted or misbehaving microphone input) has a
        large :meth:`peak` but a near-zero AC peak.
        """
        return min(1.0, self.raw_ac_peak() * self._gain)

    def raw_ac_peak(self) -> float:
        """Largest deviation from the mean before gain is applied.

        Derived from the running per-channel min/max/sum, so it is O(1) even
        for a long recording — the naive version rescanned the whole buffer on
        every status refresh (32 ms at 3 minutes, growing with the take).
        """
        with self._lock:
            if self._frames == 0:
                return 0.0
            means = self._chan_sum / self._frames
            deviations = np.maximum(self._chan_max - means, means - self._chan_min)
            return float(np.max(deviations)) if deviations.size else 0.0

    def mean_level(self) -> float:
        """Mean sample value averaged over channels (the DC bias).

        O(1): the running per-channel sums are kept as blocks arrive, because
        this is polled at UI refresh rate and rescanning the whole recording
        each time grew more expensive the longer the take.
        """
        with self._lock:
            if self._frames == 0 or self.channels <= 0:
                return 0.0
            return float(self._chan_sum.sum() / (self._frames * self.channels))

    def duration(self) -> float:
        """Recorded length in seconds."""
        if self._sample_rate <= 0:
            return 0.0
        return self.frame_count / self._sample_rate

    # ── capture ─────────────────────────────────────────────────────

    def start(self, sample_rate: int, channels: int) -> None:
        """Begin a new recording, discarding anything previously captured."""
        channels = max(1, int(channels))
        with self._lock:
            self._chunks = []
            self._frames = 0
            self.truncated = False
            self._peak = 0.0
            self._chan_sum = np.zeros(channels, dtype=np.float64)
            self._chan_min = np.full(channels, np.inf, dtype=np.float64)
            self._chan_max = np.full(channels, -np.inf, dtype=np.float64)
            self._sample_rate = int(sample_rate)
            self.channels = channels
            self._recording = True
        self._log_event(f"start(sr={sample_rate}, ch={channels})")

    def stop(self) -> None:
        """Stop capturing. The captured audio is kept for cropping/export."""
        self._recording = False
        self._log_event(f"stop() frames={self._frames} peak={self._peak:.6f}")
        if self.truncated:
            _logger.warning(
                "Recording stopped at the %.0f minute limit; later audio was dropped",
                MAX_RECORDING_FRAMES / self._sample_rate / 60,
            )

    def append(self, audio: np.ndarray) -> None:
        """Append a captured chunk. Called from the audio callback thread."""
        if not self._recording:
            return
        chunk = to_float_2d(audio)
        with self._lock:
            if self._chunks == [] and self._frames == 0:
                self._log_event(
                    f"first block received: shape={chunk.shape} dtype={chunk.dtype} "
                    f"max={float(np.max(np.abs(chunk))) if chunk.size else 0.0:.6f}"
                )
            remaining = MAX_RECORDING_FRAMES - self._frames
            if remaining <= 0:
                self.truncated = True
                return
            if chunk.shape[0] > remaining:
                # Keep only what still fits so the cap is never exceeded.
                chunk = chunk[:remaining]
                self.truncated = True
            self._append_locked(chunk)
            self.channels = chunk.shape[1]

    def _append_locked(self, chunk: np.ndarray) -> None:
        """Append an already-normalised chunk. Caller must hold ``_lock``."""
        self._chunks.append(chunk)
        self._frames += chunk.shape[0]
        if chunk.shape[1] != self._chan_sum.shape[0]:
            # The channel layout changed mid-take (a device switch); restart the
            # running statistics rather than mixing incompatible shapes.
            n = chunk.shape[1]
            self._chan_sum = np.zeros(n, dtype=np.float64)
            self._chan_min = np.full(n, np.inf, dtype=np.float64)
            self._chan_max = np.full(n, -np.inf, dtype=np.float64)
        if chunk.size:
            self._chan_sum += chunk.sum(axis=0, dtype=np.float64)
            self._chan_min = np.minimum(self._chan_min, chunk.min(axis=0))
            self._chan_max = np.maximum(self._chan_max, chunk.max(axis=0))
            self._peak = max(self._peak, float(np.max(np.abs(chunk))))

    def frames(self) -> np.ndarray:
        """The recorded audio as ``(frames, channels)``, with gain applied.

        This is what gets displayed, played and exported. The stored buffer is
        never amplified in place, so raising or lowering the gain afterwards is
        lossless and reversible.
        """
        with self._lock:
            return self._apply_gain(self._frames_snapshot())

    def raw_frames(self) -> np.ndarray:
        """The unmodified capture, without gain."""
        with self._lock:
            return self._frames_snapshot()

    def _apply_gain(self, audio: np.ndarray) -> np.ndarray:
        """Apply the current gain. Caller must hold ``_lock``."""
        if self._gain == 1.0 or audio.size == 0:
            return audio
        return np.clip(audio * self._gain, -1.0, 1.0)

    @property
    def gain(self) -> float:
        """Current amplification applied on read."""
        return self._gain

    def set_gain(self, gain: float) -> None:
        """Set the read-time amplification, clamped to the allowed range."""
        self._gain = float(min(GAIN_MAX, max(GAIN_MIN, gain)))

    def normalize(self, target: float = AUTO_NORMALIZE_TARGET) -> tuple[float, bool]:
        """Raise the gain so the waveform peaks at *target*.

        Returns ``(gain, reached_target)``. Computed from the *unamplified*
        level, so pressing Normalize twice yields the same result as pressing it
        once rather than undoing itself. Uses the AC peak, so a DC bias cannot
        make a quiet capture look loud.
        """
        level = self.raw_ac_peak()
        if level <= 1e-6:
            return self._gain, False
        self.set_gain(target / level)
        return self._gain, self.raw_ac_peak() * self._gain >= target * 0.95

    def auto_normalize(self) -> float:
        """Lift a quiet take to an audible level, leaving normal ones alone.

        Deliberately capped: amplifying a very quiet capture only makes the
        room noise louder, so past a point it is better to fix the input level.
        """
        level = self.raw_ac_peak()
        if level <= 1e-6 or level >= AUTO_NORMALIZE_THRESHOLD:
            return self._gain
        self.set_gain(min(AUTO_NORMALIZE_MAX_GAIN, AUTO_NORMALIZE_TARGET / level))
        self._log_event(
            f"auto_normalize: raw_ac_peak={level:.6f} -> gain={self._gain:.2f}x"
        )
        return self._gain

    def _frames_snapshot(self) -> np.ndarray:
        """Concatenate the recorded chunks. Caller must hold ``_lock``."""
        if not self._chunks:
            return np.zeros((0, self.channels), dtype=np.float32)
        if len(self._chunks) == 1:
            return self._chunks[0].copy()
        return np.concatenate(self._chunks, axis=0)

    # ── cropping ────────────────────────────────────────────────────

    def crop(self, start_seconds: float, end_seconds: float) -> int:
        """Keep only ``[start_seconds, end_seconds)`` and return frames kept.

        Raises ``ValueError`` when the range is empty or inverted, so the UI
        can report a clear message instead of silently writing a 0-frame file.
        """
        with self._lock:
            audio = self._frames_snapshot()
            total = self._frames
            start = int(round(max(0.0, start_seconds) * self._sample_rate))
            end = int(round(end_seconds * self._sample_rate))
            start = max(0, min(start, total))
            end = max(0, min(end, total))
            if end <= start:
                raise ValueError(
                    "The crop range is empty — move the start before the end."
                )
            cropped = audio[start:end]
            self._chunks = [cropped]
            self._frames = cropped.shape[0]
            # Recompute the running statistics from the retained audio: the
            # loudest or most biased part may be exactly what was cropped away.
            self._chan_sum = cropped.sum(axis=0, dtype=np.float64)
            self._chan_min = cropped.min(axis=0).astype(np.float64)
            self._chan_max = cropped.max(axis=0).astype(np.float64)
            self._peak = float(np.max(np.abs(cropped))) if cropped.size else 0.0
            return self._frames

    # ── writing ─────────────────────────────────────────────────────

    def write_wav(self, path: str | Path, sample_rate: int | None = None) -> Path:
        """Write the recording to a 16-bit PCM WAV file."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        rate = int(sample_rate or self._sample_rate)
        audio = self.frames()
        if audio.size == 0:
            raise ValueError("Nothing to save — the recording is empty.")
        channels = audio.shape[1]
        interleaved = to_int16(audio).reshape(-1)

        # wave needs a real file object for correct header patching on close.
        with open(target, "wb") as handle, wave.open(handle, "wb") as wav:
            wav.setnchannels(channels)
            wav.setsampwidth(2)  # 16-bit
            wav.setframerate(rate)
            wav.writeframes(interleaved.tobytes())
        _logger.info("Wrote %s (%.1f s)", target, len(audio) / rate)
        return target

    def write_mp3(
        self,
        path: str | Path,
        sample_rate: int | None = None,
        bitrate_kbps: int = 192,
    ) -> Path:
        """Write the recording to MP3 using whichever encoder is available."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        encoder = mp3_encoder()
        if encoder is None:
            raise RuntimeError(
                "No MP3 encoder is available. Install the 'lameenc' package "
                "(pip install lameenc) or put ffmpeg on your PATH."
            )
        rate = int(sample_rate or self._sample_rate)
        audio = self.frames()
        if audio.size == 0:
            raise ValueError("Nothing to save — the recording is empty.")
        pcm16 = to_int16(audio)

        if encoder.kind == "lameenc":
            self._write_mp3_lameenc(pcm16, rate, bitrate_kbps, target)
        elif encoder.kind == "pydub":
            self._write_mp3_pydub(pcm16, rate, bitrate_kbps, target)
        else:
            self._write_mp3_ffmpeg(pcm16, rate, bitrate_kbps, target)
        _logger.info("Wrote %s via %s", target, encoder.detail)
        return target

    def save(self, path: str | Path) -> Path:
        """Write to *path*, choosing the encoder from the file extension."""
        if str(path).lower().endswith(".mp3"):
            return self.write_mp3(path)
        return self.write_wav(path)

    # ── encoder back-ends ───────────────────────────────────────────

    @staticmethod
    def _write_mp3_lameenc(
        pcm16: np.ndarray, rate: int, bitrate_kbps: int, target: Path
    ) -> None:
        import lameenc

        encoder = lameenc.Encoder()
        encoder.set_bit_rate(bitrate_kbps)
        encoder.set_in_sample_rate(rate)
        encoder.set_channels(pcm16.shape[1])
        encoder.set_quality(2)
        data = encoder.encode(pcm16.tobytes())
        data += encoder.flush()
        target.write_bytes(bytes(data))

    @staticmethod
    def _write_mp3_pydub(
        pcm16: np.ndarray, rate: int, bitrate_kbps: int, target: Path
    ) -> None:
        from pydub import AudioSegment

        segment = AudioSegment(
            pcm16.tobytes(),
            frame_rate=rate,
            sample_width=2,
            channels=pcm16.shape[1],
        )
        segment.export(str(target), format="mp3", bitrate=f"{bitrate_kbps}k")

    @staticmethod
    def _write_mp3_ffmpeg(
        pcm16: np.ndarray, rate: int, bitrate_kbps: int, target: Path
    ) -> None:
        exe = shutil.which("ffmpeg") or shutil.which("avconv")
        if not exe:
            raise RuntimeError("ffmpeg disappeared from PATH")
        channels = pcm16.shape[1]
        command = [
            exe,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "s16le",
            "-ar",
            str(rate),
            "-ac",
            str(channels),
            "-i",
            "pipe:0",
            "-b:a",
            f"{bitrate_kbps}k",
            str(target),
        ]
        result = subprocess.run(command, input=pcm16.tobytes(), capture_output=True)
        if result.returncode != 0:
            raise RuntimeError(
                f"ffmpeg failed ({result.returncode}): "
                f"{result.stderr.decode('utf-8', 'replace').strip()}"
            )
