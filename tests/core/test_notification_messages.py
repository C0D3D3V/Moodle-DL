"""What each channel sends for each kind of message, without sending it."""

import errno
import html
import json
import re
import smtplib
import sqlite3
from dataclasses import fields, is_dataclass, replace
from email import message_from_string
from html.parser import HTMLParser
from types import SimpleNamespace

import pytest

from moodle_dl.config import UnreadableChoiceError
from moodle_dl.downloader.errors import MissingCookiesError, OpenedOnlyOnceError, PartlyDownloadedActivityError
from moodle_dl.failures import (
    CommandFailureKind,
    DownloadFailureKind,
    MovedMoodleError,
    PostSyncCommandError,
    RunFailureKind,
    UnencryptedMoodleError,
)
from moodle_dl.file_naming import FileNaming
from moodle_dl.left_out_courses import (
    LeftOutCourse,
    Reason,
    list_of_public_courses_is_unreadable,
    whole_list_is_refused,
)
from moodle_dl.main import get_parser
from moodle_dl.moodle.error_answers import MoodleErrorAnswer
from moodle_dl.moodle.login_guard import UnencryptedFileError
from moodle_dl.moodle.request_helper import BadStatusError, RequestRejectedError
from moodle_dl.notifications import REMOTE_SERVICES, get_service_class, send_test_message
from moodle_dl.notifications.discord.discord_formatter import DiscordFormatter
from moodle_dl.notifications.mail import mail_shooter
from moodle_dl.notifications.mail.mail_formatter import write_html, write_plain_text
from moodle_dl.notifications.message import Entry, Group, Link, Message, MessageKind
from moodle_dl.notifications.message_builder import _ADVICE, _REASONS, _RUN_FAILURES
from moodle_dl.notifications.news import State
from moodle_dl.notifications.readable_text import LONGEST_TEXT
from moodle_dl.types import Course, File, TaskStatus
from moodle_dl.version import ISSUES_URL
from tests.conftest import load_configured
from tests.contrast import contrast, luminance
from tests.run_time import check_that_work_grows_with_length

CHANNELS = {
    'telegram': {'token': '1:fake', 'chat_id': '42'},
    'discord': {'webhook_urls': ['http://127.0.0.1:1/hook']},
    'mail': {
        'sender': 'moodle@example.org',
        'server_host': 'smtp.example.org',
        'server_port': '587',
        'username': 'user',
        'password': 'fake',
        'target': 'me@example.org',
    },
    'ntfy': {'topic': 'moodle'},
    'xmpp': {'sender': 'bot@example.org', 'password': 'fake', 'target': 'me@example.org'},
}
LANGUAGES = ('en', 'de')
LAST_LINE = {
    'en': 'Sent by Moodle-DL on your computer. Moodle-DL is an independent project and not part of Moodle.',
    'de': 'Gesendet von Moodle-DL auf deinem Computer. '
    'Moodle-DL ist ein unabhängiges Projekt und kein Teil von Moodle.',
}
HOSTILE_NAMES = [
    '<a href="https://evil.invalid">Grades</a><script>x</script>.pdf',
    '**bold** _it_ `code` [x](https://evil.invalid) ||s|| @everyone <@1> # 1. x.pdf',
    'line one\r\nBcc: everyone@example.org\nline three.pdf',
    '\U0001f4da' * 400 + '.pdf',
    'x' * 5000,
    'right\u202eto left \x00\x07 and \ud800 half.pdf',
    '&amp; &lt;b&gt;.pdf',
    '',
]


def make_file(name='notes.pdf', section='Week 1', content_type='file', **changes) -> File:
    values = {
        'module_id': 1,
        'section_name': section,
        'section_id': 1,
        'module_name': 'Module',
        'content_filepath': '/',
        'content_filename': name,
        'content_fileurl': '',
        'content_filesize': 1,
        'content_timemodified': 1,
        'module_modname': 'resource',
        'content_type': content_type,
        'content_isexternalfile': False,
        **changes,
    }
    return File(**values)


def make_course(name='Linear Algebra', files=(), course_id=101) -> Course:
    course = Course(course_id, name, list(files), naming=FileNaming(restricted=False))
    # Also a name that was not cleaned must do no harm.
    course.fullname = name
    return course


def make_post(folder, text='Dear all,  \nthe exam is on Monday.', **changes) -> File:
    path = folder / 'post.md'
    path.write_text(text, encoding='utf-8')
    values = {
        'content_filepath': '/26-01-11 Exam date',
        'content_fileurl': 'https://moodle.invalid/mod/forum/discuss.php?d=5#p4711',
        'module_modname': 'forum',
        'module_name': 'Announcements',
        'saved_to': str(path),
        **changes,
    }
    return make_file('[4711] Anna Berger', content_type='description', **values)


def failed_task(name, error, course='Linear Algebra'):
    status = TaskStatus()
    status.error = error
    return SimpleNamespace(file=make_file(name), course=make_course(course), status=status)


class Sent:
    "What one channel sent: the title, and the text that the user reads."

    def __init__(self, channel, items):
        self.items = items
        self.count = len(items)
        if channel == 'mail':
            self.title = items[0][0]
            self.text = items[0][1]
        elif channel == 'discord':
            self.title = items[0]['content']
            self.text = '\n'.join(embed['description'] for item in items for embed in item.get('embeds', []))
        elif channel == 'ntfy':
            self.title = items[0]['title']
            self.text = '\n'.join(item['message'] for item in items)
        else:
            self.title = items[0].splitlines()[0]
            self.text = '\n'.join(items)


@pytest.fixture
def send(workdir, fake_moodle, monkeypatch):
    "Returns a function that notifies one channel and returns what it would deliver, None if nothing."

    def notify(channel, what, subject=None, channel_options=None, **options):
        settings = {**CHANNELS[channel], 'send_error_msg': True, **(channel_options or {})}
        config, _opts = load_configured(workdir, fake_moodle, **{'language': 'en', channel: settings, **options})
        delivered = []
        service_class = get_service_class(channel)
        monkeypatch.setattr(service_class, 'deliver', lambda _self, items: delivered.append(items))
        if what == 'test':
            send_test_message(config, channel, settings)
        else:
            getattr(service_class(config), f'notify_about_{what}')(subject)
        return Sent(channel, delivered[0]) if delivered else None

    return notify


all_channels = pytest.mark.parametrize('channel', CHANNELS)
all_languages = pytest.mark.parametrize('language', LANGUAGES)


def test_every_channel_is_tested():
    assert {service.CHANNEL for service in REMOTE_SERVICES} == set(CHANNELS)


@all_channels
@pytest.mark.parametrize(
    ('language', 'title', 'texts'),
    [
        ('en', 'Linear Algebra, Economics: 4 changes', ['(changed)', '(moved, was in Slides)', '(deleted on Moodle)']),
        (
            'de',
            'Linear Algebra, Economics: 4 Änderungen',
            ['(geändert)', '(verschoben, war in Slides)', '(auf Moodle gelöscht)'],
        ),
    ],
)
def test_changes(send, channel, language, title, texts):
    moved = make_file('reading list.pdf', 'Slides', moved=1)
    moved.new_file = make_file('reading list.pdf', 'General')
    courses = [
        make_course('Economics', [make_file('old exam.pdf', deleted=1)], 102),
        make_course(files=[make_file(), make_file('sheet.pdf', modified=1), moved]),
    ]

    sent = send(channel, 'changes_in_moodle', courses, language=language)

    assert title in sent.title
    assert sent.count == 1
    for text in ['notes.pdf', 'sheet.pdf', *texts]:
        assert text in sent.text
    assert '⚠️' not in sent.title


@all_channels
def test_a_renamed_file_and_a_file_that_moved_inside_its_section(send, channel):
    renamed = make_file('old.pdf', moved=1)
    renamed.new_file = make_file('new.pdf')
    moved = make_file('same.pdf', moved=1, saved_to='/uni/Course/Week 1/Old folder/same.pdf')
    moved.new_file = make_file('same.pdf', saved_to='/uni/Course/Week 1/New folder/same.pdf')

    text = send(channel, 'changes_in_moodle', [make_course(files=[renamed, moved])]).text

    assert 'new.pdf (renamed, was old.pdf)' in text
    assert 'same.pdf (moved, was in Old folder)' in text


@all_channels
@pytest.mark.parametrize(
    ('language', 'title', 'note', 'count'),
    [
        ('en', 'Renamed in Linear Algebra: new.pdf', 'Week 1, was old.pdf', '2 renamed'),
        ('de', 'Umbenannt in Linear Algebra: new.pdf', 'Week 1, hieß old.pdf', '2 umbenannt'),
    ],
)
def test_a_renamed_file_is_not_called_moved(send, channel, language, title, note, count):
    renamed = make_file('old.pdf', moved=1)
    renamed.new_file = make_file('new.pdf')

    one = send(channel, 'changes_in_moodle', [make_course(files=[renamed])], language=language)
    two = send(channel, 'changes_in_moodle', [make_course(files=[renamed, renamed])], language=language)

    assert title in one.title
    assert note in one.text
    assert count in two.title


@all_channels
@pytest.mark.parametrize('state', ['modified', 'deleted'])
def test_the_state_of_a_single_change_stands_only_in_the_title(send, channel, state):
    sent = send(channel, 'changes_in_moodle', [make_course(files=[make_file(**{state: 1})])])

    lines = sent.text.replace(sent.title, '').splitlines()
    assert 'Week 1' in lines
    assert not any(re.search('changed$|deleted on Moodle', line) for line in lines)


@all_channels
def test_a_deleted_post_links_to_its_course(send, channel, tmp_path):
    sent = send(channel, 'changes_in_moodle', [make_course(files=[make_post(tmp_path, deleted=1)])])

    assert 'discuss.php' not in str(sent.items)
    assert 'course/view.php?id=101' in str(sent.items)


@all_channels
@pytest.mark.parametrize(
    ('language', 'title', 'texts'),
    [
        (
            'en',
            '3 downloads failed',
            ['The server did not answer in time.', 'The server refused access (error nopermissions).'],
        ),
        (
            'de',
            '3 Downloads fehlgeschlagen',
            ['Der Server hat nicht rechtzeitig geantwortet.', 'Der Server hat den Zugriff verweigert'],
        ),
    ],
)
def test_failed_downloads(send, channel, language, title, texts):
    tasks = [
        failed_task('a.mp4', TimeoutError()),
        failed_task('b.mp4', TimeoutError()),
        failed_task('plan.pdf', MoodleErrorAnswer('x', 'nopermissions')),
    ]

    sent = send(channel, 'failed_downloads', tasks, language=language)

    assert title in sent.title
    for text in ['a.mp4 (Linear Algebra)', 'plan.pdf (Linear Algebra)', *texts]:
        assert text in sent.text
    has_sign = '⚠️' in sent.title or (channel == 'ntfy' and sent.items[0]['is_problem'])
    assert has_sign == (channel != 'mail')


OWN = LeftOutCourse(101, Reason.NO_CONTENT, True, 'Algebra')
SECOND_OWN = LeftOutCourse(102, Reason.NO_CONTENT, True, 'Databases')
GONE = LeftOutCourse(103, Reason.NOT_SHOWN, name='History')
SECOND_GONE = LeftOutCourse(4711, Reason.NOT_SHOWN)
CLOSED = LeftOutCourse(104, Reason.NO_ACCESS, name='Python')
DAMAGED = LeftOutCourse(105, Reason.NO_CONTENT, name='Logic')
FAULTY = LeftOutCourse(106, Reason.SERVER_FAILS, True, 'Physics')
FAULTY_PUBLIC = LeftOutCourse(107, Reason.SERVER_FAILS, name='Chemistry')
LIST = whole_list_is_refused('It broke')
TITLES_OF_LEFT_OUT_COURSES = [
    ([OWN], 'Course left out: Algebra', 'Kurs ausgelassen: Algebra'),
    ([OWN, SECOND_OWN], '2 courses left out', '2 Kurse ausgelassen'),
    ([OWN, GONE, CLOSED], '3 courses left out', '3 Kurse ausgelassen'),
    ([OWN, LIST], 'Courses left out', 'Kurse ausgelassen'),
    ([GONE], 'Public course left out: History', 'Öffentlicher Kurs ausgelassen: History'),
    ([SECOND_GONE], 'Public course left out: course 4711', 'Öffentlicher Kurs ausgelassen: Kurs 4711'),
    ([GONE, CLOSED], '2 public courses left out', '2 öffentliche Kurse ausgelassen'),
    ([FAULTY], 'Course left out: Physics', 'Kurs ausgelassen: Physics'),
    ([FAULTY_PUBLIC], 'Public course left out: Chemistry', 'Öffentlicher Kurs ausgelassen: Chemistry'),
    ([FAULTY, LIST], 'Courses left out', 'Kurse ausgelassen'),
    ([LIST], 'Your public courses are left out', 'Deine öffentlichen Kurse werden ausgelassen'),
]


@all_channels
@pytest.mark.parametrize(('courses', 'title_en', 'title_de'), TITLES_OF_LEFT_OUT_COURSES)
def test_left_out_courses(send, channel, courses, title_en, title_de):
    english = send(channel, 'left_out_courses', courses)
    german = send(channel, 'left_out_courses', courses, language='de')

    assert title_en in english.title
    assert title_de in german.title
    assert english.text.count('Your files stay. ') == 1
    assert 'sagt es dir nur einmal.' in german.text
    for course in courses:
        if course.reason is not Reason.LIST_REFUSED:
            assert f'ID {course.course_id}' in english.text
    if not any(not course.is_own for course in courses):
        assert 'public' not in english.title.lower() + english.text.lower()
        assert 'öffentlich' not in german.title.lower() + german.text.lower()


def test_a_notification_says_how_to_remove_one_public_course_but_not_the_whole_list(send):
    advice = 'If you do not want it any more, remove it in Moodle-DL under Courses, or run moodle-dl'

    assert f'{advice} --remove-public-course 103.' in send('xmpp', 'left_out_courses', [GONE]).text
    for courses in ([OWN], [whole_list_is_refused('')]):
        assert '--remove-public-course' not in send('xmpp', 'left_out_courses', courses).text


UNREADABLE = LeftOutCourse(
    104, Reason.UNREADABLE_OPTIONS, True, 'Python', unreadable_options=('overwrite_name_with', 'excluded_sections')
)


@all_channels
def test_a_course_with_unreadable_options_names_them_and_the_way(send, channel):
    text = send(channel, 'left_out_courses', [UNREADABLE]).text

    assert 'Python' in text
    assert 'excluded_sections' in text.replace('\\', '')
    assert 'moodle-dl --config' in text
    assert 'tells you this only once' in text
    assert 'Moodle does not give' not in text


def test_the_wizard_is_no_way_for_a_public_course(send):
    public = replace(UNREADABLE, is_own=False)

    text = send('xmpp', 'left_out_courses', [public]).text

    assert 'It leads you to the options.' in text
    assert '--config' not in text
    assert '--remove-public-course' not in text


def test_unreadable_options_stand_before_what_moodle_refuses(send):
    text = send('xmpp', 'left_out_courses', [OWN, UNREADABLE, list_of_public_courses_is_unreadable()]).text

    headings = ['can not read some options', 'which public courses you have chosen', 'Moodle does not give the content']
    assert sorted(headings, key=text.index) == headings
    assert 'tries again each time' in text


def test_left_out_courses_stand_below_their_reason(send):
    sent = send('xmpp', 'left_out_courses', [OWN, SECOND_OWN, GONE, SECOND_GONE, CLOSED, DAMAGED])

    assert [line.strip('*') for line in sent.text.splitlines()[1:] if line] == [
        'Moodle does not give the content of these courses of yours.',
        '- Algebra (ID 101)',
        '- Databases (ID 102)',
        'If it stays like that, open them in your browser and tell the support of your university.',
        'Moodle does not show them. They are gone, or you may not see them.',
        '- History (ID 103)',
        '- ID 4711',
        'Moodle does not let you see its content.',
        '- Python (ID 104)',
        'Moodle does not give its content.',
        '- Logic (ID 105)',
        'If you do not want them any more, remove them in Moodle-DL under Courses, or run moodle-dl'
        ' --remove-public-course NUMBER.',
        'Your files stay. Moodle-DL tries again each time, and tells you only once.',
    ]


@pytest.mark.parametrize(
    ('courses', 'language', 'heading', 'advice'),
    [
        (
            [FAULTY],
            'en',
            'Moodle has had a problem with this course for more than a day.',
            'Open it in your browser and tell the support of your university.',
        ),
        (
            [FAULTY, FAULTY_PUBLIC],
            'en',
            'Moodle has had a problem with these courses for more than a day.',
            'Open them in your browser and tell the support of your university.',
        ),
        (
            [FAULTY],
            'de',
            'Moodle hat seit mehr als einem Tag ein Problem mit diesem Kurs.',
            'Öffne ihn im Browser und sag dem Support deiner Hochschule Bescheid.',
        ),
        (
            [FAULTY, FAULTY_PUBLIC],
            'de',
            'Moodle hat seit mehr als einem Tag ein Problem mit diesen Kursen.',
            'Öffne sie im Browser und sag dem Support deiner Hochschule Bescheid.',
        ),
    ],
)
def test_own_and_public_courses_with_a_lasting_fault_stand_together(send, courses, language, heading, advice):
    sent = send('xmpp', 'left_out_courses', courses, language=language)

    names = [f'- {course.name} (ID {course.course_id})' for course in courses]
    assert [line.strip('*') for line in sent.text.splitlines()[1:] if line][:-1] == [heading, *names, advice]


@all_channels
def test_hundreds_of_left_out_courses_are_one_message(send, channel):
    courses = [
        LeftOutCourse(number, reason, is_own, HOSTILE_NAMES[number % len(HOSTILE_NAMES)])
        for number, (reason, is_own) in enumerate(
            [(Reason.NO_CONTENT, True), (Reason.NOT_SHOWN, False), (Reason.NO_ACCESS, False)] * 100, start=1
        )
    ]

    sent = send(channel, 'left_out_courses', courses)

    assert sent.count == 1
    check_limits(channel, sent)
    assert 'more' in sent.text


def test_a_channel_without_error_reports_hears_nothing_about_left_out_courses(send):
    assert send('telegram', 'left_out_courses', [OWN], channel_options={'send_error_msg': False}) is None


RETRY = 'Moodle-DL tries again next time.'
NOTHING_TO_DO = 'You do not have to do anything.'


@all_channels
@pytest.mark.parametrize(
    ('errors', 'retries', 'has_nothing_to_do'),
    [
        ([TimeoutError()], 1, True),
        ([TimeoutError(), OSError(errno.ENOSPC, 'x')], 1, False),
        ([RuntimeError('strange')], 1, False),
        ([OpenedOnlyOnceError()], 0, False),
        ([PartlyDownloadedActivityError()], 0, False),
        ([MissingCookiesError()], 0, False),
        ([MoodleErrorAnswer('x', 'invalidtoken')], 0, False),
        # The sentence stands below each group for which it is true.
        ([TimeoutError(), MoodleErrorAnswer('x', 'nopermissions'), OpenedOnlyOnceError()], 2, False),
    ],
)
def test_another_try_is_only_promised_where_it_happens(send, channel, errors, retries, has_nothing_to_do):
    sent = send(channel, 'failed_downloads', [failed_task(f'{n}.mp4', error) for n, error in enumerate(errors)])

    assert sent.text.count(RETRY) == retries
    assert (NOTHING_TO_DO in sent.text) == has_nothing_to_do


@all_channels
def test_an_activity_that_arrived_in_part_says_what_to_do_first(send, channel):
    sent = send(channel, 'failed_downloads', [failed_task('Lecture', PartlyDownloadedActivityError('x'))])

    assert 'Not all videos of the activity could be downloaded.' in sent.text
    assert 'first move the videos that you have to another folder' in sent.text


@all_channels
def test_an_unknown_reason_has_its_text_below_the_file(send, channel):
    known_to_moodle = MoodleErrorAnswer('Coding error', 'codingerror')
    known_to_moodle.other_affected_files = 40
    tasks = [failed_task('a.pdf', RuntimeError('strange')), failed_task('b.pdf', known_to_moodle)]

    text = send(channel, 'failed_downloads', tasks, language='de').text

    assert re.search(r'a\.pdf \(Linear Algebra\)\nstrange\n', text)
    assert re.search(r'b\.pdf \(Linear Algebra\)\nCoding error \(codingerror\)\n', text)
    assert text.count('Der Grund ist nicht bekannt.') == 1
    assert 'Other files' not in text


@all_channels
@pytest.mark.parametrize(('module_name', 'shown'), [('Recording', 'Recording'), (None, '?')])
def test_a_failed_file_without_a_name_does_not_stop_the_report(send, channel, module_name, shown):
    task = failed_task(None, TimeoutError())
    task.file.module_name = module_name

    assert f'Download failed: {shown}' in send(channel, 'failed_downloads', [task]).title


@pytest.mark.parametrize(
    ('language', 'button', 'other_way'),
    [('en', '"Log in again"', 'Log out'), ('de', '"Neu anmelden"', 'ab und wieder an')],
)
def test_only_an_expired_login_names_the_button_for_it(send, language, button, other_way):
    expired = RequestRejectedError('x', 'invalidtoken')
    texts = [
        send('mail', 'error', expired, language=language).text,
        send(
            'mail', 'failed_downloads', [failed_task('a', MoodleErrorAnswer('x', 'invalidtoken'))], language=language
        ).text,
        send('mail', 'failed_downloads', [failed_task('a', MissingCookiesError('x'))], language=language).text,
    ]

    assert [button in text for text in texts] == [True, True, False]
    assert [other_way in text for text in texts] == [False, False, True]


@pytest.mark.parametrize(('language', 'button'), [('en', '"Log in again"'), ('de', '"Neu anmelden"')])
def test_a_moodle_that_has_moved_is_named_with_the_way_on(send, language, button):
    text = send('mail', 'error', MovedMoodleError('learn.example'), language=language).text

    assert all(part in text for part in ('learn.example', button, 'moodle-dl --new-token'))


@all_channels
@pytest.mark.parametrize(
    ('language', 'support', 'other_way', 'way_for_some'),
    [
        (
            'en',
            'Tell the support of your university. If you open the file in your browser, do not log in on a page without'
            ' https.',
            'Moodle-DL can load it all the same, but then others could read the key to your account.',
            'Moodle-DL can load some of these files all the same, but then others could read the key to your account.',
        ),
        (
            'de',
            'Sag dem Support deiner Hochschule Bescheid. Wenn du die Datei im Browser öffnest, melde dich nicht auf'
            ' einer Seite ohne https an.',
            'Moodle-DL kann sie trotzdem laden, aber dann könnten andere den Schlüssel zu deinem Konto mitlesen.',
            'Moodle-DL kann einen Teil dieser Dateien trotzdem laden, aber dann könnten andere den Schlüssel zu deinem'
            ' Konto mitlesen.',
        ),
    ],
)
def test_only_a_file_whose_server_can_be_allowed_names_the_option(
    send, channel, language, support, other_way, way_for_some
):
    tasks = [
        failed_task('a.pdf', UnencryptedFileError('files.example', is_led=True)),
        failed_task('b.pdf', UnencryptedFileError('files.example', is_led=False, server_to_allow='files.example')),
    ]

    sent = [send(channel, 'failed_downloads', some, language=language).text for some in (tasks[:1], tasks[1:], tasks)]

    texts = [' '.join(html.unescape(text).split()) for text in sent]
    assert [text.count(support) for text in texts] == [1, 1, 1]
    assert [text.count(other_way) for text in texts] == [0, 1, 0]
    assert [text.count(way_for_some) for text in texts] == [0, 0, 1]
    assert ['--send-token-unencrypted-to' in text for text in texts] == [False, True, True]
    assert all('files.example' not in text for text in texts)


def test_every_kind_of_failure_has_a_sentence_and_only_commands_that_exist(send):
    assert set(_REASONS) == set(DownloadFailureKind)
    assert set(_RUN_FAILURES) == set(RunFailureKind)
    assert {DownloadFailureKind.VIDEO, DownloadFailureKind.PARTLY} <= set(_ADVICE)
    commands = {command for _advice, command in _ADVICE.values() if command}
    login = send('mail', 'error', RequestRejectedError('x', 'invalidtoken')).text
    choice = send('mail', 'error', UnreadableChoiceError('x')).text
    commands |= set(re.findall(r'moodle-dl --[\w-]+', login + choice))

    assert len(commands) == 4
    assert ISSUES_URL not in choice
    # parse_args() would also take the start of an option.
    options = {option for action in get_parser()._actions for option in action.option_strings}
    assert {command.split()[1] for command in commands} <= options


@all_channels
@pytest.mark.parametrize(
    ('kind', 'sentence_en', 'sentence_de'),
    [
        (CommandFailureKind.NOT_FOUND, 'The program was not found', 'Das Programm wurde auf diesem Computer nicht'),
        (CommandFailureKind.NOT_STARTED, 'This computer could not start it', 'Dieser Computer konnte ihn nicht'),
        (CommandFailureKind.EXIT_STATUS, 'It ended with error 128.', 'Er endete mit dem Fehler 128.'),
        (CommandFailureKind.TIME_LIMIT, 'It was ended after one hour', 'Er wurde nach einer Stunde beendet'),
        (CommandFailureKind.KILLED, 'Something else on this computer', 'Etwas anderes auf diesem Computer'),
        (CommandFailureKind.WRONG_ENTRY, 'is not written correctly', 'ist nicht richtig geschrieben'),
    ],
)
def test_failed_command_says_that_the_files_are_saved_and_shows_no_output(
    send, channel, kind, sentence_en, sentence_de
):
    name = '' if kind is CommandFailureKind.WRONG_ENTRY else 'save history.sh'
    error = PostSyncCommandError(kind, name, 128, 'the output')
    english, german = (send(channel, 'error', error, language=language) for language in ('en', 'de'))

    assert 'The command after the download failed' in english.title
    assert 'Der Befehl nach dem Download ist fehlgeschlagen' in german.title
    for sent, saved, sentence in (
        (english, 'Your files are saved', sentence_en),
        (german, 'Deine Dateien sind gespeichert', sentence_de),
    ):
        text = ' '.join(html.unescape(sent.text).split())
        assert saved in text
        assert sentence in text
        assert name in text
        assert 'the output' not in text
        assert sent.count == 1


@all_channels
@pytest.mark.parametrize(
    ('error', 'title_en', 'title_de', 'has_technical_text'),
    [
        (
            RequestRejectedError('x', 'invalidtoken'),
            'Moodle-DL needs you to log in again',
            'Moodle-DL: Bitte melde dich neu an',
            False,
        ),
        (
            MovedMoodleError('learn.example'),
            'Your Moodle has probably moved',
            'Dein Moodle ist wahrscheinlich umgezogen',
            False,
        ),
        (
            MovedMoodleError('learn.example', is_temporary=True),
            'Moodle is redirecting to another address at the moment',
            'Moodle leitet gerade auf eine andere Adresse um',
            False,
        ),
        (
            UnencryptedMoodleError('http://m.example/?key=1'),
            'Moodle wants to go on without encryption',
            'Moodle will ohne Verschlüsselung weitermachen',
            False,
        ),
        (BadStatusError(500, 'x'), 'Moodle has a problem at the moment', 'Moodle hat gerade ein Problem', True),
        (ConnectionError('no host'), 'Moodle cannot be reached', 'Moodle ist nicht erreichbar', True),
        (
            PermissionError(errno.EACCES, 'no'),
            'Moodle-DL may not save anything',
            'Moodle-DL darf nichts speichern',
            True,
        ),
        (OSError(errno.ENOSPC, 'x'), 'No space left for Moodle-DL', 'Kein Platz mehr für Moodle-DL', False),
        (
            sqlite3.DatabaseError('file is not a database'),
            'Moodle-DL can not read its database',
            'Moodle-DL kann seine Datenbank nicht lesen',
            True,
        ),
        (
            UnreadableChoiceError('download_course_ids must be a list'),
            'Moodle-DL can not read your choice of courses',
            'Moodle-DL kann deine Kursauswahl nicht lesen',
            True,
        ),
        (KeyError('timemodified'), 'Moodle-DL stopped unexpectedly', 'Moodle-DL wurde unerwartet beendet', True),
    ],
)
def test_errors_of_a_run(send, channel, error, title_en, title_de, has_technical_text):
    for language, title in (('en', title_en), ('de', title_de)):
        sent = send(channel, 'error', error, language=language)

        assert title in sent.title
        assert (f'{type(error).__name__} {error}' in sent.text) == has_technical_text


@all_channels
@pytest.mark.parametrize(
    ('language', 'title'), [('en', 'Test message from Moodle-DL'), ('de', 'Testnachricht von Moodle-DL')]
)
def test_test_message(send, channel, language, title):
    sent = send(channel, 'test', language=language)

    assert title in sent.title
    assert sent.count == 1


@all_channels
@all_languages
def test_the_last_line_is_only_in_mails(send, channel, language):
    for what, subject in (('changes_in_moodle', [make_course(files=[make_file()])]), ('test', None)):
        sent = send(channel, what, subject, language=language)

        assert (LAST_LINE[language] in str(sent.items)) == (channel == 'mail')


@all_channels
def test_the_own_name_of_a_course_is_used(send, channel):
    options = {'101': {'overwrite_name_with': 'LA one'}}
    changes = send(channel, 'changes_in_moodle', [make_course(files=[make_file()])], options_of_courses=options)
    failures = send(channel, 'failed_downloads', [failed_task('a.mp4', TimeoutError())], options_of_courses=options)

    assert 'LA one: notes.pdf' in changes.title
    assert 'a.mp4 (LA one)' in failures.text


@all_channels
def test_links_never_contain_the_login_of_the_address_of_moodle(send, channel, tmp_path):
    address = {'moodle_domain': 'student:secretpassword@moodle.invalid', 'moodle_path': '/'}
    post_address = 'https://student:secretpassword@moodle.invalid/mod/forum/discuss.php?d=5#p4711'
    courses = [make_course(files=[make_file(), make_file('b.pdf')]), make_course('Economics', [make_file()], 102)]

    post = send(
        channel,
        'changes_in_moodle',
        [make_course(files=[make_post(tmp_path, content_fileurl=post_address)])],
        **address,
    )
    one_course = send(channel, 'changes_in_moodle', courses[:1], **address)
    two_courses = send(channel, 'changes_in_moodle', courses, **address)

    assert '://moodle.invalid/mod/forum/discuss.php?d=5#p4711' in str(post.items)
    assert '://moodle.invalid/course/view.php?id=101' in str(one_course.items)
    for sent in (post, one_course, two_courses):
        assert 'secretpassword' not in str(sent.items)


@pytest.mark.parametrize('address', ['javascript:alert(1)', 'http://[broken', '/relative', ''])
def test_a_post_with_a_strange_address_links_to_its_course(send, tmp_path, address):
    sent = send('telegram', 'changes_in_moodle', [make_course(files=[make_post(tmp_path, content_fileurl=address)])])

    assert 'course/view.php?id=101' in sent.text
    assert address == '' or f'href="{address}' not in sent.text


# ---------------------------- Texts of posts and pages ------------------------------------


@all_channels
def test_the_only_post_comes_with_its_text(send, channel, tmp_path):
    sent = send(channel, 'changes_in_moodle', [make_course(files=[make_post(tmp_path)])])

    assert 'New post in Linear Algebra: Exam date' in sent.title
    assert 'Anna Berger in Announcements' in sent.text
    assert 'the exam is on Monday.' in sent.text
    assert 'discuss.php?d=5#p4711' in str(sent.items)


@all_channels
def test_texts_are_cut_unless_the_user_wants_them_whole(send, channel, tmp_path):
    course = make_course(files=[make_post(tmp_path, 'word ' * 3000 + 'finish')])

    short = send(channel, 'changes_in_moodle', [course])
    whole = send(channel, 'changes_in_moodle', [course], complete_texts_in_notifications=True)

    assert short.count == 1
    assert 'The text goes on in the file post.md.' in short.text
    assert short.text.count('word') < 400
    assert whole.text.count('word') == 3000
    assert whole.text.count('finish') == 1
    assert whole.count == 1 if channel == 'mail' else whole.count > 3


@all_channels
def test_a_text_beside_other_news_only_comes_if_the_user_wants_all_texts(send, channel, tmp_path):
    course = make_course(files=[make_post(tmp_path), make_file(module_id=2)])

    short = send(channel, 'changes_in_moodle', [course])
    whole = send(channel, 'changes_in_moodle', [course], complete_texts_in_notifications=True)

    assert 'Post "Exam date" by Anna Berger' in short.text
    assert 'on Monday' not in short.text
    assert 'on Monday' in whole.text


def make_things_that_hang_on_the_post() -> list[File]:
    place = {'content_filepath': '/26-01-11 Exam date', 'module_name': 'Announcements'}
    return [
        make_file('https://a.invalid/map', content_type='description-url', module_modname='url-forum', **place),
        make_file('plan.png', content_type='embedded_file', module_modname='embedded-forum', **place),
    ]


@all_channels
def test_a_post_with_a_picture_and_a_link_is_still_the_only_news(send, channel, tmp_path):
    changes = [make_course(files=[*make_things_that_hang_on_the_post(), make_post(tmp_path)])]

    sent = send(channel, 'changes_in_moodle', changes)
    complete = send(channel, 'changes_in_moodle', changes, complete_lists_in_notifications=True)

    assert 'New post in Linear Algebra: Exam date' in sent.title
    assert 'the exam is on Monday.' in sent.text
    assert '- plan.png' in sent.text
    assert 'a.invalid/map' not in sent.text
    assert 'a.invalid/map' in complete.text


@all_channels
def test_a_description_with_a_link_and_a_picture_keeps_its_text(send, channel, tmp_path):
    label = {'module_modname': 'label', 'module_name': 'Rules'}
    text = make_post(tmp_path, 'Read the rules.', content_filepath='/', **label)
    text.content_filename = 'Rules'
    things = [
        make_file('https://a.invalid/rules', content_type='description-url', module_modname='url-label'),
        make_file('plan.png', content_type='embedded_file', module_modname='embedded-label'),
    ]

    alone = send(channel, 'changes_in_moodle', [make_course(files=[*things, text])])
    with_a_sheet = send(channel, 'changes_in_moodle', [make_course(files=[*things, text, make_file('sheet.pdf')])])

    assert 'New in Linear Algebra: Rules' in alone.title
    assert 'Read the rules.' in alone.text
    assert 'Read the rules.' not in with_a_sheet.text


@all_channels
def test_a_page_with_a_picture_in_a_folder_keeps_its_text(send, channel, tmp_path):
    path = tmp_path / 'Plan.html'
    path.write_text('<p>Bring a <b>laptop</b>, please.</p>', encoding='utf-8')
    page = make_file('Plan.html', content_type='html', module_modname='page', saved_to=str(path))
    picture = make_file('map.png', content_type='page_file', module_modname='page', content_filepath='/sub/')

    sent = send(channel, 'changes_in_moodle', [make_course(files=[picture, page])])

    assert 'Bring a laptop, please.' in sent.text


@all_channels
def test_a_file_of_another_activity_does_not_hang_on_a_post(send, channel, tmp_path):
    things = [*make_things_that_hang_on_the_post(), make_file(module_id=2)]

    sent = send(channel, 'changes_in_moodle', [make_course(files=[*things, make_post(tmp_path)])])

    assert 'Linear Algebra: 4 new' in sent.title
    assert 'on Monday' not in sent.text


@all_channels
def test_a_text_that_can_not_be_read_does_not_stop_the_message(send, channel, tmp_path):
    post = make_post(tmp_path, saved_to=str(tmp_path / 'gone.md'))

    assert 'Exam date' in send(channel, 'changes_in_moodle', [make_course(files=[post])]).title


@all_channels
@pytest.mark.parametrize('line', ['word ' * 15 + '\n\n', 'a  \n', 'x' * 1000 + ' '])
def test_the_work_grows_with_the_length_of_a_whole_text(send, channel, tmp_path, line):
    def send_text(length):
        post = make_post(tmp_path, (line * length)[:length])
        send(channel, 'changes_in_moodle', [make_course(files=[post])], complete_texts_in_notifications=True)

    check_that_work_grows_with_length(send_text)


@all_channels
@pytest.mark.parametrize('line', ['word ' * 15 + '\n\n', 'a  \n', 'x' * 1000 + ' '])
def test_a_whole_book_is_sent_and_says_where_it_goes_on(send, channel, tmp_path, line):
    post = make_post(tmp_path, line * (2 * LONGEST_TEXT // len(line)))

    sent = send(channel, 'changes_in_moodle', [make_course(files=[post])], complete_texts_in_notifications=True)

    assert 'The text goes on in the file post.md.' in sent.text
    check_limits(channel, sent)


@all_channels
def test_a_page_whose_text_was_not_reached_says_where_it_is(send, channel, tmp_path):
    path = tmp_path / 'Plan.html'
    path.write_text(f'<style>{"p{}" * LONGEST_TEXT}</style><p>Exam on Monday</p>', encoding='utf-8')
    page = make_file('Plan.html', content_type='html', module_modname='page', saved_to=str(path))

    sent = send(channel, 'changes_in_moodle', [make_course(files=[page])])

    assert 'The text goes on in the file Plan.html.' in sent.text


@all_channels
def test_an_address_in_a_text_is_never_cut(send, channel, tmp_path):
    address = 'https://a.invalid/' + 'x' * 1600
    text = f'one word {address} end'

    sent = send(channel, 'changes_in_moodle', [make_course(files=[make_post(tmp_path, text)])])

    assert 'word ...' in sent.text
    assert 'a.invalid/x' not in sent.text


@all_channels
@pytest.mark.parametrize('start', ['\u8bf7\u770b https://a.invalid/x\u3002', 'https://a.invalid/x'])
def test_a_text_without_spaces_after_an_address_is_not_lost(send, channel, tmp_path, start):
    post = make_post(tmp_path, start + '\u5b57y' * 1000)

    assert send(channel, 'changes_in_moodle', [make_course(files=[post])]).text.count('\u5b57') > 200


def test_a_text_that_is_one_long_address_is_not_empty(send, tmp_path):
    post = make_post(tmp_path, 'https://a.invalid/' + 'x' * 3000)

    assert 'https://a.invalid/xxx' in send('telegram', 'changes_in_moodle', [make_course(files=[post])]).text


@pytest.mark.parametrize('length', range(50, 62))
def test_a_cut_name_ends_with_a_whole_emoji(send, length):
    family = '\U0001f468\u200d\U0001f469\u200d\U0001f467'
    course = make_course(files=[make_file('x' * length + family * 20)])

    title = send('telegram', 'changes_in_moodle', [course]).title

    assert '\u200d...' not in title
    assert not re.search('(?<!\u200d)\U0001f468\\.\\.\\.', title)


@all_channels
@pytest.mark.parametrize('length', [490, 600, 5000])
def test_an_address_of_any_length_ends_and_keeps_the_limits(send, channel, tmp_path, length):
    address = 'https://a.invalid/?' + '&' * (length - 19)

    sent = send(channel, 'changes_in_moodle', [make_course(files=[make_post(tmp_path, content_fileurl=address)])])

    check_limits(channel, sent)
    assert 'the exam is on Monday.' in sent.text
    assert ('Open the post on Moodle' in str(sent.items)) == (length < 500)


# ---------------------------- Long lists ------------------------------------


def many_courses(count, files_per_course):
    return [
        make_course(f'Course {c:03}', [make_file(f'file {c:03}-{f:03}.pdf') for f in range(files_per_course)], c)
        for c in range(1, count + 1)
    ]


@all_channels
@pytest.mark.parametrize(('courses', 'files'), [(1, 400), (2, 200), (12, 40), (150, 3)])
def test_hundreds_of_files_are_one_short_message_or_all_of_them(send, channel, courses, files):
    changes = many_courses(courses, files)
    names = {file.content_filename for course in changes for file in course.files}

    short = send(channel, 'changes_in_moodle', changes)
    complete = send(channel, 'changes_in_moodle', changes, complete_lists_in_notifications=True)

    assert short.count == 1
    assert str(courses * files) in short.title
    assert re.search(r'and \d+ more', short.text)
    assert len(set(re.findall(r'file \d{3}-\d{3}\.pdf', short.text))) < len(names)
    assert set(re.findall(r'file \d{3}-\d{3}\.pdf', complete.text)) == names
    assert complete.count == 1 if channel == 'mail' else complete.count > 1


@all_channels
def test_never_leaves_out_exactly_one(send, channel):
    limit = {'mail': 25, 'ntfy': 5}.get(channel, 8)

    all_shown = send(channel, 'changes_in_moodle', many_courses(1, limit + 1)).text
    some_hidden = send(channel, 'changes_in_moodle', many_courses(1, limit + 2)).text

    assert 'more' not in all_shown
    assert 'and 2 more' in some_hidden


@all_channels
def test_many_failed_downloads_are_one_message_and_all_are_counted(send, channel):
    refused_by_moodle = MoodleErrorAnswer('x', 'invalidtoken')
    refused_by_moodle.other_affected_files = 40
    tasks = [failed_task(f'{n}.pdf', RuntimeError(f'reason {n}')) for n in range(100)]
    tasks += [failed_task('all.pdf', refused_by_moodle)]

    sent = send(channel, 'failed_downloads', tasks)

    assert '141 downloads failed' in sent.title
    assert sent.count == 1


# ---------------------------- Hostile names and limits ------------------------------------


class TagsOf(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.tags = []
        self.open_tags = []
        self.addresses = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.addresses += [value for name, value in attrs if name in ('href', 'src')]
        if tag not in ('meta', 'img', 'br'):
            self.open_tags.append(tag)

    def handle_endtag(self, tag):
        assert self.open_tags.pop() == tag


def check_limits(channel, sent):
    for item in sent.items:
        if channel == 'telegram':
            assert len(item.encode('utf-16-le')) // 2 <= 4096
            parsed = TagsOf(item)
            assert set(parsed.tags) <= {'b', 'a', 'blockquote', 'pre'}
            assert parsed.open_tags == []
            assert not any('evil' in address for address in parsed.addresses)
        elif channel == 'discord':
            embeds = item.get('embeds', [])
            texts = [item.get('content', ''), *(embed['description'] for embed in embeds)]
            assert len(embeds) <= 10
            assert sum(len(text.encode('utf-16-le')) // 2 for text in texts[1:]) <= 4096
            assert len(texts[0]) <= 2000
            # Without a backslash before the bracket it would be a link, except in code.
            outside_code = [re.sub(r'```.*?```', '', text, flags=re.DOTALL) for text in texts]
            assert not any(re.search(r'(?<!\\)\]\(https://evil', text) for text in outside_code)
        elif channel == 'ntfy':
            assert 0 < len(item['message'].encode()) <= 4096
            assert '\n' not in item['title']
        elif channel == 'xmpp':
            assert len(item) <= 4096
        else:
            subject, _plain, page = item
            assert len(subject.splitlines()) == 1
            assert len(subject) < 200
            parsed = TagsOf(page)
            assert parsed.open_tags == []
            assert 'script' not in parsed.tags
            assert not any('evil' in address for address in parsed.addresses)
        json.dumps(str(item)).encode()


@all_channels
@pytest.mark.parametrize('is_complete', [False, True])
def test_hostile_names_do_no_harm(send, channel, is_complete, tmp_path):
    files = [make_file(name, name) for name in HOSTILE_NAMES]
    text = '\n'.join(HOSTILE_NAMES).replace('\ud800', '')
    posts = [make_post(tmp_path, text, module_name=name) for name in HOSTILE_NAMES]
    options = {'complete_lists_in_notifications': is_complete, 'complete_texts_in_notifications': is_complete}

    for name in HOSTILE_NAMES:
        for changed in ([make_file(name)], posts[:1], [*files, *posts]):
            check_limits(channel, send(channel, 'changes_in_moodle', [make_course(name, changed)], **options))
        check_limits(channel, send(channel, 'error', RuntimeError(name), **options))
    courses = [make_course(name, files, number) for number, name in enumerate(HOSTILE_NAMES * 3)]
    check_limits(channel, send(channel, 'changes_in_moodle', courses, **options))
    tasks = [failed_task(name, RuntimeError(name), name) for name in HOSTILE_NAMES]
    check_limits(channel, send(channel, 'failed_downloads', tasks, **options))


def test_telegram_shows_tags_of_others_as_text(send):
    sent = send('telegram', 'changes_in_moodle', [make_course('A <b>x</b> & B', [make_file()])])

    assert '<b>New in A &lt;b&gt;x&lt;/b&gt; &amp; B: notes.pdf</b>' in sent.text


@pytest.mark.parametrize(
    ('text', 'escaped'),
    [
        ('a_b *c* [d](e)', r'a\_b \*c\* \[d\](e)'),
        ('see https://a.invalid/x_y_z now_', r'see https://a.invalid/x_y_z now\_'),
        ('1. Intro\n- point\n+ x', '1\\. Intro\n\\- point\n\\+ x'),
        ('Version 1.5 - final', 'Version 1.5 - final'),
    ],
)
def test_discord_shows_markdown_of_others_as_text(text, escaped):
    assert DiscordFormatter().escape(text) == escaped


def test_a_name_never_ends_the_link_of_a_course_in_discord(send):
    course = make_course('https://a.invalid](http://evil.invalid/x)', [make_file()])

    sent = send('discord', 'changes_in_moodle', [course, make_course('B', [make_file()], 102)])

    assert r'\](http\://evil.invalid/x)' in sent.text
    assert '](http://evil' not in sent.text


def test_no_message_loads_a_picture_from_a_foreign_host(send, tmp_path):
    course = make_course(files=[make_post(tmp_path, '![x](https://evil.invalid/pixel.png)'), make_file()])
    for channel in CHANNELS:
        sent = send(channel, 'changes_in_moodle', [course], complete_texts_in_notifications=True)

        for forbidden in ('imgur', 'pixel.png', 'avatar_url', 'icon_url'):
            assert forbidden not in str(sent.items)


# ---------------------------- Options ------------------------------------


@pytest.mark.parametrize('channel', ['discord', 'ntfy'])
def test_an_existing_channel_without_the_option_reports_no_problems(workdir, fake_moodle, monkeypatch, channel):
    config, _opts = load_configured(workdir, fake_moodle, **{channel: CHANNELS[channel]})
    service_class = get_service_class(channel)
    monkeypatch.setattr(service_class, 'deliver', lambda *_: pytest.fail('nothing may be sent'))

    service_class(config).notify_about_error(KeyError('x'))
    service_class(config).notify_about_failed_downloads([failed_task('a.pdf', TimeoutError())])


@all_channels
def test_problems_can_be_switched_off(send, channel):
    assert send(channel, 'error', KeyError('x'), channel_options={'send_error_msg': False}) is None


@pytest.mark.parametrize('value', ['perhaps', 7, None, [True]])
def test_a_wrong_value_of_an_option_is_reported_and_ignored(send, caplog, value):
    sent = send('telegram', 'changes_in_moodle', many_courses(1, 50), complete_lists_in_notifications=value)

    assert 'and 42 more' in sent.text
    assert caplog.text.count('complete_lists_in_notifications in config.json must be true or false') == 1


def test_the_log_is_named_only_if_there_is_one(send, workdir, fake_moodle):
    assert 'MoodleDL.log' not in send('mail', 'error', KeyError('x')).text

    config, opts = load_configured(workdir, fake_moodle, language='en')
    opts.log_to_file = True
    delivered = []
    service = get_service_class('mail')(config, CHANNELS['mail'])
    service.deliver = delivered.extend
    service.notify_about_error(KeyError('x'))

    assert re.search(r'The log has more details: .*MoodleDL\.log', delivered[0][1])


# ---------------------------- Mail ------------------------------------


class VisibleTextOf(HTMLParser):
    "The visible text of a mail, with the colours of each part"

    WITHOUT_END = ('meta', 'img', 'br')

    def __init__(self, page, is_dark):
        super().__init__()
        style = re.search('<style>(.*?)</style>', page)[1]
        self.dark_colors = {
            (name, kind): color for name, kind, color in re.findall(r'\.([\w-]+){([\w-]+):(#\w+)!important}', style)
        }
        self.is_dark = is_dark
        # Tag, text colour, ground, whether it is visible
        self.stack = [('', '#000000', '#FFFFFF', True)]
        self.parts = []
        self.addresses = []
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        style = attrs.get('style', '')
        _tag, color, ground, is_visible = self.stack[-1]
        color = self._find_color('color', attrs, color)
        ground = self._find_color('background-color', attrs, ground)
        is_visible = is_visible and tag not in ('style', 'title') and 'display:none' not in style
        self.addresses.append(attrs.get('href'))
        if tag not in self.WITHOUT_END:
            self.stack.append((tag, color, ground, is_visible))

    def _find_color(self, kind, attrs, inherited):
        if self.is_dark:
            for name in attrs.get('class', '').split():
                if (name, kind) in self.dark_colors:
                    return self.dark_colors[name, kind]
        found = re.search(rf'(?:^|;){kind}:(#\w+)', attrs.get('style', ''))
        return found[1] if found else inherited

    def handle_endtag(self, tag):
        assert self.stack.pop()[0] == tag

    def handle_data(self, data):
        _tag, color, ground, is_visible = self.stack[-1]
        if is_visible and data.strip():
            self.parts.append((data, color, ground))

    @property
    def text(self):
        return ''.join(text for text, _color, _ground in self.parts)


def full_message(kind) -> Message:
    "Every field has a text of its own."
    entries = [
        Entry(
            f'<name of {state}>',
            f'<note of {state}>',
            f'<place of {state}>',
            f'<place and note of {state}>',
            state,
            f'<label of {state}>',
            f'<technical text of {state}>',
            f'<text of {state}>',
        )
        for state in State
    ]
    return Message(
        kind,
        '<title>',
        '<preview>',
        ['<paragraph>'],
        [Group('<heading>', 'https://a.invalid/course', entries, '<more in group>', '<advice of group>')],
        '<more>',
        '<text>',
        '<text note>',
        Link('<link>', 'https://a.invalid/post'),
        '<advice>',
        '<technical heading>',
        '<technical text>',
        '<log note>',
        '<hint>',
        '<kind name>',
        '<heading of advice>',
        '<last line>',
    )


def texts_in(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [text for item in value for text in texts_in(item)]
    return (
        [text for field in fields(value) for text in texts_in(getattr(value, field.name))]
        if is_dataclass(value)
        else []
    )


@pytest.mark.parametrize('kind', MessageKind)
def test_no_part_of_a_message_is_missing_in_a_mail(kind):
    message = full_message(kind)
    page = write_html(message, 'en')
    visible = VisibleTextOf(page, is_dark=False)
    is_problem = kind == MessageKind.PROBLEM
    # These have their place in one kind of mail.
    only_in = {
        'advice of group': is_problem,
        'technical text of': is_problem,
        'text of State': not is_problem,
        'label of': not is_problem,
        'place and note of': not is_problem,
        'a.invalid/course': not is_problem,
    }
    only_in_other_channels = ('<note of', '<place of')

    for text in texts_in(message):
        if text.startswith(only_in_other_channels) or not all(
            is_there for part, is_there in only_in.items() if part in text
        ):
            continue
        if text == '<preview>':
            assert html.escape(text) in page
        else:
            assert text in visible.text or text in visible.addresses, text

    plain_text = write_plain_text(message)
    for text in texts_in(message):
        only_in_html = ('<preview>', '<kind name>', '<heading of advice>', '<place', '<label')
        if text == 'https://a.invalid/course' and kind != MessageKind.CHANGES:
            continue
        assert text in plain_text or text.startswith(only_in_html), text


@pytest.mark.parametrize('kind', MessageKind)
@pytest.mark.parametrize('is_dark', [False, True])
def test_every_text_of_a_mail_has_enough_contrast(kind, is_dark):
    page = VisibleTextOf(write_html(full_message(kind), 'en'), is_dark)

    too_low = {(text, color, ground) for text, color, ground in page.parts if contrast(color, ground) < 4.5}

    assert too_low == set()
    _text, _color, ground_of_title = next(part for part in page.parts if part[0] == '<title>')
    assert (luminance(ground_of_title) < 0.1) == is_dark


def test_a_mail_keeps_the_indentation_of_code(send, tmp_path):
    post = make_post(tmp_path, 'Code:\n\n    if x:\n        print(1)')

    page = send('mail', 'changes_in_moodle', [make_course(files=[post])]).items[0][2]

    assert 'if x:<br>&nbsp;&nbsp;&nbsp;&nbsp;print(1)' in page


@pytest.mark.parametrize(
    ('error', 'folder'),
    [
        (OSError(errno.ENOSPC, 'x'), 'downloads'),
        (PermissionError(errno.EACCES, 'x', '{base}/other/Cookies.txt'), 'other'),
        (sqlite3.OperationalError('readonly'), 'misc'),
    ],
)
def test_the_advice_names_the_folder_with_the_problem(send, tmp_path, error, folder):
    if isinstance(error, sqlite3.Error):
        error.sqlite_errorcode = sqlite3.SQLITE_READONLY
    elif error.filename:
        error.filename = error.filename.format(base=tmp_path)
    paths = {'download_path': str(tmp_path / 'downloads'), 'misc_files_path': str(tmp_path / 'misc')}

    text = send('mail', 'error', error, **paths).text

    assert f'{tmp_path / folder} ' in text


def test_a_mail_with_many_courses_is_not_cut_by_gmail(send):
    long_name = 'Introduction to Business Administration and Economics for Engineers (winter term 2026)'
    courses = [
        make_course(f'{number} {long_name}', [make_file(f'{n} {long_name}.pdf', long_name) for n in range(20)], number)
        for number in range(1, 100)
    ]

    sent = send('mail', 'changes_in_moodle', courses)

    assert len(sent.items[0][2].encode()) < 102_000
    assert re.search(r'and \d+ more courses', sent.text)


@pytest.mark.parametrize('refusal', [(552, b'too large'), (554, b'5.3.4 Message too big')])
def test_a_mail_that_is_too_large_is_sent_once_more_without_the_complete_lists(configured, mails, caplog, refusal):
    mails.refusal = refusal
    config, _opts = configured
    config.set_property('language', 'en')
    config.set_property('complete_lists_in_notifications', True)
    mails.longest = 50_000
    service = get_service_class('mail')(config, CHANNELS['mail'])

    service.notify_about_changes_in_moodle(many_courses(1, 400))

    assert len(mails) == 1
    assert 'and 375 more' in str(mails[0])
    assert 'too large' in caplog.text


def test_a_mail_that_is_always_too_large_is_an_error(configured, mails):
    mails.longest = 10

    with pytest.raises(RuntimeError, match='too large'):
        get_service_class('mail')(configured[0], CHANNELS['mail']).send_test_message()


def test_a_mail_names_its_date_and_that_a_program_wrote_it(configured, mails):
    get_service_class('mail')(configured[0], CHANNELS['mail']).send_test_message()

    assert mails[0]['Date']
    assert mails[0]['Auto-Submitted'] == 'auto-generated'


@pytest.fixture
def mails(monkeypatch):
    "The mails that a fake SMTP server got"

    class Received(list):
        longest = None
        refusal = (552, b'too large')

    received = Received()

    class FakeSmtp:
        def __init__(self, *_args, **_kwargs):
            pass

        def quit(self):
            pass

        def close(self):
            pass

        def starttls(self, **_kwargs):
            pass

        def login(self, *_args):
            pass

        def send_message(self, message):
            if received.longest is not None and len(message.as_string()) > received.longest:
                raise smtplib.SMTPDataError(*received.refusal)
            received.append(message_from_string(message.as_string()))

    monkeypatch.setattr(mail_shooter, 'SmtpConnection', FakeSmtp)
    return received


@all_languages
def test_every_picture_of_a_mail_is_attached(configured, mails, language):
    config, _opts = configured
    config.set_property('language', language)
    service = get_service_class('mail')(config, CHANNELS['mail'])

    service.notify_about_changes_in_moodle([make_course(files=[make_file()])])
    service.notify_about_error(KeyError('x'))
    service.notify_about_failed_downloads([failed_task('a.pdf', TimeoutError())])
    service.send_test_message()

    assert len(mails) == 4
    for mail in mails:
        parts = {part.get_content_type(): part for part in mail.walk()}
        page = parts['text/html'].get_payload(decode=True).decode()
        attached = [part['Content-ID'].strip('<>') for part in mail.walk() if part['Content-ID']]
        assert re.findall(r'src="([^"]*)"', page) == [f'cid:{content_id}' for content_id in attached]
        assert parts['image/png'].get_payload(decode=True).startswith(b'\x89PNG')
        assert f'<html lang="{language}">' in page
        assert LAST_LINE[language] in html.unescape(page)
        assert LAST_LINE[language] in parts['text/plain'].get_payload(decode=True).decode()


@pytest.mark.parametrize(
    ('sender', 'shown'),
    [('moodle@example.org', 'Moodle-DL <moodle@example.org>'), ('My Bot <b@example.org>', 'My Bot <b@example.org>')],
)
def test_the_sender_of_a_mail_has_a_name(configured, mails, sender, shown):
    service = get_service_class('mail')(configured[0], {**CHANNELS['mail'], 'sender': sender})

    service.send_test_message()

    assert mails[0]['From'] == shown
