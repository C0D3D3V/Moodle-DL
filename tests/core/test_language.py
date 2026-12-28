"""The language of notifications, also in runs that do not know the language of the user."""

import json

import pytest

from moodle_dl.language import find_supported_language, language_of_environment, load_translations
from tests.conftest import load_configured

LOCALE_VARIABLES = ('LANGUAGE', 'LC_ALL', 'LC_MESSAGES', 'LANG')


@pytest.fixture
def environment(monkeypatch):
    "Works like Linux on every system."
    monkeypatch.setattr('moodle_dl.language.sys.platform', 'linux')

    def set_environment(**variables):
        for name in LOCALE_VARIABLES:
            monkeypatch.delenv(name, raising=False)
        for name, value in variables.items():
            monkeypatch.setenv(name, value)

    set_environment()
    return set_environment


@pytest.mark.parametrize(
    ('variables', 'language'),
    [
        ({}, None),
        ({'LANG': 'C.UTF-8'}, None),
        ({'LANG': 'de_AT.UTF-8'}, 'de'),
        ({'LANG': 'de_DE.UTF-8', 'LC_ALL': 'C'}, None),
        ({'LANG': 'en_US.UTF-8', 'LC_MESSAGES': 'de_DE.UTF-8'}, 'de'),
        ({'LANG': 'fr_FR.UTF-8', 'LANGUAGE': 'fr:de'}, 'de'),
        ({'LANG': 'fr_FR.UTF-8'}, None),
    ],
)
def test_language_of_the_environment(environment, variables, language):
    environment(**variables)

    assert language_of_environment() == language


@pytest.mark.parametrize(
    ('options', 'language'),
    [
        ({}, 'en'),
        ({'language': 'de'}, 'de'),
        ({'language': 'de-AT'}, 'de'),
        ({'language': 'en', 'system_language': 'de'}, 'en'),
        ({'language': 'system', 'system_language': 'de'}, 'de'),
        ({'system_language': 'de'}, 'de'),
        ({'system_language': 5}, 'en'),
        ({'language': 'tlh'}, 'en'),
        ({'language': None}, 'en'),
        ({'language': ['de']}, 'en'),
    ],
)
def test_language_of_a_run_of_cron(workdir, fake_moodle, environment, options, language):
    config, _opts = load_configured(workdir, fake_moodle, **options)

    assert config.get_language() == language


def test_an_unknown_language_is_reported(workdir, fake_moodle, caplog):
    config, _opts = load_configured(workdir, fake_moodle, language='tlh')

    assert config.get_language_choice() == 'en'
    assert config.get_language() == 'en'
    assert caplog.text.count("does not speak the language 'tlh'") == 1


def test_the_language_on_the_screen_wins_over_the_environment(workdir, fake_moodle, environment):
    "On a server or in cron, the variables can name another language than the desktop."
    environment(LANG='en_US.UTF-8')
    config, _opts = load_configured(workdir, fake_moodle)
    assert config.get_language() == 'en'

    config.remember_system_language('de')

    assert config.get_language() == 'de'
    assert json.loads((workdir / 'config.json').read_text(encoding='utf-8'))['system_language'] == 'de'


def test_a_config_that_can_not_be_written_does_not_stop_the_program(configured, monkeypatch, caplog):
    config, _opts = configured

    def fail(*_args):
        raise PermissionError('read only')

    monkeypatch.setattr(config, 'set_property', fail)
    config.remember_system_language('de')

    assert 'could not be saved' in caplog.text


def test_a_language_without_a_catalog_gives_english_texts():
    assert load_translations('tlh').gettext('Moodle cannot be reached') == 'Moodle cannot be reached'
    assert load_translations('de').gettext('Moodle cannot be reached') == 'Moodle ist nicht erreichbar'
    assert find_supported_language(['fr-FR', 'de-CH', 'en']) == 'de'
