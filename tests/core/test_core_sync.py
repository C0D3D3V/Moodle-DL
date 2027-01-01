"""Stopping a sync from another thread, at every moment, and two runs at once."""

import asyncio
import signal
import threading

import pytest
from werkzeug import Response

from moodle_dl.core.run_control import RunControl, RunPhase, RunStoppedError
from moodle_dl.core.session import Session
from moodle_dl.core.sync import (
    download,
    find_needed_login,
    is_news_overdue,
    plan_sync,
    report_failed_run,
    send_news,
    sync,
)
from moodle_dl.database import StateRecorder
from moodle_dl.downloader.download_service import DownloadService
from moodle_dl.moodle.always_skip import always_skip_key
from moodle_dl.moodle.login_guard import FileElsewhereError
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.result_builder import ResultBuilder
from moodle_dl.notifications.telegram.telegram_service import TelegramService
from moodle_dl.types import TaskStatus
from tests.conftest import changed_files, load_configured
from tests.fake_moodle import FakeMoodle, add_course_with_two_files, file_error, moodle_error, resource_module, section
from tests.waiting import LIMIT_SECONDS, wait_to_be_cancelled, wait_until, wait_until_async

PDF = b'%PDF-1.4 notes\n'
NAMES = ['done.pdf', 'stalled.pdf']


@pytest.fixture
def site(fake_moodle):
    assert add_course_with_two_files(fake_moodle, PDF) == NAMES
    return fake_moodle


@pytest.fixture
def new_session(workdir, site):
    def create(folder=workdir, **options):
        config, opts = load_configured(folder, site, **options)
        return Session(opts, config)

    return create


@pytest.fixture
def channel(monkeypatch):
    "Telegram that only remembers its messages"
    messages = []
    monkeypatch.setattr(TelegramService, 'deliver', lambda _self, items: messages.append(' '.join(map(str, items))))
    return messages


@pytest.fixture
def telegram(new_session, channel):
    config = new_session(telegram={'token': '1:fake', 'chat_id': '42', 'send_error_msg': True}).config
    return [TelegramService(config)]


@pytest.fixture
def stalled_file(monkeypatch):
    "The second file arrives only in part, until it may arrive."
    has_begun, may_arrive = threading.Event(), threading.Event()
    send_file = FakeMoodle._handle_file

    def stall(site, request):
        if may_arrive.is_set() or not request.path.endswith('stalled.pdf'):
            return send_file(site, request)

        def content():
            yield PDF[:1]
            has_begun.set()
            may_arrive.wait(LIMIT_SECONDS)

        return Response(content(), headers={'Content-Length': str(10**9)})

    monkeypatch.setattr(FakeMoodle, '_handle_file', stall)
    yield has_begun, may_arrive
    may_arrive.set()


@pytest.fixture
def listens_to_ctrl_c():
    "Python ignores it if the tests were started in the background of a shell script."
    handler_before = signal.signal(signal.SIGINT, signal.default_int_handler)
    yield
    signal.signal(signal.SIGINT, handler_before)


def files_on_disk(workdir) -> list[str]:
    return sorted(path.name for path in workdir.rglob('*.pdf'))


def known_files(session) -> list[str]:
    courses = StateRecorder(session.config, session.opts).get_stored_files()
    return sorted(file.content_filename for file in changed_files(courses))


def not_sent(session) -> list[str]:
    courses = StateRecorder(session.config, session.opts).changes_to_notify()
    return sorted(file.content_filename for file in changed_files(courses))


class Run(threading.Thread):
    "One sync in a thread of its own"

    def __init__(self, session, control, services=()):
        super().__init__(daemon=True)
        self.args = session, control, services
        self.result = None
        self.error = None

    def run(self):
        try:
            self.result = sync(*self.args)
        except BaseException as error:
            self.error = error

    def wait(self):
        self.join(LIMIT_SECONDS)
        assert not self.is_alive()


def check_that_the_next_sync_completes_it(session, workdir):
    assert sync(session, RunControl(), []) == []

    assert files_on_disk(workdir) == NAMES
    assert known_files(session) == NAMES


def test_phases_come_in_their_order_and_the_download_can_be_watched(new_session):
    seen = []

    def remember(phase):
        seen.append((phase, control.download and len(control.download.all_tasks)))

    control = RunControl(remember)
    sync(new_session(), control, [])

    assert seen == [(RunPhase.SCANNING, None), (RunPhase.DOWNLOADING, 2), (RunPhase.NOTIFYING, 2)]
    assert control.download.status.files_downloaded == 2


def test_stop_before_the_start(new_session, workdir, site):
    session, control = new_session(), RunControl()
    control.request_stop()

    with pytest.raises(RunStoppedError):
        sync(session, control, [])

    assert site.requests == []
    assert not (workdir / 'moodle_state.db').exists()
    check_that_the_next_sync_completes_it(session, workdir)


def test_stop_during_the_scan(new_session, workdir, site):
    is_asked, may_answer = threading.Event(), threading.Event()
    contents = site.ws['core_course_get_contents']

    def answer_late(form):
        is_asked.set()
        may_answer.wait(LIMIT_SECONDS)
        return contents(form)

    site.ws['core_course_get_contents'] = answer_late
    session, control = new_session(), RunControl()
    run = Run(session, control)

    run.start()
    assert is_asked.wait(LIMIT_SECONDS)
    control.request_stop()
    # Moodle has not answered yet.
    run.wait()
    may_answer.set()

    assert isinstance(run.error, RunStoppedError)
    assert control.download is None
    assert files_on_disk(workdir) == []
    check_that_the_next_sync_completes_it(session, workdir)


@pytest.mark.parametrize('is_refused', [False, True])
def test_stop_during_a_call_that_blocks_ends_the_scan_after_it(new_session, site, is_refused):
    session, control = new_session(), RunControl()
    answer = site.ws['core_enrol_get_users_courses']

    def stop_and_answer(_form):
        control.request_stop()
        return {'exception': 'x', 'errorcode': 'x', 'message': 'x'} if is_refused else answer

    site.ws['core_enrol_get_users_courses'] = stop_and_answer

    with pytest.raises(RunStoppedError):
        sync(session, control, [])

    assert control.download is None


def test_stop_between_scan_and_download(new_session, workdir, channel, telegram):
    session, control = new_session(), RunControl()

    plan = asyncio.run(plan_sync(session, control))
    control.request_stop()
    failed = asyncio.run(download(session, plan, control))
    has_changes = send_news(telegram, plan.database, failed)

    assert (failed, has_changes, channel) == ([], False, [])
    assert files_on_disk(workdir) == []
    check_that_the_next_sync_completes_it(session, workdir)


def test_stop_during_the_download_keeps_what_has_arrived(new_session, workdir, stalled_file, channel, telegram):
    has_begun, may_arrive = stalled_file
    session, control = new_session(), RunControl()
    run = Run(session, control, telegram)

    run.start()
    assert has_begun.wait(LIMIT_SECONDS)
    wait_until(lambda: control.download.status.files_downloaded == 1)
    control.request_stop()
    run.wait()
    known = known_files(session)
    may_arrive.set()

    assert run.error is None
    assert run.result == []
    assert files_on_disk(workdir) == known == ['done.pdf']
    [message] = channel
    assert 'done.pdf' in message
    assert 'stalled.pdf' not in message
    assert not_sent(session) == []
    check_that_the_next_sync_completes_it(session, workdir)


def test_stop_during_the_notifications_loses_none(new_session, channel, telegram):
    session = new_session()
    control = RunControl(lambda phase: phase is RunPhase.NOTIFYING and control.request_stop())

    sync(session, control, telegram)

    assert len(channel) == 1
    assert not_sent(session) == []


def test_ctrl_c_ends_a_sync_without_downloads_after_the_course_that_is_saved(
    new_session, site, monkeypatch, listens_to_ctrl_c
):
    site.add_course(203, 'Algebra', site.course_contents[202])
    save_file = StateRecorder.save_file

    def press_ctrl_c_and_save(*args):
        monkeypatch.setattr(StateRecorder, 'save_file', save_file)
        signal.raise_signal(signal.SIGINT)
        save_file(*args)

    monkeypatch.setattr(StateRecorder, 'save_file', press_ctrl_c_and_save)
    session = new_session()
    session.opts.without_downloading_files = True

    with pytest.raises(KeyboardInterrupt):
        sync(session, RunControl(), [])

    assert known_files(session) == NAMES


def test_changes_count_as_sent_only_after_they_were_sent(new_session, telegram, monkeypatch):
    def fail(*_):
        raise ConnectionError('not reachable')

    monkeypatch.setattr(TelegramService, 'deliver', fail)
    session = new_session()

    sync(session, RunControl(), telegram)

    assert not_sent(session) == NAMES


def test_a_scan_that_is_stopped_twice_is_no_failure(new_session, monkeypatch):
    control = RunControl()

    async def stop_twice(*_):
        control.request_stop()
        control.request_stop()
        await wait_to_be_cancelled()

    monkeypatch.setattr(MoodleService, 'fetch_state', stop_twice)

    with pytest.raises(RunStoppedError):
        sync(new_session(), control, [])


def test_a_scan_makes_calls_at_the_same_time(new_session, site):
    site.add_course(203, 'Algebra', [])
    contents = site.ws['core_course_get_contents']
    both_have_arrived = threading.Barrier(2)

    def answer_together(form):
        both_have_arrived.wait(LIMIT_SECONDS)
        return contents(form)

    site.ws['core_course_get_contents'] = answer_together

    assert sync(new_session(), RunControl(), []) == []

    assert not both_have_arrived.broken


@pytest.mark.parametrize('is_refused', [False, True])
def test_no_changes_are_reported_only_if_the_scan_found_none(new_session, site, caplog, is_refused):
    caplog.set_level('INFO')
    session = new_session()
    if is_refused:
        site.file_errors[''] = file_error('nopermissions')

    sync(session, RunControl(), [])
    after_the_first = caplog.text
    site.file_errors.clear()
    sync(session, RunControl(), [])
    sync(session, RunControl(), [])

    assert 'No changes found' not in after_the_first
    assert caplog.text.count('No changes found') == (1 if is_refused else 2)


def test_a_scan_that_somebody_else_cancels_is_not_stopped(new_session, monkeypatch):
    is_waiting = threading.Event()

    async def never_answer(*_):
        is_waiting.set()
        await wait_to_be_cancelled()

    monkeypatch.setattr(MoodleService, 'fetch_state', never_answer)
    control = RunControl()

    async def cancel():
        scan = asyncio.create_task(plan_sync(new_session(), control))
        await wait_until_async(is_waiting.is_set)
        # The user has also asked for a stop in the same moment.
        control.request_stop()
        scan.cancel()
        with pytest.raises(asyncio.CancelledError):
            await scan

    asyncio.run(cancel())


@pytest.mark.parametrize('error', [RunStoppedError(), KeyboardInterrupt(), BrokenPipeError()], ids=repr)
def test_nobody_gets_a_message_about_a_run_that_was_stopped(channel, telegram, error):
    report_failed_run(telegram, error)
    messages_about_the_stop = len(channel)
    report_failed_run(telegram, OSError('disk'))

    assert messages_about_the_stop == 0
    assert len(channel) == 1


def test_one_session_can_sync_again_in_another_event_loop(new_session, site):
    for number in range(30):
        site.add_course(300 + number, f'Course {number}', [])
    session = new_session(max_parallel_api_calls=1)
    session.load_config()

    results = [sync(session, RunControl(), []) for _ in range(2)]

    assert results == [[], []]
    assert len(site.calls_of('core_course_get_contents')) == 62


def test_a_session_uses_the_options_after_it_has_read_the_config_again(new_session, workdir, site):
    session = new_session()
    session.opts.command_line_options['max_parallel_downloads'] = 4
    old_client, _ = session.connect()
    load_configured(workdir, site, max_parallel_api_calls=3, max_parallel_downloads=9, download_chunk_size=2048)

    session.load_config()

    assert session.connect()[0] is not old_client
    options = session.opts
    assert (options.max_parallel_api_calls, options.max_parallel_downloads) == (3, 4)
    assert options.download_chunk_size == 2048


def test_a_stop_reaches_only_its_own_run(new_session, tmp_path, site):
    is_asked, may_answer = threading.Event(), threading.Event()
    contents = site.ws['core_course_get_contents']
    waiting = []
    lock = threading.Lock()

    def answer_together(form):
        with lock:
            waiting.append(form)
            if len(waiting) == 2:
                is_asked.set()
        may_answer.wait(LIMIT_SECONDS)
        return contents(form)

    site.ws['core_course_get_contents'] = answer_together
    folders = [tmp_path / 'one', tmp_path / 'two']
    runs = []
    for folder in folders:
        folder.mkdir()
        runs.append(Run(new_session(folder), RunControl()))
        runs[-1].start()

    # Both scans run now.
    assert is_asked.wait(LIMIT_SECONDS)
    runs[0].args[1].request_stop()
    runs[0].wait()
    may_answer.set()
    runs[1].wait()

    assert isinstance(runs[0].error, RunStoppedError)
    assert runs[1].error is None
    assert [files_on_disk(folder) for folder in folders] == [[], NAMES]


@pytest.fixture
def two_sessions(new_session, tmp_path, site):
    "Only the first one restricts the names. Each entry has the names that the disk must have at the end."
    url = site.add_file('9/mod_resource/content/1/1.pdf', PDF)
    module = resource_module(700, 'L\u00f6sung', url, 'L\u00f6sung 1.pdf', len(PDF), 1)
    site.add_course(204, '\u00dcbung', [section(41, 'Einf\u00fchrung', [module])])
    result = []
    for number, (restricted, path) in enumerate(
        [(True, 'Ubung/Einfuhrung/Losung_1.pdf'), (False, '\u00dcbung/Einf\u00fchrung/L\u00f6sung 1.pdf')]
    ):
        folder = tmp_path / str(number)
        folder.mkdir()
        result.append((new_session(folder, restricted_filenames=restricted), folder, path))
    return result


def test_two_runs_at_once_name_files_after_their_own_settings(two_sessions, site):
    contents = site.ws['core_course_get_contents']
    both_have_begun = threading.Barrier(2)

    def answer_when_both_have_begun(form):
        if form['courseid'] == '204':
            both_have_begun.wait(LIMIT_SECONDS)
        return contents(form)

    site.ws['core_course_get_contents'] = answer_when_both_have_begun
    runs = [Run(session, RunControl()) for session, _, _ in two_sessions]
    for run in runs:
        run.start()
    for run in runs:
        run.wait()

    assert [run.error for run in runs] == [None, None]
    for _, folder, path in two_sessions:
        assert (folder / path).is_file()


def test_a_scan_does_not_change_the_names_in_the_download_of_another_session(two_sessions):
    plans = [asyncio.run(plan_sync(session, RunControl())) for session, _, _ in two_sessions]

    for (session, _, _), plan in zip(two_sessions, plans, strict=True):
        assert asyncio.run(download(session, plan, RunControl())) == []

    for _, folder, path in two_sessions:
        assert (folder / path).is_file()


def test_each_download_reads_pieces_of_its_own_size(new_session, tmp_path, site, monkeypatch):
    site.add_course(204, 'Databases', [])
    received = []
    report = DownloadService.status_callback

    def remember(service, event, task, **extra):
        received.append((service, extra.get('bytes_received', 0)))
        report(service, event, task, **extra)

    monkeypatch.setattr(DownloadService, 'status_callback', remember)
    services = []
    for size in (3, 5):
        folder = tmp_path / str(size)
        folder.mkdir()
        session = new_session(folder)
        session.opts.download_chunk_size = size
        plan = asyncio.run(plan_sync(session, RunControl()))
        services.append(DownloadService(plan.courses, session.config, session.opts, plan.database))

    for service in services:
        asyncio.run(service.run())

    assert [max(size for owner, size in received if owner is service) for service in services] == [3, 5]


@pytest.mark.parametrize('function', ['core_webservice_get_site_info', 'core_enrol_get_users_courses'])
def test_a_stop_does_not_wait_for_a_moodle_that_never_answers(new_session, workdir, site, function):
    is_asked, may_answer = threading.Event(), threading.Event()
    answer = site.ws[function]

    def never_answer(form):
        is_asked.set()
        may_answer.wait(LIMIT_SECONDS)
        return answer(form) if callable(answer) else answer

    site.ws[function] = never_answer
    session, control = new_session(), RunControl()
    run = Run(session, control)
    run.start()
    assert is_asked.wait(LIMIT_SECONDS)

    control.request_stop()
    run.join(LIMIT_SECONDS / 3)
    has_ended = not run.is_alive()
    may_answer.set()

    assert has_ended
    assert isinstance(run.error, RunStoppedError)
    site.ws[function] = answer
    check_that_the_next_sync_completes_it(session, workdir)


@pytest.mark.parametrize('refused', ['core_enrol_get_users_courses', 'mod_assign_get_assignments'])
def test_a_stop_does_not_wait_for_the_check_of_the_login(new_session, workdir, site, refused):
    is_checked, may_answer = threading.Event(), threading.Event()
    account = site.ws['core_webservice_get_site_info']
    answer = site.ws.get(refused)
    questions = []

    def answer_only_the_first(form):
        questions.append(form)
        if len(questions) > 1:
            is_checked.set()
            may_answer.wait(LIMIT_SECONDS)
        return account(form) if callable(account) else account

    site.ws['core_webservice_get_site_info'] = answer_only_the_first
    site.ws[refused] = moodle_error('accessexception', 'Access control exception')
    session, control = new_session(), RunControl()
    run = Run(session, control)
    run.start()
    assert is_checked.wait(LIMIT_SECONDS)

    control.request_stop()
    run.join(LIMIT_SECONDS / 3)
    has_ended = not run.is_alive()
    may_answer.set()

    assert has_ended
    assert isinstance(run.error, RunStoppedError)
    site.ws['core_webservice_get_site_info'] = account
    site.ws[refused] = answer
    check_that_the_next_sync_completes_it(session, workdir)


class LedAwayTask:
    "A download that was refused because its server led elsewhere"

    sends_token = True

    def __init__(self, session):
        self.opts = session.opts
        self.opts.token = session.config.get_token()
        self.status = TaskStatus()
        self.status.error = FileElsewhereError('learn.example')


@pytest.mark.parametrize('is_stopped_before', [True, False])
def test_after_a_stop_nobody_waits_for_the_question_whether_the_moodle_has_moved(
    new_session, monkeypatch, is_stopped_before
):
    session, control = new_session(), RunControl()
    is_asked, may_answer = threading.Event(), threading.Event()

    def stay_silent(_service):
        is_asked.set()
        may_answer.wait(LIMIT_SECONDS)

    monkeypatch.setattr(MoodleService, 'check_that_login_is_valid', stay_silent)
    failed = [LedAwayTask(session)]
    results = []
    thread = threading.Thread(
        target=lambda: results.append(asyncio.run(find_needed_login(session, failed, control))), daemon=True
    )
    if is_stopped_before:
        control.request_stop()
    thread.start()
    if not is_stopped_before:
        assert is_asked.wait(LIMIT_SECONDS)
        control.request_stop()

    thread.join(LIMIT_SECONDS / 2)

    try:
        assert results == [(None, failed)]
        assert is_asked.is_set() is not is_stopped_before
    finally:
        may_answer.set()


def test_a_stop_after_the_answer_does_not_cancel_what_follows():
    control = RunControl()

    async def ask_and_go_on():
        answer = await control.ask(lambda: 'answer')
        control.request_stop()
        await asyncio.sleep(0)
        return answer

    assert asyncio.run(ask_and_go_on()) == 'answer'


def test_a_stop_during_the_comparison_ends_the_scan_before_the_next_step(new_session, workdir, monkeypatch):
    session, control = new_session(), RunControl()
    add_files = ResultBuilder.add_files_to_courses

    def stop_and_add_files(*args):
        control.request_stop()
        add_files(*args)

    compared = []
    with monkeypatch.context() as patch:
        patch.setattr(ResultBuilder, 'add_files_to_courses', stop_and_add_files)
        patch.setattr(StateRecorder, 'changes_of_new_version', lambda *_: compared.append(True))
        with pytest.raises(RunStoppedError):
            sync(session, control, [])

    assert compared == []
    check_that_the_next_sync_completes_it(session, workdir)


def lose_the_notification(session, telegram, monkeypatch) -> None:
    def fail(*_):
        raise ConnectionError('not reachable')

    with monkeypatch.context() as patch:
        patch.setattr(TelegramService, 'deliver', fail)
        sync(session, RunControl(), telegram)


def test_news_are_overdue_only_if_no_download_comes_that_sends_them(new_session, site, telegram, monkeypatch):
    session = new_session()
    is_overdue_before = is_news_overdue(session, asyncio.run(plan_sync(session, RunControl())))
    lose_the_notification(session, telegram, monkeypatch)
    is_overdue_without_new_files = is_news_overdue(session, asyncio.run(plan_sync(session, RunControl())))
    url = site.add_file('99/mod_resource/content/1/new.pdf', PDF)
    site.add_course(299, 'Algebra', [section(99, 'Week 1', [resource_module(999, 'New', url, 'new.pdf', len(PDF), 1)])])
    plan = asyncio.run(plan_sync(session, RunControl(), keep_always_skipped=True))
    is_overdue_with_a_new_file = is_news_overdue(session, plan)
    [(course, file)] = [(course, file) for course in plan.courses for file in course.files]
    session.config.set_property('always_skip_files', [always_skip_key(course.id, file)])
    is_overdue_with_a_skipped_file = is_news_overdue(session, plan)

    assert (is_overdue_before, is_overdue_with_a_new_file) == (False, False)
    assert (is_overdue_without_new_files, is_overdue_with_a_skipped_file) == (True, True)
