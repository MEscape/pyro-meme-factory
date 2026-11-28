"""Design tokens and the Qt stylesheet. Everything visual comes from here: colours, type scale, spacing, radii.

Buttons have four variants, set with the `variant` property (see components.button):
  primary  one per screen area: the next logical step        (QPushButton#act is the same thing, kept for older code)
  default  everything else
  ghost    low-emphasis, no border (toolbars, "Open ↗" links)
  danger   discards / removes
"""

from pathlib import Path

# ------------------------------------------------------------------ colour tokens
BG = "#0e1014"            # window
SIDEBAR = "#0b0d11"       # navigation rail
PANEL = "#14171c"         # cards, panels
CARD = "#1a1e25"          # inputs, list rows, buttons
HOVER = "#21262f"
SELECT = "#283042"
BORDER = "#262b34"
BORDER_STRONG = "#343b48"
TEXT = "#e8eaf0"
MUTED = "#9099a8"
FAINT = "#7b8494"         # disabled text and tertiary icons: 5.1:1 on the window, readable
INPUT_BORDER = "#586174"  # the outline of a field or check box: 3:1 against the surface (WCAG 1.4.11)
ACCENT = "#ff7a45"        # ember: the colour of the pyro theme, used only for the action you can take and the thing that is selected
ACCENT_HOVER = "#ff9468"
INFO = "#5b8def"          # information (a linked source, a format tag); never an action
ON_ACCENT = "#14080a"     # text on a filled accent / status colour (7:1 on the ember)
SUCCESS, WARNING, DANGER, VIOLET = "#3ec56f", "#e6b422", "#e5484d", "#a78bfa"
VIDEO_BG = "#08090c"      # behind video and canvases

# ------------------------------------------------------------------ scale tokens
SPACE = {"xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 24}
RADIUS = {"control": 8, "card": 12, "pill": 10}
FONT_FAMILY = '"Segoe UI Variable", "Segoe UI", "Inter", "Noto Sans", sans-serif'
FONT = {"small": 11, "body": 13, "title": 15, "heading": 22}

VERDICT = {"meme": SUCCESS, "maybe": WARNING, "not_meme": MUTED, "rejected_by_ai": VIOLET, "failed": DANGER, "not_analysed": "#6b7280"}
VERDICT_TEXT = {"meme": "Meme", "maybe": "Maybe", "not_meme": "Not meme", "rejected_by_ai": "AI-rejected", "failed": "Failed",
                "not_analysed": "Not analysed"}
LABEL = {"meme": SUCCESS, "not_meme": DANGER, "footage": "#35b8c6", "unsure": MUTED}
LABEL_TEXT = {"meme": "MEME", "not_meme": "NOT MEME", "footage": "FOOTAGE", "unsure": "UNSURE"}

ASSETS = (Path(__file__).resolve().parent / "assets").as_posix()      # forward slashes: Qt style sheets need them on Windows too


def _url(name: str) -> str:
    return f"url({ASSETS}/{name}.svg)"


QSS = f"""
* {{ font-family: {FONT_FAMILY}; font-size: {FONT['body']}px; color: {TEXT}; }}
QMainWindow, QDialog, QWidget#root {{ background: {BG}; }}
QWidget#panel, QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; }}
QFrame#card {{ background: {PANEL}; border: none; border-radius: {RADIUS['card']}px; }}
QFrame#sidebar {{ background: {SIDEBAR}; border-right: 1px solid {BORDER}; }}
QFrame#toast {{ background: {CARD}; border: 1px solid {BORDER_STRONG}; border-radius: {RADIUS['card']}px; }}
QFrame#nextstep {{ background: {PANEL}; border: none; border-left: 3px solid {INFO}; border-radius: {RADIUS['control']}px; }}
QFrame#nextstep[kind="ok"] {{ border-left-color: {SUCCESS}; }}
QFrame#nextstep[kind="warn"] {{ border-left-color: {WARNING}; }}
QFrame#nextstep[kind="busy"] {{ border-left-color: {ACCENT}; }}
QFrame#divider {{ background: {BORDER}; border: none; max-height: 1px; min-height: 1px; }}
QLabel {{ background: transparent; }}
QLabel#muted, QLabel#hint {{ color: {MUTED}; }}
QLabel#hint {{ font-size: {FONT['small']}px; }}
QLabel#faint {{ color: {FAINT}; }}
QLabel#h {{ color: {MUTED}; font-size: {FONT['small']}px; font-weight: 600; letter-spacing: 1px; }}
QLabel#pagetitle {{ font-size: {FONT['heading']}px; font-weight: 700; }}
QLabel#title {{ font-size: {FONT['title']}px; font-weight: 600; }}
QLabel#brand {{ font-size: 17px; font-weight: 700; letter-spacing: 0.3px; }}
QLabel#quote {{ font-size: 17px; font-weight: 600; }}
QLabel#score {{ font-size: 40px; font-weight: 700; }}
QLabel#chip {{ background: {HOVER}; border-radius: {RADIUS['pill']}px; padding: 2px 9px; color: #c9cfda; font-size: 12px; }}
QLabel#chip[kind="format"] {{ background: #1b2a44; color: #a9c1f2; }}
QLabel#chip[kind="humor"] {{ background: #2e2740; color: #c3b0f2; }}
QLabel#chip[kind="warn"] {{ background: #3b2a14; color: #f0b25c; }}
QLabel#pill {{ border-radius: {RADIUS['pill']}px; padding: 2px 10px; font-weight: 600; font-size: 12px; }}
QLabel#guess {{ background: #1a2233; border-radius: {RADIUS['control']}px; padding: 8px 10px; }}
QLabel#navbadge {{ background: {ACCENT}; color: {ON_ACCENT}; border-radius: 9px; padding: 1px 7px; font-size: 11px; font-weight: 700; }}
QWidget#stagebox {{ background: {VIDEO_BG}; border-radius: {RADIUS['card']}px; }}
QLabel#stage {{ background: {VIDEO_BG}; border-radius: {RADIUS['card']}px; color: {MUTED}; }}

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextEdit {{ background: {CARD}; border: 1px solid {INPUT_BORDER}; border-radius: {RADIUS['control']}px; padding: 6px 10px; selection-background-color: {ACCENT}; selection-color: {ON_ACCENT}; }}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{ border-color: {FAINT}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus {{ border-color: {ACCENT}; }}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{ color: {FAINT}; background: {PANEL}; }}
QComboBox {{ padding-right: 26px; }}
QComboBox::drop-down {{ border: none; width: 24px; subcontrol-origin: padding; subcontrol-position: center right; }}
QComboBox::down-arrow {{ image: {_url('chevron-down')}; width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{ background: {CARD}; border: 1px solid {BORDER_STRONG}; selection-background-color: {SELECT}; outline: none; padding: 4px; }}
QSpinBox, QDoubleSpinBox {{ padding: 5px 22px 5px 8px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-origin: border; subcontrol-position: top right; width: 18px; border: none; border-top-right-radius: {RADIUS['control']}px; background: transparent; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-origin: border; subcontrol-position: bottom right; width: 18px; border: none; border-bottom-right-radius: {RADIUS['control']}px; background: transparent; }}
QSpinBox::up-button:hover, QSpinBox::down-button:hover, QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover {{ background: {HOVER}; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: {_url('chevron-up')}; width: 9px; height: 9px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: {_url('chevron-down')}; width: 9px; height: 9px; }}

QPushButton {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: {RADIUS['control']}px; padding: 6px 12px; }}
QPushButton:hover {{ background: {HOVER}; border-color: {BORDER_STRONG}; }}
QPushButton:pressed {{ background: {SELECT}; }}
QPushButton:focus {{ border-color: {TEXT}; }}
QPushButton:disabled {{ color: {FAINT}; background: {PANEL}; border-color: {BORDER}; }}
QPushButton:checked {{ background: {SELECT}; border-color: {BORDER_STRONG}; }}
QPushButton#act, QPushButton[variant="primary"] {{ background: {ACCENT}; border-color: {ACCENT}; color: {ON_ACCENT}; font-weight: 600; padding: 7px 16px; }}
QPushButton#act:hover, QPushButton[variant="primary"]:hover {{ background: {ACCENT_HOVER}; border-color: {ACCENT_HOVER}; }}
QPushButton#act:pressed, QPushButton[variant="primary"]:pressed {{ background: {ACCENT}; }}
QPushButton#act:focus, QPushButton[variant="primary"]:focus {{ border-color: {TEXT}; }}
QPushButton#act:disabled, QPushButton[variant="primary"]:disabled {{ background: {HOVER}; border-color: {HOVER}; color: {FAINT}; }}
QPushButton[variant="ghost"] {{ background: transparent; border-color: transparent; color: {MUTED}; }}
QPushButton[variant="ghost"]:hover {{ background: {HOVER}; color: {TEXT}; }}
QPushButton[variant="danger"] {{ color: #f0777b; }}
QPushButton[variant="danger"]:hover {{ background: #2a1517; border-color: #5a2a2d; }}
QPushButton#seg {{ border-radius: 0; border-right-width: 0; padding: 6px 11px; color: {MUTED}; }}
QPushButton#seg:hover {{ color: {TEXT}; }}
QPushButton#seg:checked {{ background: {SELECT}; color: {TEXT}; }}
QPushButton#seg[pos="first"] {{ border-top-left-radius: {RADIUS['control']}px; border-bottom-left-radius: {RADIUS['control']}px; }}
QPushButton#seg[pos="last"] {{ border-top-right-radius: {RADIUS['control']}px; border-bottom-right-radius: {RADIUS['control']}px; border-right-width: 1px; }}
QPushButton#icon {{ padding: 4px 10px; font-size: 15px; }}
QPushButton#link {{ border: none; background: transparent; color: {ACCENT}; padding: 4px 0; min-height: 16px; text-align: left; }}
QPushButton#link:hover {{ color: {ACCENT_HOVER}; text-decoration: underline; }}
QPushButton#nav {{ background: transparent; border: none; border-radius: {RADIUS['control']}px; padding: 9px 12px; text-align: left; color: {MUTED}; font-weight: 500; }}
QPushButton#nav:hover {{ background: {HOVER}; color: {TEXT}; }}
QPushButton#nav:checked {{ background: {SELECT}; color: {TEXT}; font-weight: 600; border-left: 3px solid {ACCENT}; }}
QPushButton#nav:focus {{ border: 1px solid {TEXT}; }}
QPushButton#nav[compact="true"] {{ padding: 9px 0; text-align: center; }}
QPushButton#disclose {{ background: transparent; border: none; padding: 4px 0; min-height: 16px; text-align: left; color: {MUTED}; font-size: {FONT['small']}px; font-weight: 600; letter-spacing: 1px; }}
QPushButton#disclose:hover {{ color: {TEXT}; }}
QPushButton#chipbtn {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: {RADIUS['pill']}px; padding: 4px 10px; min-height: 16px; font-size: 12px; color: {MUTED}; }}
QPushButton#chipbtn:hover {{ color: {TEXT}; border-color: {ACCENT}; }}

QCheckBox, QRadioButton {{ spacing: 8px; }}
QCheckBox:disabled, QRadioButton:disabled {{ color: {FAINT}; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {INPUT_BORDER}; border-radius: 4px; background: {CARD}; }}
QCheckBox::indicator:hover {{ border-color: {ACCENT}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; image: {_url('check')}; }}
QCheckBox::indicator:disabled {{ background: {PANEL}; border-color: {BORDER}; }}
QListView, QListWidget {{ background: transparent; border: none; outline: none; }}
QListWidget::item {{ border-radius: {RADIUS['control']}px; padding: 4px; color: {MUTED}; }}
QListWidget::item:hover {{ background: {HOVER}; }}
QListWidget::item:selected {{ background: {SELECT}; color: {TEXT}; }}
QTableWidget {{ background: transparent; border: none; gridline-color: transparent; outline: none; selection-background-color: {SELECT}; selection-color: {TEXT}; alternate-background-color: transparent; }}
QTableWidget::item {{ padding: 4px 6px; border-bottom: 1px solid {BORDER}; }}
QTableWidget::item:hover {{ background: {HOVER}; }}
QHeaderView {{ background: transparent; }}
QTableCornerButton::section {{ background: transparent; border: none; }}
QHeaderView::section {{ background: transparent; color: {MUTED}; border: none; border-bottom: 1px solid {BORDER_STRONG}; padding: 6px; font-size: {FONT['small']}px; font-weight: 600; }}
QProgressBar {{ background: {HOVER}; border: none; border-radius: 4px; max-height: 8px; min-height: 8px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 4px; }}
QSlider::groove:horizontal {{ height: 4px; background: {HOVER}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {TEXT}; width: 12px; margin: -5px 0; border-radius: 6px; }}
QSlider::handle:horizontal:hover {{ background: #ffffff; }}
QSlider::sub-page:horizontal:disabled {{ background: {BORDER_STRONG}; }}
QSlider::handle:horizontal:disabled {{ background: {FAINT}; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {BORDER_STRONG}; border-radius: 5px; min-height: 30px; }}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{ background: {FAINT}; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {BORDER_STRONG}; border-radius: 5px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QSplitter::handle {{ background: transparent; }}
QStatusBar {{ color: {MUTED}; font-size: {FONT['small']}px; background: {SIDEBAR}; border-top: 1px solid {BORDER}; }}
QStatusBar::item {{ border: none; }}
QToolTip {{ background: {CARD}; color: {TEXT}; border: 1px solid {BORDER_STRONG}; padding: 5px 8px; }}
QMenu {{ background: {CARD}; border: 1px solid {BORDER_STRONG}; border-radius: {RADIUS['control']}px; padding: 4px; }}
QMenu::item {{ padding: 6px 18px; border-radius: 6px; }}
QMenu::item:selected {{ background: {SELECT}; }}
QMessageBox {{ background: {BG}; }}
"""
