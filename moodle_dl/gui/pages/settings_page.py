import math
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtGui import QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import QCheckBox, QComboBox, QFileDialog, QLineEdit, QSpinBox, QTextEdit, QVBoxLayout, QWidget

from moodle_dl.config import ConfigHelper
from moodle_dl.core.moved_folder import save_places
from moodle_dl.core.unencrypted_servers import LOOKS_LIKE_A_TOKEN, NoServerError
from moodle_dl.error_text import UNREADABLE_ADDRESS, shorten_addresses
from moodle_dl.gui.i18n import AVAILABLE_LANGUAGES
from moodle_dl.gui.theme import SPACE, SPACE_BESIDE_A_PAGE, SPACE_LARGE, WIDEST_FORM
from moodle_dl.gui.unsaved_changes import describe_loss
from moodle_dl.gui.updates import Updates
from moodle_dl.gui.widgets.adaptive import Columns
from moodle_dl.gui.widgets.command_after_download import CommandSettings
from moodle_dl.gui.widgets.folder_card import FolderCard
from moodle_dl.gui.widgets.forms import (
    LabelWithInfo,
    Section,
    add_sections,
    answer_of,
    button,
    field,
    let_the_page_scroll_over,
    lines_field,
    option,
    set_answer,
    text_label,
)
from moodle_dl.gui.widgets.info import close_explanations
from moodle_dl.gui.widgets.long_lists import join_first_names
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.widgets.page_scroll import PageScroll
from moodle_dl.gui.widgets.save_bar import SAVE_KEY, SaveBar
from moodle_dl.gui.widgets.switched_off_message import SwitchedOffMessage
from moodle_dl.gui.widgets.unreadable_fields import describe_by_message, offer_to_leave_empty
from moodle_dl.gui.widgets.updates_section import UpdatesSection
from moodle_dl.logging_setup import set_log_verbosity
from moodle_dl.run_options import (
    RUN_OPTION_DEFAULTS,
    SAVED_OPTION_LIMITS,
    format_command_line_flags,
    get_saved_run_options,
    save_run_options,
    use_changed_run_options,
)
from moodle_dl.shown_settings import ShownSettings
from moodle_dl.utils import PathTools

_SCHEME = r'\A([a-z][a-z0-9+.\-]*://)?'
_BEFORE_THE_LAST_AT = re.compile(rf'{_SCHEME}.*@', re.IGNORECASE)
_KEY_OF_UNENCRYPTED_SERVERS = 'send_token_unencrypted_to'
_BYTES_OF_A_MB = 1024 * 1024
_FOLDERS = ('download_path', 'misc_files_path')
# What the field shows as empty
_NO_SIZE = -1


def _entries_in(parts: Iterable[str]) -> list[str]:
    return [part.strip() for part in parts if part.strip()]


def _without_secrets(line: str) -> str:
    """
    For a message, which is also read out loud. Before an @ can stand a password, and a line can be a token.
    @return: Empty if nobody can tell which part is the server
    """
    shown = shorten_addresses(_BEFORE_THE_LAST_AT.sub(r'\1', line))
    if UNREADABLE_ADDRESS in shown:
        return ''
    if '@' in line:
        # Only now, because shorten_addresses() takes away what stands before an @.
        shown = re.sub(_SCHEME, r'\1...@', shown, flags=re.IGNORECASE)
    return LOOKS_LIKE_A_TOKEN.sub('...', shown)


class SettingsPage(QWidget):
    config_saved = Signal()
    switch_folder_wanted = Signal()

    def __init__(self, config: ConfigHelper, opts, updates: Updates, can_switch_folder: bool = False) -> None:
        super().__init__()
        self._can_switch_folder = can_switch_folder
        self.config = config
        self.opts = opts
        self._updates = updates
        # Below each field whose saved value nobody can read. By the key in config.json
        self._messages_about_unreadable: dict[str, Message] = {}
        # When the page was loaded or saved last
        self._shown_settings = ShownSettings({}, {})

        self._setup_ui()
        self._setup_shortcuts()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_BESIDE_A_PAGE, SPACE_LARGE, SPACE_BESIDE_A_PAGE, SPACE)
        layout.setSpacing(SPACE)
        layout.addWidget(text_label(self.tr('Settings'), 'title'))
        self.switched_off_message = SwitchedOffMessage()
        layout.addWidget(self.switched_off_message)

        self.flags_label = Message()
        self.flags_label.setObjectName('settings_flags_label')
        layout.addWidget(self.flags_label)
        scroll = PageScroll()
        scroll.setObjectName('settings_scroll_area')
        scroll.widget().setMaximumWidth(WIDEST_FORM)
        self._scroll = scroll
        self.updates_section = UpdatesSection(self._updates)
        add_sections(
            scroll.content,
            self._build_language(),
            self._build_folders(),
            self._build_file_filters(),
            self._build_websites(),
            self.updates_section,
            self._build_speed(),
            self._build_connection(),
        )
        self.command_settings = CommandSettings(scroll.content.spacing())
        scroll.content.addWidget(self.command_settings)
        scroll.content.addStretch()
        layout.addWidget(scroll, 1)

        self.save_bar = SaveBar('save_settings', self.tr('Save settings'))
        self.save_btn = self.save_bar.save_btn
        self.save_btn.clicked.connect(self._on_save)
        self.save_bar.clear_message_on_changes_in(self)
        layout.addWidget(self.save_bar)

        let_the_page_scroll_over([*self.findChildren(QSpinBox), self.lang_combo])

    def _build_language(self) -> Section:
        section = Section(self.tr('Language'), 'languages')
        self.lang_combo = QComboBox()
        for code, label in AVAILABLE_LANGUAGES:
            # 'System default' is the only label worth translating; endonyms stay as-is.
            display = self.tr('System default') if code == 'system' else label
            self.lang_combo.addItem(display, code)
        section.content.addLayout(
            field(
                'language',
                self.tr('Language of the program and of notifications'),
                self.lang_combo,
                self.tr('The program changes after a restart, notifications at once.'),
            )
        )
        return section

    def _build_folders(self) -> Section:
        section = Section(self.tr('Folders'), 'folder')
        if self._can_switch_folder:
            section.content.addLayout(self._build_folder_of_moodle_dl())
        self.download_path_input = QLineEdit()
        self.download_path_input.setReadOnly(True)
        self.browse_dl_btn = button('browse_download_path', self.tr('Browse...'))
        self.browse_dl_btn.setAccessibleName(self.tr('Choose the download folder'))
        self.browse_dl_btn.clicked.connect(self._browse_download_path)
        downloads = field(
            'download_path',
            self.tr('Downloads'),
            self.download_path_input,
            self.tr('Your course files are saved here.'),
            self.browse_dl_btn,
        )
        section.content.addLayout(self._with_message(downloads, self.browse_dl_btn, 'download_path'))
        self.misc_path_input = QLineEdit()
        self.misc_path_input.setReadOnly(True)
        self.browse_misc_btn = button('browse_misc_files_path', self.tr('Browse...'))
        self.browse_misc_btn.setAccessibleName(self.tr('Choose the database folder'))
        self.browse_misc_btn.clicked.connect(self._browse_misc_path)
        database = field(
            'misc_files_path',
            self.tr('Database and cookies'),
            self.misc_path_input,
            self.tr('Moodle-DL remembers here what it has downloaded.'),
            self.browse_misc_btn,
        )
        section.content.addLayout(self._with_message(database, self.browse_misc_btn, 'misc_files_path'))
        self.cb_restricted_filenames = QCheckBox(self.tr('Only simple characters in file names'))
        self.cb_restricted_filenames.setObjectName('restricted_filenames')
        restricted = option(self.cb_restricted_filenames, self.tr('Letters like umlauts are replaced by plain ones.'))
        section.content.addLayout(self._with_message(restricted, self.cb_restricted_filenames, 'restricted_filenames'))
        return section

    def _with_message(self, layout: QVBoxLayout, focused: QWidget, key: str) -> QVBoxLayout:
        "@param focused: What the user needs to set the value again"
        message = Message()
        message.setObjectName(f'unreadable_{key}')
        describe_by_message(focused, message)
        layout.addWidget(message)
        self._messages_about_unreadable[key] = message
        return layout

    def _build_folder_of_moodle_dl(self) -> QVBoxLayout:
        layout = LabelWithInfo(
            self.tr('Folder of Moodle-DL'),
            'label',
            'folder_of_moodle_dl',
            self.tr(
                'Each folder has its own login, courses and files. So a second folder is right for a second account.'
                ' Switching moves nothing: your files stay where they are, and you can switch back at any time.'
                ' If you want to move this folder, close Moodle-DL, move it, and choose it at the next start.'
            ),
        )
        card = FolderCard()
        card.show_folder(self.opts.path, self.tr('It opens at every start. Your settings and your login are here too.'))
        self.switch_folder_btn = button('switch_folder', self.tr('Switch folder...'))
        self.switch_folder_btn.clicked.connect(self.switch_folder_wanted)
        card.add_button(self.switch_folder_btn)
        layout.addWidget(card)
        return layout

    def _build_speed(self) -> Section:
        section = Section(self.tr('Speed'), 'gauge')
        self.spin_api_calls = self._number_field('max_parallel_api_calls')
        self.spin_downloads = self._number_field('max_parallel_downloads')
        self.spin_ytdlp = self._number_field('max_parallel_yt_dlp')
        self.spin_chunk = self._number_field('download_chunk_size')
        self.spin_chunk.setSingleStep(102400)
        self.spin_chunk.setSuffix(self.tr(' bytes'))
        section.content.addWidget(
            Columns(
                [
                    field('max_parallel_downloads', self.tr('Downloads at a time'), self.spin_downloads),
                    field('max_parallel_api_calls', self.tr('Requests to Moodle at a time'), self.spin_api_calls),
                    field('max_parallel_yt_dlp', self.tr('Videos at a time (yt-dlp)'), self.spin_ytdlp),
                    field(
                        'download_chunk_size',
                        self.tr('Size of a download step'),
                        self.spin_chunk,
                        more=self.tr('Leave this as it is, unless fast downloads use too much processor time.'),
                    ),
                ]
            )
        )
        return section

    def _number_field(self, run_option: str) -> QSpinBox:
        number_field = QSpinBox()
        number_field.setRange(1, SAVED_OPTION_LIMITS[run_option])
        number_field.setValue(getattr(self.opts, run_option))
        return number_field

    def _build_file_filters(self) -> Section:
        section = Section(self.tr('File filters'), 'filter')
        self.exclude_extensions_input = QLineEdit()
        self.exclude_extensions_input.setPlaceholderText('exe, msi, iso')
        self.spin_max_file_size = QSpinBox()
        self.spin_max_file_size.setRange(0, 102400)
        self.spin_max_file_size.setSuffix(self.tr(' MB'))
        section.content.addWidget(
            Columns(
                [
                    self._field_with_message(
                        'exclude_file_extensions',
                        self.tr('Leave out these file types'),
                        self.exclude_extensions_input,
                        self.tr('Separated by commas.'),
                        self.tr('Leave out no type'),
                    ),
                    self._field_with_message(
                        'max_file_size', self.tr('Largest file'), self.spin_max_file_size, self.tr('0 means no limit.')
                    ),
                ]
            )
        )
        return section

    def _field_with_message(
        self, key: str, label: str, widget: QWidget, help_text: str, empty_answer: str = ''
    ) -> QVBoxLayout:
        "@param empty_answer: What an empty field means, if that is an answer"
        layout = self._with_message(field(key, label, widget, help_text), widget, key)
        if empty_answer:
            answer_btn = offer_to_leave_empty(self._messages_about_unreadable[key], key, empty_answer, widget)
            # The text of an empty field does not change, so "Settings saved." would stay.
            answer_btn.clicked.connect(lambda: self.save_bar.message.clear())
        return layout

    def _build_websites(self) -> Section:
        section = Section(self.tr('Websites'), 'globe')
        self.domain_whitelist_input = lines_field('example.com\nmoodle.university.edu')
        self.domain_blacklist_input = lines_field('ads.example.com')
        section.content.addWidget(
            Columns(
                [
                    self._field_with_message(
                        'download_domains_whitelist',
                        self.tr('Download only from'),
                        self.domain_whitelist_input,
                        self.tr('One website per line. Empty means all.'),
                        self.tr('Allow all websites'),
                    ),
                    self._field_with_message(
                        'download_domains_blacklist',
                        self.tr('Never download from'),
                        self.domain_blacklist_input,
                        self.tr('One website per line.'),
                        self.tr('Leave out no website'),
                    ),
                ]
            )
        )
        return section

    def _build_connection(self) -> Section:
        section = Section(self.tr('Connection and log'), 'lock')
        self.cb_allow_insecure = QCheckBox(self.tr('Allow old, insecure TLS'))
        self.cb_all_ciphers = QCheckBox(self.tr('Allow all encryption methods'))
        self.cb_skip_cert = QCheckBox(self.tr('Do not check certificates'))
        self.cb_verbose = QCheckBox(self.tr('Detailed log'))
        for config_key, checkbox, explanation in (
            (
                'allow_insecure_ssl',
                self.cb_allow_insecure,
                self.tr('Only for Moodle servers that were not updated for a long time.'),
            ),
            (
                'use_all_ciphers',
                self.cb_all_ciphers,
                self.tr('Leave this off, unless the connection fails with an error about ciphers.'),
            ),
            ('skip_cert_verify', self.cb_skip_cert, self.tr('Dangerous: others in your network could read your data.')),
            ('verbose', self.cb_verbose, self.tr('Helps to find the cause of a problem.')),
        ):
            if checkbox is self.cb_verbose:
                section.content.addLayout(self._build_unencrypted_servers())
            checkbox.setObjectName(config_key)
            section.content.addLayout(option(checkbox, explanation))
        return section

    def _build_unencrypted_servers(self) -> QVBoxLayout:
        self.unencrypted_servers_input = lines_field('files.uni.example')
        self.damaged_servers_message = Message()
        self.damaged_servers_message.setObjectName('damaged_servers_message')
        help_text = self.tr(
            'Dangerous: the key to your account is sent there, and others in the same network could read it. One'
            ' server per line. Empty means none.'
        )
        self.damaged_servers_message.text_changed.connect(
            lambda text: self.unencrypted_servers_input.setAccessibleDescription(f'{help_text} {text}'.strip())
        )
        layout = field(
            'send_token_unencrypted_to',
            self.tr('Servers without encryption'),
            self.unencrypted_servers_input,
            help_text,
        )
        layout.addWidget(self.damaged_servers_message)
        return layout

    def _setup_shortcuts(self) -> None:
        """Set up keyboard shortcuts."""
        save_shortcut = QShortcut(QKeySequence(SAVE_KEY), self)
        save_shortcut.activated.connect(self._on_save)

    def on_show(self) -> None:
        """Called when this page becomes visible. Load current settings."""
        self.save_bar.message.clear()
        close_explanations(self)
        self.updates_section.open_page()
        self.discard_changes()

    def has_unsaved_changes(self) -> bool:
        has_new_look = self.updates_section.weekly_look.isChecked() != self._updates.is_weekly_look_wanted
        return has_new_look or self._settings() != self._shown_settings.values

    def describe_unsaved_changes(self, is_closing: bool) -> str:
        text = describe_loss(self.tr('Settings'))
        is_list_kept = self.unencrypted_servers_input.toPlainText().strip()
        if is_list_kept or not self.config.is_list_of_unencrypted_servers_damaged():
            return text
        removal = self.tr('Saving also removes the damaged list of servers without encryption.')
        return f'{text} {removal} {self._name_servers_of_a_damaged_list()}'.strip()

    def discard_changes(self) -> None:
        "Shows what is saved."
        self.updates_section.show_saved_look()
        places_and_size = self._saved_places_and_size()
        self.download_path_input.setText(places_and_size['download_path'] or '')
        self.misc_path_input.setText(places_and_size['misc_files_path'] or '')
        self._show_max_file_size(places_and_size['max_file_size'])

        lang_index = self.lang_combo.findData(self.config.get_language_choice())
        self.lang_combo.setCurrentIndex(lang_index if lang_index >= 0 else 0)

        # Flags of this session are not shown, otherwise saving would make them permanent.
        run_options = {**RUN_OPTION_DEFAULTS, **get_saved_run_options(self.config)}
        self.spin_api_calls.setValue(run_options['max_parallel_api_calls'])
        self.spin_downloads.setValue(run_options['max_parallel_downloads'])
        self.spin_ytdlp.setValue(run_options['max_parallel_yt_dlp'])
        self.spin_chunk.setValue(run_options['download_chunk_size'])
        self.cb_allow_insecure.setChecked(run_options['allow_insecure_ssl'])
        self.cb_all_ciphers.setChecked(run_options['use_all_ciphers'])
        self.cb_skip_cert.setChecked(run_options['skip_cert_verify'])
        self.cb_verbose.setChecked(run_options['verbose'])
        self._show_flags_of_this_session()
        self.command_settings.show_command(self.config)

        set_answer(
            self.cb_restricted_filenames,
            None if self.config.is_unreadable('restricted_filenames') else self.config.get_restricted_filenames(),
        )

        # Load download filters. Of a list that nobody can read, a part would look like the whole one.
        exclude_ext = self._saved_list('exclude_file_extensions')
        if isinstance(exclude_ext, list):
            exclude_ext = ', '.join(exclude_ext)
        self.exclude_extensions_input.setText(exclude_ext)

        # Load domain filtering
        for key, lines in self._lists_of_websites().items():
            lines.setPlainText('\n'.join(self._saved_list(key)))
            lines.document().setModified(False)
        self._show_what_is_unreadable()
        self._show_unencrypted_servers()
        self._note_what_is_shown()

    def _saved_list(self, key: str) -> list[str] | str:
        return [] if self.config.is_unreadable(key) else self.config.get_option(key)

    def _lists_of_websites(self) -> dict[str, QTextEdit]:
        return {
            'download_domains_whitelist': self.domain_whitelist_input,
            'download_domains_blacklist': self.domain_blacklist_input,
        }

    def _show_max_file_size(self, size: int | None) -> None:
        "@param size: In MB. None shows an empty field, because 0 is an answer."
        self.spin_max_file_size.setSpecialValueText('' if size is not None else ' ')
        self.spin_max_file_size.setMinimum(0 if size is not None else _NO_SIZE)
        self.spin_max_file_size.setValue(_NO_SIZE if size is None else size)

    def _show_what_is_unreadable(self) -> None:
        websites = self.tr('The saved websites can not be read. Write them again or press the button, then save.')
        texts = {
            'download_path': self.tr('The saved folder can not be read. Choose it again and save.'),
            'misc_files_path': self.tr(
                'The saved folder can not be read. Choose the one with the file moodle_state.db again and save. In'
                ' another one, Moodle-DL does not know what it has already downloaded.'
            ),
            'restricted_filenames': self.tr(
                'The saved choice can not be read. Set the tick as it was and save, otherwise files get other names.'
            ),
            'exclude_file_extensions': self.tr(
                'The saved file types can not be read. Write them again or press the button, then save.'
            ),
            'max_file_size': self.tr('The saved size can not be read. Enter it again, or 0 for no limit, and save.'),
            'download_domains_whitelist': websites,
            'download_domains_blacklist': websites,
        }
        for key, message in self._messages_about_unreadable.items():
            if self.config.is_unreadable(key):
                message.show_text(texts[key], 'warning', is_announced=False)
            else:
                message.clear()

    def show_setting(self, key: str) -> None:
        "@param key: Of a field that can have a message about an unreadable value"
        controls = {
            'download_path': self.browse_dl_btn,
            'misc_files_path': self.browse_misc_btn,
            'restricted_filenames': self.cb_restricted_filenames,
            'exclude_file_extensions': self.exclude_extensions_input,
            'max_file_size': self.spin_max_file_size,
            **self._lists_of_websites(),
        }
        controls[key].setFocus()
        self._scroll.follow(controls[key], until=self._messages_about_unreadable[key])

    def show_permissions_changed_elsewhere(self) -> None:
        "What the user has changed here and not saved yet stays."
        shown = self._shown_settings
        if not shown.values:
            return
        on_the_page = self._settings()
        checks = {
            'allow_insecure_ssl': self.cb_allow_insecure,
            'use_all_ciphers': self.cb_all_ciphers,
            'skip_cert_verify': self.cb_skip_cert,
        }
        now = {key: self.config.get_option(key) for key in checks}
        for key, checkbox in checks.items():
            if not shown.is_changed_by_the_user(key, on_the_page):
                checkbox.setChecked(now[key])
        now[_KEY_OF_UNENCRYPTED_SERVERS] = self.config.get_servers_allowed_without_encryption()
        if not shown.is_changed_by_the_user(_KEY_OF_UNENCRYPTED_SERVERS, on_the_page):
            self._show_unencrypted_servers()
        saved = {key: value for key, value in shown.saved.items() if key not in now}
        self._shown_settings = ShownSettings({**shown.values, **now}, {**saved, **self.config.get_properties(now)})

    def _note_what_is_shown(self) -> None:
        self._shown_settings = self.config.note_what_a_page_shows(self._settings())

    def _saved_places_and_size(self) -> dict[str, Any]:
        "As the page shows them. config.json can have another form, which only a change by the user replaces."
        download_path, misc_files_path = self.config.get_folders_for_a_message()
        values = {
            # Without --path, the folder is only a dot.
            'download_path': PathTools.absolute_path(download_path),
            'misc_files_path': PathTools.absolute_path(misc_files_path),
            # Rounded up, because 0 means unlimited.
            'max_file_size': math.ceil(self.config.get_max_file_size() / _BYTES_OF_A_MB),
        }
        return {key: None if self.config.is_unreadable(key) else value for key, value in values.items()}

    def _settings(self) -> dict[str, Any]:
        """
        By their keys in config.json. The folders and the largest file size are as in _saved_places_and_size().
        @return: None for each field that is empty because nobody can read its value, until the user sets it
        """
        size = self.spin_max_file_size.value()
        return {
            'download_path': self._folder_in(self.download_path_input, 'download_path'),
            'misc_files_path': self._folder_in(self.misc_path_input, 'misc_files_path'),
            'max_file_size': None if size == _NO_SIZE else size,
            'language': self.lang_combo.currentData(),
            **self._run_options(),
            'restricted_filenames': answer_of(self.cb_restricted_filenames),
            'exclude_file_extensions': self._list_in(
                'exclude_file_extensions',
                self.exclude_extensions_input.text().split(','),
                self.exclude_extensions_input.isModified(),
            ),
            **{
                key: self._list_in(key, lines.toPlainText().splitlines(), lines.document().isModified())
                for key, lines in self._lists_of_websites().items()
            },
            _KEY_OF_UNENCRYPTED_SERVERS: [
                line for line in self.unencrypted_servers_input.toPlainText().splitlines() if line.strip()
            ],
        }

    def _folder_in(self, line: QLineEdit, key: str) -> str | None:
        return line.text().strip() or (None if self.config.is_unreadable(key) else '')

    def _list_in(self, key: str, texts: list[str], is_modified: bool) -> list[str] | None:
        "An empty list is an answer too, if the user has written and deleted something."
        entries = _entries_in(texts)
        return None if not entries and not is_modified and self.config.is_unreadable(key) else entries

    def _shows_what_is_saved(self) -> bool:
        "After a save. Another program can have changed what the user left alone."
        shown = self._settings()
        # They are written only if they have changed.
        del shown[_KEY_OF_UNENCRYPTED_SERVERS]
        places_and_size = self._saved_places_and_size()
        if {key: shown.pop(key) for key in places_and_size} != places_and_size:
            return False
        return self.config.get_properties(shown) == shown

    def _run_options(self) -> dict[str, Any]:
        return {
            'max_parallel_api_calls': self.spin_api_calls.value(),
            'max_parallel_downloads': self.spin_downloads.value(),
            'max_parallel_yt_dlp': self.spin_ytdlp.value(),
            'download_chunk_size': self.spin_chunk.value(),
            'allow_insecure_ssl': self.cb_allow_insecure.isChecked(),
            'use_all_ciphers': self.cb_all_ciphers.isChecked(),
            'skip_cert_verify': self.cb_skip_cert.isChecked(),
            'verbose': self.cb_verbose.isChecked(),
        }

    def _show_unencrypted_servers(self) -> None:
        servers = '\n'.join(self.config.get_servers_allowed_without_encryption())
        if servers != self.unencrypted_servers_input.toPlainText():
            self.unencrypted_servers_input.setPlainText(servers)
        if self.config.is_list_of_unencrypted_servers_damaged():
            text = self.tr(
                'The saved list is damaged, so no server is allowed. Write the servers into the field again and save.'
                ' Saving the empty field removes the list.'
            )
            self.damaged_servers_message.show_text(
                f'{text} {self._name_servers_of_a_damaged_list()}'.strip(), 'warning', is_announced=False
            )
        else:
            self.damaged_servers_message.clear()

    def _name_servers_of_a_damaged_list(self) -> str:
        servers = self.config.get_servers_of_a_damaged_list()
        return self.tr('It has: {}.').format(join_first_names(servers)) if servers else ''

    def _describe_lost_servers(self, damaged_list: list[str]) -> str:
        "@param damaged_list: Its readable servers, before it was saved anew"
        allowed = self.config.get_servers_allowed_without_encryption()
        lost = [server for server in damaged_list if server not in allowed]
        if allowed and not lost:
            return ''
        if allowed:
            sentences = [self.tr('The damaged list of servers without encryption was replaced.')]
        else:
            sentences = [
                self.tr('The damaged list of servers without encryption was removed, so no server is allowed any more.')
            ]
        if lost:
            sentences.append(self.tr('It also had: {}.').format(join_first_names(lost)))
        sentences.append(self.tr('To allow a server again, write it under "Servers without encryption" and save.'))
        return ' '.join(sentences)

    def show_connection(self) -> None:
        self.cb_allow_insecure.setFocus()
        self._scroll.follow(self.cb_allow_insecure, until=self.cb_skip_cert)

    def show_updates(self) -> None:
        button_of_a_card = self.updates_section.first_button()
        button_of_a_card.setFocus()
        self._scroll.follow(button_of_a_card, until=self.updates_section)

    def _show_flags_of_this_session(self) -> None:
        flags = ', '.join(format_command_line_flags(self.opts))
        if flags:
            text = self.tr('Set by a command line flag for this session: {}').format(flags)
            self.flags_label.show_text(text, is_announced=False)
        else:
            self.flags_label.clear()

    def _browse_download_path(self) -> None:
        """Open a directory chooser for the download path."""
        path = QFileDialog.getExistingDirectory(self, self.tr('Choose the download folder'))
        if path:
            self.download_path_input.setText(path)

    def _browse_misc_path(self) -> None:
        """Open a directory chooser for the config/DB path."""
        path = QFileDialog.getExistingDirectory(self, self.tr('Choose the database folder'))
        if path:
            self.misc_path_input.setText(path)

    def _on_save(self) -> None:
        has_new_language = self.lang_combo.currentData() != self.config.get_language_choice()
        was_damaged = self.config.is_list_of_unencrypted_servers_damaged()
        damaged_list = self.config.get_servers_of_a_damaged_list()
        if not self.save():
            return
        if has_new_language:
            text = self.tr('Settings saved. Restart Moodle-DL to see the new language.')
        else:
            text = self.tr('Settings saved.')
        if was_damaged:
            text = f'{text} {self._describe_lost_servers(damaged_list)}'.strip()
        self.save_bar.message.show_text(text, 'success')

    def save(self) -> bool:
        try:
            with self.config.in_one_write():
                changed_run_options = self._save_all()
        except OSError as error:
            self.save_bar.message.show_failed_save(error)
            return False
        except NoServerError as error:
            self._show_wrong_server(error)
            return False
        # For this computer and not for this folder, so it is not in config.json.
        self._updates.set_weekly_look(self.updates_section.weekly_look.isChecked())
        use_changed_run_options(self.opts, self.config, changed_run_options)
        set_log_verbosity(self.opts)
        has_unreadable_fields = any(not message.isHidden() for message in self._messages_about_unreadable.values())
        if self._shows_what_is_saved() and not has_unreadable_fields:
            self._show_unencrypted_servers()
            self._note_what_is_shown()
        else:
            self.discard_changes()
        self.config_saved.emit()
        return True

    def _show_wrong_server(self, error: NoServerError) -> None:
        self._go_to_line(error.given)
        self.unencrypted_servers_input.setFocus()
        line = _without_secrets(error.given.strip())
        if not line:
            text = self.tr('This line is not a server. Write it like files.uni.example, one per line.')
        elif error.is_encrypted:
            text = self.tr(
                '"{line}" begins with https and needs no permission. For files without encryption, write only the'
                ' server, like files.uni.example.'
            )
        else:
            text = self.tr('"{line}" is not a server. Write it like files.uni.example, one per line.')
        self.save_bar.message.show_text(text.format(line=line), 'error')

    def _go_to_line(self, line: str) -> None:
        "A screen reader reads the line with the cursor."
        block = self.unencrypted_servers_input.document().begin()
        while block.isValid():
            if block.text() == line:
                self.unencrypted_servers_input.setTextCursor(QTextCursor(block))
                return
            block = block.next()

    def _path_to_save(self, key: str, settings: dict[str, Any]) -> str:
        if settings[key] and self._shown_settings.is_changed_by_the_user(key, settings):
            return settings[key]
        # A scan can have corrected it after the page was opened.
        return self.config.get_option(key) or ''

    def _save_all(self) -> set[str]:
        "@return: The names of the run options that changed"
        settings = self._settings()
        # Nobody has chosen another folder, so what is in the file stays there.
        kept_folders = self.config.get_properties(
            key for key in _FOLDERS if settings[key] is None and self.config.is_unreadable(key)
        )
        save_places(
            self.config,
            Path(self.opts.path),
            misc_files_path=self._path_to_save('misc_files_path', settings),
            download_path=self._path_to_save('download_path', settings),
        )
        for key, value in kept_folders.items():
            self.config.set_property(key, value)
        if self._shown_settings.is_changed_by_the_user('max_file_size', settings):
            self.config.set_property('max_file_size', settings['max_file_size'] * _BYTES_OF_A_MB)
        for key in (*_FOLDERS, 'max_file_size'):
            del settings[key]

        to_write = self._shown_settings.leave_out_changes_of_others(settings, self.config.get_properties(settings))
        if _KEY_OF_UNENCRYPTED_SERVERS in to_write:
            self.config.set_servers_allowed_without_encryption(
                to_write.pop(_KEY_OF_UNENCRYPTED_SERVERS), self._shown_settings.values[_KEY_OF_UNENCRYPTED_SERVERS]
            )
        to_write = self.config.leave_out_untouched_wrong_values(to_write, self._shown_settings)
        run_options = {name: to_write.pop(name) for name in RUN_OPTION_DEFAULTS if name in to_write}
        for key, value in to_write.items():
            self.config.set_property(key, value)
        changed_by_the_user = {name for name in run_options if run_options[name] != self._shown_settings.values[name]}
        return save_run_options(self.config, run_options) | changed_by_the_user
