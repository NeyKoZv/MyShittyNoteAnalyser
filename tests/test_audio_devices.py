"""Tests for input-device enumeration and the microphone self-test.

Guards a real bug: the dropdown was built from every device with input
channels, which on Windows includes the "sound mapper" routing pseudo-device.
Because it sorted first, it was pre-selected — so the app captured through a
passthrough that measured about -36 dBFS (pure background noise) while the
working microphone sat directly below it in the list.
"""

import numpy as np
import pytest

from MyShittyNoteAnalyser import audio_stream_manager as asm
from MyShittyNoteAnalyser.audio_stream_manager import AudioStreamManager

# A realistic slice of a Windows device list: the mapper first, the real
# default mic second, a silent duplicate, a loopback, and a WASAPI duplicate.
FAKE_DEVICES = [
    {
        "name": "Mappeur de sons Microsoft - Input",
        "max_input_channels": 2,
        "max_output_channels": 0,
        "hostapi": 0,
        "default_samplerate": 44100.0,
    },
    {
        "name": "Microphone (ArctisX)",
        "max_input_channels": 1,
        "max_output_channels": 0,
        "hostapi": 0,
        "default_samplerate": 44100.0,
    },
    {
        "name": "Microphone (Silent HD Audio)",
        "max_input_channels": 2,
        "max_output_channels": 0,
        "hostapi": 0,
        "default_samplerate": 44100.0,
    },
    {
        "name": "Casque (Headset Loopback)",
        "max_input_channels": 2,
        "max_output_channels": 0,
        "hostapi": 0,
        "default_samplerate": 44100.0,
    },
    {
        "name": "Microphone (ArctisX)",
        "max_input_channels": 1,
        "max_output_channels": 0,
        "hostapi": 1,
        "default_samplerate": 44100.0,
    },
    {
        "name": "Speakers (Output Only)",
        "max_input_channels": 0,
        "max_output_channels": 2,
        "hostapi": 0,
        "default_samplerate": 44100.0,
    },
]

FAKE_APIS = [
    {"name": "MME"},
    {"name": "Windows WASAPI"},
]


@pytest.fixture
def manager(monkeypatch):
    """A manager whose sounddevice view is the fake device list."""
    monkeypatch.setattr(asm.sd, "query_devices", lambda *a, **k: FAKE_DEVICES)
    monkeypatch.setattr(asm.sd, "query_hostapis", lambda *a, **k: FAKE_APIS)
    monkeypatch.setattr(asm.sd, "default", type("D", (), {"device": [1, 5]})())
    return AudioStreamManager()


class TestEnumerateDevices:
    def test_sound_mapper_is_filtered_out(self, manager):
        labels = manager.enumerate_devices()
        assert not any("mapper" in lbl.lower() for lbl in labels)

    def test_default_input_is_listed_first(self, manager):
        # Index 1 is the fake system default and must be pre-selected.
        labels = manager.enumerate_devices()
        assert manager._device_name_to_index[labels[0]] == 1

    def test_microphones_come_before_loopback_endpoints(self, manager):
        labels = manager.enumerate_devices()
        mic_positions = [i for i, lbl in enumerate(labels) if "Microphone" in lbl]
        loop_positions = [i for i, lbl in enumerate(labels) if "Casque" in lbl]
        assert max(mic_positions) < min(loop_positions)

    def test_output_only_devices_are_excluded(self, manager):
        labels = manager.enumerate_devices()
        assert not any("Speakers" in lbl for lbl in labels)

    def test_api_is_shown_in_the_label(self, manager):
        labels = manager.enumerate_devices()
        assert any("[MME]" in lbl for lbl in labels)
        # The "Windows " prefix is dropped for brevity.
        assert any("[WASAPI]" in lbl for lbl in labels)
        assert not any("Windows WASAPI" in lbl for lbl in labels)

    def test_same_microphone_on_two_apis_gets_distinct_labels(self, manager):
        labels = manager.enumerate_devices()
        arctis = [lbl for lbl in labels if "ArctisX" in lbl]
        assert len(arctis) == 2
        assert len(set(arctis)) == 2

    def test_every_label_maps_to_its_own_index(self, manager):
        labels = manager.enumerate_devices()
        indices = [manager._device_name_to_index[lbl] for lbl in labels]
        assert len(indices) == len(set(indices)), "indices must be unique"

    def test_lookup_is_rebuilt_each_call(self, manager):
        manager.enumerate_devices()
        first = dict(manager._device_name_to_index)
        manager.enumerate_devices()
        assert manager._device_name_to_index == first


class TestFindWorkingDevice:
    def test_returns_the_first_device_that_captures_signal(self, manager, monkeypatch):
        manager.enumerate_devices()
        levels = {1: 0.3, 2: 0.0, 3: 0.0, 4: 0.1}
        monkeypatch.setattr(
            manager, "probe_device", lambda idx, duration=0.6: levels[idx]
        )
        found = manager.find_working_device()
        assert found is not None
        index, _label = found
        assert index == 1

    def test_skips_silent_devices(self, manager, monkeypatch):
        manager.enumerate_devices()
        # Only the third candidate has a signal.
        levels = {1: 0.0, 2: 0.0001, 3: 0.0, 4: 0.2}
        monkeypatch.setattr(
            manager, "probe_device", lambda idx, duration=0.6: levels[idx]
        )
        index, _label = manager.find_working_device()
        assert index == 4

    def test_returns_none_when_everything_is_silent(self, manager, monkeypatch):
        manager.enumerate_devices()
        monkeypatch.setattr(manager, "probe_device", lambda idx, duration=0.6: 0.0)
        assert manager.find_working_device() is None

    def test_returns_none_when_probing_fails(self, manager, monkeypatch):
        manager.enumerate_devices()
        monkeypatch.setattr(manager, "probe_device", lambda idx, duration=0.6: -1.0)
        assert manager.find_working_device() is None


class TestProbeDevice:
    @staticmethod
    def _fake_stream_factory(samples: np.ndarray, opened: dict):
        """An InputStream stand-in that feeds *samples* to the callback once."""

        class FakeStream:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def factory(**kwargs):
            opened["device"] = kwargs.get("device")
            kwargs["callback"](samples.reshape(-1, 1), len(samples), None, None)
            return FakeStream()

        return factory

    def test_measures_the_waveform_level(self, manager, monkeypatch):
        opened: dict = {}
        tone = (0.5 * np.sin(np.linspace(0, 100, 4096))).astype(np.float32)
        monkeypatch.setattr(
            asm.sd, "InputStream", self._fake_stream_factory(tone, opened)
        )
        level = manager.probe_device(3, duration=0.01)
        assert level == pytest.approx(0.5, abs=0.05)
        assert opened["device"] == 3

    def test_ignores_a_dc_offset_when_measuring(self, manager, monkeypatch):
        # A constant capture must not look like a signal.
        opened: dict = {}
        dc = np.full(2048, 0.7, dtype=np.float32)
        monkeypatch.setattr(
            asm.sd, "InputStream", self._fake_stream_factory(dc, opened)
        )
        assert manager.probe_device(3, duration=0.01) == pytest.approx(0.0, abs=1e-6)

    def test_returns_minus_one_when_the_stream_cannot_open(self, manager, monkeypatch):
        def boom(**kwargs):
            raise RuntimeError("device busy")

        monkeypatch.setattr(asm.sd, "InputStream", boom)
        assert manager.probe_device(3) == -1.0

    def test_returns_zero_for_a_silent_device(self, manager, monkeypatch):
        opened: dict = {}
        silence = np.zeros(1024, dtype=np.float32)
        monkeypatch.setattr(
            asm.sd, "InputStream", self._fake_stream_factory(silence, opened)
        )
        assert manager.probe_device(3, duration=0.01) == pytest.approx(0.0)


class TestLiveMonitor:
    """Live monitoring is the tool for telling a dead mic from dead playback.

    It runs a persistent output stream fed from a queue. An earlier version
    called ``sd.play()`` once per captured block, which reopens an output stream
    roughly 21 times a second.
    """

    @pytest.fixture
    def mon(self, monkeypatch):
        monkeypatch.setattr(asm.sd, "query_devices", lambda *a, **k: FAKE_DEVICES)
        monkeypatch.setattr(asm.sd, "query_hostapis", lambda *a, **k: FAKE_APIS)
        monkeypatch.setattr(asm.sd, "default", type("D", (), {"device": [1, 5]})())
        manager = AudioStreamManager()
        manager.sample_rate = 44100

        opened = {}

        class FakeStream:
            def __init__(self, **kwargs):
                opened["kwargs"] = kwargs
                self.started = False

            def start(self):
                self.started = True

            def stop(self):
                self.started = False

            def close(self):
                pass

        monkeypatch.setattr(asm.sd, "OutputStream", FakeStream)
        return manager, opened

    def test_off_by_default(self, mon):
        manager, _ = mon
        assert manager.monitoring is False

    def test_enabling_opens_and_starts_a_stream(self, mon):
        manager, opened = mon
        manager.set_monitor(True)
        assert manager.monitoring is True
        assert manager._monitor_stream is not None
        assert opened["kwargs"]["channels"] == 1

    def test_disabling_closes_the_stream(self, mon):
        manager, _ = mon
        manager.set_monitor(True)
        manager.set_monitor(False)
        assert manager.monitoring is False
        assert manager._monitor_stream is None

    def test_captured_blocks_reach_the_output(self, mon):
        manager, _ = mon
        manager.set_monitor(True, gain=1.0)
        block = np.full((2048, 1), 0.3, dtype=np.float32)
        manager._audio_callback(block, 2048, None, None)
        outdata = np.zeros((2048, 1), dtype=np.float32)
        manager._monitor_output_callback(outdata, 2048, None, None)
        assert float(np.max(np.abs(outdata))) == pytest.approx(0.3, abs=0.01)

    def test_default_monitor_gain_makes_a_quiet_input_audible(self, mon):
        manager, _ = mon
        manager.set_monitor(True)  # default gain lifts quiet microphones
        assert manager._monitor_gain > 1.0
        block = np.full((2048, 1), 0.3, dtype=np.float32)
        manager._audio_callback(block, 2048, None, None)
        outdata = np.zeros((2048, 1), dtype=np.float32)
        manager._monitor_output_callback(outdata, 2048, None, None)
        assert float(np.max(np.abs(outdata))) > 0.3

    def test_monitor_gain_is_applied(self, mon):
        manager, _ = mon
        manager.set_monitor(True, gain=4.0)
        block = np.full((2048, 1), 0.05, dtype=np.float32)
        manager._audio_callback(block, 2048, None, None)
        outdata = np.zeros((2048, 1), dtype=np.float32)
        manager._monitor_output_callback(outdata, 2048, None, None)
        assert float(np.max(np.abs(outdata))) == pytest.approx(0.2, abs=0.01)

    def test_monitor_gain_clips_instead_of_wrapping(self, mon):
        manager, _ = mon
        manager.set_monitor(True, gain=20.0)
        block = np.full((2048, 1), 0.5, dtype=np.float32)
        manager._audio_callback(block, 2048, None, None)
        outdata = np.zeros((2048, 1), dtype=np.float32)
        manager._monitor_output_callback(outdata, 2048, None, None)
        assert float(np.max(np.abs(outdata))) <= 1.0

    def test_underrun_outputs_silence_not_a_repeated_block(self, mon):
        manager, _ = mon
        manager.set_monitor(True)
        outdata = np.full((2048, 1), 0.5, dtype=np.float32)
        manager._monitor_output_callback(outdata, 2048, None, None)
        assert float(np.max(np.abs(outdata))) == 0.0

    def test_blocks_are_dropped_rather_than_blocking_when_the_queue_is_full(self, mon):
        manager, _ = mon
        manager.set_monitor(True)
        block = np.full((2048, 1), 0.1, dtype=np.float32)
        for _ in range(50):  # queue maxsize is 8
            manager._audio_callback(block, 2048, None, None)
        assert manager._monitor_queue.qsize() <= 8

    def test_no_monitor_work_when_disabled(self, mon):
        manager, _ = mon
        block = np.full((2048, 1), 0.3, dtype=np.float32)
        manager._audio_callback(block, 2048, None, None)
        assert manager._monitor_queue.qsize() == 0

    def test_disabling_clears_queued_audio(self, mon):
        manager, _ = mon
        manager.set_monitor(True)
        block = np.full((2048, 1), 0.3, dtype=np.float32)
        manager._audio_callback(block, 2048, None, None)
        manager.set_monitor(False)
        assert manager._monitor_queue.qsize() == 0

    def test_a_failed_stream_raises_and_stays_disabled(self, monkeypatch):
        monkeypatch.setattr(asm.sd, "query_devices", lambda *a, **k: FAKE_DEVICES)
        monkeypatch.setattr(asm.sd, "query_hostapis", lambda *a, **k: FAKE_APIS)
        monkeypatch.setattr(asm.sd, "default", type("D", (), {"device": [1, 5]})())

        def boom(**kwargs):
            raise RuntimeError("device in use")

        monkeypatch.setattr(asm.sd, "OutputStream", boom)
        manager = AudioStreamManager()
        with pytest.raises(RuntimeError, match="Could not start live monitoring"):
            manager.set_monitor(True)
        assert manager.monitoring is False
        assert manager._monitor_stream is None


class TestCaptureDiagnostics:
    """Diagnostics that turn a silent failure into evidence.

    Logging is not configured by default, so a recording that never fills up
    used to leave no trace at all. The block counter also separates "the input
    stream is not delivering anything" from "the microphone is silent".
    """

    @pytest.fixture
    def mgr(self, monkeypatch):
        monkeypatch.setattr(asm.sd, "query_devices", lambda *a, **k: FAKE_DEVICES)
        monkeypatch.setattr(asm.sd, "query_hostapis", lambda *a, **k: FAKE_APIS)
        monkeypatch.setattr(asm.sd, "default", type("D", (), {"device": [1, 5]})())
        return AudioStreamManager()

    def test_blocks_are_counted(self, mgr):
        block = np.zeros((2048, 1), dtype=np.float32)
        assert mgr.blocks_captured == 0
        mgr._audio_callback(block, 2048, None, None)
        mgr._audio_callback(block, 2048, None, None)
        assert mgr.blocks_captured == 2

    def test_diagnostics_reports_the_expected_keys(self, mgr):
        report = mgr.diagnostics()
        for key in (
            "blocks_captured",
            "callback_errors",
            "device",
            "stream_channels",
            "recorded_frames",
            "recorded_ac_peak",
            "recording",
        ):
            assert key in report

    def test_diagnostics_flags_an_empty_recording(self, mgr):
        report = mgr.diagnostics()
        assert report["recorded_frames"] == 0
        assert report["recording"] is False

    def test_a_bad_block_increments_the_error_count_without_breaking_capture(self, mgr):
        # A malformed block must not stop later blocks being captured.
        class Boom:
            def __array__(self, *a, **k):
                raise ValueError("bad audio block")

        mgr._audio_callback(Boom(), 2048, None, None)
        assert mgr.callback_errors == 1
        good = np.zeros((2048, 1), dtype=np.float32)
        mgr._audio_callback(good, 2048, None, None)
        assert mgr.blocks_captured == 2

    def test_recorder_records_events(self):
        from MyShittyNoteAnalyser.recorder import Recorder

        recorder = Recorder()
        recorder.start(8000, 1)
        recorder.append(np.zeros((100, 1), dtype=np.float32))
        recorder.stop()
        events = recorder.events()
        assert any("start(" in e for e in events)
        assert any("first block received" in e for e in events)
        assert any("stop()" in e for e in events)

    def test_recorder_event_log_is_bounded(self):
        from MyShittyNoteAnalyser.recorder import Recorder

        recorder = Recorder()
        for _ in range(100):
            recorder.start(8000, 1)
            recorder.stop()
        assert len(recorder.events()) <= 40


class TestPassthroughDetection:
    @pytest.mark.parametrize(
        "name",
        [
            "Mappeur de sons Microsoft - Input",
            "Sound Mapper - Input",
            "Microsoft Sound Mapper",
        ],
    )
    def test_detects_mapper_variants(self, name):
        assert AudioStreamManager._is_passthrough(name) is True

    @pytest.mark.parametrize(
        "name",
        ["Microphone (ArctisX)", "Casque (CX31993)", "Line In (Realtek)"],
    )
    def test_real_devices_are_not_passthrough(self, name):
        assert AudioStreamManager._is_passthrough(name) is False
