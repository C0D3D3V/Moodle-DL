"""Ctrl+C ends a real `moodle-dl` run at once. Nobody gets a message about it, and the next run goes on from there."""

import signal
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing

import pytest
from werkzeug import Response

from tests.conftest import run_cli, write_config
from tests.fake_moodle import FakeMoodle, resource_module, section
from tests.waiting import LIMIT_SECONDS, wait_until

PDF = b'%PDF-1.4 notes\n'

# A program that was started in the background of a shell script ignores the signal, and so do its children.
LISTEN_TO_CTRL_C = 'import signal\nsignal.signal(signal.SIGINT, signal.default_int_handler)\n'

pytestmark = pytest.mark.skipif(sys.platform == 'win32', reason='Windows sends Ctrl+C only to a whole console')


@pytest.fixture
def site(workdir, fake_moodle, messenger):
    modules = []
    for number, name in enumerate(('done.pdf', 'stalled.pdf')):
        url = fake_moodle.add_file(f'{number}/mod_resource/content/1/{name}', PDF)
        modules.append(resource_module(600 + number, name, url, name, len(PDF), 1))
    fake_moodle.add_course(202, 'Analysis', [section(21, 'Week 1', modules)])
    telegram = {'token': '1:fake', 'chat_id': '42', 'send_error_msg': True}
    write_config(workdir, fake_moodle, telegram=telegram, language='en')
    return fake_moodle


@pytest.fixture
def may_answer():
    event = threading.Event()
    yield event
    event.set()


def run_and_press_ctrl_c(workdir, prepare, when) -> str:
    "@return: What the run has printed"
    process = subprocess.Popen(
        [
            sys.executable,
            '-c',
            f'{LISTEN_TO_CTRL_C}{prepare}\nfrom moodle_dl.main import main; main()',
            '--path',
            str(workdir),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        wait_until(when)
        process.send_signal(signal.SIGINT)
        output, _ = process.communicate(timeout=LIMIT_SECONDS)
    finally:
        process.kill()
    assert process.returncode == 1, output
    return output


def check_that_the_next_run_completes_it(workdir, messenger):
    assert messenger.received == []
    assert not (workdir / 'running.lock').exists()

    result = run_cli('--path', str(workdir), prepare=messenger.redirect_telegram)

    assert result.returncode == 0, result.stdout + result.stderr
    folder = workdir / 'Analysis' / 'Week 1'
    assert {path.name: path.read_bytes() for path in folder.iterdir()} == {'done.pdf': PDF, 'stalled.pdf': PDF}
    [(_path, body)] = messenger.received
    assert 'done.pdf' in body['text']
    assert 'stalled.pdf' in body['text']


def test_ctrl_c_during_the_scan(workdir, site, messenger, may_answer):
    is_asked = threading.Event()
    contents = site.ws['core_course_get_contents']

    def answer_late(form):
        is_asked.set()
        may_answer.wait(LIMIT_SECONDS)
        return contents(form)

    site.ws['core_course_get_contents'] = answer_late

    output = run_and_press_ctrl_c(workdir, messenger.redirect_telegram, is_asked.is_set)
    may_answer.set()

    assert 'KeyboardInterrupt' in output
    assert not (workdir / 'Analysis').exists()
    check_that_the_next_run_completes_it(workdir, messenger)


def test_ctrl_c_during_the_download(workdir, site, messenger, may_answer, monkeypatch):
    has_begun = threading.Event()
    send_file = FakeMoodle._handle_file

    def stall(moodle, request):
        if not request.path.endswith('stalled.pdf') or may_answer.is_set():
            return send_file(moodle, request)

        def content():
            yield PDF[:4]
            has_begun.set()
            may_answer.wait(LIMIT_SECONDS)

        return Response(content(), headers={'Content-Length': str(len(PDF))})

    monkeypatch.setattr(FakeMoodle, '_handle_file', stall)

    def is_one_file_saved():
        with closing(sqlite3.connect(workdir / 'moodle_state.db')) as connection:
            return connection.execute('SELECT COUNT(*) FROM files').fetchone() == (1,)

    run_and_press_ctrl_c(workdir, messenger.redirect_telegram, lambda: has_begun.is_set() and is_one_file_saved())
    may_answer.set()

    check_that_the_next_run_completes_it(workdir, messenger)
