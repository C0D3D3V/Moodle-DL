"""A file of an activity that a text shows, after the address in the text got another revision."""

import pytest

from tests.conftest import load_configured, sync
from tests.fake_moodle import section


def show_revision(site, area, revision, content):
    address = site.add_file(f'17/{area}/content/{revision}/a.html', content, 'text/html').partition('?')[0]
    label = {'id': 9, 'name': 'Text', 'modname': 'label', 'description': f'<a href="{address}">Read this</a>'}
    site.ws['core_enrol_get_users_courses'] = []
    site.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [label])])


def sync_two_revisions(site, workdir, area) -> list[bytes]:
    "@return: The contents of all saved copies"
    configured = load_configured(workdir, site, download_descriptions=True, download_linked_files=True)
    show_revision(site, area, 1, b'first')
    sync(*configured)
    show_revision(site, area, 2, b'second')
    sync(*configured)
    site.downloads.clear()

    _, failed = sync(*configured)

    assert failed == []
    assert site.downloads == []
    return sorted(path.read_bytes() for path in workdir.rglob('a*.html'))


def test_new_revision_of_a_package_is_another_file(fake_moodle, workdir):
    assert sync_two_revisions(fake_moodle, workdir, 'mod_imscp') == [b'first', b'second']


@pytest.mark.parametrize('area', ['mod_page', 'mod_resource', 'mod_folder'])
def test_revision_that_moodle_ignores_is_no_change(fake_moodle, workdir, area):
    # Such a file is always requested with the revision 0.
    fake_moodle.add_file(f'17/{area}/content/0/a.html', b'current', 'text/html')

    assert sync_two_revisions(fake_moodle, workdir, area) == [b'current']
