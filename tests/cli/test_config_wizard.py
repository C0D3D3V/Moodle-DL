"""The interactive config wizard, with answers in place of the terminal prompt."""

import json

import pytest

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
