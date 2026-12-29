"""
Build the package for the system that runs this: an AppImage, a setup program for Windows or a dmg for macOS.

    uv run --no-dev --all-extras --group packaging python packaging/build.py

build_ffmpeg.py has to run before. docs/development.md section 9 has all commands.
"""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from sources import APPIMAGE_RUNTIME, BUILD_FOLDER, FINISHED_FOLDER, QUICKJS, ROOT, SYSTEM, fetch, folder_of_tools

from moodle_dl.version import __version__

HERE = Path(__file__).resolve().parent
PROGRAM_FOLDER = BUILD_FOLDER / 'program' / 'Moodle-DL'
APP_FOR_MACOS = BUILD_FOLDER / 'program' / 'Moodle-DL.app'
LARGEST_FILES_SHOWN = 12


def main() -> None:
    build_program_folder()
    package = {'linux': make_appimage, 'windows': make_setup, 'macos': make_dmg}[SYSTEM]()
    print(f'{package.relative_to(ROOT)}: {package.stat().st_size / 1e6:.0f} MB', flush=True)


def build_program_folder() -> None:
    suffix = '.exe' if SYSTEM == 'windows' else ''
    quickjs = folder_of_tools() / f'qjs{suffix}'
    shutil.copyfile(fetch(QUICKJS[SYSTEM]), quickjs)
    quickjs.chmod(0o755)
    log = run(
        [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--log-level', 'WARN']
        + ['--distpath', str(BUILD_FOLDER / 'program'), '--workpath', str(BUILD_FOLDER / 'work')]
        + [str(HERE / 'moodle_dl.spec')],
        environment_of_the_build(),
    )
    # moodle_dl.spec leaves out this plugin.
    missing = [line for line in log.splitlines() if 'Library not found' in line and 'libqgtk3' not in line]
    if missing:
        raise SystemExit('Libraries are missing on this computer:\n' + '\n'.join(missing))
    print_sizes()
    # On macOS this folder is only the draft of the app.
    tools = PROGRAM_FOLDER / '_internal' / 'tools'
    run([str(tools / f'ffmpeg{suffix}'), '-version'])
    run([str(tools / f'ffprobe{suffix}'), '-version'])
    run([str(tools / f'qjs{suffix}'), '--eval', 'if (1 + 1 !== 2) throw 1'])


def environment_of_the_build() -> dict[str, str]:
    # git is not on the PATH below, and the container that builds the AppImage has none.
    commit = os.environ.get('MOODLE_DL_COMMIT') or run(['git', '-C', str(ROOT), 'rev-parse', 'HEAD']).strip()
    environment = os.environ | {'MOODLE_DL_COMMIT': commit}
    if SYSTEM == 'windows':
        # PyInstaller takes libraries from every folder of the PATH, also from those of other programs.
        python = Path(sys.base_prefix)
        windows = Path(os.environ['SystemRoot'])
        folders = [python, python / 'DLLs', windows / 'System32', windows]
        environment['PATH'] = os.pathsep.join(str(folder) for folder in folders)
    return environment


def print_sizes() -> None:
    sizes = {
        file: file.stat().st_size for file in PROGRAM_FOLDER.rglob('*') if file.is_file() and not file.is_symlink()
    }
    print(f'The program has {len(sizes)} files with {sum(sizes.values()) / 1e6:.0f} MB. The largest:')
    for file in sorted(sizes, key=sizes.get, reverse=True)[:LARGEST_FILES_SHOWN]:
        print(f'{sizes[file] / 1e6:6.1f} MB  {file.relative_to(PROGRAM_FOLDER)}', flush=True)


def make_appimage() -> Path:
    "An AppImage is its start program with a file system behind it."
    content = BUILD_FOLDER / 'AppDir'
    shutil.rmtree(content, ignore_errors=True)
    content.mkdir()
    shutil.copy2(HERE / 'linux' / 'AppRun', content)
    shutil.copy2(HERE / 'linux' / 'moodle-dl.desktop', content)
    icon = ROOT / 'moodle_dl' / 'gui' / 'app_icon' / 'moodle-dl-256.png'
    shutil.copy2(icon, content / 'moodle-dl.png')
    shutil.copy2(icon, content / '.DirIcon')
    PROGRAM_FOLDER.rename(content / 'program')

    file_system = BUILD_FOLDER / 'AppDir.squashfs'
    file_system.unlink(missing_ok=True)
    run(
        ['mksquashfs', str(content), str(file_system), '-root-owned', '-noappend', '-no-progress', '-quiet']
        + ['-comp', 'zstd', '-Xcompression-level', '22', '-b', '1M']
    )
    package = finished_file('Moodle-DL-Linux-x86_64.AppImage')
    package.write_bytes(fetch(APPIMAGE_RUNTIME).read_bytes() + file_system.read_bytes())
    package.chmod(0o755)
    return package


def make_setup() -> Path:
    package = finished_file('Moodle-DL-Windows-Setup.exe')
    compiler = shutil.which('ISCC') or str(Path(os.environ['ProgramFiles(x86)']) / 'Inno Setup 6' / 'ISCC.exe')
    run(
        [compiler, '/Qp', f'/DVersion={__version__}', f'/DProgramFolder={PROGRAM_FOLDER}']
        + [f'/DIcon={BUILD_FOLDER / "moodle-dl.ico"}', f'/O{package.parent}', f'/F{package.stem}']
        + [str(HERE / 'windows' / 'setup.iss')]
    )
    return package


def make_dmg() -> Path:
    run(['codesign', '--verify', '--deep', '--strict', str(APP_FOR_MACOS)])
    content = BUILD_FOLDER / 'dmg'
    shutil.rmtree(content, ignore_errors=True)
    content.mkdir()
    APP_FOR_MACOS.rename(content / APP_FOR_MACOS.name)
    (content / 'Applications').symlink_to('/Applications')
    package = finished_file('Moodle-DL-macOS.dmg')
    command = ['hdiutil', 'create', '-volname', 'Moodle-DL', '-srcfolder', str(content), '-format', 'ULMO', '-ov']
    # It says "Resource busy" while macOS still looks at the new files.
    for seconds in (5, 15, 30):
        if subprocess.run([*command, str(package)]).returncode == 0:
            return package
        time.sleep(seconds)
    run([*command, str(package)])
    return package


def finished_file(name: str) -> Path:
    FINISHED_FOLDER.mkdir(exist_ok=True)
    return FINISHED_FOLDER / name


def run(command: list[str], environment: dict[str, str] | None = None) -> str:
    "@return: What the program wrote"
    print(f'> {" ".join(command)}', flush=True)
    result = subprocess.run(
        command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace', env=environment
    )
    print(result.stdout, flush=True)
    if result.returncode != 0:
        raise SystemExit(f'{Path(command[0]).name} ended with status {result.returncode}')
    return result.stdout


if __name__ == '__main__':
    main()
