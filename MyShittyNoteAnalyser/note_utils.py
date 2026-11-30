"""Note-name, accuracy-colour, and pixel-position helpers."""

from MyShittyNoteAnalyser.constants import (
    COLOR_ACCENT_BAD,
    COLOR_ACCENT_GOOD,
    COLOR_ACCENT_NICE,
    COLOR_ACCENT_PERFECT,
    NOTE_FLAT_LETTER,
    NOTE_FLAT_SOLFEGE,
    NOTE_SHARP_LETTER,
    NOTE_SHARP_SOLFEGE,
)

# ── MIDI ↔ note name conversion ─────────────────────────────────────


def midi_to_note_text(midi: int, use_sharps: bool) -> tuple[str, str]:
    """Return (solfege, letter+octave) for a MIDI note number."""
    idx = midi % 12
    octave = (midi // 12) - 1
    if use_sharps:
        solf = NOTE_SHARP_SOLFEGE[idx]
        letter = f"{NOTE_SHARP_LETTER[idx]}{octave}"
    else:
        solf = NOTE_FLAT_SOLFEGE[idx]
        letter = f"{NOTE_FLAT_LETTER[idx]}{octave}"
    return solf, letter


def midi_to_note_label(midi: int, use_sharps: bool) -> str:
    """Return a user-friendly combined label, e.g. 60 → 'Do (C4)'."""
    solf, letter = midi_to_note_text(midi, use_sharps)
    return f"{solf} ({letter})"


# ── cents → accuracy color ──────────────────────────────────────────


def cents_to_color(cents: float) -> str:
    """Map a cents-deviation to an accuracy colour constant."""
    a = abs(cents)
    if a < 5:
        return COLOR_ACCENT_PERFECT
    if a < 20:
        return COLOR_ACCENT_NICE
    if a < 50:
        return COLOR_ACCENT_GOOD
    return COLOR_ACCENT_BAD


# ── MIDI ↔ pixel position ───────────────────────────────────────────


def midi_to_y(
    midi: float, min_midi: int, max_midi: int, top_y: float, bottom_y: float
) -> float:
    """Map a MIDI value (float or int) to a vertical pixel position.

    ``top_y`` is the canvas coordinate of the *highest* MIDI,
    ``bottom_y`` is the canvas coordinate of the *lowest* MIDI.
    """
    if max_midi <= min_midi:
        return bottom_y
    frac = (midi - min_midi) / (max_midi - min_midi)
    return bottom_y - frac * (bottom_y - top_y)


# ── buffer display formatting ───────────────────────────────────────


def format_buffer_display(buf_size: int, sample_rate: int) -> str:
    """Return a standardised buffer-size display string.

    Example: ``format_buffer_display(2048, 44100)`` → ``"2048  (min 22 Hz)"``.
    """
    return f"{buf_size}  (min {sample_rate / buf_size:.0f} Hz)"
