"""The interactive config wizard, with answers in place of the terminal prompt."""

import json

import pytest
import readchar

from moodle_dl.cli.config_wizard import ConfigWizard
from moodle_dl.cli.prompts import Cutie
from moodle_dl.types import VIEW_LOGGING_WARNING
from tests.fake_moodle import section

ENTER, SPACE, UP, DOWN = readchar.key.ENTER, readchar.key.SPACE, readchar.key.UP, readchar.key.DOWN
KEEP_BLACKLIST = [ENTER]
SWITCH_TO_WHITELIST = [UP, ENTER]
UNTICK_BOTH_COURSES = [SPACE, DOWN, SPACE, ENTER]
EXCLUDE_FIRST_COURSE = [SPACE, ENTER]
NO_COURSE_SETTINGS = [ENTER]
OPEN_FIRST_COURSE_SETTINGS = [DOWN, ENTER]
KEEP_DIRECTORIES_AND_SECTIONS = [ENTER, ENTER]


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
        + KEEP_DIRECTORIES_AND_SECTIONS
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

    assert 'If you select no course, all courses are downloaded.' in capsys.readouterr().out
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
    ('mode', 'key', 'saved_ids'),
    [('whitelist', 'download_course_ids', [999, 101]), ('blacklist', 'dont_download_course_ids', [999, 102])],
)
def test_enter_keeps_the_choice_for_a_course_that_moodle_does_not_list(
    configured, two_courses, workdir, monkeypatch, mode, key, saved_ids
):
    config, opts = configured
    config.set_property('course_filter_mode', mode)
    config.set_property(key, saved_ids)

    run_wizard(config, opts, monkeypatch, [])

    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert saved[key] == saved_ids
    assert saved['course_filter_mode'] == mode


def test_sections_that_moodle_does_not_list_stay_excluded_after_a_new_choice(
    configured, fake_moodle, workdir, monkeypatch
):
    config, opts = configured
    options = {'original_name': 'Analysis', 'excluded_sections': [99], 'option_of_a_newer_version': 'keep me'}
    config.set_property('options_of_courses', {'102': options})
    fake_moodle.add_course(102, 'Analysis', [section(21, 'Week 1', []), section(22, 'Week 2', [])])
    keep_directories, change_sections, untick_the_first_section = [ENTER], [ENTER], [SPACE, ENTER]
    keys = (
        KEEP_BLACKLIST
        + [ENTER]
        + OPEN_FIRST_COURSE_SETTINGS
        + keep_directories
        + change_sections
        + untick_the_first_section
        + NO_COURSE_SETTINGS
    )

    run_wizard(config, opts, monkeypatch, keys)

    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert saved['options_of_courses']['102'] == {**options, 'excluded_sections': [99, 21]}


def test_all_visible_courses_are_added_except_those_of_the_user(
    configured, two_courses, fake_moodle, workdir, monkeypatch
):
    courses = [{'id': number, 'fullname': f'Course {number}', 'visible': 1} for number in (101, 102, 103)]
    fake_moodle.ws['core_course_get_courses_by_field'] = {'courses': courses}
    monkeypatch.setattr(Cutie, 'prompt_yes_or_no', lambda *_, **__: True)

    ConfigWizard(*configured).interactively_add_all_visible_courses()

    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert saved['download_public_course_ids'] == [103]


@pytest.mark.parametrize('options', [{}, {'ffmpeg_location': '/opt/ffmpeg'}])
def test_ffmpeg_is_named_only_if_there_is_none(configured, tmp_path, monkeypatch, capsys, options):
    monkeypatch.setenv('PATH', str(tmp_path))
    monkeypatch.setattr(Cutie, 'prompt_yes_or_no', lambda *_, **__: False)
    config, opts = configured
    config.set_property('yt_dlp_options', options)

    ConfigWizard(config, opts)._select_should_download_linked_files()

    assert ('install ffmpeg' in capsys.readouterr().out) == (not options)
