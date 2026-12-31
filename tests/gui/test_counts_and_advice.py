"""What the page Download counts before a download, in which order the files stand, and what it advises after it."""

import errno
from pathlib import Path

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402

from moodle_dl.core.run_control import RunControl  # noqa: E402
from moodle_dl.downloader.errors import MissingCookiesError, OpenedOnlyOnceError  # noqa: E402
from moodle_dl.downloader.task import Task  # noqa: E402
from moodle_dl.failures import DownloadFailureKind  # noqa: E402
from moodle_dl.gui.i18n import size_text  # noqa: E402
from moodle_dl.gui.pages import download_page as download_page_module  # noqa: E402
from moodle_dl.gui.pages.failed_files_texts import advise_after_failures, is_scan_worth_it_after  # noqa: E402
from tests.conftest import load_configured, sync  # noqa: E402
from tests.fake_moodle import resource_module, section  # noqa: E402
from tests.gui.helpers import WAIT_MS, let_qt_finish, shot, wait_for_the_end_of_the_download  # noqa: E402

pytestmark = pytest.mark.gui

K = DownloadFailureKind


@pytest.mark.parametrize(
    ('kinds', 'advice', 'is_worth_it'),
    [
        ([K.TIMEOUT], 'Scan again to try it once more.', True),
        ([K.TIMEOUT, K.VIDEO], 'Scan again to try them once more.', True),
        (
            [K.TIMEOUT, K.REFUSED, K.DISK_FULL],
            'Scan again to try them once more. For 2 of them you have to do something first.',
            True,
        ),
        ([K.DISK_FULL, K.REFUSED], 'You have to do something first. The reasons say what is wrong.', True),
        ([K.PARTLY], 'You have to do something first. The reason says what is wrong.', True),
        (
            [K.REFUSED, K.WEB_PAGE, K.BAD_STATUS],
            'Another scan does not help. Try to open the files in your browser. If that does not work either, ask your'
            ' teacher.',
            False,
        ),
        (
            [K.REFUSED],
            'Another scan does not help. Try to open the file in your browser. If that does not work either, ask your'
            ' teacher.',
            False,
        ),
        (
            [K.NOT_WRITABLE, K.NOT_WRITABLE],
            'Moodle-DL may not write to your folder. Check its rights, then scan again.',
            True,
        ),
        ([K.DISK_FULL], 'The disk is full. Free up space, then scan again.', True),
        (
            [K.FILE_IN_USE, K.FILE_IN_USE],
            'The files are open in another program. Close them there, then scan again.',
            True,
        ),
        (
            [K.ELSEWHERE, K.UNENCRYPTED],
            'Another scan does not help. Try to open the files in your browser. If that does not work either, ask your'
            ' teacher. Do not log in there on a page without https.',
            False,
        ),
        (
            [K.UNENCRYPTED],
            'Another scan does not help. Tell the support of your university that the file has no encryption. If you'
            ' open it in your browser, do not log in on a page without https.',
            False,
        ),
        (
            [K.UNENCRYPTED, K.UNENCRYPTED],
            'Another scan does not help. Tell the support of your university that the files have no encryption. If you'
            ' open them in your browser, do not log in on a page without https.',
            False,
        ),
        ([K.UNENCRYPTED, K.DISK_FULL], 'You have to do something first. The reasons say what is wrong.', True),
        (
            [K.UNENCRYPTED, K.TIMEOUT],
            'Scan again to try them once more. For 1 of them you have to do something first.',
            True,
        ),
        ([K.FILE_IN_USE], 'The file is open in another program. Close it there, then scan again.', True),
        (
            [K.NEEDS_BROWSER_LOGIN, K.NEEDS_BROWSER_LOGIN],
            'These files need a new login. Log out and log in again, then scan again.',
            True,
        ),
        (
            [K.ONCE_ONLY],
            'Moodle-DL does not try this again by itself, because teachers see each view. You can choose it under'
            ' Missing files.',
            False,
        ),
    ],
)
def test_the_advice_fits_the_reasons(kinds, advice, is_worth_it):
    assert advise_after_failures(kinds) == advice
    assert is_scan_worth_it_after(kinds) == is_worth_it


@pytest.mark.parametrize('kind', list(DownloadFailureKind))
def test_every_reason_has_an_advice(kind):
    assert advise_after_failures([kind]).endswith('.')


@pytest.mark.parametrize(
    ('error', 'end', 'kind_of_the_button'),
    [
        (OpenedOnlyOnceError('x'), 'under Missing files.', ''),
        (PermissionError(errno.EACCES, 'x'), 'Check its rights, then scan again.', 'primary'),
        (MissingCookiesError('x'), 'Log out and log in again, then scan again.', 'primary'),
        (TimeoutError(), 'Scan again to try them once more.', 'primary'),
    ],
    ids=lambda value: type(value).__name__,
)
def test_page_and_window_give_the_same_advice(window_with_courses, qtbot, monkeypatch, error, end, kind_of_the_button):
    async def fail(task):
        task.status.error = error
        task.report_failure()

    told = []
    monkeypatch.setattr(download_page_module, 'tell', lambda _page, _title, advice, **_: told.append(advice))
    monkeypatch.setattr(Task, 'real_run', fail)
    page = window_with_courses.download_page

    page.start_btn.click()
    wait_for_the_end_of_the_download(qtbot, page)

    assert page.stats_label.text() == f'2 failed. {told[0]}'
    assert told[0].endswith(end)
    assert page.scan_btn.property('kind') == kind_of_the_button


def slides(site, number: int, name: str, size: int, modified: int = 1_700_000_000) -> dict:
    url = site.add_file(f'{number}/mod_resource/content/1/{name}', b'x' * size)
    return resource_module(number, name, url, name, size, modified)


@pytest.fixture
def moved_file(fake_moodle, workdir) -> Path:
    "A sync brought it, and now it is in another section."
    old = slides(fake_moodle, 10, 'old.pdf', 5000)
    fake_moodle.ws['core_enrol_get_users_courses'] = []
    fake_moodle.add_course(303, 'Databases', [section(31, 'Intro', [old]), section(32, 'Week 1', [])])
    sync(*load_configured(workdir, fake_moodle))
    first, second = fake_moodle.course_contents[303]
    second['modules'], first['modules'] = first['modules'], []
    [path] = workdir.rglob('old.pdf')
    return path


@pytest.fixture
def started_downloads(monkeypatch) -> list:
    "The page forgets a download at its end, and a short one can start and end while Qt handles one round of events."
    downloads = []
    start_download = RunControl.start_download

    def note_and_start(control, download):
        downloads.append(download)
        start_download(control, download)

    monkeypatch.setattr(RunControl, 'start_download', note_and_start)
    return downloads


def open_list(window, qtbot):
    main_window = window()
    main_window.resize(800, 600)
    page = main_window.download_page
    qtbot.waitUntil(lambda: page.start_btn.isEnabled() and not page._workers.is_running, timeout=WAIT_MS)
    return page


def add_two_new_files(site) -> None:
    site.course_contents[303][1]['modules'] += [slides(site, 11, 'a.pdf', 2000), slides(site, 12, 'b.pdf', 1000)]


@pytest.mark.parametrize('is_copy_there', [True, False])
def test_a_moved_file_counts_with_its_size_only_if_it_is_downloaded(
    moved_file, fake_moodle, window, qtbot, started_downloads, is_copy_there
):
    add_two_new_files(fake_moodle)
    if not is_copy_there:
        moved_file.unlink()
    page = open_list(window, qtbot)
    headline, details = page.panel.headline.text(), page.stats_label.text()

    page.start_btn.click()
    wait_for_the_end_of_the_download(qtbot, page)
    [status] = [download.status for download in started_downloads]

    assert headline == '3 files to download'
    size = 3000 if is_copy_there else 8000
    assert details.startswith(f'{size_text(size)} in 1 course.')
    assert details.endswith('1 of them only moves to another folder.') == is_copy_there
    assert (status.files_to_download, status.bytes_to_download) == (3, size)


def test_only_moved_files_are_not_called_a_download(moved_file, window, qtbot):
    page = open_list(window, qtbot)
    let_qt_finish()
    shot(page.window(), 'download-only-moved-files')

    assert page.panel.headline.text() == '1 file to move'
    assert page.stats_label.text() == (
        'It has another place on Moodle now, so your copy moves too. Nothing is downloaded.'
    )
    assert page.skip_bar.hint.text() == 'All files in this list will be moved. Tick the ones you want to skip.'
    assert page.start_btn.text() == 'Start download'


def test_the_sentence_above_moved_files_never_speaks_of_a_download(moved_file, fake_moodle, workdir, window, qtbot):
    fake_moodle.course_contents[303][0]['modules'].append(slides(fake_moodle, 11, 'second.pdf', 100))
    sync(*load_configured(workdir, fake_moodle))
    first, second = fake_moodle.course_contents[303]
    first['modules'], second['modules'] = second['modules'], first['modules']
    page = open_list(window, qtbot)
    hint = page.skip_bar.hint

    page._preview_model.tick_all()
    with_two = hint.text()
    page._always_skip_entries({0})
    with_one = hint.text()
    model = page._preview_model
    model.setData(model.index(1, model.COL_SELECT), Qt.CheckState.Unchecked, Qt.ItemDataRole.CheckStateRole)
    with_a_crossed_out_one = hint.text()

    assert with_two == ('2 files are ticked. Choose: skip them only this time, or always. Otherwise they are moved.')
    assert with_a_crossed_out_one == (
        'All files will be moved, except the crossed out ones. Tick the ones you want to skip.'
    )
    assert with_one == '1 file is ticked. Choose: skip it only this time, or always. Otherwise it is moved.'


def test_the_courses_stand_in_the_order_of_the_page_courses(fake_moodle, workdir, window, qtbot, started_downloads):
    fake_moodle.ws['core_enrol_get_users_courses'] = []
    fake_moodle.add_course(1, 'Zoology', [section(1, 'Intro', [slides(fake_moodle, 10, 'known.pdf', 10)])])
    fake_moodle.add_course(2, 'Algebra', [section(2, 'Intro', [slides(fake_moodle, 20, 'changed.pdf', 10)])])
    sync(*load_configured(workdir, fake_moodle))
    fake_moodle.course_contents[1][0]['modules'].append(slides(fake_moodle, 11, 'new.pdf', 10))
    fake_moodle.course_contents[2][0]['modules'] = [
        slides(fake_moodle, 21, 'new-too.pdf', 10),
        slides(fake_moodle, 20, 'changed.pdf', 20, modified=1_700_009_000),
    ]

    page = open_list(window, qtbot)
    names = [file.content_filename for _, file in page._preview_model.entries()]
    page.start_btn.click()
    wait_for_the_end_of_the_download(qtbot, page)
    names_in_the_download = [
        task.file.content_filename for download in started_downloads for task in download.all_tasks
    ]

    assert names == names_in_the_download == ['new.pdf', 'changed.pdf', 'new-too.pdf']
