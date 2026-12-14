"""Entry point for the Note Analyzer application."""

import sys

from PyQt6.QtWidgets import QApplication

from MyShittyNoteAnalyser.gui import NoteAnalyzerApp
from MyShittyNoteAnalyser.theme import STYLESHEET


def main() -> int:
    """Launch the application and run the Qt event loop."""
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setApplicationName("Note Analyzer")
    app.setStyleSheet(STYLESHEET)
    window = NoteAnalyzerApp()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
