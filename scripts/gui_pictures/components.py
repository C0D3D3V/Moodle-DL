"""One picture of the components that docs/gui-design.md names. All texts are from the program."""

import unittest.mock

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from moodle_dl.gui.dialogs import confirm as questions
from moodle_dl.gui.theme import SPACE, SPACE_LARGE
from moodle_dl.gui.widgets.adaptive import FlowRow
from moodle_dl.gui.widgets.empty_state import EmptyState
from moodle_dl.gui.widgets.forms import SearchField, Section, button, field, lines_field, option, text_label
from moodle_dl.gui.widgets.info import InfoButton
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.widgets.save_bar import SaveBar

_WIDTH = 1080
_translate = QCoreApplication.translate


def sample_of_components() -> QWidget:
    sample = QWidget()
    columns = QHBoxLayout(sample)
    columns.setContentsMargins(SPACE_LARGE, SPACE_LARGE, SPACE_LARGE, SPACE_LARGE)
    columns.setSpacing(2 * SPACE_LARGE)
    for parts in (
        {'button()': _buttons(), 'Message': _messages(), 'confirm()': _question(sample)},
        {'Section, field(), option()': _form(), 'EmptyState': _empty_list(), 'SaveBar': _save_bar()},
    ):
        column = QVBoxLayout()
        column.setSpacing(SPACE_LARGE)
        for name, part in parts.items():
            name_and_part = QVBoxLayout()
            name_and_part.setSpacing(SPACE)
            name_and_part.addWidget(text_label(name, 'help'))
            name_and_part.addWidget(part)
            column.addLayout(name_and_part)
        column.addStretch()
        columns.addLayout(column, 1)
    sample.setFixedWidth(_WIDTH)
    sample.show()
    _show_the_whole_question(sample.findChild(QDialog))
    sample.resize(_WIDTH, sample.minimumSizeHint().height())
    return sample


def _show_the_whole_question(question: QDialog) -> None:
    "It scrolls on a low screen, but here it stands in a page. The text wraps in other places without the scroll bar."
    for _ in range(3):
        QApplication.processEvents()
        around_the_text = question.height() - question.scroll.viewport().height()
        question.setFixedHeight(question.scroll.widget().minimumSizeHint().height() + around_the_text)
    QApplication.processEvents()


def _buttons() -> QWidget:
    row = FlowRow()
    for name, text, icon, kind in (
        ('primary', _translate('DownloadPage', 'Start download'), 'download', 'primary'),
        ('plain', _translate('DownloadPage', 'Scan again'), 'refresh-cw', ''),
        ('danger', _translate('ChannelPanel', 'Delete data...'), 'trash-2', 'danger'),
        ('flat', _translate('DownloadPage', 'Full scan...'), '', 'flat'),
    ):
        row.add(button(name, text, icon, kind))
    disabled = button('disabled', _translate('SkipBar', 'Always skip'), 'ban')
    disabled.setEnabled(False)
    row.add(disabled)
    return row


def _messages() -> QWidget:
    messages = QWidget()
    layout = QVBoxLayout(messages)
    layout.setContentsMargins(0, 0, 0, 0)
    for level, text in {
        'info': _translate('AddressStep', 'You are logged out.'),
        'success': _translate('SettingsPage', 'Settings saved.'),
        'warning': _translate(
            'WaysStep', 'This Moodle has another address than the one you entered: {}. Go on only if you know it.'
        ).format('moodle.nordhaven.example'),
        'error': _translate(
            'Message', 'This could not be saved. Check that the disk is not full and that config.json can be changed.'
        ),
    }.items():
        message = Message(messages)
        layout.addWidget(message)
        message.show_text(text, level)
    message.add_button(button('try_again', _translate('LostFolderPage', 'Try again')))
    return messages


def _question(parent: QWidget) -> QWidget:
    "The real one, which stands in the page in place of a window."
    opened: list[QDialog] = []
    with unittest.mock.patch.object(questions, 'run_dialog', opened.append):
        questions.confirm(
            parent,
            _translate('ChannelPanel', 'Delete the data of {}?').format('Telegram'),
            _translate(
                'ChannelPanel',
                'Everything that is saved for this channel is deleted, and it sends no more messages. You cannot undo'
                ' this.',
            ),
            action=_translate('ChannelPanel', 'Delete'),
            keep=_translate('ChannelPanel', 'Keep'),
            icon='trash-2',
            is_dangerous=True,
        )
    (dialog,) = opened
    dialog.setWindowFlags(Qt.WindowType.Widget)
    return dialog


def _form() -> QWidget:
    section = Section(_translate('SettingsPage', 'Settings'), 'settings')
    language = QComboBox()
    language.addItem(_translate('SettingsPage', 'System default'))
    section.content.addLayout(
        field(
            'language',
            _translate('SettingsPage', 'Language of the program and of notifications'),
            language,
            _translate('SettingsPage', 'The program changes after a restart, notifications at once.'),
        )
    )
    section.content.addLayout(
        field(
            'websites',
            _translate('SettingsPage', 'Never download from'),
            lines_field('ads.example.com'),
            _translate('SettingsPage', 'One website per line.'),
        )
    )
    search = SearchField()
    search.setPlaceholderText(_translate('ConfigPage', 'Find a course'))
    section.content.addWidget(search)
    whole_texts = QCheckBox(_translate('LengthPanel', 'Always send whole texts'))
    whole_texts.setObjectName('whole_texts')
    whole_texts.setChecked(True)
    section.content.addLayout(
        option(
            whole_texts,
            _translate('LengthPanel', 'Messages can get very long.'),
            more=_translate(
                'LengthPanel',
                'Without the tick, the text of a post or page comes along only if it is the only news, and a long'
                ' text is cut.',
            ),
        )
    )
    section.findChild(InfoButton).click()
    answers = FlowRow()
    for text in ('Leave it out until I tick it', 'Download it too'):
        answer = QRadioButton(_translate('ConfigPage', text))
        answer.setChecked(not answers.findChildren(QRadioButton))
        answers.add(answer)
    section.content.addWidget(answers)
    return section


def _empty_list() -> QWidget:
    empty_list = EmptyState()
    empty_list.show_reason(
        'search',
        'accent',
        _translate('DownloadPage', 'No scan yet'),
        _translate('DownloadPage', 'New files appear here. Nothing is downloaded before you say so.'),
    )
    return empty_list


def _save_bar() -> QWidget:
    return SaveBar('save_settings', _translate('SettingsPage', 'Save settings'))
