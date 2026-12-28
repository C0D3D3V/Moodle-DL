"""Both ways to call a web service tell the same failures apart, and no text of an error holds a cookie."""

import asyncio
import errno
import socket
import ssl

import pytest
from werkzeug import Response

from moodle_dl.failures import RunFailureKind, classify_failed_run, describe_for_a_bug_report
from moodle_dl.moodle.request_helper import RequestHelper
from moodle_dl.types import MoodleURL
from tests.conftest import call_async
from tests.fake_moodle import TOKEN, moodle_error

COOKIE = 'abcdef0123456789abcdef'
CONTENTS = 'core_course_get_contents'


@pytest.fixture(params=['sync', 'async'])
def fail(request, fake_moodle, configured, monkeypatch):
    "Returns a function that calls Moodle, and returns the error that the call raises."
    monkeypatch.setattr('moodle_dl.moodle.request_helper.sleep', lambda _seconds: None)
    sleep = asyncio.sleep
    monkeypatch.setattr(asyncio, 'sleep', lambda _seconds: sleep(0))
    config, opts = configured

    def call(answer=None, url=None):
        fake_moodle.ws[CONTENTS] = lambda _form: answer
        client = RequestHelper(config, opts, url or config.get_moodle_URL(), TOKEN)
        # A real run stops with every kind of error.
        with pytest.raises(Exception) as failure:  # noqa: PT011
            if request.param == 'sync':
                client.post(CONTENTS)
            else:
                asyncio.run(call_async(client, CONTENTS))
        return failure.value

    return call


@pytest.mark.parametrize(
    ('answer', 'kind'),
    [
        (Response('Forbidden', 403), 'APP_ACCESS'),
        (Response('Not found', 404), 'APP_ACCESS'),
        (Response('Slow down', 429), 'MOODLE_PROBLEM'),
        (Response('Error', 500), 'MOODLE_PROBLEM'),
        (Response('Maintenance', 503), 'MAINTENANCE'),
        (Response('<html>Log in</html>', content_type='text/html'), 'APP_ACCESS'),
        (Response('<html>Log in</html>', content_type='application/json'), 'APP_ACCESS'),
        (moodle_error('invalidtoken', 'x'), 'LOGIN'),
        (moodle_error('ex_unabletolock', 'x'), 'MOODLE_PROBLEM'),
    ],
)
def test_the_kind_of_a_refused_call(fail, answer, kind):
    assert classify_failed_run(fail(answer)) == RunFailureKind[kind]


def test_no_header_and_no_page_of_the_server_is_in_the_text(fail):
    page = Response('<html>secret page</html>', 403, {'Set-Cookie': f'MoodleSession={COOKIE}; path=/'})

    text = describe_for_a_bug_report(fail(page))

    assert 'BadStatusError' in text
    assert '403' in text
    for unwanted in (COOKIE, 'Set-Cookie', '<html>'):
        assert unwanted not in text


def test_a_refused_certificate_is_not_a_missing_connection(fail, monkeypatch):
    def refuse(*_args, sock=None, **_kwargs):
        if sock is not None:
            # asyncio does it too. Otherwise a later test finds the open socket.
            sock.close()
        raise ssl.SSLCertVerificationError(1, 'certificate verify failed: certificate has expired')

    monkeypatch.setattr(ssl.SSLContext, 'wrap_socket', refuse)
    monkeypatch.setattr(asyncio.BaseEventLoop, 'create_connection', refuse)

    with socket.create_server(('127.0.0.1', 0)) as server:
        error = fail(url=MoodleURL(False, f'127.0.0.1:{server.getsockname()[1]}', '/'))

    assert classify_failed_run(error) == RunFailureKind.CERTIFICATE


def test_a_log_that_can_not_be_written_is_no_problem_of_the_connection(fail, monkeypatch):
    def fail_to_write(*_args):
        raise OSError(errno.ENOSPC, 'x')

    monkeypatch.setattr(RequestHelper, 'log_response', fail_to_write)

    assert classify_failed_run(fail([])) == RunFailureKind.DISK_FULL
