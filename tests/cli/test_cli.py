"""Run the real `moodle-dl` entry point in a subprocess, as a user or a cron job would."""

import sys
from unittest.mock import MagicMock

import pytest

from moodle_dl.cli import init_config
from moodle_dl.config import ConfigHelper
from moodle_dl.version import __version__
from tests.conftest import make_opts, run_cli, write_config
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


def wizard_output(workdir, monkeypatch, capsys) -> str:
    "Without questions, as if a config existed already and the user wanted nothing else."
    for name in ('NotificationsWizard', 'MoodleWizard', 'ConfigWizard'):
        monkeypatch.setattr(f'moodle_dl.cli.{name}', MagicMock())
    monkeypatch.setattr('moodle_dl.cli.Cutie.prompt_yes_or_no', lambda *_: False)
    opts = make_opts(workdir)
    init_config(ConfigHelper(opts), opts)
    return capsys.readouterr().out


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows has no cron')
def test_line_for_cron_starts_the_command_line_of_an_appimage(workdir, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, '_MEIPASS', str(tmp_path / 'mount' / 'usr'), raising=False)
    monkeypatch.setenv('APPDIR', str(tmp_path / 'mount'))
    monkeypatch.setenv('APPIMAGE', '/home/student/Moodle-DL.AppImage')

    assert f'&& "/home/student/Moodle-DL.AppImage" --path "{workdir}" >' in wizard_output(workdir, monkeypatch, capsys)


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows has no cron')
def test_line_for_cron_stays_the_same_outside_of_a_package(workdir, monkeypatch, capsys):
    monkeypatch.setattr(sys, 'argv', ['/usr/bin/moodle-dl', '--init'])

    assert f'cd "{workdir}" && "/usr/bin/moodle-dl" >/dev/null' in wizard_output(workdir, monkeypatch, capsys)


def test_help_of_a_package_does_not_say_to_install_something():
    package = "import sys; sys.frozen, sys._MEIPASS = True, '/opt/moodle-dl'"

    assert 'pip install' in run_cli('--help').stdout
    assert 'pip install' not in run_cli('--help', prepare=package).stdout


@pytest.mark.parametrize(
    'options, name',
    [({'ffmpeg_location': value}, 'ffmpeg_location') for value in (5, True, ['/usr/bin/ffmpeg'], {'a': 1})]
    + [(['noplaylist'], 'yt_dlp_options')],
)
def test_wrong_type_in_the_options_of_yt_dlp_is_named_and_the_run_goes_on(fake_moodle, workdir, options, name):
    write_config(workdir, fake_moodle, yt_dlp_options=options)

    result = run_cli('--path', str(workdir))

    assert result.returncode == 0, result.stderr
    assert result.stderr.count(f'{name} in ') == 1
    assert 'no video can be downloaded' in result.stderr
