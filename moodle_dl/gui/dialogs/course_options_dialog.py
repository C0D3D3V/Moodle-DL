from PySide6.QtCore import Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLineEdit, QVBoxLayout

from moodle_dl.config import ConfigHelper, exclude_sections
from moodle_dl.gui.theme import SPACE, SPACE_LARGE, SPACE_SMALL
from moodle_dl.gui.widgets.forms import ElidedCheckBox, PageScroll, Section, button, field, text_label
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.workers import FetchSectionsWorker


class CourseOptionsDialog(QDialog):
    """Dialog for per-course customization (custom name, directory structure, section exclusion)."""

    def __init__(self, config: ConfigHelper, opts, course_id: int, course_name: str, parent=None) -> None:
        super().__init__(parent)
        self.config = config
        self.opts = opts
        self.course_id = course_id
        self.course_name = course_name
        self._sections_worker = None
        self._section_checkboxes = {}

        self.setWindowTitle(self.tr('Options for: {}').format(course_name))
        self.setMinimumSize(400, 360)
        self.resize(500, 580)

        self._setup_ui()
        self._load_options()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_LARGE, SPACE_LARGE, SPACE_LARGE, SPACE_LARGE)
        layout.setSpacing(SPACE)
        layout.addWidget(text_label(self.course_name, 'headline'))

        scroll = PageScroll()
        layout.addWidget(scroll, 1)
        self.custom_name_input = QLineEdit()
        self.custom_name_input.setPlaceholderText(self.course_name)
        scroll.content.addLayout(
            field(
                self.tr('Own folder name'),
                self.custom_name_input,
                self.tr('Leave it empty to use the name from Moodle.'),
            )
        )
        self.cb_create_dir = QCheckBox(self.tr('Create a folder for each section'))
        self.cb_create_dir.setChecked(True)
        scroll.content.addWidget(self.cb_create_dir)

        section_choice = Section(self.tr('Sections'))
        self.sections_hint = text_label('', 'help')
        section_choice.content.addWidget(self.sections_hint)
        self.sections_status = Message()
        section_choice.content.addWidget(self.sections_status)
        self.sections_list_layout = QVBoxLayout()
        self.sections_list_layout.setSpacing(SPACE_SMALL)
        section_choice.content.addLayout(self.sections_list_layout)
        self.load_sections_btn = button(self.tr('Load sections'), 'refresh-cw')
        self.load_sections_btn.clicked.connect(self._on_fetch_sections)
        section_choice.content.addWidget(self.load_sections_btn, 0, Qt.AlignmentFlag.AlignLeft)
        scroll.content.addWidget(section_choice)
        scroll.content.addStretch()

        buttons = QHBoxLayout()
        buttons.addStretch()
        self.cancel_btn = button(self.tr('Cancel'))
        self.cancel_btn.clicked.connect(self.reject)
        buttons.addWidget(self.cancel_btn)
        self.save_btn = button(self.tr('Save'), 'save', 'primary')
        self.save_btn.setDefault(True)
        self.save_btn.clicked.connect(self._on_save)
        buttons.addWidget(self.save_btn)
        layout.addLayout(buttons)

    def _load_options(self) -> None:
        """Load existing per-course options from config."""
        course_opts = self.config.get_options_of_course(self.course_id)
        self.custom_name_input.setText(course_opts.get('overwrite_name_with') or '')
        self.cb_create_dir.setChecked(course_opts.get('create_directory_structure', True))
        excluded = len(self._excluded_sections())
        if excluded:
            hint = self.tr('Left out now: {}. Load the sections to change that.').format(excluded)
        else:
            hint = self.tr('All sections are downloaded. Load them to leave some out.')
        self.sections_hint.setText(hint)

    def _on_fetch_sections(self) -> None:
        """Fetch sections from Moodle for this course."""
        self.load_sections_btn.setEnabled(False)
        self.setCursor(QCursor(Qt.CursorShape.BusyCursor))
        self.sections_status.show_text(self.tr('The sections are loading...'), 'info')

        self._sections_worker = FetchSectionsWorker(self.config, self.opts, self.course_id)
        self._sections_worker.sections_fetched.connect(self._on_sections_fetched)
        self._sections_worker.error_occurred.connect(self._on_sections_error)
        self._sections_worker.start()

    def _on_sections_fetched(self, sections: list) -> None:
        """Populate section checkboxes."""
        self.load_sections_btn.setEnabled(True)
        self.unsetCursor()
        self.sections_status.clear()
        self.sections_hint.setText(self.tr('Untick a section to leave it out.'))

        # Clear existing checkboxes
        for cb in self._section_checkboxes.values():
            self.sections_list_layout.removeWidget(cb)
            cb.deleteLater()
        self._section_checkboxes.clear()

        # Load excluded sections from config
        excluded = self._excluded_sections()

        for section in sections:
            section_id = section['id']
            cb = ElidedCheckBox(section.get('name') or self.tr('Section {}').format(section_id))
            cb.setAccessibleDescription(f'ID {section_id}')
            cb.setChecked(section_id not in excluded)
            self.sections_list_layout.addWidget(cb)
            self._section_checkboxes[section_id] = cb

    def _on_sections_error(self, error_msg: str) -> None:
        self.load_sections_btn.setEnabled(True)
        self.unsetCursor()
        self.sections_status.show_text(self.tr('The sections could not be loaded: {}').format(error_msg), 'error')

    def _on_save(self) -> None:
        """Save per-course options to config."""
        changes = {
            'overwrite_name_with': self.custom_name_input.text().strip() or None,
            'create_directory_structure': self.cb_create_dir.isChecked(),
        }
        if self._section_checkboxes:
            chosen_ids = [section_id for section_id, cb in self._section_checkboxes.items() if cb.isChecked()]
            changes['excluded_sections'] = exclude_sections(
                self._excluded_sections(), list(self._section_checkboxes), chosen_ids
            )
        self.config.update_options_of_course(self.course_id, changes)
        self.accept()

    def _excluded_sections(self) -> list[int]:
        return self.config.get_options_of_course(self.course_id).get('excluded_sections') or []
