"""Tests for pitch detection and note utility functions."""

import numpy as np
import pytest

from MyShittyNoteAnalyser.note_utils import (
    cents_to_color,
    midi_to_note_text,
    midi_to_y,
)
from MyShittyNoteAnalyser.pitch_detector import detect_pitch, freq_to_midi

try:  # aubio is an optional dependency
    import aubio  # noqa: F401

    HAS_AUBIO = True
except ImportError:
    HAS_AUBIO = False

requires_aubio = pytest.mark.skipif(not HAS_AUBIO, reason="aubio is not installed")

SAMPLE_RATE = 44100
BLOCK_SIZE = 2048


def sine_tone(freq: float, n: int = BLOCK_SIZE, amplitude: float = 0.3) -> np.ndarray:
    """A pure sine wave of *n* samples at *freq* Hz."""
    t = np.arange(n) / SAMPLE_RATE
    return (amplitude * np.sin(2 * np.pi * freq * t)).astype(np.float64)


class TestFreqToMidi:
    """Tests for freq_to_midi conversion."""

    def test_a4_is_69(self):
        assert freq_to_midi(440.0) == 69

    def test_a3_is_57(self):
        assert freq_to_midi(220.0) == 57

    def test_a5_is_81(self):
        assert freq_to_midi(880.0) == 81

    def test_zero_returns_none(self):
        assert freq_to_midi(0) is None

    def test_negative_returns_none(self):
        assert freq_to_midi(-440) is None

    def test_c4_is_60(self):
        # Equal temperament: C4 is ~261.626 Hz
        assert freq_to_midi(261.625565) == pytest.approx(60, abs=1e-6)


class TestDetectPitchAutocorrelation:
    """The numpy fallback, exercised with use_aubio=False."""

    @pytest.mark.parametrize(
        "freq",
        [
            110.0,  # A2
            165.0,  # E3 — bottom of the app's MIDI range
            262.0,  # C4
            440.0,  # A4
            659.0,  # E5
            988.0,  # B5 — top of the app's MIDI range
        ],
    )
    def test_detects_pure_tones(self, freq):
        detected = detect_pitch(
            sine_tone(freq), SAMPLE_RATE, BLOCK_SIZE, use_aubio=False
        )
        assert detected is not None
        assert detected == pytest.approx(freq, rel=0.02)

    def test_high_note_is_not_reported_an_octave_low(self):
        # The lag window must clear B5; a narrower window reported 880 Hz as 440.
        detected = detect_pitch(
            sine_tone(880.0), SAMPLE_RATE, BLOCK_SIZE, use_aubio=False
        )
        assert detected == pytest.approx(880.0, rel=0.02)

    def test_digital_silence_returns_none(self):
        # A constant frame used to be reported as a bogus ~800 Hz pitch.
        assert (
            detect_pitch(np.zeros(BLOCK_SIZE), SAMPLE_RATE, BLOCK_SIZE, False) is None
        )

    def test_dc_offset_returns_none(self):
        assert (
            detect_pitch(np.full(BLOCK_SIZE, 0.5), SAMPLE_RATE, BLOCK_SIZE, False)
            is None
        )

    def test_noise_returns_none(self):
        rng = np.random.default_rng(0)
        noise = rng.normal(0.0, 1e-5, BLOCK_SIZE)
        assert detect_pitch(noise, SAMPLE_RATE, BLOCK_SIZE, use_aubio=False) is None

    def test_non_finite_input_returns_none(self):
        audio = sine_tone(440.0)
        audio[10] = np.nan
        assert detect_pitch(audio, SAMPLE_RATE, BLOCK_SIZE, use_aubio=False) is None

    def test_detects_tone_in_longer_buffer(self):
        # PortAudio can deliver more frames than the requested block size.
        detected = detect_pitch(
            sine_tone(440.0, n=8820), SAMPLE_RATE, BLOCK_SIZE, use_aubio=False
        )
        assert detected == pytest.approx(440.0, rel=0.02)


class TestDetectPitchAubio:
    """The aubio fast path."""

    @requires_aubio
    def test_detects_pure_tone(self):
        detected = detect_pitch(sine_tone(440.0), SAMPLE_RATE, BLOCK_SIZE)
        assert detected is not None
        assert detected == pytest.approx(440.0, rel=0.03)

    @requires_aubio
    def test_resamples_buffer_to_block_size(self):
        # aubio rejects frames whose length differs from the pitch object's
        # block size, so the helper must normalise the input length.
        detected = detect_pitch(sine_tone(440.0, n=8820), SAMPLE_RATE, BLOCK_SIZE)
        assert detected == pytest.approx(440.0, rel=0.03)

    @requires_aubio
    def test_silence_returns_none(self):
        assert detect_pitch(np.zeros(BLOCK_SIZE), SAMPLE_RATE, BLOCK_SIZE) is None

    def test_unvoiced_fallback_returns_none(self):
        audio = np.zeros(BLOCK_SIZE)
        assert detect_pitch(audio, SAMPLE_RATE, BLOCK_SIZE, use_aubio=False) is None


class TestMidiToNoteText:
    """Tests for MIDI → note name conversion."""

    def test_middle_c_sharps(self):
        solf, letter = midi_to_note_text(60, use_sharps=True)
        assert solf == "Do"
        assert letter == "C4"

    def test_c_sharp_sharps(self):
        solf, letter = midi_to_note_text(61, use_sharps=True)
        assert solf == "Do#"
        assert letter == "C#4"

    def test_c_sharp_flats(self):
        solf, letter = midi_to_note_text(61, use_sharps=False)
        assert solf == "Réb"
        assert letter == "Db4"

    def test_a4_sharps(self):
        solf, letter = midi_to_note_text(69, use_sharps=True)
        assert solf == "La"
        assert letter == "A4"

    def test_low_c_octave_numbering(self):
        # MIDI 36 is C2 (octave = midi // 12 - 1)
        _, letter = midi_to_note_text(36, use_sharps=True)
        assert letter == "C2"


class TestCentsToColor:
    """Accuracy bands: Perfect < 5c, Nice < 20c, Good < 50c, else Bad."""

    def test_zero_cents_is_perfect(self):
        assert cents_to_color(0.0) == cents_to_color(4.9)

    def test_band_boundaries(self):
        perfect = cents_to_color(4.9)
        nice = cents_to_color(5.0)
        good = cents_to_color(20.0)
        bad = cents_to_color(50.0)
        assert len({perfect, nice, good, bad}) == 4

    def test_sign_is_ignored(self):
        assert cents_to_color(-30.0) == cents_to_color(30.0)


class TestMidiToY:
    """MIDI → vertical pixel mapping."""

    def test_highest_midi_maps_to_top(self):
        assert midi_to_y(83, 52, 83, 0.0, 100.0) == 0.0

    def test_lowest_midi_maps_to_bottom(self):
        assert midi_to_y(52, 52, 83, 0.0, 100.0) == 100.0

    def test_midpoint(self):
        # (52 + 83) / 2 = 67.5
        assert midi_to_y(67.5, 52, 83, 0.0, 100.0) == 50.0

    def test_accepts_fractional_midi(self):
        y_low = midi_to_y(60, 52, 83, 0.0, 100.0)
        y_high = midi_to_y(60.5, 52, 83, 0.0, 100.0)
        assert y_high < y_low  # higher pitch is drawn higher up

    def test_degenerate_range_returns_bottom(self):
        assert midi_to_y(60, 64, 64, 0.0, 100.0) == 100.0
