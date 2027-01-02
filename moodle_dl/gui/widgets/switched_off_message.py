import contextlib
import logging
from collections.abc import Callable, Mapping, Sequence

from PySide6.QtCore import QCoreApplication, QObject, Qt, Signal
from PySide6.QtWidgets import QWidget

from moodle_dl.config import ConfigHelper
from moodle_dl.config_schema import view_logging_option
from moodle_dl.error_text import describe_error
from moodle_dl.gui.accessibility import announce
from moodle_dl.gui.widgets.forms import button
from moodle_dl.gui.widgets.long_lists import join_first_names
from moodle_dl.gui.widgets.message import Message
from moodle_dl.switched_off import ALL_LESSON_PAGES, COMMAND, OPEN_ATTEMPTS, SwitchedOff


class SwitchedOffMessage(Message):
    "On each page behind the login: what is off since a damaged config.json was replaced"

    # With the key of the option to show, empty if only options of single courses are off
    options_wanted = Signal(str)
    settings_wanted = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName('switched_off_message')
        self._switched_off = SwitchedOff()
        self.options_btn = button('choose_what_to_download', self.tr('Choose what to download'), 'graduation-cap')
        self.options_btn.clicked.connect(lambda: self.options_wanted.emit(self._option_to_show()))
        self.add_button(self.options_btn)
        self.settings_btn = button('open_connection_settings', self.tr('Open settings'), 'settings')
        self.settings_btn.clicked.connect(self.settings_wanted)
        self.add_button(self.settings_btn)
        self.hide_btn = button('hide_switched_off', self.tr('Do not show again'), 'x')
        self.add_button(self.hide_btn)

    def show_what_is_off(
        self, switched_off: SwitchedOff, name_of_course: Callable[[int], str], is_announced: bool
    ) -> None:
        self._switched_off = switched_off
        has_content = switched_off.views or switched_off.has_open_attempts_of_all_courses or switched_off.courses
        self.options_btn.setVisible(bool(has_content))
        self.settings_btn.setVisible(bool(switched_off.servers or switched_off.weaker_checks))
        self.show_text(self._describe(switched_off, name_of_course), 'warning', is_announced)

    def _option_to_show(self) -> str:
        others = (*self._switched_off.weaker_checks, COMMAND)
        content = [key for key in self._switched_off.options if key not in others]
        return content[0] if content else ''

    def _describe(self, switched_off: SwitchedOff, name_of_course: Callable[[int], str]) -> str:
        if not switched_off.names_something:
            return describe_replaced_file(switched_off)
        lines = [
            self.tr(
                'Some options are off now, because the file with your settings (config.json) was damaged and had to be'
                ' written anew. Your files stay, and you can switch the options on again.'
            )
        ]
        views = _names_of_views(switched_off.views)
        for key, course_ids in switched_off.views_of_courses.items():
            [name] = _names_of_views([key])
            views.append(f'{name} ({join_first_names([name_of_course(course_id) for course_id in course_ids])})')
        if views:
            lines.append(
                self.tr('Not downloaded any more, because teachers see it: {names}.').format(names=', '.join(views))
            )
        if switched_off.has_open_attempts_of_all_courses:
            lines.append(self.tr('Not saved any more, because Moodle could hand it in: open quiz attempts.'))
        elif OPEN_ATTEMPTS in switched_off.courses:
            lines.append(
                self.tr('Not saved any more, because Moodle could hand it in: open quiz attempts in {courses}.').format(
                    courses=join_first_names(
                        [name_of_course(course_id) for course_id in switched_off.courses[OPEN_ATTEMPTS]],
                        follows_a_preposition=True,
                    )
                )
            )
        if switched_off.servers:
            lines.append(
                self.tr(
                    'Not downloaded any more, because others could read the key to your account: files from {servers}.'
                ).format(servers=join_first_names(list(switched_off.servers), follows_a_preposition=True))
            )
        if switched_off.weaker_checks:
            lines.append(
                self.tr(
                    'The connection is checked strictly again. If no scan works now, this can be the reason. Switched'
                    ' off: {names}.'
                ).format(names=', '.join(_names_of_checks(switched_off.weaker_checks)))
            )
        if switched_off.has_command:
            lines.append(
                self.tr(
                    'Not run any more, because a program can change all your files: the command after a download.'
                    ' You can enter it again in config.json.'
                )
            )
        return '\n'.join([*lines, *_describe_copy(switched_off)])


class SwitchedOffNotice(QObject):
    "All messages about it in one window, so that they show the same and go together."

    # Also if something is on again. Perhaps from another thread, so connect it queued
    changed = Signal()

    def __init__(
        self,
        parent: QObject,
        config: ConfigHelper,
        messages: Mapping[QWidget, SwitchedOffMessage],
        message_before_the_login: Message,
    ) -> None:
        "@param messages: With the widget that gets the focus after the message on its page was hidden, or the page"
        super().__init__(parent)
        self._config = config
        self._messages = messages
        self._message_before_the_login = message_before_the_login
        self._shown: SwitchedOff | None = None
        # What was read out loud, or stood there at the start, in the messages and before the login
        self._known = self._known_before_the_login = SwitchedOff()
        # The note of it could not be removed.
        self._hidden_for_now: SwitchedOff | None = None
        for message in messages.values():
            message.hide_btn.clicked.connect(self._hide)
        # Queued, because the config also changes in other threads, and in the middle of an action of a page.
        self.changed.connect(self.refresh, Qt.ConnectionType.QueuedConnection)
        config.on_switched_off_changed = self._refresh_soon

    def _refresh_soon(self) -> None:
        # A worker can go on with the config after its window is gone.
        with contextlib.suppress(RuntimeError):
            self.changed.emit()

    def show_at_the_start(self, is_logged_in: bool) -> None:
        switched_off = self._config.get_switched_off() or SwitchedOff()
        self._known_before_the_login = switched_off
        if is_logged_in:
            self._known = switched_off
        self.refresh()

    def refresh(self) -> None:
        switched_off = self._config.get_switched_off()
        if self._hidden_for_now is not None and (
            switched_off is None or not switched_off.has_more_than(self._hidden_for_now)
        ):
            # What is on again meanwhile can get lost once more.
            self._hidden_for_now = switched_off
            switched_off = None
        if switched_off != self._shown:
            self._shown = switched_off
            if switched_off is None:
                for message in (*self._messages.values(), self._message_before_the_login):
                    message.clear()
            else:
                for message in self._messages.values():
                    message.show_what_is_off(switched_off, self._name_of_course, is_announced=False)
                self._message_before_the_login.show_text(
                    _describe_before_the_login(switched_off), 'warning', is_announced=False
                )
        self.announce_if_new()

    def announce_if_new(self) -> None:
        "Only the page that is open reads it out loud."
        if self._shown is None:
            return
        if self._message_before_the_login.isVisible():
            if self._shown.has_more_than(self._known_before_the_login):
                self._known_before_the_login = self._shown
                announce(self._message_before_the_login, self._message_before_the_login.text())
            return
        for message in self._messages.values():
            if message.isVisible() and self._shown.has_more_than(self._known):
                self._known = self._known_before_the_login = self._shown
                announce(message, message.text())

    def _hide(self) -> None:
        for next_widget, message in self._messages.items():
            focused = message.window().focusWidget()
            if message.isVisible() and focused is not None and message.isAncestorOf(focused):
                _focus_from(next_widget, message)
        try:
            self._config.forget_switched_off()
        except OSError as error:
            logging.warning('The message about config.json comes back at the next start: %s', describe_error(error))
            self._hidden_for_now = self._shown
        self.refresh()

    def _name_of_course(self, course_id: int) -> str:
        name = ' '.join(self._config.get_saved_name_of_course(course_id).split())
        return name or QCoreApplication.translate('LeftOutCoursesMessage', 'course {id}').format(id=course_id)


def _focus_from(next_widget: QWidget, message: QWidget) -> None:
    "`next_widget` itself if it takes the focus, otherwise the next control below the message"
    if next_widget.focusPolicy() != Qt.FocusPolicy.NoFocus:
        next_widget.setFocus()
        return
    widget = message.nextInFocusChain()
    while widget is not message:
        if (
            widget.focusPolicy() & Qt.FocusPolicy.TabFocus
            and widget.isVisible()
            and widget.isEnabled()
            and next_widget.isAncestorOf(widget)
            and not message.isAncestorOf(widget)
        ):
            widget.setFocus()
            return
        widget = widget.nextInFocusChain()


def describe_replaced_file(switched_off: SwitchedOff) -> str:
    text = QCoreApplication.translate(
        'SwitchedOff', 'The file with your settings (config.json) was damaged and had to be written anew.'
    )
    return '\n'.join([text, *_describe_copy(switched_off)])


def _describe_before_the_login(switched_off: SwitchedOff) -> str:
    text = describe_replaced_file(switched_off)
    if not switched_off.names_something:
        return text
    return f'{text}\n' + QCoreApplication.translate(
        'SwitchedOff', 'Some options are off now. After the next login you see which ones.'
    )


def _describe_copy(switched_off: SwitchedOff) -> list[str]:
    if not switched_off.copy:
        return []
    return [
        QCoreApplication.translate(
            'SwitchedOff',
            'The damaged file is still in the folder as {copy}. The key to your account can still be in it, so do not'
            ' give the file to anyone.',
        ).format(copy=switched_off.copy)
    ]


def _names_of_views(keys: Sequence[str]) -> list[str]:
    "As they stand on the page Courses"
    names = {
        'download_submissions': QCoreApplication.translate('ConfigPage', 'Submissions'),
        'download_lessons': QCoreApplication.translate('ConfigPage', 'Lessons'),
        ALL_LESSON_PAGES: QCoreApplication.translate('SwitchedOff', 'Lessons: pages not reached yet'),
        view_logging_option('lti'): QCoreApplication.translate('ConfigPage', 'Videos of external tools'),
        view_logging_option('kalvidres'): QCoreApplication.translate('ConfigPage', 'Kaltura videos'),
        view_logging_option('helixmedia'): QCoreApplication.translate('ConfigPage', 'Helix Media videos'),
    }
    if 'download_lessons' in keys and ALL_LESSON_PAGES in keys:
        names['download_lessons'] = QCoreApplication.translate('SwitchedOff', 'Lessons (also pages not reached yet)')
        keys = [key for key in keys if key != ALL_LESSON_PAGES]
    return [names.get(key, key) for key in keys]


def _names_of_checks(keys: Sequence[str]) -> list[str]:
    "As they stand on the page Settings"
    names = {
        'skip_cert_verify': QCoreApplication.translate('SettingsPage', 'Do not check certificates'),
        'allow_insecure_ssl': QCoreApplication.translate('SettingsPage', 'Allow old, insecure TLS'),
        'use_all_ciphers': QCoreApplication.translate('SettingsPage', 'Allow all encryption methods'),
    }
    return [f'"{names.get(key, key)}"' for key in keys]
