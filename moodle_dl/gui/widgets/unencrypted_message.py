from PySide6.QtCore import QCoreApplication, Signal

from moodle_dl.gui.accessibility import announce
from moodle_dl.gui.pages.text_for_support import copy_text_about_files_without_encryption
from moodle_dl.gui.widgets.forms import button
from moodle_dl.gui.widgets.message import Message

_MOST_SERVERS_IN_A_TEXT = 4


def name_servers(servers: list[str]) -> str:
    "A strange Moodle can list hundreds. Then only the first ones, because the buttons have to stay on the screen."
    if len(servers) <= _MOST_SERVERS_IN_A_TEXT:
        return ', '.join(servers)
    named = servers[: _MOST_SERVERS_IN_A_TEXT - 1]
    return QCoreApplication.translate('UnencryptedMessage', '{servers} and {n} more').format(
        servers=', '.join(named), n=len(servers) - len(named)
    )


class UnencryptedMessage(Message):
    "After a run: files at servers without encryption that the user can allow. The right way, the support, comes first."

    # With the servers
    permission_wanted = Signal(list)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName('unencrypted_message')
        self._servers: list[str] = []
        self._address_of_moodle = ''
        self.support_btn = button('copy_text_for_support', self.tr('Copy a text for the support'))
        self.support_btn.clicked.connect(self._copy_text_for_support)
        self.add_button(self.support_btn)
        # The dots say that a question comes first.
        self.allow_btn = button('allow_server', '')
        self.allow_btn.clicked.connect(lambda: self.permission_wanted.emit(self._servers))
        self.add_button(self.allow_btn)

    def offer(self, server_of_each_file: list[str], address_of_moodle: str) -> None:
        "@param server_of_each_file: Nothing is shown without one."
        if not server_of_each_file:
            return
        self._servers = sorted(set(server_of_each_file))
        self._address_of_moodle = address_of_moodle
        has_one_server = len(self._servers) == 1
        self.allow_btn.setText(self.tr('Allow this server...') if has_one_server else self.tr('Allow these servers...'))
        self.show_text(
            self._describe(len(server_of_each_file)), 'warning', is_announced=self.parentWidget().isVisible()
        )

    def _describe(self, files: int) -> str:
        servers = name_servers(self._servers)
        if files == 1:
            return self.tr(
                '1 file is at {server}, a server without encryption. To load it, Moodle-DL would have to send the key'
                ' to your account there, and others in the same network could read it.'
            ).format(server=servers)
        if len(self._servers) == 1:
            return self.tr(
                '{n} files are at {server}, a server without encryption. To load them, Moodle-DL would have to send'
                ' the key to your account there, and others in the same network could read it.'
            ).format(n=files, server=servers)
        return self.tr(
            '{n} files are at servers without encryption: {servers}. To load them, Moodle-DL would have to send the key'
            ' to your account there, and others in the same network could read it.'
        ).format(n=files, servers=servers)

    def _copy_text_for_support(self) -> None:
        copied = copy_text_about_files_without_encryption(self._address_of_moodle, self._servers)
        if not self.text().endswith(copied):
            self.show_text(f'{self.text()}\n\n{copied}', self.level, is_announced=False)
        announce(self, copied)
