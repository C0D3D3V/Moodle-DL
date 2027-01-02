"""
An activity has a new name while its section is excluded. Its files stay where they are without a message, and take the
new name once when the user wants the activity again. The section that the activity has now decides, not the saved one.
"""

from dataclasses import replace
from pathlib import Path

import pytest

from tests.conftest import load_configured, sync
from tests.core.test_moved_files import (
    assert_next_syncs_do_nothing,
    files_on_disk,
    pending_notifications,
)
from tests.core.test_renamed_activities import OPTIONS, Course, assert_entries_fit_the_disk, states_of
from tests.core.test_waiting_moves import kill_in_move
from tests.fake_forum import Forum
from tests.fake_moodle import section

EXCLUDED, INCLUDED = 'Week 1', 'Week 2'
ID_OF_WEEK = {'Week 1': 12, 'Week 2': 13}


class Archive:
    def __init__(self, folder, site):
        self.folder = folder
        self.site = site

    def configure(self, *excluded_weeks):
        excluded_ids = [ID_OF_WEEK[week] for week in excluded_weeks]
        options = {'101': {'original_course_name': 'Linear Algebra', 'excluded_sections': excluded_ids}}
        return load_configured(self.folder, self.site, **OPTIONS, options_of_courses=options)

    def sync(self, *excluded_weeks, full_sync=False):
        "@return: What happened to the files, by their states"
        config, opts = self.configure(*excluded_weeks)
        self.site.downloads.clear()
        _, failed = sync(config, replace(opts, full_sync=full_sync))
        assert failed == []
        return states_of(pending_notifications(config, opts))

    def files(self):
        return files_on_disk(self.folder)

    def assert_settled(self, *excluded_weeks):
        configured = self.configure(*excluded_weeks)
        assert_next_syncs_do_nothing(*configured, self.site)
        assert_entries_fit_the_disk(configured, self.folder)


@pytest.fixture
def archive(workdir, fake_moodle):
    return Archive(workdir, fake_moodle)


@pytest.fixture
def course(fake_moodle):
    return Course(fake_moodle)


ACTIVITIES = pytest.mark.parametrize(
    ('kind', 'module_id'),
    [('assign', 501), ('folder', 502), ('page', 503), ('database', 505), ('workshop', 506), ('quiz', 602)],
)


def renamed(files, old='Essay', new='Renamed'):
    return {path.replace(old, new): content for path, content in files.items()}


@pytest.mark.parametrize('full_sync', [False, True])
@ACTIVITIES
def test_files_move_once_when_the_section_is_included_again(archive, course, kind, module_id, full_sync):
    course.add(module_id, getattr(course, kind), week=EXCLUDED)
    archive.sync()
    before = archive.files()

    course.rename(module_id, 'Renamed')
    assert archive.sync(EXCLUDED, full_sync=full_sync) == set()
    assert archive.files() == before
    archive.assert_settled(EXCLUDED)

    assert archive.sync(full_sync=full_sync) == {'moved'}
    assert archive.site.downloads == []
    assert archive.files() == renamed(before)
    archive.assert_settled()


@ACTIVITIES
def test_new_name_and_move_into_an_excluded_section_at_once_change_nothing(archive, course, kind, module_id):
    course.add(module_id, getattr(course, kind), week=INCLUDED)
    archive.sync()
    before = archive.files()

    course.rename(module_id, 'Renamed', EXCLUDED)
    assert archive.sync(EXCLUDED) == set()
    assert archive.files() == before
    archive.assert_settled(EXCLUDED)

    course.rename(module_id, 'Renamed', INCLUDED)
    assert archive.sync(EXCLUDED) == {'moved'}
    assert archive.site.downloads == []
    assert archive.files() == renamed(before)
    archive.assert_settled(EXCLUDED)


@ACTIVITIES
def test_new_name_and_move_out_of_an_excluded_section_at_once_need_no_download(archive, course, kind, module_id):
    course.add(module_id, getattr(course, kind), week=EXCLUDED)
    archive.sync()
    before = archive.files()
    assert archive.sync(EXCLUDED) == set()

    course.rename(module_id, 'Renamed', INCLUDED)
    archive.sync(EXCLUDED)

    assert archive.site.downloads == []
    new_files = renamed(renamed(before), EXCLUDED, INCLUDED)
    assert new_files.keys() <= archive.files().keys()
    archive.assert_settled(EXCLUDED)


class RenamedForum:
    def __init__(self, site):
        self.site = site
        self.forum = Forum(site, 3)
        self.publish('Questions', EXCLUDED)

    def publish(self, name, week):
        self.site.ws['mod_forum_get_forums_by_courses'][0]['name'] = name
        module = {'id': 601, 'name': name, 'modname': 'forum'}
        self.site.course_contents[101] = [
            section(section_id, title, [module] if title == week else []) for title, section_id in ID_OF_WEEK.items()
        ]


@pytest.fixture
def forum(fake_moodle):
    return RenamedForum(fake_moodle)


@pytest.mark.parametrize('full_sync', [False, True])
def test_old_posts_follow_the_new_name_by_the_section_of_today(archive, forum, full_sync):
    "They keep the section in which they were saved, and a normal sync does not list them."
    archive.sync()
    before = archive.files()

    forum.publish('Answers', EXCLUDED)
    assert archive.sync(EXCLUDED, full_sync=full_sync) == set()
    assert archive.files() == before

    forum.publish('Answers', INCLUDED)
    assert archive.sync(EXCLUDED, full_sync=full_sync) == {'moved'}
    assert archive.files() == renamed(before, 'Questions', 'Answers')
    assert archive.site.downloads == []
    archive.assert_settled(EXCLUDED)


@pytest.mark.parametrize('week', [EXCLUDED, INCLUDED])
def test_noted_file_of_a_renamed_forum_arrives_once_in_the_new_folder(archive, forum, week):
    address = f'/webservice/pluginfile.php/{forum.forum.attachment(2)}'
    content = archive.site.files.pop(address)
    sync(*archive.configure())
    archive.site.files[address] = content
    pending_notifications(*archive.configure())
    before = archive.files()

    forum.publish('Answers', EXCLUDED)
    assert archive.sync(EXCLUDED) == set()
    assert archive.site.downloads == []
    assert archive.files() == before

    forum.publish('Answers', week)
    archive.sync(*([] if week == EXCLUDED else [EXCLUDED]))
    assert archive.site.downloads == [address]
    files = archive.files()
    assert files.items() >= renamed(before, 'Questions', 'Answers').items()
    [added] = files.keys() - renamed(before, 'Questions', 'Answers').keys()
    assert Path(added).name == '2.pdf'
    assert all('/Answers/' in path for path in files)
    archive.assert_settled(*([] if week == EXCLUDED else [EXCLUDED]))


@pytest.mark.parametrize('last_name', ['Renamed', 'Third'])
def test_killed_move_is_completed_and_the_rest_waits_for_the_section(archive, course, last_name):
    course.add(501, course.assign, week=EXCLUDED)
    archive.sync()
    before = archive.files()
    course.rename(501, 'Renamed')
    kill_in_move(archive.folder)
    paths_after_the_kill = archive.files().keys()
    assert paths_after_the_kill != before.keys()

    course.rename(501, last_name)
    assert archive.sync(EXCLUDED) == set()
    # If the text with the picture was the one that moved, its link leads to the old folder meanwhile.
    assert archive.files().keys() == paths_after_the_kill
    archive.assert_settled(EXCLUDED)

    assert archive.sync() == {'moved'}
    assert archive.site.downloads == []
    assert archive.files() == renamed(before, new=last_name)
    archive.assert_settled()


def test_file_that_is_missing_while_its_section_is_excluded_waits(archive, course):
    "find_changes() leaves out moves whose file is missing. None is planned for an excluded section."
    course.add(501, course.assign, week=EXCLUDED)
    archive.sync()
    [sheet] = archive.folder.rglob('sheet.pdf')
    away = archive.folder.parent / 'sheet.pdf'
    sheet.rename(away)
    course.rename(501, 'Renamed')

    assert archive.sync(EXCLUDED) == set()
    assert archive.sync() == {'moved'}
    assert 'sheet.pdf' not in {Path(path).name for path in archive.files()}
    sheet.parent.mkdir(exist_ok=True)
    away.rename(sheet)

    assert archive.sync() == {'moved'}
    assert archive.site.downloads == []
    assert all('/Renamed/' in path for path in archive.files())
    archive.assert_settled()
