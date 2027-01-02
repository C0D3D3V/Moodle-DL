"Every file lies in the folder it belongs to, whatever names the course has."

import ntpath
import os
import random
import sys
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace

import pytest
from pytest_httpserver import HTTPServer

from moodle_dl import file_naming
from moodle_dl.downloader import storage_folder
from moodle_dl.downloader.guarded_clients import as_text_of_template
from moodle_dl.downloader.local_links import _relative_target
from moodle_dl.downloader.storage_folder import OutsideStorageFolderError, check_is_in_storage_folder
from moodle_dl.downloader.task import Task
from moodle_dl.failures import DownloadFailureKind, classify_failed_download
from moodle_dl.file_naming import FileNaming, join_below
from tests.conftest import load_configured, sync
from tests.fake_moodle import resource_module, section

ODD_NAMES = [
    '.',
    '..',
    '...',
    '. .',
    ' .. ',
    '\u2028..\u2028',
    '&#8232;..&#8232;',
    '\x85..\x85',
    '\u2028. .\u2028',
    '.\xad.',
    '\u2025',
    '\uff0e\uff0e',
    '&period;&period;',
    '..\x00',
    '../..',
    '..&#47;..',
    '..\uff0f..',
    '..\\..',
    '/',
    'C:',
    'C:\\x',
    '\\\\server\\share',
    '\\\\?\\C:\\x',
]
ODD_PATHS = [
    *ODD_NAMES,
    '../../x/',
    '/../../x/',
    'a/../../x',
    '/\u2028..\u2028/\u2028..\u2028/x/',
    './../x',
    '..\\..\\x',
    'a\\..\\..\\x',
    'C:/x',
    'C:../x',
    'C:/../../x',
    '//server/share/x',
    '\\..\\x',
]


@pytest.fixture(params=['this system', 'Windows'])
def system(request, monkeypatch):
    if request.param == 'Windows':
        monkeypatch.setattr(sys, 'platform', 'win32')
        monkeypatch.setattr(file_naming, 'os', SimpleNamespace(path=ntpath, sep='\\', pardir='..'))
        monkeypatch.setattr(file_naming, 'Path', PureWindowsPath)
        monkeypatch.setattr(storage_folder, 'Path', PureWindowsPath)
    return request.param


@pytest.fixture(params=[False, True])
def naming(request):
    return FileNaming(restricted=request.param)


def is_one_name(name: str) -> bool:
    parts = PureWindowsPath(name).parts if sys.platform == 'win32' else Path(name).parts
    return len(parts) == 1 and name.strip('. ') != '' and not name.startswith('.') and '/' not in name


@pytest.mark.parametrize('name', ODD_NAMES)
def test_a_name_is_one_folder_or_file(system, naming, name):
    folder = naming.to_valid_name(name, is_file=False)
    file = naming.to_valid_name(name, is_file=True)

    assert folder == '' or is_one_name(folder)
    assert is_one_name(file)
    assert naming.to_valid_name(file, is_file=True) == file


def test_random_names_are_one_name(system, naming):
    rng = random.Random(129)
    signs = [
        '.',
        '.',
        '.',
        ' ',
        '\u2028',
        '\x85',
        '\xad',
        '/',
        '\\',
        ':',
        '\u2024',
        '\u2025',
        '_',
        '-',
        '\x00',
        'a',
        '$',
    ]
    for _ in range(5000):
        name = ''.join(rng.choices(signs, k=rng.randint(1, 7)))

        assert is_one_name(naming.to_valid_name(name, is_file=True)), ascii(name)


@pytest.mark.parametrize('path', ODD_PATHS)
def test_a_path_stays_below_the_folder_of_the_activity(system, naming, path):
    module = naming.path_of_file_in_module('storage', 'Course', ['Week 1'], 'Folder', '/')

    below_module = naming.path_of_file_in_module('storage', 'Course', ['Week 1'], 'Folder', path)
    below_part = naming.path_of_file_in_module(
        'storage', 'Course', ['Week 1'], 'Folder', join_below('/submissions 1', path)
    )

    check_is_in_storage_folder(below_module, module)
    check_is_in_storage_folder(below_part, str(file_naming.Path(module) / naming.to_valid_name('submissions 1', False)))


@pytest.mark.parametrize('name', ODD_NAMES)
def test_odd_names_of_all_folders_stay_in_the_storage_folder(system, naming, name):
    for path in (
        naming.path_of_file_in_module('storage', name, [name, name], name, name),
        naming.path_of_file('storage', name, [name, name], name),
        naming.flat_path_of_file('storage', name, name),
    ):
        check_is_in_storage_folder(path, 'storage')


@pytest.mark.parametrize('path', ['a', 'a/b/', '/a//b/', './a', 'a/./b', 'a/../b', '..a/b', 'a b/c.', '', '/'])
def test_ordinary_paths_are_joined_as_they_are(path):
    assert join_below('Base', path) == str(Path('Base') / path.strip('/'))


@pytest.mark.parametrize(
    ('name', 'name_on_windows'),
    [
        ('con', '_con'),
        ('Aux.pdf', '_Aux.pdf'),
        ('nul .tar.gz', '_nul .tar.gz'),
        ('COM1', '_COM1'),
        ('lpt\xb9.txt', '_lpt1.txt'),
        ('Contents.pdf', 'Contents.pdf'),
        ('com10.pdf', 'com10.pdf'),
        ('aux-in.pdf', 'aux-in.pdf'),
    ],
)
def test_names_of_devices_change_only_on_windows(monkeypatch, name, name_on_windows):
    naming = FileNaming(restricted=False)
    monkeypatch.setattr(sys, 'platform', 'linux')
    assert naming.to_valid_name(name, is_file=True) == name.replace('\xb9', '1')

    monkeypatch.setattr(sys, 'platform', 'win32')
    assert naming.to_valid_name(name, is_file=True) == name_on_windows
    assert naming.to_valid_name(name_on_windows, is_file=True) == name_on_windows


@pytest.mark.parametrize(
    ('sent', 'saved'),
    [('a  b.pdf', 'a  b.pdf'), ('../../a.pdf', 'a.pdf'), ('/tmp/a.pdf', 'a.pdf'), ('a\x00.pdf', 'a.pdf'), ('', '')],
)
def test_name_of_a_linked_file_is_the_last_part(system, sent, saved):
    assert FileNaming(restricted=False).to_valid_name_of_linked_file(sent) == saved


@pytest.mark.parametrize(
    ('sent', 'saved'),
    [('..\\a.pdf', 'a.pdf'), ('C:a.pdf', 'a.pdf'), ('a.txt:b.pdf', 'a.txt：b.pdf'), ('a.pdf. ', 'a.pdf')],
)
@pytest.mark.parametrize('system', ['Windows'], indirect=True)
def test_name_of_a_linked_file_on_windows(system, sent, saved):
    assert FileNaming(restricted=False).to_valid_name_of_linked_file(sent) == saved


@pytest.mark.parametrize(
    ('path', 'storage_path'),
    [
        ('/home/a/md/Course/x.pdf', '/home/a/md'),
        ('Course/x.pdf', '.'),
        ('../md/Course/x.pdf', '../md'),
        ('/home/a/md/Course/..x/x..pdf', '/home/a/md/'),
    ],
)
def test_paths_in_the_storage_folder_are_accepted(path, storage_path):
    check_is_in_storage_folder(path, storage_path)


@pytest.mark.parametrize(
    ('path', 'storage_path'),
    [
        ('/home/a/md/../x.pdf', '/home/a/md'),
        ('/home/a/md/Course/../../x.pdf', '/home/a/md'),
        ('/home/a/md2/x.pdf', '/home/a/md'),
        ('../x.pdf', '.'),
        ('/x.pdf', 'md'),
    ],
)
def test_paths_outside_the_storage_folder_are_refused(path, storage_path):
    with pytest.raises(OutsideStorageFolderError, match='x.pdf'):
        check_is_in_storage_folder(path, storage_path)


@pytest.mark.parametrize('system', ['Windows'], indirect=True)
def test_rules_of_windows_for_the_storage_folder(system):
    for storage_path in ('C:\\md', '\\\\?\\C:\\md', '\\\\server\\share\\md', 'md'):
        check_is_in_storage_folder(f'{storage_path}\\Course\\x.pdf', storage_path)
        for path in ('D:\\x.pdf', f'{storage_path}\\..\\x', f'{storage_path}\\x.txt:y', f'{storage_path}\\.. \\x'):
            with pytest.raises(OutsideStorageFolderError):
                check_is_in_storage_folder(path, storage_path)


def files_below(folder: Path) -> set[str]:
    return {path.relative_to(folder).as_posix() for path in folder.rglob('*') if path.is_file()}


def folder_activity(site, module_id, name, filepath):
    url = site.add_file(f'{module_id}/mod_folder/content/1/{module_id}.pdf', b'%PDF')
    module = {**resource_module(module_id, name, url, f'{module_id}.pdf', 4, 1), 'modname': 'folder'}
    module['contents'][0]['filepath'] = filepath
    return module


def test_sync_with_odd_names_writes_only_into_the_folder_of_each_course(tmp_path, fake_moodle):
    workdir = tmp_path / 'outer' / 'between' / 'moodle'
    workdir.mkdir(parents=True)
    modules = [folder_activity(fake_moodle, 600 + number, 'Folder', path) for number, path in enumerate(ODD_PATHS)]
    modules += [folder_activity(fake_moodle, 700 + number, name, '/') for number, name in enumerate(ODD_NAMES)]
    sections = [
        section(20 + number, name, [module])
        for number, (name, module) in enumerate(zip(ODD_NAMES, modules, strict=False))
    ]
    sections.append(section(11, 'Week 1', modules[len(sections) :]))
    fake_moodle.add_course(101, 'Linear Algebra', sections)
    fake_moodle.ws['mod_folder_get_folders_by_courses'] = {
        'folders': [
            {'id': module['id'], 'coursemodule': module['id'], 'course': 101, 'name': module['name']}
            for module in modules
        ]
    }
    config, opts = load_configured(workdir, fake_moodle)

    _, failed = sync(config, opts)
    first_downloads = len(fake_moodle.downloads)
    changes, _ = sync(config, opts)

    assert failed == []
    assert first_downloads == len(modules)
    assert changes == []
    assert len(fake_moodle.downloads) == first_downloads
    assert {path.split('/')[0] for path in files_below(tmp_path)} == {'outer'}
    pdfs = list(tmp_path.rglob('*.pdf'))
    assert len(pdfs) == len(modules)
    assert all(path.is_relative_to(workdir / 'Linear Algebra') for path in pdfs)


def test_name_that_a_website_sends_for_a_linked_file_stays_in_the_folder(tmp_path, workdir, fake_moodle):
    with HTTPServer(host='127.0.0.1') as website:
        website.expect_request('/get').respond_with_data(
            b'%PDF',
            content_type='application/pdf',
            headers={'Content-Disposition': 'attachment; filename="../../../sheet.pdf"'},
        )
        label = {'id': 501, 'name': 'Label', 'modname': 'label'}
        label['description'] = f'<a href="{website.url_for("/get")}">sheet</a>'
        fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [label])])
        options = dict.fromkeys(
            ['download_linked_files', 'download_descriptions', 'download_links_in_descriptions'], True
        )
        _, failed = sync(*load_configured(workdir, fake_moodle, **options))

    assert failed == []
    assert [path.parent for path in tmp_path.rglob('sheet.pdf')] == [workdir / 'Linear Algebra' / 'Week 1']


def two_files(site):
    modules = [
        resource_module(
            500 + n, f'File {n}', site.add_file(f'{n}/mod_resource/content/1/{n}.pdf', b'%PDF'), f'{n}.pdf', 4, 1
        )
        for n in (1, 2)
    ]
    site.add_course(101, 'Linear Algebra', [section(11, 'Week 1', modules)])


def test_a_file_outside_the_download_folder_fails_alone(tmp_path, workdir, fake_moodle, monkeypatch):
    two_files(fake_moodle)
    gen_path = Task.gen_path.__func__

    def lead_first_file_away(cls, storage_path, course, file):
        path = gen_path(cls, storage_path, course, file)
        return str(Path(storage_path) / '..' / 'other') if file.content_filename == '1.pdf' else path

    monkeypatch.setattr(Task, 'gen_path', classmethod(lead_first_file_away))

    _, [failed] = sync(*load_configured(workdir, fake_moodle))

    failure = classify_failed_download(failed.status.error)
    assert failed.file.content_filename == '1.pdf'
    assert failure.kind == DownloadFailureKind.OTHER
    assert 'is not inside the download folder' in failure.technical_text
    assert not (tmp_path / 'other').exists()
    assert (workdir / 'Linear Algebra' / 'Week 1' / '2.pdf').is_file()


def test_failed_file_is_named(tmp_path, workdir, fake_moodle, monkeypatch):
    two_files(fake_moodle)
    monkeypatch.setattr(Task, 'set_path', lambda task: task.create_target_file(str(tmp_path / task.filename)))

    _, failed = sync(*load_configured(workdir, fake_moodle))

    assert sorted(os.path.basename(str(task.status.error).split("'")[1]) for task in failed) == ['1.pdf', '2.pdf']
    assert list(tmp_path.glob('*.pdf')) == []


@pytest.mark.skipif(sys.platform == 'win32', reason='needs the right to create links')
def test_download_folder_and_course_folder_can_be_links(tmp_path, workdir, fake_moodle):
    two_files(fake_moodle)
    (tmp_path / 'drive').mkdir()
    (tmp_path / 'link').symlink_to(workdir)
    (workdir / 'Linear Algebra').symlink_to(tmp_path / 'drive')

    _, failed = sync(*load_configured(tmp_path / 'link', fake_moodle))

    assert failed == []
    assert files_below(tmp_path / 'drive') == {'Week 1/1.pdf', 'Week 1/2.pdf'}


def test_relative_download_folder(tmp_path, workdir, fake_moodle, monkeypatch):
    two_files(fake_moodle)
    (tmp_path / 'here').mkdir()
    monkeypatch.chdir(tmp_path / 'here')

    _, failed = sync(*load_configured(Path('..') / 'moodle', fake_moodle))

    assert failed == []
    assert (workdir / 'Linear Algebra' / 'Week 1' / '1.pdf').is_file()


@pytest.mark.parametrize('name', ['100% $HOME', '%(title)s', '$$ ${HOME} %%', '%HOME%'])
def test_yt_dlp_takes_the_name_of_a_folder_as_it_is(tmp_path, monkeypatch, name):
    from yt_dlp import YoutubeDL

    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    template = f'folder/{as_text_of_template(name)}/%(title)s.%(ext)s'

    with YoutubeDL({'outtmpl': template, 'quiet': True}) as ydl:
        path = ydl.prepare_filename({'id': '1', 'title': 'Lecture', 'ext': 'mp4'})

    assert Path(path) == Path('folder', name, 'Lecture.mp4')


@pytest.mark.parametrize('address', ['%2Fetc%2Fx.png', '/x.png'])
def test_address_in_a_page_that_is_no_relative_path_stays(address):
    assert _relative_target('', '', address, 'folder') is None


def test_relative_address_in_a_page_leads_to_a_file():
    assert _relative_target('', '', '../a%20b.png', os.path.join('x', 'y')) == os.path.join('x', 'a b.png')


@pytest.mark.skipif(sys.platform != 'win32', reason='only there a backslash separates folders')
@pytest.mark.parametrize('address', ['%5C%5Cserver%5Cshare%5Cx.png', 'D%3A%5Cx.png'])
def test_address_in_a_page_that_leads_to_another_drive_stays(address):
    assert _relative_target('', '', address, 'folder') is None
