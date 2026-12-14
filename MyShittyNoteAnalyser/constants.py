# Note names (sharps and flats)
NOTE_SHARP_LETTER = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
NOTE_SHARP_SOLFEGE = [
    "Do",
    "Do#",
    "Ré",
    "Ré#",
    "Mi",
    "Fa",
    "Fa#",
    "Sol",
    "Sol#",
    "La",
    "La#",
    "Si",
]

NOTE_FLAT_LETTER = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]
NOTE_FLAT_SOLFEGE = [
    "Do",
    "Réb",
    "Ré",
    "Mib",
    "Mi",
    "Fa",
    "Solb",
    "Sol",
    "Lab",
    "La",
    "Sib",
    "Si",
]

# Notation choices
NOTATION_OPTIONS = ["Sharps", "Flats"]
DEFAULT_NOTATION = "Flats"
DEFAULT_INSTRUMENT = "Concert (C)"

# Instrument transpositions
INSTRUMENTS = {
    "Concert (C)": 0,
    "Bb Clarinet": 2,
    "A Clarinet": 3,
    "Eb Clarinet": -3,
    "Bb Trumpet": 2,
    "Alto Sax": 9,
    "Tenor Sax": 14,
    "French Horn": 7,
    "Guitar": 0,
    "Bass Guitar": 0,
}

# Default notation per instrument — wind instruments in flat keys (Bb, Eb, F)
# → Flats; string instruments in sharp keys (G, D, A, E) → Sharps.
# User can override at any time via the notation dropdown.
DEFAULT_NOTATION_BY_INSTRUMENT = {
    "Concert (C)": "Flats",
    "Bb Clarinet": "Flats",
    "A Clarinet": "Flats",
    "Eb Clarinet": "Flats",
    "Bb Trumpet": "Flats",
    "Alto Sax": "Flats",
    "Tenor Sax": "Flats",
    "French Horn": "Flats",
    "Guitar": "Sharps",
    "Bass Guitar": "Sharps",
}

# Fixed MIDI range (E3–B5)
MIN_MIDI = 52
MAX_MIDI = 83

# History
NOTE_HISTORY_MAXLEN = 100000

# Audio defaults
DEFAULT_SAMPLE_RATE = 44100
DEFAULT_BLOCK_SIZE = 2048
BUFFER_OPTIONS = [128, 256, 512, 1024, 2048, 4096]

# Threshold (dB, referenced to full-scale amplitude = 1.0)
NOISE_THRESHOLD_DB_MIN = -60
NOISE_THRESHOLD_DB_MAX = -20
NOISE_THRESHOLD_DB_DEFAULT = -36

# Layout
APP_GEOMETRY = "1050x760"
HISTORY_NOTE_GAP = 10
HISTORY_SCALE_WIDTH = 90

# Color palette — shared across all panels
# Backgrounds
COLOR_BG_DARK = "#1b1d21"
COLOR_BG_PANEL = "#23262b"
COLOR_BG_INPUT = "#2c3037"
COLOR_BG_CANVAS = "#15171b"

# Foregrounds
COLOR_FG_PRIMARY = "#e6e8eb"
COLOR_FG_SECONDARY = "#9aa0aa"
COLOR_FG_MUTED = "#6b7280"

# Borders
COLOR_BORDER = "#3a4048"
COLOR_BORDER_HOVER = "#4a515c"

# Grid and scale
COLOR_GRID_LINE = "#2a2e35"
COLOR_GRID_LABEL = "#b8bfc9"

# Accuracy accent colors
COLOR_ACCENT_PERFECT = "#00ff88"
COLOR_ACCENT_NICE = "#44aaff"
COLOR_ACCENT_GOOD = "#ffaa00"
COLOR_ACCENT_BAD = "#ff5555"

COLOR_BUTTON_ACTIVE = "#3a4048"
