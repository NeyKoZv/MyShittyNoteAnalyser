from PyQt6.QtWidgets import QFrame

from MyShittyNoteAnalyser.constants import (
    COLOR_ACCENT_BAD,
    COLOR_ACCENT_NICE,
    COLOR_ACCENT_PERFECT,
    COLOR_BG_DARK,
    COLOR_BG_INPUT,
    COLOR_BG_PANEL,
    COLOR_BORDER,
    COLOR_BORDER_HOVER,
    COLOR_BUTTON_ACTIVE,
    COLOR_FG_MUTED,
    COLOR_FG_PRIMARY,
    COLOR_FG_SECONDARY,
)

STYLESHEET = f"""
QMainWindow, QDialog, QMessageBox {{
    background-color: {COLOR_BG_DARK};
}}
QWidget#CentralWidget {{
    background-color: {COLOR_BG_DARK};
}}
QToolTip {{
    background-color: {COLOR_BG_PANEL};
    color: {COLOR_FG_PRIMARY};
    border: 1px solid {COLOR_BORDER};
    padding: 4px;
}}
QGroupBox {{
    background-color: {COLOR_BG_PANEL};
    color: {COLOR_FG_PRIMARY};
    border: 1px solid {COLOR_BORDER};
    border-radius: 8px;
    margin-top: 14px;
    padding: 16px 8px 8px 8px;
    font-weight: bold;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    padding: 0px 6px;
    color: {COLOR_FG_SECONDARY};
}}
QScrollArea {{
    background: transparent;
    border: none;
}}
QScrollArea > QWidget > QWidget {{
    background: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 0px;
}}
QScrollBar::handle:vertical {{
    background: {COLOR_BORDER_HOVER};
    min-height: 24px;
    border-radius: 5px;
}}
QScrollBar::add-line:vertical,
QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 12px;
}}
QScrollBar::handle:horizontal {{
    background: {COLOR_BORDER_HOVER};
    min-width: 24px;
    border-radius: 6px;
}}
QScrollBar::add-line:horizontal,
QScrollBar::sub-line:horizontal {{
    width: 0px;
}}
QScrollBar::add-page,
QScrollBar::sub-page {{
    background: none;
}}
QComboBox {{
    background-color: {COLOR_BG_INPUT};
    color: {COLOR_FG_PRIMARY};
    border: 1px solid {COLOR_BORDER};
    border-radius: 5px;
    padding: 4px 8px;
    min-height: 18px;
}}
QComboBox:hover {{
    border-color: {COLOR_BORDER_HOVER};
}}
QComboBox:focus {{
    border-color: {COLOR_ACCENT_NICE};
}}
QComboBox::drop-down {{
    border: none;
    width: 20px;
}}
QComboBox QAbstractItemView {{
    background-color: {COLOR_BG_INPUT};
    color: {COLOR_FG_PRIMARY};
    border: 1px solid {COLOR_BORDER};
    selection-background-color: {COLOR_BUTTON_ACTIVE};
    selection-color: {COLOR_FG_PRIMARY};
    outline: 0;
}}
QSlider::groove:horizontal {{
    background: {COLOR_BORDER};
    height: 5px;
    border-radius: 3px;
}}
QSlider::sub-page:horizontal {{
    background: {COLOR_ACCENT_NICE};
    height: 5px;
    border-radius: 3px;
}}
QSlider::handle:horizontal {{
    background: {COLOR_FG_PRIMARY};
    width: 13px;
    height: 13px;
    margin: -4px 0;
    border-radius: 6px;
}}
QSlider::handle:horizontal:hover {{
    background: {COLOR_ACCENT_NICE};
}}
QCheckBox {{
    color: {COLOR_FG_PRIMARY};
    background: transparent;
    spacing: 7px;
}}
QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border: 2px solid {COLOR_BORDER_HOVER};
    border-radius: 4px;
    background: {COLOR_BG_INPUT};
}}
QCheckBox::indicator:hover {{
    border-color: {COLOR_FG_SECONDARY};
}}
QCheckBox::indicator:checked {{
    background: {COLOR_ACCENT_PERFECT};
    border: 2px solid {COLOR_ACCENT_PERFECT};
}}
QSpinBox, QDoubleSpinBox {{
    background-color: {COLOR_BG_INPUT};
    color: {COLOR_FG_PRIMARY};
    border: 1px solid {COLOR_BORDER};
    border-radius: 5px;
    padding: 3px 6px;
}}
QSpinBox:focus, QDoubleSpinBox:focus {{
    border-color: {COLOR_ACCENT_NICE};
}}
QPushButton {{
    background-color: {COLOR_BG_INPUT};
    color: {COLOR_FG_PRIMARY};
    border: 1px solid {COLOR_BORDER};
    border-radius: 6px;
    padding: 6px 12px;
    font-weight: 600;
}}
QPushButton:hover {{
    background-color: {COLOR_BUTTON_ACTIVE};
    border-color: {COLOR_BORDER_HOVER};
}}
QPushButton:pressed {{
    background-color: {COLOR_BORDER_HOVER};
}}
QPushButton:disabled {{
    color: {COLOR_FG_MUTED};
    background-color: {COLOR_BG_PANEL};
    border-color: {COLOR_BORDER};
}}
QPushButton#StartButton {{
    background-color: {COLOR_ACCENT_NICE};
    color: #0b1118;
    border: 1px solid {COLOR_ACCENT_NICE};
}}
QPushButton#StartButton:hover {{
    background-color: #6bb6ff;
}}
QPushButton#StartButton:pressed {{
    background-color: #2f86d6;
}}
QPushButton#RecordButton[recording="true"] {{
    background-color: {COLOR_ACCENT_BAD};
    color: #1a0d0d;
    border: 1px solid {COLOR_ACCENT_BAD};
}}
QPushButton#RecordButton[recording="true"]:hover {{
    background-color: #ff7777;
}}
QLabel {{
    color: {COLOR_FG_PRIMARY};
    background: transparent;
}}
QLabel#CurrentNote {{
    color: {COLOR_FG_SECONDARY};
    font-size: 11px;
}}
QLabel#SectionLabel {{
    color: {COLOR_FG_SECONDARY};
    font-size: 11px;
    font-weight: bold;
    padding-top: 4px;
    padding-bottom: 2px;
}}
QLabel#RecordStatus {{
    color: {COLOR_FG_MUTED};
    font-size: 11px;
}}
"""


# ── reusable UI helpers ─────────────────────────────────────────────


def section_separator() -> QFrame:
    """Return a thin horizontal separator line for compact layouts."""
    line = QFrame()
    line.setFrameShape(QFrame.Shape.HLine)
    line.setFrameShadow(QFrame.Shadow.Sunken)
    line.setStyleSheet(f"color: {COLOR_BORDER};")
    line.setFixedHeight(1)
    return line


def repolish(widget) -> None:
    """Re-apply the stylesheet after a dynamic property change."""
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()
