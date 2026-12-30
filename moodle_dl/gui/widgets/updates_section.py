import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QPushButton

from moodle_dl.core.updates import PAGE_OF_THE_RELEASE
from moodle_dl.gui.accessibility import announce
from moodle_dl.gui.open_link import open_link
from moodle_dl.gui.theme import ICON_IN_A_CARD, SPACE, SPACE_MEDIUM, set_kind
from moodle_dl.gui.updates import Step, Updates, date_of_version, date_text
from moodle_dl.gui.widgets.adaptive import FlowRow
from moodle_dl.gui.widgets.forms import LabelWithInfo, Section, button, option, text_label
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.widgets.text_with_buttons import TextWithButtons
from moodle_dl.gui.widgets.update_buttons import UpdateButtons
from moodle_dl.version import __version__


class _Card(TextWithButtons):
    def __init__(self, name: str) -> None:
        super().__init__(ICON_IN_A_CARD, (SPACE, SPACE_MEDIUM, SPACE, SPACE_MEDIUM))
        self.setObjectName(name)
        set_kind(self, 'card')
        self.sentence = text_label('')

    def show_state(self, icon: str, color_role: str, text: str) -> None:
        self.set_icon(icon, color_role)
        self.sentence.setText(text)
        self.setAccessibleDescription(text)

    def text(self) -> str:
        return self.sentence.text()


class UpdatesSection(Section):
    "The state of both kinds of updates, their buttons, and the switch for the weekly look."

    def __init__(self, updates: Updates) -> None:
        super().__init__(self.tr('Updates'), 'refresh-cw')
        self._updates = updates
        # Whether the entry in the navigation is there
        self._is_hint_shown = False
        self._shown_step = updates.step
        self._has_unseen_failure = False
        self._build_program_card()
        self._build_videos_card()
        self._build_look()
        self.weekly_look = QCheckBox(self.tr('Look for updates once a week'))
        self.weekly_look.setObjectName('weekly_look')
        self.content.addLayout(option(self.weekly_look, self._describe_weekly_look()))
        updates.changed.connect(self.show_state)
        updates.look_finished.connect(self._show_result_of_look)
        self.show_state()

    def _build_program_card(self) -> None:
        self.program_card = _Card('program_card')
        name = f'Moodle-DL {__version__}'
        self.program_card.setAccessibleName(name)
        self.program_card.texts.addWidget(text_label(name, 'heading'))
        self.program_card.texts.addWidget(self.program_card.sentence)
        text = self.tr('Open download page') if self._updates.can_update_videos else self.tr('What is new')
        self.release_btn = button('open_release', text, 'globe')
        self.release_btn.clicked.connect(
            lambda: open_link(PAGE_OF_THE_RELEASE.format(self._updates.new_program.version))
        )
        self.program_card.add_button(self.release_btn)
        self.content.addWidget(self.program_card)

    def _build_videos_card(self) -> None:
        self.videos_card = _Card('videos_card')
        name = self.tr('Videos')
        self.videos_card.setAccessibleName(name)
        self.videos_card.texts.addLayout(
            LabelWithInfo(
                name,
                'heading',
                'videos_card',
                self.tr(
                    'Moodle-DL uses the free program yt-dlp for videos from other websites, for example YouTube. These'
                    ' websites change often, and then it needs an update. The update comes from pypi.org. Moodle-DL'
                    ' checks that it arrived complete and tries it before it uses it. If it does not work, the old'
                    ' part stays.'
                ),
            )
        )
        self.videos_card.texts.addWidget(self.videos_card.sentence)
        self.update_buttons = UpdateButtons(self.videos_card, self._updates, 'in_settings')
        self.content.addWidget(self.videos_card)
        self.videos_card.setVisible(self._updates.can_update_videos)

    def _build_look(self) -> None:
        self.look_message = Message()
        self.look_message.setObjectName('look_message')
        self.content.addWidget(self.look_message)
        row = FlowRow()
        self.look_btn = button('look_for_updates', self.tr('Look for updates now'), 'search')
        self.look_btn.clicked.connect(self._on_look)
        self.remind_btn = button('remind_me', self.tr('Remind me in 4 weeks'), 'clock', 'flat')
        self.remind_btn.clicked.connect(self._on_remind)
        for look_button in (self.look_btn, self.remind_btn):
            row.add(look_button)
        self.content.addWidget(row)

    def _describe_weekly_look(self) -> str:
        if self._updates.can_update_videos:
            return self.tr(
                'When you open it, Moodle-DL then asks github.com and pypi.org. They see only your internet address,'
                ' as every website does, and nothing about your account or your courses. Only what you click is'
                ' installed.'
            )
        return self.tr(
            'When you open it, Moodle-DL then asks github.com. It sees only your internet address, as every website'
            ' does, and nothing about your account or your courses.'
        )

    def open_page(self) -> None:
        "The page of the settings is shown."
        if self._updates.is_looking:
            self._show_that_it_looks()
        elif self._has_unseen_failure:
            self._show_failed_look()
        else:
            self.look_message.clear()
        self._has_unseen_failure = False
        self.show_saved_look()
        self.show_state()

    def show_saved_look(self) -> None:
        self.weekly_look.setChecked(self._updates.is_weekly_look_wanted)

    def show_hint(self, is_shown: bool) -> None:
        self._is_hint_shown = is_shown
        self.remind_btn.setVisible(is_shown and not self._updates.is_looking)

    def first_button(self) -> QPushButton:
        if not self.release_btn.isHidden():
            return self.release_btn
        return self.update_buttons.first() or self.look_btn

    def show_state(self) -> None:
        self._show_program()
        if self._updates.can_update_videos:
            self._show_videos()
        self.look_btn.setVisible(not self._updates.is_looking)
        self.remind_btn.setVisible(self._is_hint_shown and not self._updates.is_looking)

    def _show_program(self) -> None:
        program = self._updates.new_program
        looked_at = self._updates.program_looked_at
        if program is not None:
            text = self.tr('Version {} is there.').format(program.version)
            text += ' ' + self._how_to_update(program.file_name)
            self.program_card.show_state('refresh-cw', 'accent', text)
        elif looked_at is None:
            text = self.tr('Moodle-DL has not looked for updates yet.')
            self.program_card.show_state('clock', 'muted', text)
        else:
            self.program_card.show_state('circle-check', 'success', self._nothing_newer(looked_at))
        self.release_btn.setVisible(program is not None)
        self.release_btn.setAccessibleDescription(self.program_card.text())

    def _how_to_update(self, file_name: str) -> str:
        if not file_name:
            return self.tr('Update Moodle-DL in the same way as you installed it.')
        if sys.platform == 'win32':
            text = self.tr(
                'Download the file {}, close Moodle-DL and open the file. Your course files, settings and login stay.'
                ' Windows may warn you again, as it did the first time.'
            )
        elif sys.platform == 'darwin':
            text = self.tr(
                'Download the file {}, close Moodle-DL, open the file and drag Moodle-DL to Applications again. Choose'
                ' "Replace". Your course files, settings and login stay. After that you have to allow Moodle-DL once'
                ' more, as you did the first time.'
            )
        else:
            text = self.tr(
                'Download the file {}, close Moodle-DL and put the new file in the place of the old one. Allow it to'
                ' run, as you did the first time. Your course files, settings and login stay.'
            )
        return text.format(file_name)

    def _nothing_newer(self, looked_at) -> str:
        return self.tr('There was no newer update at the last look on {}.').format(date_text(looked_at))

    def _show_videos(self) -> None:
        step = self._updates.step
        newer = self._updates.new_version_for_videos
        looked_at = self._updates.videos_looked_at
        if step in (Step.RUNNING, Step.INSTALLED, Step.FAILED):
            text, level = self._updates.describe_step()
            icon = {
                Step.RUNNING: 'loader-circle',
                Step.INSTALLED: 'circle-check',
                Step.FAILED: 'triangle-alert' if level == 'warning' else 'circle-alert',
            }[step]
            role = 'accent' if step is Step.RUNNING else level
        else:
            text = self.tr('The part of Moodle-DL that downloads videos is from {}.').format(
                date_of_version(self._updates.version_for_videos)
            )
            icon, role = 'clock', 'muted'
            if newer is not None:
                text += ' ' + self.tr('There is a newer one from {}.').format(date_of_version(newer))
                icon, role = 'refresh-cw', 'accent'
            elif looked_at is not None:
                text += ' ' + self._nothing_newer(looked_at)
                icon, role = 'circle-check', 'success'
        self.videos_card.show_state(icon, role, text)
        self.update_buttons.show(newer is not None or looked_at is None, text)
        if step is not self._shown_step:
            self._shown_step = step
            if self.isVisible():
                announce(self.videos_card, text)

    def _on_look(self) -> None:
        self._show_that_it_looks()
        # Before the button is hidden, because Qt would give the focus to the next control.
        self.look_message.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.look_message.setFocus()
        self._updates.look_now()

    def _show_that_it_looks(self) -> None:
        self.look_message.show_text(self.tr('Looking for updates...'))

    def _show_failed_look(self) -> None:
        self.look_message.show_text(
            self.tr('Moodle-DL could not look for all updates. Check your internet connection and try again.'),
            'error',
            is_announced=self.isVisible(),
        )

    def _show_result_of_look(self) -> None:
        if self.isVisible() and self.window().focusWidget() is self.look_message:
            self.look_btn.setFocus()
        self.look_message.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._has_unseen_failure = self._updates.has_look_failed and not self.isVisible()
        if self._updates.has_look_failed:
            self._show_failed_look()
        else:
            self.look_message.clear()
            if self.isVisible():
                cards = [card for card in (self.program_card, self.videos_card) if not card.isHidden()]
                announce(self, ' '.join(f'{card.accessibleName()}: {card.text()}' for card in cards))

    def _on_remind(self) -> None:
        self.look_btn.setFocus()
        self._updates.be_quiet()
        self.look_message.show_text(
            self.tr('The hint comes back in 4 weeks. You can get updates here at any time.'), 'success'
        )
