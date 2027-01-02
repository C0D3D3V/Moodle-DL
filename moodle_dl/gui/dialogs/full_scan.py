from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QCheckBox, QWidget

from moodle_dl.config import ConfigHelper
from moodle_dl.core.improving_pages import QUIZZES_AND_LESSONS, ImprovementResult
from moodle_dl.core.run_lock import RunLockedError
from moodle_dl.core.session import Session
from moodle_dl.gui.accessibility import announce
from moodle_dl.gui.dialogs.confirm import MessageDialog
from moodle_dl.gui.dialogs.go_on_anyway import (
    CanNotGoOnError,
    describe_another_run,
    doubt_about_the_other_run,
    go_on_anyway_button,
    make_folder_free,
)
from moodle_dl.gui.widgets.forms import option, text_label
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.widgets.page_scroll import bring_into_sight
from moodle_dl.gui.worker_slot import WorkerSlot
from moodle_dl.gui.workers import FindOldPagesWorker, ImproveOldPagesWorker


class FullScanDialog(MessageDialog):
    """
    Explains the full sync of the core, and offers to clean saved pages, with the scan or without it. It cleans by
    itself before it closes. `wants_scan` and describe_result() say what comes next.
    """

    def __init__(self, parent: QWidget, config: ConfigHelper, opts) -> None:
        switched_off = config.switched_off_parts_of_a_full_sync()
        can_scan = switched_off != {'forums', 'calendars'}
        title, text = _explain(switched_off) if can_scan else _explain_that_nothing_is_read()
        super().__init__(parent, title, text, '', 'refresh-cw' if can_scan else 'info', 'info')
        self.wants_scan = False
        self._config = config
        self._opts = opts
        self._result = ImprovementResult()
        self._number_of_pages = 0
        self._is_cleaning = False
        self._is_stopped = False
        self._is_scan_next = False
        self._workers = WorkerSlot(self)

        self.clean_box = QCheckBox(self.tr('Clean quizzes and lessons'))
        self.clean_box.setObjectName('clean_quizzes_and_lessons')
        self.clean_box.setEnabled(False)
        self.clean_box.toggled.connect(self._show_tick)
        self._explanation = text_label(self.tr('Moodle-DL is looking for pages from older versions...'), 'help')
        self._offer = QWidget()
        self._offer.setLayout(option(self.clean_box, self._explanation, self._more_about_cleaning()))
        self._offer.layout().setContentsMargins(0, 0, 0, 0)
        self.texts.addWidget(self._offer)
        # In place of the offer
        self.note = text_label('', 'help')
        self.note.hide()
        self.texts.addWidget(self.note)
        self.message = Message()
        self.go_on_btn = go_on_anyway_button()
        self.go_on_btn.clicked.connect(self._on_go_on_anyway)
        self.message.add_button(self.go_on_btn)
        self.texts.addWidget(self.message)

        self._keep_text = QCoreApplication.translate('FullScan', 'Cancel') if can_scan else self.tr('Close')
        self.keep_btn = self.add_button('keep', self._keep_text, '', True, self.reject)
        self.clean_btn = self.add_button(
            'clean_only', self.tr('Clean without a scan'), '' if can_scan else 'primary', False, self._on_clean
        )
        self.clean_btn.setEnabled(False)
        start = QCoreApplication.translate('FullScan', 'Start full scan')
        self.scan_btn = self.add_button('do_it', start, 'primary', False, self._on_start_scan, 'refresh-cw')
        self.scan_btn.setVisible(can_scan)
        self.make_room_for_the_buttons()
        self._workers.start(
            FindOldPagesWorker(Session(opts, config), QUIZZES_AND_LESSONS),
            {
                'counted': self._on_counted,
                'paths_not_settled': self._on_paths_not_settled,
                'error_occurred': self._on_count_failed,
            },
        )

    def _more_about_cleaning(self) -> str:
        return self.tr(
            'Older versions took the look of these pages from the Ruhr University Bochum and from two public services.'
            ' They do not get your name or your answers from Moodle-DL, but they see your internet address and when you'
            ' open a page. A script can also read the page it is in. Cleaning replaces only these parts and can not be'
            ' undone. Pictures and videos from other websites still load from there. Embedded websites and files,'
            ' for example a YouTube video or a PDF, become links at the end of the page.'
        )

    def describe_result(self) -> tuple[str, str]:
        "@return: What was done with the pages, and the level of the message. The text is empty if nothing was done."
        result = self._result
        sentences = [
            _count(
                result.improved,
                self.tr('1 saved page is clean now.'),
                self.tr('{} saved pages are clean now.'),
            ),
            self._describe_changed_pages(result.changed),
            _count(
                result.failed,
                self.tr(
                    '1 page could not be changed. Perhaps it is open in another program or write protected. Close it'
                    ' and press "Full scan..." again.'
                ),
                self.tr(
                    '{} pages could not be changed. Perhaps they are open in another program or write protected. Close'
                    ' them and press "Full scan..." again.'
                ),
            ),
            self.tr('The log has the names.') if result.changed or result.failed else '',
            _count(
                result.left_over,
                self.tr('You stopped. 1 page is not clean yet. "Full scan..." offers it again.'),
                self.tr('You stopped. {} pages are not clean yet. "Full scan..." offers them again.'),
            ),
        ]
        is_all_clean = not (result.changed or result.failed or result.left_over)
        return ' '.join(filter(None, sentences)), 'success' if is_all_clean else 'warning'

    def _describe_changed_pages(self, number: int) -> str:
        return _count(
            number,
            self.tr(
                '1 page stays as it is, because its beginning or end was changed. It can still load scripts from other'
                ' servers.'
            ),
            self.tr(
                '{} pages stay as they are, because their beginning or end was changed. They can still load scripts'
                ' from other servers.'
            ),
        )

    # -------------------------------------------------------------------
    # Counting
    # -------------------------------------------------------------------

    def _on_counted(self, number: int, number_of_changed: int) -> None:
        self._number_of_pages = number
        if number == 0:
            sentences = [
                self.tr('Saved quizzes and lessons: nothing to clean.'),
                self._describe_changed_pages(number_of_changed),
                self.tr('The log has the names.') if number_of_changed else '',
            ]
            self._show_note(' '.join(filter(None, sentences)))
            if number_of_changed:
                announce(self, self.note.text())
            return
        explanation = _count(
            number,
            self.tr(
                '1 saved page from an older version loads scripts from other servers each time you open it. A cleaned'
                ' page does not. Your answers stay as they are, only the look of the page changes.'
            ),
            self.tr(
                '{} saved pages from older versions load scripts from other servers each time you open them. Cleaned'
                ' pages do not. Your answers stay as they are, only the look of the pages changes.'
            ),
        )
        self._explanation.setText(explanation)
        self.clean_box.setAccessibleDescription(explanation)
        self.clean_box.setEnabled(True)
        announce(self, f'{self.clean_box.text()}. {explanation}')

    def _on_paths_not_settled(self) -> None:
        self._show_note(
            self.tr('Saved quizzes and lessons can be cleaned after the next scan, because your folder has moved.')
        )

    def _on_count_failed(self, error: str) -> None:
        self._show_note(self.tr('The saved quizzes and lessons could not be checked: {}').format(error))
        announce(self, self.note.text())

    def _show_note(self, text: str) -> None:
        "There is nothing to clean, or nobody knows it."
        self._offer.hide()
        self.clean_btn.hide()
        self.note.setText(text)
        self.note.show()

    def _show_tick(self) -> None:
        self.clean_btn.setEnabled(self.clean_box.isChecked())

    # -------------------------------------------------------------------
    # Answers of the user
    # -------------------------------------------------------------------

    def _on_start_scan(self) -> None:
        if self.clean_box.isChecked():
            self._clean(is_scan_next=True)
        else:
            self.wants_scan = True
            self._close()

    def _on_clean(self) -> None:
        self._clean(is_scan_next=False)

    def reject(self) -> None:
        "Also for Escape and the button of the window. The page in work is finished, then the dialog closes."
        if self._is_cleaning:
            self._is_stopped = True
            self._workers.leave()
        else:
            self._workers.leave()
            super().reject()

    def _close(self) -> None:
        self._workers.leave()
        self.accept()

    # -------------------------------------------------------------------
    # Cleaning
    # -------------------------------------------------------------------

    def _clean(self, is_scan_next: bool) -> None:
        self._is_scan_next = is_scan_next
        self._show_cleaning(True)
        self.keep_btn.setFocus()
        self.go_on_btn.hide()
        self.message.show_text(self._progress_text(0, self._number_of_pages), 'info')
        bring_into_sight(self.message)
        self._workers.start(
            ImproveOldPagesWorker(Session(self._opts, self._config), QUIZZES_AND_LESSONS),
            {
                'progressed': self._on_progress,
                'improved': self._on_cleaned,
                'folder_is_busy': self._on_folder_is_busy,
                'paths_not_settled': self._on_paths_lost,
                'error_occurred': self._on_cleaning_failed,
            },
        )

    def _show_cleaning(self, is_cleaning: bool) -> None:
        self._is_cleaning = is_cleaning
        self.clean_box.setEnabled(not is_cleaning)
        self.clean_btn.setEnabled(not is_cleaning)
        self.scan_btn.setEnabled(not is_cleaning)
        self.keep_btn.setText(self.tr('Stop cleaning') if is_cleaning else self._keep_text)

    def _progress_text(self, done: int, total: int) -> str:
        return self.tr('Cleaning the saved pages, {} of {} done...').format(done, total)

    def _on_progress(self, done: int, total: int) -> None:
        self.message.show_text(self._progress_text(done, total), 'info', is_announced=False)

    def _on_cleaned(self, result: ImprovementResult) -> None:
        self._is_cleaning = False
        # After a stop before the first page, only the count of this window knows how many there are.
        is_number_known = result.left_over is not None
        self._result = result if is_number_known else ImprovementResult(left_over=self._number_of_pages)
        self.wants_scan = self._is_scan_next and not self._is_stopped
        self._close()

    def _on_folder_is_busy(self, error: RunLockedError) -> None:
        self._show_that_another_run_works(doubt_about_the_other_run(error), can_go_on=error.leftover is not None)

    def _show_that_another_run_works(self, doubt: str, can_go_on: bool) -> None:
        self._show_that_nothing_was_cleaned(describe_another_run(doubt), 'warning')
        self.go_on_btn.setVisible(can_go_on)

    def _on_paths_lost(self) -> None:
        self._show_cleaning(False)
        self.clean_box.setChecked(False)
        self.message.clear()
        self._on_paths_not_settled()
        self.keep_btn.setFocus()

    def _on_cleaning_failed(self, error: str) -> None:
        self._show_that_nothing_was_cleaned(
            self.tr('The saved quizzes and lessons could not be checked: {}').format(error), 'error'
        )

    def _show_that_nothing_was_cleaned(self, text: str, level: str) -> None:
        self._show_cleaning(False)
        if self._is_stopped:
            self._close()
            return
        self.clean_box.setFocus()
        self.message.show_text(text, level)
        bring_into_sight(self.message)

    def _on_go_on_anyway(self) -> None:
        try:
            is_wanted = make_folder_free(self, Session(self._opts, self._config), self.tr('Cancel'))
        except CanNotGoOnError as error:
            self._show_that_another_run_works(str(error), can_go_on=True)
            return
        if is_wanted:
            self._clean(self._is_scan_next)


def _count(number: int, one: str, many: str) -> str:
    "@return: Empty for 0"
    return '' if number == 0 else one if number == 1 else many.format(number)


def _explain_that_nothing_is_read() -> tuple[str, str]:
    translate = QCoreApplication.translate
    return (
        translate('FullScan', 'There is nothing to read again'),
        translate(
            'FullScan',
            'A full scan reads old forum posts and calendar events again, but forums and calendars are switched'
            ' off. You find them under Courses, What to download.',
        ),
    )


def _explain(switched_off: set[str]) -> tuple[str, str]:
    "@return: The title and the text"
    translate = QCoreApplication.translate
    paragraphs = [
        translate(
            'FullScan',
            'This reads all old forum posts and calendar events again and finds what an older version of Moodle-DL'
            ' missed. Once after an update is enough.',
        ),
        translate(
            'FullScan',
            'It can take some minutes. Everything else, also submissions and lessons, is read as in every scan.',
        ),
    ]
    if 'forums' in switched_off:
        paragraphs.append(translate('FullScan', 'Forums are switched off, so they are left out.'))
    if 'calendars' in switched_off:
        paragraphs.append(translate('FullScan', 'Calendars are switched off, so they are left out.'))
    return translate('FullScan', 'Start a full scan?'), '\n\n'.join(paragraphs)
