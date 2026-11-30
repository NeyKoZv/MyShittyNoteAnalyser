import logging
import math
from typing import Any

import numpy as np

_logger = logging.getLogger(__name__)

_aubio_pitch_cache: dict[tuple[int, int], Any] = {}


def _get_aubio_pitch(block_size: int, sample_rate: int) -> Any:
    """Get or create a cached aubio pitch object for the given parameters."""
    key = (block_size, int(sample_rate))
    if key not in _aubio_pitch_cache:
        import aubio

        pitch_o = aubio.pitch("default", block_size, block_size, int(sample_rate))
        pitch_o.set_unit("Hz")
        pitch_o.set_tolerance(0.8)
        _aubio_pitch_cache[key] = pitch_o
    return _aubio_pitch_cache[key]


def detect_pitch(
    audio: np.ndarray, sample_rate: int, block_size: int, use_aubio: bool = True
) -> float | None:
    """Return the detected frequency in Hz, or ``None`` when unvoiced.

    Uses aubio when *use_aubio* is set and the package is importable,
    otherwise falls back to autocorrelation.
    """
    if use_aubio:
        try:
            import aubio

            pitch_o = _get_aubio_pitch(block_size, sample_rate)
            # aubio rejects any frame whose length differs from the size the
            # pitch object was created with, and PortAudio may hand us a
            # different number of frames than requested — so normalise to
            # exactly block_size, preferring the most recent samples.
            frame = np.asarray(audio, dtype=np.float64).reshape(-1)
            if len(frame) > block_size:
                frame = frame[-block_size:]
            elif len(frame) < block_size:
                frame = np.pad(frame, (block_size - len(frame), 0))
            freq = float(pitch_o(aubio.fvec(frame))[0])
        except ImportError:
            pass  # aubio not installed — fall through to autocorrelation
        except Exception as e:
            # Other errors — fall back to autocorrelation
            _logger.warning("aubio error: %s, falling back to autocorrelation", e)
        else:
            # aubio reports 0.0 Hz for unvoiced frames
            return freq if freq > 0 else None

    # ------------------------------------------------------------------
    # Autocorrelation pitch detection (fallback)
    # ------------------------------------------------------------------
    # 1. Remove DC offset (subtract mean)
    audio = audio - np.mean(audio)
    if not np.all(np.isfinite(audio)):
        return None

    # 2. Autocorrelation via FFT (Wiener-Khinchin), keeping non-negative lags.
    #    Deliberately not np.correlate: that path segfaults the interpreter on
    #    this numpy build (1.26.4) for float64 inputs of >= ~4096 samples.
    n = len(audio)
    spectrum = np.fft.rfft(audio, n=2 * n)
    corr = np.fft.irfft(spectrum * np.conjugate(spectrum), n=2 * n)[:n]

    # 3. Reject frames with no usable signal. Without this, a constant
    #    (all-zero) frame makes argmax return the first lag, which would be
    #    reported as a real ~800 Hz pitch.
    energy = corr[0]
    if energy <= 1e-12:
        return None

    # 4. Search the plausible lag range (~80-1000 Hz). The upper bound must
    #    clear the app's top note (B5 ~= 988 Hz); a lower one would truncate
    #    the true peak and report these notes an octave too low.
    min_lag = max(1, int(sample_rate / 1000))  # shortest expected period
    max_lag = min(int(sample_rate / 80), len(corr) - 1)  # longest expected period
    if min_lag >= max_lag:
        return None

    # Normalised correlation: ~1.0 for a periodic signal, low for noise.
    peak_idx = int(np.argmax(corr[min_lag:max_lag])) + min_lag
    if corr[peak_idx] / energy < 0.5:
        return None

    # 5. Parabolic interpolation around the peak for sub-sample accuracy
    if peak_idx == 0 or peak_idx == len(corr) - 1:
        lag = float(peak_idx)
    else:
        y0, y1, y2 = corr[peak_idx - 1], corr[peak_idx], corr[peak_idx + 1]
        denom = y0 - 2 * y1 + y2
        if abs(denom) > 1e-12:
            offset = 0.5 * (y0 - y2) / denom
            lag = peak_idx + offset
        else:
            lag = float(peak_idx)

    if lag <= 0:
        return None

    # 6. Convert lag (samples) to frequency (Hz)
    freq = sample_rate / lag
    return freq if 80 < freq < 1000 else None


def freq_to_midi(freq: float) -> float | None:
    """Convert a frequency in Hz to a (fractional) MIDI note number."""
    if freq <= 0:
        return None
    return 69 + 12 * math.log2(freq / 440.0)
