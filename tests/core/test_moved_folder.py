"""A folder of Moodle-DL that was moved, renamed or copied goes on working, and no file is lost or changed."""

import contextlib
import json
import os
import shutil
import sqlite3
import sys
from dataclasses import replace
from pathlib import Path, PureWindowsPath

import pytest

from moodle_dl import path_identity
from moodle_dl.cli import moved_folder as cli_moved_folder
from moodle_dl.config import ConfigHelper
from moodle_dl.config_file import DamagedConfigError
from moodle_dl.core.archive import delete_old_files, forget_files, load_missing_files, load_old_files
from moodle_dl.core.folder_choice import FolderKind, choose_folder
from moodle_dl.core.login import check_password, log_out, save_checked_login
from moodle_dl.core.moved_folder import MoveKind, UnreadableDatabaseError, _address_of, find_move, follow
from moodle_dl.core.run_lock import run_lock
from moodle_dl.core.session import Session
from moodle_dl.downloader.local_links import LocalLinks
from tests.conftest import changed_files, load_configured, make_opts, run_cli, sync
from tests.fake_moodle import resource_module, section

COURSE = 'Linear Algebra'


def set_course(site, contents, moved=()):
    "@param moved: The names of the files that are in the second week"
    modules, moved_modules = [], []
    for number, (name, content) in enumerate(contents.items()):
        url = site.add_file(f'{number}/mod_resource/content/1/{name}', content)
        time_modified = 1_700_000_000 + len(content)
        modules_of_week = moved_modules if name in moved else modules
        modules_of_week.append(resource_module(500 + number, name, url, name, len(content), time_modified))
    site.ws['core_enrol_get_users_courses'] = []
    site.add_course(101, COURSE, [section(11, 'Week 1', modules), section(12, 'Week 2', moved_modules)])


@pytest.fixture
def contents():
    return {name: name.encode() * 5 for name in ('sheet1.pdf', 'sheet2.pdf', 'sheet3.pdf', 'sheet4.pdf')}


@pytest.fixture
def archive(workdir, fake_moodle, contents):
    set_course(fake_moodle, contents)
    sync(*load_configured(workdir, fake_moodle))
    return workdir


def open_session(folder: Path) -> Session:
    opts = make_opts(folder)
    session = Session(opts, ConfigHelper(opts))
    session.load_config()
    return session


def change_config(folder: Path, **values) -> None:
    path = folder / 'config.json'
    path.write_text(json.dumps({**json.loads(path.read_text(encoding='utf-8')), **values}), encoding='utf-8')


def execute(folder: Path, statement: str, *values) -> list[tuple]:
    with contextlib.closing(sqlite3.connect(folder / 'moodle_state.db')) as connection, connection:
        return connection.execute(statement, values).fetchall()


def saved_paths(folder: Path) -> set[str]:
    return {path for (path,) in execute(folder, "SELECT saved_to FROM files WHERE saved_to != ''")}


def content_of(folder: Path) -> dict[str, tuple[bytes, int]]:
    return {
        str(path.relative_to(folder)): (path.read_bytes(), path.stat().st_mtime_ns)
        for path in folder.rglob('*')
        if path.is_file()
    }


def follow_clear_move(folder: Path) -> Session:
    session = open_session(folder)
    with run_lock(session):
        move = find_move(session)
        assert move.kind is MoveKind.CLEAR
        follow(session, move)
        assert find_move(session) is None
    return session


def files_below(folder: Path) -> set[str]:
    return {str(path) for path in (folder / COURSE).rglob('*') if path.is_file()}


@pytest.mark.parametrize('new_place', ['renamed', 'other/place/moodle', 'moodle/moodle', '.'])
@pytest.mark.parametrize('has_whole_paths_in_settings', [False, True])
def test_moved_folder_goes_on(archive, tmp_path, fake_moodle, contents, new_place, has_whole_paths_in_settings):
    if has_whole_paths_in_settings:
        change_config(archive, download_path=str(archive), misc_files_path=str(archive))
    # In between, because the new place can lie in the old one, or around it.
    between = archive.rename(tmp_path / 'between')
    new = tmp_path / new_place
    if new_place == '.':
        for path in between.iterdir():
            path.rename(new / path.name)
        between.rmdir()
    else:
        new.parent.mkdir(parents=True, exist_ok=True)
        between.rename(new)

    session = follow_clear_move(new)

    assert saved_paths(new) == files_below(new)
    assert load_missing_files(session) == []
    config = json.loads((new / 'config.json').read_text(encoding='utf-8'))
    assert not {'download_path', 'misc_files_path'} & config.keys()
    changes, failed = sync(session.config, session.opts)
    assert (changed_files(changes), failed) == ([], [])

    contents['sheet1.pdf'] = b'a new version of the sheet'
    set_course(fake_moodle, contents)
    changes, failed = sync(session.config, session.opts)

    assert ([file.content_filename for file in changed_files(changes)], failed) == (['sheet1.pdf'], [])
    assert (new / COURSE / 'Week 1' / 'sheet1.pdf').read_bytes() == contents['sheet1.pdf']
    # With the old version beside it
    assert saved_paths(new) == files_below(new)
    assert len(files_below(new)) == 5
    if new_place != 'moodle/moodle':
        assert not (archive / COURSE).exists() or new == archive


@pytest.mark.parametrize('has_whole_paths_in_settings', [False, True])
def test_folder_that_was_moved_one_level_up_leaves_an_empty_one(archive, tmp_path, has_whole_paths_in_settings):
    if has_whole_paths_in_settings:
        change_config(archive, download_path=str(archive), misc_files_path=str(archive))
    for path in list(archive.iterdir()):
        path.rename(tmp_path / path.name)

    session = follow_clear_move(tmp_path)

    assert saved_paths(tmp_path) == files_below(tmp_path)
    assert load_missing_files(session) == []


@pytest.mark.parametrize('old_folder', ['E:\\Uni\\Moodle', '\\\\server\\home\\Moodle', '\\\\?\\E:\\Uni\\Moodle'])
def test_other_drive_letter_is_followed(archive, old_folder):
    for path in saved_paths(archive):
        old_path = str(PureWindowsPath(old_folder, *Path(path).relative_to(archive).parts))
        execute(archive, 'UPDATE files SET saved_to = ? WHERE saved_to = ?', old_path, path)
    change_config(archive, download_path=old_folder, misc_files_path=old_folder)

    session = follow_clear_move(archive)

    assert saved_paths(archive) == files_below(archive)
    assert load_missing_files(session) == []


def test_downloads_and_database_in_folders_of_their_own_are_followed(archive, tmp_path):
    (archive / 'state').mkdir()
    (archive / 'courses').mkdir()
    (archive / 'moodle_state.db').rename(archive / 'state' / 'moodle_state.db')
    (archive / COURSE).rename(archive / 'courses' / COURSE)
    change_config(archive, download_path=str(archive / 'courses'), misc_files_path=str(archive / 'state'))
    follow_clear_move(archive)
    new = archive.rename(tmp_path / 'new')

    session = open_session(new)
    move = find_move(session)
    follow(session, move)

    assert (move.old_folder, move.new_folder) == (str(archive), str(new))
    assert session.config.get_download_path() == str(new / 'courses')
    assert session.config.get_misc_files_path() == str(new / 'state')
    assert saved_paths(new / 'state') == files_below(new / 'courses')


def test_files_from_before_the_downloads_had_another_place_are_followed(archive, tmp_path):
    downloads = tmp_path / 'cloud'
    downloads.mkdir()
    change_config(archive, download_path=str(downloads), misc_files_path=str(archive))
    new = archive.rename(tmp_path / 'new')

    session = follow_clear_move(new)

    assert session.config.get_download_path() == str(downloads)
    assert session.config.get_misc_files_path() == str(new)
    assert saved_paths(new) == files_below(new)


def test_other_folder_for_new_downloads_is_no_move(archive, tmp_path):
    (tmp_path / 'other').mkdir()
    change_config(archive, download_path=str(tmp_path / 'other'))

    assert find_move(open_session(archive)) is None


def test_other_folder_for_the_database_is_no_move(archive, tmp_path):
    "Also while its drive is not connected and an old database is still here."
    change_config(archive, misc_files_path=str(tmp_path / 'not connected'))

    assert find_move(open_session(archive)) is None


def save_as_if_in(folder: Path, place: Path) -> None:
    "The entries name files in `place`, and older copies of them stay in the folder."
    shutil.copytree(folder / COURSE, place / COURSE)
    for path in saved_paths(folder):
        new_path = str(place / Path(path).relative_to(folder))
        execute(folder, 'UPDATE files SET saved_to = ? WHERE saved_to = ?', new_path, path)


@pytest.mark.parametrize('has_place_for_the_database', [False, True])
def test_drive_for_the_downloads_that_is_not_connected_is_no_move(archive, tmp_path, has_place_for_the_database):
    drive = tmp_path / 'drive'
    save_as_if_in(archive, drive / 'moodle')
    change_config(archive, download_path=str(drive / 'moodle'))
    if has_place_for_the_database:
        change_config(archive, misc_files_path=str(archive))
    before = content_of(archive)
    assert find_move(open_session(archive)) is None

    drive.rename(tmp_path / 'not connected')

    assert find_move(open_session(archive)) is None
    assert choose_folder(archive).old_place is None
    (tmp_path / 'not connected').rename(drive)
    assert find_move(open_session(archive)) is None
    assert content_of(archive) == before


@pytest.mark.parametrize('is_connected', [True, False])
@pytest.mark.parametrize(
    ('place_of_the_database', 'place_of_the_downloads'), [('m', 'm'), ('m', 'm/files'), ('misc', 'files')]
)
def test_database_from_before_the_setting_is_not_used(
    archive, tmp_path, is_connected, place_of_the_database, place_of_the_downloads
):
    drive = tmp_path / 'drive'
    save_as_if_in(archive, drive / place_of_the_downloads)
    shutil.rmtree(archive / COURSE)
    (drive / place_of_the_database).mkdir(exist_ok=True)
    shutil.copy(archive / 'moodle_state.db', drive / place_of_the_database)
    change_config(
        archive,
        misc_files_path=str(drive / place_of_the_database),
        download_path=str(drive / place_of_the_downloads),
    )
    if not is_connected:
        drive.rename(tmp_path / 'not connected')

    assert find_move(open_session(archive)) is None


def test_older_copies_beside_a_database_from_before_the_setting_are_no_move(archive, tmp_path):
    place = tmp_path / 'drive' / 'm'
    save_as_if_in(archive, place)
    shutil.copy(archive / 'moodle_state.db', place)
    change_config(archive, misc_files_path=str(place), download_path=str(place))

    assert find_move(open_session(archive)) is None


def test_copies_in_the_new_folder_for_downloads_are_no_move(archive, tmp_path):
    shutil.copytree(archive / COURSE, tmp_path / 'cloud' / COURSE)
    change_config(archive, download_path=str(tmp_path / 'cloud'))

    assert find_move(open_session(archive)) is None


def test_missing_database_stops_the_run_and_nothing_begins_anew(archive, tmp_path):
    "The files are somewhere else, so nothing here proves that the folder was moved."
    downloads = tmp_path / 'cloud'
    save_as_if_in(archive, downloads)
    shutil.rmtree(archive / COURSE)
    change_config(archive, download_path=str(downloads), misc_files_path=str(archive))
    new = archive.rename(tmp_path / 'new')
    files, config = files_below(downloads), (new / 'config.json').read_bytes()

    result = run_cli('--path', str(new))

    assert result.returncode == 1
    assert not archive.exists()
    assert files_below(downloads) == files
    assert (new / 'config.json').read_bytes() == config


def test_deleted_files_are_no_move(archive):
    shutil.rmtree(archive / COURSE)

    session = open_session(archive)

    assert find_move(session) is None
    assert len(changed_files(load_missing_files(session))) == 4


@pytest.mark.skipif(sys.platform == 'win32', reason='needs rights for a link there')
def test_another_way_to_the_same_folder_is_no_move(archive, tmp_path):
    change_config(archive, download_path=str(archive), misc_files_path=str(archive))
    (tmp_path / 'link').symlink_to(archive, target_is_directory=True)

    assert find_move(open_session(tmp_path / 'link')) is None


def test_file_that_is_gone_is_missing_in_the_new_folder(archive, tmp_path):
    (archive / COURSE / 'Week 1' / 'sheet1.pdf').unlink()
    new = archive.rename(tmp_path / 'new')

    session = follow_clear_move(new)

    assert [file.content_filename for file in changed_files(load_missing_files(session))] == ['sheet1.pdf']
    assert str(new / COURSE / 'Week 1' / 'sheet1.pdf') in saved_paths(new)


def test_file_of_another_entry_is_not_taken(archive, tmp_path):
    "After the move, an older version has already saved a file under the same name."
    new = archive.rename(tmp_path / 'new')
    path = COURSE + '/Week 1/sheet1.pdf'
    execute(
        new,
        'INSERT INTO files SELECT 99, '
        + ', '.join(name for (_, name, *_) in execute(new, 'PRAGMA table_info(files)') if name != 'file_id')
        + " FROM files WHERE content_filename = 'sheet1.pdf'",
    )
    execute(new, 'UPDATE files SET saved_to = ? WHERE file_id = 99', str(new / path))

    follow_clear_move(new)

    paths = execute(new, "SELECT saved_to FROM files WHERE content_filename = 'sheet1.pdf'")
    assert sorted(paths) == [(str(new / path),), (str((new / path).with_name('sheet1_01.pdf')),)]


def test_two_old_folders_do_not_give_two_entries_one_path(archive, tmp_path):
    "An outdated entry of an even older folder comes first in the database."
    current = str(archive / COURSE / 'Week 1' / 'sheet1.pdf')
    execute(
        archive,
        'INSERT INTO files SELECT -1, '
        + ', '.join(name for (_, name, *_) in execute(archive, 'PRAGMA table_info(files)') if name != 'file_id')
        + " FROM files WHERE content_filename = 'sheet1.pdf'",
    )
    oldest = str(tmp_path / 'oldest' / COURSE / 'Week 1' / 'sheet1.pdf')
    execute(archive, 'UPDATE files SET saved_to = ?, modified = 1 WHERE file_id = -1', oldest)
    new = archive.rename(tmp_path / 'new')
    session = open_session(new)

    follow(session, find_move(session))

    paths = dict(execute(new, "SELECT modified, saved_to FROM files WHERE content_filename = 'sheet1.pdf'"))
    new_path = Path(current.replace(str(archive), str(new)))
    assert paths == {1: str(new_path.with_name('sheet1_01.pdf')), 0: str(new_path)}


# --- Unclear moves ---


@pytest.mark.parametrize('has_whole_paths_in_settings', [False, True])
def test_copy_never_changes_the_first_folder(archive, tmp_path, fake_moodle, contents, has_whole_paths_in_settings):
    if has_whole_paths_in_settings:
        change_config(archive, download_path=str(archive), misc_files_path=str(archive))
    copy = Path(shutil.copytree(archive, tmp_path / 'copy'))
    before, before_in_copy = content_of(archive), content_of(copy)
    session = open_session(copy)

    with run_lock(session):
        move = find_move(session)

    assert move.kind is MoveKind.TWO_PLACES
    assert not move.can_wait
    assert (move.old_folder, move.new_folder) == (str(archive), str(copy))
    assert content_of(copy) == before_in_copy

    follow(session, move)
    contents['sheet1.pdf'] = b'a new version of the sheet'
    set_course(fake_moodle, contents)
    _, failed = sync(session.config, session.opts)

    assert failed == []
    assert content_of(archive) == before
    assert saved_paths(copy) == files_below(copy)
    assert find_move(open_session(archive)) is None


@pytest.mark.parametrize('has_whole_paths_in_settings', [False, True])
def test_files_that_are_missing_in_a_copy_never_lead_to_the_first_folder(
    archive, tmp_path, fake_moodle, contents, has_whole_paths_in_settings
):
    if has_whole_paths_in_settings:
        change_config(archive, download_path=str(archive), misc_files_path=str(archive))
    copy = Path(shutil.copytree(archive, tmp_path / 'copy'))
    for name in ('sheet1.pdf', 'sheet2.pdf'):
        (copy / COURSE / 'Week 1' / name).unlink()
    before = content_of(archive)
    session = open_session(copy)

    follow(session, find_move(session))

    assert {Path(path).name for path in saved_paths(copy) - files_below(copy)} == {'sheet1.pdf', 'sheet2.pdf'}
    assert all(Path(path).is_relative_to(copy) for path in saved_paths(copy))
    assert find_move(session) is None
    # The first one changes on Moodle, the second one moves.
    contents['sheet1.pdf'] = b'a new version of the sheet'
    set_course(fake_moodle, contents, moved=['sheet2.pdf'])
    _, failed = sync(session.config, session.opts)
    assert failed == []
    assert content_of(archive) == before


def test_missing_file_of_a_copy_does_not_get_the_path_of_another_entry(archive, tmp_path):
    copy = Path(shutil.copytree(archive, tmp_path / 'copy'))
    path = copy / COURSE / 'Week 1' / 'sheet1.pdf'
    execute(copy, "UPDATE files SET saved_to = ? WHERE content_filename = 'sheet2.pdf'", str(path))
    session = open_session(copy)

    follow(session, find_move(session))

    [(new_path,)] = execute(copy, "SELECT saved_to FROM files WHERE content_filename = 'sheet1.pdf'")
    assert new_path == str(path.with_name('sheet1_01.pdf'))


@pytest.mark.parametrize('has_whole_paths_in_settings', [False, True])
def test_copy_around_the_first_folder_is_in_two_places(archive, tmp_path, has_whole_paths_in_settings):
    if has_whole_paths_in_settings:
        change_config(archive, download_path=str(archive), misc_files_path=str(archive))
    shutil.copytree(archive, tmp_path, dirs_exist_ok=True)
    before = content_of(archive)
    session = open_session(tmp_path)

    move = find_move(session)
    follow(session, move)

    assert (move.kind, move.old_folder) == (MoveKind.TWO_PLACES, str(archive))
    assert saved_paths(tmp_path) == files_below(tmp_path)
    assert content_of(archive) == before


@pytest.mark.parametrize('has_whole_paths_in_settings', [False, True])
def test_nothing_is_deleted_before_the_answer(archive, tmp_path, fake_moodle, contents, has_whole_paths_in_settings):
    if has_whole_paths_in_settings:
        change_config(archive, download_path=str(archive), misc_files_path=str(archive))
    contents['sheet1.pdf'] = b'a new version of the sheet'
    set_course(fake_moodle, contents)
    sync(*load_configured(archive, fake_moodle))
    copy = Path(shutil.copytree(archive, tmp_path / 'copy'))
    before = content_of(archive)
    session = open_session(copy)
    [old_file] = changed_files(load_old_files(session))
    before_in_copy = files_below(copy)

    assert delete_old_files(session, [old_file]) == (0, 0, 1)
    assert content_of(archive) == before
    assert files_below(copy) == before_in_copy

    follow(session, find_move(session))

    assert delete_old_files(session, changed_files(load_old_files(session))) == (1, 1, 0)
    assert content_of(archive) == before
    assert len(files_below(copy)) == 4


def test_part_of_a_folder_is_unclear_until_the_rest_is_here(archive, tmp_path):
    new = archive.rename(tmp_path / 'new')
    rest = tmp_path / 'rest'
    rest.mkdir()
    names = ('sheet2.pdf', 'sheet3.pdf', 'sheet4.pdf')
    for name in names:
        (new / COURSE / 'Week 1' / name).rename(rest / name)
    paths_before = saved_paths(new)

    move = find_move(open_session(new))

    assert (move.kind, move.found_files, move.listed_files) == (MoveKind.FEW_FILES, 1, 4)
    assert move.can_wait
    assert saved_paths(new) == paths_before

    for name in names:
        (rest / name).rename(new / COURSE / 'Week 1' / name)
    follow_clear_move(new)
    assert saved_paths(new) == files_below(new)


def test_after_the_answer_the_rest_is_missing_and_not_asked_again(archive, tmp_path):
    new = archive.rename(tmp_path / 'new')
    for name in ('sheet2.pdf', 'sheet3.pdf', 'sheet4.pdf'):
        (new / COURSE / 'Week 1' / name).unlink()
    session = open_session(new)

    follow(session, find_move(session))

    assert find_move(session) is None
    assert len(changed_files(load_missing_files(session))) == 3


def save_new_version(folder: Path, site, contents) -> None:
    contents['sheet4.pdf'] = b'a second version of the sheet'
    set_course(site, contents)
    sync(*load_configured(folder, site))


def copy_only(names: set[str], folder: Path, copy: Path) -> Path:
    return Path(shutil.copytree(folder, copy, ignore=lambda _, found: {n for n in found if n[-4:] == '.pdf'} - names))


def assert_that_later_runs_leave_alone(first_folder: Path, session: Session, site, contents) -> None:
    before = content_of(first_folder)
    delete_old_files(session, changed_files(load_old_files(session)))
    contents['sheet4.pdf'] = b'an even newer version of the sheet'
    set_course(site, contents)
    _, failed = sync(session.config, session.opts)
    assert failed == []
    assert content_of(first_folder) == before


@pytest.mark.parametrize(
    ('names', 'kind'),
    [({'sheet1.pdf'}, MoveKind.FEW_FILES), ({'sheet1.pdf', 'sheet2.pdf', 'sheet3.pdf'}, MoveKind.CLEAR)],
)
@pytest.mark.parametrize('has_whole_paths_in_settings', [False, True])
def test_copy_with_some_files_leaves_a_drive_alone_that_comes_back(
    archive, tmp_path, fake_moodle, contents, has_whole_paths_in_settings, names, kind
):
    if has_whole_paths_in_settings:
        change_config(archive, download_path=str(archive), misc_files_path=str(archive))
    save_new_version(archive, fake_moodle, contents)
    copy = copy_only(names, archive, tmp_path / 'copy')
    archive.rename(tmp_path / 'not connected')
    session = open_session(copy)
    move = find_move(session)
    assert move.kind is kind

    follow(session, move)
    (tmp_path / 'not connected').rename(archive)

    assert all(Path(path).is_relative_to(copy) for path in saved_paths(copy))
    assert_that_later_runs_leave_alone(archive, session, fake_moodle, contents)


@pytest.mark.parametrize('folder_of_downloads', ['', 'courses'])
@pytest.mark.parametrize('names', [{'sheet1.pdf'}, {'sheet1.pdf', 'sheet2.pdf', 'sheet3.pdf'}])
def test_folder_whose_files_were_moved_in_part_is_in_two_places_if_it_is_still_used(
    archive, tmp_path, fake_moodle, contents, names, folder_of_downloads
):
    if folder_of_downloads:
        (archive / folder_of_downloads).mkdir()
        (archive / COURSE).rename(archive / folder_of_downloads / COURSE)
        change_config(archive, download_path=str(archive / folder_of_downloads), misc_files_path=str(archive))
        follow_clear_move(archive)
    save_new_version(archive, fake_moodle, contents)
    copy = copy_only(names, archive, tmp_path / 'copy')
    for name in names:
        (archive / folder_of_downloads / COURSE / 'Week 1' / name).unlink()
    session = open_session(copy)

    move = find_move(session)

    assert (move.kind, move.can_wait, move.old_folder) == (MoveKind.TWO_PLACES, False, str(archive))
    follow(session, move)
    assert_that_later_runs_leave_alone(archive, session, fake_moodle, contents)


def test_old_files_outside_of_this_folder_stay_if_the_user_does_not_want_to_decide(
    archive, tmp_path, fake_moodle, contents
):
    save_new_version(archive, fake_moodle, contents)
    new = copy_only({'sheet1.pdf'}, archive, tmp_path / 'new')
    (archive / 'config.json').unlink()
    (archive / COURSE / 'Week 1' / 'sheet1.pdf').unlink()
    before = content_of(archive)
    session = open_session(new)
    assert find_move(session).can_wait

    assert delete_old_files(session, changed_files(load_old_files(session))) == (0, 0, 1)

    assert content_of(archive) == before


def test_nothing_is_forgotten_in_the_database_of_the_first_folder(archive, tmp_path):
    change_config(archive, download_path=str(archive), misc_files_path=str(archive))
    (archive / COURSE / 'Week 1' / 'sheet1.pdf').unlink()
    copy = Path(shutil.copytree(archive, tmp_path / 'copy'))
    session = open_session(copy)
    [missing_file] = changed_files(load_missing_files(session))
    before = content_of(archive)

    forget_files(session, [missing_file])

    assert content_of(archive) == before


def test_old_files_can_be_deleted_if_the_user_does_not_want_to_decide_about_few_files(
    archive, tmp_path, fake_moodle, contents
):
    contents['sheet1.pdf'] = b'a new version of the sheet'
    set_course(fake_moodle, contents)
    sync(*load_configured(archive, fake_moodle))
    new = archive.rename(tmp_path / 'new')
    for name in ('sheet2.pdf', 'sheet3.pdf', 'sheet4.pdf'):
        (new / COURSE / 'Week 1' / name).unlink()
    old_path = str(new / COURSE / 'Week 1' / 'sheet1_old.pdf')
    execute(new, 'UPDATE files SET saved_to = ? WHERE modified = 1', old_path)
    session = open_session(new)
    assert find_move(session).can_wait

    assert delete_old_files(session, changed_files(load_old_files(session))) == (1, 1, 0)


@pytest.mark.parametrize('has_whole_paths_in_settings', [False, True])
def test_copy_on_a_drive_without_file_ids_is_in_two_places(archive, tmp_path, monkeypatch, has_whole_paths_in_settings):
    if has_whole_paths_in_settings:
        change_config(archive, download_path=str(archive), misc_files_path=str(archive))
    monkeypatch.setattr(path_identity, 'find_file_id', lambda _path: None)
    assert find_move(open_session(archive)) is None
    copy = Path(shutil.copytree(archive, tmp_path / 'copy'))
    session = open_session(copy)

    move = find_move(session)
    follow(session, move)

    assert move.kind is MoveKind.TWO_PLACES
    assert saved_paths(copy) == files_below(copy)
    assert find_move(session) is None


def test_downloads_in_a_folder_inside_are_followed_again_and_again(archive, tmp_path):
    (archive / 'courses').mkdir()
    (archive / COURSE).rename(archive / 'courses' / COURSE)
    change_config(archive, download_path=str(archive / 'courses'), misc_files_path=str(archive))
    follow_clear_move(archive)
    folder = archive
    for name in ('second', 'third'):
        folder = folder.rename(tmp_path / name)
        follow_clear_move(folder)
        assert saved_paths(folder) == files_below(folder / 'courses')
    copy = Path(shutil.copytree(folder, tmp_path / 'copy'))

    assert find_move(open_session(copy)).kind is MoveKind.TWO_PLACES


def log_in_with_another_account(session: Session) -> bool:
    account = check_password(session, session.config.get_moodle_URL(), 'student', 'correct horse')
    save_checked_login(session, replace(account, user_id=account.user_id + 1))
    return True


@pytest.mark.parametrize('change_login', [log_out, log_in_with_another_account])
def test_login_of_a_copy_leaves_the_first_folder_alone(archive, tmp_path, change_login):
    change_config(archive, download_path=str(archive), misc_files_path=str(archive), userid=7, token='old')
    domain = json.loads((archive / 'config.json').read_text(encoding='utf-8'))['moodle_domain'].split(':')[0]
    line = f'{domain}\tFALSE\t/\tFALSE\t4102444800\tMoodleSession\tabc\n'
    (archive / 'Cookies.txt').write_text(f'# Netscape HTTP Cookie File\n{line}', encoding='utf-8')
    copy = Path(shutil.copytree(archive, tmp_path / 'copy'))
    before = content_of(archive)

    assert change_login(open_session(copy))

    assert content_of(archive) == before
    assert open_session(copy).config.get_property_or('token') != 'old'
    cookies = copy / 'Cookies.txt'
    assert not cookies.exists() or 'MoodleSession' not in cookies.read_text(encoding='utf-8')


DAMAGED = b'no database' * 1000


def copy_with_a_damaged_database(archive: Path, copy: Path, content: bytes = DAMAGED) -> Path:
    "Its settings still name the first folder."
    change_config(archive, download_path=str(archive), misc_files_path=str(archive))
    shutil.copytree(archive, copy)
    (copy / 'moodle_state.db').write_bytes(content)
    return copy


@pytest.mark.parametrize('content', [DAMAGED, b''], ids=['damaged', 'empty'])
def test_run_in_a_copy_with_a_damaged_database_leaves_the_first_folder_alone(
    archive, tmp_path, fake_moodle, contents, messenger, content
):
    change_config(archive, ntfy={'topic': 'x', 'server': messenger.url, 'send_error_msg': True})
    copy = copy_with_a_damaged_database(archive, tmp_path / 'copy', content)
    set_course(fake_moodle, {**contents, 'sheet1.pdf': b'a newer version', 'sheet5.pdf': b'new'})
    before = content_of(archive)

    result = run_cli('--path', str(copy))

    assert content_of(archive) == before
    assert result.returncode == 1
    assert f'The database in {copy} can not be read' in result.stdout + result.stderr
    assert 'can not be read' in str(messenger.received)


def test_logout_in_a_copy_with_a_damaged_database_leaves_the_first_folder_alone(archive, tmp_path):
    domain = json.loads((archive / 'config.json').read_text(encoding='utf-8'))['moodle_domain'].split(':')[0]
    line = f'{domain}\tFALSE\t/\tFALSE\t4102444800\tMoodleSession\tabc\n'
    (archive / 'Cookies.txt').write_text(line, encoding='utf-8')
    copy = copy_with_a_damaged_database(archive, tmp_path / 'copy')
    before = content_of(archive)

    assert log_out(open_session(copy))

    assert content_of(archive) == before
    assert 'MoodleSession' not in (copy / 'Cookies.txt').read_text(encoding='utf-8')


def test_locked_database_of_a_copy_does_not_lead_to_the_first_folder(archive, tmp_path, monkeypatch):
    change_config(archive, misc_files_path=str(archive))
    copy = Path(shutil.copytree(archive, tmp_path / 'copy'))
    connect = sqlite3.connect
    monkeypatch.setattr(sqlite3, 'connect', lambda *args, **options: connect(*args, **(options | {'timeout': 0.1})))

    with contextlib.closing(sqlite3.connect(copy / 'moodle_state.db')) as other_program:
        other_program.execute('BEGIN EXCLUSIVE')
        with pytest.raises(UnreadableDatabaseError):
            find_move(open_session(copy))


@pytest.mark.parametrize('has_whole_paths_in_settings', [False, True])
def test_damaged_database_of_a_folder_in_its_place_is_reported_by_the_run(archive, has_whole_paths_in_settings):
    if has_whole_paths_in_settings:
        change_config(archive, download_path=str(archive), misc_files_path=str(archive))
    (archive / 'moodle_state.db').write_bytes(DAMAGED)

    result = run_cli('--path', str(archive))

    assert result.returncode == 1
    assert 'Could not open the database: file is not a database' in result.stdout + result.stderr


def test_new_place_for_the_database_helps_if_the_old_one_is_damaged(archive, tmp_path):
    (archive / 'moodle_state.db').write_bytes(DAMAGED)
    place = tmp_path / 'database'
    place.mkdir()
    change_config(archive, misc_files_path=str(place))

    result = run_cli('--path', str(archive))

    assert result.returncode == 0, result.stdout + result.stderr
    assert len(saved_paths(place)) == 4


def ask_with_a_log(folder: Path) -> None:
    opts = make_opts(folder)
    opts.log_responses = True
    session = Session(opts, ConfigHelper(opts))
    session.load_config()
    session = Session(opts, session.config)
    check_password(session, session.config.get_moodle_URL(), 'student', 'correct horse')


def test_log_of_the_answers_in_a_copy_leaves_the_first_folder_alone(archive, tmp_path):
    change_config(archive, misc_files_path=str(archive))
    (archive / 'responses.log').write_text('of the first folder', encoding='utf-8')
    copy = Path(shutil.copytree(archive, tmp_path / 'copy'))
    before = content_of(archive)

    ask_with_a_log(copy)

    assert content_of(archive) == before
    assert 'core_webservice_get_site_info' in (copy / 'responses.log').read_text(encoding='utf-8')


def test_log_of_the_answers_stays_in_the_folder_of_the_setting(archive, tmp_path):
    place = tmp_path / 'database'
    place.mkdir()
    (archive / 'moodle_state.db').rename(place / 'moodle_state.db')
    change_config(archive, misc_files_path=str(place))

    ask_with_a_log(archive)

    assert (place / 'responses.log').is_file()
    assert not (archive / 'responses.log').exists()


# --- Safety ---


@pytest.mark.parametrize('has_whole_paths_in_settings', [False, True])
def test_crash_in_the_middle_changes_all_paths_or_none(archive, tmp_path, has_whole_paths_in_settings):
    if has_whole_paths_in_settings:
        change_config(archive, download_path=str(archive), misc_files_path=str(archive))
    execute(archive, 'INSERT INTO moves_with_outdated_links (old_path, new_path) VALUES (?, ?)', 'a', 'b')
    new = archive.rename(tmp_path / 'new')
    paths_before = saved_paths(new)
    # The rows of the files are changed before the moves.
    crash = 'import os\nfrom moodle_dl.core.moved_folder import Move\nMove.relocate = lambda *_: os._exit(7)\n'

    assert run_cli('--path', str(new), prepare=crash).returncode == 7

    assert saved_paths(new) == paths_before
    follow_clear_move(new)
    assert saved_paths(new) == files_below(new)


def test_older_version_can_read_the_database_afterwards(archive, tmp_path):
    def shape(folder):
        return (
            execute(folder, 'PRAGMA user_version'),
            execute(folder, "SELECT name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"),
            execute(folder, 'SELECT * FROM files'),
        )

    # Opening it creates what is missing.
    open_session(archive).open_database()
    version, tables, rows = shape(archive)
    new = archive.rename(tmp_path / 'new')

    follow_clear_move(new)

    old, moved = str(archive), str(new)
    expected = [tuple(value.replace(old, moved) if isinstance(value, str) else value for value in row) for row in rows]
    assert shape(new) == (version, tables, expected)


def test_database_of_an_older_version_is_followed(archive, tmp_path):
    "Without the columns that came later. Opening it brings it to the current version."
    columns = [name for (_, name, *_) in execute(archive, 'PRAGMA table_info(files)')]
    later = ('file_id', 'section_id', 'parent_section_name', 'old_file_id', 'moved', 'hash')
    kept = ', '.join(name for name in columns if name not in later)
    # A gap in the numbers of the rows
    execute(archive, "DELETE FROM files WHERE content_filename = 'sheet2.pdf'")
    execute(archive, f'CREATE TABLE older AS SELECT {kept} FROM files')
    execute(archive, 'DROP TABLE files')
    execute(archive, 'ALTER TABLE older RENAME TO files')
    execute(archive, 'PRAGMA user_version = 0')
    # As the oldest version had it: notified is the last column.
    (archive / COURSE / 'Week 1' / 'sheet2.pdf').unlink()
    new = archive.rename(tmp_path / 'new')

    follow_clear_move(new)

    assert saved_paths(new) == files_below(new)


def test_links_between_pages_work_after_a_move(archive, tmp_path, fake_moodle):
    "A page whose file moved in Moodle before the folder was moved"
    old_target = archive / COURSE / 'Week 0' / 'sheet1.pdf'
    target = archive / COURSE / 'Week 1' / 'sheet1.pdf'
    page = archive / COURSE / 'Week 1' / 'Notes.html'
    page.write_text('<a href="../Week%200/sheet1.pdf">Sheet</a>', encoding='utf-8')
    execute(
        archive, "UPDATE files SET saved_to = ?, content_type = 'html' WHERE content_filename = 'sheet4.pdf'", str(page)
    )
    execute(
        archive,
        'INSERT INTO moves_with_outdated_links (old_path, new_path) VALUES (?, ?)',
        str(old_target),
        str(target),
    )
    new = archive.rename(tmp_path / 'new')

    session = follow_clear_move(new)
    LocalLinks(session.open_database()).update_documents()

    assert (new / page.relative_to(archive)).read_text(encoding='utf-8') == '<a href="sheet1.pdf">Sheet</a>'


def test_files_of_a_relative_path_get_their_whole_path_without_a_word(archive, tmp_path, monkeypatch):
    for path in saved_paths(archive):
        relative_path = os.path.relpath(path, archive)
        execute(archive, 'UPDATE files SET saved_to = ? WHERE saved_to = ?', relative_path, path)
    with monkeypatch.context() as patch:
        patch.chdir(archive)
        assert find_move(open_session(Path('.'))) is None
    session = open_session(archive)

    move = find_move(session)
    follow(session, move)

    assert (move.kind, move.is_another_place) == (MoveKind.CLEAR, False)
    assert saved_paths(archive) == files_below(archive)


# --- Command line ---


def test_cron_follows_a_clear_move(archive, tmp_path):
    new = archive.rename(tmp_path / 'new')

    result = run_cli('--path', str(new))

    assert result.returncode == 0, result.stderr
    assert 'Moodle-DL has adjusted to that' in result.stdout + result.stderr
    assert saved_paths(new) == files_below(new)


def test_cron_stops_if_the_files_are_in_two_places(archive, tmp_path):
    copy = Path(shutil.copytree(archive, tmp_path / 'copy'))
    before, before_in_copy = content_of(archive), content_of(copy)

    result = run_cli('--path', str(copy))

    assert result.returncode == 1
    assert 'Your files are in two places' in result.stdout + result.stderr
    after = content_of(copy)
    after.pop('MoodleDL.log', None)
    before_in_copy.pop('MoodleDL.log', None)
    assert after == before_in_copy
    assert content_of(archive) == before


def test_cron_goes_on_if_only_few_files_are_here(archive, tmp_path):
    new = archive.rename(tmp_path / 'new')
    for name in ('sheet2.pdf', 'sheet3.pdf', 'sheet4.pdf'):
        (new / COURSE / 'Week 1' / name).unlink()
    paths_before = saved_paths(new)

    result = run_cli('--path', str(new))

    assert result.returncode == 0, result.stderr
    assert 'finds 1 of 4 files here' in result.stdout + result.stderr
    assert saved_paths(new) == paths_before


def test_paths_do_not_change_while_another_run_works(archive, tmp_path):
    change_config(archive, misc_files_path=str(archive))
    new = archive.rename(tmp_path / 'new')
    paths_before = saved_paths(new)

    with run_lock(open_session(new)):
        result = run_cli('--path', str(new))

    assert result.returncode == 1
    assert 'already running' in result.stdout + result.stderr
    assert saved_paths(new) == paths_before


@pytest.mark.parametrize('is_yes', [True, False])
def test_command_line_asks_in_a_terminal(archive, tmp_path, monkeypatch, is_yes):
    copy = Path(shutil.copytree(archive, tmp_path / 'copy'))
    paths_before = saved_paths(copy)
    monkeypatch.setattr(cli_moved_folder, '_can_ask', lambda: True)
    monkeypatch.setattr(cli_moved_folder.Cutie, 'prompt_yes_or_no', lambda _question: is_yes)

    with contextlib.nullcontext() if is_yes else pytest.raises(cli_moved_folder.UnclearFolderError):
        cli_moved_folder.follow_moved_folder(open_session(copy))

    assert saved_paths(copy) == (files_below(copy) if is_yes else paths_before)


def test_an_answer_does_not_count_for_folders_that_another_program_has_chosen_meanwhile(archive, tmp_path, monkeypatch):
    change_config(archive, download_path=str(archive), misc_files_path=str(archive))
    copy = Path(shutil.copytree(archive, tmp_path / 'copy'))
    paths_before = saved_paths(copy)
    answers = iter([True, False])

    def answer(_question):
        change_config(copy, download_path=str(tmp_path / 'elsewhere'))
        return next(answers)

    monkeypatch.setattr(cli_moved_folder, '_can_ask', lambda: True)
    monkeypatch.setattr(cli_moved_folder.Cutie, 'prompt_yes_or_no', answer)

    with pytest.raises(cli_moved_folder.UnclearFolderError):
        cli_moved_folder.follow_moved_folder(open_session(copy))

    assert json.loads((copy / 'config.json').read_text(encoding='utf-8'))['download_path'] == str(
        tmp_path / 'elsewhere'
    )
    assert saved_paths(copy) == paths_before


# --- The choice of the folder ---


def test_choice_names_the_old_place_and_changes_nothing(archive, tmp_path):
    change_config(archive, misc_files_path=str(archive))
    new = archive.rename(tmp_path / 'new')
    before = content_of(new)

    choice = choose_folder(new)

    assert (choice.kind, choice.old_place) == (FolderKind.IN_USE, str(archive))
    assert content_of(new) == before
    follow_clear_move(new)
    assert choose_folder(new).old_place is None


def test_course_in_a_moved_folder_leads_to_the_folder_around_it(archive, tmp_path):
    change_config(archive, misc_files_path=str(archive))
    new = archive.rename(tmp_path / 'new')

    choice = choose_folder(new / COURSE)

    assert (choice.path, choice.kind) == (new, FolderKind.IN_USE_AROUND_THE_CHOSEN)


def test_database_on_a_network_drive_of_windows_has_an_address_that_sqlite_knows():
    assert _address_of(PureWindowsPath(r'\\server\share\moodle_state.db')) == 'file:////server/share/moodle_state.db'


def test_following_a_folder_replaces_no_damaged_file_also_after_the_user_has_heard_of_it(archive, tmp_path):
    new = archive.rename(tmp_path / 'new')
    session = open_session(new)
    move = replace(find_move(session), has_old_settings=True)
    (new / 'config.json').write_bytes(b'{,')
    with pytest.raises(DamagedConfigError) as error:
        session.config.set_property('language', 'en')
    error.value.is_known_to_the_user = True

    with pytest.raises(DamagedConfigError):
        follow(session, move)

    assert (new / 'config.json').read_bytes() == b'{,'
