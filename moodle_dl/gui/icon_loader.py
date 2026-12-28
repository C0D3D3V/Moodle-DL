"""The bundled icons, drawn in a colour of the theme."""

import weakref
from functools import lru_cache

import shiboken6
from PySide6.QtCore import QByteArray, QObject, QRectF, QSize, Qt
from PySide6.QtGui import QAction, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QAbstractButton, QLabel

from moodle_dl.gui.theme import ICON_FOLDER, current_theme, icon_size

# For screens with a scale of up to 300 % and for larger fonts.
_ICON_SIZES = (18, 24, 36, 48, 54)


_themed_icons: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
_connected_themes: weakref.WeakSet = weakref.WeakSet()


@lru_cache(maxsize=256)
def icon_pixmap(name: str, color: str, size: int, scale: float = 1.0) -> QPixmap:
    "`size` is in logical pixels, `scale` is the device pixel ratio of the screen."
    svg = (ICON_FOLDER / f'{name}.svg').read_text(encoding='utf-8').replace('currentColor', color)
    pixels = round(size * scale)
    pixmap = QPixmap(pixels, pixels)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(svg.encode())).render(painter, QRectF(0, 0, pixels, pixels))
    painter.end()
    pixmap.setDevicePixelRatio(scale)
    return pixmap


def themed_pixmap(name: str, color_role: str, size: int, scale: float = 1.0) -> QPixmap:
    "`color_role` is a field of `Colors`."
    return icon_pixmap(name, getattr(current_theme().colors, color_role), size, scale)


def set_icon(
    target: QAbstractButton | QAction,
    name: str,
    color_role: str = 'ink',
    color_role_when_checked: str = 'on_accent',
    is_alone: bool = False,
) -> None:
    """
    The icon follows when the theme changes. The ground of a checked target usually has the accent colour. An icon that
    is alone has no text behind it, so it needs no gap.
    """
    _remember(target, name, color_role, color_role_when_checked, is_alone)


def set_label_icon(label: QLabel, name: str, color_role: str, size: int | None = None) -> None:
    size = size or icon_size()
    label.setFixedSize(size, size)
    _remember(label, name, color_role)


def _remember(
    target: QObject, name: str, color_role: str, color_role_when_checked: str = '', is_alone: bool = False
) -> None:
    theme = current_theme()
    if theme not in _connected_themes:
        _connected_themes.add(theme)
        theme.changed.connect(_refresh_icons)
    _themed_icons[target] = (name, color_role, color_role_when_checked, is_alone)
    _draw(target, *_themed_icons[target])


def _refresh_icons() -> None:
    for target, icon in list(_themed_icons.items()):
        if shiboken6.isValid(target):
            _draw(target, *icon)


def _draw(target: QObject, name: str, color_role: str, color_role_when_checked: str, is_alone: bool) -> None:
    if isinstance(target, QLabel):
        target.setPixmap(themed_pixmap(name, color_role, target.width(), target.devicePixelRatioF()))
        return
    icon = QIcon()
    for size in _ICON_SIZES:
        for role, mode, state in (
            (color_role, QIcon.Mode.Normal, QIcon.State.Off),
            (color_role_when_checked, QIcon.Mode.Normal, QIcon.State.On),
            ('muted', QIcon.Mode.Disabled, QIcon.State.Off),
        ):
            pixmap = themed_pixmap(name, role, size)
            icon.addPixmap(pixmap if is_alone else _with_gap(pixmap), mode, state)
    target.setIcon(icon)
    if isinstance(target, QAbstractButton):
        target.setIconSize(QSize(icon_size(), icon_size()) if is_alone else button_icon_size())


def button_icon_size() -> QSize:
    return QSize(round(icon_size() * 1.3), icon_size())


def _with_gap(pixmap: QPixmap) -> QPixmap:
    "A style sheet can not set the gap between the icon and the text of a button, so it is a part of the icon."
    size = button_icon_size()
    wide = QPixmap(round(pixmap.width() * size.width() / size.height()), pixmap.height())
    wide.fill(Qt.GlobalColor.transparent)
    painter = QPainter(wide)
    painter.drawPixmap(0, 0, pixmap)
    painter.end()
    return wide
