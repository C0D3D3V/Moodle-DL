"""A size or a time that is no usable number costs neither its file nor another one, and no second download."""

import pytest

from tests.conftest import changed_files, load_configured, sync
from tests.fake_forum import Forum
from tests.fake_moodle import resource_module, section

PDF = b'%PDF-1.4 x'
UNUSABLE = [None, 'many', '', -1, -(2**70), 2**63, 2**70, float('nan'), float('inf'), [1], {'x': 1}]


def add_resource(site, field, value):
    odd = resource_module(600, 'Odd', site.add_file('1/mod_resource/content/1/odd.pdf', PDF), 'odd.pdf', len(PDF), 1)
    good = resource_module(601, 'Good', site.add_file('2/mod_resource/content/1/good.pdf', PDF), 'good.pdf', 10, 1)
    odd['contents'][0][field] = value
    site.add_course(202, 'Analysis', [section(21, 'Week 1', [odd, good])])
    return {'odd.pdf', 'good.pdf'}


def add_submission(site, field, value):
    url = site.add_file('3/assignsubmission_file/submission_files/1/essay.pdf', PDF)
    essay = {'filename': 'essay.pdf', 'filepath': '/', 'filesize': len(PDF), 'timemodified': 1, 'fileurl': url}
    essay[field] = value
    site.add_course(202, 'Analysis', [section(21, 'Week 1', [{'id': 602, 'name': 'Essay', 'modname': 'assign'}])])
    assignment = {'id': 2, 'cmid': 602, 'name': 'Essay', 'intro': '', 'introattachments': [], 'timemodified': 1}
    site.ws['mod_assign_get_assignments'] = {'courses': [{'id': 202, 'assignments': [assignment]}]}
    site.ws['mod_assign_get_submissions'] = {'assignments': []}
    plugin = {'type': 'file', 'name': 'Files', 'fileareas': [{'area': 'submission_files', 'files': [essay]}]}
    site.ws['mod_assign_get_submission_status'] = {
        'lastattempt': {'gradingstatus': 'notgraded', 'submission': {'plugins': [plugin]}}
    }
    return {'essay.pdf'}


def add_post(site, field, value):
    Forum(site, 1)
    answer = site.ws['mod_forum_get_discussion_posts']

    def with_odd_attachment(form):
        posts = answer(form)
        for post in posts['posts']:
            for attachment in post.get('attachments', []):
                attachment[field] = value
        return posts

    site.ws['mod_forum_get_discussion_posts'] = with_odd_attachment
    return {'1.pdf'}


@pytest.mark.parametrize('field', ['filesize', 'timemodified'])
@pytest.mark.parametrize(
    ('add_activity', 'value'),
    [
        *[(add_resource, value) for value in UNUSABLE],
        *[(add, value) for add in (add_submission, add_post) for value in (None, 'many', 2**70, float('nan'))],
    ],
)
def test_the_file_is_downloaded_once(workdir, fake_moodle, add_activity, field, value):
    expected = add_activity(fake_moodle, field, value)
    configured = load_configured(workdir, fake_moodle, download_submissions=True, download_forums=True)

    _, failed = sync(*configured)
    downloads = list(fake_moodle.downloads)
    changes, _ = sync(*configured)

    assert failed == []
    assert expected <= {path.rpartition('/')[2] for path in downloads}
    assert len(downloads) == len(set(downloads))
    assert changed_files(changes) == []
    assert fake_moodle.downloads == downloads
    assert expected <= {path.name for path in workdir.rglob('*.pdf')}


@pytest.mark.parametrize('size', ['10', 10.5, True])
def test_a_size_that_is_no_whole_number_is_unknown(workdir, fake_moodle, size):
    add_resource(fake_moodle, 'filesize', size)

    changes, failed = sync(*load_configured(workdir, fake_moodle))

    assert failed == []
    assert {file.content_filename: file.content_filesize for file in changed_files(changes)} == {
        'odd.pdf': 0,
        'good.pdf': len(PDF),
    }


def test_a_time_as_text_is_used(workdir, fake_moodle):
    add_resource(fake_moodle, 'timemodified', '1700000000')

    changes, _ = sync(*load_configured(workdir, fake_moodle))

    assert {file.content_timemodified for file in changed_files(changes)} == {1, 1_700_000_000}
