"""What is different when Moodle-DL runs from a package that PyInstaller has built, maybe as an AppImage."""

import os
import sys

# Not in the help: Moodle-DL starts itself with it, because a package has no Python to call.
# The test of the packages adds the address of a Moodle, whose login page is opened then.
CHECK_BROWSER_OPTION = '--check-built-in-browser'
# The same for the trial of an update for videos. The folder with its wheels follows.
TRY_UPDATE_OPTION = '--try-update-for-videos'

# The setup program for Windows looks for them (AppMutex in setup.iss). The task planner can run Moodle-DL in another
# session of the user, which shares only global names with this one.
_NAMES_WHILE_MOODLE_DL_RUNS = ('Moodle-DL-is-running', r'Global\Moodle-DL-is-running')
_LIBRARY_PATHS = ('LD_LIBRARY_PATH', 'DYLD_LIBRARY_PATH')
_SET_BY_QT_IN_A_PACKAGE = ('QT_PLUGIN_PATH', 'QML2_IMPORT_PATH')
# Windows only asks whether the variable exists. The value tells it apart from one that the user has set.
_IGNORE_CURRENT_FOLDER = ('NODEFAULTCURRENTDIRECTORYINEXEPATH', 'Moodle-DL')
_SET_BY_APPIMAGE = ('APPDIR', 'APPIMAGE', 'ARGV0', 'OWD')


def is_packaged() -> bool:
    return bool(getattr(sys, 'frozen', False)) and hasattr(sys, '_MEIPASS')


def included_tools_folder() -> str | None:
    "Where the package has ffmpeg, ffprobe and qjs. None outside of a package."
    return os.path.join(sys._MEIPASS, 'tools') if is_packaged() else None


def folder_of_program() -> str | None:
    "What an update or the removal of the package deletes. None outside of a package."
    if not is_packaged():
        return None
    folder = os.path.dirname(sys.executable)
    app, is_app, _inside = folder.partition('.app/Contents/')
    return f'{app}.app' if is_app else folder


def path_of_program() -> str:
    "The file that starts Moodle-DL. It stays valid after this run, for example for cron."
    if not is_packaged():
        return os.path.abspath(sys.argv[0])
    # The program itself lies in a temporary folder while an AppImage runs.
    return os.environ['APPIMAGE'] if _runs_as_appimage() else sys.executable


def environment_for_other_programs() -> dict[str, str]:
    """
    @return: The environment without what Moodle-DL and its package have added for themselves. With the libraries of the
        package another program can fail.
    """
    environment = dict(os.environ)
    name, value = _IGNORE_CURRENT_FOLDER
    if environment.get(name) == value:
        del environment[name]
    if not is_packaged():
        return environment
    for name in _LIBRARY_PATHS:
        # PyInstaller keeps the value of the user under the second name.
        original = environment.pop(f'{name}_ORIG', None)
        environment.pop(name, None)
        if original is not None:
            environment[name] = original

    package_folders = [sys._MEIPASS]
    removed_names = _SET_BY_QT_IN_A_PACKAGE
    if _runs_as_appimage():
        package_folders.append(os.environ['APPDIR'])
        removed_names += _SET_BY_APPIMAGE
    for name, value in list(environment.items()):
        parts = value.split(os.pathsep)
        parts_of_user = [part for part in parts if not any(_is_inside(part, folder) for folder in package_folders)]
        if name in removed_names or not parts_of_user:
            del environment[name]
        elif len(parts_of_user) < len(parts):
            environment[name] = os.pathsep.join(parts_of_user)
    # Another program made with PyInstaller would otherwise take itself for a part of this one.
    environment['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
    return environment


def tell_setup_that_moodle_dl_runs() -> None:
    """
    It neither updates nor removes Moodle-DL as long as the names exist. Windows deletes them when the program ends,
    also after a crash.
    """
    if sys.platform == 'win32' and is_packaged():
        import ctypes

        for name in _NAMES_WHILE_MOODLE_DL_RUNS:
            ctypes.windll.kernel32.CreateMutexW(None, False, name)


def ignore_programs_in_current_folder() -> None:
    """
    Windows starts a program that is given only by its name from the current folder before it looks into PATH. There a
    file of a course could have the name of a program that yt-dlp looks for.
    """
    if sys.platform == 'win32':
        name, value = _IGNORE_CURRENT_FOLDER
        os.environ.setdefault(name, value)


def _runs_as_appimage() -> bool:
    "The variables alone can also come from another AppImage that has started this program, such as a terminal."
    folder = os.environ.get('APPDIR')
    return bool(folder and os.environ.get('APPIMAGE')) and _is_inside(sys._MEIPASS, folder)


def _is_inside(path: str, folder: str) -> bool:
    if not os.path.isabs(path):
        return False
    try:
        folder = os.path.realpath(folder)
        return os.path.commonpath([os.path.realpath(path), folder]) == folder
    except (OSError, ValueError):
        return False
