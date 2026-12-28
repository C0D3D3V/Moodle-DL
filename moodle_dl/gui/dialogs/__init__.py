from PySide6.QtWidgets import QDialog


def run_dialog(dialog: QDialog) -> bool:
    """
    Shows the dialog until the user closes it, and then deletes it, because its parent would keep it until the
    program ends.

    @return: True if the user accepted.
    """
    is_accepted = dialog.exec() == QDialog.DialogCode.Accepted
    dialog.deleteLater()
    return is_accepted
