"""The look of the GUI: colours, spacing and the style sheet. Pages never set colours of their own."""

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QDir, QObject, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication, QStyleFactory, QWidget

from moodle_dl.gui.accessibility import prefers_high_contrast

ICON_FOLDER = Path(__file__).parent / 'icons'
# Only letters: the parser of style sheets does not read other characters before the colon.
ICON_SEARCH_PATH = 'moodledlicons'

SPACE_SMALL = 6
SPACE_MEDIUM = 8
SPACE = 12
SPACE_LARGE = 20
SPACE_BESIDE_A_PAGE = 24
SPACE_BESIDE_THE_LOGIN = 48

# A form that is wider is harder to read.
WIDEST_FORM = 900

# Around the tick of a check box and between the tick and the text
TICK_BORDER = 2
TICK_PADDING = 2
TICK_GAP = 9


@dataclass(frozen=True)
class Colors:
    "Text reaches a contrast of 4.5:1 (TEXT_PAIRS), controls and icons 3:1 (CONTROL_PAIRS)."

    background: str
    side: str
    surface: str
    ink: str
    muted: str
    line: str
    control: str
    accent: str
    on_accent: str
    soft: str
    focus: str
    success: str
    success_background: str
    warning: str
    warning_background: str
    error: str
    error_background: str
    info: str
    info_background: str
    # The large area beside the login. The accent colour would be too bright there in the dark.
    welcome: str
    on_welcome: str
    # Around coloured areas. Only high contrast needs it, because there they have the colour of the page.
    edge: str
    # The folder with the pictures of the style sheet: Qt loads them only from files, so their colour is fixed.
    pictures: str


LIGHT = Colors(
    background='#F5F7F7',
    side='#E4ECEB',
    surface='#FFFFFF',
    ink='#14201F',
    muted='#4A5A58',
    line='#D0DAD9',
    control='#6B7D7B',
    accent='#0B6262',
    on_accent='#FFFFFF',
    soft='#D3E8E6',
    focus='#101817',
    success='#1A6737',
    success_background='#E1F1E6',
    warning='#844800',
    warning_background='#FCECD4',
    error='#A32020',
    error_background='#FBE5E3',
    info='#1D568F',
    info_background='#E2ECF7',
    welcome='#0B6262',
    on_welcome='#FFFFFF',
    edge='transparent',
    pictures='light',
)

DARK = Colors(
    background='#161D1D',
    side='#0F1515',
    surface='#1E2727',
    ink='#E9F0EF',
    muted='#A9B8B6',
    line='#354342',
    control='#7F9290',
    accent='#62CBC2',
    on_accent='#05201E',
    soft='#20413F',
    focus='#FFFFFF',
    success='#84D69E',
    success_background='#193424',
    warning='#F3BA6B',
    warning_background='#3B2B12',
    error='#FFA39B',
    error_background='#432220',
    info='#99C5F7',
    info_background='#1B2F48',
    welcome='#20413F',
    on_welcome='#E9F0EF',
    edge='transparent',
    pictures='dark',
)

LEVELS = ('success', 'warning', 'error', 'info')
_GROUNDS = ('background', 'side', 'surface', 'soft')
TEXT_PAIRS = (
    *((text, ground) for text in ('ink', 'muted', 'accent') for ground in _GROUNDS),
    *((level, ground) for level in LEVELS for ground in (*_GROUNDS, f'{level}_background')),
    *((text, f'{level}_background') for text in ('ink', 'muted') for level in LEVELS),
    ('on_accent', 'accent'),
    # The info icon in the box of what teachers see
    ('info', 'warning_background'),
    ('on_welcome', 'welcome'),
)
CONTROL_PAIRS = tuple(
    (part, ground)
    for part in ('control', 'accent', 'focus')
    for ground in (*_GROUNDS, *(f'{level}_background' for level in LEVELS))
)


def high_contrast_colors(system: QPalette) -> Colors:
    "Only the colours that the user chose in the system. Icons and words carry what colours say otherwise."
    ink = system.color(QPalette.ColorRole.WindowText).name()
    ground = system.color(QPalette.ColorRole.Window).name()
    on_accent = system.color(QPalette.ColorRole.HighlightedText)
    levels = dict.fromkeys(LEVELS, ink) | {f'{level}_background': ground for level in LEVELS}
    return Colors(
        background=ground,
        side=ground,
        surface=ground,
        soft=ground,
        ink=ink,
        muted=ink,
        line=ink,
        edge=ink,
        control=ink,
        focus=ink,
        welcome=ground,
        on_welcome=ink,
        accent=system.color(QPalette.ColorRole.Highlight).name(),
        on_accent=on_accent.name(),
        pictures='light' if on_accent.lightnessF() > 0.5 else 'dark',
        **levels,
    )


class Theme(QObject):
    "Applies the colours to the application, and follows the light, dark and high contrast mode of the system."

    changed = Signal()

    def __init__(self, app: QApplication) -> None:
        super().__init__(app)
        self._app = app
        self._fixed_colors: Colors | None = None
        self.colors = LIGHT
        QDir.setSearchPaths(ICON_SEARCH_PATH, [str(ICON_FOLDER)])
        app.setStyle(QStyleFactory.create('Fusion'))
        app.styleHints().colorSchemeChanged.connect(self.apply)
        hints = getattr(app.styleHints(), 'accessibility', None)
        # Only Qt 6.10 and later know what the user prefers.
        if hints is not None:
            hints().contrastPreferenceChanged.connect(self.apply)
        self.apply()

    def use(self, colors: Colors | None) -> None:
        "Fixed colours in place of those that follow the system. None follows the system again."
        self._fixed_colors = colors
        self.apply()

    def apply(self) -> None:
        # Without our own palette, the application has the one of the system.
        self._app.setPalette(QPalette())
        self.colors = self._fixed_colors or self._colors_of_the_system(QPalette(self._app.palette()))
        self._app.setPalette(_palette(self.colors))
        self._app.setStyleSheet(build_style_sheet(self.colors, self._app.font()))
        self.changed.emit()

    @staticmethod
    def _colors_of_the_system(palette: QPalette) -> Colors:
        if prefers_high_contrast():
            return high_contrast_colors(palette)
        scheme = QGuiApplication.styleHints().colorScheme()
        if scheme == Qt.ColorScheme.Unknown:
            is_dark = palette.color(QPalette.ColorRole.Window).lightnessF() < 0.5
        else:
            is_dark = scheme == Qt.ColorScheme.Dark
        return DARK if is_dark else LIGHT


_theme: Theme | None = None


def install_theme(app: QApplication) -> Theme:
    global _theme
    if _theme is None or _theme.parent() is not app:
        _theme = Theme(app)
    return _theme


def current_theme() -> Theme:
    return install_theme(QApplication.instance())


def set_kind(widget: QWidget, kind: str) -> None:
    "The look of a widget, a name that the style sheet knows, for example `primary` for the main button of a page."
    if widget.property('kind') == kind:
        return
    widget.setProperty('kind', kind)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def _palette(colors: Colors) -> QPalette:
    role = QPalette.ColorRole
    palette = QPalette()
    for color_role, color in {
        role.Window: colors.background,
        role.WindowText: colors.ink,
        role.Base: colors.surface,
        role.AlternateBase: colors.background,
        role.Text: colors.ink,
        role.Button: colors.surface,
        role.ButtonText: colors.ink,
        role.BrightText: colors.error,
        role.ToolTipBase: colors.surface,
        role.ToolTipText: colors.ink,
        role.PlaceholderText: colors.muted,
        role.Highlight: colors.accent,
        role.HighlightedText: colors.on_accent,
        role.Link: colors.accent,
        role.LinkVisited: colors.accent,
    }.items():
        palette.setColor(color_role, QColor(color))
    for color_role in (role.WindowText, role.Text, role.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, color_role, QColor(colors.muted))
    return palette


# How much larger than the font of the system a text of this kind is
FONT_FACTORS = {'welcome title': 2.1, 'title': 1.75, 'headline': 1.3, 'heading': 1.1, 'small': 0.93}

# How much larger than beside a text an icon is
ICON_IN_A_BAR = 1.1
ICON_IN_A_CARD = 1.3
ICON_OF_A_STATE = 1.8
ICON_OF_AN_EMPTY_LIST = 2.4


def icon_size(factor: float = 1) -> int:
    "Without a factor the size beside a text. Grows with the font."
    return round(max(18, QFontMetrics(QApplication.font()).height()) * factor)


def info_button_size() -> int:
    return max(28, icon_size() + 10)


def tick_size() -> int:
    "The size of a check box without its text."
    return max(20, icon_size())


def scaled_font(factor: float, bold: bool = False) -> QFont:
    font = QApplication.font()
    if font.pointSizeF() > 0:
        font.setPointSizeF(font.pointSizeF() * factor)
    else:
        font.setPixelSize(round(font.pixelSize() * factor))
    font.setBold(bold)
    return font


def build_style_sheet(colors: Colors, font: QFont) -> str:
    def size(factor: float) -> str:
        if font.pointSizeF() > 0:
            return f'{font.pointSizeF() * factor:.1f}pt'
        return f'{round(font.pixelSize() * factor)}px'

    values = {name: getattr(colors, name) for name in Colors.__dataclass_fields__}
    values['pictures'] = f'{ICON_SEARCH_PATH}:{colors.pictures}'
    # A minimum height in the style sheet replaces the one that a control calculates for its text.
    values['text_height'] = f'{max(22, round(1.15 * QFontMetrics(font).height()))}px'
    values['large_text_height'] = f'{max(28, round(1.4 * QFontMetrics(font).height()))}px'
    values['tick'] = f'{tick_size() - 4}px'
    values['round_tick'] = f'{tick_size() // 2}px'
    ring = round(tick_size() * 0.3)
    values['ring'] = f'{ring}px'
    values['chosen_dot'] = f'{tick_size() - 2 * ring}px'
    arrow = round(icon_size() * 0.72)
    values['arrow'] = f'{arrow}px'
    arrow_button = arrow + 15
    values['step_button'] = f'{arrow_button}px'
    values['second_step'] = f'{arrow_button + 4}px'
    values['room_for_steps_focused'] = f'{2 * arrow_button + 4}px'
    values['room_for_steps'] = f'{2 * arrow_button + 6}px'
    values['gap_after_tick'] = f'{TICK_GAP}px'
    values['padding_of_tick'] = f'{TICK_PADDING}px'
    values['border_of_tick'] = f'{TICK_BORDER}px'
    values['tree_row'] = f'{tick_size() + 8}px'
    values['text_area_height'] = f'{4 * QFontMetrics(font).lineSpacing() + SPACE}px'
    values |= {name.replace(' ', '_'): size(factor) for name, factor in FONT_FACTORS.items()}
    sheet = _STYLE_SHEET
    # The longest names first, because $success is the start of $success_background.
    for name in sorted(values, key=len, reverse=True):
        sheet = sheet.replace(f'${name}', values[name])
    return sheet


# A focused control gets a thicker border and less padding, so that nothing moves.
_STYLE_SHEET = """
QMainWindow, QDialog { background: $background; }
QToolTip { background: $surface; color: $ink; border: 1px solid $control; padding: 4px 6px; }

QLabel[kind="welcome title"] { font-size: $welcome_title; font-weight: bold; }
QLabel[kind="title"] { font-size: $title; font-weight: bold; }
QLabel[kind="headline"] { font-size: $headline; font-weight: bold; }
QLabel[kind="heading"] { font-size: $heading; font-weight: bold; }
QLabel[kind="label"] { font-weight: bold; }
QLabel[kind="muted"] { color: $muted; }
QLabel[kind="help"] { color: $muted; font-size: $small; }

QPushButton {
    background: $surface; color: $ink; font-weight: bold;
    border: 1px solid $control; border-radius: 6px; padding: 5px 14px; min-height: $text_height;
}
QPushButton:hover { background: $soft; }
QPushButton:pressed { background: $soft; border: 2px solid $ink; padding: 4px 13px; }
QPushButton:focus { border: 3px solid $focus; padding: 3px 12px; }
/* The text moves a little, because the border of the focus hides the one of a pressed button. */
QPushButton:pressed:focus { padding: 5px 11px 1px 13px; }
QPushButton:disabled { color: $muted; background: $background; border: 1px dashed $control; }
QPushButton[kind="primary"] { background: $accent; color: $on_accent; border-color: $accent; }
QPushButton[kind="primary"]:hover { border: 2px solid $ink; padding: 4px 13px; }
QPushButton[kind="primary"]:focus { border: 3px solid $focus; padding: 3px 12px; }
QPushButton[kind="primary"]:pressed:focus { padding: 5px 11px 1px 13px; }
QPushButton[kind="primary"]:disabled { background: $background; color: $muted; border: 1px dashed $control; }
QPushButton[kind="danger"] { color: $error; border-color: $error; }
QPushButton[kind="danger"]:focus { border-color: $focus; }
QPushButton[kind="danger"]:disabled { color: $muted; border-color: $control; }
QPushButton[kind="flat"] { background: transparent; color: $accent; border-color: transparent; }
QPushButton[kind="flat"]:hover { background: $soft; }
QPushButton[kind="flat"]:focus { border-color: $focus; }

/* The one button of the login */
QPushButton[scale="large"] { min-height: $large_text_height; padding: 5px 24px; }
QPushButton[scale="large"]:hover { padding: 4px 23px; }
QPushButton[scale="large"]:focus { padding: 3px 22px; }
QPushButton[scale="large"]:pressed:focus { padding: 5px 21px 1px 23px; }

QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox, QComboBox {
    background: $surface; color: $ink; border: 1px solid $control; border-radius: 6px; padding: 4px 9px;
    selection-background-color: $accent; selection-color: $on_accent; min-height: $text_height;
}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QComboBox:focus {
    border: 3px solid $focus; padding: 2px 7px;
}
QTextEdit { min-height: $text_area_height; max-height: $text_area_height; }
QPlainTextEdit { min-height: $text_area_height; }
QLineEdit, QTextEdit { placeholder-text-color: $muted; }
QLineEdit:read-only { background: $background; }
QComboBox::drop-down { border: none; width: $step_button; }
QComboBox::down-arrow { image: url($pictures/chevron-down.svg); width: $arrow; height: $arrow; }
QComboBox QAbstractItemView { background: $surface; color: $ink; border: 1px solid $control; }
QComboBox QAbstractItemView::item { min-height: 28px; padding: 2px 8px; }
QComboBox QAbstractItemView::item:selected { background: $accent; color: $on_accent; }
QSpinBox { padding-right: $room_for_steps; }
QSpinBox:focus { padding-right: $room_for_steps_focused; }
QSpinBox::up-button { subcontrol-origin: border; subcontrol-position: center right; right: 3px; }
QSpinBox::down-button { subcontrol-origin: border; subcontrol-position: center right; right: $second_step; }
QSpinBox::up-button, QSpinBox::down-button {
    width: $step_button; height: $text_height; border: none; border-radius: 4px;
}
QSpinBox::up-button:hover, QSpinBox::down-button:hover { background: $soft; }
QSpinBox::up-arrow { image: url($pictures/chevron-up.svg); width: $arrow; height: $arrow; }
QSpinBox::down-arrow { image: url($pictures/chevron-down.svg); width: $arrow; height: $arrow; }

QCheckBox, QRadioButton {
    spacing: $gap_after_tick; padding: $padding_of_tick; min-height: $text_height;
    border: $border_of_tick solid transparent; border-radius: 6px;
}
QCheckBox:focus, QRadioButton:focus { border-color: $focus; }
QCheckBox:disabled, QRadioButton:disabled { color: $muted; }
QCheckBox::indicator, QRadioButton::indicator, QTreeView::indicator {
    width: $tick; height: $tick; border: 2px solid $control; background: $surface;
}
QCheckBox::indicator, QTreeView::indicator { border-radius: 4px; }
QRadioButton::indicator { border-radius: $round_tick; }
QCheckBox::indicator:hover, QRadioButton::indicator:hover { border-color: $accent; }
QCheckBox::indicator:checked, QTreeView::indicator:checked {
    background: $accent; border-color: $accent; image: url($pictures/check.svg);
}
QTreeView::indicator:indeterminate {
    background: $accent; border-color: $accent; image: url($pictures/minus.svg);
}
QRadioButton::indicator:checked {
    width: $chosen_dot; height: $chosen_dot; border: $ring solid $accent; background: $on_accent;
}

QScrollArea, QScrollArea > QWidget > QWidget[kind="page"], QStackedWidget { background: transparent; border: none; }
QScrollBar { background: transparent; border: none; }
QScrollBar:vertical { width: 14px; }
QScrollBar:horizontal { height: 14px; }
QScrollBar::handle { background: $control; border-radius: 4px; margin: 3px; }
QScrollBar::handle:vertical { min-height: 32px; }
QScrollBar::handle:horizontal { min-width: 32px; }
QScrollBar::handle:hover { background: $accent; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QAbstractScrollArea::corner { background: transparent; border: none; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

QTabWidget::pane { border: none; border-top: 1px solid $line; top: -1px; }
QTabBar { background: transparent; }
QTabBar::tab {
    background: transparent; color: $muted; font-weight: bold; padding: 7px 14px; min-height: $text_height;
    border: 2px solid transparent; border-bottom: 3px solid transparent;
}
QTabBar::tab:selected { color: $accent; border-bottom-color: $accent; }
QTabBar::tab:hover { color: $ink; }
QTabBar::tab:selected:focus { border: 2px solid $focus; border-bottom: 3px solid $accent; }

QProgressBar { background: $surface; border: 1px solid $control; border-radius: 5px; max-height: 8px; min-height: 8px; }
QProgressBar::chunk { background: $accent; border-radius: 4px; }
QProgressBar[kind="success"]::chunk { background: $success; }
QProgressBar[kind="warning"]::chunk { background: $warning; }

QWidget#side_navigation { background: $side; border-right: 1px solid $line; }
QWidget#side_navigation QLabel { color: $muted; font-size: $small; font-weight: bold; padding: 14px 12px 2px 12px; }
QWidget#side_navigation QToolButton {
    background: transparent; color: $ink; text-align: left;
    border: 3px solid transparent; border-radius: 6px; padding: 6px 9px;
}
QWidget#side_navigation QToolButton:hover { background: $soft; }
QWidget#side_navigation QToolButton[kind="current"] { background: $accent; color: $on_accent; }
QWidget#side_navigation QToolButton:focus { border-color: $focus; }
QWidget#side_navigation QToolButton:disabled { color: $muted; }

QFrame[kind="card"] { background: $surface; border: 1px solid $line; border-radius: 8px; }
QFrame#run_panel:focus { border: 2px solid $focus; }
QFrame[kind="row"] { background: transparent; border: none; border-bottom: 1px solid $line; }
QFrame[kind="separator"] { background: $line; border: none; max-height: 1px; min-height: 1px; }
QGroupBox { border: none; margin: 0; padding: 0; }
QGroupBox[kind="seen by teachers"] { background: $warning_background; border: 1px solid $edge; border-radius: 8px; }
QFrame[kind="selection"] { background: $soft; border: 1px solid $edge; border-radius: 6px; }

QFrame[kind="message info"] { background: $info_background; border: 1px solid $edge; border-radius: 6px; }
QFrame[kind="message success"] { background: $success_background; border: 1px solid $edge; border-radius: 6px; }
QFrame[kind="message warning"] { background: $warning_background; border: 1px solid $edge; border-radius: 6px; }
QFrame[kind="message error"] { background: $error_background; border: 1px solid $edge; border-radius: 6px; }

QToolButton[kind="info"] { background: transparent; border: 3px solid transparent; border-radius: 6px; }
QToolButton[kind="info"]:hover { background: $soft; }
QToolButton[kind="info"]:focus { border-color: $focus; }
QFrame[kind="explanation"] { background: $info_background; border: 1px solid $edge; border-left: 3px solid $info; }

QFrame[kind="choice"] { background: $surface; border: 1px solid $control; border-radius: 8px; margin: 1px; }
QFrame[kind="chosen"] { background: $soft; border: 2px solid $accent; border-radius: 8px; }
QFrame[kind="choice"] QRadioButton, QFrame[kind="chosen"] QRadioButton { font-weight: bold; }

QFrame#welcome { background: $welcome; border-right: 1px solid $edge; }
QFrame#welcome QLabel { color: $on_welcome; }

QTableView, QTreeWidget, QListWidget {
    background: $surface; color: $ink; border: 1px solid $line; border-radius: 8px; outline: none;
    alternate-background-color: $surface;
}
/* The rows are square, so they must not reach the round corners. */
QTableView, QTreeWidget { padding: 3px; }
QTableView:focus, QTreeWidget:focus, QListWidget:focus { border: 1px solid $focus; }
QHeaderView { background: $side; border: none; }
QHeaderView::section {
    background: $side; color: $muted; font-size: $small; font-weight: bold;
    border: none; padding: 6px 8px;
}
QTreeWidget::item { min-height: $tree_row; border-bottom: 1px solid $line; color: $ink; }
QTreeWidget::item:hover, QTreeWidget::item:selected { background: $surface; color: $ink; }
QTreeWidget::item:focus { border: 2px solid $focus; }
QTreeWidget::branch:closed:has-children { image: url($pictures/chevron-right.svg); }
QTreeWidget::branch:open:has-children { image: url($pictures/chevron-down.svg); }
QListWidget { background: transparent; border: none; }
QListWidget:focus { border: none; }

QMenu { background: $surface; color: $ink; border: 1px solid $control; padding: 4px; }
QMenu::item { padding: 7px 22px; border-radius: 4px; }
QMenu::item:selected { background: $accent; color: $on_accent; }
"""
