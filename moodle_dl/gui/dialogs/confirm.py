from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QWidget

from moodle_dl.gui.icon_loader import themed_pixmap
from moodle_dl.gui.theme import icon_size, set_kind


def confirm(parent: QWidget, title: str, text: str, action: str, keep: str, is_dangerous: bool = False) -> bool:
    "The buttons say what they do. `keep` changes nothing and is the default, also for Escape."
    box = QMessageBox(parent)
    box.setWindowTitle('Moodle-DL')
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText(title)
    box.setInformativeText(text)
    icon, color_role = ('triangle-alert', 'warning') if is_dangerous else ('info', 'info')
    box.setIconPixmap(themed_pixmap(icon, color_role, 2 * icon_size(), box.devicePixelRatioF()))
    keep_button = box.addButton(keep, QMessageBox.ButtonRole.RejectRole)
    action_button = box.addButton(action, QMessageBox.ButtonRole.AcceptRole)
    set_kind(action_button, 'danger' if is_dangerous else 'primary')
    box.setDefaultButton(keep_button)
    box.setEscapeButton(keep_button)
    box.exec()
    return box.clickedButton() is action_button
