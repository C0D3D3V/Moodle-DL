"""No request of a sync logs a view, and the opt in of the cookie mods opens a page only once."""

import logging

import pytest
from pytest_httpserver import HTTPServer

from moodle_dl.database import StateRecorder
from moodle_dl.moodle.view_logging import remove_files_that_would_log_a_view
from moodle_dl.types import Course, File, MoodleURL
from tests.conftest import changed_files, load_configured, sync
from tests.fake_moodle import section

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
    course = Course(101, 'Linear Algebra')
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

    courses = remove_files_that_would_log_a_view([course], moodle_url, [], StateRecorder(config, opts))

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
    assert len([path for path in workdir.rglob('*') if path.is_file() and path.read_bytes() == VIDEO]) == 1


@pytest.mark.parametrize('value', ['true', 1, None, []])
def test_opt_in_with_a_wrong_type_stays_off(workdir, moodle, lecture_tool, value, caplog):
    add_course(moodle, activity(moodle, 501, 'lti', 'Lecture recording'))
    config, opts = load_configured(workdir, moodle, **{OPT_IN: value})

    sync(config, opts)

    assert launches(moodle) == []
    assert any(OPT_IN in record.getMessage() for record in caplog.records if record.levelname == 'ERROR')
