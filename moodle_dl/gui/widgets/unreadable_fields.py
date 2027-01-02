"The message below a field whose saved value nobody can read."

from collections.abc import Callable

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QLineEdit, QPushButton, QTextEdit, QWidget

from moodle_dl.gui.widgets.forms import button
from moodle_dl.gui.widgets.message import Message


def describe_by_message(control: QWidget, message: Message) -> None:
    "A screen reader reads the message with the control, also after it has changed."
    help_text = control.accessibleDescription()
    message.text_changed.connect(lambda text: control.setAccessibleDescription(f'{help_text} {text}'.strip()))


def offer_empty_answer(message: Message, key: str, answer: str, set_empty_answer: Callable[[], None]) -> QPushButton:
    """
    Nobody sees whether an empty field is meant as an answer, so a button in the warning says it.
    @param answer: What empty means, as the text of the button
    @param set_empty_answer: It also moves the focus, because the button disappears.
    """
    answer_btn = button(f'leave_empty_{key}', answer)
    message.add_button(answer_btn)
    message.text_changed.connect(lambda _text: answer_btn.parentWidget().setVisible(message.level == 'warning'))

    def choose() -> None:
        set_empty_answer()
        chosen = QCoreApplication.translate('UnreadableField', 'Chosen: "{answer}". This counts once you save.')
        message.show_text(chosen.format(answer=answer), 'info')

    answer_btn.clicked.connect(choose)
    return answer_btn


def offer_to_leave_empty(message: Message, key: str, answer: str, text_field: QLineEdit | QTextEdit) -> QPushButton:
    def leave_empty() -> None:
        text_field.clear()
        # clear() takes this mark away, which tells an answer from a field that nobody has touched.
        (text_field.document() if isinstance(text_field, QTextEdit) else text_field).setModified(True)
        text_field.setFocus()

    text_field.textChanged.connect(lambda: withdraw_empty_answer(message))
    return offer_empty_answer(message, key, answer, leave_empty)


def withdraw_empty_answer(message: Message) -> None:
    "The user has set something else. A warning stays."
    if message.level == 'info' and message.text():
        message.clear()
