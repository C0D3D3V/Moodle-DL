"""The window for a start that has failed. It uses neither the theme nor the settings, because they can be the cause."""

import sys

from PySide6.QtCore import QSysInfo, Qt
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QStyle,
    QVBoxLayout,
)

from moodle_dl.gui.app_icon import install_app_icon
from moodle_dl.gui.i18n import install_translators
from moodle_dl.gui.open_link import open_link
from moodle_dl.language import SYSTEM_LANGUAGE
from moodle_dl.version import __version__

ISSUES_URL = 'https://github.com/C0D3D3V/Moodle-DL/issues'
_WIDTH_IN_LETTERS = 70
_MIN_LINES = 4


def show_start_error(reason: str, log_path: str | None) -> None:
    "Returns when the user has closed the window. The reason must be censored."
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv[:1])
        install_translators(app, SYSTEM_LANGUAGE)
        install_app_icon(app)
    StartErrorDialog(reason, log_path).exec()


class StartErrorDialog(QDialog):
    def __init__(self, reason: str, log_path: str | None):
        super().__init__()
        title = self.tr('Moodle-DL could not start')
        advice = self.tr(
            'Your course files are unchanged. Try again. If it keeps happening, report it with the text below.'
            ' Remove private data first, because everyone can read reports.'
        )
        self.setObjectName('start_error')
        self.setWindowTitle('Moodle-DL')
        self.setAccessibleName(title)
        self.setAccessibleDescription(advice)

        row = QHBoxLayout(self)
        row.setSpacing(20)
        row.addWidget(self._critical_icon(), 0, Qt.AlignmentFlag.AlignTop)
        column = QVBoxLayout()
        row.addLayout(column, 1)
        for label in (self._heading(title), QLabel(advice), self._link(ISSUES_URL)):
            label.setWordWrap(True)
            column.addWidget(label)
        self.details = self._details(reason, log_path)
        column.addWidget(self.details, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(self.accept)
        column.addWidget(buttons)
        ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok_button.setObjectName('close')
        ok_button.setDefault(True)
        ok_button.setFocus()
        self._fit_into_screen()

    def _critical_icon(self) -> QLabel:
        style = self.style()
        size = style.pixelMetric(QStyle.PixelMetric.PM_MessageBoxIconSize)
        label = QLabel()
        label.setPixmap(style.standardIcon(QStyle.StandardPixmap.SP_MessageBoxCritical).pixmap(size))
        return label

    @staticmethod
    def _heading(text: str) -> QLabel:
        label = QLabel(text)
        font = label.font()
        font.setBold(True)
        if font.pointSizeF() > 0:
            font.setPointSizeF(font.pointSizeF() * 1.2)
        label.setFont(font)
        return label

    @staticmethod
    def _link(url: str) -> QLabel:
        label = QLabel(f'<a href="{url}">{url}</a>')
        label.setObjectName('issues_link')
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        label.linkActivated.connect(open_link)
        return label

    def _details(self, reason: str, log_path: str | None) -> QPlainTextEdit:
        paragraphs = [reason]
        if log_path:
            paragraphs.append(self.tr('The log has more details: {}').format(log_path))
        paragraphs.append(f'Moodle-DL {__version__}, {QSysInfo.prettyProductName()}')
        details = QPlainTextEdit('\n\n'.join(paragraphs))
        details.setObjectName('details')
        details.setReadOnly(True)
        details.setTabChangesFocus(True)
        details.setAccessibleName(self.tr('Technical text'))
        details.setMinimumHeight(_MIN_LINES * details.fontMetrics().lineSpacing())
        return details

    def _fit_into_screen(self) -> None:
        screen = self.screen().availableGeometry()
        width = min(_WIDTH_IN_LETTERS * self.fontMetrics().averageCharWidth(), screen.width() - 40)
        self.resize(width, min(self.layout().totalHeightForWidth(width), screen.height() - 60))
