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
