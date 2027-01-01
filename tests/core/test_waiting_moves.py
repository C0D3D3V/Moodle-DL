"""
A file moves on disk only if it is surely the one of the entry. In doubt, file and entry stay, and the next sync tries
again.
"""

import contextlib
import logging
import os
import shutil
import sqlite3
from pathlib import Path

import pytest

from moodle_dl.database import StateRecorder
from tests.conftest import changed_files, load_configured, run_cli, sync
from tests.core.test_moved_files import (
    assert_next_syncs_do_nothing,
    fetch_changes,
    files_on_disk,
    pending_notifications,
)
from tests.core.test_renamed_activities import (
    OPTIONS,
    Course,
    assert_entries_fit_the_disk,
    assert_rename_moves_all,
)
from tests.fake_forum import KILL

needs_rights = pytest.mark.skipif(
    os.name == 'nt' or getattr(os, 'geteuid', lambda: 0)() == 0, reason='Only the rights of other systems, not for root'
)
needs_links = pytest.mark.skipif(os.name == 'nt', reason='Links need a special right on Windows')


@pytest.fixture
def course(fake_moodle):
    return Course(fake_moodle)


@pytest.fixture
def configured(workdir, fake_moodle):
    return load_configured(workdir, fake_moodle, **OPTIONS)


def paths_of_entries(configured):
    entries = changed_files(StateRecorder(*configured).get_stored_files())
    return sorted((entry.content_filename, entry.module_name, entry.section_name, entry.saved_to) for entry in entries)


@contextlib.contextmanager
def without_folder(folder, leave):
    "@param leave: Gets the free path and puts there what is left without the drive"
    away = folder.with_name('away')
    folder.rename(away)
    leave(folder)
    yield
    if folder.is_symlink():
        folder.unlink()
    elif folder.exists():
        shutil.rmtree(folder)
    away.rename(folder)


@contextlib.contextmanager
def without_rights(folder):
    folder.chmod(0)
    yield
    folder.chmod(0o755)


def leave_nothing(_folder):
    pass


def leave_dead_link(folder):
    folder.symlink_to(folder.with_name('not there'), target_is_directory=True)


def leave_link_to_empty_folder(folder):
    target = folder.parents[1] / 'mount'
    target.mkdir()
    folder.symlink_to(target, target_is_directory=True)


OUT_OF_REACH = [
    pytest.param(lambda root: without_folder(root, leave_nothing), id='no folder of the course'),
    pytest.param(lambda root: without_folder(root, Path.mkdir), id='empty mount point'),
    pytest.param(lambda root: without_folder(root, leave_dead_link), id='dead link', marks=needs_links),
    pytest.param(
        lambda root: without_folder(root / 'Week 1', leave_dead_link), id='dead link inside', marks=needs_links
    ),
    pytest.param(
        lambda root: without_folder(root / 'Week 1', leave_link_to_empty_folder),
        id='link to an empty mount point',
        marks=needs_links,
    ),
    pytest.param(lambda root: without_rights(root / 'Week 1' / 'Essay'), id='no rights', marks=needs_rights),
    pytest.param(lambda root: without_rights(root), id='no rights for the course', marks=needs_rights),
]


@pytest.mark.parametrize('out_of_reach', OUT_OF_REACH)
@pytest.mark.parametrize(('name', 'week'), [('Renamed', 'Week 1'), ('Essay', 'Week 2'), ('Renamed', 'Week 2')])
def test_files_that_can_not_be_reached_move_when_they_are_back(
    configured, fake_moodle, course, workdir, caplog, out_of_reach, name, week
):
    course.add(502, course.folder)
    sync(*configured)
    pdfs = {Path(path).name for path in files_on_disk(workdir) if path.endswith('.pdf')}
    before = [entry for entry in paths_of_entries(configured) if entry[0] in pdfs]
    downloads = len(fake_moodle.downloads)
    caplog.set_level(logging.INFO)

    with out_of_reach(workdir / 'Linear Algebra'):
        course.rename(502, name, week)
        for _ in range(2):
            # The intro is a new text after a move to another section, and it can not be saved without rights.
            sync(*configured)
            assert [entry for entry in paths_of_entries(configured) if entry[0] in pdfs] == before
        assert 'as soon as they are back' in caplog.text or 'can not be found now' in caplog.text
    sync(*configured)

    on_disk = files_on_disk(workdir)
    assert {path for path in on_disk if path.endswith('.pdf')} == {
        f'{week}/{name}/a.pdf',
        f'{week}/{name}/week1/b.pdf',
    }
    assert len(fake_moodle.downloads) == downloads
    assert_next_syncs_do_nothing(*configured, fake_moodle)


@pytest.mark.parametrize('out_of_reach', OUT_OF_REACH)
def test_new_version_of_a_renamed_page_waits_for_the_old_one(configured, fake_moodle, course, workdir, out_of_reach):
    course.add(503, course.page)
    sync(*configured)
    before = paths_of_entries(configured)

    course.page_time += 100
    course.rename(503, 'Renamed')
    with out_of_reach(workdir / 'Linear Algebra'):
        _, failed = sync(*configured)
        assert [task.file.content_filename for task in failed] == ['Renamed']
        assert paths_of_entries(configured) == before
    sync(*configured)

    assert set(files_on_disk(workdir)) == {
        'Week 1/Renamed/Page intro.md',
        'Week 1/Renamed/Renamed.html',
        'Week 1/Renamed/Renamed_old.html',
        'Week 1/Renamed/plot.png',
    }
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def test_empty_download_folder_is_no_proof_that_files_are_gone(workdir, fake_moodle, course, tmp_path):
    downloads = tmp_path / 'drive'
    downloads.mkdir()
    configured = load_configured(workdir, fake_moodle, **OPTIONS, download_path=str(downloads))
    course.add(501, course.assign)
    sync(*configured)
    before = paths_of_entries(configured)
    assert str(downloads) in before[0][-1]

    with without_folder(downloads, Path.mkdir):
        course.rename(501, 'Renamed')
        sync(*configured)
        assert paths_of_entries(configured) == before
    sync(*configured)

    assert sum('/Renamed/' in path.as_posix() for path in downloads.rglob('*') if path.is_file()) == 6
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def test_deleted_folder_of_an_activity_stays_away_and_the_preview_is_empty(configured, fake_moodle, course, workdir):
    course.add(501, course.assign)
    course.add(503, course.page, 'Notes')
    sync(*configured)
    essay = workdir / 'Linear Algebra' / 'Week 1' / 'Essay'
    kept = {path.relative_to(essay): path.read_bytes() for path in essay.rglob('*') if path.is_file()}
    for path in kept:
        (essay / path).unlink()
    for folder in (essay / 'submissions', essay):
        folder.rmdir()

    course.rename(501, 'Renamed')

    assert changed_files(fetch_changes(*configured)) == []
    assert_next_syncs_do_nothing(*configured, fake_moodle)
    assert not any('Essay' in path or 'Renamed' in path for path in files_on_disk(workdir))

    (essay / 'submissions').mkdir(parents=True)
    for path, content in kept.items():
        (essay / path).write_bytes(content)
    sync(*configured)
    assert sum(path.startswith('Week 1/Renamed/') for path in files_on_disk(workdir)) == 6


def test_file_that_is_surely_gone_is_downloaded_again_after_a_move_to_another_section(
    configured, fake_moodle, course, workdir
):
    course.add(502, course.folder)
    sync(*configured)
    (workdir / 'Linear Algebra' / 'Week 1' / 'Essay' / 'a.pdf').unlink()

    course.rename(502, 'Essay', week='Week 2')
    sync(*configured)

    assert 'Week 2/Essay/a.pdf' in files_on_disk(workdir)
    assert_next_syncs_do_nothing(*configured, fake_moodle)


@pytest.mark.parametrize('name', ['plot.png', 'Assignment intro.md', 'sheet.pdf'])
def test_file_of_the_student_is_not_taken_for_a_deleted_one(configured, fake_moodle, course, workdir, name):
    course.add(501, course.assign)
    sync(*configured)
    pending_notifications(*configured)
    week = workdir / 'Linear Algebra' / 'Week 1'
    (week / 'Essay' / name).unlink()
    (week / 'Renamed').mkdir()
    (week / 'Renamed' / name).write_bytes(b'mine')

    for new_name in ('Renamed', 'Third'):
        course.rename(501, new_name)
        sync(*configured)
        assert (week / 'Renamed' / name).read_bytes() == b'mine'
        assert Path(name).stem not in {Path(file.content_filename).stem for file in pending_notifications(*configured)}
        assert str(week / 'Renamed' / name) not in {entry[-1] for entry in paths_of_entries(configured)}
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def kill_in_move(workdir, times=1, step='StateRecorder.move_file'):
    "Each run ends at the next file that moves."
    for _ in range(times):
        assert run_cli('--path', str(workdir), prepare=f'{KILL}\n{step} = kill').returncode != 0


@pytest.mark.parametrize('kind', ['assign', 'folder', 'page', 'quiz', 'choice'])
@pytest.mark.parametrize('last_name', ['Renamed', 'Essay', 'Third'])
def test_killed_move_is_known_to_the_next_run(configured, fake_moodle, course, workdir, kind, last_name):
    course.add(602, getattr(course, kind))
    sync(*configured)
    before = files_on_disk(workdir)
    downloads = len(fake_moodle.downloads)

    course.rename(602, 'Renamed')
    kill_in_move(workdir, times=2 if len(before) > 1 else 1)
    course.rename(602, last_name)
    _, failed = sync(*configured)

    assert failed == []
    entries = paths_of_entries(configured)
    assert len(entries) == len(before)
    assert all(Path(entry[-1]).is_file() for entry in entries)
    # A move that is complete is not undone, because the entry has the present name.
    if last_name != 'Essay':
        assert set(files_on_disk(workdir)) == {path.replace('Essay', last_name) for path in before}
    assert len(fake_moodle.downloads) == downloads
    assert_next_syncs_do_nothing(*configured, fake_moodle)
    assert_entries_fit_the_disk(configured, workdir)


def test_killed_move_to_a_numbered_name_is_known_to_the_next_run(configured, fake_moodle, course, workdir):
    course.add(508, course.choice)
    sync(*configured)
    mine = workdir / 'Linear Algebra' / 'Week 1' / 'Renamed.md'
    mine.write_bytes(b'mine')

    course.rename(508, 'Renamed')
    kill_in_move(workdir)
    sync(*configured)

    assert mine.read_bytes() == b'mine'
    assert len(files_on_disk(workdir)) == 2
    assert_entries_fit_the_disk(configured, workdir)
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def test_run_that_is_killed_before_the_move_takes_no_file_of_the_student(configured, fake_moodle, course, workdir):
    course.add(508, course.choice)
    sync(*configured)
    course.rename(508, 'Renamed')
    kill_in_move(workdir, step='os.replace')
    mine = workdir / 'Linear Algebra' / 'Week 1' / 'Renamed.md'
    mine.write_bytes(b'mine')

    sync(*configured)

    assert mine.read_bytes() == b'mine'
    assert set(files_on_disk(workdir)) == {'Week 1/Renamed.md', 'Week 1/Renamed_01.md'}
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def test_killed_move_waits_until_its_file_can_be_reached(configured, fake_moodle, course, workdir):
    course.add(508, course.choice)
    sync(*configured)
    course.rename(508, 'Renamed')
    kill_in_move(workdir)

    with without_folder(workdir / 'Linear Algebra', leave_nothing):
        sync(*configured)
    sync(*configured)

    assert set(files_on_disk(workdir)) == {'Week 1/Renamed.md'}
    assert_entries_fit_the_disk(configured, workdir)
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def test_links_follow_a_file_whose_move_was_killed(configured, fake_moodle, course, workdir):
    course.add(503, course.page)
    sync(*configured)
    database = StateRecorder(*configured)
    [picture] = [file for file in changed_files(database.get_stored_files()) if file.content_filename == 'plot.png']
    # As after a run that was killed while it moved the picture, and then the name was changed back
    new_path = Path(picture.saved_to).parents[1] / 'Renamed' / 'plot.png'
    new_path.parent.mkdir()
    database.note_planned_move(picture, str(new_path))
    Path(picture.saved_to).rename(new_path)

    sync(*configured)

    assert b'src="../Renamed/plot.png"' in files_on_disk(workdir)['Week 1/Essay/Essay.html']
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def test_run_without_downloads_leaves_the_move_to_the_next_one(configured, fake_moodle, course, workdir):
    course.add(501, course.assign)
    sync(*configured)

    def rename():
        course.rename(501, 'Renamed')
        result = run_cli('--path', str(workdir), '--without-downloading-files')
        assert result.returncode == 0
        assert all(path.startswith('Week 1/Essay/') for path in files_on_disk(workdir))

    assert_rename_moves_all(configured, fake_moodle, workdir, rename)


def test_damaged_chain_of_moves_ends(configured, fake_moodle, course):
    course.add(501, course.assign)
    sync(*configured)
    database = StateRecorder(*configured)
    file = changed_files(database.get_stored_files())[0]
    file.old_file = replace_id(file)
    with contextlib.closing(sqlite3.connect(database.db_file)) as connection, connection:
        connection.execute('UPDATE files SET moved = 1, old_file_id = file_id WHERE file_id = ?;', (file.file_id,))
    database.store_pending_files([(101, file)])

    [pending] = database.get_pending_files()

    assert pending.file.old_file is None


def replace_id(file):
    return type(file).fromRow(file.getMap())


def test_message_does_not_name_activities_whose_files_move(workdir, fake_moodle, course, configured, caplog):
    course.add(501, course.assign)
    sync(*configured)
    configured = load_configured(workdir, fake_moodle, **{**OPTIONS, 'download_submissions': False})
    caplog.set_level(logging.INFO)

    course.rename(501, 'Renamed')
    sync(*configured)

    assert 'Not everything of these activities was read' not in caplog.text


def test_deleted_intro_stays_away_if_the_activity_gets_its_old_name_back(configured, fake_moodle, course, workdir):
    course.add(502, course.folder)
    sync(*configured)
    (workdir / 'Linear Algebra' / 'Week 1' / 'Essay' / 'Folder intro.md').unlink()
    course.rename(502, 'Renamed')
    sync(*configured)

    course.rename(502, 'Essay')
    fake_moodle.ws['mod_folder_get_folders_by_courses']['folders'][0]['timemodified'] += 100
    sync(*configured)

    assert set(files_on_disk(workdir)) == {'Week 1/Essay/a.pdf', 'Week 1/Essay/week1/b.pdf'}
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def test_file_at_the_path_of_a_deleted_one_moves_to_another_section(configured, fake_moodle, course, workdir):
    course.add(501, course.assign, 'One')
    course.add(511, course.assign, 'Two')
    sync(*configured)
    (workdir / 'Linear Algebra' / 'Week 1' / 'One' / 'sheet.pdf').unlink()
    course.rename(501, 'Three')
    sync(*configured)
    course.rename(511, 'One')
    sync(*configured)
    downloads = len(fake_moodle.downloads)

    course.rename(511, 'One', week='Week 2')
    sync(*configured)

    sheets = [path for path in files_on_disk(workdir) if path.endswith('sheet.pdf')]
    assert sheets == ['Week 2/One/sheet.pdf']
    assert len(fake_moodle.downloads) == downloads
    assert_next_syncs_do_nothing(*configured, fake_moodle)
