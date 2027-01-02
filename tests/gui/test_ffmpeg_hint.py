"""The hint that ffmpeg is missing stands where videos are chosen, and in the result of a download with videos."""

import json
from types import SimpleNamespace

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import QPoint  # noqa: E402

from moodle_dl import bundled_tools  # noqa: E402
from moodle_dl.gui.pages import download_page  # noqa: E402
from moodle_dl.gui.widgets import ffmpeg_hint  # noqa: E402
from moodle_dl.types import TaskState, TaskStatus  # noqa: E402
from tests.conftest import write_config  # noqa: E402
from tests.gui.helpers import let_qt_finish, shot  # noqa: E402
from tests.gui.layout_checks import cut_off_texts, is_in_sight, pages_that_scroll_sideways  # noqa: E402
from tests.gui.test_accessibility import problems_of  # noqa: E402

pytestmark = pytest.mark.gui


@pytest.fixture
def path_folder(tmp_path, monkeypatch):
    "The only folder in PATH, so that a real ffmpeg of the computer does not count."
    folder = tmp_path / 'bin'
    folder.mkdir()
    monkeypatch.setenv('PATH', str(folder))
    return folder


def install_ffmpeg(folder):
    program = folder / ('ffmpeg.exe' if bundled_tools._ON_WINDOWS else 'ffmpeg')
    program.touch(mode=0o755)
    return program


@pytest.fixture
def open_options(window, workdir, fake_moodle):
    def open_page(**config):
        write_config(workdir, fake_moodle, **config)
        main_window = window()
        main_window.resize(800, 600)
        main_window.act_config.trigger()
        page = main_window.config_page
        page.tabs.setCurrentWidget(page.options_tab)
        return page

    return open_page


def test_hint_stands_there_while_videos_are_ticked(open_options, path_folder):
    page = open_options(download_linked_files=True)
    assert page.ffmpeg_hint.isVisible()
    assert page.ffmpeg_hint.guide_btn.isVisible()
    shot(page.window(), 'ffmpeg-missing')

    page.opt_linked_files.click()
    assert not page.ffmpeg_hint.isVisible()

    page.opt_view_logging_mods['kalvidres'].click()
    assert page.ffmpeg_hint.isVisible()


def test_no_hint_with_ffmpeg(open_options, path_folder):
    install_ffmpeg(path_folder)

    page = open_options(download_linked_files=True)

    assert not page.ffmpeg_hint.isVisible()


def test_only_a_tick_is_read_out_loud(open_options, path_folder, monkeypatch):
    spoken = []
    monkeypatch.setattr('moodle_dl.gui.widgets.message.announce', lambda _widget, text: spoken.append(text))
    page = open_options(download_linked_files=True)
    assert spoken == []

    page.opt_view_logging_mods['lti'].click()

    assert len(spoken) == 1


def test_button_opens_the_guide(open_options, path_folder, monkeypatch):
    opened = []
    monkeypatch.setattr(ffmpeg_hint, 'open_link', opened.append)

    open_options(download_linked_files=True).ffmpeg_hint.guide_btn.click()

    assert opened == ['https://github.com/C0D3D3V/Moodle-DL/blob/main/docs/user/ffmpeg.md']


@pytest.mark.parametrize('is_installed', [True, False])
def test_wrong_place_can_be_forgotten(open_options, path_folder, workdir, is_installed):
    if is_installed:
        program = install_ffmpeg(path_folder)
    options = {'ffmpeg_location': str(workdir / 'gone'), 'format': 'best'}
    page = open_options(download_linked_files=True, yt_dlp_options=options)
    hint = page.ffmpeg_hint
    assert str(workdir / 'gone') in hint.text()
    shot(page.window(), 'ffmpeg-wrong-place')

    hint.forget_btn.click()

    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert saved['yt_dlp_options'] == {'format': 'best'}
    assert not hint.forget_btn.isVisible()
    if is_installed:
        assert hint.level == 'success'
        assert str(program) in hint.text()
        assert page.window().focusWidget() is page.opt_linked_files
    else:
        assert 'ffmpeg is missing' in hint.text()
        assert page.window().focusWidget() is hint.guide_btn


def test_the_answer_stays_if_this_press_has_replaced_a_damaged_file(open_options, path_folder, workdir):
    install_ffmpeg(path_folder)
    page = open_options(
        download_linked_files=True, download_submissions=True, yt_dlp_options={'ffmpeg_location': str(workdir / 'gone')}
    )
    (workdir / 'config.json').write_bytes(b'{"token": "a-token",,}')

    page.ffmpeg_hint.forget_btn.click()
    page.ffmpeg_hint.forget_btn.click()
    let_qt_finish()

    assert not page.opt_submissions.isChecked()
    assert page.ffmpeg_hint.isVisible()
    assert page.ffmpeg_hint.level == 'success'


def test_failed_save_is_shown_in_the_hint(open_options, path_folder, workdir, monkeypatch):
    page = open_options(download_linked_files=True, yt_dlp_options={'ffmpeg_location': str(workdir / 'gone')})

    def fail(_content):
        raise PermissionError('refused')

    monkeypatch.setattr(page.config._file, 'replace', fail)

    page.ffmpeg_hint.forget_btn.click()

    assert page.ffmpeg_hint.level == 'error'
    assert page.ffmpeg_hint.forget_btn.isVisible()


@pytest.mark.parametrize(
    ('make_place', 'is_right'),
    [(install_ffmpeg, True), (lambda folder: folder, False), (lambda folder: install_ffmpeg(folder).parent, True)],
)
def test_which_places_are_wrong(tmp_path, make_place, is_right):
    place = str(make_place(tmp_path))

    assert bundled_tools.find_wrong_ffmpeg_location({'ffmpeg_location': place}) == (None if is_right else place)


@pytest.mark.parametrize('font', ['normal', 'large'])
def test_german_hint_fits_into_a_small_window(german, open_options, path_folder, workdir, request, font):
    if font == 'large':
        request.getfixturevalue('large_font')
    place = str(workdir / ('Einfuehrung_in_die_Programmierung' * 3))
    page = open_options(download_linked_files=True, yt_dlp_options={'ffmpeg_location': place})

    for state in ('wrong-place', 'missing'):
        let_qt_finish()
        page.options_scroll.verticalScrollBar().setValue(
            page.ffmpeg_hint.mapTo(page.options_scroll.widget(), QPoint()).y()
        )
        assert is_in_sight(page.ffmpeg_hint)
        shot(page.window(), f'ffmpeg-german-{state}')
        assert cut_off_texts(page) == []
        assert pages_that_scroll_sideways(page) == []
        assert problems_of(page) == []
        page.ffmpeg_hint.forget_btn.click()


@pytest.mark.parametrize(('has_video', 'is_missing'), [(True, True), (True, False), (False, True)])
def test_result_of_a_download_names_ffmpeg_only_after_videos(window, monkeypatch, has_video, is_missing):
    monkeypatch.setattr(download_page, 'is_ffmpeg_missing', lambda _options: is_missing)
    page = window().download_page
    status = TaskStatus()
    status.state = TaskState.FINISHED
    status.yt_dlp_current_file = 'lecture.mp4.part' if has_video else None
    file = SimpleNamespace(content_filename='lecture', content_filesize=1)
    page._task_model.set_tasks(
        [SimpleNamespace(task_id=1, course=SimpleNamespace(fullname='Algebra'), file=file, status=status)]
    )

    page._show_result()

    assert ('ffmpeg is missing' in page.stats_label.text()) == (has_video and is_missing)
