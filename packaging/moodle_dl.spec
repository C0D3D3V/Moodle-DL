# Read by PyInstaller, which build.py starts. It defines Analysis, EXE and the other names.
import re
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

sys.path.insert(0, SPECPATH)

from icons import write_icon_for_macos, write_icon_for_windows
from licences import collect_licences
from moodle_dl.version import __version__
from sources import BUILD_FOLDER, SYSTEM, folder_of_tools

NAME_OF_WINDOW_PROGRAM = 'Moodle-DL-GUI'
NAME_OF_COMMAND_LINE_PROGRAM = 'moodle-dl'

NOT_NEEDED = re.compile(
    # The first would bring GTK with it, and Qt has a look of its own. The last debugs QML and needs Qt Quick 3D.
    r'platformthemes/libqgtk3|virtualkeyboard|qtwebengine_devtools_resources|qmltooling|Quick3D',
    re.IGNORECASE,
)
# Every desktop has them, and its graphics driver needs its own versions, not older ones from here. The list of the
# AppImage project: https://github.com/AppImageCommunity/pkg2appimage/blob/master/excludelist
FROM_THE_DESKTOP = re.compile(
    r'(libstdc\+\+|libgcc_s|libgbm|libX11|libX11-xcb|libasound|libfontconfig|libfreetype|libharfbuzz|libcom_err'
    r'|libexpat|libgpg-error|libICE|libSM|libuuid|libz|libjack|libpipewire-0\.3|libfribidi|libgmp)\.so(\.|$)'
)
# Windows 10 and 11 have the C runtime, and would not use a copy in the package.
FROM_WINDOWS = re.compile(r'(api-ms-win-.*|ucrtbase)\.dll', re.IGNORECASE)
# libnss3 opens them only while it runs, so nobody sees that it needs them.
MODULES_OF_NSS = ('libsoftokn3.so', 'libfreebl3.so', 'libfreeblpriv3.so', 'libnssckbi.so')


def is_needed(entry) -> bool:
    name = '/' + entry[0].replace('\\', '/')
    if NOT_NEEDED.search(name):
        return False
    from_the_system = {'linux': FROM_THE_DESKTOP, 'windows': FROM_WINDOWS}.get(SYSTEM)
    return from_the_system is None or not from_the_system.match(Path(name).name)


def version_info_for_windows():
    from PyInstaller.utils.win32 import versioninfo as info

    numbers = tuple(int(number) for number in re.findall(r'\d+', __version__)[:3]) + (0,)
    texts = {
        'CompanyName': 'C0D3D3V',
        'FileDescription': 'Moodle-DL',
        'FileVersion': __version__,
        'LegalCopyright': 'GNU General Public License, version 3',
        'ProductName': 'Moodle-DL',
        'ProductVersion': __version__,
    }
    english_and_unicode = (1033, 1200)
    return info.VSVersionInfo(
        ffi=info.FixedFileInfo(filevers=numbers, prodvers=numbers),
        kids=[
            info.StringFileInfo([info.StringTable('040904B0', [info.StringStruct(*text) for text in texts.items()])]),
            info.VarFileInfo([info.VarStruct('Translation', list(english_and_unicode))]),
        ],
    )


suffix = '.exe' if SYSTEM == 'windows' else ''
binaries = [(str(folder_of_tools() / f'{name}{suffix}'), 'tools') for name in ('ffmpeg', 'ffprobe', 'qjs')]
if SYSTEM == 'linux':
    folder_of_nss = Path('/usr/lib/x86_64-linux-gnu/nss')
    binaries += [(str(folder_of_nss / name), '.') for name in MODULES_OF_NSS]

analysis = Analysis(
    ['start_window.py', 'start_command_line.py'],
    binaries=binaries,
    datas=[
        *collect_data_files('moodle_dl', excludes=['**/*.ts', '**/*.po']),
        *collect_data_files('yt_dlp_ejs'),
        # readchar asks for its own version when it is imported.
        *copy_metadata('readchar'),
        # Tells the version without an import, see moodle_dl/part_for_videos.py.
        *copy_metadata('yt-dlp'),
    ],
    hiddenimports=[
        *collect_submodules('moodle_dl'),
        *collect_submodules('yt_dlp', filter=lambda name: '__pyinstaller' not in name),
        *collect_submodules('yt_dlp_ejs'),
    ],
    hookspath=[str(Path(SPECPATH) / 'hooks')],
    # They are only in the environment of the build.
    excludes=['tkinter', 'PyInstaller', 'altgraph', 'setuptools', 'werkzeug', 'yt_dlp.__pyinstaller'],
)
analysis.binaries = [entry for entry in analysis.binaries if is_needed(entry)]
analysis.datas = [entry for entry in analysis.datas if is_needed(entry)]

folder_of_licences = BUILD_FOLDER / 'licences'
collect_licences(
    folder_of_licences,
    [
        Path(path)
        for _name, path, kind in [*analysis.pure, *analysis.scripts, *analysis.binaries, *analysis.datas]
        # A folder of modules can be without a file of its own.
        if kind != 'SYMLINK' and path not in ('-', None)
    ],
)
licences = [
    (str(Path('licences') / file.relative_to(folder_of_licences)), str(file), 'DATA')
    for file in folder_of_licences.rglob('*')
    if file.is_file()
]

BUILD_FOLDER.mkdir(parents=True, exist_ok=True)
icon = None
if SYSTEM == 'windows':
    icon = str(write_icon_for_windows(BUILD_FOLDER / 'moodle-dl.ico'))
elif SYSTEM == 'macos':
    icon = str(write_icon_for_macos(BUILD_FOLDER / 'moodle-dl.icns'))

window_script, command_line_script = analysis.scripts[-2:]
scripts_of_both = analysis.scripts[:-2]
code = PYZ(analysis.pure)
settings = {
    'exclude_binaries': True,
    'icon': icon,
    'version': version_info_for_windows() if SYSTEM == 'windows' else None,
    # The files of Qt for macOS hold the code for both processors. Only one is kept.
    'target_arch': 'arm64' if SYSTEM == 'macos' else None,
}
window_program = EXE(
    code, scripts_of_both, [window_script], name=NAME_OF_WINDOW_PROGRAM, console=False, **settings
)
command_line_program = EXE(
    code, scripts_of_both, [command_line_script], name=NAME_OF_COMMAND_LINE_PROGRAM, console=True, **settings
)
folder = COLLECT(window_program, command_line_program, analysis.binaries, analysis.datas, licences, name='Moodle-DL')

if SYSTEM == 'macos':
    BUNDLE(
        folder,
        name='Moodle-DL.app',
        icon=icon,
        version=__version__,
        bundle_identifier='io.github.c0d3d3v.moodle-dl',
        info_plist={
            'CFBundleExecutable': NAME_OF_WINDOW_PROGRAM,
            'CFBundleDisplayName': 'Moodle-DL',
            'LSApplicationCategoryType': 'public.app-category.education',
            'LSMinimumSystemVersion': '14.0',
            # The program with a console makes PyInstaller think that this is no app with windows.
            'LSBackgroundOnly': False,
            'NSHighResolutionCapable': True,
        },
    )
