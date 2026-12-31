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
    is_alone: bool = False,
) -> None:
    """
    The icon follows when the theme changes. The ground of a checked target has the accent colour. An icon that
    is alone has no text behind it, so it needs no gap.
    """
    _remember(target, name, color_role, is_alone)


def set_label_icon(label: QLabel, name: str, color_role: str, size: int | None = None) -> None:
    size = size or icon_size()
    label.setFixedSize(size, size)
    _remember(label, name, color_role)


def _remember(target: QObject, name: str, color_role: str, is_alone: bool = False) -> None:
    theme = current_theme()
    if theme not in _connected_themes:
        _connected_themes.add(theme)
        theme.changed.connect(_refresh_icons)
    _themed_icons[target] = (name, color_role, is_alone)
    _draw(target, *_themed_icons[target])


def _refresh_icons() -> None:
    for target, icon in list(_themed_icons.items()):
        if shiboken6.isValid(target):
            _draw(target, *icon)


def _draw(target: QObject, name: str, color_role: str, is_alone: bool) -> None:
    if isinstance(target, QLabel):
        target.setPixmap(themed_pixmap(name, color_role, target.width(), target.devicePixelRatioF()))
        return
    colors = current_theme().colors
    size = (icon_size(), icon_size()) if is_alone else button_icon_size().toTuple()
    target.setIcon(_icon(name, getattr(colors, color_role), colors.on_accent, colors.muted, *size))
    if isinstance(target, QAbstractButton):
        target.setIconSize(QSize(*size))


@lru_cache(maxsize=128)
def _icon(name: str, color: str, color_if_checked: str, color_if_disabled: str, width: int, height: int) -> QIcon:
    "Has a gap behind the picture if it is wider than high."
    icon = QIcon()
    for size in _ICON_SIZES:
        for shown_color, mode, state in (
            (color, QIcon.Mode.Normal, QIcon.State.Off),
            (color_if_checked, QIcon.Mode.Normal, QIcon.State.On),
            (color_if_disabled, QIcon.Mode.Disabled, QIcon.State.Off),
        ):
            pixmap = icon_pixmap(name, shown_color, size)
            icon.addPixmap(pixmap if width == height else _with_gap(pixmap, width / height), mode, state)
    return icon


def button_icon_size() -> QSize:
    return QSize(round(icon_size() * 1.3), icon_size())


def _with_gap(pixmap: QPixmap, factor: float) -> QPixmap:
    "A style sheet can not set the gap between the icon and the text of a button, so it is a part of the icon."
    wide = QPixmap(round(pixmap.width() * factor), pixmap.height())
    wide.fill(Qt.GlobalColor.transparent)
    painter = QPainter(wide)
    painter.drawPixmap(0, 0, pixmap)
    painter.end()
    return wide
