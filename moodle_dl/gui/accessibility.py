"""What the GUI tells screen readers, and what the user asked the system for."""

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QAccessible, QAccessibleEvent, QGuiApplication
from PySide6.QtWidgets import QToolTip, QWidget


def announce(widget: QWidget, text: str) -> None:
    "A screen reader reads `text` out loud, without moving the focus."
    if not text or not QAccessible.isActive():
        return
    QAccessible.updateAccessibility(announcement(widget, text))


def announcement(widget: QWidget, text: str) -> QAccessibleEvent:
    try:
        from PySide6.QtGui import QAccessibleAnnouncementEvent
    except ImportError:
        # Before Qt 6.8. The reader then reads the accessible name of the widget.
        return QAccessibleEvent(widget, QAccessible.Event.Alert)
    return QAccessibleAnnouncementEvent(widget, text)


def show_full_text(widget: QWidget, position: QPoint, text: str) -> None:
    "The mouse finds a shortened text in the tooltip. This shows it when the keyboard gets there."
    QToolTip.showText(widget.mapToGlobal(position), text, widget)


def prefers_reduced_motion() -> bool:
    preference = _hint('motionPreference')
    return preference is not None and preference == Qt.MotionPreference.ReducedMotion


def prefers_high_contrast() -> bool:
    preference = _hint('contrastPreference')
    return preference is not None and preference == Qt.ContrastPreference.HighContrast


def _hint(name: str):
    "None if this version of Qt does not know what the user prefers. That needs Qt 6.10 or later."
    hints = getattr(QGuiApplication.styleHints(), 'accessibility', None)
    preference = getattr(hints(), name, None) if hints else None
    return preference() if preference else None
