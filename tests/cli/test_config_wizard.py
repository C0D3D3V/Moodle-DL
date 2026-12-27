"""The interactive config wizard, with answers in place of the terminal prompt."""

import json

import pytest
import readchar

from moodle_dl.cli.config_wizard import ConfigWizard
from moodle_dl.types import VIEW_LOGGING_WARNING
from moodle_dl.utils import Cutie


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


ENTER, SPACE, DOWN = readchar.key.ENTER, readchar.key.SPACE, readchar.key.DOWN
KEEP_BLACKLIST = [ENTER]
EXCLUDE_FIRST_COURSE = [SPACE, ENTER]
NO_COURSE_SETTINGS = [ENTER]
OPEN_FIRST_COURSE_SETTINGS = [DOWN, ENTER]
KEEP_DIRECTORIES_AND_SECTIONS = [ENTER, ENTER]


@pytest.fixture
def two_courses(fake_moodle):
    fake_moodle.add_course(101, 'Linear Algebra', [])
    fake_moodle.add_course(102, 'Analysis', [])


def text_between(output, start, end):
    return output.split(start)[-1].split(end)[0]


def test_none_skips_the_course_settings_and_says_that_the_rest_is_for_all_courses(
    configured, two_courses, workdir, monkeypatch, capsys
):
    run_wizard(*configured, monkeypatch, KEEP_BLACKLIST + EXCLUDE_FIRST_COURSE + NO_COURSE_SETTINGS)

    output = capsys.readouterr().out
    transition = text_between(output, 'do you want to change the settings?', 'Submissions are files')
    assert 'Settings for single courses skipped.' in transition
    assert 'All following questions apply to all courses that are downloaded.' in transition
    assert 'courses you have selected?' not in output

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

    output = capsys.readouterr().out
    transition = text_between(output, 'do you want to change the settings?', 'Submissions are files')
    assert 'Settings for single courses finished.' in transition
    assert 'All following questions apply to all courses that are downloaded.' in transition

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
