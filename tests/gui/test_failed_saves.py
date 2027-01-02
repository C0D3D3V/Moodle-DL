"""The window says why something could not be saved, and the next try works if config.json was damaged."""

import contextlib

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402

from moodle_dl import config_file  # noqa: E402
from moodle_dl.config_file import ConfigFile  # noqa: E402
from moodle_dl.file_lock import FileLock  # noqa: E402
from moodle_dl.gui.pages.download_page import Phase  # noqa: E402
from moodle_dl.run_options import use_saved_run_options  # noqa: E402
from tests.config_on_disk import saved_in  # noqa: E402
from tests.gui.helpers import WAIT_MS, let_qt_finish, shot  # noqa: E402
from tests.gui.layout_checks import is_in_sight  # noqa: E402
from tests.other_program import OtherProgram  # noqa: E402

pytestmark = pytest.mark.gui

DAMAGED = b'{"token": "a-token",,}'
DAMAGED_TEXT = 'This could not be saved, because the file with your settings (config.json) is damaged.'
IN_USE_TEXT = 'This could not be saved, because Moodle-DL is also saving somewhere else.'
GENERAL_TEXT = 'This could not be saved. Check that the disk is not full'
HOLD_THE_FOLDER = """
from moodle_dl.file_lock import FileLock
lock = FileLock(Path(sys.argv[1]) / 'running.lock')
assert lock.try_acquire()
say_ready()
wait_for_the_end()
lock.release()
"""


@pytest.fixture
def path(workdir, monkeypatch):
    monkeypatch.setattr(config_file, '_SECONDS_BETWEEN_READS', 0)
    return workdir / 'config.json'


@pytest.fixture
def page(window_with_courses, path):
    return window_with_courses.download_page


@pytest.fixture
def said(monkeypatch):
    texts = []
    monkeypatch.setattr('moodle_dl.gui.widgets.message.announce', lambda _widget, text: texts.append(text))
    return texts


@contextlib.contextmanager
def damaged(path, _monkeypatch):
    before = path.read_bytes()
    path.write_bytes(DAMAGED)
    yield DAMAGED_TEXT
    assert path.read_bytes() == DAMAGED
    path.write_bytes(before)


@contextlib.contextmanager
def held(path, monkeypatch):
    lock = FileLock(path.with_name('config.json.lock'))
    assert lock.try_acquire()
    with monkeypatch.context() as patch:
        patch.setattr(config_file, '_LONGEST_WAIT_SECONDS', 0.05)
        yield IN_USE_TEXT
    lock.release()


@contextlib.contextmanager
def write_protected(_path, monkeypatch):
    def fail(_file, _content):
        raise PermissionError(13, 'Permission denied')

    with monkeypatch.context() as patch:
        patch.setattr(ConfigFile, 'replace', fail)
        yield GENERAL_TEXT


REASONS = pytest.mark.parametrize('reason', [damaged, held, write_protected], ids=lambda reason: reason.__name__)


def tick(page, *rows: int) -> None:
    for row in rows:
        page._preview_model.setData(
            page._preview_model.index(row, 0), Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole
        )


def state_of(page) -> tuple:
    model = page._preview_model
    return (
        model.rowCount(),
        model.selected_rows(),
        model.always_skipped_rows(),
        page.config.get_always_skip_files(),
        page.panel.headline.text(),
        page.panel.details.text(),
        page.window().focusWidget(),
    )


@REASONS
@pytest.mark.parametrize('number', [1, 2])
def test_a_failed_always_skip_names_the_reason_and_changes_nothing(page, path, monkeypatch, said, reason, number):
    tick(page, *range(number))
    button = page.skip_bar.always_skip_btn
    button.setFocus()
    before = state_of(page)

    with reason(path, monkeypatch) as text:
        button.click()
    let_qt_finish()

    consequence = 'The file is not skipped.' if number == 1 else 'The 2 files are not skipped.'
    message = page.skip_message
    assert message.text().startswith(f'{consequence} {text}')
    assert message.level == 'error'
    assert state_of(page) == before
    assert said == [message.text()]
    assert is_in_sight(message)
    assert page.skip_bar.geometry().bottom() < message.geometry().top() < page._list_area.geometry().top()
    for hidden in ('a-token', '.lock'):
        assert hidden not in message.text()
    shot(page.window(), f'download-skip-failed-{reason.__name__}-{number}')


@REASONS
def test_a_failed_undo_names_the_reason_and_changes_nothing(page, path, monkeypatch, said, reason):
    page._always_skip_entries({0, 1})
    page.table_view.setCurrentIndex(page._preview_model.index(1, 0))
    page.table_view.setFocus()
    before = state_of(page)

    with reason(path, monkeypatch) as text:
        page.table_view.row_action_requested.emit(0)
    let_qt_finish()

    assert page.skip_message.text().startswith(f'The file is still always skipped. {text}')
    assert state_of(page) == before
    assert said == [page.skip_message.text()]

    page.table_view.row_action_requested.emit(0)

    assert page.skip_message.isHidden()
    assert page._preview_model.always_skipped_rows() == {1}


def test_the_second_try_keeps_a_copy_and_saves(page, path):
    saved = saved_in(path)
    path.write_bytes(DAMAGED)
    page._always_skip_entries({0})
    assert not path.with_name('config.json.broken').exists()

    page._always_skip_entries({0})

    assert path.with_name('config.json.broken').read_bytes() == DAMAGED
    assert len(saved_in(path)['always_skip_files']) == 1
    assert saved_in(path).items() >= saved.items()
    assert page.skip_message.isHidden()
    assert page._preview_model.always_skipped_rows() == {0}


def test_after_the_second_try_the_running_window_checks_connections_strictly_again(page, path):
    opts = page.opts
    opts.command_line_options = {'use_all_ciphers': True}
    page.config.set_property('skip_cert_verify', True)
    page.config.set_property('allow_insecure_ssl', True)
    use_saved_run_options(opts, page.config)
    assert opts.skip_cert_verify and opts.allow_insecure_ssl
    path.write_bytes(DAMAGED)
    page._always_skip_entries({0})

    page._always_skip_entries({0})

    assert not opts.skip_cert_verify
    assert not opts.allow_insecure_ssl
    assert opts.use_all_ciphers


def fail_to_skip(page, path) -> None:
    before = path.read_bytes()
    path.write_bytes(DAMAGED)
    page._always_skip_entries({0})
    path.write_bytes(before)
    assert page.skip_message.isVisible()


EVENTS = {
    'always skip': lambda window: window.download_page._always_skip_entries({0}),
    'skip this time': lambda window: window.download_page._skip_entries({0}),
    'scan': lambda window: window.download_page.scan_btn.click(),
    'download': lambda window: window.download_page.start_btn.click(),
    'logout': lambda window: window.download_page.log_out(),
}


@pytest.mark.parametrize('event', EVENTS.values(), ids=EVENTS)
def test_the_message_goes_with_the_next_thing_that_works(window_with_courses, page, path, event):
    fail_to_skip(page, path)
    tick(page, 1)
    assert page.skip_message.isVisible()

    event(window_with_courses)

    assert page.skip_message.isHidden()


@pytest.fixture
def waiting_page(page, workdir, tmp_path):
    other_run = OtherProgram(tmp_path / 'other run', HOLD_THE_FOLDER, str(workdir))
    page.start_btn.click()
    assert page._phase is Phase.WAITING_TO_DOWNLOAD
    yield page
    other_run.clean_up()


def test_a_failed_skip_ends_the_wait_for_another_run(waiting_page, path):
    fail_to_skip(waiting_page, path)

    assert waiting_page._phase is Phase.PREVIEW
    assert waiting_page.start_btn.isVisible()


def test_a_failed_undo_does_not_end_the_wait(waiting_page, path):
    waiting_page._always_skip_entries({0})
    before = path.read_bytes()
    path.write_bytes(DAMAGED)

    waiting_page._remove_always_skip_entries({0})
    path.write_bytes(before)

    assert waiting_page.skip_message.isVisible()
    assert waiting_page._phase is Phase.WAITING_TO_DOWNLOAD


def test_a_page_replaces_the_damaged_file_with_its_second_try(window_with_courses, path, qtbot):
    window_with_courses.config.set_property('download_submissions', True)
    window_with_courses.act_settings.trigger()
    page = window_with_courses.settings_page
    path.write_bytes(DAMAGED)
    page.spin_api_calls.setValue(7)
    page.save_btn.click()
    first = page.save_bar.message.text()

    page.save_btn.click()

    assert first.startswith(DAMAGED_TEXT)
    assert 'Configuration could not be loaded' not in first
    assert first.endswith('line 1 column 21 (char 20)')
    assert page.save_bar.message.level == 'success'
    assert saved_in(path)['max_parallel_api_calls'] == 7
    assert 'download_submissions' not in saved_in(path)
    qtbot.waitUntil(page.switched_off_message.isVisible, timeout=WAIT_MS)
    assert 'Submissions' in page.switched_off_message.text()
