"yt-dlp saves a video under a name at which a file of the student already is. Its options decide what it does then."

import pytest

from moodle_dl.downloader.foreign_files import ForeignFiles
from moodle_dl.downloader.guarded_clients import GuardedYoutubeDL
from moodle_dl.utils import PathTools
from tests.conftest import sync
from tests.core.test_moved_files import MODIFIED, set_course, url_activity
from tests.core.test_stopped_writes import lecture_fixture, stored_video, videos  # noqa: F401

NEW_VIDEO = b'new' * 100_000
OPTIONS_THAT_WRITE_OVER_A_FILE = [
    {'nopart': True},
    {'overwrites': True},
    {'nooverwrites': False},
    {'continuedl': False},
    {'nopart': True, 'continuedl': False},
]
OTHER_OPTIONS = [{}, {'force_overwrites': True}, {'overwrites': False}, {'nopart': True, 'overwrites': False}]
LONGER_THAN_THE_VIDEO = b'my notes' * 100_000
# The start of the new video, so nothing of it is lost if the video takes its place
CONTENT_IN_THE_VIDEO = [NEW_VIDEO[:3000], b'']


@pytest.fixture
def first_video(fake_moodle, lecture):
    "@return: The configuration and the name of a video that no sync has downloaded yet"
    site, config, opts = lecture
    site.expect_request('/other.mp4').respond_with_data(NEW_VIDEO, content_type='video/mp4')
    site.expect_request('/c/lecture').respond_with_data(
        '<html><title>Other</title><video src="/other.mp4"></video></html>', content_type='text/html'
    )
    set_course(fake_moodle, Week_1=[url_activity(502, 'Other', site.url_for('/c/lecture'), MODIFIED)])
    return config, opts, 'Other - Other (1) (lecture-1).mp4'


def save_own_file(workdir, name, content):
    (workdir / 'Linear Algebra' / 'Week 1' / name).write_bytes(content)


@pytest.mark.parametrize('content', [b'my notes', LONGER_THAN_THE_VIDEO, *CONTENT_IN_THE_VIDEO], ids=len)
@pytest.mark.parametrize('options', OPTIONS_THAT_WRITE_OVER_A_FILE, ids=str)
def test_a_video_is_never_written_over_a_file_of_the_student(workdir, first_video, options, content):
    config, opts, name = first_video
    config.set_property('yt_dlp_options', options)
    save_own_file(workdir, name, content)

    _, failed = sync(config, opts)

    assert failed == []
    found = {path: data for path, data in videos(workdir).items() if path.startswith('Other')}
    own_file = {} if content in CONTENT_IN_THE_VIDEO else {name.replace('.mp4', '_old.mp4'): content}
    assert found == {name: NEW_VIDEO} | own_file


@pytest.mark.parametrize('options', OTHER_OPTIONS, ids=str)
def test_a_file_that_yt_dlp_only_reads_keeps_its_name(workdir, first_video, options):
    config, opts, name = first_video
    config.set_property('yt_dlp_options', options)
    save_own_file(workdir, name, b'my notes')

    sync(config, opts)

    assert {path: data for path, data in videos(workdir).items() if path.startswith('Other')} == {name: b'my notes'}


@pytest.mark.parametrize('options', [{'overwrites': True}, {'continuedl': False}], ids=str)
def test_a_file_of_the_student_gets_its_name_back_if_no_video_arrives(
    workdir, fake_moodle, lecture, first_video, options
):
    site, _config, _opts = lecture
    config, opts, name = first_video
    config.set_property('yt_dlp_options', options)
    save_own_file(workdir, name, b'my notes')
    site.expect_request('/d/lecture').respond_with_data(
        '<html><title>Other</title><video src="/gone.mp4"></video></html>', content_type='text/html'
    )
    site.expect_request('/gone.mp4').respond_with_data(status=404)
    set_course(fake_moodle, Week_1=[url_activity(502, 'Other', site.url_for('/d/lecture'), MODIFIED)])

    _, failed = sync(config, opts)

    assert len(failed) == 1
    assert videos(workdir)[name] == b'my notes'


class FakeStoredPaths:
    def __init__(self, *own_paths):
        self.new_paths = set()
        self._own_paths = own_paths

    def is_ours(self, path):
        return path in self._own_paths or path in self.new_paths


def test_files_of_this_program_are_left_to_yt_dlp(tmp_path):
    stored, new = tmp_path / 'stored.mp4', tmp_path / 'new.mp4'
    stored.write_bytes(b'stored')
    files = ForeignFiles(FakeStoredPaths(str(stored)))

    files.make_way(str(new), will_be_replaced=True)
    new.write_bytes(b'the first part')
    for path in (stored, new):
        files.make_way(str(path), will_be_replaced=True)

    assert {path.name for path in tmp_path.iterdir()} == {'stored.mp4', 'new.mp4'}


def test_a_file_that_got_its_name_back_is_still_foreign(tmp_path):
    video = tmp_path / 'video.mp4'
    video.write_bytes(b'my notes')
    files = ForeignFiles(FakeStoredPaths())

    for _ in range(2):
        files.make_way(str(video), will_be_replaced=True)
        assert [path.name for path in tmp_path.iterdir()] == ['video_old.mp4']
        files.tidy_up()
        assert [path.name for path in tmp_path.iterdir()] == ['video.mp4']


def test_subtitles_are_never_written_over_a_file_of_the_student(tmp_path):
    subtitles = tmp_path / 'video.en.vtt'
    subtitles.write_bytes(b'my notes')
    with GuardedYoutubeDL({'quiet': True}, guard=None, foreign_files=ForeignFiles(FakeStoredPaths())) as ydl:
        # As yt-dlp asks for everything but the video
        assert ydl.existing_file([str(subtitles)]) is None

    assert (tmp_path / 'video.en_old.vtt').read_bytes() == b'my notes'


def test_a_file_that_can_not_be_renamed_stops_the_video(workdir, first_video, monkeypatch):
    config, opts, name = first_video
    config.set_property('yt_dlp_options', {'overwrites': True})
    save_own_file(workdir, name, b'my notes')

    def is_in_use(_path):
        raise PermissionError('opened by another program')

    monkeypatch.setattr(PathTools, 'get_unused_path_of_old_version', is_in_use)

    _, failed = sync(config, opts)

    assert len(failed) == 1
    assert videos(workdir)[name] == b'my notes'
