"""
A saved page links to files of two activities. If one of them moves to the place of the other one, no link leads to the
wrong file. A new file is not covered: it can take the name of a deleted one.
"""

import os
import re
from pathlib import Path
from urllib.parse import unquote

import pytest

from moodle_dl.database import StateRecorder
from tests.conftest import changed_files, load_configured, run_cli, sync
from tests.core.test_moved_files import MODIFIED, assert_next_syncs_do_nothing
from tests.core.test_renamed_activities import Course, moodle_file
from tests.fake_forum import KILL

CONTENTS = {501: b'first', 511: b'the second'}


class LinkedCourse(Course):
    "Two folders with a file of the same name, and a page in Week 3 that links to both files"

    def __init__(self, site, places):
        super().__init__(site)
        self.activities = {501: self.linked_folder, 511: self.linked_folder, 503: self.page_with_links}
        self.names[503], self.section_of[503] = 'Notes', 'Week 3'
        self.change(places)

    def change(self, places):
        for module_id, (name, week) in places.items():
            self.names[module_id], self.section_of[module_id] = name, week
        folders = [
            {'id': module_id, 'coursemodule': module_id, 'course': 101, 'name': self.names[module_id], 'intro': ''}
            for module_id in CONTENTS
        ]
        self.site.ws['mod_folder_get_folders_by_courses'] = {'folders': folders}
        self.publish()

    def linked_folder(self, module_id, name):
        file = moodle_file(self.site, f'{module_id}/mod_folder/content/0/sheet.pdf', CONTENTS[module_id])
        return {'id': module_id, 'name': name, 'modname': 'folder', 'contents': [{'type': 'file', **file}]}

    def page_with_links(self, module_id, name):
        links = ''.join(
            f'<a href="{self.site.base_url}pluginfile.php/{linked_id}/mod_folder/content/0/sheet.pdf">{linked_id}</a>'
            for linked_id in CONTENTS
        )
        page = {'id': 1, 'coursemodule': module_id, 'course': 101, 'name': name, 'intro': '', 'content': links}
        self.site.ws['mod_page_get_pages_by_courses'] = {'pages': [{**page, 'timemodified': MODIFIED}]}
        return {'id': module_id, 'name': name, 'modname': 'page'}


def contents_behind_links(workdir):
    "None for a link that leads nowhere"
    [page] = (workdir / 'Linear Algebra').rglob('Notes.html')
    targets = {
        int(module_id): Path(os.path.normpath(page.parent / unquote(address)))
        for address, module_id in re.findall(r'href="([^"]*)"[^>]*>(\d+)<', page.read_text(encoding='utf-8'))
    }
    return {module_id: path.read_bytes() if path.is_file() else None for module_id, path in targets.items()}


APART = {501: ('One', 'Week 1'), 511: ('Two', 'Week 1')}
SAME_NAME = {501: ('One', 'Week 1'), 511: ('One', 'Week 2')}


@pytest.mark.parametrize('is_killed', [False, True])
@pytest.mark.parametrize('deleted_id', [None, 501, 511])
@pytest.mark.parametrize(
    ('before', 'after', 'comes_back'),
    [
        pytest.param(APART, {501: ('Two', 'Week 1'), 511: ('Three', 'Week 1')}, set(), id='takes the name'),
        pytest.param(APART, {501: ('Two', 'Week 1'), 511: ('One', 'Week 1')}, set(), id='names swapped'),
        pytest.param(
            APART, {501: ('Two', 'Week 1'), 511: ('Two', 'Week 2')}, {511}, id='takes the name of a moved one'
        ),
        pytest.param(SAME_NAME, {501: ('One', 'Week 2'), 511: ('One', 'Week 1')}, {501, 511}, id='sections swapped'),
    ],
)
def test_links_never_lead_to_the_file_of_the_other_activity(
    workdir, fake_moodle, before, after, comes_back, deleted_id, is_killed
):
    course = LinkedCourse(fake_moodle, before)
    configured = load_configured(workdir, fake_moodle)
    sync(*configured)
    assert contents_behind_links(workdir) == CONTENTS
    entries = changed_files(StateRecorder(*configured).get_stored_files())
    for entry in entries:
        if entry.module_id == deleted_id:
            Path(entry.saved_to).unlink()

    course.change(after)
    if is_killed:
        killed = run_cli('--path', str(workdir), prepare=f'{KILL}\nStateRecorder.move_file = kill')
        assert killed.returncode != 0
    _, failed = sync(*configured)

    assert failed == []
    is_gone = deleted_id is not None and deleted_id not in comes_back
    assert contents_behind_links(workdir) == {**CONTENTS, **({deleted_id: None} if is_gone else {})}
    for entry in changed_files(StateRecorder(*configured).get_stored_files()):
        if entry.module_id in CONTENTS and Path(entry.saved_to).is_file():
            assert Path(entry.saved_to).read_bytes() == CONTENTS[entry.module_id]
    assert_next_syncs_do_nothing(*configured, fake_moodle)
