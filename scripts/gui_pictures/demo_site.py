"""An invented Moodle site for the pictures of the documentation. No course, file or person of it is real."""

import contextlib
import threading
from collections.abc import Iterator
from dataclasses import dataclass, replace

from werkzeug import Request, Response
from werkzeug.serving import WSGIRequestHandler, make_server

from tests.fake_moodle import FakeMoodle, file_error, resource_module, section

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
ASSIGNMENT = Material(817, 2250, 'Assignments', 'Group assignment 3.pdf', 640 * KB)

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
    "Can also stop in the middle of a file, so that a running download can be looked at."

    def __init__(self, base_url: str) -> None:
        super().__init__(base_url=base_url, username='robin', password='only for the demo')
        # How much of a file is sent before the site waits, by the name of the file.
        self._held_files: dict[str, int] = {}
        self._may_go_on = threading.Event()

    def show_files(self, materials: list[Material]) -> None:
        self.ws['core_enrol_get_users_courses'] = []
        for course_id, name in COURSES.items():
            files = [material for material in materials if material.course_id == course_id]
            section_names = dict.fromkeys([*SECTIONS.get(course_id, []), *(file.section for file in files)])
            sections = [
                section(
                    course_id * 100 + number,
                    section_name,
                    [self._module(file) for file in files if file.section == section_name],
                    number,
                )
                for number, section_name in enumerate(section_names)
            ]
            self.add_course(course_id, name, sections)

    def _module(self, file: Material) -> dict:
        url = self.add_file(file.address, bytes(file.size_bytes), 'application/octet-stream')
        name = file.filename.rpartition('.')[0]
        return resource_module(file.number, name, url, file.filename, file.size_bytes, file.changed_at)

    def refuse(self, file: Material) -> None:
        self.file_errors[file.address] = file_error('nopermissions', 'You do not have the permission to see this file')

    def hold(self, file: Material, sent_bytes: int) -> None:
        "Sends only the beginning of the file, until go_on()."
        self._held_files[file.filename] = sent_bytes

    def go_on(self) -> None:
        self._may_go_on.set()

    def handle(self, request: Request) -> Response:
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
def running_demo_site() -> Iterator[DemoSite]:
    "The site on a free port of this computer."
    server = make_server(
        '127.0.0.1',
        0,
        lambda environ, start_response: site.handle(Request(environ))(environ, start_response),
        threaded=True,
        request_handler=_SilentRequestHandler,
    )
    site = DemoSite(f'http://127.0.0.1:{server.server_port}/')
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield site
    finally:
        site.go_on()
        server.shutdown()
        server.server_close()
