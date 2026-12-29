"""An invented Moodle site for the pictures of the documentation. No course, file or person of it is real."""

import contextlib
import threading
from collections.abc import Iterator
from dataclasses import dataclass, replace

from werkzeug import Request, Response
from werkzeug.serving import WSGIRequestHandler, make_server

from tests.fake_moodle import FakeMoodle, file_error, moodle_error, resource_module, section

COURSES = {
    2184: 'Linear Algebra 1',
    2201: 'Introduction to Programming',
    2236: 'Macroeconomics',
    2250: 'Academic Writing',
    2267: 'History of Science',
    2291: 'Statistics for Beginners',
    2305: 'Laboratory Safety 2026',
}
# In the order of the course page. A course without an entry has only the sections of its files.
SECTIONS = {2184: ['General', 'Vector spaces', 'Eigenvalues', 'Exam preparation', 'Archive']}

GERMAN = {
    'Linear Algebra 1': 'Lineare Algebra 1',
    'Introduction to Programming': 'Einführung in die Programmierung',
    'Macroeconomics': 'Makroökonomie',
    'Academic Writing': 'Wissenschaftliches Schreiben',
    'History of Science': 'Wissenschaftsgeschichte',
    'Statistics for Beginners': 'Statistik für den Einstieg',
    'Laboratory Safety 2026': 'Laborsicherheit 2026',
    'General': 'Allgemeines',
    'Vector spaces': 'Vektorräume',
    'Eigenvalues': 'Eigenwerte',
    'Exam preparation': 'Klausurvorbereitung',
    'Archive': 'Archiv',
    'Week 8': 'Woche 8',
    'Week 9': 'Woche 9',
    'Lectures': 'Vorlesungen',
    'Handouts': 'Handzettel',
    'Exam': 'Klausur',
    'Assignments': 'Aufgaben',
    'Dates': 'Termine',
    'Lecture 11 Change of basis.pdf': 'Vorlesung 11 Basiswechsel.pdf',
    'Solutions sheet 06.pdf': 'Lösungen Blatt 06.pdf',
    'Slides week 8.pdf': 'Folien Woche 8.pdf',
    'Supply and demand.pptx': 'Angebot und Nachfrage.pptx',
    'How to cite.pdf': 'Richtig zitieren.pdf',
    'Seminar plan winter term.pdf': 'Seminarplan Wintersemester.pdf',
    'Lecture 12 Eigenvalues.pdf': 'Vorlesung 12 Eigenwerte.pdf',
    'Exercise sheet 07.pdf': 'Übungsblatt 07.pdf',
    'recursion_examples.zip': 'rekursion_beispiele.zip',
    'Lecture 12 Recording.mp4': 'Vorlesung 12 Aufzeichnung.mp4',
    'Old exam 2019.pdf': 'Altklausur 2019.pdf',
    'Group assignment 3.pdf': 'Gruppenarbeit 3.pdf',
    'Reading list.pdf': 'Leseliste.pdf',
    '[4711] Anna Berger': '[4711] Anna Berger',
}

KB, MB = 1024, 1024**2
FIRST_UPLOAD = 1_790_000_000
SECOND_UPLOAD = FIRST_UPLOAD + 7 * 24 * 60 * 60


@dataclass(frozen=True)
class Material:
    "One file of a course. Its number stands for its place on Moodle, so it stays when the file changes or moves."

    number: int
    course_id: int
    section: str
    filename: str
    size_bytes: int
    changed_at: int = FIRST_UPLOAD

    @property
    def address(self) -> str:
        return f'{self.number}/mod_resource/content/1/{self.filename}'

    def in_language(self, language: str) -> 'Material':
        if language == 'en':
            return self
        return replace(self, section=GERMAN[self.section], filename=GERMAN[self.filename])

    def changed(self) -> 'Material':
        return replace(self, size_bytes=self.size_bytes + 9 * KB, changed_at=SECOND_UPLOAD)

    def moved_to(self, new_section: str) -> 'Material':
        return replace(self, section=new_section)


LECTURE_11 = Material(801, 2184, 'Vector spaces', 'Lecture 11 Change of basis.pdf', 3 * MB)
SOLUTIONS = Material(802, 2184, 'Vector spaces', 'Solutions sheet 06.pdf', 280 * KB)
SLIDES = Material(803, 2201, 'Week 8', 'Slides week 8.pdf', 2 * MB)
SUPPLY = Material(804, 2236, 'Lectures', 'Supply and demand.pptx', 9 * MB)
CITATIONS = Material(805, 2250, 'Handouts', 'How to cite.pdf', 150 * KB)
SEMINAR_PLAN = Material(806, 2267, 'General', 'Seminar plan winter term.pdf', 190 * KB)
LECTURE_12 = Material(812, 2184, 'Eigenvalues', 'Lecture 12 Eigenvalues.pdf', 4 * MB + 200 * KB)
EXERCISES = Material(813, 2184, 'Eigenvalues', 'Exercise sheet 07.pdf', 310 * KB)
EXAMPLES = Material(814, 2201, 'Week 9', 'recursion_examples.zip', 1 * MB + 800 * KB)
RECORDING = Material(815, 2184, 'Eigenvalues', 'Lecture 12 Recording.mp4', 48 * MB)
OLD_EXAM = Material(816, 2236, 'Exam', 'Old exam 2019.pdf', 2 * MB)
# Found by the last scan, for a download that the user cancels.
READING_LIST = Material(818, 2267, 'General', 'Reading list.pdf', 5 * MB)
ASSIGNMENT = Material(817, 2250, 'Assignments', 'Group assignment 3.pdf', 640 * KB)

POST_FILE = Material(819, 2184, 'General', '[4711] Anna Berger', 0)
POST = {
    'en': 'Dear all,\n\nthe lecture on Thursday starts at **10:15** in room B 204. Bring your questions about sheet 7.',
    'de': 'Liebe Studierende,\n\ndie Vorlesung am Donnerstag beginnt um **10:15** Uhr in Raum B 204. Bringt eure Fragen'
    ' zu Blatt 7 mit.',
}

FILES_OF_LAST_WEEK = [LECTURE_11, SOLUTIONS, SLIDES, SUPPLY, CITATIONS, SEMINAR_PLAN]
FILES_OF_THIS_WEEK = [
    LECTURE_11,
    SOLUTIONS.changed(),
    LECTURE_12,
    EXERCISES,
    RECORDING,
    SLIDES,
    EXAMPLES,
    SUPPLY.changed(),
    OLD_EXAM,
    CITATIONS,
    ASSIGNMENT,
    SEMINAR_PLAN.moved_to('Dates'),
]


class DemoSite(FakeMoodle):
    "Can also stop in the middle of a file or of an answer, so that a running download or scan can be looked at."

    def __init__(self, base_url: str, language: str) -> None:
        super().__init__(base_url=base_url, username='robin', password='only for the demo')
        self._language = language
        self._may_answer = threading.Event()
        self._may_answer.set()
        self.refuses_the_token = False
        # How much of a file is sent before the site waits, by the name of the file.
        self._held_files: dict[str, int] = {}
        self._may_go_on = threading.Event()

    def show_files(self, materials: list[Material]) -> None:
        self.ws['core_enrol_get_users_courses'] = []
        for course_id, name in COURSES.items():
            files = [self.shown(material) for material in materials if material.course_id == course_id]
            section_names = [self.text(section_name) for section_name in SECTIONS.get(course_id, [])]
            section_names = dict.fromkeys([*section_names, *(file.section for file in files)])
            sections = [
                section(
                    course_id * 100 + number,
                    section_name,
                    [self._module(file) for file in files if file.section == section_name],
                    number,
                )
                for number, section_name in enumerate(section_names)
            ]
            self.add_course(course_id, self.text(name), sections)

    def text(self, name: str) -> str:
        return name if self._language == 'en' else GERMAN[name]

    def shown(self, file: Material) -> Material:
        "The file as the site offers it, with its names in the language of the site."
        return file.in_language(self._language)

    def _module(self, file: Material) -> dict:
        url = self.add_file(file.address, bytes(file.size_bytes), 'application/octet-stream')
        name = file.filename.rpartition('.')[0]
        return resource_module(file.number, name, url, file.filename, file.size_bytes, file.changed_at)

    def refuse(self, file: Material) -> None:
        self.file_errors[self.shown(file).address] = file_error(
            'nopermissions', 'You do not have the permission to see this file'
        )

    def hold(self, file: Material, sent_bytes: int) -> None:
        "Sends only the beginning of the file, until go_on()."
        self._may_go_on.clear()
        self._held_files[self.shown(file).filename] = sent_bytes

    def go_on(self) -> None:
        self._may_go_on.set()

    @contextlib.contextmanager
    def waiting(self) -> Iterator[None]:
        "Inside of it, every question of the web service waits for its answer."
        self._may_answer.clear()
        try:
            yield
        finally:
            self._may_answer.set()

    @contextlib.contextmanager
    def refusing(self) -> Iterator[None]:
        "Inside of it, the site says that the login has expired."
        self.refuses_the_token = True
        try:
            yield
        finally:
            self.refuses_the_token = False

    def handle(self, request: Request) -> Response:
        if request.path.endswith('/webservice/rest/server.php'):
            self._may_answer.wait()
            # A login asks for the account first, and it should succeed.
            asks_for_the_account = 'core_webservice_get_site_info' in request.full_path
            if self.refuses_the_token and not asks_for_the_account:
                return self._json(moodle_error('invalidtoken', 'Invalid token - token expired'))
        response = super().handle(request)
        sent_first = self._held_files.get(request.path.rpartition('/')[2])
        if sent_first is None:
            return response
        content = response.get_data()

        def parts() -> Iterator[bytes]:
            yield content[:sent_first]
            self._may_go_on.wait()
            yield content[sent_first:]

        return Response(parts(), content_type=response.content_type, headers={'Content-Length': str(len(content))})


class _SilentRequestHandler(WSGIRequestHandler):
    def log_request(self, *_args, **_kwargs) -> None:
        pass


@contextlib.contextmanager
def running_demo_site(language: str = 'en') -> Iterator[DemoSite]:
    "The site on a free port of this computer."
    server = make_server(
        '127.0.0.1',
        0,
        lambda environ, start_response: site.handle(Request(environ))(environ, start_response),
        threaded=True,
        request_handler=_SilentRequestHandler,
    )
    site = DemoSite(f'http://127.0.0.1:{server.server_port}/', language)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield site
    finally:
        site.go_on()
        site._may_answer.set()
        server.shutdown()
        server.server_close()
