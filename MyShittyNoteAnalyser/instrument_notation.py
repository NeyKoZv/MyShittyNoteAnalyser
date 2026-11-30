"""Instrument → recommended notation (sharps/flats) lookup."""

from MyShittyNoteAnalyser.constants import (
    DEFAULT_NOTATION,
    DEFAULT_NOTATION_BY_INSTRUMENT,
)


def resolve_notation_on_instrument_change(instrument_name: str) -> str:
    """Return the notation to auto-select when the user picks *instrument_name*.

    Wind instruments are notated in flat keys (Bb, Eb, F) and string
    instruments in sharp keys (G, D, A, E); unknown instruments fall back
    to ``DEFAULT_NOTATION``. This is the single entry point for the UI so
    that future logic (e.g. persisted user preference) can be added here.
    """
    return DEFAULT_NOTATION_BY_INSTRUMENT.get(instrument_name, DEFAULT_NOTATION)
