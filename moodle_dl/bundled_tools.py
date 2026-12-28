"""
Finds ffmpeg, ffprobe and a JavaScript runtime for yt-dlp: first the place in yt_dlp_options of config.json, then the
system, then the package.

yt-dlp gets no bare name of a program. Windows and yt-dlp would look for it in the current folder first, which is
usually the folder with the downloads.
"""

import os
import sys
import sysconfig
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from moodle_dl.packaged_program import included_tools_folder, is_packaged

_ON_WINDOWS = sys.platform == 'win32'
_PROGRAM_OF_JS_RUNTIME = {'deno': 'deno', 'node': 'node', 'bun': 'bun', 'quickjs': 'qjs'}


@dataclass(frozen=True)
class FfmpegPrograms:
    "Absolute paths, None for a program that was not found."

    ffmpeg: str | None
    ffprobe: str | None


def find_ffmpeg() -> FfmpegPrograms:
    "In PATH, then in the package. Prefers a folder with both programs, because yt-dlp accepts only one place."
    folders = [*_folders_in_path(), *_included_folders()]
    found = [FfmpegPrograms(_program_in(folder, 'ffmpeg'), _program_in(folder, 'ffprobe')) for folder in folders]
    for programs in found:
        if programs.ffmpeg and programs.ffprobe:
            return programs
    return FfmpegPrograms(
        next((programs.ffmpeg for programs in found if programs.ffmpeg), None),
        next((programs.ffprobe for programs in found if programs.ffprobe), None),
    )


def with_paths_of_tools(ydl_options: dict[str, Any]) -> dict[str, Any]:
    "@return: The options with the places of the tools. A place that is already in the options stays."
    options = dict(ydl_options)
    if options.get('ffmpeg_location') is None:
        options['ffmpeg_location'] = _ffmpeg_location()
    options['js_runtimes'] = _js_runtimes(options.get('js_runtimes'))
    return options


def _ffmpeg_location() -> str | None:
    programs = find_ffmpeg()
    if not programs.ffmpeg and not programs.ffprobe:
        # An existing folder without ffmpeg. For a missing one yt-dlp would print a warning of its own.
        return _folder_without_programs()
    if programs.ffmpeg and programs.ffprobe and not _ON_WINDOWS:
        if os.path.dirname(programs.ffmpeg) != os.path.dirname(programs.ffprobe):
            # Then yt-dlp finds both in PATH. Only Windows would also look into the current folder.
            return None
    return programs.ffmpeg or programs.ffprobe


def _js_runtimes(configured: Any) -> Any:
    if configured is None:
        runtimes = {'deno': {'path': _find_js_runtime('deno')}}
        # Not from PATH: yt-dlp uses only deno from there if nobody asks for another runtime.
        for folder in _included_folders():
            if quickjs := _program_in(folder, 'qjs'):
                runtimes['quickjs'] = {'path': quickjs}
        return runtimes
    if not isinstance(configured, dict) or not all(isinstance(value, dict | None) for value in configured.values()):
        # yt-dlp describes what is wrong.
        return configured
    runtimes = {}
    for name, settings in configured.items():
        runtimes[name] = dict(settings or {})
        if name in _PROGRAM_OF_JS_RUNTIME and not runtimes[name].get('path'):
            runtimes[name]['path'] = _find_js_runtime(name)
    return runtimes


def _find_js_runtime(name: str) -> str:
    "The path leads to no file if there is no such runtime."
    program = _PROGRAM_OF_JS_RUNTIME[name]
    # pip installs deno beside the Python of its environment, which is often not in PATH.
    scripts_folders = [] if is_packaged() else [sysconfig.get_path('scripts')]
    # On Windows npm installs deno.cmd.
    extensions = os.environ.get('PATHEXT', '.COM;.EXE;.BAT;.CMD').lower().split(';')
    for folder in [*scripts_folders, *_folders_in_path(), *_included_folders()]:
        if path := _program_in(folder, program, extensions):
            return path
    return os.path.join(_folder_without_programs(), program)


def _included_folders() -> list[str]:
    folder = included_tools_folder()
    return [folder] if folder else []


def _folder_without_programs() -> str:
    return sys._MEIPASS if is_packaged() else str(Path(__file__).parent)


def _folders_in_path() -> Iterator[str]:
    "Without the current folder."
    for folder in os.get_exec_path():
        if os.path.isabs(folder) and not _is_current_folder(folder):
            yield folder


def _is_current_folder(folder: str) -> bool:
    try:
        return os.path.samefile(folder, os.curdir)
    except OSError:
        return False


def _program_in(folder: str, name: str, windows_extensions: Sequence[str] = ('.exe',)) -> str | None:
    for extension in windows_extensions if _ON_WINDOWS else ['']:
        path = os.path.join(folder, name + extension)
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None
