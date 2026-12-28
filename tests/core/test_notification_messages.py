"""What each channel sends for each kind of message, without sending it."""

import errno
import html
import json
import re
from email import message_from_string
from html.parser import HTMLParser
from types import SimpleNamespace

import pytest

from moodle_dl.moodle.error_answers import MoodleErrorAnswer
from moodle_dl.moodle.request_helper import RequestRejectedError
from moodle_dl.notifications import REMOTE_SERVICES, get_service_class, send_test_message
from moodle_dl.notifications.discord.discord_formatter import DiscordFormatter
from moodle_dl.notifications.mail import mail_shooter
from moodle_dl.notifications.readable_text import html_to_text, markdown_to_text
from moodle_dl.types import Course, File, TaskStatus
from tests.conftest import load_configured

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
    course = Course(course_id, name, list(files))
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
        (ConnectionError('x'), 'Moodle cannot be reached', 'Moodle ist nicht erreichbar', False),
        (OSError(errno.ENOSPC, 'x'), 'No space left for Moodle-DL', 'Kein Platz mehr für Moodle-DL', False),
        (KeyError('timemodified'), 'Moodle-DL stopped unexpectedly', 'Moodle-DL wurde unerwartet beendet', True),
    ],
)
def test_errors_of_a_run(send, channel, error, title_en, title_de, has_technical_text):
    for language, title in (('en', title_en), ('de', title_de)):
        sent = send(channel, 'error', error, language=language)

        assert title in sent.title
        assert ("KeyError 'timemodified'" in sent.text) == has_technical_text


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
def test_a_file_of_another_activity_does_not_hang_on_a_post(send, channel, tmp_path):
    things = [*make_things_that_hang_on_the_post(), make_file(module_id=2)]

    sent = send(channel, 'changes_in_moodle', [make_course(files=[*things, make_post(tmp_path)])])

    assert 'Linear Algebra: 4 new' in sent.title
    assert 'on Monday' not in sent.text


@all_channels
def test_a_text_that_can_not_be_read_does_not_stop_the_message(send, channel, tmp_path):
    post = make_post(tmp_path, saved_to=str(tmp_path / 'gone.md'))

    assert 'Exam date' in send(channel, 'changes_in_moodle', [make_course(files=[post])]).title


@pytest.mark.parametrize(
    ('markdown', 'text'),
    [
        ('A long line that was\nbroken here.\n\nNext', 'A long line that was broken here.\n\nNext'),
        ('Dear all,  \nregards', 'Dear all,\nregards'),
        ('# Title\n  * one\n  * two', 'Title\n  - one\n  - two'),
        ('**Bold** and _italic_, snake_case_name, 1\\. x', 'Bold and italic, snake_case_name, 1. x'),
        ('[Page](https://a.invalid/x) and [notes](notes.pdf)', 'Page (https://a.invalid/x) and notes'),
        ('[https://a.invalid](https://a.invalid) ![pic](pic.png)', 'https://a.invalid pic'),
        ('', ''),
    ],
)
def test_saved_texts_become_readable(markdown, text):
    assert markdown_to_text(markdown) == text


def test_a_page_becomes_readable_without_its_scripts():
    page = '<style>p{}</style><script>alert(1)</script><h1>Plan</h1><p>One <b>two</b></p><ul><li>three</li></ul>'

    assert html_to_text(page) == 'Plan\n\nOne two\n\n  - three'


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


@pytest.mark.parametrize('value', ['yes', 1, None, [True]])
def test_a_wrong_value_of_an_option_is_reported_and_ignored(send, caplog, value):
    sent = send('telegram', 'changes_in_moodle', many_courses(1, 50), complete_lists_in_notifications=value)

    assert 'and 42 more' in sent.text
    assert 'complete_lists_in_notifications in config.json must be true or false' in caplog.text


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


@pytest.fixture
def mails(monkeypatch):
    "The mails that a fake SMTP server got"
    received = []

    class FakeSmtp:
        def __init__(self, *_args, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def starttls(self, **_kwargs):
            pass

        def login(self, *_args):
            pass

        def send_message(self, message):
            received.append(message_from_string(message.as_string()))

    monkeypatch.setattr(mail_shooter.smtplib, 'SMTP', FakeSmtp)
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
