"""The interactive config wizard, with answers in place of the terminal prompt."""

import json

import pytest
import readchar

from moodle_dl import cli
from moodle_dl.cli.config_wizard import ConfigWizard
from moodle_dl.cli.prompts import Cutie
from moodle_dl.config import ConfigHelper, default_options_of_course, own_name_from
from moodle_dl.config_schema import view_logging_option
from moodle_dl.file_naming import NAMING_IN_LISTS
from moodle_dl.types import OPEN_ATTEMPTS_WARNING, VIEW_LOGGING_MODS, VIEW_LOGGING_WARNING, Course
from tests.config_on_disk import saved_in
from tests.conftest import make_opts
from tests.fake_moodle import section

ENTER, SPACE, UP, DOWN = readchar.key.ENTER, readchar.key.SPACE, readchar.key.UP, readchar.key.DOWN
KEEP_BLACKLIST = [ENTER]
SWITCH_TO_WHITELIST = [UP, ENTER]
UNTICK_BOTH_COURSES = [SPACE, DOWN, SPACE, ENTER]
EXCLUDE_FIRST_COURSE = [SPACE, ENTER]
NO_COURSE_SETTINGS = [ENTER]
OPEN_FIRST_COURSE_SETTINGS = [DOWN, ENTER]
KEEP_NAME = [ENTER]
KEEP_DIRECTORIES_AND_ATTEMPTS = [ENTER, ENTER]
ENTER_ANOTHER_NAME = [DOWN, ENTER]
GO_BACK_TO_THE_NAME_IN_MOODLE = [DOWN, DOWN, ENTER]
KEEP_ALL_BUT_THE_NAME = [ENTER, ENTER, ENTER]


@pytest.mark.parametrize('answer', [True, False])
def test_downloads_that_log_a_view_are_asked_one_by_one(configured, workdir, monkeypatch, capsys, answer):
    questions = {}

    def prompt(question, default_is_yes):
        questions[question] = default_is_yes
        return answer and 'Kaltura' in question

    monkeypatch.setattr(Cutie, 'prompt_yes_or_no', prompt)

    ConfigWizard(*configured)._select_mods_that_log_a_view()

    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert set(questions.values()) == {False}
    assert saved['download_kalvidres_and_log_view'] is answer
    assert saved['download_lti_and_log_view'] is False
    assert saved['download_helixmedia_and_log_view'] is False
    assert VIEW_LOGGING_WARNING in capsys.readouterr().out


@pytest.mark.parametrize('kind', ['submissions', 'lessons'])
def test_question_about_submissions_and_lessons_says_that_a_view_is_logged(configured, monkeypatch, capsys, kind):
    answers = []
    monkeypatch.setattr(Cutie, 'prompt_yes_or_no', lambda _question, default_is_yes: answers.append(default_is_yes))

    getattr(ConfigWizard(*configured), f'_select_should_download_{kind}')()

    assert answers == [False]
    assert VIEW_LOGGING_WARNING in capsys.readouterr().out


@pytest.mark.parametrize('wants_lessons', [True, False])
def test_unreached_lesson_pages_are_only_asked_for_with_lessons(
    configured, workdir, monkeypatch, capsys, wants_lessons
):
    questions = []

    def prompt(question, default_is_yes):
        questions.append((question, default_is_yes))
        return wants_lessons

    monkeypatch.setattr(Cutie, 'prompt_yes_or_no', prompt)

    ConfigWizard(*configured)._select_should_download_lessons()

    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert [default for _, default in questions] == [False] * (2 if wants_lessons else 1)
    assert saved.get('download_all_lesson_pages', False) is wants_lessons
    assert ('stopped at page 4' in capsys.readouterr().out) is wants_lessons


def test_website_packages_are_suggested_and_can_be_refused(configured, workdir, monkeypatch):
    defaults = []

    def refuse(_question, default_is_yes):
        defaults.append(default_is_yes)
        return False

    monkeypatch.setattr(Cutie, 'prompt_yes_or_no', refuse)
    wizard = ConfigWizard(*configured)

    wizard._select_should_download_ims_packages()
    wizard._select_should_download_ims_packages()

    assert defaults == [True, False]
    assert json.loads((workdir / 'config.json').read_text(encoding='utf-8'))['download_ims_packages'] is False


@pytest.mark.parametrize('wants_quizzes', [True, False])
def test_open_quiz_attempts_are_only_asked_for_with_quizzes(configured, workdir, monkeypatch, capsys, wants_quizzes):
    defaults = []

    def prompt(_question, default_is_yes):
        defaults.append(default_is_yes)
        return wants_quizzes

    monkeypatch.setattr(Cutie, 'prompt_yes_or_no', prompt)

    ConfigWizard(*configured)._select_should_download_quizzes()

    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert defaults == [False] * (2 if wants_quizzes else 1)
    assert saved.get('download_open_quiz_attempts', False) is wants_quizzes
    assert (OPEN_ATTEMPTS_WARNING in capsys.readouterr().out) is wants_quizzes


def run_wizard(config, opts, monkeypatch, keys, new_course_name=''):
    "Press the keys, then accept every further default with Enter."
    remaining_keys = iter(keys)
    monkeypatch.setattr(readchar, 'readkey', lambda: next(remaining_keys, readchar.key.ENTER))
    monkeypatch.setattr('builtins.input', lambda _prompt: new_course_name)

    ConfigWizard(config, opts).interactively_acquire_config()


@pytest.fixture
def two_courses(fake_moodle):
    fake_moodle.add_course(101, 'Linear Algebra', [])
    fake_moodle.add_course(102, 'Analysis', [])


def text_after_course_settings(output):
    start = output.rindex('do you want to change the settings?')
    return output[start : output.index('Submissions are files', start)]


def assert_rest_is_announced_for_all_courses(output):
    announcement = text_after_course_settings(output)
    assert 'No further changes to single courses. Their saved settings are kept.' in announcement
    assert 'All following questions apply to all courses that are downloaded.' in announcement


def test_none_skips_the_course_settings_and_says_that_the_rest_is_for_all_courses(
    configured, two_courses, workdir, monkeypatch, capsys
):
    run_wizard(*configured, monkeypatch, KEEP_BLACKLIST + EXCLUDE_FIRST_COURSE + NO_COURSE_SETTINGS)

    output = capsys.readouterr().out
    assert_rest_is_announced_for_all_courses(output)
    assert 'Would you like to download descriptions of your courses?' in output
    assert 'Would you like to download linked files of your courses?' in output

    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert saved['dont_download_course_ids'] == [101]
    assert 'options_of_courses' not in saved


def test_none_after_changing_a_course_keeps_the_change_and_says_the_same(
    configured, two_courses, workdir, monkeypatch, capsys
):
    keys = (
        KEEP_BLACKLIST
        + EXCLUDE_FIRST_COURSE
        + OPEN_FIRST_COURSE_SETTINGS
        + ENTER_ANOTHER_NAME
        + KEEP_ALL_BUT_THE_NAME
        + NO_COURSE_SETTINGS
    )

    run_wizard(*configured, monkeypatch, keys, new_course_name='Calculus')

    assert_rest_is_announced_for_all_courses(capsys.readouterr().out)

    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert list(saved['options_of_courses']) == ['102']
    assert saved['options_of_courses']['102']['overwrite_name_with'] == 'Calculus'


def test_blacklist_without_a_course_downloads_all_courses_and_says_so(
    configured, two_courses, workdir, monkeypatch, capsys
):
    run_wizard(*configured, monkeypatch, KEEP_BLACKLIST)

    output = capsys.readouterr().out
    assert 'If you select no course, all of these courses are downloaded.' in output
    assert 'does not list at the moment' not in output
    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert saved['course_filter_mode'] == 'blacklist'
    assert saved['dont_download_course_ids'] == []


def test_whitelist_without_a_course_downloads_none_of_them_and_says_so(
    configured, two_courses, workdir, monkeypatch, capsys
):
    run_wizard(*configured, monkeypatch, SWITCH_TO_WHITELIST + UNTICK_BOTH_COURSES + NO_COURSE_SETTINGS)

    output = capsys.readouterr().out
    assert 'If you select no course, none of these courses is downloaded.' in output
    assert_rest_is_announced_for_all_courses(output)
    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert saved['course_filter_mode'] == 'whitelist'
    assert saved['download_course_ids'] == []


@pytest.mark.parametrize(
    ('mode', 'key', 'saved_ids', 'hint'),
    [
        (
            'whitelist',
            'download_course_ids',
            [999, 101],
            '1 course that Moodle does not list at the moment stays chosen.',
        ),
        (
            'blacklist',
            'dont_download_course_ids',
            [998, 999, 102],
            '2 courses that Moodle does not list at the moment stay left out.',
        ),
    ],
)
def test_enter_keeps_the_choice_for_a_course_that_moodle_does_not_list_and_says_so(
    configured, two_courses, workdir, monkeypatch, capsys, mode, key, saved_ids, hint
):
    config, opts = configured
    config.set_property('course_filter_mode', mode)
    config.set_property(key, saved_ids)

    run_wizard(config, opts, monkeypatch, [])

    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert saved[key] == saved_ids
    assert saved['course_filter_mode'] == mode
    assert hint in capsys.readouterr().out


def test_a_change_of_the_mode_tells_that_courses_that_moodle_does_not_list_are_forgotten(
    configured, two_courses, monkeypatch, capsys
):
    config, opts = configured
    config.set_property('dont_download_course_ids', [998, 999])

    run_wizard(config, opts, monkeypatch, SWITCH_TO_WHITELIST)

    output = capsys.readouterr().out
    assert 'courses that Moodle does not list at the moment. They will be forgotten: 2' in output
    assert 'does not list at the moment stay' not in output


def test_sections_that_moodle_does_not_list_stay_excluded_after_a_new_choice(
    configured, fake_moodle, workdir, monkeypatch
):
    config, opts = configured
    options = {'original_name': 'Analysis', 'excluded_sections': [99], 'option_of_a_newer_version': 'keep me'}
    config.set_property('options_of_courses', {'102': options})
    fake_moodle.add_course(102, 'Analysis', [section(21, 'Week 1', []), section(22, 'Week 2', [])])
    change_sections, untick_the_first_section = [ENTER], [SPACE, ENTER]
    keys = (
        KEEP_BLACKLIST
        + [ENTER]
        + OPEN_FIRST_COURSE_SETTINGS
        + KEEP_NAME
        + KEEP_DIRECTORIES_AND_ATTEMPTS
        + change_sections
        + untick_the_first_section
        + NO_COURSE_SETTINGS
    )

    run_wizard(config, opts, monkeypatch, keys)

    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert saved['options_of_courses']['102'] == {**options, 'excluded_sections': [99, 21]}


@pytest.fixture
def change_first_course(configured, two_courses, workdir, monkeypatch):
    "Opens the settings of Linear Algebra, presses the keys and gives what is saved for it. None: nothing is saved."

    def change(saved_options: dict | None, keys: list[str], typed_name: str = '') -> dict | None:
        config, opts = configured
        if saved_options is not None:
            config.set_property('options_of_courses', {'101': saved_options})
        keys = KEEP_BLACKLIST + [ENTER] + OPEN_FIRST_COURSE_SETTINGS + keys + NO_COURSE_SETTINGS
        run_wizard(config, opts, monkeypatch, keys, new_course_name=typed_name)
        saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
        return saved.get('options_of_courses', {}).get('101')

    return change


OWN_NAME = {'overwrite_name_with': 'Algebra', 'excluded_sections': [5]}


@pytest.mark.parametrize(
    ('keys', 'typed_name', 'name'),
    [
        (KEEP_NAME, 'never asked', 'Algebra'),
        (ENTER_ANOTHER_NAME, '', 'Algebra'),
        (ENTER_ANOTHER_NAME, '  ', 'Algebra'),
        (ENTER_ANOTHER_NAME, ' ... ', 'Algebra'),
        (ENTER_ANOTHER_NAME, ' LA one ', 'LA one'),
        (ENTER_ANOTHER_NAME, 'Linear Algebra', None),
        (GO_BACK_TO_THE_NAME_IN_MOODLE, 'never asked', None),
    ],
)
def test_own_name_of_a_course_changes_only_on_request(change_first_course, capsys, keys, typed_name, name):
    keep_sections = [DOWN, ENTER]

    saved = change_first_course(OWN_NAME, keys + KEEP_DIRECTORIES_AND_ATTEMPTS + keep_sections, typed_name)

    assert saved == {**OWN_NAME, 'overwrite_name_with': name}
    output = capsys.readouterr().out
    assert 'Name now: Algebra' in output
    assert 'Name in Moodle: Linear Algebra' in output


@pytest.mark.parametrize(
    ('keys', 'typed_name'),
    [(KEEP_NAME, 'never asked'), (ENTER_ANOTHER_NAME, ''), (ENTER_ANOTHER_NAME, 'Linear Algebra')],
)
def test_course_without_an_own_name_stays_without_one(change_first_course, capsys, keys, typed_name):
    saved = change_first_course(None, keys + KEEP_ALL_BUT_THE_NAME, typed_name)

    assert saved is None
    assert 'Go back to the name in Moodle' not in capsys.readouterr().out


def test_an_own_name_like_the_one_in_moodle_can_be_removed(change_first_course):
    pinned = {**OWN_NAME, 'overwrite_name_with': 'Linear Algebra'}
    keep_sections = [DOWN, ENTER]

    saved = change_first_course(pinned, GO_BACK_TO_THE_NAME_IN_MOODLE + KEEP_DIRECTORIES_AND_ATTEMPTS + keep_sections)

    assert saved == {**OWN_NAME, 'overwrite_name_with': None}


@pytest.mark.parametrize('typed_name', ['', 'A &amp; B'])
def test_no_name_and_the_shown_name_are_no_own_names(typed_name):
    assert own_name_from(typed_name, 'A &amp; B') is None


@pytest.mark.parametrize('typed_name', ['.', ' ... '])
def test_a_name_that_no_folder_can_have_is_refused(typed_name):
    with pytest.raises(ValueError, match='folder'):
        own_name_from(typed_name, 'Analysis')


def test_the_name_in_moodle_can_be_typed_with_its_own_characters(change_first_course, fake_moodle):
    name = 'Algebra I / Exercises: "WS 26"'
    fake_moodle.ws['core_enrol_get_users_courses'][0]['fullname'] = name
    keep_sections = [DOWN, ENTER]

    saved = change_first_course(OWN_NAME, ENTER_ANOTHER_NAME + KEEP_DIRECTORIES_AND_ATTEMPTS + keep_sections, name)

    assert saved == {**OWN_NAME, 'overwrite_name_with': None}


BROKEN = {'exception': 'x', 'errorcode': 'broken', 'message': 'It broke'}


@pytest.mark.parametrize('answer', [BROKEN, None, 'text', [None, {'name': 'Without an id'}]])
def test_sections_that_can_not_be_loaded_cost_only_their_choice(change_first_course, fake_moodle, capsys, answer):
    fake_moodle.ws['core_course_get_contents'] = answer
    no_directories, keep_open_attempts, change_sections = [DOWN, ENTER], [ENTER], [ENTER]

    keys = ENTER_ANOTHER_NAME + no_directories + keep_open_attempts + change_sections
    saved = change_first_course(OWN_NAME, keys, 'LA one')

    assert saved == {'overwrite_name_with': 'LA one', 'excluded_sections': [5], 'create_directory_structure': False}
    output = capsys.readouterr().out
    assert ('It broke' in output) is (answer is BROKEN)
    assert_rest_is_announced_for_all_courses(output)


def test_a_section_without_an_id_is_not_offered(change_first_course, fake_moodle, capsys):
    fake_moodle.ws['core_course_get_contents'] = [{'name': 'Without an id'}, {'id': 11, 'name': 'Week 1'}]
    change_sections, untick_the_first_section = [ENTER], [SPACE, ENTER]

    keys = KEEP_NAME + KEEP_DIRECTORIES_AND_ATTEMPTS + change_sections + untick_the_first_section
    saved = change_first_course(OWN_NAME, keys)

    assert saved['excluded_sections'] == [5, 11]
    assert 'Without an id' not in capsys.readouterr().out


def test_all_visible_courses_are_added_except_those_of_the_user(
    configured, two_courses, fake_moodle, workdir, monkeypatch
):
    courses = [{'id': number, 'fullname': f'Course {number}', 'visible': 1} for number in (101, 102, 103)]
    fake_moodle.ws['core_course_get_courses_by_field'] = {'courses': courses}
    monkeypatch.setattr(Cutie, 'prompt_yes_or_no', lambda *_, **__: True)
    configured[0].add_public_course(103)
    configured[0].remove_public_course(103)

    ConfigWizard(*configured).interactively_add_all_visible_courses()

    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert saved['download_public_course_ids'] == [103]
    assert saved['options_of_courses'] == {'103': default_options_of_course('Course 103')}


def test_adding_all_visible_courses_keeps_what_the_window_saves_meanwhile(
    configured, two_courses, fake_moodle, workdir, monkeypatch
):
    config, opts = configured
    courses = [{'id': number, 'fullname': f'Course {number}', 'visible': 1} for number in (101, 103)]
    fake_moodle.ws['core_course_get_courses_by_field'] = {'courses': courses}
    window = ConfigHelper(opts)
    window.load()

    def save_in_the_window(*_, **__) -> bool:
        window.add_public_course(7, 'Seven')
        window.update_options_of_course(101, {'overwrite_name_with': 'Mine'})
        return True

    monkeypatch.setattr(Cutie, 'prompt_yes_or_no', save_in_the_window)

    ConfigWizard(config, opts).interactively_add_all_visible_courses()

    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert saved['download_public_course_ids'] == [7, 103]
    assert saved['options_of_courses']['101'] == {'overwrite_name_with': 'Mine'}


def test_a_new_configuration_begins_without_the_old_settings(workdir, monkeypatch):
    path = workdir / 'config.json'
    path.write_text('{"token": "old", "download_forums": true}', encoding='utf-8')
    monkeypatch.setattr(Cutie, 'prompt_yes_or_no', lambda question, **_: 'additional' not in question)
    monkeypatch.setattr('builtins.input', lambda *_: 'https://key@sentry.example/1')
    monkeypatch.setattr(cli.NotificationsWizard, 'interactively_configure_all_services', lambda _wizard: None)
    monkeypatch.setattr(cli.MoodleWizard, 'interactively_acquire_token', lambda _wizard: None)
    opts = make_opts(workdir, '--init')

    cli.init_config(ConfigHelper(opts), opts)

    assert json.loads(path.read_text(encoding='utf-8')) == {'sentry_dsn': 'https://key@sentry.example/1'}


@pytest.mark.parametrize('options', [{}, {'ffmpeg_location': '/opt/ffmpeg'}])
def test_ffmpeg_is_named_only_if_there_is_none(configured, tmp_path, monkeypatch, capsys, options):
    monkeypatch.setenv('PATH', str(tmp_path))
    monkeypatch.setattr(Cutie, 'prompt_yes_or_no', lambda *_, **__: False)
    config, opts = configured
    config.set_property('yt_dlp_options', options)

    ConfigWizard(config, opts)._select_should_download_linked_files()

    assert ('install ffmpeg' in capsys.readouterr().out) == (not options)


@pytest.mark.parametrize(
    ('saved', 'keys', 'expected'),
    [
        ({}, [DOWN, ENTER], True),
        ({}, [DOWN, DOWN, ENTER], False),
        ({'download_open_quiz_attempts': False}, [ENTER], False),
        ({'download_open_quiz_attempts': True}, [UP, ENTER], None),
    ],
)
def test_open_quiz_attempts_of_one_course(change_first_course, capsys, saved, keys, expected):
    keep_directories, keep_sections = [ENTER], [DOWN, ENTER]

    options = change_first_course({**OWN_NAME, **saved}, KEEP_NAME + keep_directories + keys + keep_sections)

    assert options == {**OWN_NAME, **({} if expected is None else {'download_open_quiz_attempts': expected})}
    output = capsys.readouterr().out
    assert OPEN_ATTEMPTS_WARNING in output
    assert 'As for all courses (now: no)' in output


@pytest.mark.parametrize('has_quizzes', [True, False])
def test_the_choice_for_one_course_says_that_it_needs_quizzes(configured, capsys, monkeypatch, has_quizzes):
    config, opts = configured
    config.set_property('download_quizzes', has_quizzes)
    monkeypatch.setattr(readchar, 'readkey', lambda: readchar.key.ENTER)

    ConfigWizard(config, opts)._ask_for_open_attempts_of(None)

    assert ('downloads no quizzes at the moment' in capsys.readouterr().out) is not has_quizzes


# Another program saves while a question waits for its answer


def make_course(course_id: int, fullname: str) -> Course:
    return Course(course_id, fullname, naming=NAMING_IN_LISTS)


@pytest.fixture
def window(configured):
    window = ConfigHelper(configured[1])
    window.load()
    return window


@pytest.fixture
def answer_with(monkeypatch):
    "Enter keeps the default. The actions run during the question that has this text."

    def prepare(actions: dict, other_answers: tuple[str, ...] = ()) -> None:
        def answer(question, default_is_yes, **_names_of_the_answers):
            for text, action in actions.items():
                if text in question:
                    action()
            return default_is_yes is not any(text in question for text in other_answers)

        monkeypatch.setattr(Cutie, 'prompt_yes_or_no', answer)
        monkeypatch.setattr(Cutie, 'select', lambda options, selected_index=0: selected_index)

    return prepare


def test_options_of_a_course_that_the_window_saves_during_the_questions_stay(configured, window, workdir, answer_with):
    of_the_window = {'overwrite_name_with': 'Mine', 'excluded_sections': [5]}
    change = {'directory structure': lambda: window.update_options_of_course(101, of_the_window)}
    answer_with(change, other_answers=('directory structure',))

    ConfigWizard(*configured)._change_settings_of(make_course(101, 'Linear Algebra'))

    options = saved_in(workdir / 'config.json')['options_of_courses']['101']
    assert options == {**of_the_window, 'create_directory_structure': False}


def test_ticks_of_sections_join_those_of_the_window(configured, window, workdir, fake_moodle, answer_with, monkeypatch):
    fake_moodle.add_course(101, 'Linear Algebra', [section(21, 'Week 1', []), section(22, 'Week 2', [])])
    answer_with({}, other_answers=('exclude individual sections',))

    def untick_the_first(options, ticked_indices):
        window.update_options_of_course(101, {'excluded_sections': [22, 99]})
        return [index for index in ticked_indices if index != 0]

    monkeypatch.setattr(Cutie, 'select_multiple', untick_the_first)

    ConfigWizard(*configured)._change_settings_of(make_course(101, 'Linear Algebra'))

    assert saved_in(workdir / 'config.json')['options_of_courses']['101']['excluded_sections'] == [22, 99, 21]


def test_views_that_were_withdrawn_during_the_questions_stay_withdrawn(configured, window, workdir, answer_with):
    config, _ = configured
    keys = [view_logging_option(mod) for mod in VIEW_LOGGING_MODS]
    for key in keys:
        config.set_property(key, True)

    def withdraw():
        for key in keys:
            window.set_property(key, False)

    first_question = next(iter(VIEW_LOGGING_MODS.values()))
    answer_with({first_question: withdraw})

    ConfigWizard(*configured)._select_mods_that_log_a_view()

    saved = saved_in(workdir / 'config.json')
    assert [saved[key] for key in keys] == [False] * len(keys)


def test_website_packages_that_the_window_switched_off_during_the_question_stay_off(
    configured, window, workdir, answer_with
):
    answer_with({'website packages': lambda: window.set_property('download_ims_packages', False)})

    ConfigWizard(*configured)._select_should_download_ims_packages()

    assert saved_in(workdir / 'config.json')['download_ims_packages'] is False


def test_the_choice_of_courses_keeps_what_the_window_changed(
    configured, two_courses, window, workdir, answer_with, monkeypatch
):
    answer_with({})

    def leave_out_the_second(options, ticked_indices):
        window.save_chosen_courses([101, 102], [102], 'blacklist')
        return [*ticked_indices, 1]

    monkeypatch.setattr(Cutie, 'select_multiple', leave_out_the_second)
    courses = [make_course(101, 'Linear Algebra'), make_course(102, 'Analysis')]

    ConfigWizard(*configured)._select_courses_to_download(courses)

    assert saved_in(workdir / 'config.json')['dont_download_course_ids'] == [101, 102]


@pytest.mark.parametrize('is_wanted', [False, True])
def test_a_list_of_courses_is_replaced_after_an_unknown_mode_only_if_the_user_wants_it(
    configured, workdir, answer_with, monkeypatch, capsys, is_wanted
):
    config, _ = configured
    config.set_property('course_filter_mode', 'white')
    config.set_property('download_course_ids', [101, 102])
    answer_with({}, other_answers=('choose your courses anew',) if is_wanted else ())
    monkeypatch.setattr(Cutie, 'select_multiple', lambda options, ticked_indices: ticked_indices)

    ConfigWizard(*configured)._select_courses_to_download([make_course(101, 'Linear Algebra')])

    saved = saved_in(workdir / 'config.json')
    shown = capsys.readouterr().out
    assert 'download_course_ids in config.json has 2 entries' in shown
    if is_wanted:
        assert saved['course_filter_mode'] == 'blacklist'
        assert 'download_course_ids' not in saved
    else:
        assert (saved['course_filter_mode'], saved['download_course_ids']) == ('white', [101, 102])


def test_the_answers_about_a_course_replace_what_nobody_can_read(configured, workdir, answer_with):
    wrong = {
        'overwrite_name_with': ['Mine'],
        'create_directory_structure': 'perhaps',
        'excluded_sections': 'Week 1',
    }
    configured[0].set_property('options_of_courses', {'101': wrong})
    answer_with({})

    ConfigWizard(*configured)._change_settings_of(make_course(101, 'Linear Algebra'))

    assert saved_in(workdir / 'config.json')['options_of_courses']['101'] == {
        'overwrite_name_with': None,
        'create_directory_structure': True,
        'excluded_sections': [],
    }


def test_sections_that_can_not_be_loaded_replace_nothing(configured, workdir, answer_with, monkeypatch):
    def fail(*_args):
        raise ConnectionError('no way')

    monkeypatch.setattr('moodle_dl.cli.config_wizard.fetch_sections', fail)
    configured[0].set_property('options_of_courses', {'101': {'excluded_sections': 'Week 1'}})
    answer_with({}, other_answers=('sections',))

    ConfigWizard(*configured)._change_settings_of(make_course(101, 'Linear Algebra'))

    assert saved_in(workdir / 'config.json')['options_of_courses']['101'] == {'excluded_sections': 'Week 1'}


def test_an_answer_replaces_a_wrong_value_also_if_it_is_what_counted(configured, workdir, answer_with):
    configured[0].set_property('download_books', 'perhaps')
    answer_with({})

    ConfigWizard(*configured)._ask_and_save('download_books', 'Books?', False)

    assert saved_in(workdir / 'config.json')['download_books'] is False


def test_enter_replaces_a_choice_of_courses_that_nobody_can_read(configured, workdir, answer_with, monkeypatch):
    config, _ = configured
    config.set_property('course_filter_mode', 'both')
    answer_with({})
    monkeypatch.setattr(Cutie, 'select_multiple', lambda options, ticked_indices: ticked_indices)

    ConfigWizard(*configured)._select_courses_to_download([make_course(101, 'Linear Algebra')])

    assert config.is_choice_of_courses_readable()
    assert saved_in(workdir / 'config.json')['course_filter_mode'] == 'blacklist'


def test_enter_keeps_a_choice_of_courses_that_the_window_repaired(
    configured, two_courses, window, workdir, answer_with, monkeypatch
):
    config, _ = configured
    config.set_property('course_filter_mode', 'both')
    answer_with({})

    def repair_and_press_enter(options, ticked_indices):
        window.save_chosen_courses([101, 102], [101], 'whitelist')
        return ticked_indices

    monkeypatch.setattr(Cutie, 'select_multiple', repair_and_press_enter)
    courses = [make_course(101, 'Linear Algebra'), make_course(102, 'Analysis')]

    ConfigWizard(*configured)._select_courses_to_download(courses)

    saved = saved_in(workdir / 'config.json')
    assert (saved['course_filter_mode'], saved['download_course_ids']) == ('whitelist', [101])


@pytest.mark.parametrize(
    ('key', 'ask', 'question', 'next_question'),
    [
        (
            'download_quizzes',
            ConfigWizard._select_should_download_quizzes,
            'quizzes of your courses',
            'attempts that are still open',
        ),
        (
            'download_lessons',
            ConfigWizard._select_should_download_lessons,
            'lessons of your courses',
            'pages you have not reached',
        ),
    ],
)
def test_nothing_more_is_asked_about_what_the_window_switched_off(
    configured, window, workdir, answer_with, key, ask, question, next_question
):
    config, _ = configured
    config.set_property(key, True)
    asked = []
    answer_with({question: lambda: window.set_property(key, False), next_question: lambda: asked.append(True)})

    ask(ConfigWizard(*configured))

    assert saved_in(workdir / 'config.json')[key] is False
    assert asked == []
