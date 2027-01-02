"""Real mails of the program about invented news, as web pages for a browser."""

import logging
import re
import shutil
from collections.abc import Container, Iterator
from pathlib import Path
from types import SimpleNamespace

from gui_pictures import demo_site
from moodle_dl.config import ConfigHelper
from moodle_dl.failures import CommandFailureKind, PostSyncCommandError
from moodle_dl.file_naming import FileNaming
from moodle_dl.moodle.error_answers import MoodleErrorAnswer
from moodle_dl.notifications import get_service_class
from moodle_dl.notifications.mail import mail_formatter
from moodle_dl.types import Course, File, TaskStatus
from tests.conftest import make_opts


def write_mails(out: Path, home: Path, language: str, states: Container[str]) -> None:
    "As <state>/mail-<theme>.html, as they look in a light and in a dark mail program."
    logging.getLogger().setLevel(logging.ERROR)
    for state, html_text in _mails_in(language, home):
        if state not in states:
            continue
        folder = out / state
        folder.mkdir(parents=True)
        shutil.copyfile(Path(mail_formatter.__file__).parent / 'ribbon.png', folder / 'ribbon.png')
        html_text = html_text.replace(f'cid:{mail_formatter.PICTURE_ID}', 'ribbon.png')
        for scheme, query in (('light', 'not all'), ('dark', 'all')):
            shown = re.sub(r'@media\s*\(prefers-color-scheme:\s*dark\)', f'@media {query}', html_text)
            (folder / f'mail-{scheme}.html').write_text(shown, encoding='utf-8')


def _mails_in(language: str, home: Path) -> Iterator[tuple[str, str]]:
    "@return: The state and the HTML of each mail."
    folder = home / 'mails'
    folder.mkdir()
    config = ConfigHelper(make_opts(folder))
    for key, value in {'language': language, 'moodle_domain': 'moodle.nordhaven.example', 'moodle_path': '/'}.items():
        config.set_property(key, value)
    settings = {'sender': 'a@example.org', 'server_host': 'localhost', 'server_port': 1, 'target': 'b@example.org'}
    service = get_service_class('mail')(config, {**settings, 'send_error_msg': True})
    delivered: list = []
    service.deliver = delivered.append

    def text(name: str) -> str:
        return name if language == 'en' else demo_site.GERMAN[name]

    def course_of(*files: File, course_id: int) -> Course:
        return Course(course_id, text(demo_site.COURSES[course_id]), list(files), naming=FileNaming(restricted=False))

    def file_of(material: demo_site.Material, **changes) -> File:
        shown = material.in_language(language)
        file = File(
            module_id=shown.number,
            section_name=shown.section,
            section_id=1,
            module_name=shown.filename.rpartition('.')[0],
            content_filepath='/',
            content_filename=shown.filename,
            content_fileurl='',
            content_filesize=shown.size_bytes,
            content_timemodified=shown.changed_at,
            module_modname='resource',
            content_type='file',
            content_isexternalfile=False,
        )
        for name, value in changes.items():
            setattr(file, name, value)
        return file

    post = folder / 'post.md'
    post.write_text(demo_site.POST[language], encoding='utf-8')
    news = file_of(demo_site.POST_FILE)
    news.content_type, news.module_modname, news.saved_to = 'description', 'forum', str(post)
    failed = [
        SimpleNamespace(file=file_of(material), course=course_of(course_id=material.course_id), status=TaskStatus())
        for material in (demo_site.ASSIGNMENT, demo_site.RECORDING)
    ]
    failed[0].status.error = MoodleErrorAnswer('You do not have the permission to see this file', 'nopermissions')
    failed[1].status.error = ConnectionResetError('Connection reset by peer')

    changes = [
        course_of(
            file_of(demo_site.LECTURE_12),
            file_of(demo_site.EXERCISES),
            file_of(demo_site.SOLUTIONS, modified=1),
            course_id=2184,
        ),
        course_of(file_of(demo_site.EXAMPLES), course_id=2201),
    ]
    for state, send, subject in (
        ('mail-news', service.notify_about_changes_in_moodle, changes),
        ('mail-post', service.notify_about_changes_in_moodle, [course_of(news, course_id=2184)]),
        ('mail-failed', service.notify_about_failed_downloads, failed),
        ('mail-error', service.notify_about_error, ConnectionError('moodle.nordhaven.example does not answer')),
        (
            'mail-command',
            service.notify_about_error,
            PostSyncCommandError(CommandFailureKind.EXIT_STATUS, 'save-history.sh', 128),
        ),
    ):
        send(subject)
        if len(delivered) != 1:
            raise RuntimeError(f'The mail "{state}" was not written once, but {len(delivered)} times')
        ((_title, _plain_text, html_text),) = delivered.pop()
        yield state, html_text
