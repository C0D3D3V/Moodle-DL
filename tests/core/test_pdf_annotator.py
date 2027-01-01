"""The plugin pdfannotator gives its PDF to the student only if the teacher allows to save it."""

import logging

import pytest

from tests.conftest import changed_files, sync
from tests.fake_moodle import section


def set_module(site, **fields):
    module = {'id': 601, 'name': 'Script', 'modname': 'pdfannotator', **fields}
    site.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [module])])


def test_pdf_of_the_plugin_pdfannotator_arrives_once(configured, fake_moodle, workdir):
    # As pdfannotator_export_contents() in lib.php of the plugin answers, release 1.5.9
    file = {
        'type': 'file',
        'filename': 'script.pdf',
        'filepath': '/',
        'filesize': 4,
        'fileurl': fake_moodle.add_file('60/mod_pdfannotator/content/1/script.pdf', b'%PDF').partition('?')[0],
        'timemodified': 1_700_000_000,
        'sortorder': 1,
        'mimetype': 'application/pdf',
        'isexternalfile': False,
    }
    set_module(fake_moodle, contents=[file])

    _, failed = sync(*configured)
    second_changes, _ = sync(*configured)

    assert failed == []
    assert (workdir / 'Linear Algebra' / 'Week 1' / 'script.pdf').read_bytes() == b'%PDF'
    assert changed_files(second_changes) == []
    assert len(fake_moodle.downloads) == 1


@pytest.mark.parametrize(('fields', 'is_named'), [({'contents': []}, True), ({}, False)], ids=['forbidden', 'hidden'])
def test_pdf_that_the_teacher_does_not_give_away_is_named(configured, fake_moodle, caplog, fields, is_named):
    caplog.set_level(logging.INFO)
    set_module(fake_moodle, **fields)

    sync(*configured)

    assert ("The PDF of 'Script' is not downloaded" in caplog.text) == is_named
    assert fake_moodle.calls_of('core_files_get_files') == []
