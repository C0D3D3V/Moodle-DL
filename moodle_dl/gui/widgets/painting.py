"""Icons and texts inside the rows of lists that paint themselves, in the colours of the theme."""

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QWidget

from moodle_dl.gui.icon_loader import icon_pixmap
from moodle_dl.gui.theme import SPACE_SMALL, current_theme, icon_size

LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter


def paint_text(
    painter: QPainter,
    rect: QRect,
    text: str,
    font: QFont,
    color_role: str,
    alignment=LEFT,
    dots: Qt.TextElideMode = Qt.TextElideMode.ElideMiddle,
) -> None:
    """
    `color_role` is a field of `theme.Colors`. A text that does not fit gets dots, usually in its middle, because the
    end of a file name tells it apart from others.
    """
    painter.setFont(font)
    painter.setPen(QColor(getattr(current_theme().colors, color_role)))
    elided = painter.fontMetrics().elidedText(text, dots, rect.width())
    painter.drawText(rect, int(alignment), elided)


def paint_icon(painter: QPainter, rect: QRect, view: QWidget, name: str, color_role: str, size: int) -> None:
    "At the left of the rectangle and in the middle of its height."
    pixmap = icon_pixmap(name, getattr(current_theme().colors, color_role), size, view.devicePixelRatioF())
    painter.drawPixmap(rect.x(), rect.y() + (rect.height() - size) // 2, pixmap)


def paint_icon_and_text(
    painter: QPainter, rect: QRect, view: QWidget, icon: str, text: str, font: QFont, color_role: str
) -> None:
    paint_icon(painter, rect, view, icon, color_role, icon_size() - 1)
    paint_text(painter, rect.adjusted(icon_size() + SPACE_SMALL, 0, 0, 0), text, font, color_role)
