"""What the window says about the post_sync_command: on the page Download, and its part of the settings."""

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget

from moodle_dl.config import ConfigHelper
from moodle_dl.core.post_sync_command import CommandResult, read_post_sync_command
from moodle_dl.failures import CommandFailureKind, PostSyncCommandError
from moodle_dl.gui.widgets.forms import Section, separator, text_label
from moodle_dl.gui.widgets.message import Message
from moodle_dl.logging_setup import path_of_log_file


class CommandState(QObject):
    "The command of the current run. One that ends within a second is only named when it has run."

    _MS_UNTIL_IT_IS_SHOWN = 1000

    # It runs so long that the page has to say it.
    got_slow = Signal()

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._name = ''
        self._result: CommandResult | None = None
        self.is_stopping = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(self._MS_UNTIL_IT_IS_SHOWN)
        self._timer.timeout.connect(self._show_as_running)
        self.is_shown_as_running = False

    def _show_as_running(self) -> None:
        self._timer.stop()
        self.is_shown_as_running = True
        self.got_slow.emit()

    def start(self, name: str) -> None:
        self.reset()
        self._name = name
        self._timer.start()

    def end(self, result: CommandResult) -> None:
        self.reset()
        self._result = result

    def reset(self) -> None:
        self._timer.stop()
        self._name = ''
        self._result = None
        self.is_stopping = self.is_shown_as_running = False

    def forget_result(self) -> None:
        "A command that runs stays."
        self._result = None

    def describe_before_the_download(self, name: str) -> str:
        return self.tr('When the files are there, the command {} from config.json runs.').format(name)

    def describe(self) -> str:
        "@return: Empty if there is nothing to say. A failure has a message of its own."
        if self.is_shown_as_running:
            return self.tr(
                'The command {} from config.json is still running. This can take some minutes. If you close Moodle-DL,'
                ' it ends too.'
            ).format(self._name)
        if self._result is None or self._result.failure is not None:
            return ''
        if self._result.is_stopped:
            return self.tr('You stopped the command {}. It runs again after the next download.').format(
                self._result.name
            )
        return self.tr('The command {} has run.').format(self._result.name)

    def describe_wait_for_a_scan(self) -> str:
        if not self.is_shown_as_running:
            return self.tr('The scan starts by itself after that.')
        return self.tr(
            'The command {} from config.json is still running. The scan starts by itself after that.'
        ).format(self._name)

    def describe_wait_for_a_download(self) -> str:
        if not self.is_shown_as_running:
            return self.tr('The download starts by itself after that.')
        return self.tr(
            'The command {} from config.json is still running. The download starts by itself after that.'
        ).format(self._name)


class CommandMessage(Message):
    "Why the command has failed"

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName('command_message')

    def show_failure(self, error: PostSyncCommandError) -> None:
        self.show_text('\n'.join([self._explain(error), *self._tell_more(error)]), 'warning')

    def _explain(self, error: PostSyncCommandError) -> str:
        if error.kind is CommandFailureKind.WRONG_ENTRY:
            return self.tr(
                'Your files are saved, but no command ran after the download: the entry post_sync_command in'
                ' config.json is not written correctly. Correct it there, or delete this line.'
            )
        what_happened = self.tr('Your files are saved, but the command {} from config.json did not work.').format(
            error.name
        )
        reason = {
            CommandFailureKind.NOT_FOUND: self.tr('The program was not found on this computer.'),
            CommandFailureKind.NOT_STARTED: self.tr('This computer could not start it.'),
            CommandFailureKind.EXIT_STATUS: self.tr('It ended with error {}.').format(error.exit_status),
            CommandFailureKind.TIME_LIMIT: self.tr(
                'It was ended after one hour, because other runs have to wait for it.'
            ),
            CommandFailureKind.KILLED: self.tr('Something else on this computer ended it.'),
        }[error.kind]
        if error.kind is CommandFailureKind.TIME_LIMIT:
            advice = self.tr('If it needs longer, start it once yourself.')
        else:
            advice = self.tr('Check the script or the command. It runs again after the next download.')
        return f'{what_happened} {reason} {advice}'

    def _tell_more(self, error: PostSyncCommandError) -> list[str]:
        lines = []
        if error.last_line:
            lines.append(self.tr('Last line of its output: {}').format(error.last_line))
        if log_path := path_of_log_file():
            lines.append(self.tr('The log has more details: {}').format(log_path))
        elif error.last_line:
            lines.append(self.tr('The terminal in which you started Moodle-DL shows more.'))
        return lines


class CommandSettings(QWidget):
    "Only shows the command. A field would invite students to paste commands from the internet."

    def __init__(self, spacing: int) -> None:
        super().__init__()
        self.setObjectName('command_settings')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(spacing)
        layout.addWidget(separator())
        section = Section(self.tr('Command after a download'), 'terminal')
        self.explanation = text_label('', 'help')
        section.content.addWidget(self.explanation)
        self.wrong_entry_message = Message()
        section.content.addWidget(self.wrong_entry_message)
        layout.addWidget(section)
        self.hide()

    def show_command(self, config: ConfigHelper) -> None:
        self.wrong_entry_message.clear()
        try:
            command = read_post_sync_command(config)
        except PostSyncCommandError:
            self.explanation.hide()
            self.wrong_entry_message.show_text(
                self.tr(
                    'No command runs after a download, because the entry post_sync_command in config.json is not'
                    ' written correctly.'
                ),
                'warning',
                is_announced=False,
            )
            self.show()
            return
        if command is not None:
            self.explanation.setText(
                self.tr(
                    'If a download brings something new, Moodle-DL then starts {} on this computer, also in runs in'
                    ' the background. The whole command stands in config.json under post_sync_command.'
                ).format(command.name)
            )
        self.explanation.show()
        self.setVisible(command is not None)
