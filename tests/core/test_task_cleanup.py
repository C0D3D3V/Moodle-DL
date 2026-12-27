"""A failed task deletes only files it created itself."""

import sqlite3

from moodle_dl.database import StateRecorder
from moodle_dl.downloader.task import Task
from moodle_dl.utils import PathTools
from tests.conftest import changed_files, load_configured, sync
from tests.fake_moodle import resource_module, section

PDF = b'%PDF-1.4 notes\n'


def add_module(site, module, section_name='Week 1'):
    site.ws['core_enrol_get_users_courses'] = []
    site.add_course(101, 'Linear Algebra', [section(11, section_name, [module])])


def test_failed_link_does_not_delete_a_file_that_took_its_name(workdir, fake_moodle, monkeypatch):
    link = resource_module(501, 'Skript.pdf', 'https://example.invalid/x', 'Skript.pdf', 0, 1)
    link['modname'] = 'index_mod-test'
    add_module(fake_moodle, link)
    config, opts = load_configured(workdir, fake_moodle)
    script = workdir / 'Linear Algebra' / 'Week 1' / 'Skript.pdf'

    async def fail_after_another_task_used_the_name(*_):
        script.write_bytes(PDF)
        raise ConnectionError('gone')

    monkeypatch.setattr(Task, 'get_head_infos', fail_after_another_task_used_the_name)

    _, failed = sync(config, opts)

    assert len(failed) == 1
    assert script.read_bytes() == PDF


def test_failed_download_leaves_no_incomplete_file(workdir, fake_moodle):
    url = f'{fake_moodle.base_url}webservice/pluginfile.php/1/gone.pdf'
    add_module(fake_moodle, resource_module(501, 'Notes', url, 'gone.pdf', 9, 1))
    config, opts = load_configured(workdir, fake_moodle)

    _, failed = sync(config, opts)

    assert len(failed) == 1
    assert [path for path in (workdir / 'Linear Algebra').rglob('*') if path.is_file()] == []
    assert changed_files(StateRecorder(config, opts).get_stored_files()) == []


def test_moved_file_is_back_at_its_old_path_after_an_error(workdir, fake_moodle, monkeypatch):
    url = fake_moodle.add_file('42/mod_resource/content/1/notes.pdf', PDF)
    module = resource_module(501, 'Notes', url, 'notes.pdf', len(PDF), 1)
    add_module(fake_moodle, module)
    config, opts = load_configured(workdir, fake_moodle)
    sync(config, opts)
    add_module(fake_moodle, module, section_name='Introduction')

    def fail(*_):
        raise sqlite3.OperationalError('database is locked')

    monkeypatch.setattr(StateRecorder, 'move_file', fail)

    _, failed = sync(config, opts)

    assert len(failed) == 1
    (notes,) = workdir.rglob('notes*.pdf')
    assert notes.parent.name == 'Week 1'
    assert notes.read_bytes() == PDF


def test_unfinished_file_that_can_not_be_removed_is_still_reported(workdir, fake_moodle, monkeypatch):
    url = f'{fake_moodle.base_url}webservice/pluginfile.php/1/gone.pdf'
    add_module(fake_moodle, resource_module(501, 'Notes', url, 'gone.pdf', 9, 1))
    config, opts = load_configured(workdir, fake_moodle)

    def fail(_path):
        raise PermissionError('the file is in use')

    monkeypatch.setattr(PathTools, 'remove_file', fail)

    _, failed = sync(config, opts)

    assert [task.file.module_name for task in failed] == ['Notes']
