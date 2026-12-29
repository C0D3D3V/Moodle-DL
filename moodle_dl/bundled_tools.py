"""
Finds ffmpeg, ffprobe and a JavaScript runtime for yt-dlp: first the place in yt_dlp_options of config.json, then the
system, then the package.

yt-dlp gets full paths, because on Windows it looks for a bare name in the current folder first, which is usually the
folder with the downloads.
"""

import logging
import os
import sys
import sysconfig
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from moodle_dl.packaged_program import included_tools_folder, is_packaged

_ON_WINDOWS = sys.platform == 'win32'
_PROGRAM_OF_JS_RUNTIME = {'deno': 'deno', 'node': 'node', 'bun': 'bun', 'quickjs': 'qjs'}


@dataclass(frozen=True)
class FfmpegChoice:
    # The configured place, even if nothing is there, or the ffmpeg that was found
    program: str | None
    # For the option ffmpeg_location of yt-dlp
    location: str | None


def find_ffmpeg(yt_dlp_options: dict[str, Any]) -> FfmpegChoice:
    configured = yt_dlp_options.get('ffmpeg_location')
    if configured is not None:
        if os.path.exists(configured):
            # yt-dlp would search the bare name of a file in PATH.
            configured = os.path.abspath(configured)
        return FfmpegChoice(configured, configured)
    folders = _folders_in_path()
    for folder in [*folders, *_included_folders()]:
        if program := _program_in(folder, 'ffmpeg'):
            needs_ffprobe_of_path = not _program_in(folder, 'ffprobe') and any(
                _program_in(other_folder, 'ffprobe') for other_folder in folders
            )
            # The variable that main() sets on Windows covers only empty entries.
            entries = [entry for entry in os.get_exec_path() if entry or not _ON_WINDOWS]
            is_path_safe = len(folders) == len(entries)
            if needs_ffprobe_of_path and folder in folders and is_path_safe:
                # yt-dlp accepts only one folder. Without a place it finds both programs in PATH.
                return FfmpegChoice(program, None)
            return FfmpegChoice(program, program)
    # An existing folder without ffmpeg. For a missing one yt-dlp would print a warning of its own.
    return FfmpegChoice(None, _folder_without_programs())


def find_wrong_ffmpeg_location(yt_dlp_options: dict[str, Any]) -> str | None:
    "@return: The configured place, if there is no ffmpeg"
    configured = yt_dlp_options.get('ffmpeg_location')
    if configured is None or os.path.isfile(configured):
        return None
    return None if os.path.isdir(configured) and _program_in(configured, 'ffmpeg') else configured


def is_ffmpeg_missing(yt_dlp_options: dict[str, Any]) -> bool:
    return find_ffmpeg(yt_dlp_options).program is None or find_wrong_ffmpeg_location(yt_dlp_options) is not None


def warn_about_ffmpeg_in_current_folder(choice: FfmpegChoice) -> None:
    "Only Windows ever started programs from there."
    if not _ON_WINDOWS:
        return
    folder = os.path.abspath(os.curdir)
    unused = _program_in(folder, 'ffmpeg')
    used = os.path.normcase(choice.program or '')
    if unused and used not in (os.path.normcase(unused), os.path.normcase(folder)):
        logging.warning(
            '%s is not used, because files of a course could have this name too. If you want to use it, move it to a'
            ' folder in PATH, or write its place as "ffmpeg_location" into yt_dlp_options of config.json',
            unused,
        )


def with_paths_of_tools(ydl_options: dict[str, Any]) -> dict[str, Any]:
    "@return: The options with the places of the tools. A place that is already in the options stays."
    options = dict(ydl_options)
    options['ffmpeg_location'] = find_ffmpeg(options).location
    options['js_runtimes'] = _js_runtimes(options.get('js_runtimes'))
    return options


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


def _folders_in_path() -> list[str]:
    "Without empty and relative entries, which lead to the current folder."
    return [folder for folder in os.get_exec_path() if os.path.isabs(folder)]


def _program_in(folder: str, name: str, windows_extensions: Sequence[str] = ('.exe',)) -> str | None:
    for extension in windows_extensions if _ON_WINDOWS else ['']:
        path = os.path.join(folder, name + extension)
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None
