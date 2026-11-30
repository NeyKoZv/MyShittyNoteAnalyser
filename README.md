# MyShittyNoteAnalyser 🎵

Real-time pitch detector and tuner.  
Play a note into the mic — it shows you what note you're playing, how accurate it is, and keeps a scrolling history.

Built with **PyQt6**, **aubio** (optional, faster pitch detection), **sounddevice** / **portaudio** (audio capture), and **numpy** (autocorrelation fallback).  
Package management via **pixi** (conda + pip).

## Setup

```bash
# Pixi (recommended) — creates the environment automatically
pixi install

# Or with plain pip / venv
pip install -e .

# Run the app (any of these, from the project root)
pixi run MyShittyNoteAnalyser     # console script in the pixi environment
python -m MyShittyNoteAnalyser.main
MyShittyNoteAnalyser              # console script after pip install -e .

# Lint, format, test
pixi run lint
pixi run format
pixi run test
```

> Requires a working microphone. On first launch the OS microphone permission prompt will appear.

## Troubleshooting a silent microphone

If the recording level reads `no signal — check the microphone`:

1. Tick **🔈 Hear myself (live monitor)**. It plays the microphone back through the speakers in real time, which immediately answers the important question: if you can hear yourself, the microphone is being captured and any problem is on the playback side; if you cannot, the input really is dead. Turn it off if it whistles (feedback) or use headphones.
2. Press **🎤 Check microphone** in the Recording section. It tests every input device and switches to the first one that captures a signal, telling you which device it chose — or that none of them worked, which means the problem is the microphone or Windows rather than the app.
3. Check the microphone is not muted. Many headsets (SteelSeries Arctis included) have a **physical mute button or a switch on the cable**, and a muted mic still appears as a working Windows device while delivering pure silence.
4. Check your antivirus / privacy software is not blocking capture. Kaspersky, for example, has a microphone access control that keeps a per-application allow-list; a block rule created once (or a dismissed prompt) persists, and the app will then open the stream normally while receiving pure silence. Check the product's reports for a *microphone access blocked* event naming the process, and note that a packaged `.exe` counts as a **different application** from `python.exe`, so a rule that allows one does not allow the other.
5. Check **Windows Settings → Privacy & security → Microphone** allows desktop apps.
6. In Windows Sound settings, watch the input level meter while talking. If it does not move, the app cannot see anything either — a muted headset shows exactly this.
7. In the **Microphone** dropdown, prefer an entry whose level actually moves. The same microphone is listed once per Windows audio API (MME, DirectSound, WASAPI, WDM-KS) and they do not behave identically; `[MME]` and `[DirectSound]` are usually the most forgiving.

If you *can* hear yourself through the live monitor but a replay sounds quiet or noisy, the problem is the input level rather than the app: raise the microphone level in Windows, and move closer to the microphone. Gain cannot improve the ratio between your voice and the room — it amplifies both equally.

If Crop is opened with nothing recorded, the app writes `capture_report.txt` to the project root. It lists the resolved device, sample rate, block size, stream channel count, blocks captured, callback errors, analysis blocks dropped, recorded frames and level, plus a timestamped log of the recorder's `start` / `first block received` / `stop` events — enough to tell "never started" apart from "started but received nothing".

## Recording and cropping

1. Press **⏺ Record** in the Recording section — the audio stream starts by itself if it is not already running, and the analysis view keeps working while you record. The status line shows elapsed time and the captured **waveform level** (the size of the signal, ignoring any DC bias), so a muted microphone reads as `no signal — check the microphone` and a constant input reads as `flat signal — no waveform` instead of looking like a successful take.
2. Press **⏹ Stop rec**. The status line shows how much you captured. A very quiet take is **auto-normalised** (up to 12×) so it is immediately audible, without touching normal recordings.
3. **Rec. gain** amplifies playback and export from 1× to 20× (about +26 dB). It is applied when the audio is read, never baked into the capture, so it can be changed or undone at any time — the original samples are always kept.
4. Press **✂ Crop…** to open the waveform dialog:
   - drag the two green handles to set what to keep (the discarded parts are dimmed),
   - click a handle and use the mouse wheel to nudge it by 10 ms,
   - use **Play selection** / **Play all** to check the result, or type exact times in the Start/End fields,
   - **⇧ Normalize** lifts the take towards full scale; **1x** returns to the captured level,
   - pick an **Output** device if the system default is not the one you are listening to,
   - **✂ Crop** applies the trim to the recording, **↺ Select all** undoes the selection.
5. Press **💾 Save as…** to write the result. WAV is always available; MP3 appears in the file-type list only when an encoder is installed.

> If Normalize reports *"Boosted to the maximum"* and the recording is still quiet, the microphone level itself is too low — raise it in the Windows sound settings (and disable any microphone "boost" quirk) rather than amplifying further, which would only make the noise floor louder.

Recordings are held in memory, capped at 30 minutes, and default to a `recordings/` folder next to the project (gitignored). Cropping is applied to the in-memory copy, so your already-saved files are never modified.

### Enabling MP3 export

No MP3 encoder is bundled, and none is required — the option simply stays hidden without one. To enable it, install any one of:

```bash
pip install lameenc        # preferred: small, no external binary
pip install pydub          # also needs an ffmpeg binary on your PATH
# or just put ffmpeg on your PATH
```

The app checks for these at startup and offers MP3 export if it finds one.

## What it does

- Picks up audio from your mic and detects the pitch in real time
- Shows the live note on a vertical scale with a scrolling pitch history
- Color-codes accuracy: **Perfect** (<5¢) / **Nice** (<20¢) / **Good** (<50¢) / **Bad** (≥50¢)
- Handles transposition for transposing instruments (Bb clarinet, Eb clarinet, A clarinet, Bb trumpet, alto/tenor sax, French horn, etc.)
- Choose sharps or flats notation — auto-suggested per instrument, overridable at any time
- Optional quantize-to-semitone snapping for the history display
- Adjustable noise threshold, buffer size, MIDI range, sample rate, and microphone selection
- Live RMS level meter with a visual noise-threshold marker
- **Microphone check** — tests every input device and switches to the first one that actually captures a signal
- Microphone list is filtered and ordered: the Windows "sound mapper" passthrough is hidden, your system default input comes first, and each entry shows which Windows audio API it uses (the same physical mic appears once per API with very different capture behaviour)
- **Record yourself** — captures the raw microphone input while the tuner keeps running
- **Crop recordings easily** — a waveform view with draggable start/end handles, selection playback, and numeric time fields; trim the beginning or end and save
- Export to **WAV** (always available); **MP3** appears automatically when an encoder is present (see below)
- Built-in **metronome** with a live beat indicator:
  - BPM control (type a value, or click-and-drag to scrub — drag up/right speeds up, down/left slows down)
  - Selectable time signature (4/4, 3/4, 2/4, 5/4, 6/8, 7/8) that controls how many beats are shown
  - Visual representation of the current beat inside the measure (accented downbeat on beat 1)
  - Click sounds are synthesized on the fly (no audio files needed); a 🔊 toggle can mute the sound while keeping the visual
- **Continue on silence** — when enabled, silent frames still occupy a slot in the history, so pauses appear as gaps in the scrolling display instead of being skipped
- Pitch detection uses **aubio** when available, with an **FFT autocorrelation + parabolic interpolation** fallback
- Aubio `pitch` objects are cached by `(block_size, sample_rate)` for efficiency
- The two paths trade off differently: the autocorrelation fallback is more accurate across the instrument range (about 110 Hz to 988 Hz / B5 at the default 2048-sample block) but returns nothing below ~110 Hz, while aubio reaches down to ~82 Hz in the same block with noticeably larger error there
- Audio processing runs in a background thread with GUI coalescing for smooth UI updates
- Thread-safe note history (up to 100 000 entries) with live scrolling display

## State Machine

```
                    start_stream()
    IDLE ───────────────────────────▶ RMS_ONLY
                                         │
                          enable_full_analysis()
    RMS_ONLY ───────────────────────────▶ FULL_ANALYSIS
         ◀─────────────────────────────── disable_full_analysis()
                                              │
    (any state) ──stop_stream()──▶ IDLE
```

| From | To |
|---|---|
| `IDLE` | `RMS_ONLY` |
| `RMS_ONLY` | `FULL_ANALYSIS`, `IDLE` |
| `FULL_ANALYSIS` | `RMS_ONLY`, `IDLE` |

## Structure

```
MyShittyNoteAnalyser/
├── main.py                     entry point
├── __init__.py                 package metadata (version 0.1.0)
├── gui.py                      main window, thin orchestrator
├── audio_stream_manager.py     audio capture, processing thread, GUI coalescing
├── panel_coordinator.py        cross-panel settings propagation & UI updates
├── app_state.py                state machine (IDLE → RMS_ONLY → FULL_ANALYSIS)
│
├── settings_panel.py           tuner settings (instrument, notation, MIDI range, audio, recording)
├── audio_settings_widget.py    shared mic / noise threshold + RMS / buffer widget
├── range_slider.py             dual-handle MIDI range slider
├── metronome_widget.py         self-contained metronome + live beat indicator
├── history_panel.py            scrollable pitch history with scale labels & live note
│
├── recorder.py                 recording buffer, crop maths, WAV/MP3 export
├── waveform_widget.py          waveform peaks + draggable crop handles
├── crop_dialog.py              crop/trim dialog with selection playback
│
├── instrument_notation.py      instrument → default notation (sharps/flats) mapping
├── pitch_detector.py           pitch detection (aubio + autocorrelation fallback)
├── note_utils.py               MIDI ↔ note name, pixel position, accuracy helpers
├── formatting.py               shared display formatting (durations)
├── types.py                    shared type aliases
├── constants.py                colors, MIDI ranges, instrument offsets, layout constants
└── theme.py                    global Qt stylesheet

tests/
├── conftest.py                 workspace-local tmp_path (pytest's default is unwritable here)
├── test_pitch_detector.py      pitch detection, frequency→MIDI, MIDI→note, accuracy bands
├── test_recorder.py            recording buffer, crop maths, levels, gain, WAV export
├── test_audio_devices.py       device listing/filtering, probing, live monitor, diagnostics
├── test_crop_playback.py       playback state machine and the output test tone
└── test_app_state.py           state machine transition validation
```

## Dependencies

| Package | Type | Notes |
|---|---|---|
| `numpy` | ✅ runtime | Core array math and the autocorrelation fallback |
| `PyQt6` | ✅ runtime | GUI framework |
| `sounddevice` | ✅ runtime | PortAudio binding (audio capture) |
| `aubio` | ❌ optional | Faster pitch detection; autocorrelation fallback if absent |
| `lameenc` | ❌ optional | MP3 export for recordings (`pip install -e ".[mp3]"`); WAV needs nothing |
| `pytest` | ❌ dev | Testing |
| `ruff` | ❌ dev | Linting and formatting |

The pixi environment additionally installs `portaudio` (required by `sounddevice`), plus `pytest` and `ruff` for development.

## License

GPL-3.0 license — see [LICENSE](LICENSE).

---

*Vibes were coded 🎸*