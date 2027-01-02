"""A setting that nobody can read: the window names it, leads to it, and only what the user sets there replaces it."""

import json

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QPushButton  # noqa: E402

from moodle_dl.config_schema import COURSE_OPTIONS  # noqa: E402
from moodle_dl.gui import workers as workers_module  # noqa: E402
from moodle_dl.gui.dialogs.course_options_dialog import CourseOptionsDialog  # noqa: E402
from moodle_dl.gui.pages import download_page as download_page_module  # noqa: E402
from moodle_dl.gui.pages.download_page import Phase  # noqa: E402
from moodle_dl.gui.widgets.unreadable_settings_texts import names_of_settings  # noqa: E402
from tests.conftest import make_opts  # noqa: E402
from tests.gui.helpers import WAIT_MS, let_qt_finish, shot  # noqa: E402

pytestmark = pytest.mark.gui

UNREADABLE = {
    'download_path': 5,
    'misc_files_path': [1],
    'restricted_filenames': 'perhaps',
    'exclude_file_extensions': {'pdf': True},
    'max_file_size': 'big',
    'download_domains_whitelist': [5],
    'download_domains_blacklist': [None],
}


@pytest.fixture
def window(window_with_courses, qtbot):
    with qtbot.waitActive(window_with_courses, timeout=WAIT_MS):
        window_with_courses.activateWindow()
    return window_with_courses


def saved(workdir) -> dict:
    return json.loads((workdir / 'config.json').read_text(encoding='utf-8'))


def write_by_hand(workdir, **settings) -> None:
    (workdir / 'config.json').write_text(json.dumps({**saved(workdir), **settings}), encoding='utf-8')


def scan(window, qtbot, *phases: Phase):
    page = window.download_page
    page.scan_btn.setFocus()
    page.scan_btn.click()
    qtbot.waitUntil(lambda: page._phase in phases and not page._workers.is_running, timeout=WAIT_MS)
    let_qt_finish()
    return page


def scan_that_fails(window, qtbot):
    page = window.download_page
    page.scan_btn.setFocus()
    page.scan_btn.click()
    qtbot.waitUntil(lambda: page.panel.headline.text() == 'The scan did not work', timeout=WAIT_MS)
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)
    return page


def open_settings(window):
    window.act_settings.trigger()
    return window.settings_page


def set_anew(page, key: str, workdir, qtbot) -> None:
    "As a user does it, with the answer that looks like the empty field"
    if key in ('download_path', 'misc_files_path'):
        field = {'download_path': page.download_path_input, 'misc_files_path': page.misc_path_input}[key]
        field.setText(str(workdir))
    elif key == 'restricted_filenames':
        page.cb_restricted_filenames.click()
        page.cb_restricted_filenames.click()
    elif key == 'max_file_size':
        page.spin_max_file_size.stepUp()
    else:
        fields = {'exclude_file_extensions': page.exclude_extensions_input, **page._lists_of_websites()}
        qtbot.keyClicks(fields[key], 'x')
        qtbot.keyClick(fields[key], Qt.Key.Key_Backspace)


@pytest.mark.parametrize('key', UNREADABLE)
def test_a_failed_scan_leads_to_the_field_and_what_is_set_there_repairs_it(window, qtbot, workdir, fake_moodle, key):
    write_by_hand(workdir, download_linked_files=True, **{key: UNREADABLE[key]})
    fake_moodle.calls.clear()

    page = scan_that_fails(window, qtbot)

    assert f'can not read your setting "{names_of_settings()[key]}"' in page.stats_label.text()
    assert key in page.empty_state._text.text()
    assert fake_moodle.calls == []
    assert QApplication.focusWidget() is page.open_settings_btn
    shot(window, f'unreadable_{key}')
    page.open_settings_btn.click()
    settings = window.settings_page
    message = settings._messages_about_unreadable[key]
    assert message.isVisible()
    assert message.text() in QApplication.focusWidget().accessibleDescription()
    shot(window, f'unreadable_{key}_in_the_settings')

    set_anew(settings, key, workdir, qtbot)
    settings.save_btn.click()

    assert settings.save_bar.message.text() == 'Settings saved.'
    assert not message.isVisible()
    assert saved(workdir).get(key) in (None, [], 0, False)
    window.act_download.trigger()
    qtbot.waitUntil(lambda: page._phase is Phase.PREVIEW and not page._workers.is_running, timeout=WAIT_MS)


def test_a_save_leaves_each_unreadable_field_that_nobody_has_changed(window, workdir):
    write_by_hand(workdir, **UNREADABLE, max_parallel_downloads='many', write_link='perhaps')
    window.config.load()
    page = open_settings(window)
    assert not page.has_unsaved_changes()

    page.cb_verbose.click()
    page.save_btn.click()

    after = saved(workdir)
    assert after['verbose'] is True
    assert {key: after[key] for key in UNREADABLE} == UNREADABLE
    assert after['max_parallel_downloads'] == 'many'
    assert not page.has_unsaved_changes()
    assert all(message.isVisibleTo(page) for message in page._messages_about_unreadable.values())


WITH_EMPTY_ANSWER = ['exclude_file_extensions', 'download_domains_whitelist', 'download_domains_blacklist']


def empty_answer_button(window, key: str) -> QPushButton:
    return window.findChild(QPushButton, f'leave_empty_{key}')


@pytest.fixture
def settings(window, workdir):
    write_by_hand(workdir, **UNREADABLE)
    window.config.load()
    return open_settings(window)


@pytest.mark.parametrize('key', WITH_EMPTY_ANSWER)
def test_one_press_chooses_the_empty_answer(settings, workdir, key):
    message, answer_btn = settings._messages_about_unreadable[key], empty_answer_button(settings, key)
    settings.save_bar.message.show_text('Settings saved.', 'success')
    settings.show_setting(key)

    answer_btn.click()

    assert message.text() == f'Chosen: "{answer_btn.text()}". This counts once you save.'
    assert message.text() in QApplication.focusWidget().accessibleDescription()
    assert not answer_btn.isVisible()
    assert settings.save_bar.message.isHidden()
    assert settings.has_unsaved_changes()
    settings.save_btn.click()
    assert saved(workdir)[key] == []
    assert message.isHidden()
    assert {other: saved(workdir)[other] for other in UNREADABLE if other != key} == {
        other: value for other, value in UNREADABLE.items() if other != key
    }


@pytest.mark.parametrize('key', WITH_EMPTY_ANSWER)
def test_what_is_typed_after_the_press_counts(settings, qtbot, workdir, key):
    empty_answer_button(settings, key).click()

    qtbot.keyClicks(QApplication.focusWidget(), 'x')

    assert settings._messages_about_unreadable[key].isHidden()
    settings.save_btn.click()
    assert saved(workdir)[key] == ['x']


def test_a_discarded_empty_answer_is_offered_again(settings, workdir):
    empty_answer_button(settings, 'exclude_file_extensions').click()

    settings.discard_changes()

    assert empty_answer_button(settings, 'exclude_file_extensions').isVisible()
    assert not settings.has_unsaved_changes()
    settings.save_btn.click()
    assert saved(workdir)['exclude_file_extensions'] == UNREADABLE['exclude_file_extensions']


def test_zero_is_an_answer_for_the_largest_file(settings, qtbot, workdir):
    settings.spin_max_file_size.setFocus()
    qtbot.keyClicks(settings.spin_max_file_size, '0')

    settings.save_btn.click()

    assert saved(workdir)['max_file_size'] == 0


def test_unreadable_fields_are_empty(window, workdir):
    write_by_hand(workdir, **UNREADABLE)
    window.config.load()

    page = open_settings(window)

    assert [field.text() for field in (page.download_path_input, page.misc_path_input)] == ['', '']
    assert page.exclude_extensions_input.text() == ''
    assert page.spin_max_file_size.findChild(QLineEdit).text().strip() == ''
    assert page.cb_restricted_filenames.checkState() is Qt.CheckState.PartiallyChecked


def test_a_half_ticked_box_has_only_two_states_after_the_first_click(window, workdir):
    write_by_hand(workdir, restricted_filenames='perhaps')
    window.config.load()
    box = open_settings(window).cb_restricted_filenames

    states = []
    for _click in range(3):
        box.click()
        states.append(box.checkState())

    assert states == [Qt.CheckState.Checked, Qt.CheckState.Unchecked, Qt.CheckState.Checked]


@pytest.mark.parametrize('opens', [True, False])
def test_a_list_without_a_field_leads_to_the_folder(window, qtbot, workdir, monkeypatch, opens):
    opened = []
    monkeypatch.setattr(download_page_module, 'open_link', lambda address: opened.append(address) or opens)
    write_by_hand(workdir, always_skip_files=[5], options_of_courses=[5])

    page = scan_that_fails(window, qtbot)
    page.open_folder_btn.click()

    assert '"always_skip_files"' in page.stats_label.text()
    assert 'write {}.' in page.stats_label.text()
    assert page.open_settings_btn.isHidden()
    assert page.open_folder_btn.property('kind') == 'primary'
    assert opened[0].startswith('file:')
    assert page.browser_message.isVisible() is not opens
    assert opens or str(workdir) in page.browser_message.text()


def test_settings_with_and_without_a_field_are_named_together(window, qtbot, workdir):
    write_by_hand(workdir, always_skip_files=[5], max_file_size='big', restricted_filenames='perhaps')

    page = scan_that_fails(window, qtbot)

    assert '"Only simple characters in file names", "Largest file"' in page.stats_label.text()
    assert '"always_skip_files"' in page.stats_label.text()
    assert page.open_folder_btn.property('kind') == ''
    page.open_settings_btn.click()
    assert QApplication.focusWidget() is window.settings_page.cb_restricted_filenames


def test_a_scan_after_a_correction_by_hand_works(window, qtbot, workdir):
    write_by_hand(workdir, always_skip_files=[5])
    scan_that_fails(window, qtbot)
    write_by_hand(workdir, always_skip_files=[])

    page = scan(window, qtbot, Phase.PREVIEW)

    assert page.panel.headline.text() == '2 files to download'


def test_a_setting_damaged_after_the_scan_leads_to_its_field(window, qtbot, workdir):
    page = scan(window, qtbot, Phase.PREVIEW)
    write_by_hand(workdir, max_file_size='big')

    page.start_btn.click()

    qtbot.waitUntil(lambda: page.panel.headline.text() == 'The scan did not work', timeout=WAIT_MS)
    assert '"Largest file"' in page.stats_label.text()
    assert page.open_settings_btn.isVisible()


def test_a_setting_damaged_while_the_download_starts_is_named(window, qtbot, workdir, fake_moodle, monkeypatch):
    page = scan(window, qtbot, Phase.PREVIEW)
    real_download = workers_module.download

    async def download_with_a_damaged_setting(session, plan, control):
        write_by_hand(workdir, max_file_size='big')
        session.config.load()
        return await real_download(session, plan, control)

    monkeypatch.setattr(workers_module, 'download', download_with_a_damaged_setting)
    fake_moodle.calls.clear()

    page.start_btn.click()

    qtbot.waitUntil(lambda: page.panel.headline.text() == 'The download stopped with an error', timeout=WAIT_MS)
    assert 'max_file_size in config.json must be' in page.stats_label.text()
    assert page.scan_btn.isVisible()
    assert fake_moodle.calls == []


def test_missing_files_do_not_look_into_a_database_in_another_folder(window, qtbot, workdir):
    write_by_hand(workdir, misc_files_path=5)
    window.config.load()

    window._on_missing_files()

    page = window.download_page
    qtbot.waitUntil(lambda: page.panel.headline.text() == 'The scan did not work', timeout=WAIT_MS)
    assert 'Database and cookies' in page.stats_label.text()


WRONG = {'excluded_sections': {'12': True}, 'overwrite_name_with': ['Mine']}


def test_a_course_with_unreadable_options_leads_to_them(window, qtbot, workdir, monkeypatch):
    write_by_hand(workdir, options_of_courses={'303': WRONG})
    opened = []

    def repair(dialog):
        opened.append(dialog)
        dialog.custom_name_input.setFocus()
        qtbot.keyClicks(dialog.custom_name_input, 'Mine')
        window.config.update_options_of_course(303, {'excluded_sections': []})
        dialog.save_btn.click()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(CourseOptionsDialog, 'exec', repair)

    page = scan(window, qtbot, Phase.PREVIEW)
    message = page.left_out_courses_message

    assert 'because Moodle-DL can not read these options of it: Own folder name, Sections.' in message.text()
    assert message.open_btn.isHidden()
    assert not message.options_btn.isHidden()
    shot(window, 'course_with_unreadable_options')
    message.options_btn.click()
    qtbot.waitUntil(lambda: page._phase is Phase.PREVIEW and not page._workers.is_running, timeout=WAIT_MS)
    assert len(opened) == 1
    assert message.isHidden()
    assert page.panel.headline.text() == '2 files to download'


def test_all_courses_with_unreadable_options_are_no_empty_scan(window, qtbot, workdir):
    write_by_hand(workdir, options_of_courses={'303': WRONG, '304': WRONG})

    page = scan(window, qtbot, Phase.PREVIEW)

    assert page.panel.headline.text() == 'No course was scanned'
    assert not page.left_out_courses_message.choose_btn.isHidden()
    assert page.left_out_courses_message.options_btn.isHidden()
    shot(window, 'no_course_was_scanned')
    page.left_out_courses_message.hide_btn.click()
    page._show_preview()
    assert page.stats_label.text() == ('All chosen courses are left out, because Moodle-DL can not read their options.')


def test_an_unreadable_list_of_public_courses_is_named_after_the_scan(window, qtbot, workdir):
    write_by_hand(workdir, download_public_course_ids='History')

    page = scan(window, qtbot, Phase.PREVIEW)

    assert 'which public courses you have chosen' in page.left_out_courses_message.text()
    page.left_out_courses_message.show_public_btn.click()
    assert window.stack.currentIndex() == window.PAGE_CONFIG


@pytest.fixture
def course_dialog(window, qtbot, workdir):
    def open_dialog(options):
        write_by_hand(workdir, options_of_courses={'303': options})
        window.config.load()
        dialog = CourseOptionsDialog(window.config, make_opts(workdir), 303, 'Analysis')
        qtbot.addWidget(dialog)
        dialog.show()
        return dialog

    return open_dialog


ALL_WRONG = {**WRONG, 'create_directory_structure': 'perhaps', 'download_open_quiz_attempts': 'true'}


def test_a_save_of_the_options_leaves_what_nobody_has_changed(course_dialog, workdir):
    dialog = course_dialog(ALL_WRONG)
    shot(dialog, 'course_options_unreadable')
    dialog._on_sections_fetched([{'id': 12, 'name': 'Week 1'}, {'id': 13, 'name': 'Week 2'}])

    dialog.save_btn.click()

    assert saved(workdir)['options_of_courses'] == {'303': ALL_WRONG}


def test_what_is_set_in_the_options_replaces_the_value(course_dialog, qtbot, workdir):
    dialog = course_dialog(ALL_WRONG)
    dialog._on_sections_fetched([{'id': 12, 'name': 'Week 1'}, {'id': 13, 'name': 'Week 2'}])
    qtbot.keyClicks(dialog.custom_name_input, 'x')
    qtbot.keyClick(dialog.custom_name_input, Qt.Key.Key_Backspace)
    dialog.cb_create_dir.click()
    dialog._section_checkboxes[12].click()

    dialog.save_btn.click()

    options = saved(workdir)['options_of_courses']['303']
    assert options == {
        'overwrite_name_with': None,
        'create_directory_structure': True,
        'excluded_sections': [12],
        'download_open_quiz_attempts': 'true',
    }
    assert COURSE_OPTIONS.read(options).value['excluded_sections'] == [12]


def test_options_that_are_no_object_stay_until_something_is_set(course_dialog, qtbot, workdir):
    dialog = course_dialog(['12'])
    assert dialog.name_message.isVisible()
    assert dialog.create_dir_message.isVisible()
    assert dialog.sections_message.isVisible()

    dialog.save_btn.click()

    assert saved(workdir)['options_of_courses'] == {'303': ['12']}


SECTIONS = [{'id': 5, 'name': 'Week 1'}, {'id': 13, 'name': 'Week 2'}]


def test_one_press_takes_the_name_from_moodle(course_dialog, workdir):
    dialog = course_dialog({'overwrite_name_with': ['Mine'], 'excluded_sections': [13]})

    empty_answer_button(dialog, 'overwrite_name_with').click()

    assert dialog.focusWidget() is dialog.custom_name_input
    dialog.save_btn.click()
    options = saved(workdir)['options_of_courses']['303']
    assert (options['overwrite_name_with'], options['excluded_sections']) == (None, [13])


@pytest.mark.parametrize('loads', ['never', 'before', 'after'])
def test_one_press_leaves_out_no_section(course_dialog, workdir, loads):
    dialog = course_dialog({'excluded_sections': [5, 'x']})
    if loads == 'before':
        dialog._on_sections_fetched(SECTIONS)

    empty_answer_button(dialog, 'excluded_sections').click()
    if loads == 'after':
        dialog._on_sections_fetched(SECTIONS)

    assert all(checkbox.isChecked() for checkbox in dialog._section_checkboxes.values())
    assert dialog.focusWidget() is dialog.load_sections_btn
    shot(dialog, f'no_section_left_out_{loads}_loaded')
    dialog.save_btn.click()
    assert saved(workdir)['options_of_courses']['303']['excluded_sections'] == []


@pytest.mark.parametrize('loads_before', [True, False])
def test_a_section_unticked_after_the_press_is_left_out(course_dialog, workdir, loads_before):
    dialog = course_dialog({'excluded_sections': [5, 'x']})
    if loads_before:
        dialog._on_sections_fetched(SECTIONS)
    empty_answer_button(dialog, 'excluded_sections').click()
    if not loads_before:
        dialog._on_sections_fetched(SECTIONS)

    dialog._section_checkboxes[13].click()

    assert dialog.sections_message.isHidden()
    dialog.save_btn.click()
    assert saved(workdir)['options_of_courses']['303']['excluded_sections'] == [13]


@pytest.mark.parametrize(
    ('options', 'focused'),
    [
        (ALL_WRONG, 'overwrite_name_with'),
        ({'create_directory_structure': 'perhaps', 'excluded_sections': 'x'}, 'create_directory_structure'),
        ({'excluded_sections': 'x'}, 'load_sections'),
    ],
)
def test_the_first_option_with_a_problem_has_the_focus_and_is_in_sight(
    course_dialog, qtbot, german, large_font, options, focused
):
    dialog = course_dialog(options)
    dialog.resize(dialog.minimumSize())

    control = dialog.focusWidget()

    assert control.objectName() == focused
    message = {
        'overwrite_name_with': dialog.name_message,
        'create_directory_structure': dialog.create_dir_message,
        'load_sections': dialog.sections_message,
    }[focused]
    assert message.text() in control.accessibleDescription()
    qtbot.waitUntil(lambda: not control.visibleRegion().isEmpty(), timeout=WAIT_MS)


def test_settings_follow_permissions_that_another_program_has_withdrawn(window, qtbot, workdir):
    write_by_hand(workdir, skip_cert_verify=True, send_token_unencrypted_to=['files.invalid'])
    window.config.load()
    page = open_settings(window)
    page.cb_verbose.click()
    write_by_hand(workdir, skip_cert_verify=False, send_token_unencrypted_to=[])
    window.config.load()

    page.show_permissions_changed_elsewhere()

    assert not page.cb_skip_cert.isChecked()
    assert page.unencrypted_servers_input.toPlainText() == ''
    assert page.cb_verbose.isChecked()
    page.cb_skip_cert.click()
    page.save_btn.click()
    assert (saved(workdir)['skip_cert_verify'], saved(workdir)['verbose']) == (True, True)


@pytest.mark.parametrize('key', UNREADABLE)
def test_the_field_and_its_message_are_in_sight(window, qtbot, workdir, german, key):
    write_by_hand(workdir, **UNREADABLE)
    window.config.load()

    window._on_setting_wanted(key)

    page = window.settings_page
    message, viewport = page._messages_about_unreadable[key], page._scroll.viewport()

    def is_in_sight() -> bool:
        return viewport.rect().contains(message.rect().translated(message.mapTo(viewport, message.rect().topLeft())))

    qtbot.waitUntil(is_in_sight, timeout=WAIT_MS)
