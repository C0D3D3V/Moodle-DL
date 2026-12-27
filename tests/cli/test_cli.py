"""Run the real `moodle-dl` entry point in a subprocess, as a user or a cron job would."""

import pytest

from moodle_dl.version import __version__
from tests.conftest import run_cli, write_config
from tests.fake_moodle import resource_module, section

PDF = b'%PDF-1.4 exercise sheet\n'


def test_version():
    result = run_cli('--version')
    assert result.returncode == 0
    assert __version__ in result.stdout + result.stderr


def test_help_lists_the_main_options():
    result = run_cli('--help')
    assert result.returncode == 0
    for option in ('--init', '--config', '--path', '--without-downloading-files'):
        assert option in result.stdout


def test_unknown_option_is_a_usage_error():
    assert run_cli('--no-such-option').returncode == 2


def test_missing_config_fails_with_a_hint(tmp_path):
    result = run_cli('--path', str(tmp_path))
    assert result.returncode != 0
    assert '--init' in result.stdout + result.stderr


def test_sync_downloads_and_is_idempotent(fake_moodle, workdir):
    url = fake_moodle.add_file('77/mod_resource/content/3/sheet01.pdf', PDF)
    fake_moodle.add_course(
        202,
        'Analysis I',
        [section(21, 'Exercises', [resource_module(601, 'Sheet 01', url, 'sheet01.pdf', len(PDF), 1_700_000_100)])],
    )
    write_config(workdir, fake_moodle)

    first = run_cli('--path', str(workdir))
    assert first.returncode == 0, first.stdout + first.stderr
    assert (workdir / 'Analysis I' / 'Exercises' / 'sheet01.pdf').read_bytes() == PDF

    downloads_before = len(fake_moodle.downloads)
    second = run_cli('--path', str(workdir))
    assert second.returncode == 0, second.stdout + second.stderr
    assert 'No changes found' in second.stdout + second.stderr
    assert len(fake_moodle.downloads) == downloads_before


def test_without_downloading_files_writes_nothing_to_disk(fake_moodle, workdir):
    url = fake_moodle.add_file('77/mod_resource/content/3/sheet02.pdf', PDF)
    fake_moodle.add_course(
        202,
        'Analysis I',
        [section(21, 'Exercises', [resource_module(602, 'Sheet 02', url, 'sheet02.pdf', len(PDF), 1_700_000_200)])],
    )
    write_config(workdir, fake_moodle)

    result = run_cli('--path', str(workdir), '--without-downloading-files')

    assert result.returncode == 0, result.stdout + result.stderr
    assert not (workdir / 'Analysis I' / 'Exercises' / 'sheet02.pdf').exists()


@pytest.mark.parametrize('content', ['[]', '{"token": '])
def test_broken_config_is_reported_without_a_traceback(workdir, content):
    (workdir / 'config.json').write_text(content, encoding='utf-8')

    result = run_cli('--path', str(workdir))

    assert result.returncode != 0
    assert 'config.json' in result.stderr
    assert 'Traceback' not in result.stderr
    assert '--init' not in result.stderr


def test_saved_verbose_logs_as_much_as_the_flag(fake_moodle, workdir):
    write_config(workdir, fake_moodle, verbose=True)

    result = run_cli('--path', str(workdir))

    assert 'POST /webservice/rest/server.php' in result.stderr
