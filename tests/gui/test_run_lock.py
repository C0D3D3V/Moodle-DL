"""The window waits while Moodle-DL works in the same folder somewhere else, and never saves a file twice."""

import contextlib
import json
import os
import threading

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QMenu  # noqa: E402

from moodle_dl import file_lock  # noqa: E402
from moodle_dl.core import run_lock as run_lock_module  # noqa: E402
from moodle_dl.core.run_lock import RunLockedError, check_that_no_run_is_going_on, run_lock  # noqa: E402
from moodle_dl.core.session import Session  # noqa: E402
from moodle_dl.database import StateRecorder  # noqa: E402
from moodle_dl.gui.dialogs import confirm as confirm_module  # noqa: E402
from moodle_dl.gui.dialogs.missing_files_dialog import MissingFilesDialog  # noqa: E402
from moodle_dl.gui.dialogs.old_files_dialog import OldFilesDialog  # noqa: E402
from moodle_dl.gui.pages.download_page import Phase  # noqa: E402
from moodle_dl.gui.workers import AsyncWorker, FetchWorker  # noqa: E402
from tests.conftest import changed_files, run_cli  # noqa: E402
from tests.fake_moodle import resource_module  # noqa: E402
from tests.gui.helpers import WAIT_MS, let_qt_finish, shot, wait_until_a_press_counts  # noqa: E402
from tests.other_program import OtherProgram  # noqa: E402

pytestmark = pytest.mark.gui

WAITING = 'Moodle-DL is also running somewhere else'
REASON = 'The list is new, because Moodle-DL has also run somewhere else.'
WORKING = 'Moodle-DL is working in this folder right now. Try again when it has finished. Nothing was changed.'
AFTER_A_CRASH = 'Then it may only look as if it was still running.'
CAN_NOT_GO_ON = 'or you may not change anything in this folder. Try again in a moment.'
STARTED_AGAIN = 'In the meantime, Moodle-DL seems to have started again somewhere else. Look there first.'
OF_ANOTHER_USER = 'This window can not see whether it is still working there. Whoever set it up can end it.'
HOLD_THE_LOCK = """
from moodle_dl.file_lock import FileLock
lock = FileLock(Path(sys.argv[1]) / 'running.lock')
assert lock.try_acquire()
say_ready()
wait_for_the_end()
lock.release()
"""


@pytest.fixture(autouse=True)
def look_often(monkeypatch):
    monkeypatch.setattr(run_lock_module, '_SECONDS_BETWEEN_TRIES', 0.01)


@pytest.fixture
def page(window_with_courses):
    return window_with_courses.download_page


@pytest.fixture
def other_run(workdir, tmp_path):
    "Starts another program that works in the folder."
    programs = []

    def start():
        programs.append(OtherProgram(tmp_path / f'other run {len(programs)}', HOLD_THE_LOCK, str(workdir)))
        return programs[-1]

    yield start
    for program in programs:
        program.clean_up()


def names_in_the_list(page) -> list[str]:
    return sorted(file.content_filename for _course, file in page._preview_model.entries())


def files(workdir) -> list[str]:
    return sorted(path.name for path in workdir.rglob('*.pdf'))


def entries(page) -> list[str]:
    courses = StateRecorder(page.config, page.opts).get_stored_files()
    return sorted(file.content_filename for file in changed_files(courses))


def is_locked(page) -> bool:
    try:
        check_that_no_run_is_going_on(Session(page.opts, page.config))
    except RunLockedError:
        return True
    return False


def buttons(page) -> set[str]:
    return {run_button.text() for run_button in page._run_buttons if not run_button.isHidden()}


def wait_for(qtbot, page, headline: str) -> None:
    qtbot.waitUntil(lambda: page.panel.headline.text() == headline, timeout=WAIT_MS)


def wait_for_the_end(qtbot, page) -> None:
    qtbot.waitUntil(lambda: page._phase is Phase.DONE and not page._workers.is_running, timeout=WAIT_MS)


@pytest.mark.parametrize('end', ['ends', 'is killed'])
def test_a_scan_waits_for_another_run_and_starts_by_itself(page, qtbot, other_run, end):
    process = other_run()

    page.scan_btn.click()
    shown = (page.panel.headline.text(), page.panel.details.text(), buttons(page), page.empty_state._title.text())
    let_qt_finish()
    shot(page.window(), 'download-waiting-to-scan')
    if end == 'ends':
        process.let_it_end()
    else:
        process.kill()
    wait_for(qtbot, page, '2 files to download')

    assert shown[0] == WAITING
    assert shown[1].startswith('The scan starts by itself as soon as it has finished there.')
    assert 'delete the file' not in shown[1]
    assert shown[2:] == ({'Stop waiting'}, 'One moment')
    assert REASON not in page.panel.details.text()


def test_a_download_waits_and_does_what_the_list_says_at_its_start(page, qtbot, other_run, workdir):
    process = other_run()
    first_row = names_in_the_list(page)
    page.table_view.setCurrentIndex(page._preview_model.index(1, page._preview_model.COL_FILENAME))
    page._preview_model.setData(
        page._preview_model.index(1, 0), Qt.CheckState.Checked.value, Qt.ItemDataRole.CheckStateRole
    )
    ticked = page._preview_model.selected_rows()
    page.start_btn.setFocus()

    page.start_btn.click()
    shown = (page.panel.headline.text(), page.panel.details.text(), buttons(page), page.window().focusWidget())
    list_while_waiting = (
        names_in_the_list(page),
        page._preview_model.selected_rows(),
        page.table_view.currentIndex().row(),
    )
    shot(page.window(), 'download-waiting-to-download')
    skipped = page._preview_model.get_entry(1)[1].content_filename
    page._skip_entries({1})
    headline_after_skipping = page.panel.headline.text()
    process.let_it_end()
    wait_for_the_end(qtbot, page)

    assert shown[0] == WAITING
    assert shown[1].startswith('The download starts by itself as soon as it has finished there, if your list is still')
    assert shown[2:] == ({'Stop waiting'}, page.stop_waiting_btn)
    assert list_while_waiting == (first_row, ticked, 1)
    assert headline_after_skipping == WAITING
    assert files(workdir) == entries(page) == [name for name in first_row if name != skipped]


def test_skipping_all_files_ends_the_wait(page, qtbot, other_run, workdir):
    process = other_run()
    page.start_btn.click()

    page._skip_entries({0, 1})
    headline = page.panel.headline.text()
    process.let_it_end()
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)
    let_qt_finish()

    assert headline == page.panel.headline.text() == 'Nothing to download'
    assert files(workdir) == []


@pytest.mark.parametrize('work', ['scan', 'download'])
def test_nothing_starts_later_after_the_user_stopped_waiting(page, qtbot, other_run, workdir, fake_moodle, work):
    process = other_run()
    fake_moodle.requests.clear()
    started_with = page.scan_btn if work == 'scan' else page.start_btn
    started_with.setFocus()
    started_with.click()

    if work == 'scan':
        wait_until_a_press_counts(page, qtbot)
    page.stop_waiting_btn.click()
    shown = page.panel.headline.text(), page.window().focusWidget()
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)
    process.let_it_end()
    let_qt_finish()

    if work == 'scan':
        assert shown == ('Ready to look for new files', page.scan_btn)
    else:
        assert shown == ('2 files to download', page.start_btn)
        assert len(names_in_the_list(page)) == 2
    assert page.panel.headline.text() == shown[0]
    assert fake_moodle.requests == []
    assert files(workdir) == []


def test_after_another_sync_the_window_scans_again_and_nothing_is_saved_twice(page, qtbot, fake_moodle, workdir):
    page._skip_entries(
        {next(r for r, (_, file) in enumerate(page._preview_model.entries()) if file.content_filename == 'sheet.pdf')}
    )
    sheet = fake_moodle.course_contents[304][0]['modules'].pop()
    result = run_cli('--path', str(workdir))
    assert result.returncode == 0, result.stderr
    url = fake_moodle.add_file('11/mod_resource/content/1/late.pdf', b'%PDF late')
    fake_moodle.course_contents[304][0]['modules'] += [sheet, resource_module(703, 'Late', url, 'late.pdf', 9, 1)]
    scanning = []
    show_scanning = page._show_scanning
    page._show_scanning = lambda: (show_scanning(), scanning.append(page.panel.details.text()))

    page.start_btn.click()
    wait_for(qtbot, page, '1 file to download')
    let_qt_finish()
    shot(page.window(), 'download-list-replaced')
    after_the_scan = files(workdir), names_in_the_list(page), page.panel.details.text()
    page.start_btn.click()
    details_while_downloading = page.panel.details.text()
    wait_for_the_end(qtbot, page)

    [details] = scanning
    assert details.endswith('so your list was no longer right. Your download has not started yet.')
    assert after_the_scan[:2] == (['intro.pdf'], ['late.pdf'])
    assert after_the_scan[2].endswith(REASON)
    assert REASON not in details_while_downloading
    assert files(workdir) == entries(page) == ['intro.pdf', 'late.pdf']

    page.scan_btn.click()
    wait_for(qtbot, page, '1 file to download')

    # The user has asked for this scan, so what he skipped only that time is back.
    assert names_in_the_list(page) == ['sheet.pdf']
    assert REASON not in page.panel.details.text()


def test_if_another_sync_brought_everything_the_window_says_why_the_list_is_empty(page, qtbot, workdir):
    assert run_cli('--path', str(workdir)).returncode == 0

    page.start_btn.click()
    wait_for(qtbot, page, 'No new files')

    assert page.panel.details.text().endswith(REASON)
    assert files(workdir) == entries(page) == ['intro.pdf', 'sheet.pdf']


def test_changed_settings_end_the_wait_for_a_download(page, qtbot, other_run, workdir):
    process = other_run()
    page.start_btn.click()

    page.invalidate()
    process.let_it_end()
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)
    let_qt_finish()
    files_without_the_page = files(workdir)
    page.on_show()
    wait_for(qtbot, page, '2 files to download')

    assert files_without_the_page == files(workdir) == []


@pytest.mark.parametrize('is_waiting', [True, False])
def test_courses_that_another_program_has_chosen_lead_to_a_new_scan(page, qtbot, other_run, workdir, is_waiting):
    config_path = workdir / 'config.json'
    options = json.loads(config_path.read_text(encoding='utf-8'))
    if is_waiting:
        process = other_run()
        page.start_btn.click()

    config_path.write_text(json.dumps(options | {'dont_download_course_ids': [304]}), encoding='utf-8')
    if is_waiting:
        process.let_it_end()
    else:
        page.start_btn.click()
    wait_for(qtbot, page, '1 file to download')

    assert names_in_the_list(page) == ['intro.pdf']
    assert page.panel.details.text().endswith(REASON)
    assert files(workdir) == []


def test_a_config_that_another_program_has_damaged_stops_the_download(page, qtbot, workdir):
    (workdir / 'config.json').write_text('{', encoding='utf-8')

    page.start_btn.click()

    assert page.panel.headline.text() == 'The scan did not work'
    assert files(workdir) == []


@pytest.mark.parametrize('always', [False, True])
def test_no_download_starts_below_an_open_menu(page, qtbot, other_run, workdir, monkeypatch, always):
    process = other_run()
    page.start_btn.click()

    class Menu(QMenu):
        def exec(self, _position):
            process.let_it_end()
            qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)
            self.actions()[int(always)].trigger()

    monkeypatch.setattr('moodle_dl.gui.pages.download_page.QMenu', Menu)
    index = next(
        page._preview_model.index(number, page._preview_model.COL_FILENAME)
        for number, (_, file) in enumerate(page._preview_model.entries())
        if file.content_filename == 'intro.pdf'
    )
    page.table_view.customContextMenuRequested.emit(page.table_view.visualRect(index).center())
    wait_for_the_end(qtbot, page)

    assert files(workdir) == ['sheet.pdf']


def test_the_lock_is_held_until_the_notifications_are_sent(page, qtbot, monkeypatch):
    is_sending, may_end = threading.Event(), threading.Event()
    monkeypatch.setattr('moodle_dl.gui.workers.send_news', lambda *_: (is_sending.set(), may_end.wait(WAIT_MS / 1000)))
    assert not is_locked(page)

    page.start_btn.click()
    qtbot.waitUntil(is_sending.is_set, timeout=WAIT_MS)
    is_locked_while_sending = is_locked(page)
    may_end.set()
    wait_for_the_end(qtbot, page)

    assert is_locked_while_sending
    assert not is_locked(page)


def test_a_failed_notification_does_not_hold_up_the_page(page, qtbot, monkeypatch):
    def fail(*_):
        raise OSError('no space')

    monkeypatch.setattr('moodle_dl.gui.workers.send_news', fail)

    page.start_btn.click()
    wait_for_the_end(qtbot, page)

    assert page.panel.headline.text() == 'All files are downloaded'


@pytest.fixture
def leftover(workdir, monkeypatch):
    "The mark of a run that crashed, on a drive without locks"
    monkeypatch.setattr(file_lock, '_try_to_lock', lambda _descriptor: file_lock._Result.NOT_SUPPORTED)
    path = workdir / 'running.lock'
    path.touch()
    return path


def change_the_mark(change) -> None:
    "Windows refuses it while the waiting thread of the window looks at the file."
    with file_lock._one_change_at_a_time:
        change()


def put_a_new_mark_there(leftover) -> None:
    # Before the old one is gone, so that both have different numbers
    new = leftover.with_name('new')
    new.write_text('new', encoding='utf-8')
    change_the_mark(lambda: new.replace(leftover))


@pytest.fixture
def answer(monkeypatch):
    "Answers the question whether to go on. The test sets what happens while it is open."
    questions = []

    def ask(_parent, _title, _text, action, keep, withdrawn_by=None, **_):
        questions.append((action, keep))
        ask.while_it_is_open()
        return ask.is_sure

    ask.while_it_is_open = lambda: None
    ask.is_sure = True
    ask.questions = questions
    monkeypatch.setattr('moodle_dl.gui.dialogs.go_on_anyway.confirm', ask)
    return ask


def start_and_wait(page, work: str) -> None:
    (page.scan_btn if work == 'scan' else page.start_btn).click()
    assert page.panel.headline.text() == WAITING


def wait_until_it_was_done(qtbot, page, work: str) -> None:
    if work == 'scan':
        wait_for(qtbot, page, '2 files to download')
    else:
        wait_for_the_end(qtbot, page)


@pytest.mark.parametrize('work', ['scan', 'download'])
def test_after_a_crash_on_a_drive_without_locks_the_user_can_go_on(page, qtbot, workdir, leftover, answer, work):
    start_and_wait(page, work)
    details, shown_buttons = page.panel.details.text(), buttons(page)
    shot(page.window(), f'download-waiting-without-locks-{work}')

    page.go_on_btn.click()
    wait_until_it_was_done(qtbot, page, work)

    assert details.endswith(AFTER_A_CRASH)
    assert 'running.lock' not in details
    assert shown_buttons == {'Go on anyway...', 'Stop waiting'}
    assert answer.questions == [('Go on', 'Keep waiting')]
    assert len(files(workdir)) == (0 if work == 'scan' else 2)
    qtbot.waitUntil(lambda: not leftover.exists(), timeout=WAIT_MS)


def test_the_window_waits_on_if_the_user_is_not_sure(page, leftover, answer):
    answer.is_sure = False
    start_and_wait(page, 'scan')

    page.go_on_btn.click()
    let_qt_finish()

    assert page.panel.headline.text() == WAITING
    assert buttons(page) == {'Go on anyway...', 'Stop waiting'}
    assert leftover.exists()


def test_a_mark_that_another_run_made_during_the_question_stays(page, leftover, answer):
    answer.while_it_is_open = lambda: put_a_new_mark_there(leftover)
    start_and_wait(page, 'scan')

    page.go_on_btn.click()
    let_qt_finish()

    assert leftover.read_text(encoding='utf-8') == 'new'
    assert page.panel.headline.text() == WAITING
    assert page.panel.details.text().endswith(STARTED_AGAIN)
    assert buttons(page) == {'Go on anyway...', 'Stop waiting'}
    assert page.window().focusWidget() is page.go_on_btn


def test_a_wait_that_ends_during_the_question_starts_the_work_once(page, qtbot, leftover, answer, monkeypatch):
    scans = []
    start = FetchWorker.start
    monkeypatch.setattr(FetchWorker, 'start', lambda worker: (scans.append(worker), start(worker)))

    def the_other_run_ends():
        change_the_mark(leftover.unlink)
        wait_for(qtbot, page, '2 files to download')

    answer.while_it_is_open = the_other_run_ends
    start_and_wait(page, 'scan')

    page.go_on_btn.click()
    let_qt_finish()

    assert len(scans) == 1
    assert page.panel.headline.text() == '2 files to download'


def test_the_question_closes_when_the_wait_ends(page, qtbot, leftover, monkeypatch):
    answers = []
    run_dialog = confirm_module.run_dialog

    def let_the_other_run_end_and_show(dialog):
        change_the_mark(leftover.unlink)
        answers.append(run_dialog(dialog))
        return answers[-1]

    monkeypatch.setattr(confirm_module, 'run_dialog', let_the_other_run_end_and_show)
    start_and_wait(page, 'scan')

    page.go_on_btn.click()
    wait_for(qtbot, page, '2 files to download')

    assert answers == [False]


@contextlib.contextmanager
def refused_deletion(path):
    "The system itself refuses to delete the file."
    if os.name == 'nt':
        with open(path, 'rb'):
            yield
        return
    path.parent.chmod(0o555)
    try:
        yield
    finally:
        path.parent.chmod(0o755)


@pytest.mark.skipif(os.name != 'nt' and os.geteuid() == 0, reason='Nothing is refused for root')
@pytest.mark.parametrize('work', ['scan', 'download'])
def test_the_user_can_try_again_if_the_mark_can_not_be_removed(page, qtbot, workdir, leftover, answer, work):
    start_and_wait(page, work)

    with refused_deletion(leftover):
        page.go_on_btn.click()
        details, shown_buttons = page.panel.details.text(), buttons(page)
        focus = page.window().focusWidget()
        shot(page.window(), f'download-can-not-go-on-{work}')
    page.go_on_btn.click()
    wait_until_it_was_done(qtbot, page, work)

    assert details.endswith(CAN_NOT_GO_ON)
    assert AFTER_A_CRASH not in details
    assert shown_buttons == {'Go on anyway...', 'Stop waiting'}
    assert focus is page.go_on_btn


@pytest.fixture
def run_of_another_user(leftover):
    if os.name != 'nt' and os.geteuid() == 0:
        pytest.skip('Root can write to every file')
    leftover.chmod(0o444)


def test_the_window_only_waits_for_a_run_of_another_user(page, qtbot, leftover, run_of_another_user):
    start_and_wait(page, 'scan')
    details, shown_buttons = page.panel.details.text(), buttons(page)
    shot(page.window(), 'download-waiting-for-another-user')
    change_the_mark(lambda: (leftover.chmod(0o644), leftover.unlink()))
    wait_for(qtbot, page, '2 files to download')

    assert details.endswith(OF_ANOTHER_USER)
    assert shown_buttons == {'Stop waiting'}


@pytest.mark.parametrize('work', ['scan', 'download'])
def test_a_run_that_begins_after_the_look_lets_the_worker_wait(page, qtbot, other_run, workdir, monkeypatch, work):
    process = other_run()
    # As if the other run began between the look of the page and the lock of the worker
    monkeypatch.setattr('moodle_dl.gui.pages.download_page.check_that_no_run_is_going_on', lambda _session: None)

    (page.scan_btn if work == 'scan' else page.start_btn).click()
    wait_for(qtbot, page, WAITING)
    files_while_waiting = files(workdir)
    names = names_in_the_list(page)
    process.let_it_end()
    if work == 'scan':
        wait_for(qtbot, page, '2 files to download')
    else:
        wait_for_the_end(qtbot, page)

    assert files_while_waiting == []
    assert len(names) == (0 if work == 'scan' else 2)
    assert len(files(workdir)) == (0 if work == 'scan' else 2)


@pytest.mark.parametrize('end', ['close', 'log out'])
@pytest.mark.parametrize('work', ['scan', 'download'])
def test_nothing_is_left_after_the_window_closes_while_it_waits(
    page, qtbot, other_run, workdir, monkeypatch, work, end
):
    monkeypatch.setattr('moodle_dl.gui.main_window.confirm', lambda *_, **__: True)
    process = other_run()
    (page.scan_btn if work == 'scan' else page.start_btn).click()

    page.window().close() if end == 'close' else page.window().act_logout.trigger()
    threads_have_ended = AsyncWorker.wait_for_running(WAIT_MS / 1000)
    process.let_it_end()
    let_qt_finish()

    assert threads_have_ended
    assert files(workdir) == []
    assert not (workdir / 'running.lock').exists()


@pytest.fixture(params=[MissingFilesDialog, OldFilesDialog])
def dialog(request, page, qtbot, workdir, fake_moodle):
    "With one ticked file"
    assert run_cli('--path', str(workdir)).returncode == 0
    if request.param is MissingFilesDialog:
        next(workdir.rglob('intro.pdf')).unlink()
    else:
        fake_moodle.course_contents[303][0]['modules'][0]['contents'][0] |= {'timemodified': 2, 'filesize': 1}
        assert run_cli('--path', str(workdir)).returncode == 0
    opened = request.param(page.config, page.opts, page.window())
    qtbot.waitUntil(lambda: opened.tree.topLevelItemCount() == 1, timeout=WAIT_MS)
    opened.show()
    opened.tick_all_btn.click()
    let_qt_finish()
    return opened


@pytest.mark.parametrize('begins', ['before the question', 'during the question'])
def test_nothing_is_deleted_while_another_run_works(dialog, page, workdir, other_run, monkeypatch, begins):
    questions = []

    def answer(*_, **__):
        questions.append(True)
        other_run()
        return True

    monkeypatch.setattr(f'{type(dialog).__module__}.confirm', answer)
    if begins == 'before the question':
        other_run()
    changes = []
    dialog.files_changed.connect(lambda: changes.append(True))
    before = files(workdir), entries(page)
    dialog.action_btn.setFocus()

    dialog.action_btn.click()
    let_qt_finish()
    shot(dialog, 'dialog-while-another-run-works')

    assert len(questions) == (begins == 'during the question')
    assert (dialog.status_label.text(), dialog.status_label.level) == (WORKING, 'warning')
    assert (files(workdir), entries(page)) == before
    assert changes == []
    assert len(dialog._ticked_files()) == 1
    assert dialog.focusWidget() is dialog.action_btn


def test_a_deletion_works_again_after_the_other_run(dialog, page, qtbot, other_run, workdir, monkeypatch):
    monkeypatch.setattr(f'{type(dialog).__module__}.confirm', lambda *_, **__: True)
    process = other_run()
    dialog.action_btn.click()
    before = files(workdir), entries(page)
    process.let_it_end()

    dialog.action_btn.click()
    qtbot.waitUntil(lambda: not dialog._workers.is_running, timeout=WAIT_MS)

    assert (files(workdir), entries(page)) != before
    assert dialog.tree.topLevelItemCount() == 0


@pytest.mark.parametrize('is_sure', [True, False])
def test_a_dialog_can_go_on_after_a_crash_and_still_asks_its_question(
    dialog, page, qtbot, workdir, leftover, answer, monkeypatch, is_sure
):
    answer.is_sure = is_sure
    questions = []
    monkeypatch.setattr(f'{type(dialog).__module__}.confirm', lambda *_, **__: bool(questions.append(True)))
    before = files(workdir), entries(page)

    dialog.action_btn.click()
    text, is_offered = dialog.status_label.text(), dialog.go_on_btn.isVisible()
    shot(dialog, 'dialog-without-locks')
    dialog.go_on_btn.click()

    assert text.startswith(WORKING)
    assert text.endswith(AFTER_A_CRASH)
    assert is_offered
    assert answer.questions == [('Go on', 'Cancel')]
    assert len(questions) == is_sure
    assert (files(workdir), entries(page)) == before
    assert leftover.exists() is not is_sure
    assert dialog.go_on_btn.isVisible() is not is_sure
    assert len(dialog._ticked_files()) == 1


def test_a_dialog_without_a_tick_forgets_the_message_after_going_on(dialog, leftover, answer):
    dialog.action_btn.click()
    dialog.tick_none_btn.click()

    dialog.go_on_btn.click()

    assert not leftover.exists()
    assert dialog.status_label.text() == ''
    assert not dialog.go_on_btn.isVisible()


def test_a_dialog_says_that_another_run_began_during_the_question(dialog, leftover, answer):
    answer.while_it_is_open = lambda: put_a_new_mark_there(leftover)
    dialog.action_btn.click()
    dialog.go_on_btn.setFocus()

    dialog.go_on_btn.click()
    shot(dialog, 'dialog-can-not-go-on')

    assert dialog.status_label.text() == f'{WORKING} {STARTED_AGAIN}'
    assert dialog.go_on_btn.isVisible()
    assert dialog.focusWidget() is dialog.go_on_btn
    assert len(dialog._ticked_files()) == 1


def test_a_dialog_offers_nothing_beside_a_run_of_another_user(dialog, leftover, run_of_another_user):
    dialog.action_btn.setFocus()

    dialog.action_btn.click()

    assert dialog.status_label.text().endswith(OF_ANOTHER_USER)
    assert not dialog.go_on_btn.isVisible()
    assert dialog.focusWidget() is dialog.action_btn


def test_a_dialog_does_not_offer_to_go_on_beside_a_run_of_its_own_window(dialog, page, leftover):
    leftover.unlink()

    with run_lock(Session(page.opts, page.config)):
        dialog.action_btn.click()

    assert dialog.status_label.text() == WORKING
    assert not dialog.go_on_btn.isVisible()


def test_an_error_of_a_deletion_is_shown(dialog, workdir, monkeypatch):
    def fail(*_):
        raise PermissionError(13, 'Permission denied')

    monkeypatch.setattr('moodle_dl.gui.dialogs.stored_files_dialog.check_that_no_run_is_going_on', fail)

    dialog.action_btn.click()

    assert 'Permission denied' in dialog.status_label.text()
    assert dialog.status_label.level == 'error'


def test_another_program_is_refused_while_the_window_scans(page, qtbot, fake_moodle, workdir):
    is_asked, may_answer = threading.Event(), threading.Event()
    contents = fake_moodle.ws['core_course_get_contents']

    def answer_late(form):
        is_asked.set()
        may_answer.wait(WAIT_MS / 1000)
        return contents(form)

    fake_moodle.ws['core_course_get_contents'] = answer_late
    page.scan_btn.click()
    qtbot.waitUntil(is_asked.is_set, timeout=WAIT_MS)
    result = run_cli('--path', str(workdir))
    may_answer.set()
    wait_for(qtbot, page, '2 files to download')

    assert result.returncode == 1
    assert 'A downloader is already running' in result.stdout + result.stderr


@pytest.mark.parametrize('work', ['scan', 'download'])
def test_the_longest_texts_fit_into_a_small_window(
    german, large_font, window_with_courses, leftover, answer, monkeypatch, work
):
    window = window_with_courses
    window.resize(800, 600)
    page = window.download_page
    (page.scan_btn if work == 'scan' else page.start_btn).click()

    def refuse(_leftover):
        raise PermissionError(13, 'Permission denied')

    monkeypatch.setattr(file_lock.LeftoverFile, 'remove', refuse)
    page.go_on_btn.click()
    let_qt_finish()
    shot(window, f'download-can-not-go-on-{work}_german_large')

    assert page.panel.details.text().endswith('Versuche es gleich noch einmal.')
    assert page.stop_waiting_btn.text() == 'Nicht mehr warten'
    assert page.go_on_btn.text() == 'Trotzdem weitermachen...'
    assert not page.go_on_btn.visibleRegion().isEmpty()
    assert page.stop_waiting_btn.isVisibleTo(window)
    assert horizontal_scroll_of(page) == 0


def horizontal_scroll_of(page) -> int:
    from moodle_dl.gui.widgets.page_scroll import page_scroll_around

    scroll = page_scroll_around(page)
    return scroll.horizontalScrollBar().maximum() if scroll else 0
