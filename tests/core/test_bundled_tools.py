"""Where the programs for yt-dlp come from, and what yt-dlp really does with the places."""

import contextvars
import os
import sys
from pathlib import Path

import pytest
from pytest_httpserver import HTTPServer
from yt_dlp.downloader.external import FFmpegFD
from yt_dlp.postprocessor import FFmpegPostProcessor

from moodle_dl import bundled_tools
from moodle_dl.bundled_tools import find_ffmpeg, warn_about_ffmpeg_in_current_folder, with_paths_of_tools
from moodle_dl.downloader.guarded_clients import GuardedYoutubeDL
from tests.conftest import load_configured, sync
from tests.fake_moodle import resource_module, section

needs_shell = pytest.mark.skipif(sys.platform == 'win32', reason='The stand-ins for the programs are shell scripts')


def make_program(folder: Path, name: str, output: str = '') -> str:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (f'{name}.exe' if sys.platform == 'win32' else name)
    path.write_text(f'#!/bin/sh\necho "{output or name + " version 9.0"}"\n', encoding='utf-8')
    path.chmod(0o755)
    return str(path)


@pytest.fixture(autouse=True)
def empty_system(tmp_path, monkeypatch):
    "No tool of this computer is found, and the current folder is the one with the downloads."
    downloads = tmp_path / 'downloads'
    downloads.mkdir()
    monkeypatch.chdir(downloads)
    monkeypatch.setenv('PATH', str(tmp_path / 'system'))
    monkeypatch.setattr(bundled_tools.sysconfig, 'get_path', lambda name: str(tmp_path / 'scripts'))


@pytest.fixture
def package(tmp_path, monkeypatch):
    "As if the program ran from a package."
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, '_MEIPASS', str(tmp_path / 'package'), raising=False)
    (tmp_path / 'package').mkdir()
    return tmp_path / 'package'


def yt_dlp_with(options: dict) -> GuardedYoutubeDL:
    return GuardedYoutubeDL({'quiet': True, **with_paths_of_tools(options)}, guard=None)


def test_ffmpeg_of_the_system_wins_over_the_included_one(tmp_path, package):
    included = make_program(package / 'tools', 'ffmpeg')
    make_program(package / 'tools', 'ffprobe')
    before = find_ffmpeg({})
    of_system = make_program(tmp_path / 'system', 'ffmpeg')

    assert before.location == included
    assert find_ffmpeg({}).location == of_system


@pytest.mark.parametrize('options', [{'ffmpeg_location': '/my programs/ffmpeg'}, {'ffmpeg_location': 'tools'}])
def test_configured_ffmpeg_wins_and_stays_as_it_is(tmp_path, options):
    make_program(tmp_path / 'system', 'ffmpeg')

    choice = find_ffmpeg(options)

    assert choice.program == choice.location == options['ffmpeg_location']
    assert with_paths_of_tools(options)['ffmpeg_location'] == options['ffmpeg_location']


@needs_shell
@pytest.mark.parametrize('other_entries', [[], ['.'], ['']])
def test_first_ffmpeg_in_path_is_used_also_if_a_later_folder_has_both(tmp_path, monkeypatch, other_entries):
    own = make_program(tmp_path / 'own', 'ffmpeg', 'ffmpeg version 9.1')
    make_program(tmp_path / 'system', 'ffmpeg', 'ffmpeg version 1.1')
    make_program(tmp_path / 'system', 'ffprobe')
    make_program(Path.cwd(), 'ffmpeg', 'ffmpeg version 6.6')
    folders = [str(tmp_path / 'own'), str(tmp_path / 'system')]
    monkeypatch.setenv('PATH', os.pathsep.join([*other_entries, *folders]))
    monkeypatch.setattr(FFmpegPostProcessor, '_version_cache', {None: None})

    postprocessor = FFmpegPostProcessor(yt_dlp_with({}))

    assert find_ffmpeg({}).program == own
    assert postprocessor.get_versions(postprocessor._downloader)['ffmpeg'] == '9.1'
    # With an entry for the current folder, yt-dlp can not search PATH itself.
    assert postprocessor.probe_available == (not other_entries)


def test_configured_file_beside_the_downloads_gets_its_full_path():
    ffmpeg = make_program(Path.cwd(), 'ffmpeg')

    assert find_ffmpeg({'ffmpeg_location': os.path.basename(ffmpeg)}).location == ffmpeg


def test_nothing_is_taken_from_the_current_folder(tmp_path, monkeypatch):
    for name in ('ffmpeg', 'ffprobe', 'deno'):
        make_program(Path.cwd(), name)
    monkeypatch.setenv('PATH', os.pathsep.join(['', '.', str(tmp_path / 'system')]))

    options = with_paths_of_tools({'js_runtimes': {'deno': {}}})

    assert find_ffmpeg({}).program is None
    assert not (Path(options['ffmpeg_location']) / 'ffmpeg').exists()
    assert not Path(options['js_runtimes']['deno']['path']).exists()


@pytest.mark.parametrize('other_entry, is_left_to_yt_dlp', [('', True), ('.', False)])
def test_windows_searches_path_itself_only_without_a_relative_entry(
    tmp_path, monkeypatch, other_entry, is_left_to_yt_dlp
):
    monkeypatch.setattr(bundled_tools, '_ON_WINDOWS', True)
    for folder, name in (('a', 'ffmpeg.exe'), ('b', 'ffprobe.exe')):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / name).touch(0o755)
    monkeypatch.setenv('PATH', os.pathsep.join([other_entry, str(tmp_path / 'a'), str(tmp_path / 'b')]))

    ffmpeg = str(tmp_path / 'a' / 'ffmpeg.exe')
    assert find_ffmpeg({}).location == (None if is_left_to_yt_dlp else ffmpeg)


def test_unused_ffmpeg_in_the_start_folder_is_named_on_windows(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(bundled_tools, '_ON_WINDOWS', True)
    unused = Path.cwd() / 'ffmpeg.exe'
    unused.touch(0o755)

    for place in (str(unused), str(Path.cwd()), f'{Path.cwd()}{os.sep}', '.', 'ffmpeg.exe'):
        warn_about_ffmpeg_in_current_folder(find_ffmpeg({'ffmpeg_location': place}))
    warnings_if_configured = caplog.text
    warn_about_ffmpeg_in_current_folder(find_ffmpeg({}))

    assert warnings_if_configured == ''
    assert f'{unused} is not used' in caplog.text


def test_windows_finds_only_programs_and_never_a_bare_name(tmp_path, monkeypatch):
    monkeypatch.setattr(bundled_tools, '_ON_WINDOWS', True)
    monkeypatch.setenv('PATHEXT', '.EXE;.CMD')
    system = tmp_path / 'system'
    system.mkdir()
    for name in ('ffmpeg', 'ffmpeg.bat', 'ffprobe.exe', 'deno.cmd'):
        (system / name).touch(0o755)

    without_ffmpeg = find_ffmpeg({})
    (system / 'ffmpeg.exe').touch(0o755)
    options = with_paths_of_tools({})

    assert without_ffmpeg.program is None
    assert options['ffmpeg_location'] == str(system / 'ffmpeg.exe')
    assert options['js_runtimes'] == {'deno': {'path': str(system / 'deno.cmd')}}


@needs_shell
def test_yt_dlp_uses_the_included_ffmpeg(package):
    ffmpeg = make_program(package / 'tools', 'ffmpeg')
    ffprobe = make_program(package / 'tools', 'ffprobe')

    postprocessor = FFmpegPostProcessor(yt_dlp_with({}))

    assert (postprocessor.executable, postprocessor.probe_executable) == (ffmpeg, ffprobe)


@needs_shell
def test_the_downloader_for_live_streams_finds_the_included_ffmpeg(package):
    make_program(package / 'tools', 'ffmpeg')

    def is_available_after_a_download() -> bool:
        yt_dlp_with({}).download([])
        return FFmpegFD.available()

    assert contextvars.Context().run(is_available_after_a_download)


def test_yt_dlp_goes_on_without_any_tool(capfd):
    ydl = yt_dlp_with({'quiet': False})

    assert not FFmpegPostProcessor(ydl).available
    assert ydl._js_runtimes['deno'].info is None
    assert 'does not exist' not in ''.join(capfd.readouterr())


@needs_shell
def test_quickjs_of_the_package_is_offered_beside_deno_of_the_system(tmp_path, package):
    make_program(package / 'tools', 'qjs', 'QuickJS-ng version 0.19.0')
    make_program(tmp_path / 'system', 'deno', 'deno 2.9.8')

    runtimes = yt_dlp_with({})._js_runtimes

    assert runtimes['deno'].info.path == str(tmp_path / 'system' / 'deno')
    assert runtimes['quickjs'].info.supported
    assert runtimes['quickjs'].info.path == str(package / 'tools' / 'qjs')


def test_deno_that_pip_has_installed_is_found(tmp_path):
    deno = make_program(tmp_path / 'scripts', 'deno')

    assert with_paths_of_tools({})['js_runtimes'] == {'deno': {'path': deno}}


def test_configured_runtimes_replace_the_usual_ones(tmp_path):
    node = make_program(tmp_path / 'system', 'node')
    configured = {'node': None, 'bun': {'path': '/opt/bun'}}

    options = with_paths_of_tools({'js_runtimes': configured})

    assert options['js_runtimes'] == {'node': {'path': node}, 'bun': {'path': '/opt/bun'}}
    assert configured == {'node': None, 'bun': {'path': '/opt/bun'}}


@pytest.mark.parametrize('switched_off_or_wrong', [{}, [], ['node'], {'node': '/usr/bin/node'}])
def test_other_values_for_the_runtimes_reach_yt_dlp_unchanged(switched_off_or_wrong):
    assert with_paths_of_tools({'js_runtimes': switched_off_or_wrong})['js_runtimes'] == switched_off_or_wrong


@pytest.mark.parametrize('configured', [True, False])
def test_a_download_gives_the_tools_to_yt_dlp(tmp_path, workdir, fake_moodle, monkeypatch, configured):
    given = []

    class YoutubeDL(GuardedYoutubeDL):
        def __init__(self, params, guard, **options):
            given.append(params)
            super().__init__(params, guard, **options)

    monkeypatch.setattr('moodle_dl.downloader.task.GuardedYoutubeDL', YoutubeDL)
    of_system = make_program(tmp_path / 'system', 'ffmpeg')
    own = make_program(tmp_path / 'own', 'ffmpeg')
    options = {'ffmpeg_location': own} if configured else {}
    with HTTPServer(host='127.0.0.1') as site:
        site.expect_request('/lecture').respond_with_data('<title>Lecture</title>', content_type='text/html')
        module = resource_module(501, 'Recording', site.url_for('/lecture'), 'Recording', 0, 1_700_000_000)
        module['modname'] = module['contents'][0]['type'] = 'url'
        fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [module])])
        sync(*load_configured(workdir, fake_moodle, download_linked_files=True, yt_dlp_options=options))

    assert {params['ffmpeg_location'] for params in given} == {own if configured else of_system}
    assert all('deno' in params['js_runtimes'] for params in given)
