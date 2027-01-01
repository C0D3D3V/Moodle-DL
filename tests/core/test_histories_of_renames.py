"""Random histories of a course and its student: no file is lost, overwritten or left in two places."""

import itertools
import random
import re
from pathlib import Path

import pytest

from moodle_dl.database import StateRecorder
from moodle_dl.file_naming import FileNaming
from tests.conftest import changed_files, load_configured, sync
from tests.core.test_moved_files import MODIFIED, assert_next_syncs_do_nothing
from tests.fake_moodle import section

NAMES = ('Essay', 'Notes', 'notes: part 2', 'Essay intro')
WEEKS = ('Week 1', 'Week 2')
STEPS = 7
MARK = re.compile(rb'MARK-\d+')


class History:
    """
    Three assignments with an intro and an attachment, and three pages. Each content has a mark of its own, so a file
    can be told apart from all others wherever it is.
    """

    def __init__(self, seed, site, workdir, configured):
        self.random = random.Random(seed)
        self.site = site
        self.root = workdir / 'Linear Algebra'
        self.configured = configured
        self.numbers = itertools.count(1)
        self.activities = {
            number: {
                'modname': 'assign' if number < 504 else 'page',
                'name': self.random.choice(NAMES),
                'week': WEEKS[0],
                'text': self.new_mark(),
                'file': self.new_mark(),
                'time': MODIFIED,
            }
            for number in range(501, 507)
        }
        self.own_files = {}
        self.deleted = set()
        # Of files that changed or went to another section. After a stop, they can arrive once more.
        self.downloaded_marks = set()
        self.publish()

    def new_mark(self):
        return f'MARK-{next(self.numbers)}'

    def publish(self):
        assignments, pages, sections = [], [], {week: [] for week in WEEKS}
        for number, activity in self.activities.items():
            name, modname = activity['name'], activity['modname']
            sections[activity['week']].append({'id': number, 'name': name, 'modname': modname})
            # Different sizes, because a file of Moodle has no other content with the same size and time.
            content = activity['file'].encode().ljust(20 + number % 500 + activity['time'] % 97, b'.')
            url = self.site.add_file(f'{number}/mod_{modname}/introattachment/0/sheet.pdf', content)
            file = {
                'filename': 'sheet.pdf',
                'filepath': '/',
                'filesize': len(content),
                'fileurl': url,
                'timemodified': activity['time'],
            }
            text = f'<p>{activity["text"]}</p>'
            common = {'id': number, 'course': 101, 'name': name, 'timemodified': activity['time']}
            if modname == 'assign':
                assignments.append({**common, 'cmid': number, 'intro': text, 'introattachments': [file]})
            else:
                pages.append({**common, 'coursemodule': number, 'intro': '', 'content': text, 'contentfiles': [file]})
        self.site.ws['mod_assign_get_assignments'] = {'courses': [{'id': 101, 'assignments': assignments}]}
        self.site.ws['mod_assign_get_submissions'] = {'assignments': []}
        self.site.ws['mod_assign_get_submission_status'] = {'lastattempt': {}}
        self.site.ws['mod_page_get_pages_by_courses'] = {'pages': pages}
        self.site.ws['core_enrol_get_users_courses'] = []
        self.site.add_course(
            101,
            'Linear Algebra',
            [section(11 + place, week, modules) for place, (week, modules) in enumerate(sections.items())],
        )

    def find_marks(self):
        found = {}
        for path in sorted(self.root.rglob('*')):
            if path.is_file():
                for mark in MARK.findall(path.read_bytes()):
                    found.setdefault(mark.decode(), []).append(path)
        return found

    def change_something(self):
        one, other = self.random.sample(list(self.activities.values()), 2)
        files = sorted(path for path in self.root.rglob('*') if path.is_file() and path not in self.own_files)
        file = self.random.choice(files)
        match self.random.choice(('rename', 'rename', 'swap', 'move', 'change', 'edit', 'shorten', 'delete', 'add')):
            case 'rename':
                one['name'] = self.random.choice(NAMES)
            case 'swap':
                one['name'], other['name'] = other['name'], one['name']
            case 'move':
                one['week'] = self.random.choice(WEEKS)
                self.downloaded_marks.add(one['file'])
            case 'change':
                one.update({'text': self.new_mark(), 'file': self.new_mark(), 'time': one['time'] + 1})
                self.downloaded_marks.add(one['file'])
            case 'edit':
                file.write_bytes(file.read_bytes() + b' and my notes')
            case 'shorten':
                file.write_bytes(b''.join(MARK.findall(file.read_bytes())))
            case 'delete':
                self.deleted.update(mark.decode() for mark in MARK.findall(file.read_bytes()))
                file.unlink()
            case 'add':
                folder = self.root / self.random.choice(WEEKS) / FileNaming(False).to_valid_name(one['name'], False)
                path = folder / self.random.choice(('sheet.pdf', 'Assignment intro.md', 'mine.txt'))
                # At the path of a deleted file, it would count as the changed file.
                if not path.exists() and path not in self.find_paths_of_entries():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(self.new_mark().encode())
                    self.own_files[path] = path.read_bytes()

    def find_paths_of_entries(self):
        return {Path(entry.saved_to) for entry in changed_files(StateRecorder(*self.configured).get_stored_files())}

    def stop_after(self, count, monkeypatch):
        "The process ends after a file has its new place and before the database knows it."
        save_file = StateRecorder.save_file
        calls = itertools.count(1)

        def save_or_stop(*args, **kwargs):
            if next(calls) > count:
                raise KeyboardInterrupt
            save_file(*args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(StateRecorder, 'save_file', save_or_stop)
            try:
                sync(*self.configured)
            except KeyboardInterrupt:
                return

    def check_files(self, marks_before):
        found = self.find_marks()
        assert marks_before - set(found) - self.deleted == set(), 'lost'
        for path, content in self.own_files.items():
            assert path.read_bytes() == content, 'overwritten'
        marks_of_files = {activity['file'] for activity in self.activities.values()}
        for mark in marks_of_files:
            assert len(found.get(mark, [])) <= 1 or mark in self.downloaded_marks, 'in two places'
            assert mark in found or mark in self.deleted, 'missing'

    def check_places(self):
        for entry in changed_files(StateRecorder(*self.configured).get_stored_files()):
            path = Path(entry.saved_to)
            activity = self.activities[entry.module_id]
            if entry.saved_to and path.is_file():
                name = FileNaming(False).to_valid_name(activity['name'], is_file=False)
                assert path.parent == self.root / activity['week'] / name, 'wrong folder'


def play_history(seed, site, workdir, configured, monkeypatch):
    history = History(seed, site, workdir, configured)
    sync(*configured)
    for _ in range(STEPS):
        for _ in range(history.random.randint(1, 3)):
            history.change_something()
        history.publish()
        marks = set(history.find_marks())
        if history.random.random() < 0.3:
            history.stop_after(history.random.randint(0, 5), monkeypatch)
        _, failed = sync(*configured)
        assert failed == []
        history.check_files(marks)
        history.check_places()
    assert_next_syncs_do_nothing(*configured, site)


@pytest.mark.parametrize('seed', range(8))
def test_history_loses_and_repeats_nothing(workdir, fake_moodle, monkeypatch, seed):
    configured = load_configured(workdir, fake_moodle, download_descriptions=True, download_submissions=True)

    play_history(seed, fake_moodle, workdir, configured, monkeypatch)
