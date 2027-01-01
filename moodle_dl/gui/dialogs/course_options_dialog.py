from contextlib import suppress

from PySide6.QtCore import Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from moodle_dl.config import ConfigHelper, exclude_sections, own_name_from
from moodle_dl.gui.theme import SPACE, SPACE_LARGE, SPACE_MEDIUM, SPACE_SMALL, set_kind
from moodle_dl.gui.widgets.forms import ElidedCheckBox, Section, button, field, let_the_page_scroll_over, text_label
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.widgets.page_scroll import PageScroll, bring_into_sight
from moodle_dl.gui.widgets.row_keys import RowKeys
from moodle_dl.gui.worker_slot import WorkerSlot
from moodle_dl.gui.workers import FetchSectionsWorker
from moodle_dl.shown_settings import ShownSettings


class CourseOptionsDialog(QDialog):
    """Dialog for per-course customization (custom name, directory structure, section exclusion)."""

    def __init__(self, config: ConfigHelper, opts, course_id: int, course_name: str, parent=None) -> None:
        super().__init__(parent)
        self.config = config
        self.opts = opts
        self.course_id = course_id
        self.course_name = course_name
        self._workers = WorkerSlot(self)
        self._section_keys = RowKeys(self, self.tr('The arrow keys lead to the other sections.'))
        self._section_checkboxes = {}
        self._shown_ticks: dict[int, bool] = {}

        self.setWindowTitle(self.tr('Options for: {}').format(course_name))
        self.setMinimumSize(400, 360)
        letter = self.fontMetrics().averageCharWidth()
        self.resize(max(500, min(65 * letter, 900)), max(580, 32 * self.fontMetrics().height()))

        self._setup_ui()
        self._load_options()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_LARGE, SPACE_LARGE, SPACE_LARGE, SPACE_LARGE)
        layout.setSpacing(SPACE)
        scroll = PageScroll()
        layout.addWidget(scroll, 1)
        scroll.content.addWidget(text_label(self.course_name, 'headline'))
        self.custom_name_input = QLineEdit()
        self.custom_name_input.setPlaceholderText(self.course_name)
        scroll.content.addLayout(
            field(
                'overwrite_name_with',
                self.tr('Own folder name'),
                self.custom_name_input,
                self.tr('Leave it empty to use the name from Moodle.'),
            )
        )
        self.cb_create_dir = QCheckBox(self.tr('Create a folder for each section'))
        self.cb_create_dir.setObjectName('create_directory_structure')
        self.cb_create_dir.setChecked(True)
        scroll.content.addWidget(self.cb_create_dir)

        self._add_open_attempts(scroll)

        section_choice = Section(self.tr('Sections'))
        self.sections_hint = text_label('', 'help')
        section_choice.content.addWidget(self.sections_hint)
        self.sections_status = Message()
        section_choice.content.addWidget(self.sections_status)
        self.sections_list = QFrame()
        set_kind(self.sections_list, 'card')
        self.sections_list.hide()
        self.sections_list_layout = QVBoxLayout(self.sections_list)
        self.sections_list_layout.setContentsMargins(SPACE_MEDIUM, SPACE_SMALL, SPACE_MEDIUM, SPACE_SMALL)
        self.sections_list_layout.setSpacing(0)
        section_choice.content.addWidget(self.sections_list)
        self.load_sections_btn = button('load_sections', self.tr('Load sections'), 'refresh-cw')
        self.load_sections_btn.clicked.connect(self._on_fetch_sections)
        section_choice.content.addWidget(self.load_sections_btn, 0, Qt.AlignmentFlag.AlignLeft)
        scroll.content.addWidget(section_choice)
        scroll.content.addStretch()

        buttons = QHBoxLayout()
        buttons.addStretch()
        self.cancel_btn = button('cancel', self.tr('Cancel'))
        self.cancel_btn.clicked.connect(self.reject)
        buttons.addWidget(self.cancel_btn)
        self.save_btn = button('save_course_options', self.tr('Save'), 'save', 'primary')
        self.save_btn.setDefault(True)
        self.save_btn.clicked.connect(self._on_save)
        buttons.addWidget(self.save_btn)
        layout.addLayout(buttons)

    def _add_open_attempts(self, scroll: PageScroll) -> None:
        self.open_attempts_choice = QComboBox()
        if self.config.get_download_open_quiz_attempts():
            as_for_all = self.tr('As for all courses (now: yes)')
        else:
            as_for_all = self.tr('As for all courses (now: no)')
        self.open_attempts_choice.addItem(as_for_all, None)
        self.open_attempts_choice.addItem(self.tr('Yes, in this course'), True)
        self.open_attempts_choice.addItem(self.tr('No, not in this course'), False)
        let_the_page_scroll_over([self.open_attempts_choice])
        # The same words as OPEN_ATTEMPTS_WARNING
        risk = self.tr(
            'Risk: if the time of an attempt is over, Moodle can hand it in because Moodle-DL reads it.'
            ' Moodle-DL avoids this, but can not rule it out.'
        )
        choice = field(
            'download_open_quiz_attempts',
            self.tr('Save open quiz attempts'),
            self.open_attempts_choice,
            risk,
            # The same words as on the page What to download
            more=self.tr(
                'Each scan then also reads the questions and your answers so far. Moodle-DL leaves out attempts with'
                ' less than ten minutes left, and all open attempts of a course that has an exam with the Safe Exam'
                ' Browser. But a teacher can change the time during a scan. An attempt that is handed in stays handed'
                ' in, and depending on the quiz, Moodle can also mark it as never handed in.'
            ),
        )
        self.no_quizzes_message = Message()
        choice.addSpacing(SPACE_SMALL)
        choice.addWidget(self.no_quizzes_message)
        scroll.content.addLayout(choice)
        if self.config.get_download_quizzes():
            self.no_quizzes_message.clear()
        else:
            no_quizzes = self.tr(
                'Moodle-DL saves no quizzes at the moment. For that, tick Quizzes under What to download.'
            )
            self.no_quizzes_message.show_text(no_quizzes, 'info', is_announced=False)
            # Nothing is read out loud when the window opens.
            self.open_attempts_choice.setAccessibleDescription(f'{risk} {no_quizzes}')

    def _load_options(self) -> None:
        """Load existing per-course options from config."""
        own_choice = self.config.get_own_choice_of_open_quiz_attempts(self.course_id)
        self.open_attempts_choice.setCurrentIndex(self.open_attempts_choice.findData(own_choice))
        course_opts = self.config.get_options_of_course(self.course_id)
        self.custom_name_input.setText(self.config.get_own_name_of_course(self.course_id) or '')
        self._loaded_name = self.custom_name_input.text()
        self.cb_create_dir.setChecked(course_opts.get('create_directory_structure', True))
        self._shown_settings = ShownSettings(self._settings(), course_opts)
        excluded = len(self.config.get_excluded_sections(self.course_id))
        if excluded:
            hint = self.tr('Left out now: {}. Load the sections to change that.').format(excluded)
        else:
            hint = self.tr('All sections are downloaded. Load them to leave some out.')
        self.sections_hint.setText(hint)

    def _settings(self) -> dict[str, bool | None]:
        return {
            'create_directory_structure': self.cb_create_dir.isChecked(),
            # None if the course follows the choice for all courses
            'download_open_quiz_attempts': self.open_attempts_choice.currentData(),
        }

    def _on_fetch_sections(self) -> None:
        """Fetch sections from Moodle for this course."""
        self.load_sections_btn.setEnabled(False)
        self.setCursor(QCursor(Qt.CursorShape.BusyCursor))
        self.sections_status.show_text(self.tr('The sections are loading...'), 'info')

        self._workers.start(
            FetchSectionsWorker(self.config, self.opts, self.course_id),
            {'sections_fetched': self._on_sections_fetched, 'error_occurred': self._on_sections_error},
        )

    def _on_sections_fetched(self, sections: list) -> None:
        """Populate section checkboxes."""
        self.load_sections_btn.setEnabled(True)
        self.unsetCursor()
        self.sections_status.clear()
        self.sections_hint.setText(self.tr('Untick a section to leave it out.'))

        # Clear existing checkboxes
        for cb in self._section_checkboxes.values():
            row = cb.parentWidget()
            self.sections_list_layout.removeWidget(row)
            row.deleteLater()
        self._section_checkboxes.clear()
        self.sections_list.setVisible(bool(sections))
        self.load_sections_btn.setText(self.tr('Load sections again'))

        # Load excluded sections from config
        excluded = self.config.get_excluded_sections(self.course_id)

        for section in sections:
            section_id = section['id']
            if section_id in self._section_checkboxes:
                continue
            cb = ElidedCheckBox(str(section.get('name') or '') or self.tr('Section {}').format(section_id))
            cb.setObjectName(f'section_{section_id}')
            cb.setChecked(section_id not in excluded)
            cb.setAccessibleDescription(f'ID {section_id}')
            row = QWidget()
            columns = QHBoxLayout(row)
            columns.setContentsMargins(0, 0, SPACE_SMALL, 0)
            columns.addWidget(cb, 1)
            id_label = QLabel(f'ID {section_id}')
            set_kind(id_label, 'help')
            columns.addWidget(id_label)
            self.sections_list_layout.addWidget(row)
            self._section_checkboxes[section_id] = cb
        self._shown_ticks = {section_id: cb.isChecked() for section_id, cb in self._section_checkboxes.items()}
        self._section_keys.set_rows([[cb] for cb in self._section_checkboxes.values()], after=self.open_attempts_choice)

    def _on_sections_error(self, error_msg: str) -> None:
        self.load_sections_btn.setEnabled(True)
        self.unsetCursor()
        self.sections_status.show_text(self.tr('The sections could not be loaded: {}').format(error_msg), 'error')

    def _on_save(self) -> None:
        """Save per-course options to config."""
        try:
            with self.config.in_one_write():
                self._save_what_the_user_changed()
        except OSError as error:
            self.sections_status.show_failed_save(error)
            bring_into_sight(self.sections_status)
            return
        self.accept()

    def _save_what_the_user_changed(self) -> None:
        changes = self._shown_settings.leave_out_changes_of_others(
            self._settings(), self.config.get_options_of_course(self.course_id)
        )
        removed_keys = []
        if changes.get('download_open_quiz_attempts', False) is None:
            removed_keys.append('download_open_quiz_attempts')
            del changes['download_open_quiz_attempts']
        typed_name = self.custom_name_input.text()
        if typed_name != self._loaded_name:
            with suppress(ValueError):  # An unusable name changes nothing.
                changes['overwrite_name_with'] = own_name_from(typed_name, self.course_name)
        if self._section_checkboxes:
            ticks = {section_id: cb.isChecked() for section_id, cb in self._section_checkboxes.items()}
            changed_ids = [section_id for section_id, tick in ticks.items() if tick != self._shown_ticks[section_id]]
            changes['excluded_sections'] = exclude_sections(
                self.config.get_excluded_sections(self.course_id),
                changed_ids,
                [section_id for section_id in changed_ids if ticks[section_id]],
            )
        self.config.update_options_of_course(self.course_id, changes, removed_keys)
