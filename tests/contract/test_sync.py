"""A sync brings the same files, entries, messages and requests in every way."""

import json
import sqlite3
from collections import Counter
from contextlib import closing

import pytest

from tests.conftest import write_config
from tests.fake_forum import CREATED, Forum
from tests.fake_moodle import TOKEN, file_error, resource_module, section

PDF = b'%PDF-1.4 sheet\n'
SHEET = 'Analysis/Week 1/sheet.pdf'
NOTES = 'Analysis/Week 1/notes.pdf'
NOTES_ADDRESS = '9/mod_resource/content/1/notes.pdf'
NOBODY_LISTENS = 'http://127.0.0.1:1'
LISTS_OF_ACTIVITIES = {
    'mod_assign_get_assignments',
    'mod_data_get_databases_by_courses',
    'mod_folder_get_folders_by_courses',
    'mod_forum_get_forums_by_courses',
    'mod_lesson_get_lessons_by_courses',
    'mod_page_get_pages_by_courses',
    'mod_quiz_get_quizzes_by_courses',
    'mod_workshop_get_workshops_by_courses',
}


@pytest.fixture
def forum(fake_moodle):
    return Forum(fake_moodle, 2)


@pytest.fixture
def site(fake_moodle, forum):
    "A course with two files, and one with a forum"
    modules = []
    for module_id, name, address in (
        (701, 'sheet.pdf', '8/mod_resource/content/1/sheet.pdf'),
        (702, 'notes.pdf', NOTES_ADDRESS),
    ):
        url = fake_moodle.add_file(address, PDF)
        modules.append(resource_module(module_id, name, url, name, len(PDF), 1))
    fake_moodle.add_course(202, 'Analysis', [section(21, 'Week 1', modules)])
    return fake_moodle


@pytest.fixture
def config_path(way, workdir, site, messenger):
    way.send_telegram_to(messenger.url)
    telegram = {'token': '1:fake', 'chat_id': '42', 'send_error_msg': True}
    return write_config(workdir, site, telegram=telegram, download_forums=True, language='en')


def saved_files(workdir) -> dict[str, bytes]:
    return {
        path.relative_to(workdir).as_posix(): path.read_bytes()
        for path in workdir.rglob('*')
        if path.is_file() and path.parent != workdir
    }


def entries(workdir) -> list[dict]:
    "What the database knows about each file, without the time of the sync"
    with closing(sqlite3.connect(workdir / 'moodle_state.db')) as connection:
        connection.row_factory = sqlite3.Row
        rows = [dict(row) for row in connection.execute('SELECT * FROM files')]
    for row in rows:
        del row['time_stamp'], row['file_id']
    return sorted(rows, key=lambda row: row['saved_to'])


def names_of_entries(workdir) -> list[str]:
    return [row['content_filename'] for row in entries(workdir)]


def not_notified(workdir) -> list[str]:
    return [row['content_filename'] for row in entries(workdir) if not row['notified']]


def texts(messenger) -> list[str]:
    return [body['text'] for _path, body in messenger.received]


def forget(site, messenger) -> None:
    site.calls.clear()
    site.downloads.clear()
    messenger.received.clear()


def test_the_first_sync_brings_everything_and_says_so_once(way, config_path, workdir, site, messenger):
    config_before = config_path.read_bytes()

    way.sync()

    files = saved_files(workdir)
    assert len(files) == 8
    assert files[SHEET] == files[NOTES] == PDF
    rows = entries(workdir)
    assert sorted(row['saved_to'] for row in rows) == sorted(str(workdir / name) for name in files)
    assert {row['notified'] for row in rows} == {1}
    [text] = texts(messenger)
    assert all(name in text for name in ('sheet.pdf', 'notes.pdf', '1.pdf', 'Task 2'))
    assert config_path.read_bytes() == config_before
    calls = Counter(call['wsfunction'] for call in site.calls)
    assert calls == {
        'core_webservice_get_site_info': 1,
        'core_enrol_get_users_courses': 1,
        'core_course_get_contents': 2,
        'mod_forum_get_forum_discussions': 1,
        'mod_forum_get_discussion_posts': 2,
        **dict.fromkeys(LISTS_OF_ACTIVITIES, 1),
    }
    assert len(site.downloads) == len(set(site.downloads)) == 6
    assert site.requests_that_log_a_view == []


def test_the_second_sync_changes_nothing(way, config_path, workdir, site, messenger):
    way.sync()
    files, rows = saved_files(workdir), entries(workdir)
    forget(site, messenger)

    way.sync()

    assert (saved_files(workdir), entries(workdir)) == (files, rows)
    assert site.downloads == []
    assert site.calls_of('mod_forum_get_discussion_posts') == []
    assert texts(messenger) == []


def test_a_failed_file_is_reported_and_costs_no_other(way, config_path, workdir, site, messenger):
    site.file_errors[NOTES_ADDRESS] = file_error('nopermissions', 'No permission')

    way.sync()
    files, rows = saved_files(workdir), names_of_entries(workdir)
    news, failure = texts(messenger)
    site.file_errors.clear()
    forget(site, messenger)
    way.sync()

    assert SHEET in files
    assert NOTES not in files
    assert 'notes.pdf' not in rows
    assert 'sheet.pdf' in news
    assert 'notes.pdf' not in news
    assert 'notes.pdf' in failure
    assert saved_files(workdir)[NOTES] == PDF
    assert site.downloads == [f'/webservice/pluginfile.php/{NOTES_ADDRESS}']
    [text] = texts(messenger)
    assert 'notes.pdf' in text
    assert not_notified(workdir) == []


def test_a_full_sync_reads_the_forum_again(way, config_path, workdir, site, messenger):
    way.sync()
    files, rows = saved_files(workdir), entries(workdir)
    forget(site, messenger)

    way.sync('--full-sync')

    assert len(site.calls_of('mod_forum_get_discussion_posts')) == 2
    assert (saved_files(workdir), entries(workdir)) == (files, rows)
    assert site.downloads == []
    assert texts(messenger) == []


def test_without_downloading_files_everything_counts_as_known(way, config_path, workdir, site, messenger):
    way.sync('--without-downloading-files')
    files, rows, news = saved_files(workdir), entries(workdir), texts(messenger)
    downloads = list(site.downloads)
    forget(site, messenger)
    way.sync()

    assert files == {}
    assert downloads == []
    assert len(rows) == 8
    assert len(news) == 1
    assert 'sheet.pdf' in news[0]
    assert saved_files(workdir) == {}
    assert site.downloads == []
    assert texts(messenger) == []


def test_what_a_dead_channel_did_not_get_is_sent_later(way, config_path, workdir, site, forum, messenger):
    way.send_telegram_to(NOBODY_LISTENS)
    way.sync()
    waiting = not_notified(workdir)
    way.send_telegram_to(messenger.url)
    forum.add_discussion(3, CREATED + 1000)

    way.sync()

    assert len(waiting) == 8
    [text] = texts(messenger)
    assert all(name in text for name in ('sheet.pdf', 'notes.pdf', 'Task 3'))
    assert not_notified(workdir) == []


def test_a_paused_channel_gets_nothing_and_counts_as_no_failure(way, config_path, workdir, messenger):
    options = json.loads(config_path.read_text(encoding='utf-8'))
    options['paused_notifications'] = {'telegram': options.pop('telegram')}
    config_path.write_text(json.dumps(options), encoding='utf-8')

    way.sync()

    assert SHEET in saved_files(workdir)
    assert messenger.received == []
    assert not_notified(workdir) == []


def test_a_login_that_expires_during_a_download_is_told_once_and_the_next_run_goes_on(
    way, config_path, workdir, site, messenger
):
    site.expires_before = 'notes.pdf'

    way.sync('--max-parallel-downloads', '1')

    arrived, first_texts = saved_files(workdir), texts(messenger)
    assert SHEET in arrived
    assert NOTES not in arrived
    assert len([text for text in first_texts if 'Moodle-DL needs you to log in again' in text]) == 1
    assert not any('notes.pdf' in text for text in first_texts)
    assert any('sheet.pdf' in text for text in first_texts)

    forget(site, messenger)
    site.accepted_tokens.add(TOKEN)
    way.sync()

    assert saved_files(workdir) == arrived | {NOTES: PDF}
    assert len(names_of_entries(workdir)) == len(set(names_of_entries(workdir)))
    assert not any('sheet.pdf' in text for text in texts(messenger))
