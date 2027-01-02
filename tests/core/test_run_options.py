import json
import logging
import runpy

import pytest

from moodle_dl import config_schema, run_options
from moodle_dl.config import ConfigHelper
from moodle_dl.config_kinds import Option, WholeNumber
from moodle_dl.run_options import RUN_OPTION_DEFAULTS, use_saved_run_options
from tests.conftest import make_opts


@pytest.fixture
def resolve(workdir):
    def resolve_options(saved: dict, *flags: str):
        (workdir / 'config.json').write_text(json.dumps(saved), encoding='utf-8')
        opts = make_opts(workdir, *flags)
        config = ConfigHelper(opts)
        config.load()
        use_saved_run_options(opts, config)
        return opts

    return resolve_options


def test_defaults_apply_without_flags_and_saved_values(resolve):
    opts = resolve({})

    assert {name: getattr(opts, name) for name in RUN_OPTION_DEFAULTS} == RUN_OPTION_DEFAULTS


def test_a_flag_wins_even_if_it_equals_the_default(resolve):
    opts = resolve({'max_parallel_downloads': 9, 'max_parallel_api_calls': 3}, '--max-parallel-downloads', '5')

    assert opts.max_parallel_downloads == 5
    assert opts.max_parallel_api_calls == 3


def test_yt_dlp_limit_follows_the_resolved_download_limit(resolve):
    assert resolve({'max_parallel_downloads': 10}, '--max-parallel-yt-dlp', '8').max_parallel_yt_dlp == 8
    assert resolve({'max_parallel_downloads': 2, 'max_parallel_yt_dlp': 8}).max_parallel_yt_dlp == 2
    assert resolve({'max_parallel_downloads': 50, 'max_parallel_yt_dlp': 40}).max_parallel_yt_dlp == 32


@pytest.mark.parametrize('name', ['verbose', 'skip_cert_verify', 'allow_insecure_ssl', 'use_all_ciphers'])
def test_a_saved_switch_applies_and_its_no_flag_turns_it_off(resolve, name):
    assert getattr(resolve({name: True}), name) is True
    assert getattr(resolve({name: True}, '--no-' + name.replace('_', '-')), name) is False


def test_quiet_beats_saved_verbose(resolve):
    assert resolve({'verbose': True}, '--quiet').verbose is False


@pytest.mark.parametrize(
    ('name', 'value'),
    [
        ('max_parallel_downloads', 'many'),
        ('max_parallel_downloads', 0),
        ('max_parallel_downloads', True),
        ('verbose', 'very'),
        ('skip_cert_verify', 1),
    ],
)
def test_invalid_saved_value_is_reported_and_the_default_used(resolve, caplog, name, value):
    with caplog.at_level(logging.ERROR):
        opts = resolve({name: value})

    assert getattr(opts, name) == RUN_OPTION_DEFAULTS[name]
    assert name in caplog.text


@pytest.mark.parametrize(('name', 'value', 'meaning'), [('max_parallel_downloads', '8', 8), ('verbose', 'yes', True)])
def test_a_saved_value_whose_meaning_is_clear_counts(resolve, caplog, name, value, meaning):
    opts = resolve({name: value})

    assert getattr(opts, name) == meaning
    assert name in caplog.text


def test_saved_skip_cert_verify_is_announced(resolve, caplog):
    resolve({'skip_cert_verify': True})

    assert 'TLS certificates are not verified' in caplog.text


def test_saved_values_above_the_limit_are_capped(resolve, caplog):
    assert resolve({'max_parallel_api_calls': 100_000}).max_parallel_api_calls == 50
    assert 'max_parallel_api_calls' in caplog.text


@pytest.mark.parametrize('value', ['0', '-3', 'many'])
def test_a_flag_that_is_no_positive_number_is_a_usage_error(workdir, value):
    with pytest.raises(SystemExit) as error:
        make_opts(workdir, f'--max-parallel-downloads={value}')

    assert error.value.code == 2


def test_a_number_without_a_limit_can_be_a_run_option(workdir, monkeypatch):
    size = Option('max_file_size', WholeNumber(), 'In bytes.', 0, has_flag=True)
    monkeypatch.setattr(config_schema, 'RUN_OPTIONS', (size,))
    (workdir / 'config.json').write_text('{"max_file_size": 5}', encoding='utf-8')
    config = ConfigHelper(make_opts(workdir))
    config.load()

    # The module takes the limits from the schema when it is loaded.
    assert runpy.run_path(run_options.__file__)['get_saved_run_options'](config) == {'max_file_size': 5}
