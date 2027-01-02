"""The window after the folder of Moodle-DL was moved or copied."""

import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

pytest.importorskip('PySide6')

from moodle_dl.config import ConfigHelper  # noqa: E402
from moodle_dl.core.login import check_password, save_checked_login  # noqa: E402
from moodle_dl.core.moved_folder import MoveKind, find_move, follow  # noqa: E402
from moodle_dl.core.run_lock import run_lock  # noqa: E402
from moodle_dl.core.session import Session  # noqa: E402
from moodle_dl.gui import main_window, workers  # noqa: E402
from moodle_dl.gui.dialogs import confirm  # noqa: E402
from moodle_dl.gui.main_window import MainWindow  # noqa: E402
from moodle_dl.gui.pages.download_page import Phase  # noqa: E402
from moodle_dl.gui.pages.folder_page import FolderPage, Purpose  # noqa: E402
from tests.config_on_disk import edit, saved_in  # noqa: E402
from tests.conftest import load_configured, make_opts, sync  # noqa: E402
from tests.gui.helpers import WAIT_MS, add_course, let_qt_finish, shot  # noqa: E402
from tests.gui.layout_checks import cut_off_texts, pages_that_scroll_sideways  # noqa: E402

pytestmark = pytest.mark.gui

FOLLOWED = 'Your folder is in another place now. Moodle-DL has adjusted to that, your files are unchanged.'
NAMES = ['intro.pdf', 'sheet.pdf', 'notes.pdf']


@pytest.fixture
def archive(workdir, fake_moodle) -> Path:
    "With three files, two of them in the course that Moodle does not list any more"
    add_course(fake_moodle)
    sync(*load_configured(workdir, fake_moodle))
    [first] = workdir.rglob('*.pdf')
    with closing(sqlite3.connect(workdir / 'moodle_state.db')) as connection, connection:
        columns = [name for (_, name, *_) in connection.execute('PRAGMA table_info(files)')]
        kept = ', '.join(name for name in columns if name not in ('file_id', 'saved_to', 'content_filename'))
        for name in NAMES[1:]:
            path = first.with_name(name)
            path.write_bytes(name.encode())
            connection.execute(
                f'INSERT INTO files (saved_to, content_filename, {kept}) SELECT ?, ?, {kept} FROM files LIMIT 1',
                (str(path), name),
            )
    return workdir


@pytest.fixture
def answers(monkeypatch, request):
    "The names of the buttons that the user presses, one for each question. Collects the texts of the questions."
    pending, questions = [], []

    def press(dialog):
        dialog.show()
        let_qt_finish()
        questions.append((dialog.accessibleName(), dialog.accessibleDescription()))
        assert dialog.focusWidget().objectName() == 'keep'
        assert cut_off_texts(dialog) == []
        shot(dialog, f'moved-folder-question-{len(questions)}-{request.function.__name__}')
        answer = pending.pop(0)
        if callable(answer):
            answer = answer()
        dialog.findChild(confirm.QWidget, answer).click()
        return dialog.result()

    monkeypatch.setattr(confirm._MessageDialog, 'exec', press)
    pending_and_questions = pending, questions
    yield pending_and_questions
    assert pending == []


@pytest.fixture(autouse=True)
def lists_of_files(monkeypatch):
    "No test may open one, because the paths are not settled."
    opened = []
    monkeypatch.setattr(main_window, 'run_dialog', opened.append)
    yield
    assert opened == []


@pytest.fixture
def open_window(qtbot):
    def open_folder(folder):
        window = MainWindow(make_opts(folder))
        qtbot.addWidget(window)
        window.resize(800, 600)
        window.show()
        return window

    return open_folder


def wait_for_the_scan(qtbot, page):
    qtbot.waitUntil(lambda: page._phase is Phase.PREVIEW and not page._workers.is_running, timeout=WAIT_MS)


def saved_paths(folder) -> set[str]:
    with closing(sqlite3.connect(folder / 'moodle_state.db')) as connection:
        return {path for (path,) in connection.execute('SELECT saved_to FROM files')}


def files_in(folder) -> set[str]:
    return {str(path) for path in folder.rglob('*.pdf')}


def open_session(folder) -> Session:
    opts = make_opts(folder)
    session = Session(opts, ConfigHelper(opts))
    session.load_config()
    return session


def has_open_move(folder) -> bool:
    return find_move(open_session(folder)) is not None


def test_clear_move_is_said_once(archive, tmp_path, open_window, qtbot):
    new = archive.rename(tmp_path / 'new')
    window = open_window(new)
    page = window.download_page

    wait_for_the_scan(qtbot, page)

    assert page.panel.details.text().endswith(FOLLOWED)
    assert saved_paths(new) == files_in(new)
    shot(window, 'download-folder-followed')

    page.scan_btn.click()
    wait_for_the_scan(qtbot, page)

    assert FOLLOWED not in page.panel.details.text()


def test_move_is_still_said_after_a_scan_that_failed(archive, tmp_path, open_window, qtbot, fake_moodle):
    new = archive.rename(tmp_path / 'new')
    answer = fake_moodle.ws['core_webservice_get_site_info']
    fake_moodle.ws['core_webservice_get_site_info'] = {'exception': 'x', 'errorcode': 'x', 'message': 'down'}
    fake_moodle.ws['core_enrol_get_users_courses'], courses = (
        {'exception': 'x', 'errorcode': 'x', 'message': 'down'},
        fake_moodle.ws['core_enrol_get_users_courses'],
    )
    page = open_window(new).download_page
    qtbot.waitUntil(
        lambda: page.panel.headline.text() == 'The scan did not work' and not page._workers.is_running, timeout=WAIT_MS
    )

    fake_moodle.ws['core_webservice_get_site_info'] = answer
    fake_moodle.ws['core_enrol_get_users_courses'] = courses
    page.scan_btn.click()
    wait_for_the_scan(qtbot, page)

    assert page.panel.details.text().endswith(FOLLOWED)


def test_move_is_still_said_after_a_login_that_had_expired(archive, tmp_path, open_window, qtbot, fake_moodle):
    new = archive.rename(tmp_path / 'new')
    fake_moodle.expire_login()
    window = open_window(new)
    page = window.download_page
    qtbot.waitUntil(lambda: page.login_needed_message.isVisible() and not page._workers.is_running, timeout=WAIT_MS)

    session = open_session(new)
    save_checked_login(session, check_password(session, session.config.get_moodle_URL(), 'student', 'correct horse'))
    window.login_page.is_login_again = True
    window._on_login_success()
    wait_for_the_scan(qtbot, page)

    assert page.panel.details.text().endswith(FOLLOWED)
    assert saved_paths(new) == files_in(new)


def test_move_is_not_said_again_after_a_new_login(archive, tmp_path, open_window, qtbot):
    window = open_window(archive.rename(tmp_path / 'new'))
    page = window.download_page
    wait_for_the_scan(qtbot, page)
    before = page.panel.details.text()

    window.login_page.is_login_again = True
    window._on_login_success()
    wait_for_the_scan(qtbot, page)

    assert before.endswith(FOLLOWED)
    assert FOLLOWED not in page.panel.details.text()


def test_login_that_ends_below_the_question_does_not_ask_again(archive, tmp_path, open_window, qtbot, answers):
    copy = Path(shutil.copytree(archive, tmp_path / 'copy'))
    pending, questions = answers
    phases = []

    def log_in_meanwhile() -> str:
        qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)
        window.login_page.is_login_again = True
        window._on_login_success()
        phases.append(page._phase)
        return 'use_files_here'

    pending.append(log_in_meanwhile)
    window = open_window(copy)
    page = window.download_page
    wait_for_the_scan(qtbot, page)

    assert phases == [Phase.IDLE]
    assert len(questions) == 1
    assert saved_paths(copy) == files_in(copy)


@pytest.mark.parametrize('action', [None, 'act_old_files', 'act_missing_files'])
def test_copy_with_a_damaged_database_leaves_the_first_folder_alone(archive, tmp_path, open_window, qtbot, action):
    config = archive / 'config.json'
    values = json.loads(config.read_text(encoding='utf-8'))
    values.update(download_path=str(archive), misc_files_path=str(archive))
    config.write_text(json.dumps(values), encoding='utf-8')
    copy = Path(shutil.copytree(archive, tmp_path / 'copy'))
    (copy / 'moodle_state.db').write_bytes(b'no database' * 1000)
    before = {path: path.stat().st_mtime_ns for path in archive.rglob('*')}
    window = open_window(copy)
    page = window.download_page

    def has_failed() -> bool:
        return page.panel.headline.text() == 'The scan did not work' and not page._workers.is_running

    qtbot.waitUntil(has_failed, timeout=WAIT_MS)
    if action:
        window.act_settings.trigger()
        getattr(window, action).trigger()
        assert window.stack.currentIndex() == MainWindow.PAGE_DOWNLOAD
        qtbot.waitUntil(has_failed, timeout=WAIT_MS)

    assert f'The database in {copy} can not be read' in page.empty_state.text()
    assert {path: path.stat().st_mtime_ns for path in archive.rglob('*')} == before
    let_qt_finish()
    assert cut_off_texts(window) == []
    shot(window, 'download-copy-with-damaged-database')


def test_copy_is_not_scanned_before_the_answer(archive, tmp_path, open_window, qtbot, answers):
    copy = Path(shutil.copytree(archive, tmp_path / 'copy'))
    paths = saved_paths(copy)
    pending, questions = answers
    pending.append('keep')
    window = open_window(copy)
    page = window.download_page

    qtbot.waitUntil(lambda: len(questions) == 1 and not page._workers.is_running, timeout=WAIT_MS)

    assert questions[0][0] == 'Your files are in two places'
    assert f'In {archive} and in this folder, {copy}.' in questions[0][1]
    assert page.panel.headline.text() == 'Ready to look for new files'
    assert saved_paths(copy) == paths

    # The entries could still lead to files of the other folder.
    pending.append('use_files_here')
    window.act_old_files.trigger()
    wait_for_the_scan(qtbot, page)

    assert len(questions) == 2
    assert page.panel.details.text().endswith(FOLLOWED)
    assert saved_paths(copy) == files_in(copy)
    assert saved_paths(archive) == files_in(archive) == paths


@pytest.mark.parametrize('action', ['act_old_files', 'act_missing_files'])
def test_files_of_a_copy_are_not_listed_after_a_login_without_a_scan(
    archive, tmp_path, open_window, qtbot, answers, action
):
    copy = Path(shutil.copytree(archive, tmp_path / 'copy'))
    config = json.loads((copy / 'config.json').read_text(encoding='utf-8'))
    token = config.pop('token')
    (copy / 'config.json').write_text(json.dumps(config), encoding='utf-8')
    window = open_window(copy)
    window.config.set_property('token', token)
    window._on_login_success()
    pending, questions = answers
    assert questions == []

    pending.append('keep')
    getattr(window, action).trigger()

    qtbot.waitUntil(lambda: len(questions) == 1 and not window.download_page._workers.is_running, timeout=WAIT_MS)
    assert questions[0][0] == 'Your files are in two places'
    assert window.stack.currentIndex() == MainWindow.PAGE_DOWNLOAD


def test_open_settings_do_not_bring_the_old_folder_back(archive, tmp_path, open_window, qtbot):
    config = archive / 'config.json'
    values = json.loads(config.read_text(encoding='utf-8'))
    values.update(download_path=str(archive), misc_files_path=str(archive))
    config.write_text(json.dumps(values), encoding='utf-8')
    new = archive.rename(tmp_path / 'new')
    # The scan waits for another run, and the user opens the settings meanwhile.
    with run_lock(open_session(new)):
        window = open_window(new)
        page = window.settings_page
        page.on_show()
        assert page.download_path_input.text() == str(archive)
    wait_for_the_scan(qtbot, window.download_page)

    page.save_btn.click()

    assert not {'download_path', 'misc_files_path'} & json.loads((new / 'config.json').read_text()).keys()


def test_rest_of_the_folder_can_follow_while_the_window_asks(archive, tmp_path, open_window, qtbot, answers):
    new = archive.rename(tmp_path / 'new')
    [folder] = {path.parent for path in new.rglob('*.pdf')}
    for name in NAMES[1:]:
        (folder / name).rename(tmp_path / name)
    pending, questions = answers

    def move_the_rest() -> str:
        for name in NAMES[1:]:
            (tmp_path / name).rename(folder / name)
        return 'check_again'

    pending += ['check_again', move_the_rest]
    page = open_window(new).download_page

    wait_for_the_scan(qtbot, page)

    assert [title for title, _ in questions] == ['Many files are not in this folder'] * 2
    assert 'Moodle-DL finds 1 of 3 files here.' in questions[0][1]
    assert page.panel.details.text().endswith(FOLLOWED)
    assert saved_paths(new) == files_in(new)


@pytest.mark.parametrize('answer', ['keep', 'use_files_here'])
def test_few_files_do_not_hold_up_the_scan(archive, tmp_path, open_window, qtbot, answers, answer):
    new = archive.rename(tmp_path / 'new')
    for name in NAMES[1:]:
        next(new.rglob(name)).unlink()
    pending, questions = answers
    pending.append(answer)
    page = open_window(new).download_page
    wait_for_the_scan(qtbot, page)

    page.scan_btn.click()
    wait_for_the_scan(qtbot, page)

    # Not asked again before the next start
    assert len(questions) == 1
    assert has_open_move(new) == (answer == 'keep')


def test_questions_fit_with_a_large_font(german, large_font, archive, tmp_path, open_window, qtbot, answers):
    long_place = tmp_path / 'Ein sehr langer Name' / 'Universität' / 'Wintersemester'
    long_place.mkdir(parents=True)
    copy = Path(shutil.copytree(archive, long_place / 'copy'))
    pending, questions = answers
    pending.append('use_files_here')
    window = open_window(copy)

    wait_for_the_scan(qtbot, window.download_page)

    assert questions[0][0] == 'Deine Dateien liegen an zwei Orten'
    assert cut_off_texts(window) + pages_that_scroll_sideways(window) == []


def test_saved_settings_name_only_other_folders(archive, tmp_path, open_window, qtbot):
    config = archive / 'config.json'
    values = json.loads(config.read_text(encoding='utf-8'))
    values.update(download_path=str(archive), misc_files_path=str(archive))
    config.write_text(json.dumps(values), encoding='utf-8')
    window = open_window(archive)
    wait_for_the_scan(qtbot, window.download_page)
    window.act_settings.trigger()
    page = window.settings_page

    page.save_btn.click()
    saved = json.loads(config.read_text(encoding='utf-8'))
    page.download_path_input.setText(str(tmp_path / 'cloud'))
    page.save_btn.click()
    saved_with_another = json.loads(config.read_text(encoding='utf-8'))

    assert not {'download_path', 'misc_files_path'} & saved.keys()
    assert saved_with_another['download_path'] == str(tmp_path / 'cloud')
    assert 'misc_files_path' not in saved_with_another


@pytest.mark.parametrize('is_copy', [False, True])
def test_downloads_in_a_folder_inside_are_still_recognised_after_saving(archive, tmp_path, open_window, qtbot, is_copy):
    downloads = archive / 'downloads'
    downloads.mkdir()
    [course] = {path.parents[1] for path in archive.rglob('*.pdf')}
    course.rename(downloads / course.name)
    config = archive / 'config.json'
    values = json.loads(config.read_text(encoding='utf-8'))
    values.update(download_path=str(downloads), misc_files_path=str(archive))
    config.write_text(json.dumps(values), encoding='utf-8')
    window = open_window(archive)
    wait_for_the_scan(qtbot, window.download_page)
    window.act_settings.trigger()

    window.settings_page.save_btn.click()

    new = Path(shutil.copytree(archive, tmp_path / 'new'))
    if not is_copy:
        shutil.rmtree(downloads)
        (archive / 'config.json').unlink()
        (archive / 'moodle_state.db').unlink()
    move = find_move(open_session(new))
    assert move.kind is (MoveKind.TWO_PLACES if is_copy else MoveKind.CLEAR)
    assert move.download_path == new / 'downloads'


def test_card_of_a_moved_folder_names_the_old_place(archive, tmp_path, qtbot):
    new = archive.rename(tmp_path / 'new')
    page = FolderPage(Purpose.REPLACE_THE_LAST_FOLDER)
    qtbot.addWidget(page)

    page.choose(new)

    assert f'Files of Moodle-DL from {archive} are here. It goes on with them.' in page.card.text()
    assert page.continue_btn.text() == 'Continue'


@pytest.fixture
def copy_with_old_settings(archive, tmp_path) -> Path:
    edit(archive / 'config.json', download_path=str(archive), misc_files_path=str(archive))
    return Path(shutil.copytree(archive, tmp_path / 'copy'))


@pytest.mark.parametrize('moment', ['during the question', 'after the scan has looked'])
def test_an_answer_does_not_count_for_folders_that_were_chosen_later(
    archive, copy_with_old_settings, tmp_path, open_window, qtbot, answers, monkeypatch, moment
):
    copy, other_folder = copy_with_old_settings, tmp_path / 'other'
    other_folder.mkdir()
    paths_before = saved_paths(copy)

    def choose_another_folder() -> None:
        edit(copy / 'config.json', download_path=str(other_folder))

    def answer_after_a_change() -> str:
        choose_another_folder()
        return 'use_files_here'

    def follow_after_a_change(session, move) -> bool:
        choose_another_folder()
        return follow(session, move)

    pending, questions = answers
    if moment == 'during the question':
        pending += [answer_after_a_change, 'keep']
    else:
        monkeypatch.setattr(workers, 'follow', follow_after_a_change)
        pending += ['use_files_here', 'keep']
    page = open_window(copy).download_page
    qtbot.waitUntil(lambda: len(questions) == 2 and not page._workers.is_running, timeout=WAIT_MS)
    assert saved_paths(copy) == paths_before
    assert saved_in(copy / 'config.json')['download_path'] == str(other_folder)

    # The last answer was no, so the yes before it is forgotten, also if its folders come back.
    edit(copy / 'config.json', download_path=str(archive))
    pending.append('keep')
    page.scan_btn.click()
    qtbot.waitUntil(lambda: len(questions) == 3 and not page._workers.is_running, timeout=WAIT_MS)

    assert saved_paths(copy) == paths_before
