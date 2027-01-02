"""Random histories of a course and its student: no file is lost, overwritten or left in two places."""

import itertools
import json
import random
import re
import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from moodle_dl.database import StateRecorder
from moodle_dl.file_naming import FileNaming
from tests.conftest import changed_files, load_configured, sync
from tests.core.test_lesson_feedback import SHORT_ANSWER
from tests.core.test_moved_files import MODIFIED, assert_next_syncs_do_nothing, resource
from tests.core.test_remembered_answers import PAGE_DATA, USER_ATTEMPT, set_lesson
from tests.fake_moodle import section
from tests.fake_quiz import REVIEW, add_quiz, answered_question, attempt

NAMES = ('Essay', 'Notes', 'notes: part 2', 'Essay intro')
WEEKS = ('Week 1', 'Week 2')
ACTIVITIES = {
    'assign': (501, 502, 503),
    'page': (504, 505, 506),
    'folder': (507, 508),
    'imscp': (509,),
    'lesson': (510,),
    'quiz': (602,),
}
OPTIONS = dict.fromkeys(('download_descriptions', 'download_submissions', 'download_quizzes', 'download_lessons'), True)
STEPS = 7
STEPS_OF_A_RUN = (
    'rename', 'rename', 'swap', 'move', 'change', 'edit', 'shorten', 'delete', 'delete folder', 'add'
)  # fmt: skip
MARK = re.compile(rb'MARK-\d+')
REFUSAL = {'exception': 'moodle_exception', 'errorcode': 'nopermission', 'message': 'x'}


class History:
    """
    Three assignments with an intro and an attachment, three pages, two folders, a package with a table of contents,
    a lesson with feedback and a quiz with an attempt, both with a picture. Each content has a mark of its own, so a
    file can be told apart from all others wherever it is.
    """

    def __init__(self, seed, site, workdir, configured):
        self.random = random.Random(seed)
        self.site = site
        self.root = workdir / 'Linear Algebra'
        # Nothing happens in it, so one file of the archive is always there if the drive is.
        self.other_root = workdir / 'Analysis'
        self.configured = configured
        self.numbers = itertools.count(1)
        self.activities = {
            number: {
                'modname': modname,
                'name': self.random.choice(NAMES),
                'week': WEEKS[0],
                'text': self.new_mark(),
                'file': self.new_mark(),
                'time': MODIFIED,
                'file_time': MODIFIED,
            }
            for modname, numbers in ACTIVITIES.items()
            for number in numbers
        }
        self.own_files = {}
        self.deleted = set()
        # Their old copy stays in the old section.
        self.marks_of_moved_texts = set()
        # Of files that changed or went to another section. They can arrive once more, but only after a stop.
        self.marks_of_downloads = set()
        self.marks_with_copies = set()
        # It looks like a part of a download. If a file of the student is at its new place, it is saved again.
        self.marks_of_shortened_files = set()
        self.publish()

    def new_mark(self):
        return f'MARK-{next(self.numbers)}'

    def publish(self, refuses_attempts=False):
        assignments, pages, folders, packages, sections = [], [], [], [], {week: [] for week in WEEKS}
        for number, activity in self.activities.items():
            name, modname = activity['name'], activity['modname']
            module = {'id': number, 'name': name, 'modname': modname}
            sections[activity['week']].append(module)
            # Different sizes, because a file of Moodle has no other content with the same size and time.
            content = activity['file'].encode().ljust(20 + number % 500 + activity['file_time'] % 97, b'.')
            # Each upload of a package gives its files another address.
            area = f'content/{activity["file_time"]}' if modname == 'imscp' else 'introattachment/0'
            url = self.site.add_file(f'{number}/mod_{modname}/{area}/sheet.pdf', content)
            file = {
                'filename': 'sheet.pdf',
                'filepath': '/',
                'filesize': len(content),
                'fileurl': url,
                'timemodified': activity['file_time'],
            }
            text = f'<p>{activity["text"]}</p>'
            common = {'id': number, 'course': 101, 'name': name, 'timemodified': activity['time']}
            if modname == 'assign':
                assignments.append({**common, 'cmid': number, 'intro': text, 'introattachments': [file]})
            elif modname == 'page':
                pages.append({**common, 'coursemodule': number, 'intro': '', 'content': text, 'contentfiles': [file]})
            elif modname == 'quiz':
                add_quiz(self.site, attempt(7, 'finished', timemodified=activity['file_time']), name=name, intro='')
                picture = self.site.add_file('30/question/questiontext/7/1/1/plot.png', b'plot')
                question = {**answered_question(self.site, 7), 'html': f'{text}<img src="{picture}">'}
                question['responsefileareas'][0]['files'] = [file]
                self.site.ws[REVIEW] = REFUSAL if refuses_attempts else {'questions': [question]}
            elif modname == 'lesson':
                self.publish_lesson({**common, 'coursemodule': number, 'intro': ''}, file, text)
            elif modname == 'imscp':
                packages.append({**common, 'coursemodule': number, 'intro': text})
                structure = [{'title': 'Sheet', 'href': 'sheet.pdf', 'level': 0, 'subitems': []}]
                module['contents'] = [{'type': 'content', 'content': json.dumps(structure)}, {'type': 'file', **file}]
            else:
                folders.append({**common, 'coursemodule': number, 'intro': text})
                module['contents'] = [{'type': 'file', **file}]
        self.site.ws['mod_assign_get_assignments'] = {'courses': [{'id': 101, 'assignments': assignments}]}
        self.site.ws['mod_assign_get_submissions'] = {'assignments': []}
        self.site.ws['mod_assign_get_submission_status'] = {'lastattempt': {}}
        self.site.ws['mod_page_get_pages_by_courses'] = {'pages': pages}
        self.site.ws['mod_folder_get_folders_by_courses'] = {'folders': folders}
        self.site.ws['mod_imscp_get_imscps_by_courses'] = {'imscps': packages}
        self.site.ws['core_enrol_get_users_courses'] = []
        self.site.add_course(
            101,
            'Linear Algebra',
            [section(11 + place, week, modules) for place, (week, modules) in enumerate(sections.items())],
        )
        self.site.add_course(202, 'Analysis', [section(21, WEEKS[0], [resource(self.site, 901)])])

    def publish_lesson(self, lesson, file, feedback):
        picture = self.site.add_file(f'{lesson["id"]}/mod_lesson/page_contents/1/plot.png', b'plot')
        self.site.ws['mod_lesson_get_lessons_by_courses'] = {'lessons': [lesson]}
        set_lesson(self.site, {1: f'<img src="{picture}">'}, modified_at=file['timemodified'])
        changed_lesson = {'contextlevel': 'module', 'id': lesson['id'], 'updates': [{'name': 'pages'}]}
        self.site.ws['core_course_check_updates'] = {'instances': [changed_lesson], 'warnings': []}
        answer_about_page = self.site.ws[PAGE_DATA]
        self.site.ws[PAGE_DATA] = lambda form: {**answer_about_page(form), 'contentfiles': [dict(file)]}
        [page] = self.site.ws[USER_ATTEMPT]['answerpages']
        page['page']['qtype'] = SHORT_ANSWER
        page.update({'grayout': 0, 'title': 'Question', 'contents': f'<img src="{picture}">'})
        page['answerdata'] = {'response': feedback, 'answers': [['An answer']]}

    def find_marks(self):
        found = {}
        for path in sorted(self.root.rglob('*')):
            if path.is_file():
                for mark in MARK.findall(path.read_bytes()):
                    found.setdefault(mark.decode(), []).append(path)
        return found

    @staticmethod
    def rename(activity, name):
        "Moodle counts it as a change of the activity, but not of its files."
        activity['time'] += activity['name'] != name
        activity['name'] = name

    def change_something(self):
        one, other = self.random.sample(list(self.activities.values()), 2)
        files = sorted(path for path in self.root.rglob('*') if path.is_file() and path not in self.own_files)
        if not files:
            return
        file = self.random.choice(files)
        match self.random.choice(STEPS_OF_A_RUN):
            case 'rename':
                self.rename(one, self.random.choice(NAMES))
            case 'swap':
                name = one['name']
                self.rename(one, other['name'])
                self.rename(other, name)
            case 'move':
                one['week'] = self.random.choice(WEEKS)
                self.marks_of_moved_texts.add(one['text'])
                self.marks_of_downloads.add(one['file'])
            case 'change':
                one.update({'text': self.new_mark(), 'file': self.new_mark()})
                one.update({'time': one['time'] + 1, 'file_time': one['file_time'] + 1})
                self.marks_of_downloads.update((one['file'], one['text']))
            case 'edit':
                file.write_bytes(file.read_bytes() + b' and my notes')
            case 'shorten':
                marks = MARK.findall(file.read_bytes())
                file.write_bytes(b''.join(marks))
                self.marks_of_shortened_files.update(mark.decode() for mark in marks)
            case 'delete':
                self.deleted.update(mark.decode() for mark in MARK.findall(file.read_bytes()))
                file.unlink()
            case 'delete folder':
                self.delete_folder(self.random.choice([file.parent, file.parents[1], self.root]))
            case 'add':
                folder = self.root / self.random.choice(WEEKS) / FileNaming(False).to_valid_name(one['name'], False)
                path = folder / self.random.choice(('sheet.pdf', 'Assignment intro.md', 'mine.txt'))
                # At the path in the entry of a deleted file, it would count as the changed file.
                if not path.exists() and path not in self.find_paths_of_entries():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(self.new_mark().encode())
                    self.own_files[path] = path.read_bytes()

    def delete_folder(self, folder):
        if not any(path.is_relative_to(folder) for path in self.own_files):
            for path in folder.rglob('*'):
                if path.is_file():
                    self.deleted.update(mark.decode() for mark in MARK.findall(path.read_bytes()))
            shutil.rmtree(folder)
            self.root.mkdir(exist_ok=True)

    def find_paths_of_entries(self):
        return {Path(entry.saved_to) for entry in changed_files(StateRecorder(*self.configured).get_stored_files())}

    def stop_at_a_file(self, monkeypatch):
        "The process ends after the file has its new place and before the database knows it."
        self.marks_with_copies |= self.marks_of_downloads
        # Without a change, there would be no file to stop at.
        self.publish_a_new_name()
        save_file, files_before_the_stop = StateRecorder.save_file, iter(range(self.random.randrange(3)))

        def save_or_stop(*args, **kwargs):
            if next(files_before_the_stop, None) is None:
                raise KeyboardInterrupt
            save_file(*args, **kwargs)

        config, opts = self.configured

        with monkeypatch.context() as patch:
            patch.setattr(StateRecorder, 'save_file', save_or_stop)
            try:
                # No other file is open at the stop, so no thread can write after it.
                sync(config, replace(opts, max_parallel_downloads=1))
            except KeyboardInterrupt:
                return

    def publish_a_new_name(self):
        self.rename(self.random.choice(list(self.activities.values())), self.random.choice(NAMES))
        self.publish()

    def rename_without_the_drive(self):
        self.publish_a_new_name()
        folders = {folder: folder.with_name(f'{folder.name} away') for folder in (self.root, self.other_root)}
        has_mount_point = self.random.random() < 0.5
        for folder, away in folders.items():
            folder.rename(away)
            if has_mount_point:
                folder.mkdir()
        _, failed = sync(*self.configured)
        # A new version of a page, or a file that would be downloaded again if it were surely gone
        assert all('can not be found now' in str(task.status.error) for task in failed)
        for folder, away in folders.items():
            shutil.rmtree(folder, ignore_errors=True)
            away.rename(folder)

    def check_files(self, marks_before):
        found = self.find_marks()
        assert marks_before - set(found) - self.deleted == set(), 'lost'
        for path, content in self.own_files.items():
            assert path.read_bytes() == content, 'overwritten'
        # Each new time of a page gives it a new version.
        marks_of_files = {activity['file'] for activity in self.activities.values()} | {
            activity['text'] for activity in self.activities.values() if activity['modname'] != 'page'
        }
        for mark in marks_of_files:
            assert (
                len(found.get(mark, [])) <= 1
                or mark in self.marks_with_copies | self.marks_of_moved_texts
                or (mark in self.marks_of_shortened_files and self.is_beside_own_file(found[mark]))
            ), 'in two places'
            assert mark in found or mark in self.deleted, 'missing'

    def is_beside_own_file(self, paths):
        "Whether one of them got a number because a file of the student has its name"
        return any(path.with_stem(re.sub(r'_\d{2,}$', '', path.stem)) in self.own_files for path in paths)

    def check_places(self):
        entries = StateRecorder(*self.configured).get_current_entries()
        entries = [entry for entry in entries if Path(entry.saved_to).is_relative_to(self.root)]
        # The path of a deleted file is free, so a later entry can have the file there.
        entry_at = {entry.saved_to: entry for entry in sorted(entries, key=lambda entry: entry.file_id)}
        found = self.find_marks()
        for activity in self.activities.values():
            for mark in {activity['file'], activity['text']} - self.deleted:
                assert any(str(path) in entry_at for path in found[mark]), f'unknown to the database: {mark}'
        for path, entry in entry_at.items():
            activity = self.activities[entry.module_id]
            if not entry.deleted and Path(path).is_file():
                name = FileNaming(False).to_valid_name(activity['name'], is_file=False)
                assert Path(path).is_relative_to(self.root / activity['week'] / name), f'wrong folder: {path}'


def play_history(seed, site, workdir, configured, monkeypatch):
    history = History(seed, site, workdir, configured)
    sync(*configured)
    for _ in range(STEPS):
        for _ in range(history.random.randint(1, 3)):
            history.change_something()
        history.publish()
        marks = set(history.find_marks())
        if history.random.random() < 0.3:
            history.stop_at_a_file(monkeypatch)
        if history.random.random() < 0.3:
            history.publish(refuses_attempts=True)
            sync(*configured)
            history.publish()
        _, failed = sync(*configured)
        assert failed == []
        history.check_files(marks)
        history.check_places()
        if history.random.random() < 0.3:
            history.rename_without_the_drive()
    sync(*configured)
    history.check_places()
    assert_next_syncs_do_nothing(*configured, site)


@pytest.mark.parametrize('seed', range(8))
def test_history_loses_and_repeats_nothing(workdir, fake_moodle, monkeypatch, seed):
    configured = load_configured(workdir, fake_moodle, **OPTIONS)

    play_history(seed, fake_moodle, workdir, configured, monkeypatch)
