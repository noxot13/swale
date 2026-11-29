"""Dark, calm theme (earthy greens + water teal)."""
ACCENT = "#5cc8b0"
ACCENT_DARK = "#3e9e89"
BG = "#16191d"
PANEL = "#1d2126"
PANEL2 = "#242a30"
BORDER = "#2f363e"
TEXT = "#e4e8ec"
MUTED = "#98a2ad"
STATUS_COLORS = {
    "Queued": "#7d8996", "Paused": "#b59a5a", "Downloading": "#4fa3e0", "Converting": "#9a7de0",
    "Done": "#5cbf6e", "Rate-Limited": "#e0a23c", "Failed": "#e05a5a",
}

STYLESHEET = f"""
* {{ font-size: 10.5pt; }}
QWidget {{ color: {TEXT}; }}
QLabel {{ background: transparent; }}
QMainWindow, QStatusBar {{ background: {BG}; }}
QStatusBar {{ color: {MUTED}; border-top: 1px solid {BORDER}; }}
QFrame#sidebarFrame {{ background: {PANEL}; border: none; border-right: 1px solid {BORDER}; }}
QWidget#brand, QWidget#brand QLabel {{ background: transparent; }}
QLabel#brandName {{ font-size: 14pt; font-weight: 700; color: {TEXT}; }}
QListWidget#sidebar {{ background: transparent; border: none; padding: 4px 0; outline: none; }}
QPushButton#sidefoot {{ background: transparent; border: 1px solid transparent; color: {MUTED};
    text-align: left; padding: 6px 12px; }}
QPushButton#sidefoot:hover {{ color: {TEXT}; border-color: {BORDER}; }}
QListWidget#sidebar::item {{ padding: 10px 12px; border-radius: 8px; margin: 2px 2px; color: {MUTED}; }}
QListWidget#sidebar::item:selected {{ background: {PANEL2}; color: {TEXT}; border-left: 3px solid {ACCENT}; }}
QListWidget#sidebar::item:hover:!selected {{ background: #20252a; }}
QLabel#h1 {{ font-size: 17pt; font-weight: 600; }}
QLabel#muted, QLabel[muted="true"] {{ color: {MUTED}; }}
QFrame#card {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 10px; }}
QSplitter#cardSplitter::handle {{ background: transparent; margin: 18px 5px; border-radius: 2px; }}
QSplitter#cardSplitter::handle:hover {{ background: {BORDER}; }}
QSplitter#cardSplitter::handle:pressed {{ background: {ACCENT_DARK}; }}
QWidget#cardColumn, QWidget#cardBody {{ background: transparent; }}
QPushButton#segment {{ padding: 6px 16px; border-radius: 0; }}
QPushButton#segment:checked {{ background: {ACCENT_DARK}; border-color: {ACCENT}; color: #0d1512; font-weight: 600; }}
QPushButton#segmentFirst {{ padding: 6px 16px; border-top-right-radius: 0; border-bottom-right-radius: 0; }}
QPushButton#segmentLast {{ padding: 6px 16px; border-top-left-radius: 0; border-bottom-left-radius: 0; }}
QPushButton#segmentFirst:checked, QPushButton#segmentLast:checked {{ background: {ACCENT_DARK};
    border-color: {ACCENT}; color: #0d1512; font-weight: 600; }}
QSlider::groove:horizontal {{ background: {PANEL2}; height: 6px; border-radius: 3px; border: 1px solid {BORDER}; }}
QSlider::sub-page:horizontal {{ background: {ACCENT_DARK}; border-radius: 3px; }}
QSlider::handle:horizontal {{ background: {ACCENT}; width: 14px; margin: -5px 0; border-radius: 7px; }}
QFrame#banner {{ background: #2a2418; border: 1px solid #5c4a24; border-radius: 10px; }}
QFrame#banner QLabel {{ background: transparent; }}
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox, QListWidget, QTreeWidget {{
    background: {PANEL2}; border: 1px solid {BORDER}; border-radius: 7px; padding: 5px;
    selection-background-color: {ACCENT_DARK}; }}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{ border-color: {ACCENT}; }}
QSpinBox, QDoubleSpinBox {{ max-width: 240px; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{ background: {PANEL2}; border: 1px solid {BORDER}; }}
QPushButton, QToolButton {{ background: {PANEL2}; border: 1px solid {BORDER}; border-radius: 7px;
    padding: 6px 14px; }}
QPushButton:hover, QToolButton:hover {{ border-color: {ACCENT}; }}
QPushButton:disabled {{ color: #5d656e; }}
QPushButton#primary {{ background: {ACCENT_DARK}; border-color: {ACCENT}; color: #0d1512; font-weight: 600; }}
QPushButton#primary:hover {{ background: {ACCENT}; }}
QPushButton#danger {{ background: #5a2a2a; border-color: #8a3a3a; }}
QPushButton#rowbtn {{ padding: 2px 8px; border-radius: 6px; font-size: 9.5pt; }}
QPushButton#bigbutton {{ background: {ACCENT_DARK}; border-color: {ACCENT}; color: #0d1512; font-weight: 700;
    font-size: 13pt; padding: 14px 28px; border-radius: 10px; }}
QPushButton#bigbutton:hover {{ background: {ACCENT}; }}
QPushButton#engineOn {{ background: #2a3a33; border-color: {ACCENT}; }}
QToolButton#collapser {{ border: none; background: transparent; color: {MUTED}; font-weight: 600; padding: 4px 0; }}
QToolButton#collapser:hover {{ color: {TEXT}; }}
QRadioButton, QCheckBox {{ spacing: 8px; background: transparent; }}
QRadioButton::indicator, QCheckBox::indicator {{ width: 14px; height: 14px; border: 2px solid #5d6873;
    background: {PANEL2}; }}
QRadioButton::indicator {{ border-radius: 9px; }}
QCheckBox::indicator {{ border-radius: 4px; }}
QRadioButton::indicator:checked, QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
QRadioButton::indicator:hover, QCheckBox::indicator:hover {{ border-color: {ACCENT}; }}
QScrollArea#tabscroll, QScrollArea#tabscroll > QWidget > QWidget {{ background: {BG}; border: none; }}
QProgressBar {{ background: {PANEL2}; border: 1px solid {BORDER}; border-radius: 6px; text-align: center;
    min-height: 16px; color: {TEXT}; }}
QProgressBar::chunk {{ background: {ACCENT_DARK}; border-radius: 5px; }}
QHeaderView::section {{ background: {PANEL}; color: {MUTED}; border: none; border-bottom: 1px solid {BORDER};
    padding: 6px; }}
QTreeWidget::item {{ padding: 4px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; }}
QScrollBar::handle:vertical {{ background: {BORDER}; border-radius: 5px; min-height: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QTextBrowser {{ background: {BG}; border: none; }}
"""


def apply_theme(app) -> None:
    """Fusion + dark palette + stylesheet (works the same on KDE, GNOME, Windows)."""
    from PySide6.QtGui import QColor, QPalette
    app.setStyle("Fusion")
    pal = QPalette()
    roles = {
        QPalette.Window: BG, QPalette.WindowText: TEXT, QPalette.Base: PANEL2, QPalette.AlternateBase: PANEL,
        QPalette.Text: TEXT, QPalette.Button: PANEL2, QPalette.ButtonText: TEXT, QPalette.ToolTipBase: PANEL2,
        QPalette.ToolTipText: TEXT, QPalette.Highlight: ACCENT_DARK, QPalette.HighlightedText: "#0d1512",
        QPalette.PlaceholderText: "#6b7580", QPalette.Link: ACCENT, QPalette.BrightText: "#ffffff",
    }
    for role, col in roles.items():
        pal.setColor(role, QColor(col))
    for role in (QPalette.Text, QPalette.ButtonText, QPalette.WindowText):
        pal.setColor(QPalette.Disabled, role, QColor("#5d656e"))
    app.setPalette(pal)
    app.setStyleSheet(STYLESHEET)
