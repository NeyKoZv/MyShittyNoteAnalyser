"""Shared type aliases for the note-analysis pipeline."""

# A single recorded pitch as ``(written MIDI, cents deviation from the nearest
# semitone)``. ``None`` marks a silence / continue-on-silence tick.
NoteHistoryEntry = tuple[float, float] | None
