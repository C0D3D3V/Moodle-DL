"""An error that Moodle sends instead of a file is a failure and never becomes the file."""

import asyncio
import json
import logging
import re
import sqlite3
import threading
import time
from pathlib import Path

import pytest
from pytest_httpserver import HTTPServer
from werkzeug import Response
from werkzeug.utils import redirect

from moodle_dl.core.archive import delete_old_files
from moodle_dl.core.session import Session
from moodle_dl.database import StateRecorder
from moodle_dl.downloader.download_service import DownloadService
from moodle_dl.downloader.task import Task
from moodle_dl.failures import classify_failed_download
from moodle_dl.moodle.error_answers import parse_error_answer
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.notifications import MailService, TelegramService, XmppService
from tests.conftest import changed_files, load_configured, run_cli, sync
from tests.fake_moodle import TOKEN, FakeFile, FakeMoodle, file_error, resource_module, section, unreadable_file_error
from tests.waiting import LIMIT_SECONDS

PDF = b'%PDF-1.4 notes\n'
NOTES = '42/mod_resource/content/1/notes.pdf'
ERROR_TEXT = unreadable_file_error('notes.pdf').get_data()


def set_modules(site, *modules):
    site.ws['core_enrol_get_users_courses'] = []
    site.add_course(101, 'Linear Algebra', [section(11, 'Week 1', list(modules))])


def add_resource(site, path=NOTES, content=PDF, content_type='application/pdf', module_id=501, modified=1):
    url = site.add_file(path, content, content_type)
    name = path.rpartition('/')[2]
    return resource_module(module_id, name, url, name, len(content), modified)


def many_resources(site, count):
    return [add_resource(site, f'{n}/mod_resource/content/1/{n}.pdf', module_id=n) for n in range(100, 100 + count)]


def names_in_log(caplog, level):
    texts = [record.getMessage() for record in caplog.records if record.levelno >= level]
    return {name for text in texts for name in re.findall(r"file '([^']*)'", text)}


async def sleep_shortly(_seconds, _sleep=asyncio.sleep):
    await _sleep(0.01)


def saved(workdir):
    return {path.name: path.read_bytes() for path in (workdir / 'Linear Algebra').rglob('*') if path.is_file()}


def stored(configured):
    return changed_files(StateRecorder(*configured).get_stored_files())


def error_texts(failed):
    return [task.status.get_error_text() for task in failed]


@pytest.mark.parametrize(
    ('error', 'code'),
    [
        (unreadable_file_error('notes.pdf'), 'storedfilecannotreadfile'),
        (file_error('invalidrecord'), 'invalidrecord'),
        (file_error('filenotfound', status=404), 'filenotfound'),
        # Before the session starts, for example without a database, Moodle sends no other headers.
        (
            Response('{"error":"x","stacktrace":null,"debuginfo":null,"errorcode":"y"}', mimetype='application/json'),
            'y',
        ),
        (Response('<html>Request rejected</html>', mimetype='text/html'), 'web page'),
        (redirect('/login/index.php', 303), 'login/index.php'),
    ],
)
def test_error_is_a_failure_and_the_next_sync_gets_the_file(workdir, fake_moodle, configured, error, code):
    set_modules(fake_moodle, add_resource(fake_moodle), add_resource(fake_moodle, 'x/y/z/other.pdf', module_id=502))
    fake_moodle.file_errors[NOTES] = error

    _, failed = sync(*configured)

    (text,) = error_texts(failed)
    assert code in text
    assert TOKEN not in text
    assert 'http' not in text
    assert saved(workdir) == {'other.pdf': PDF}

    fake_moodle.file_errors.clear()
    _, failed = sync(*configured)

    assert failed == []
    assert saved(workdir) == {'notes.pdf': PDF, 'other.pdf': PDF}


def test_good_file_survives_an_error_of_its_new_version(workdir, fake_moodle, configured):
    set_modules(fake_moodle, add_resource(fake_moodle))
    sync(*configured)
    set_modules(fake_moodle, add_resource(fake_moodle, content=PDF * 2, modified=2))
    fake_moodle.file_errors[NOTES] = unreadable_file_error('notes.pdf')

    _, failed = sync(*configured)

    assert len(failed) == 1
    assert saved(workdir) == {'notes.pdf': PDF}

    fake_moodle.file_errors.clear()
    sync(*configured)

    assert saved(workdir) == {'notes.pdf': PDF * 2, 'notes_old.pdf': PDF}


@pytest.mark.parametrize(
    ('name', 'content', 'content_type'),
    [
        ('answer.json', ERROR_TEXT, 'application/json'),
        ('data.json', b'{"error": 1, "errorcode": "x", "rows": [1, 2]}', 'application/json'),
        ('list.json', b'[' * 200_000, 'application/json'),
        ('empty.json', b'', 'application/json'),
        ('login.html', b'<html><form id="login"></form></html>', 'text/html'),
        ('wrong type.pdf', PDF, 'text/html'),
        ('other wrong type.pdf', PDF, 'application/json'),
    ],
)
def test_real_file_arrives_unchanged(workdir, fake_moodle, configured, name, content, content_type):
    set_modules(fake_moodle, add_resource(fake_moodle, f'42/mod_resource/content/1/{name}', content, content_type))

    _, failed = sync(*configured)
    changes, _ = sync(*configured)

    assert failed == []
    assert saved(workdir) == {name: content}
    assert changes == []


def test_html_file_of_an_external_server_is_not_checked(workdir, fake_moodle, configured, monkeypatch):
    module = add_resource(fake_moodle, '42/mod_resource/content/1/page.html', b'<p>page</p>', 'text/html')
    module['contents'][0].update(isexternalfile=True, filesize=0)
    set_modules(fake_moodle, module)
    fake_moodle.file_errors['42/mod_resource/content/1/page.html'] = Response(b'<p>page</p>', mimetype='text/html')

    _, failed = sync(*configured)

    assert failed == []
    assert saved(workdir) == {'page.html': b'<p>page</p>'}


@pytest.mark.parametrize(
    'error',
    [file_error('sitemaintenance'), file_error('invalidtoken'), Response('down', '503 Moodle under maintenance')],
)
def test_refusal_of_all_files_gives_one_message_and_stops_the_requests(
    workdir, fake_moodle, error, monkeypatch, caplog
):
    config, opts = load_configured(workdir, fake_moodle)
    opts.max_parallel_downloads = 2
    set_modules(fake_moodle, *many_resources(fake_moodle, 30))
    fake_moodle.file_errors[''] = error

    with caplog.at_level(logging.INFO):
        _, failed = sync(config, opts)

    (text,) = error_texts(failed)
    assert 'Other files with the same problem: 29' in text
    assert ('--new-token' in text) == ('invalidtoken' in text)
    assert names_in_log(caplog, logging.INFO) == {f'{n}.pdf' for n in range(100, 130)}
    assert len([request for request in fake_moodle.requests if 'pluginfile.php' in request]) <= 3
    (error_record,) = [record for record in caplog.records if record.levelno >= logging.ERROR]
    assert error_record.getMessage().startswith('No more files are requested')
    assert saved(workdir) == {}

    fake_moodle.file_errors.clear()
    _, failed = sync(config, opts)

    assert failed == []
    assert len(saved(workdir)) == 30


@pytest.mark.parametrize('has_length', [True, False])
def test_error_that_the_server_cuts_into_ranges_does_not_complete_a_started_file(
    workdir, fake_moodle, configured, monkeypatch, has_length
):
    content = PDF * 1000
    set_modules(fake_moodle, add_resource(fake_moodle, content=content))
    headers = {'Content-Disposition': 'inline; filename="notes.pdf"', 'Content-Length': str(len(content))}
    first_part = content[:50]
    if not has_length:
        del headers['Content-Length']
        headers['Transfer-Encoding'] = 'chunked'
        # The last chunk, which has the length 0, never arrives.
        first_part = b'32\r\n' + content[:50] + b'\r\n'
    range_requests = []
    first_part_arrived = threading.Event()
    report_received_bytes = Task.report_received_bytes

    def report_and_notice(task, bytes_received):
        report_received_bytes(task, bytes_received)
        first_part_arrived.set()

    def send_first_part():
        yield first_part
        # aiohttp drops bytes that nobody has read when the connection breaks.
        first_part_arrived.wait(LIMIT_SECONDS)

    def break_off_and_fail(_site, request):
        wanted = request.headers.get('Range')
        if wanted is None:
            return Response(content) if range_requests else Response(send_first_part(), headers=headers)
        range_requests.append(wanted)
        first = int(wanted.removeprefix('bytes=').partition('-')[0])
        length = len(ERROR_TEXT)
        part = Response(ERROR_TEXT[first:], status=206, mimetype='application/json')
        part.headers['Content-Range'] = f'bytes {first}-{length - 1}/{length}'
        return part

    monkeypatch.setattr(FakeMoodle, '_handle_file', break_off_and_fail)
    monkeypatch.setattr(Task, 'report_received_bytes', report_and_notice)

    _, failed = sync(*configured)

    assert failed == []
    assert range_requests == ['bytes=0-4', 'bytes=50-']
    assert saved(workdir) == {'notes.pdf': content}


@pytest.mark.parametrize(
    ('error', 'is_reported'),
    [
        (file_error('invalidrecord'), False),
        # The same answer of Moodle 5.3
        (file_error('invalidrecordunknown'), False),
        (file_error('requireloginerror'), False),
        (file_error('nopermissions'), False),
        (unreadable_file_error('a.png'), True),
    ],
)
def test_file_in_a_text_that_does_not_exist_is_no_failure(workdir, fake_moodle, error, is_reported):
    configured = load_configured(workdir, fake_moodle, download_descriptions=True)
    picture = f'<img src="{fake_moodle.base_url}pluginfile.php/17/mod_label/intro/a.png">'
    set_modules(fake_moodle, {'id': 501, 'name': 'Label', 'modname': 'label', 'description': picture})
    fake_moodle.file_errors['17/mod_label/intro/a.png'] = error

    _, failed = sync(*configured)

    assert len(failed) == is_reported
    assert list(saved(workdir)) == ['Label.md']


def test_one_missing_database_connection_costs_no_file(workdir, fake_moodle, configured, monkeypatch):
    set_modules(fake_moodle, *many_resources(fake_moodle, 20))
    answer, errors = FakeMoodle._handle_file, [file_error('dbconnectionfailed')]
    monkeypatch.setattr(FakeMoodle, '_handle_file', lambda *args: errors.pop() if errors else answer(*args))

    _, failed = sync(*configured)

    assert failed == []
    assert len(saved(workdir)) == 20


def test_missing_database_is_tried_again_after_a_longer_time(workdir, fake_moodle, configured, monkeypatch):
    waits = []

    async def note_wait(seconds):
        waits.append(seconds)
        await sleep_shortly(seconds)

    monkeypatch.setattr(asyncio, 'sleep', note_wait)
    set_modules(fake_moodle, add_resource(fake_moodle))
    fake_moodle.file_errors[NOTES] = file_error('dbconnectionfailed')

    sync(*configured)

    # The status is logged every 2 seconds.
    assert 8 in waits


def test_missing_database_stops_the_run_after_several_files(workdir, fake_moodle, configured, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(asyncio, 'sleep', sleep_shortly)
    set_modules(fake_moodle, *many_resources(fake_moodle, 60))
    fake_moodle.file_errors[''] = file_error('dbconnectionfailed')
    configured[1].max_parallel_downloads = 5

    _, failed = sync(*configured)

    (text,) = error_texts(failed)
    assert 'Other files with the same problem: 59' in text
    assert len([request for request in fake_moodle.requests if 'pluginfile.php' in request]) <= 60
    assert names_in_log(caplog, logging.INFO) == {f'{n}.pdf' for n in range(100, 160)}


def test_an_overloaded_server_is_asked_again(workdir, fake_moodle, configured, monkeypatch):
    monkeypatch.setattr(asyncio, 'sleep', sleep_shortly)
    set_modules(fake_moodle, *many_resources(fake_moodle, 30))
    handle_file = FakeMoodle._handle_file
    refused = set()

    def refuse_first_request(site, request):
        if request.path in refused:
            return handle_file(site, request)
        refused.add(request.path)
        return Response('Busy', 503)

    monkeypatch.setattr(FakeMoodle, '_handle_file', refuse_first_request)

    _, failed = sync(*configured)

    assert failed == []
    assert len(saved(workdir)) == 30


def test_a_linked_site_that_is_overloaded_for_a_moment_is_asked_again(workdir, fake_moodle, monkeypatch):
    monkeypatch.setattr(asyncio, 'sleep', sleep_shortly)
    answers = [Response('Busy', 503), Response('Busy', 503), Response(PDF, mimetype='application/pdf')]
    with HTTPServer(host='127.0.0.1', port=0) as site:
        site.expect_request('/notes.pdf', method='HEAD').respond_with_data(PDF, content_type='application/pdf')
        site.expect_request('/notes.pdf', method='GET').respond_with_handler(lambda _request: answers.pop(0))
        link = resource_module(501, 'Link', site.url_for('/notes.pdf'), 'Link', 0, 1)
        link['modname'] = 'url'
        set_modules(fake_moodle, link)

        _, failed = sync(*load_configured(workdir, fake_moodle, download_linked_files=True))

    assert failed == []
    assert PDF in saved(workdir).values()


def test_files_that_are_always_refused_keep_no_other_file_away(workdir, fake_moodle, configured, monkeypatch):
    monkeypatch.setattr(asyncio, 'sleep', sleep_shortly)
    set_modules(fake_moodle, *many_resources(fake_moodle, 41))
    for number in range(100, 140):
        fake_moodle.file_errors[f'{number}/mod_resource/content/1/{number}.pdf'] = Response('Busy', 503)

    _, failed = sync(*configured)

    assert set(saved(workdir)) == {'140.pdf'}
    assert 'Other files with the same problem: 39' in error_texts(failed)[0]


def test_a_gap_of_the_database_after_many_refused_files_stops_no_run(workdir, fake_moodle, configured, monkeypatch):
    monkeypatch.setattr(asyncio, 'sleep', sleep_shortly)
    set_modules(fake_moodle, *many_resources(fake_moodle, 100))
    path_of_gap = '140/mod_resource/content/1/140.pdf'
    for number in range(100, 140):
        fake_moodle.file_errors[f'{number}/mod_resource/content/1/{number}.pdf'] = Response('Busy', 503)
    handle_file = FakeMoodle._handle_file
    # As many as there are tries, so that the file fails
    gaps = [file_error('dbconnectionfailed')] * Task.MAX_DL_RETRIES

    def handle_with_gap(site, request):
        return gaps.pop() if gaps and path_of_gap in request.path else handle_file(site, request)

    monkeypatch.setattr(FakeMoodle, '_handle_file', handle_with_gap)

    sync(*configured)

    assert set(saved(workdir)) == {f'{number}.pdf' for number in range(141, 200)}


def test_a_server_that_stays_overloaded_does_not_hold_up_the_run(workdir, fake_moodle, configured, monkeypatch):
    waits = []

    async def sleep(seconds):
        waits.append(seconds)
        await sleep_shortly(seconds)

    monkeypatch.setattr(asyncio, 'sleep', sleep)
    set_modules(fake_moodle, *many_resources(fake_moodle, 300))
    fake_moodle.file_errors[''] = Response('Busy', 503)

    _, failed = sync(*configured)

    (text,) = error_texts(failed)
    assert 'overloaded' in text
    assert 'Other files with the same problem: 299' in text
    assert classify_failed_download(failed[0].status.error).code == '503'
    # Three rounds of 10 files with three tries, each other file once, and some that had already started. How many
    # depends on the computer. With three tries for each file, 300 files would wait 8 seconds and send 900 requests.
    assert len([request for request in fake_moodle.requests if 'pluginfile.php' in request]) <= 600
    assert waits.count(8) <= 150

    fake_moodle.file_errors.clear()
    _, failed = sync(*configured)

    assert failed == []
    assert len(saved(workdir)) == 300


@pytest.mark.parametrize('leads_to_moodle', [True, False])
def test_the_site_that_answers_a_link_decides_whether_it_is_tried_in_the_next_run(
    workdir, fake_moodle, monkeypatch, leads_to_moodle
):
    with HTTPServer(host='localhost', port=0) as other_site:
        moodle_file = fake_moodle.add_file(NOTES, PDF)
        other_site.expect_request('/short').respond_with_response(redirect(moodle_file))
        other_site.expect_request('/busy').respond_with_data('Busy', status=503)
        fake_moodle.file_errors[NOTES] = (
            Response('Busy', 503) if leads_to_moodle else redirect(other_site.url_for('/busy'))
        )
        address = other_site.url_for('/short') if leads_to_moodle else moodle_file
        link = resource_module(501, 'Link', address, 'Link', 0, 1)
        link['modname'] = 'url'
        set_modules(fake_moodle, link)

        _, failed = sync(*load_configured(workdir, fake_moodle, download_linked_files=True))

    assert len(failed) == int(leads_to_moodle)


def test_nobody_asks_for_a_part_of_a_file_that_did_not_start(workdir, fake_moodle, monkeypatch):
    monkeypatch.setattr(asyncio, 'sleep', sleep_shortly)
    with HTTPServer(host='127.0.0.1', port=0) as site:
        site.expect_request('/notes.pdf', method='HEAD').respond_with_data(PDF, content_type='application/pdf')
        site.expect_request('/notes.pdf', method='GET').respond_with_data('Busy', status=503)
        link = resource_module(501, 'Link', site.url_for('/notes.pdf'), 'Link', 0, 1)
        link['modname'] = 'url'
        set_modules(fake_moodle, link)

        sync(*load_configured(workdir, fake_moodle, download_linked_files=True))

        assert [request.headers.get('Range') for request, _ in site.log if request.method == 'GET'] == [None] * 3


@pytest.mark.parametrize('parallel_downloads', [1, 5, 50])
def test_gap_of_the_database_costs_only_the_files_of_that_moment(
    workdir, fake_moodle, configured, monkeypatch, parallel_downloads
):
    monkeypatch.setattr(asyncio, 'sleep', sleep_shortly)
    config, opts = configured
    opts.max_parallel_downloads = parallel_downloads
    set_modules(fake_moodle, *many_resources(fake_moodle, 80))
    for number in range(100, 100 + parallel_downloads):
        fake_moodle.file_errors[f'{number}/mod_resource/content/1/{number}.pdf'] = file_error('dbconnectionfailed')

    sync(config, opts)

    assert len(saved(workdir)) == 80 - parallel_downloads


def test_file_that_only_moves_does_not_hide_a_missing_database(workdir, fake_moodle, configured, monkeypatch):
    monkeypatch.setattr(asyncio, 'sleep', sleep_shortly)
    config, opts = configured
    opts.max_parallel_downloads = 1
    moving = [add_resource(fake_moodle, f'{n}/mod_resource/content/1/{n}.pdf', module_id=n) for n in range(5)]
    set_modules(fake_moodle, *moving)
    sync(config, opts)
    fake_moodle.course_contents[101] = [section(12, 'Week 2', moving)]
    fake_moodle.course_contents[101] += [section(13, 'Week 3', many_resources(fake_moodle, 20))]
    fake_moodle.file_errors[''] = file_error('dbconnectionfailed')
    database = StateRecorder(config, opts)
    changes = asyncio.run(MoodleService(config, opts).fetch_state(database))
    moved, new = [[file for file in changes[0].files if bool(file.moved) == is_moved] for is_moved in (True, False)]
    changes[0].files = [file for pair in zip(new, moved, strict=False) for file in pair] + new[5:]
    fake_moodle.requests.clear()

    asyncio.run(DownloadService(changes, config, opts, database).run())

    assert len({request for request in fake_moodle.requests if 'pluginfile.php' in request}) == 3


def test_file_that_moodle_does_not_have_shows_that_the_database_is_there(workdir, fake_moodle, monkeypatch):
    monkeypatch.setattr(asyncio, 'sleep', sleep_shortly)
    config, opts = load_configured(workdir, fake_moodle, download_descriptions=True)
    opts.max_parallel_downloads = 1
    paths = [f'17/mod_label/intro/{number}.png' for number in range(8)]
    text = ''.join(f'<img src="{fake_moodle.base_url}pluginfile.php/{path}">' for path in paths)
    set_modules(fake_moodle, {'id': 501, 'name': 'Label', 'modname': 'label', 'description': text})
    for number, path in enumerate(paths[:-1]):
        fake_moodle.file_errors[path] = file_error('dbconnectionfailed' if number % 2 else 'invalidrecord')
    fake_moodle.add_file(paths[-1], PDF)

    sync(config, opts)

    assert '7.png' in saved(workdir)


def test_link_without_a_token_does_not_stop_the_files(workdir, fake_moodle):
    configured = load_configured(
        workdir, fake_moodle, download_links_in_descriptions=True, download_also_with_cookie=True
    )
    fake_moodle.enable_web_login()
    link = f'<a href="{fake_moodle.base_url}webservice/pluginfile.php/12/x">x</a>'
    label = {'id': 500, 'name': 'Label', 'modname': 'label', 'description': link}
    set_modules(fake_moodle, label, *many_resources(fake_moodle, 40))
    fake_moodle.file_errors['12/x'] = file_error('invalidtoken')

    _, failed = sync(*configured)

    assert len(failed) == 1
    assert len([name for name in saved(workdir) if name.endswith('.pdf')]) == 40


@pytest.mark.parametrize(('count', 'reports'), [(3, 3), (30, 1)])
def test_same_error_of_many_files_is_reported_once(workdir, fake_moodle, configured, count, reports, caplog):
    set_modules(fake_moodle, *many_resources(fake_moodle, count))
    fake_moodle.file_errors[''] = Response('<html>Request rejected</html>', mimetype='text/html')

    _, failed = sync(*configured)

    assert len(failed) == reports
    assert names_in_log(caplog, logging.ERROR) == {f'{n}.pdf' for n in range(100, 100 + count)}
    assert ('Other files with the same problem' in error_texts(failed)[0]) == (reports == 1)


@pytest.mark.parametrize(
    'error',
    [
        file_error('sitemaintenance'),
        file_error('dbconnectionfailed'),
        unreadable_file_error('notes.pdf'),
        Response('down', '503 Moodle under maintenance'),
        Response('Busy', 503),
    ],
)
def test_linked_file_arrives_after_an_error_that_passes(workdir, fake_moodle, monkeypatch, error):
    monkeypatch.setattr(asyncio, 'sleep', sleep_shortly)
    configured = load_configured(workdir, fake_moodle, download_linked_files=True, write_link=True)
    link = resource_module(501, 'Link', f'{fake_moodle.base_url}webservice/pluginfile.php/{NOTES}', 'Link', 0, 1)
    link['modname'] = 'url'
    set_modules(fake_moodle, link)
    fake_moodle.file_errors[NOTES] = error

    _, failed = sync(*configured)

    assert len(failed) == 1
    assert saved(workdir) == {}

    fake_moodle.file_errors[NOTES] = Response(PDF, mimetype='application/pdf')
    _, failed = sync(*configured)

    assert failed == []
    assert PDF in saved(workdir).values()
    assert len(saved(workdir)) == 2


@pytest.mark.parametrize('script', ['pluginfile.php', 'webservice/pluginfile.php'])
def test_link_to_a_file_that_needs_a_login_stays_a_shortcut(workdir, fake_moodle, monkeypatch, script):
    configured = load_configured(workdir, fake_moodle, download_linked_files=True, write_link=True)
    link = resource_module(501, 'Link', f'{fake_moodle.base_url}{script}/{NOTES}', 'Link', 0, 1)
    link['modname'] = 'url'
    set_modules(fake_moodle, link)
    fake_moodle.files[f'/pluginfile.php/{NOTES}'] = FakeFile(PDF)
    monkeypatch.setattr(FakeMoodle, '_handle_file', lambda *_: redirect('/login/index.php', 303))
    fake_moodle.file_errors[NOTES] = file_error('missingparam')

    _, failed = sync(*configured)

    assert failed == []
    assert len(saved(workdir)) == 1
    assert script.encode() in next(iter(saved(workdir).values()))


def save_error_texts_like_older_versions(configured, workdir, *names):
    "The content is what older versions saved, and the database takes it for the file."
    for name in names:
        (path,) = workdir.rglob(name)
        path.write_bytes(ERROR_TEXT)
    with sqlite3.connect(StateRecorder(*configured).db_file) as connection:
        connection.execute('DROP TABLE IF EXISTS saved_error_answers')
    connection.close()


def test_error_text_in_an_archive_is_replaced_by_the_file(workdir, fake_moodle, configured):
    set_modules(fake_moodle, add_resource(fake_moodle), add_resource(fake_moodle, 'x/y/z/other.pdf', module_id=502))
    sync(*configured)
    save_error_texts_like_older_versions(configured, workdir, 'notes.pdf')
    fake_moodle.file_errors[NOTES] = unreadable_file_error('notes.pdf')

    _, failed = sync(*configured)

    assert len(failed) == 1
    assert saved(workdir) == {'notes.pdf': ERROR_TEXT, 'other.pdf': PDF}

    fake_moodle.file_errors.clear()
    fake_moodle.downloads.clear()
    _, failed = sync(*configured)
    changes, _ = sync(*configured)

    assert failed == []
    assert len(fake_moodle.downloads) == 1
    assert saved(workdir) == {'notes.pdf': PDF, 'notes_old.pdf': ERROR_TEXT, 'other.pdf': PDF}
    assert changes == []


def test_error_text_whose_file_moved_is_replaced_at_the_new_place(workdir, fake_moodle, configured):
    module = add_resource(fake_moodle)
    set_modules(fake_moodle, module)
    sync(*configured)
    save_error_texts_like_older_versions(configured, workdir, 'notes.pdf')
    fake_moodle.course_contents[101] = [section(11, 'Week 2', [module])]

    _, failed = sync(*configured)
    changes, _ = sync(*configured)

    assert failed == []
    assert changes == []
    assert (workdir / 'Linear Algebra' / 'Week 2' / 'notes.pdf').read_bytes() == PDF
    assert (workdir / 'Linear Algebra' / 'Week 1' / 'notes_old.pdf').read_bytes() == ERROR_TEXT


def test_error_text_that_the_student_replaced_is_left_alone(workdir, fake_moodle, configured):
    set_modules(fake_moodle, add_resource(fake_moodle))
    sync(*configured)
    save_error_texts_like_older_versions(configured, workdir, 'notes.pdf')
    fake_moodle.file_errors[NOTES] = unreadable_file_error('notes.pdf')
    sync(*configured)
    (path,) = workdir.rglob('notes.pdf')
    path.write_bytes(b'from the teacher')

    changes, _ = sync(*configured)

    assert changes == []
    assert path.read_bytes() == b'from the teacher'


def test_json_file_in_an_archive_is_no_error_text(workdir, fake_moodle, configured):
    set_modules(
        fake_moodle,
        add_resource(fake_moodle, '42/mod_resource/content/1/a.json', ERROR_TEXT, 'application/json'),
        add_resource(
            fake_moodle, '43/mod_resource/content/1/b.json', b'{"error": "x", "errorcode": "y"}', module_id=502
        ),
    )
    sync(*configured)
    save_error_texts_like_older_versions(configured, workdir)
    (own_file,) = workdir.rglob('b.json')
    own_file.write_bytes(b'{"error": "x", "errorcode": "y", "note": "mine"}')

    changes, _ = sync(*configured)

    assert changes == []


@pytest.mark.parametrize('still_exists', [True, False])
def test_error_text_of_an_old_forum_post_is_replaced(workdir, fake_moodle, still_exists):
    configured = load_configured(workdir, fake_moodle, download_forums=True)
    path = '33/mod_forum/attachment/3/hint.pdf'
    url = fake_moodle.add_file(path, PDF)
    created = 1_700_000_000
    fake_moodle.ws['mod_forum_get_forums_by_courses'] = [{'id': 2, 'course': 101, 'cmid': 601, 'name': 'Questions'}]
    discussion = {'discussion': 9, 'subject': 'Task', 'timemodified': created, 'created': created}
    fake_moodle.ws['mod_forum_get_forum_discussions'] = lambda form: {
        'discussions': [discussion] if form['page'] == '0' else []
    }
    attachment = {'filename': 'hint.pdf', 'filepath': '/', 'filesize': len(PDF), 'url': url, 'timemodified': 1}
    post = {
        'id': 3,
        'urls': {'view': f'{fake_moodle.base_url}mod/forum/discuss.php?d=9#p3'},
        'message': 'See the attachment',
        'timecreated': created,
        'attachments': [attachment],
    }
    fake_moodle.ws['mod_forum_get_discussion_posts'] = lambda _form: json.loads(json.dumps({'posts': [post]}))
    set_modules(fake_moodle, {'id': 601, 'name': 'Questions', 'modname': 'forum'})
    sync(*configured)
    save_error_texts_like_older_versions(configured, workdir, 'hint.pdf')
    if not still_exists:
        fake_moodle.file_errors[path] = file_error('filenotfound', status=404)

    _, failed = sync(*configured)

    assert failed == []
    texts = {name: content for name, content in saved(workdir).items() if name.startswith('hint')}
    assert texts == ({'hint.pdf': PDF, 'hint_old.pdf': ERROR_TEXT} if still_exists else {'hint.pdf': ERROR_TEXT})


def test_archive_on_a_drive_that_is_not_connected_is_searched_later(workdir, fake_moodle, configured):
    set_modules(fake_moodle, add_resource(fake_moodle))
    sync(*configured)
    save_error_texts_like_older_versions(configured, workdir, 'notes.pdf')
    course, away = workdir / 'Linear Algebra', workdir / 'away'
    course.rename(away)
    sync(*configured)
    away.rename(course)

    sync(*configured)

    assert saved(workdir) == {'notes.pdf': PDF, 'notes_old.pdf': ERROR_TEXT}


@pytest.mark.parametrize(
    'content',
    [b'', b'[]', b'null', b'{"error": "x"}', b'{"error": 1, "errorcode": "y"}', b'\xff\xfe', b'[' * 90_000],
)
def test_other_content_is_no_error_of_moodle(content):
    assert parse_error_answer(content) is None


def test_error_of_an_old_moodle_has_no_code():
    error = parse_error_answer(b'{"error":"Gone\\n away","stacktrace":null,"debuginfo":null}')

    assert str(error) == 'Moodle sent an error instead of the file: Gone away'


def test_message_is_plain_text_without_html():
    error = parse_error_answer(b'{"error":"<b>Can not</b> open &quot;a&quot;","errorcode":"x"}')

    assert error.reason == 'Can not open "a"'


KILL = 'import os, signal; from moodle_dl.downloader.task import Task; from moodle_dl.database import StateRecorder\n'
KILL += 'def kill(*_, **__): os.kill(os.getpid(), getattr(signal, "SIGKILL", signal.SIGTERM))\n'
KILL_AT_SECOND_CHUNK = """
report, chunks = Task.report_received_bytes, []
def kill_at_second_chunk(task, count):
    chunks.append(count)
    kill() if len(chunks) == 2 else report(task, count)
Task.report_received_bytes = kill_at_second_chunk
"""


@pytest.mark.parametrize(
    'kill_at',
    [
        'Task.rename_old_file = kill',
        'Task.set_path = kill',
        'Task.download_url = kill',
        KILL_AT_SECOND_CHUNK,
        'StateRecorder.save_file = kill',
    ],
    ids=['before the rename', 'after the rename', 'empty file', 'incomplete file', 'complete file'],
)
def test_repair_that_was_killed_is_repeated(workdir, fake_moodle, configured, kill_at):
    content = PDF * 20_000
    set_modules(fake_moodle, add_resource(fake_moodle, content=content))
    sync(*configured)
    save_error_texts_like_older_versions(configured, workdir, 'notes.pdf')

    killed = run_cli('--path', str(workdir), prepare=KILL + kill_at)
    # The next run fails in the normal way, and the one after it gets the file.
    fake_moodle.file_errors[NOTES] = unreadable_file_error('notes.pdf')
    _, failed = sync(*configured)
    fake_moodle.file_errors.clear()
    sync(*configured)
    changes, _ = sync(*configured)

    assert killed.returncode not in (0, 1)
    assert len(failed) == 1
    assert changes == []
    (entry,) = stored(configured)
    assert Path(entry.saved_to).name == 'notes.pdf'
    assert Path(entry.saved_to).read_bytes() == content
    assert ERROR_TEXT in saved(workdir).values()


def test_error_text_of_a_file_that_is_gone_is_not_requested_in_every_sync(
    workdir, fake_moodle, configured, monkeypatch
):
    path = '33/mod_forum/attachment/3/notes.pdf'
    others = add_resource(fake_moodle, 'x/y/z/other.pdf', module_id=502)
    set_modules(fake_moodle, add_resource(fake_moodle, path), others)
    sync(*configured)
    save_error_texts_like_older_versions(configured, workdir, 'notes.pdf')
    with sqlite3.connect(StateRecorder(*configured).db_file) as connection:
        connection.execute(
            "UPDATE files SET module_modname = 'forum', module_name = 'Forum' WHERE content_filename = 'notes.pdf'"
        )
    connection.close()
    set_modules(fake_moodle, others)
    fake_moodle.file_errors[path] = file_error('filenotfound', status=404)
    sync(*configured)

    changes, _ = sync(*configured)

    assert changes == []

    fake_moodle.file_errors.clear()
    monkeypatch.setattr(StateRecorder, 'get_saved_error_answers', at_time(StateRecorder.get_saved_error_answers, 8))
    sync(*configured)

    assert saved(workdir) == {'notes.pdf': PDF, 'notes_old.pdf': ERROR_TEXT, 'other.pdf': PDF}


def at_time(method, days):
    def call_later(*args):
        now = time.time()
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(time, 'time', lambda: now + days * 24 * 60 * 60)
            return method(*args)

    return call_later


@pytest.mark.parametrize('is_same_file', [True, False])
def test_entries_with_one_path_get_their_files(workdir, fake_moodle, configured, is_same_file):
    other = NOTES if is_same_file else '43/mod_resource/content/1/notes.pdf'
    set_modules(fake_moodle, add_resource(fake_moodle), add_resource(fake_moodle, other, content=PDF, module_id=502))
    sync(*configured)
    (workdir / 'Linear Algebra' / 'Week 1' / 'notes_01.pdf').unlink()
    save_error_texts_like_older_versions(configured, workdir, 'notes.pdf')
    path = str(workdir / 'Linear Algebra' / 'Week 1' / 'notes.pdf')
    with sqlite3.connect(StateRecorder(*configured).db_file) as connection:
        connection.execute('UPDATE files SET saved_to = ?', (path,))
        if is_same_file:
            connection.execute('UPDATE files SET module_id = 501')
    connection.close()
    if is_same_file:
        set_modules(fake_moodle, add_resource(fake_moodle))

    _, failed = sync(*configured)
    changes, _ = sync(*configured)

    assert failed == []
    assert changes == []
    expected = {'notes.pdf': PDF, 'notes_old.pdf': ERROR_TEXT}
    assert saved(workdir) == (expected if is_same_file else {**expected, 'notes_01.pdf': PDF})


def test_second_entry_with_one_path_arrives_after_the_first(workdir, fake_moodle, configured):
    other = '43/mod_resource/content/1/notes.pdf'
    set_modules(fake_moodle, add_resource(fake_moodle), add_resource(fake_moodle, other, module_id=502))
    sync(*configured)
    (workdir / 'Linear Algebra' / 'Week 1' / 'notes_01.pdf').unlink()
    save_error_texts_like_older_versions(configured, workdir, 'notes.pdf')
    path = str(workdir / 'Linear Algebra' / 'Week 1' / 'notes.pdf')
    with sqlite3.connect(StateRecorder(*configured).db_file) as connection:
        connection.execute('UPDATE files SET saved_to = ?', (path,))
    connection.close()
    fake_moodle.file_errors[other] = unreadable_file_error('notes.pdf')
    sync(*configured)
    fake_moodle.file_errors.clear()

    _, failed = sync(*configured)
    changes, _ = sync(*configured)

    assert failed == []
    assert changes == []
    assert saved(workdir) == {'notes.pdf': PDF, 'notes_01.pdf': PDF, 'notes_old.pdf': ERROR_TEXT}


def test_error_text_of_a_removed_activity_does_not_keep_a_picture_away(workdir, fake_moodle):
    configured = load_configured(workdir, fake_moodle, download_descriptions=True)
    picture = '17/mod_label/intro/a.png'
    set_modules(fake_moodle, add_resource(fake_moodle, picture))
    sync(*configured)
    save_error_texts_like_older_versions(configured, workdir, 'a.png')
    text = f'<img src="{fake_moodle.base_url}pluginfile.php/{picture}">'
    set_modules(fake_moodle, {'id': 777, 'name': 'Label', 'modname': 'label', 'description': text})

    _, failed = sync(*configured)
    changes, _ = sync(*configured)

    assert failed == []
    assert changes == []
    assert {ERROR_TEXT, PDF} <= set(saved(workdir).values())


def store_two_entries_with_error_text(site, configured, workdir, saved_to='notes.pdf', other=NOTES):
    "Older versions could store one path twice. Both entries have the same file, or two files with the same name."
    set_modules(site, add_resource(site), add_resource(site, other, module_id=502))
    sync(*configured)
    folder = workdir / 'Linear Algebra' / 'Week 1'
    (folder / 'notes_01.pdf').unlink()
    save_error_texts_like_older_versions(configured, workdir, 'notes.pdf')
    with sqlite3.connect(StateRecorder(*configured).db_file) as connection:
        connection.execute('UPDATE files SET saved_to = ?', (saved_to,))
        if other == NOTES:
            connection.execute('UPDATE files SET module_id = 501')
    connection.close()
    if other == NOTES:
        set_modules(site, add_resource(site))
    return folder / 'notes.pdf'


@pytest.mark.parametrize('other', [NOTES, '43/mod_resource/content/1/notes.pdf'], ids=['same file', 'other file'])
@pytest.mark.parametrize('spelling', ['relative', 'absolute'])
def test_old_entry_with_the_path_of_the_new_file_is_never_deleted(
    workdir, fake_moodle, configured, monkeypatch, other, spelling
):
    path = Path('Linear Algebra', 'Week 1', 'notes.pdf')
    monkeypatch.chdir(workdir)
    stored_path = str(path if spelling == 'relative' else workdir / path)
    store_two_entries_with_error_text(fake_moodle, configured, workdir, stored_path, other)
    sync(*configured)
    files = saved(workdir)
    database = StateRecorder(*configured)

    old_files = changed_files(database.get_old_files())
    config, opts = configured
    delete_old_files(Session(opts, config), old_files)

    assert [Path(file.saved_to).name for file in old_files] == ['notes_old.pdf']
    assert saved(workdir) == {name: content for name, content in files.items() if name != 'notes_old.pdf'}


def test_both_entries_of_a_gone_file_wait(workdir, fake_moodle, configured):
    stored_path = str(workdir / 'Linear Algebra' / 'Week 1' / 'notes.pdf')
    store_two_entries_with_error_text(fake_moodle, configured, workdir, stored_path)
    with sqlite3.connect(StateRecorder(*configured).db_file) as connection:
        connection.execute("UPDATE files SET module_modname = 'forum', module_name = 'Forum'")
    connection.close()
    set_modules(fake_moodle, add_resource(fake_moodle, 'x/y/z/other.pdf', module_id=502))
    fake_moodle.file_errors[NOTES] = file_error('filenotfound', status=404)
    sync(*configured)
    fake_moodle.requests.clear()

    sync(*configured)

    assert [request for request in fake_moodle.requests if 'notes.pdf' in request] == []


def test_unfinished_file_loses_the_name_also_if_two_entries_have_it(workdir, fake_moodle, configured):
    stored_path = workdir / 'Linear Algebra' / 'Week 1' / 'notes.pdf'
    other = '43/mod_resource/content/1/notes.pdf'
    store_two_entries_with_error_text(fake_moodle, configured, workdir, str(stored_path), other)

    run_cli('--path', str(workdir), prepare=KILL + 'Task.download_url = kill')
    sync(*configured)
    changes, failed = sync(*configured)

    assert (changes, failed) == ([], [])
    assert {Path(entry.saved_to).name for entry in stored(configured)} == {'notes.pdf', 'notes_01.pdf'}
    assert all(Path(entry.saved_to).read_bytes() == PDF for entry in stored(configured))


def test_picture_that_a_text_still_shows_does_not_wait(workdir, fake_moodle):
    configured = load_configured(workdir, fake_moodle, download_descriptions=True)
    path = '17/mod_label/intro/a.png'
    text = f'<img src="{fake_moodle.base_url}pluginfile.php/{path}">'
    fake_moodle.add_file(path, PDF)
    set_modules(fake_moodle, {'id': 501, 'name': 'Label', 'modname': 'label', 'description': text})
    sync(*configured)
    save_error_texts_like_older_versions(configured, workdir, 'a.png')
    fake_moodle.file_errors[path] = file_error('requireloginerror')
    sync(*configured)
    fake_moodle.file_errors.clear()

    sync(*configured)

    assert saved(workdir)['a.png'] == PDF


def test_page_that_needs_the_cookie_is_tried_again_after_maintenance(workdir, fake_moodle, monkeypatch):
    configured = load_configured(
        workdir, fake_moodle, download_links_in_descriptions=True, download_also_with_cookie=True
    )
    fake_moodle.enable_web_login()
    link = f'<a href="{fake_moodle.base_url}local/files/doc.pdf">x</a>'
    set_modules(fake_moodle, {'id': 500, 'name': 'Label', 'modname': 'label', 'description': link})
    fake_moodle.files['/local/files/doc.pdf'] = FakeFile(PDF)
    answers = [Response(PDF, mimetype='application/pdf'), Response('down', '503 Moodle under maintenance')]

    monkeypatch.setattr(FakeMoodle, '_handle_file', lambda *_: answers[-1])

    _, failed = sync(*configured)

    assert len(failed) == 1

    answers.pop()
    sync(*configured)

    assert PDF in saved(workdir).values()


def test_messages_show_tags_of_a_server_as_text(workdir, fake_moodle, configured, monkeypatch):
    set_modules(fake_moodle, add_resource(fake_moodle))
    fake_moodle.file_errors[NOTES] = file_error('x', 'Use &lt;b&gt; here')
    _, failed = sync(*configured)
    failed[0].file.content_filename = 'a<b>.pdf'

    sent = {}
    for service_class, required in (
        (MailService, {'sender': 'a@b.c', 'server_host': 'smtp', 'server_port': 25, 'target': 'd@e.f'}),
        (TelegramService, {'token': '1:fake', 'chat_id': '42'}),
        (XmppService, {'sender': 'a@b.c', 'target': 'd@e.f'}),
    ):
        monkeypatch.setattr(service_class, 'deliver', lambda self, items: sent.update({self.CHANNEL: items}))
        service_class(configured[0], required).notify_about_failed_downloads(failed)
    ((_subject, _plain, mail),) = sent['mail']
    (telegram,), (xmpp,) = sent['telegram'], sent['xmpp']

    assert 'Use &lt;b&gt; here' in mail
    assert 'a&lt;b&gt;.pdf' in mail
    assert 'Use &lt;b&gt; here' in telegram
    assert 'a<b>' not in telegram
    assert 'Use <b> here' in xmpp


def test_repair_sends_no_token_to_an_old_site(workdir, fake_moodle, configured):
    set_modules(fake_moodle, add_resource(fake_moodle), add_resource(fake_moodle, 'x/y/z/other.pdf', module_id=502))
    sync(*configured)
    save_error_texts_like_older_versions(configured, workdir, 'notes.pdf')
    set_modules(fake_moodle, add_resource(fake_moodle, 'x/y/z/other.pdf', module_id=502))
    with HTTPServer(host='127.0.0.1', port=0) as old_site:
        old_site.expect_request(re.compile('.*')).respond_with_data(PDF)
        with sqlite3.connect(StateRecorder(*configured).db_file) as connection:
            connection.execute(
                "UPDATE files SET module_modname = 'forum', content_fileurl = ? WHERE content_filename = 'notes.pdf'",
                (f'{old_site.url_for("/")}webservice/pluginfile.php/{NOTES}',),
            )
        connection.close()

        _, failed = sync(*configured)

        assert failed == []
        assert old_site.log == []
