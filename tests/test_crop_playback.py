"""Tests for crop-dialog playback state handling.

These guard a real bug: playback used to be stopped the instant it started,
because completion was derived from ``sounddevice`` stream state. That is
unreliable in three ways — ``sd.get_stream()`` raises before the first
``play()``, it keeps returning the *previous* closed stream after ``sd.stop()``,
and ``sd.play()`` starts asynchronously so ``stream.active`` can still read
False right after the call. Completion is derived from elapsed time instead.
"""

import time

import numpy as np
import pytest

from MyShittyNoteAnalyser import crop_dialog
from MyShittyNoteAnalyser.crop_dialog import _Playback

RATE = 8000


def tone(frames: int) -> np.ndarray:
    return np.zeros((frames, 1), dtype=np.float32)


@pytest.fixture
def fake_sd(monkeypatch):
    """Replace sounddevice calls and record what was asked of them."""

    class Fake:
        def __init__(self):
            self.played: list[tuple[int, int | None]] = []
            self.stop_count = 0
            self.raise_on_play: Exception | None = None

        def play(self, data, samplerate=None, device=None):
            if self.raise_on_play is not None:
                raise self.raise_on_play
            self.played.append((data.shape[0], device))

        def stop(self, ignore_errors=True):
            self.stop_count += 1

    fake = Fake()
    monkeypatch.setattr(crop_dialog.sd, "play", fake.play)
    monkeypatch.setattr(crop_dialog.sd, "stop", fake.stop)
    return fake


class TestTestTone:
    """The output test tone lets a silent playback device be identified by ear."""

    def test_tone_is_audible_and_bounded(self):
        from MyShittyNoteAnalyser.crop_dialog import _test_tone

        tone = _test_tone()
        assert tone.dtype == np.float32
        assert np.max(np.abs(tone)) <= 1.0
        assert np.max(np.abs(tone)) > 0.2, "tone would be inaudible"

    def test_tone_starts_and_ends_at_zero_to_avoid_clicks(self):
        from MyShittyNoteAnalyser.crop_dialog import _test_tone

        tone = _test_tone()
        assert abs(float(tone[0])) < 1e-6
        assert abs(float(tone[-1])) < 1e-6

    def test_tone_has_the_expected_duration(self):
        from MyShittyNoteAnalyser.crop_dialog import _test_tone

        assert len(_test_tone(seconds=0.5)) == int(44100 * 0.5)


class TestPlaybackLifecycle:
    def test_play_marks_playing_and_sends_audio(self, fake_sd):
        playback = _Playback()
        playback.play(tone(RATE), RATE)
        assert playback.playing is True
        assert fake_sd.played == [(RATE, None)]

    def test_is_not_finished_immediately_after_starting(self, fake_sd):
        # The regression: this used to return True at once, killing playback.
        playback = _Playback()
        playback.play(tone(RATE), RATE)  # 1 second of audio
        assert playback.finished() is False

    def test_stays_unfinished_while_the_audio_is_still_playing(self, fake_sd):
        playback = _Playback()
        playback.play(tone(RATE), RATE)
        time.sleep(0.1)
        assert playback.finished() is False

    def test_finishes_once_the_buffer_has_played_out(self, fake_sd):
        playback = _Playback()
        playback.play(tone(RATE // 20), RATE)  # 50 ms of audio
        time.sleep(0.25)
        assert playback.finished() is True

    def test_finished_when_never_started(self):
        assert _Playback().finished() is True

    def test_stop_ends_playback(self, fake_sd):
        playback = _Playback()
        playback.play(tone(RATE), RATE)
        playback.stop()
        assert playback.playing is False
        assert playback.finished() is True
        assert fake_sd.stop_count == 1

    def test_stop_is_idempotent(self, fake_sd):
        playback = _Playback()
        playback.play(tone(RATE), RATE)
        playback.stop()
        playback.stop()
        assert fake_sd.stop_count == 1

    def test_playing_empty_audio_does_nothing(self, fake_sd):
        playback = _Playback()
        playback.play(tone(0), RATE)
        assert playback.playing is False
        assert fake_sd.played == []

    def test_starting_again_stops_the_previous_playback(self, fake_sd):
        playback = _Playback()
        playback.play(tone(RATE), RATE, device=1)
        playback.play(tone(RATE), RATE, device=2)
        assert fake_sd.stop_count == 1
        assert [entry[1] for entry in fake_sd.played] == [1, 2]


class TestPlaybackDevice:
    def test_selected_device_is_passed_through(self, fake_sd):
        playback = _Playback()
        playback.play(tone(RATE), RATE, device=7)
        assert fake_sd.played == [(RATE, 7)]

    def test_none_device_means_system_default(self, fake_sd):
        playback = _Playback()
        playback.play(tone(RATE), RATE, device=None)
        assert fake_sd.played == [(RATE, None)]


class TestPlaybackFailures:
    def test_failure_raises_a_readable_error(self, fake_sd):
        fake_sd.raise_on_play = RuntimeError("no output device")
        playback = _Playback()
        with pytest.raises(RuntimeError, match="Could not play audio"):
            playback.play(tone(RATE), RATE)

    def test_failure_leaves_playback_stopped(self, fake_sd):
        fake_sd.raise_on_play = RuntimeError("no output device")
        playback = _Playback()
        with pytest.raises(RuntimeError):
            playback.play(tone(RATE), RATE)
        assert playback.playing is False
        # A failed attempt must not look like it is still running.
        assert playback.finished() is True


class TestPlayheadPosition:
    def test_position_starts_at_the_offset(self, fake_sd):
        playback = _Playback()
        playback.play(tone(RATE), RATE, offset_frame=500)
        assert playback.position_frame() == 500

    def test_position_advances_with_time(self, fake_sd):
        playback = _Playback()
        playback.play(tone(RATE * 2), RATE, offset_frame=100)
        time.sleep(0.15)
        position = playback.position_frame()
        assert position > 100

    def test_position_never_exceeds_the_buffer(self, fake_sd):
        playback = _Playback()
        playback.play(tone(RATE // 10), RATE, offset_frame=1000)
        time.sleep(0.3)
        assert playback.position_frame() <= 1000 + RATE // 10

    def test_position_without_playback_is_the_offset(self):
        assert _Playback().position_frame() == 0
