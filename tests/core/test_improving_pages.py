"""Cleaning of saved quizzes and lessons: what loads scripts goes, and nothing of the user is touched."""

import errno
import hashlib
import os
import re
import sqlite3
import stat
import sys
import threading
from contextlib import closing
from dataclasses import replace
from pathlib import Path, PurePath
from urllib.parse import unquote

import pytest

from moodle_dl.core import improving_pages
from moodle_dl.core.improving_pages import (
    QUIZZES_AND_LESSONS,
    ImprovementResult,
    PathsNotSettledError,
    find_old_pages,
    improve_old_pages,
)
from moodle_dl.core.session import Session
from moodle_dl.downloader import saved_file
from moodle_dl.moodle.offline_page import build_page
from moodle_dl.moodle.old_pages import PageKind, clean_page, read_kind_of_page
from tests.conftest import changed_files, load_configured, run_cli, sync
from tests.fake_moodle import section
from tests.fake_quiz import REVIEW, add_quiz, attempt
from tests.old_pages import BEGINNING_UNTIL_2_3_6, BEGINNING_UNTIL_2_3_13, END, make_old_page, read_old_text
from tests.saved_pages import find_loaded_addresses

CONTENT = b'<p onclick="x()">\xff \r\n<b>3 < 4</b> <img src="https://other.invalid/a.png"><input checked></p>\n'
WRITTEN_AT = 1_500_000_000


@pytest.mark.parametrize(
    ('name', 'expected'),
    [
        (BEGINNING_UNTIL_2_3_6, 'bf98fdf7d07bbe1731ea079d471ae6b13ce592a7e6e163b62fa1bbb9019a2e79'),
        (BEGINNING_UNTIL_2_3_13, 'eba69ca94822e80de797d20f151caf331591ff65e5ab1d429d7c0c1863fc8187'),
        (END, '73d38200a468b92180ce416b306c1929cc3c95a2fb62e790d53ea0fb51142198'),
    ],
)
def test_texts_of_the_old_versions_are_still_those_of_the_releases(name, expected):
    "They were the constants moodle_html_header and moodle_html_footer."
    assert hashlib.sha256(read_old_text(name)).hexdigest() == expected


@pytest.fixture(params=[BEGINNING_UNTIL_2_3_6, BEGINNING_UNTIL_2_3_13])
def beginning(request):
    return request.param


@pytest.mark.parametrize('line_end', [b'\n', b'\r\n'])
@pytest.mark.parametrize('content', [CONTENT, b'', b'\n'])
def test_only_the_beginning_and_the_end_of_an_old_page_change(tmp_path, beginning, line_end, content):
    page = tmp_path / 'page.html'
    page.write_bytes(make_old_page(content, beginning, line_end))

    assert read_kind_of_page(page) is PageKind.OLD
    page.write_bytes(clean_page(page.read_bytes(), PurePath('Quiz <1>.html')))

    new_beginning, new_end = (
        part.encode().replace(b'\n', line_end) for part in build_page('Quiz <1>', 'CONTENT').split('CONTENT')
    )
    assert page.read_bytes() == new_beginning + content + new_end
    assert read_kind_of_page(page) is PageKind.OTHER


def test_cleaned_page_loads_only_the_pictures_of_its_content(beginning):
    cleaned = clean_page(
        make_old_page(b'<p>Text <img src="https://other.invalid/a.png"></p>', beginning), PurePath('Quiz.html')
    )

    assert find_loaded_addresses(cleaned.decode()) == (['https://other.invalid/a.png'], [])
    assert b'ruhr-uni-bochum' not in cleaned


def test_frames_that_the_policy_stops_get_a_link_below_the_content():
    content = (
        b'<iframe src="https://video.invalid/1?a=1&amp;b=2" title="A &lt;b&gt;"></iframe>'
        b'<IFRAME SRC=//video.invalid/2></IFRAME><iframe src="https://video.invalid/2"></iframe>'
        b'<iframe src="javascript:alert(1)"></iframe><iframe src="file://evil.invalid/a"></iframe><iframe srcdoc="x">'
        b'<![if x]></iframe><iframe src="https://video.invalid/3'
    )

    cleaned = clean_page(make_old_page(content), PurePath('Lesson.html'))

    assert cleaned.partition(content)[2].decode() == (
        '\n<p><a href="https://video.invalid/1?a=1&amp;b=2">A &lt;b&gt;</a></p>'
        '\n<p><a href="https://video.invalid/2">video.invalid/2</a></p>\n</body>\n</html>\n'
    )


def links_below(content: str, path_in_archive: str = 'Course/Week 1/Lesson.html') -> list[str]:
    "@return: The links that the cleaning adds for what the policy of the page stops"
    cleaned = clean_page(make_old_page(content.encode()), PurePath(path_in_archive))
    return re.findall('<p>(<a .*?</a>)</p>', cleaned.partition(content.encode())[2].decode())


@pytest.mark.parametrize(
    ('embedded', 'link'),
    [
        ('<object data="https://v.invalid/1"></object>', '<a href="https://v.invalid/1">v.invalid/1</a>'),
        ('<embed src="//v.invalid/2" title="Film">', '<a href="https://v.invalid/2">Film</a>'),
        (
            '<iframe src="https://v.invalid/3" src="https://v.invalid/4">',
            '<a href="https://v.invalid/3">v.invalid/3</a>',
        ),
        ('<iframe src="../Files/a%20b.pdf#page=2">', '<a href="../Files/a%20b.pdf#page=2">a b.pdf</a>'),
        ('<object data="Script.pdf" title="1 &lt; 2">', '<a href="Script.pdf">1 &lt; 2</a>'),
        ('<embed src="../../Other course/a.pdf">', '<a href="../../Other course/a.pdf">a.pdf</a>'),
        ('<object data="a.pdf" title="A"><embed src="a.pdf"></object>', '<a href="a.pdf">A</a>'),
        ('<iframe src="https://v.invalid/5" title=" &nbsp;">', '<a href="https://v.invalid/5">v.invalid/5</a>'),
        ('<embed src="../a.pdf" title="&#x200b;&shy;">', '<a href="../a.pdf">a.pdf</a>'),
    ],
)
def test_everything_embedded_that_the_policy_stops_gets_one_link(embedded, link):
    assert links_below(embedded) == [link]


@pytest.mark.parametrize('tag', ['<iframe src="{}">', '<embed src="{}">', '<object data="{}">'])
@pytest.mark.parametrize(
    'address',
    [
        '',
        '#here',
        '?a=1',
        '.',
        '..',
        'folder/',
        '../../../a.pdf',
        'x/../../../../a.pdf',
        '%2e%2E/.%2e/%2e./a.pdf',
        'a%2Fb/../../../../a.pdf',
        '..%2F..%2F..%2Fa.pdf',
        '..%5C..%5C..%5Ca.pdf',
        '..\\..\\..\\a.pdf',
        '.&#9;./../../a.pdf',
        '/etc/passwd',
        '/\\server/a.pdf',
        '\\\\server\\a.pdf',
        '///server/a.pdf',
        'file:///etc/passwd',
        'file:a.pdf',
        'FILE://server/a.pdf',
        'C:/a.pdf',
        'C|/a.pdf',
        'x/../C|/a.pdf',
        'javascript:alert(1)',
        ' java&#10;script:alert(1)',
        '\x01javascript:alert(1)',
        'a\x01.pdf',
        'a%00.pdf',
        'https://v.invalid/\x01',
        'data:text/html,<script>alert(1)</script>',
        'vbscript:x',
        'blob:https://v.invalid/1',
    ],
)
def test_no_link_leads_to_a_script_or_out_of_the_archive(tag, address):
    assert links_below(tag.format(address)) == []


def test_no_link_goes_up_from_a_page_outside_of_the_archive():
    assert links_below('<embed src="../a.pdf"><embed src="b.pdf">', 'Lesson.html') == ['<a href="b.pdf">b.pdf</a>']


def test_no_link_to_a_file_follows_another_base():
    content = '<embed src="passwd"><embed src="https://v.invalid/1"><base href="file:///etc/">'

    assert links_below(content) == ['<a href="https://v.invalid/1">v.invalid/1</a>']


@pytest.mark.parametrize(
    'address', ['https://[LINK]/', 'https://[bad/x', 'http://[::1', '//[x', 'https://a\u2100.invalid/']
)
def test_broken_address_does_not_keep_a_page_from_being_cleaned(address):
    content = f'<iframe src="{address}"></iframe><iframe src="https://v.invalid/1"></iframe>'

    # Python 3.11.3 does not notice each of them and makes a link of it.
    assert links_below(content)[-1] == '<a href="https://v.invalid/1">v.invalid/1</a>'


@pytest.mark.parametrize(
    'change',
    [
        lambda page: page.replace(b'lang="de"', b'lang="en"', 1),
        lambda page: b'<!-- mine -->' + page,
        lambda page: page + b'<p>mine</p>',
        lambda page: page[:-1],
        lambda page: page[:-5000],
        lambda page: page[20:],
        lambda page: page.replace(b'\n', b'\r\n', 1),
    ],
)
def test_page_that_somebody_has_changed_there_is_recognised_as_such(tmp_path, change):
    page = tmp_path / 'page.html'
    page.write_bytes(change(make_old_page(CONTENT)))

    assert read_kind_of_page(page) is PageKind.OLD_AND_CHANGED
    with pytest.raises(ValueError, match='old page'):
        clean_page(page.read_bytes(), PurePath('Quiz.html'))


@pytest.mark.parametrize(
    'text', [b'', b'x', build_page('Quiz', '<a href="https://moodle.ruhr-uni-bochum.de/">x</a>').encode()]
)
def test_other_pages_are_no_old_ones(tmp_path, text):
    page = tmp_path / 'page.html'
    page.write_bytes(text)

    assert read_kind_of_page(page) is PageKind.OTHER


@pytest.fixture
def site(fake_moodle):
    "Three finished attempts, a picture in each"
    picture = fake_moodle.add_file('30/question/questiontext/1/1/1/a.png', b'picture', 'image/png')
    address = picture.partition('?')[0].replace('/webservice/pluginfile.php/', '/pluginfile.php/')
    fake_moodle.add_course(101, 'Algebra', [section(11, 'Week 1', [{'id': 602, 'name': 'Quiz', 'modname': 'quiz'}])])
    add_quiz(fake_moodle, *(attempt(number, 'finished') for number in (1, 2, 3)))
    question = {'slot': 1, 'number': 1, 'questionnumber': '1', 'html': f'<p>Look <img src="{address}"></p>'}
    fake_moodle.ws[REVIEW] = {'questions': [question]}
    fake_moodle.address_of_picture = address
    return fake_moodle


@pytest.fixture
def configured(workdir, site):
    return load_configured(workdir, site, download_quizzes=True, download_forums=True)


@pytest.fixture
def pages(workdir, site, configured):
    "As an older version left them. The pages still name the picture at the Moodle."
    sync(*configured)
    paths = sorted(workdir.rglob('Quiz (attempt*.html'))
    assert len(paths) == 3
    for path in paths:
        path.write_bytes(make_old_page(f'<p>Look <img src="{site.address_of_picture}"></p>\n'.encode()))
        os.utime(path, (WRITTEN_AT, WRITTEN_AT))
    site.downloads.clear()
    return paths


def improve(configured, **options) -> ImprovementResult:
    config, opts = configured
    return improve_old_pages(Session(opts, config), QUIZZES_AND_LESSONS, **options)


def find(configured):
    config, opts = configured
    return find_old_pages(Session(opts, config), QUIZZES_AND_LESSONS)


def dump_database(workdir):
    with closing(sqlite3.connect(workdir / 'moodle_state.db')) as database:
        return list(database.iterdump())


def files_in(workdir):
    return {path: path.read_bytes() for path in workdir.rglob('*') if path.is_file() and path.suffix != '.db'}


@pytest.mark.parametrize('is_full_sync', [False, True])
def test_no_sync_notices_the_cleaning_and_a_second_one_does_nothing(workdir, site, configured, pages, is_full_sync):
    before = files_in(workdir)
    database = dump_database(workdir)
    assert sorted(find(configured).old) == [str(path) for path in pages]

    assert improve(configured) == ImprovementResult(improved=3)

    after = files_in(workdir)
    assert dump_database(workdir) == database
    assert {path for path in after if after[path] != before.get(path)} == set(pages)
    assert after.keys() == before.keys()
    assert improve(configured) == ImprovementResult()
    assert files_in(workdir) == after

    config, opts = configured
    for _ in range(2):
        changes, failed = sync(config, replace(opts, full_sync=is_full_sync))
        assert (changed_files(changes), failed, site.downloads) == ([], [], [])
    for page in pages:
        # The picture was there already, and its address is changed like in every saved page.
        [address] = find_loaded_addresses(page.read_text(encoding='utf-8'))[1]
        assert (page.parent / unquote(address)).read_bytes() == b'picture'


def test_cleaned_page_finds_a_picture_that_arrives_later(workdir, site, configured, pages):
    picture = site.address_of_picture.replace('/a.png', '/late.png')
    pages[0].write_bytes(make_old_page(f'<img src="{picture}">'.encode()))
    improve(configured)
    site.add_file('30/question/questiontext/1/1/1/late.png', b'late', 'image/png')
    site.ws[REVIEW]['questions'][0]['html'] += f'<img src="{picture}">'

    sync(*configured)

    [address] = find_loaded_addresses(pages[0].read_text(encoding='utf-8'))[1]
    assert (pages[0].parent / unquote(address)).read_bytes() == b'late'


def test_link_to_an_embedded_file_leads_to_its_copy_in_the_archive(workdir, site, configured, pages):
    pages[0].write_bytes(make_old_page(f'<object data="{site.address_of_picture}"></object>'.encode()))
    sync(*configured)

    improve(configured)

    [address] = re.findall('<p><a href="(.*?)">a.png</a></p>', pages[0].read_text(encoding='utf-8'))
    target = (pages[0].parent / unquote(address)).resolve()
    assert target.is_relative_to(workdir.resolve())
    assert target.read_bytes() == b'picture'


def test_time_and_rights_of_a_page_stay(configured, pages):
    pages[0].chmod(0o640)
    rights = [stat.S_IMODE(page.stat().st_mode) for page in pages]

    improve(configured)

    assert [page.stat().st_mtime for page in pages] == [WRITTEN_AT] * 3
    assert [stat.S_IMODE(page.stat().st_mode) for page in pages] == rights


def test_old_versions_and_pages_deleted_on_moodle_are_cleaned_too(workdir, site, configured, pages):
    add_quiz(site, attempt(1, 'finished', timemodified=1_790_009_999), attempt(2, 'finished'))
    sync(*configured)
    pages[0].write_bytes(make_old_page(CONTENT))

    assert improve(configured).improved == 4
    assert not any(b'ruhr-uni-bochum' in path.read_bytes() for path in workdir.rglob('*.html'))


def test_pages_of_other_activities_are_left_alone(workdir, configured, pages):
    with closing(sqlite3.connect(workdir / 'moodle_state.db')) as database, database:
        database.execute("UPDATE files SET module_modname = 'page' WHERE content_type = 'html'")

    assert improve(configured) == ImprovementResult()


def test_one_page_that_can_not_be_cleaned_does_not_stop_the_others(workdir, configured, pages, caplog):
    edited = pages[0].read_bytes().replace(b'lang="de"', b'lang="en"', 1)
    pages[0].write_bytes(edited)
    pages[1].unlink()

    with caplog.at_level('INFO'):
        result = improve(configured)

    assert result == ImprovementResult(improved=1, changed=1, missing=1)
    assert pages[0].read_bytes() == edited
    assert not pages[1].exists()
    assert repr(str(pages[0])) in caplog.text


def test_write_protected_page_is_counted_and_stays(configured, pages):
    before = pages[1].read_bytes()
    pages[1].chmod(stat.S_IREAD)
    try:
        if os.access(pages[1], os.W_OK):
            pytest.skip('This user may write everywhere')
        result = improve(configured)
    finally:
        pages[1].chmod(stat.S_IREAD | stat.S_IWRITE)

    assert result == ImprovementResult(improved=2, failed=1)
    assert pages[1].read_bytes() == before


@pytest.mark.parametrize('number', [errno.EACCES, errno.ENOSPC, errno.EIO])
def test_locked_page_and_full_disk_are_counted(workdir, configured, pages, monkeypatch, number):
    replace_file = os.replace

    def refuse_first_page(source, target):
        if Path(target).name == pages[0].name:
            raise OSError(number, 'refused')
        replace_file(source, target)

    monkeypatch.setattr(saved_file.os, 'replace', refuse_first_page)
    before = pages[0].read_bytes()

    assert improve(configured) == ImprovementResult(improved=2, failed=1)
    assert pages[0].read_bytes() == before
    assert list(workdir.rglob('*.tmp')) == []


@pytest.mark.parametrize('step', ['flush_to_disk', 'replace'])
def test_killed_run_leaves_every_page_whole_and_the_next_one_cleans_the_rest(
    workdir, configured, pages, monkeypatch, step
):
    class KilledError(BaseException):
        pass

    def die(*_args):
        raise KilledError

    with monkeypatch.context() as patch:
        # A program that is killed removes nothing any more.
        patch.setattr(saved_file.os, 'unlink', lambda _path: None)
        patch.setattr(*((saved_file.PT, step) if step == 'flush_to_disk' else (saved_file.os, step)), die)
        with pytest.raises(KilledError):
            improve(configured)

    assert [read_kind_of_page(page) for page in pages] == [PageKind.OLD] * 3
    assert improve(configured) == ImprovementResult(improved=3)
    assert list(workdir.rglob('*.tmp')) == []


def test_stop_finishes_the_page_in_work_and_counts_the_others(configured, pages):
    stop = threading.Event()
    progress = []

    def stop_after_the_second(done, total):
        progress.append((done, total))
        if done == 1:
            stop.set()

    result = improve(configured, stop=stop, on_progress=stop_after_the_second)

    assert (result, progress) == (ImprovementResult(improved=2, left_over=1), [(0, 3), (1, 3)])
    assert improve(configured) == ImprovementResult(improved=1)


@pytest.mark.parametrize('pages_before_the_stop', [0, 1])
def test_stop_during_the_search_changes_nothing_and_names_no_number(configured, pages, pages_before_the_stop):
    stop = threading.Event()
    searched = []

    def read_kind(path):
        searched.append(path)
        if len(searched) == pages_before_the_stop:
            stop.set()
        return read_kind_of_page(path)

    if pages_before_the_stop == 0:
        stop.set()
    config, opts = configured
    result = improve_old_pages(Session(opts, config), replace(QUIZZES_AND_LESSONS, read_kind=read_kind), stop)

    assert result == ImprovementResult(left_over=None)
    assert [read_kind_of_page(page) for page in pages] == [PageKind.OLD] * 3


def test_page_behind_a_link_is_cleaned_in_its_place(tmp_path, configured, pages):
    if sys.platform == 'win32':
        pytest.skip('Links need a right that not every user has')
    elsewhere = tmp_path / 'elsewhere.html'
    pages[0].rename(elsewhere)
    pages[0].symlink_to(elsewhere)

    assert improve(configured).improved == 3
    assert pages[0].is_symlink()
    assert read_kind_of_page(elsewhere) is PageKind.OTHER


def test_nothing_is_read_in_a_folder_whose_paths_are_not_settled(configured, pages, monkeypatch):
    monkeypatch.setattr(improving_pages, 'are_paths_settled', lambda _session: False)

    with pytest.raises(PathsNotSettledError):
        improve(configured)
    assert read_kind_of_page(pages[0]) is PageKind.OLD


def test_command_line_cleans_without_moodle_and_without_a_login(workdir, site, configured, pages):
    config, _ = configured
    config.remove_property('token')
    site.calls.clear()

    result = run_cli('--path', str(workdir), '--clean-quizzes-and-lessons')

    assert result.returncode == 0, result.stderr
    assert '3 saved pages are clean now' in result.stdout + result.stderr
    assert site.calls == []
    assert {read_kind_of_page(page) for page in pages} == {PageKind.OTHER}


def test_command_line_counts_one_page_as_one(workdir, configured, pages):
    pages[0].write_bytes(pages[0].read_bytes() + b'<p>mine</p>')
    pages[1].unlink()

    result = run_cli('--path', str(workdir), '--clean-quizzes-and-lessons')

    output = ' '.join((result.stdout + result.stderr).split())
    assert '1 saved page is clean now.' in output
    assert '1 page stays as it is, because its beginning or end was changed.' in output
    assert '1 page is not on the disk any more.' in output


def test_command_line_cleans_after_the_full_sync(workdir, site, configured, pages):
    "What the sync replaces is an old page too."
    add_quiz(site, attempt(1, 'finished', timemodified=1_790_009_999), attempt(2, 'finished'), attempt(3, 'finished'))

    result = run_cli('--path', str(workdir), '--full-sync', '--clean-quizzes-and-lessons')

    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert re.search(r'3 saved pages are clean now', output), output
    assert len(list(workdir.rglob('*_old.html'))) == 1


@pytest.mark.parametrize(('flags', 'old_pages_for_the_command'), [((), []), (('--full-sync',), [3])])
def test_only_the_sync_starts_the_command_of_the_user(
    workdir, site, configured, pages, flags, old_pages_for_the_command
):
    copies = workdir.parent / 'copies'
    script = workdir.parent / 'backup.py'
    script.write_text(
        'import pathlib, shutil, sys, tempfile\n'
        f'copies = pathlib.Path({str(copies)!r})\n'
        'copies.mkdir(exist_ok=True)\n'
        'folder = tempfile.mkdtemp(dir=copies)\n'
        f'for number, page in enumerate(pathlib.Path({str(workdir)!r}).rglob("Quiz (attempt*.html")):\n'
        '    shutil.copy(page, pathlib.Path(folder, str(number)))\n',
        encoding='utf-8',
    )
    config, _ = configured
    config.set_property('post_sync_command', f'"{sys.executable}" "{script}"')
    add_quiz(site, attempt(1, 'finished', timemodified=1_790_009_999), attempt(2, 'finished'), attempt(3, 'finished'))

    result = run_cli('--path', str(workdir), *flags, '--clean-quizzes-and-lessons')

    assert result.returncode == 0, result.stdout + result.stderr
    assert {read_kind_of_page(page) for page in pages} == {PageKind.OTHER}
    runs = copies.iterdir() if copies.exists() else []
    kinds = [[read_kind_of_page(page) for page in run.iterdir()] for run in runs]
    assert [kinds_of_run.count(PageKind.OLD) for kinds_of_run in kinds] == old_pages_for_the_command


def test_full_sync_alone_cleans_nothing(workdir, configured, pages):
    config, opts = configured

    sync(config, replace(opts, full_sync=True))

    assert {read_kind_of_page(page) for page in pages} == {PageKind.OLD}


@pytest.mark.parametrize('other', ['--gui', '--config', '--logout'])
def test_command_line_refuses_the_cleaning_together_with_something_else(workdir, configured, pages, other):
    result = run_cli('--path', str(workdir), '--clean-quizzes-and-lessons', other)

    assert result.returncode == 2
    assert '--clean-quizzes-and-lessons' in result.stderr
    assert read_kind_of_page(pages[0]) is PageKind.OLD
