"""Tests for the recording buffer, crop maths, and export."""

import wave
from pathlib import Path

import numpy as np
import pytest

from MyShittyNoteAnalyser.formatting import format_duration
from MyShittyNoteAnalyser.recorder import (
    AUTO_NORMALIZE_MAX_GAIN,
    DEFAULT_GAIN,
    GAIN_MAX,
    GAIN_MIN,
    MAX_RECORDING_FRAMES,
    Recorder,
    default_filename,
    default_output_dir,
    mp3_availability,
    mp3_encoder,
    to_float_2d,
    to_int16,
)

SAMPLE_RATE = 8000  # low rate keeps the tests fast


def make_recorder(frames: int = 800, channels: int = 1) -> Recorder:
    """A recorder already holding *frames* of a 440 Hz tone."""
    recorder = Recorder()
    recorder.start(SAMPLE_RATE, channels)
    t = np.arange(frames) / SAMPLE_RATE
    base = np.sin(2 * np.pi * 440 * t).astype(np.float32)
    audio = base.reshape(-1, 1) if channels == 1 else np.stack([base] * channels, 1)
    recorder.append(audio)
    recorder.stop()
    return recorder


class TestToFloat2D:
    def test_mono_1d_becomes_column(self):
        assert to_float_2d(np.zeros(10, dtype=np.float32)).shape == (10, 1)

    def test_stereo_kept(self):
        assert to_float_2d(np.zeros((10, 2), dtype=np.float32)).shape == (10, 2)

    def test_rejects_3d(self):
        with pytest.raises(ValueError):
            to_float_2d(np.zeros((2, 3, 4), dtype=np.float32))

    def test_always_copies(self):
        # Regression: np.asarray does not copy when the dtype already matches,
        # so the recorder ended up holding PortAudio's recycled input buffer.
        source = np.zeros((10, 1), dtype=np.float32)
        assert not np.shares_memory(source, to_float_2d(source))

    def test_stored_audio_survives_a_recycled_input_buffer(self):
        """The real bug: every chunk held the last block, so playback was a loop.

        PortAudio reuses one buffer for all callbacks. Appending it five times
        must store five distinct blocks, not five references to the fifth.
        """
        recorder = Recorder()
        recorder.start(8000, 1)
        buffer = np.zeros((100, 1), dtype=np.float32)
        for i in range(5):
            buffer[:] = i + 1  # each "callback" delivers a different block
            recorder.append(buffer)
        recorder.stop()

        stored = recorder.raw_frames()[:, 0]
        expected = np.concatenate(
            [np.full(100, i + 1, dtype=np.float32) for i in range(5)]
        )
        assert np.array_equal(stored, expected)
        # Stored values 1..5 have mean 3, so the peak deviation is 2.0. If the
        # chunks aliased, this would read 0 (all identical) instead.
        assert recorder.raw_ac_peak() == pytest.approx(2.0, abs=0.01)


class TestToInt16:
    def test_full_scale_clamps(self):
        out = to_int16(np.array([1.0, -1.0], dtype=np.float32))
        assert out[0] == 32767
        assert out[1] == -32767

    def test_out_of_range_is_clipped_not_wrapped(self):
        out = to_int16(np.array([5.0, -5.0], dtype=np.float32))
        assert out[0] == 32767
        assert out[1] == -32767

    def test_dtype(self):
        assert to_int16(np.zeros(4, dtype=np.float32)).dtype == np.int16


class TestRecorderCapture:
    def test_accumulates_appended_chunks(self):
        recorder = Recorder()
        recorder.start(SAMPLE_RATE, 1)
        recorder.append(np.zeros(100, dtype=np.float32))
        recorder.append(np.zeros(150, dtype=np.float32))
        recorder.stop()
        assert recorder.frame_count == 250
        assert recorder.frames().shape == (250, 1)

    def test_ignores_audio_when_not_recording(self):
        recorder = Recorder()
        recorder.append(np.zeros(100, dtype=np.float32))
        assert recorder.frame_count == 0

    def test_start_clears_previous_take(self):
        recorder = make_recorder(400)
        recorder.start(SAMPLE_RATE, 1)
        assert recorder.frame_count == 0
        assert recorder.duration() == 0.0

    def test_duration_uses_sample_rate(self):
        assert make_recorder(4000).duration() == pytest.approx(0.5)

    def test_stop_keeps_audio_for_later_export(self):
        recorder = make_recorder(400)
        recorder.stop()
        assert recorder.has_audio()

    def test_drops_frames_beyond_the_cap(self):
        recorder = Recorder()
        recorder.start(SAMPLE_RATE, 1)
        recorder.append(np.zeros(MAX_RECORDING_FRAMES + 10, dtype=np.float32))
        recorder.stop()
        assert recorder.frame_count == MAX_RECORDING_FRAMES
        assert recorder.truncated is True

    def test_stereo_channels_are_preserved(self):
        recorder = make_recorder(500, channels=2)
        assert recorder.frames().shape == (500, 2)


class TestRecorderCrop:
    def test_crop_keeps_only_the_selection(self):
        recorder = make_recorder(SAMPLE_RATE)  # exactly 1 second
        kept = recorder.crop(0.25, 0.75)
        assert kept == pytest.approx(SAMPLE_RATE // 2, abs=2)
        assert recorder.duration() == pytest.approx(0.5, abs=0.01)

    def test_crop_can_trim_the_start_only(self):
        recorder = make_recorder(SAMPLE_RATE)
        recorder.crop(0.5, 1.0)
        assert recorder.duration() == pytest.approx(0.5, abs=0.01)

    def test_crop_can_trim_the_end_only(self):
        recorder = make_recorder(SAMPLE_RATE)
        recorder.crop(0.0, 0.5)
        assert recorder.duration() == pytest.approx(0.5, abs=0.01)

    def test_crop_actually_removes_the_right_samples(self):
        # 1 s of a ramp: after cropping we can check which samples survived.
        recorder = Recorder()
        recorder.start(SAMPLE_RATE, 1)
        ramp = np.linspace(0.0, 1.0, SAMPLE_RATE, dtype=np.float32)
        recorder.append(ramp)
        recorder.crop(0.5, 1.0)
        kept = recorder.frames()[:, 0]
        assert kept[0] == pytest.approx(0.5, abs=0.01)
        assert kept[-1] == pytest.approx(1.0, abs=0.01)

    def test_crop_clamps_to_available_audio(self):
        recorder = make_recorder(1000)
        # Beyond the end: must clamp rather than raise.
        recorder.crop(-5.0, 999.0)
        assert recorder.frame_count == 1000

    def test_empty_range_raises(self):
        recorder = make_recorder(1000)
        with pytest.raises(ValueError):
            recorder.crop(0.5, 0.5)

    def test_inverted_range_raises(self):
        recorder = make_recorder(1000)
        with pytest.raises(ValueError):
            recorder.crop(0.8, 0.2)

    def test_crop_then_crop_again(self):
        recorder = make_recorder(SAMPLE_RATE)
        recorder.crop(0.0, 0.5)
        recorder.crop(0.0, 0.25)
        assert recorder.duration() == pytest.approx(0.25, abs=0.02)


class TestWaveExport:
    def test_writes_readable_mono_wav(self, tmp_path: Path):
        recorder = make_recorder(SAMPLE_RATE, channels=1)
        target = recorder.write_wav(tmp_path / "mono.wav")
        with wave.open(str(target), "rb") as wav:
            assert wav.getnchannels() == 1
            assert wav.getsampwidth() == 2
            assert wav.getframerate() == SAMPLE_RATE
            assert wav.getnframes() == SAMPLE_RATE

    def test_writes_readable_stereo_wav(self, tmp_path: Path):
        recorder = make_recorder(2000, channels=2)
        target = recorder.write_wav(tmp_path / "stereo.wav")
        with wave.open(str(target), "rb") as wav:
            assert wav.getnchannels() == 2
            assert wav.getnframes() == 2000

    def test_round_trip_preserves_the_waveform(self, tmp_path: Path):
        recorder = make_recorder(2000, channels=1)
        target = recorder.write_wav(tmp_path / "round.wav")
        with wave.open(str(target), "rb") as wav:
            raw = wav.readframes(wav.getnframes())
        restored = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32767.0
        original = recorder.frames()[:, 0]
        assert np.allclose(restored, original, atol=1e-4)

    def test_creates_missing_parent_directory(self, tmp_path: Path):
        recorder = make_recorder(100)
        target = recorder.write_wav(tmp_path / "nested" / "deep" / "out.wav")
        assert target.exists()

    def test_empty_recording_raises(self, tmp_path: Path):
        with pytest.raises(ValueError):
            Recorder().write_wav(tmp_path / "empty.wav")

    def test_save_dispatches_on_extension(self, tmp_path: Path):
        recorder = make_recorder(200)
        assert recorder.save(tmp_path / "x.wav").suffix == ".wav"


class TestLevelMetrics:
    """Peak alone is misleading: a DC-biased capture looks loud but is flat.

    This guards a real bug — a recording with a constant bias reported a high
    "peak" and drew as a flat line, which told the user nothing about whether
    their microphone was working.
    """

    @staticmethod
    def record(audio: np.ndarray, rate: int = SAMPLE_RATE) -> Recorder:
        recorder = Recorder()
        recorder.start(rate, 1)
        recorder.append(audio.reshape(-1, 1))
        recorder.stop()
        return recorder

    def test_healthy_tone_has_matching_peak_and_ac_peak(self):
        t = np.arange(SAMPLE_RATE) / SAMPLE_RATE
        recorder = self.record((0.7 * np.sin(2 * np.pi * 440 * t)).astype(np.float32))
        assert recorder.peak() == pytest.approx(0.7, abs=0.01)
        assert recorder.ac_peak() == pytest.approx(0.7, abs=0.01)

    def test_pure_dc_has_high_peak_but_no_waveform(self):
        recorder = self.record(np.full(SAMPLE_RATE, 0.71, dtype=np.float32))
        assert recorder.peak() == pytest.approx(0.71, abs=0.01)
        # The whole point: no actual signal despite the loud-looking peak.
        assert recorder.ac_peak() == pytest.approx(0.0, abs=1e-6)

    def test_dc_offset_is_reported_as_the_mean(self):
        recorder = self.record(np.full(SAMPLE_RATE, 0.5, dtype=np.float32))
        assert recorder.mean_level() == pytest.approx(0.5, abs=1e-4)

    def test_small_signal_on_a_large_bias_is_not_reported_as_loud(self):
        t = np.arange(SAMPLE_RATE) / SAMPLE_RATE
        audio = (0.71 + 0.002 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
        recorder = self.record(audio)
        assert recorder.peak() > 0.7  # looks loud
        assert recorder.ac_peak() < 0.01  # but is actually very quiet

    def test_negative_bias_is_detected_too(self):
        recorder = self.record(np.full(SAMPLE_RATE, -0.4, dtype=np.float32))
        assert recorder.ac_peak() == pytest.approx(0.0, abs=1e-6)
        assert recorder.mean_level() == pytest.approx(-0.4, abs=1e-4)

    def test_empty_recorder_reports_zero(self):
        recorder = Recorder()
        assert recorder.ac_peak() == 0.0
        assert recorder.mean_level() == 0.0

    def test_ac_peak_updates_as_audio_arrives(self):
        # Incremental statistics, so it must not go stale on append.
        recorder = Recorder()
        recorder.start(SAMPLE_RATE, 1)
        recorder.append(np.zeros((500, 1), dtype=np.float32))
        assert recorder.ac_peak() == 0.0
        t = np.arange(500) / SAMPLE_RATE
        recorder.append(
            (0.5 * np.sin(2 * np.pi * 440 * t)).astype(np.float32).reshape(-1, 1)
        )
        assert recorder.ac_peak() > 0.4

    def test_incremental_ac_peak_matches_the_naive_definition(self):
        # The stat is kept incrementally for speed; it must be exact for any
        # chunking. Compare against max|audio - channel mean|.
        rng = np.random.default_rng(7)
        audio = rng.normal(0.0, 0.1, (5000, 1)).astype(np.float32)
        audio[2000:2500] += 0.4  # a biased stretch that moves the mean
        recorder = Recorder()
        recorder.start(SAMPLE_RATE, 1)
        for i in range(0, len(audio), 333):
            recorder.append(audio[i : i + 333])
        recorder.stop()
        expected = float(np.max(np.abs(audio - audio.mean(axis=0, keepdims=True))))
        assert recorder.raw_ac_peak() == pytest.approx(expected, abs=1e-6)

    def test_incremental_stats_match_after_crop(self):
        rng = np.random.default_rng(9)
        audio = rng.normal(0.3, 0.2, (4000, 2)).astype(np.float32)
        recorder = Recorder()
        recorder.start(SAMPLE_RATE, 2)
        recorder.append(audio[:2000])
        recorder.append(audio[2000:])
        recorder.stop()
        recorder.crop(0.25, 0.75)  # 4000 frames at 8 kHz -> keeps frames 2000..4000
        kept = recorder.raw_frames()
        expected = float(np.max(np.abs(kept - kept.mean(axis=0, keepdims=True))))
        assert recorder.raw_ac_peak() == pytest.approx(expected, abs=1e-6)
        assert recorder.mean_level() == pytest.approx(float(kept.mean()), abs=1e-6)

    def test_ac_peak_is_recomputed_after_crop(self):
        half = SAMPLE_RATE // 2
        t = np.arange(half) / SAMPLE_RATE
        loud = (0.6 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
        quiet = (0.01 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
        recorder = self.record(np.concatenate([loud, quiet]))
        assert recorder.ac_peak() == pytest.approx(0.6, abs=0.02)
        recorder.crop(0.5, 1.0)  # keep only the quiet half
        assert recorder.ac_peak() == pytest.approx(0.01, abs=0.005)

    def test_start_clears_the_previous_metrics(self):
        recorder = self.record(np.full(SAMPLE_RATE, 0.7, dtype=np.float32))
        assert recorder.ac_peak() == pytest.approx(0.0, abs=1e-6)
        recorder.start(SAMPLE_RATE, 1)
        assert recorder.ac_peak() == 0.0
        assert recorder.mean_level() == 0.0

    def test_mean_tracks_the_retained_audio_after_crop(self):
        # The running total must be recomputed on crop, not carried over.
        half = SAMPLE_RATE // 2
        loud = np.full(half, 0.8, dtype=np.float32)
        quiet = np.full(half, 0.2, dtype=np.float32)
        recorder = self.record(np.concatenate([loud, quiet]))
        assert recorder.mean_level() == pytest.approx(0.5, abs=1e-4)
        recorder.crop(0.5, 1.0)  # keep the quiet half only
        assert recorder.mean_level() == pytest.approx(0.2, abs=1e-4)


class TestGain:
    """Gain is applied on read, so a quiet take can be lifted losslessly.

    This addresses a real complaint: a headset microphone capturing around
    -40 dBFS produced a recording that only sounded like faint background
    noise, because nothing amplified it.
    """

    @staticmethod
    def quiet_recorder(amplitude: float = 0.01) -> Recorder:
        t = np.arange(SAMPLE_RATE) / SAMPLE_RATE
        recorder = Recorder()
        recorder.start(SAMPLE_RATE, 1)
        audio = (amplitude * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
        recorder.append(audio.reshape(-1, 1))
        recorder.stop()
        return recorder

    def test_default_gain_is_unity(self):
        assert Recorder().gain == DEFAULT_GAIN

    def test_gain_scales_the_output(self):
        recorder = self.quiet_recorder(0.01)
        recorder.set_gain(4.0)
        assert np.max(np.abs(recorder.frames())) == pytest.approx(0.04, abs=0.002)

    def test_raw_frames_ignore_gain(self):
        recorder = self.quiet_recorder(0.01)
        recorder.set_gain(8.0)
        assert np.max(np.abs(recorder.raw_frames())) == pytest.approx(0.01, abs=0.001)

    def test_gain_is_fully_reversible(self):
        # Applied on read, never baked in, so it can always be undone.
        recorder = self.quiet_recorder(0.01)
        recorder.set_gain(10.0)
        recorder.set_gain(1.0)
        assert np.max(np.abs(recorder.frames())) == pytest.approx(0.01, abs=0.001)

    def test_gain_is_clamped_to_the_allowed_range(self):
        recorder = self.quiet_recorder()
        recorder.set_gain(0.1)
        assert recorder.gain == GAIN_MIN
        recorder.set_gain(1000.0)
        assert recorder.gain == GAIN_MAX

    def test_gain_clips_instead_of_wrapping(self):
        recorder = self.quiet_recorder(0.5)
        recorder.set_gain(10.0)
        assert np.max(np.abs(recorder.frames())) <= 1.0

    def test_peak_and_ac_peak_follow_the_gain(self):
        recorder = self.quiet_recorder(0.01)
        recorder.set_gain(5.0)
        assert recorder.ac_peak() == pytest.approx(0.05, abs=0.003)
        assert recorder.peak() == pytest.approx(0.05, abs=0.003)

    def test_normalize_lifts_a_quiet_take(self):
        # 0.01 needs 20x to reach 0.2; well inside the allowed range.
        recorder = self.quiet_recorder(0.01)
        gain, reached = recorder.normalize(target=0.2)
        assert gain == pytest.approx(20.0, rel=0.1)
        assert reached is True
        assert recorder.ac_peak() == pytest.approx(0.2, abs=0.02)

    def test_normalize_reports_when_the_target_cannot_be_reached(self):
        # A very quiet take cannot reach the target; the gain clamps and says
        # so, rather than reporting a level the output cannot produce.
        recorder = self.quiet_recorder(0.001)
        gain, reached = recorder.normalize(target=0.9)
        assert gain == GAIN_MAX
        assert reached is False

    def test_normalize_is_idempotent(self):
        # Regression: normalising used the already-amplified level, so a second
        # press reduced the gain again instead of keeping it.
        recorder = self.quiet_recorder(0.01)
        first, _ = recorder.normalize(target=0.2)
        second, _ = recorder.normalize(target=0.2)
        assert second == pytest.approx(first)

    def test_auto_normalize_then_normalize_does_not_reduce_gain(self):
        recorder = self.quiet_recorder(0.005)
        auto = recorder.auto_normalize()
        manual, _ = recorder.normalize(target=0.9)
        assert manual >= auto

    def test_auto_normalize_boosts_a_quiet_take(self):
        recorder = self.quiet_recorder(0.005)
        gain = recorder.auto_normalize()
        assert gain > 1.0
        assert recorder.ac_peak() > 0.05

    def test_auto_normalize_leaves_a_normal_take_alone(self):
        recorder = self.quiet_recorder(0.5)
        assert recorder.auto_normalize() == DEFAULT_GAIN

    def test_auto_normalize_is_capped_so_noise_is_not_blown_up(self):
        # A near-silent take would need enormous gain; the cap keeps room noise
        # from becoming a wall of hiss.
        recorder = self.quiet_recorder(1e-5)
        assert recorder.auto_normalize() <= AUTO_NORMALIZE_MAX_GAIN

    def test_auto_normalize_does_nothing_without_audio(self):
        assert Recorder().auto_normalize() == DEFAULT_GAIN

    def test_normalize_does_nothing_without_audio(self):
        gain, reached = Recorder().normalize()
        assert gain == DEFAULT_GAIN
        assert reached is False

    def test_export_applies_the_gain(self, tmp_path: Path):
        recorder = self.quiet_recorder(0.01)
        recorder.set_gain(8.0)
        target = recorder.write_wav(tmp_path / "gained.wav")
        with wave.open(str(target), "rb") as wav:
            raw = wav.readframes(wav.getnframes())
        restored = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32767.0
        assert np.max(np.abs(restored)) == pytest.approx(0.08, abs=0.01)

    def test_gain_persists_across_takes(self):
        # Gain is a user setting (the Rec. gain slider), so a new take keeps it.
        # Resetting it here made the recorder disagree with the slider after a
        # stream restart, silently dropping back to 1x.
        recorder = self.quiet_recorder()
        recorder.set_gain(10.0)
        recorder.start(SAMPLE_RATE, 1)
        assert recorder.gain == pytest.approx(10.0)

    def test_crop_preserves_the_gain(self):
        recorder = self.quiet_recorder(0.01)
        recorder.set_gain(6.0)
        recorder.crop(0.2, 0.8)
        assert recorder.gain == pytest.approx(6.0)
        assert recorder.ac_peak() > 0.03


class TestMp3Capability:
    def test_returns_none_or_a_known_encoder(self):
        encoder = mp3_encoder()
        assert encoder is None or encoder.kind in {"lameenc", "pydub", "ffmpeg"}

    def test_availability_matches_encoder(self):
        assert mp3_availability() == (mp3_encoder() is not None)

    def test_missing_encoder_raises_a_helpful_error(self, tmp_path: Path, monkeypatch):
        import MyShittyNoteAnalyser.recorder as recorder_module

        monkeypatch.setattr(recorder_module, "mp3_encoder", lambda: None)
        with pytest.raises(RuntimeError, match="No MP3 encoder"):
            make_recorder(100).write_mp3(tmp_path / "x.mp3")


class TestDefaults:
    def test_filename_encodes_rate_and_channels(self):
        name = default_filename(44100, 1)
        assert name.startswith("recording_")
        assert "44100Hz" in name
        assert "1ch" in name
        assert name.endswith(".wav")

    def test_output_dir_points_at_project_recordings(self):
        assert default_output_dir().name == "recordings"


class TestFormatDuration:
    def test_sub_minute(self):
        assert format_duration(4.2) == "4.2s"

    def test_over_a_minute(self):
        assert format_duration(64.2) == "1:04.2"

    def test_negative_is_clamped(self):
        assert format_duration(-3.0) == "0.0s"
