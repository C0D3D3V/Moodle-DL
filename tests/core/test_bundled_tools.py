"""Where the programs for yt-dlp come from, and what yt-dlp really does with the places."""

import contextvars
import os
import sys
from pathlib import Path

import pytest
from yt_dlp.downloader.external import FFmpegFD
from yt_dlp.postprocessor import FFmpegPostProcessor

from moodle_dl import bundled_tools
from moodle_dl.bundled_tools import find_ffmpeg, with_paths_of_tools
from moodle_dl.downloader.guarded_clients import GuardedYoutubeDL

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
    make_program(package / 'tools', 'ffmpeg')
    make_program(package / 'tools', 'ffprobe')
    included = find_ffmpeg()
    of_system = make_program(tmp_path / 'system', 'ffmpeg'), make_program(tmp_path / 'system', 'ffprobe')

    programs = find_ffmpeg()

    assert Path(included.ffmpeg).parent == package / 'tools'
    assert (programs.ffmpeg, programs.ffprobe) == of_system


def test_configured_ffmpeg_wins_over_all_others(tmp_path, package):
    make_program(package / 'tools', 'ffmpeg')
    make_program(tmp_path / 'system', 'ffmpeg')
    configured = make_program(tmp_path / 'my programs', 'ffmpeg')

    assert with_paths_of_tools({'ffmpeg_location': configured})['ffmpeg_location'] == configured


def test_a_folder_with_both_programs_is_preferred(tmp_path, package):
    make_program(tmp_path / 'system', 'ffmpeg')
    pair = make_program(package / 'tools', 'ffmpeg'), make_program(package / 'tools', 'ffprobe')

    programs = find_ffmpeg()

    assert (programs.ffmpeg, programs.ffprobe) == pair


def test_nothing_is_taken_from_the_folder_with_the_downloads(tmp_path, monkeypatch):
    for name in ('ffmpeg', 'ffprobe', 'deno'):
        make_program(Path.cwd(), name)
    monkeypatch.setenv('PATH', os.pathsep.join(['', '.', str(Path.cwd()), str(tmp_path / 'system')]))

    options = with_paths_of_tools({'js_runtimes': {'deno': {}}})

    assert find_ffmpeg().ffmpeg is None
    assert not (Path(options['ffmpeg_location']) / 'ffmpeg').exists()
    assert not Path(options['js_runtimes']['deno']['path']).exists()


def test_windows_finds_only_programs_and_never_a_bare_name(tmp_path, monkeypatch):
    monkeypatch.setattr(bundled_tools, '_ON_WINDOWS', True)
    monkeypatch.setenv('PATHEXT', '.EXE;.CMD')
    system = tmp_path / 'system'
    system.mkdir()
    for name in ('ffmpeg', 'ffmpeg.bat', 'ffprobe.exe', 'deno.cmd'):
        (system / name).touch(0o755)

    without_ffmpeg = find_ffmpeg()
    (system / 'ffmpeg.exe').touch(0o755)
    options = with_paths_of_tools({})

    assert without_ffmpeg.ffmpeg is None
    assert options['ffmpeg_location'] == str(system / 'ffmpeg.exe')
    assert options['js_runtimes'] == {'deno': {'path': str(system / 'deno.cmd')}}


@needs_shell
def test_yt_dlp_uses_the_included_ffmpeg(package):
    ffmpeg = make_program(package / 'tools', 'ffmpeg')
    ffprobe = make_program(package / 'tools', 'ffprobe')

    postprocessor = FFmpegPostProcessor(yt_dlp_with({}))

    assert (postprocessor.executable, postprocessor.probe_executable) == (ffmpeg, ffprobe)


@needs_shell
def test_yt_dlp_finds_ffmpeg_and_ffprobe_in_different_folders(tmp_path, monkeypatch):
    make_program(tmp_path / 'a', 'ffmpeg')
    make_program(tmp_path / 'b', 'ffprobe')
    monkeypatch.setenv('PATH', os.pathsep.join([str(tmp_path / 'a'), str(tmp_path / 'b')]))
    monkeypatch.setattr(FFmpegPostProcessor, '_version_cache', {None: None})

    postprocessor = FFmpegPostProcessor(yt_dlp_with({}))

    assert postprocessor.available
    assert postprocessor.probe_available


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
