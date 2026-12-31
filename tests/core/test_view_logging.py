"""No request of a sync logs a view, and the opt in of the cookie mods opens a page only once."""

import asyncio
import logging
import sqlite3
from pathlib import Path

import pytest
from pytest_httpserver import HTTPServer

from moodle_dl.database import StateRecorder
from moodle_dl.downloader.fake_download_service import FakeDownloadService
from moodle_dl.downloader.task import Task
from moodle_dl.file_naming import FileNaming
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.view_logging import remove_files_that_would_log_a_view
from moodle_dl.types import Course, DownloadSkippedError, File, MoodleURL
from moodle_dl.utils import MoodleDLCookieJar
from tests.conftest import changed_files, load_configured, sync
from tests.fake_moodle import resource_module, section

VIDEO = b'\x00\x00\x00\x18ftypmp42' + b'v' * 5000
OPT_IN = 'download_lti_and_log_view'


@pytest.fixture
def moodle(fake_moodle):
    fake_moodle.enable_web_login()
    return fake_moodle


@pytest.fixture
def lecture_tool(moodle):
    "An LTI tool with a video, and the launch page Moodle shows for it."
    with HTTPServer(host='127.0.0.1', port=0) as tool:
        tool.expect_request('/lti').respond_with_data(
            '<html><title>Recording</title><video src="/lecture.mp4"></video></html>', content_type='text/html'
        )
        tool.expect_request('/lecture.mp4').respond_with_data(VIDEO, content_type='video/mp4')
        moodle.pages['/mod/lti/view.php'] = '<iframe src="launch.php"></iframe>'
        moodle.pages['/mod/lti/launch.php'] = (
            f'<form id="ltiLaunchForm" action="{tool.url_for("/lti")}" method="post">'
            '<input type="hidden" name="user_id" value="7"></form>'
        )
        yield tool


def activity(site, module_id, modname, name, **fields):
    return {
        'id': module_id,
        'name': name,
        'modname': modname,
        'url': f'{site.base_url}mod/{modname}/view.php?id={module_id}',
        **fields,
    }


def url_activity(site, module_id, name, url):
    contents = [{'type': 'url', 'filename': name, 'filepath': '/', 'filesize': 0, 'fileurl': url, 'timemodified': 1}]
    return activity(site, module_id, 'url', name, contents=contents)


def add_course(site, *modules, section_name='Week 1'):
    site.ws['core_enrol_get_users_courses'] = []
    site.add_course(101, 'Linear Algebra', [section(11, section_name, list(modules))])


def videos(workdir):
    return [path.read_bytes() for path in workdir.rglob('*.mp4')]


def launches(site):
    return [request for request in site.requests if '/mod/lti/' in request]


def test_no_request_of_a_sync_logs_a_view(workdir, moodle):
    with HTTPServer(host='localhost', port=0) as other_site:
        other_site.expect_request('/short').respond_with_data(
            status=302, headers={'Location': f'{moodle.base_url}mod/page/view.php?id=9'}
        )
        for path in ('/mod/page/view.php', '/mod/lti/view.php', '/mod/lti/launch.php', '/course/view.php'):
            moodle.pages[path] = 'page'
        links = f'<a href="{moodle.base_url}mod/page/view.php?id=9">Page</a> <a href="{moodle.base_url}my/">My</a>'
        add_course(
            moodle,
            activity(moodle, 501, 'lti', 'Lecture recording'),
            activity(moodle, 502, 'kalvidres', 'Kaltura video'),
            activity(moodle, 503, 'helixmedia', 'Helix video'),
            activity(moodle, 504, 'label', 'Label', description=links),
            url_activity(moodle, 505, 'Course', f'{moodle.base_url}course/view.php?id=101'),
            url_activity(moodle, 506, 'Short link', other_site.url_for('/short')),
        )
        config, opts = load_configured(
            workdir,
            moodle,
            download_also_with_cookie=True,
            download_linked_files=True,
            download_descriptions=True,
            download_links_in_descriptions=True,
            write_url_link=True,
        )

        _, failed = sync(config, opts)
        second_changes, _ = sync(config, opts)

        assert other_site.log

    assert moodle.requests_that_log_a_view == []
    assert 'GET /user/preferences.php' in moodle.requests
    assert failed == []
    assert changed_files(second_changes) == []
    assert {path.stem for path in workdir.rglob('*.url')} >= {'Course', 'Short link'}


def test_skipped_activities_are_named_with_their_option(workdir, moodle, caplog):
    add_course(moodle, activity(moodle, 501, 'lti', 'Lecture recording'))
    config, opts = load_configured(workdir, moodle)

    with caplog.at_level(logging.INFO):
        changes, _ = sync(config, opts)

    assert changed_files(changes) == []
    (message,) = [record.getMessage() for record in caplog.records if 'Skipped lti' in record.getMessage()]
    assert 'Lecture recording' in message
    assert OPT_IN in message


def test_only_links_to_files_of_the_site_are_kept_for_the_download_with_cookies(configured, moodle):
    config, opts = configured
    moodle_url = MoodleURL(use_http=False, domain='moodle.example.org', path='/')
    links = [moodle_url.url_base + path for path in ('mod/page/view.php?id=9', 'pluginfile.php/1/intro.pdf')]
    course = Course(101, 'Linear Algebra', naming=FileNaming(restricted=False))
    course.files = [
        File(
            module_id=504,
            section_name='Week 1',
            section_id=11,
            module_name='Label',
            content_filepath='/',
            content_filename=link,
            content_fileurl=link,
            content_filesize=0,
            content_timemodified=0,
            module_modname='cookie_mod-description-label',
            content_type='description-url',
            content_isexternalfile=True,
        )
        for link in links
    ]

    courses = remove_files_that_would_log_a_view([course], moodle_url, [], True, StateRecorder(config, opts))

    assert [file.content_fileurl for file in changed_files(courses)] == links[1:]


def test_opt_in_downloads_the_video_and_opens_the_page_only_once(workdir, moodle, lecture_tool):
    add_course(moodle, activity(moodle, 501, 'lti', 'Lecture recording'))
    config, opts = load_configured(workdir, moodle, **{OPT_IN: True})

    changes, failed = sync(config, opts)
    second_changes, _ = sync(config, opts)

    assert failed == []
    assert videos(workdir) == [VIDEO]
    assert [file.module_name for file in changed_files(changes)] == ['Lecture recording']
    assert changed_files(second_changes) == []
    assert launches(moodle) == ['GET /mod/lti/launch.php?triggerview=0&id=501']
    assert moodle.requests_that_log_a_view == []


def test_opt_in_downloads_a_new_video_as_a_reported_change(workdir, moodle, lecture_tool):
    add_course(moodle, activity(moodle, 501, 'lti', 'Lecture recording'))
    config, opts = load_configured(workdir, moodle, **{OPT_IN: True})

    sync(config, opts)

    (reported,) = changed_files(StateRecorder(config, opts).changes_to_notify())
    assert reported.saved_to.endswith('.mp4')


def test_opt_in_of_one_activity_type_does_not_open_another(workdir, moodle, lecture_tool):
    add_course(moodle, activity(moodle, 501, 'lti', 'Lecture'), activity(moodle, 502, 'kalvidres', 'Kaltura video'))
    config, opts = load_configured(workdir, moodle, **{OPT_IN: True})

    sync(config, opts)

    assert videos(workdir) == [VIDEO]
    assert not [request for request in moodle.requests if 'kalvidres' in request]


@pytest.mark.parametrize('mod, page', [('kalvidres', 'view.php'), ('helixmedia', 'launch.php')])
def test_opt_in_of_the_other_activity_types_opens_their_page_only_once(workdir, moodle, mod, page):
    moodle.pages[f'/mod/{mod}/{page}'] = 'This video is not available'
    add_course(moodle, activity(moodle, 501, mod, 'Lecture recording'))
    config, opts = load_configured(workdir, moodle, **{f'download_{mod}_and_log_view': True})

    sync(config, opts)
    sync(config, opts)

    (request,) = [request for request in moodle.requests if '/mod/' in request]
    assert request.startswith(f'GET /mod/{mod}/{page}?')


def test_failed_download_is_not_tried_again_until_it_is_removed_from_the_database(
    workdir, moodle, lecture_tool, caplog
):
    launch_page = moodle.pages['/mod/lti/launch.php']
    moodle.pages['/mod/lti/launch.php'] = 'This tool is not supported'
    add_course(moodle, activity(moodle, 501, 'lti', 'Lecture recording'))
    config, opts = load_configured(workdir, moodle, **{OPT_IN: True})
    _, failed = sync(config, opts)
    moodle.pages['/mod/lti/launch.php'] = launch_page

    with caplog.at_level(logging.INFO):
        _, failed_again = sync(config, opts)
    launches_before_retry = launches(moodle)
    database = StateRecorder(config, opts)
    database.batch_delete_files_from_db(changed_files(database.get_stored_files()))
    sync(config, opts)

    assert [task.file.module_name for task in failed] == ['Lecture recording']
    assert failed_again == []
    assert len(launches_before_retry) == 1
    assert any('--manage-database' in record.getMessage() for record in caplog.records if record.levelname == 'INFO')
    assert videos(workdir) == [VIDEO]


def test_hidden_and_shown_again_activity_is_not_opened_again(workdir, moodle, lecture_tool):
    lecture = activity(moodle, 501, 'lti', 'Lecture recording')
    other = url_activity(moodle, 505, 'Link', 'https://example.invalid/')
    config, opts = load_configured(workdir, moodle, **{OPT_IN: True})
    for modules in ([lecture, other], [other], [lecture, other]):
        add_course(moodle, *modules)
        sync(config, opts)

    assert len(launches(moodle)) == 1


def test_activity_that_is_still_locked_is_downloaded_once_it_opens(workdir, moodle, lecture_tool):
    lecture = activity(moodle, 501, 'lti', 'Lecture recording')
    locked_lecture = {key: value for key, value in lecture.items() if key != 'url'}
    config, opts = load_configured(workdir, moodle, **{OPT_IN: True})
    add_course(moodle, locked_lecture)
    _, failed = sync(config, opts)
    add_course(moodle, lecture)

    sync(config, opts)

    assert failed == []
    assert videos(workdir) == [VIDEO]


def test_renamed_section_does_not_open_the_page_again(workdir, moodle, lecture_tool):
    lecture = activity(moodle, 501, 'lti', 'Lecture recording')
    config, opts = load_configured(workdir, moodle, **{OPT_IN: True})
    for section_name in ('Week 1', 'Introduction', 'Introduction'):
        add_course(moodle, lecture, section_name=section_name)
        sync(config, opts)

    assert len(launches(moodle)) == 1
    (video,) = workdir.rglob('*.mp4')
    assert video.parent.name == 'Introduction'
    assert video.read_bytes() == VIDEO
    (stored,) = changed_files(StateRecorder(config, opts).get_stored_files())
    assert stored.saved_to == str(video)


def test_renamed_activity_keeps_its_video(workdir, moodle, lecture_tool):
    config, opts = load_configured(workdir, moodle, **{OPT_IN: True})
    for name in ('Lecture recording', 'Lecture 1', 'Lecture 1'):
        add_course(moodle, activity(moodle, 501, 'lti', name))
        sync(config, opts)

    assert videos(workdir) == [VIDEO]
    assert len(launches(moodle)) == 1


@pytest.mark.parametrize('is_removed_on_moodle', [False, True])
def test_video_of_a_renamed_activity_is_not_offered_as_an_old_copy(workdir, moodle, lecture_tool, is_removed_on_moodle):
    other = url_activity(moodle, 505, 'Link', 'https://example.invalid/')
    config, opts = load_configured(workdir, moodle, **{OPT_IN: True})
    for name in ('Lecture recording', 'Lecture 1'):
        add_course(moodle, activity(moodle, 501, 'lti', name), other)
        sync(config, opts)
    if is_removed_on_moodle:
        add_course(moodle, other)
        sync(config, opts)

    old_files = changed_files(StateRecorder(config, opts).get_old_files())

    assert videos(workdir) == [VIDEO]
    assert old_files == []


def test_activity_marked_as_done_does_not_claim_the_file_of_another_one(workdir, moodle, lecture_tool):
    url = moodle.add_file('42/mod_resource/content/1/Skript.pdf', b'%PDF')
    script = resource_module(502, 'Skript', url, 'Skript.pdf', 4, 1)
    lecture = activity(moodle, 501, 'lti', 'Skript.pdf')
    config, opts = load_configured(workdir, moodle, **{OPT_IN: True})
    add_course(moodle, script)
    sync(config, opts)
    add_course(moodle, script, lecture)
    database = StateRecorder(config, opts)
    changes = asyncio.run(MoodleService(config, opts).fetch_state(database))
    asyncio.run(FakeDownloadService(changes, config, opts, database).run())
    moodle.course_contents[101] = [section(11, 'Week 1', [script]), section(12, 'Week 2', [lecture])]

    sync(config, opts)

    (path,) = workdir.rglob('Skript*.pdf')
    assert path.parent.name == 'Week 1'


def test_video_survives_a_move_that_can_not_be_stored(workdir, moodle, lecture_tool, monkeypatch):
    lecture = activity(moodle, 501, 'lti', 'Lecture recording')
    config, opts = load_configured(workdir, moodle, **{OPT_IN: True})
    add_course(moodle, lecture)
    sync(config, opts)
    add_course(moodle, lecture, section_name='Introduction')

    def fail(*_):
        raise sqlite3.OperationalError('disk is full')

    monkeypatch.setattr(StateRecorder, 'move_file', fail)
    _, failed = sync(config, opts)

    assert len(failed) == 1
    (video,) = workdir.rglob('*.mp4')
    assert video.parent.name == 'Week 1'


def test_failed_activity_that_was_hidden_can_be_tried_again(workdir, moodle, lecture_tool, caplog):
    launch_page = moodle.pages['/mod/lti/launch.php']
    moodle.pages['/mod/lti/launch.php'] = 'This tool is not supported'
    lecture = activity(moodle, 501, 'lti', 'Lecture recording')
    other = url_activity(moodle, 505, 'Link', 'https://example.invalid/')
    config, opts = load_configured(workdir, moodle, **{OPT_IN: True})
    for modules in ([lecture, other], [other]):
        add_course(moodle, *modules)
        sync(config, opts)
    moodle.pages['/mod/lti/launch.php'] = launch_page
    add_course(moodle, lecture, other)

    with caplog.at_level(logging.INFO):
        sync(config, opts)
    launches_before_retry = len(launches(moodle))
    database = StateRecorder(config, opts)
    listed = [file for file in changed_files(database.get_stored_files()) if file.module_id == 501]
    database.batch_delete_files_from_db(listed)
    sync(config, opts)

    assert launches_before_retry == 1
    assert any('without a file: Lecture recording' in record.getMessage() for record in caplog.records)
    assert len(listed) == 1
    assert videos(workdir) == [VIDEO]


def test_removed_activity_that_was_never_downloaded_is_not_reported(workdir, moodle, lecture_tool):
    moodle.pages['/mod/lti/launch.php'] = 'This tool is not supported'
    other = url_activity(moodle, 505, 'Link', 'https://example.invalid/')
    config, opts = load_configured(workdir, moodle, **{OPT_IN: True})
    add_course(moodle, activity(moodle, 501, 'lti', 'Lecture recording'), other)
    sync(config, opts)
    add_course(moodle, other)

    sync(config, opts)

    reported = changed_files(StateRecorder(config, opts).changes_to_notify())
    assert [file.module_name for file in reported] == ['Link']


def test_another_activity_of_the_same_type_is_downloaded_too(workdir, moodle, lecture_tool):
    first = activity(moodle, 501, 'lti', 'Lecture 1')
    second = activity(moodle, 502, 'lti', 'Lecture 2')
    config, opts = load_configured(workdir, moodle, **{OPT_IN: True})
    add_course(moodle, first)
    sync(config, opts)
    add_course(moodle, first, second)
    sync(config, opts)
    database = StateRecorder(config, opts)
    database.batch_delete_files_from_db(
        [file for file in changed_files(database.get_stored_files()) if file.module_id == 501]
    )

    sync(config, opts)

    assert [request.rsplit('=')[-1] for request in launches(moodle)] == ['501', '502', '501']


def test_several_video_passwords_do_not_open_the_page_several_times(workdir, moodle, lecture_tool):
    moodle.pages['/mod/lti/launch.php'] = 'Wrong password'
    add_course(moodle, activity(moodle, 501, 'lti', 'Lecture recording'))
    config, opts = load_configured(
        workdir, moodle, **{OPT_IN: True}, video_passwords={'127.0.0.1': ['one', 'two', 'three']}
    )

    sync(config, opts)

    assert len(launches(moodle)) == 1


@pytest.mark.parametrize(
    'options', [{'postprocessors': [{'key': 'No'}]}, ['noplaylist'], {'ffmpeg_location': ['/usr/bin/ffmpeg']}]
)
def test_wrong_yt_dlp_options_do_not_use_up_the_only_try(workdir, moodle, lecture_tool, options):
    add_course(moodle, activity(moodle, 501, 'lti', 'Lecture recording'))
    config, opts = load_configured(workdir, moodle, **{OPT_IN: True}, yt_dlp_options=options)
    _, failed = sync(config, opts)
    config.set_property('yt_dlp_options', {})

    sync(config, opts)

    assert len(failed) == 1
    assert videos(workdir) == [VIDEO]


def test_skipped_activities_are_named_without_a_valid_cookie(workdir, moodle, caplog):
    del moodle.ws['tool_mobile_get_autologin_key']
    add_course(moodle, activity(moodle, 501, 'lti', 'Lecture recording'))
    config, opts = load_configured(workdir, moodle, download_also_with_cookie=True)

    with caplog.at_level(logging.INFO):
        sync(config, opts)

    messages = [record.getMessage() for record in caplog.records]
    assert any('Skipped lti: Lecture recording' in message for message in messages)
    assert any('No valid Moodle cookie' in message for message in messages)


def test_opt_in_without_a_valid_cookie_keeps_the_try_for_later(workdir, moodle, lecture_tool):
    autologin = moodle.ws.pop('tool_mobile_get_autologin_key')
    add_course(moodle, activity(moodle, 501, 'lti', 'Lecture recording'))
    config, opts = load_configured(workdir, moodle, **{OPT_IN: True})
    sync(config, opts)
    moodle.ws['tool_mobile_get_autologin_key'] = autologin

    sync(config, opts)

    assert videos(workdir) == [VIDEO]


# aiohttp also sends cookies whose date in the file is in the past.
@pytest.mark.parametrize('expires', ['2147483647', '1'])
def test_cookies_of_another_moodle_never_reach_its_view_pages(workdir, moodle, expires):
    with HTTPServer(host='localhost', port=0) as other_moodle:
        other_moodle.expect_request('/mod/page/view.php').respond_with_data('page', content_type='text/html')
        url = other_moodle.url_for('/mod/page/view.php?id=9')
        add_course(moodle, url_activity(moodle, 505, 'Old Moodle', url))
        config, opts = load_configured(workdir, moodle, download_linked_files=True)
        cookies = f'# Netscape HTTP Cookie File\nlocalhost.local\tFALSE\t/\tFALSE\t{expires}\tMoodleSession\tsecret\n'
        (workdir / 'Cookies.txt').write_text(cookies, encoding='utf-8')

        _, failed = sync(config, opts)
        requests_with_cookies = len(other_moodle.log)
        (workdir / 'Cookies.txt').unlink()
        StateRecorder(config, opts).batch_delete_files_from_db(
            changed_files(StateRecorder(config, opts).get_stored_files())
        )
        sync(config, opts)

        assert failed == []
        assert requests_with_cookies == 0
        assert other_moodle.log


@pytest.mark.parametrize('has_cookie', [True, False])
def test_yt_dlp_opens_a_view_page_of_another_moodle_only_without_cookies(workdir, moodle, lecture_tool, has_cookie):
    with HTTPServer(host='localhost', port=0) as other_moodle:
        other_moodle.expect_request('/mod/page/view.php').respond_with_data('page', content_type='text/html')
        lecture_tool.clear_all_handlers()
        lecture_tool.expect_request('/lti').respond_with_data(
            status=302, headers={'Location': other_moodle.url_for('/mod/page/view.php?id=9')}
        )
        add_course(moodle, activity(moodle, 501, 'lti', 'Lecture recording'))
        config, opts = load_configured(workdir, moodle, **{OPT_IN: True})
        cookies = '# Netscape HTTP Cookie File\nlocalhost.local\tFALSE\t/\tFALSE\t2147483647\tMoodleSession\tsecret\n'
        if has_cookie:
            (workdir / 'Cookies.txt').write_text(cookies, encoding='utf-8')

        sync(config, opts)

        assert lecture_tool.log
        assert bool(other_moodle.log) is not has_cookie


def test_a_skip_before_the_page_is_opened_does_not_use_up_the_only_try(workdir, moodle, lecture_tool, monkeypatch):
    add_course(moodle, activity(moodle, 501, 'lti', 'Lecture recording'))
    config, opts = load_configured(workdir, moodle, **{OPT_IN: True})
    with monkeypatch.context() as patch:
        run_while_yt_dlp_works(patch, lambda task: task.request_skip())
        _, failed = sync(config, opts)
    launches_of_the_skipped_run = launches(moodle)

    sync(config, opts)

    assert [type(task.status.error) for task in failed] == [DownloadSkippedError]
    assert launches_of_the_skipped_run == []
    assert videos(workdir) == [VIDEO]


def run_while_yt_dlp_works(monkeypatch, action):
    "Call action during the download of an activity, as another task or program would."
    run_yt_dlp = Task._run_yt_dlp

    async def run_with_action(task, *args):
        action(task)
        return await run_yt_dlp(task, *args)

    monkeypatch.setattr(Task, '_run_yt_dlp', run_with_action)


def test_failed_activity_does_not_delete_a_file_of_the_same_name(workdir, moodle, lecture_tool, monkeypatch):
    moodle.pages['/mod/lti/launch.php'] = 'This tool is not supported'
    add_course(moodle, activity(moodle, 501, 'lti', 'Skript.pdf'))
    config, opts = load_configured(workdir, moodle, **{OPT_IN: True})
    script = workdir / 'Linear Algebra' / 'Week 1' / 'Skript.pdf'
    run_while_yt_dlp_works(monkeypatch, lambda _task: script.write_bytes(b'script'))

    _, failed = sync(config, opts)

    assert len(failed) == 1
    assert script.read_bytes() == b'script'


def test_failed_activity_with_the_name_of_a_folder_is_reported_and_named(
    workdir, moodle, lecture_tool, monkeypatch, caplog
):
    moodle.pages['/mod/lti/launch.php'] = 'This tool is not supported'
    add_course(moodle, activity(moodle, 501, 'lti', '1. Vorlesung'))
    config, opts = load_configured(workdir, moodle, **{OPT_IN: True})
    folder = workdir / 'Linear Algebra' / 'Week 1' / '1. Vorlesung'
    run_while_yt_dlp_works(monkeypatch, lambda _task: folder.mkdir())

    _, failed = sync(config, opts)
    with caplog.at_level(logging.INFO):
        sync(config, opts)

    assert len(failed) == 1
    assert any('without a file: 1. Vorlesung' in record.getMessage() for record in caplog.records)


def test_moved_activity_without_a_file_does_not_take_a_folder_along(workdir, moodle, lecture_tool):
    moodle.pages['/mod/lti/launch.php'] = 'This tool is not supported'
    lecture = activity(moodle, 501, 'lti', '1. Vorlesung')
    add_course(moodle, lecture)
    config, opts = load_configured(workdir, moodle, **{OPT_IN: True})
    sync(config, opts)
    folder = workdir / 'Linear Algebra' / 'Week 1' / '1. Vorlesung'
    folder.mkdir()
    add_course(moodle, lecture, section_name='Introduction')

    sync(config, opts)

    assert folder.is_dir()


def test_video_survives_a_result_that_can_not_be_stored(workdir, moodle, lecture_tool, monkeypatch):
    add_course(moodle, activity(moodle, 501, 'lti', 'Lecture recording'))
    config, opts = load_configured(workdir, moodle, **{OPT_IN: True})

    def fail(*_):
        raise sqlite3.OperationalError('database is locked')

    monkeypatch.setattr(StateRecorder, 'finish_logged_view', fail)

    _, failed = sync(config, opts)

    assert len(failed) == 1
    assert videos(workdir) == [VIDEO]


def test_finished_video_is_kept_if_another_one_of_the_page_fails(workdir, moodle, lecture_tool):
    lecture_tool.clear_all_handlers()
    lecture_tool.expect_request('/lti').respond_with_data(
        '<html><title>Recording</title><video src="/lecture.mp4"></video><video src="/broken.mp4"></video></html>',
        content_type='text/html',
    )
    lecture_tool.expect_request('/lecture.mp4').respond_with_data(VIDEO, content_type='video/mp4')
    lecture_tool.expect_request('/broken.mp4').respond_with_data('gone', status=404)
    add_course(moodle, activity(moodle, 501, 'lti', 'Lecture recording'))
    config, opts = load_configured(workdir, moodle, **{OPT_IN: True})

    _, failed = sync(config, opts)

    assert 'not download all videos' in str(failed[0].status.error)
    (video,) = workdir.rglob('*.mp4')
    (stored,) = changed_files(StateRecorder(config, opts).changes_to_notify())
    assert stored.saved_to == str(video)


def test_old_entries_of_an_activity_that_is_stored_are_not_restored(workdir, moodle, lecture_tool):
    add_course(moodle, activity(moodle, 501, 'lti', 'Lecture recording'))
    config, opts = load_configured(workdir, moodle, **{OPT_IN: True})
    sync(config, opts)
    database = StateRecorder(config, opts)
    with sqlite3.connect(database.db_file) as connection:
        columns = [row[1] for row in connection.execute('PRAGMA table_info(files)') if row[1] != 'file_id']
        values = ', '.join({'deleted': '1', 'saved_to': "'/gone.mp4'"}.get(column, column) for column in columns)
        connection.execute(f'INSERT INTO files ({", ".join(columns)}) SELECT {values} FROM files')
    connection.close()

    changes, _ = sync(config, opts)

    (stored,) = changed_files(database.get_stored_files())
    assert changed_files(changes) == []
    assert stored.saved_to.endswith('.mp4') and stored.saved_to != '/gone.mp4'


def test_marking_as_done_does_not_lose_track_of_a_moved_file(workdir, moodle, lecture_tool):
    lecture = activity(moodle, 501, 'lti', 'Lecture recording')
    add_course(moodle, lecture)
    config, opts = load_configured(workdir, moodle, **{OPT_IN: True})
    sync(config, opts)
    add_course(moodle, lecture, section_name='Introduction')
    database = StateRecorder(config, opts)

    changes = asyncio.run(MoodleService(config, opts).fetch_state(database))
    asyncio.run(FakeDownloadService(changes, config, opts, database).run())

    (stored,) = changed_files(database.get_stored_files())
    assert stored.section_name == 'Introduction'
    assert Path(stored.saved_to).read_bytes() == VIDEO


def test_cookie_file_that_can_not_be_written_does_not_stop_the_sync(workdir, moodle, monkeypatch):
    add_course(moodle, url_activity(moodle, 505, 'Link', 'https://example.invalid/'))
    config, opts = load_configured(workdir, moodle, download_also_with_cookie=True, write_url_link=True)

    def fail(*_, **__):
        raise PermissionError('read only')

    monkeypatch.setattr(MoodleDLCookieJar, 'save', fail)

    sync(config, opts)

    assert list(workdir.rglob('Link.url'))


@pytest.mark.parametrize('answer', [{'key': 'fakekey'}, {'key': 'fakekey', 'autologinurl': None}, []])
def test_unusable_autologin_answer_does_not_stop_the_sync(workdir, moodle, answer):
    moodle.ws['tool_mobile_get_autologin_key'] = answer
    add_course(moodle, url_activity(moodle, 505, 'Link', 'https://example.invalid/'))
    config, opts = load_configured(workdir, moodle, **{OPT_IN: True}, write_url_link=True)

    sync(config, opts)

    assert list(workdir.rglob('Link.url'))


@pytest.mark.parametrize('value', ['true', 1, None, []])
def test_opt_in_with_a_wrong_type_stays_off(workdir, moodle, lecture_tool, value, caplog):
    add_course(moodle, activity(moodle, 501, 'lti', 'Lecture recording'))
    config, opts = load_configured(workdir, moodle, **{OPT_IN: value})

    sync(config, opts)

    assert launches(moodle) == []
    errors = [record for record in caplog.records if record.levelname == 'ERROR' and OPT_IN in record.getMessage()]
    assert len(errors) == 1
