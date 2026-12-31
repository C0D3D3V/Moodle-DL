"""Answers of Moodle about quiz attempts, in the form recorded from Moodle 4.5.17 and 5.3.2."""

from tests.fake_moodle import FakeMoodle

REVIEW = 'mod_quiz_get_attempt_review'
SUMMARY = 'mod_quiz_get_attempt_summary'


def answered_question(site: FakeMoodle, attempt_id: int, *names: str, slot: int = 1, step: int = 9) -> dict:
    "An essay question. Its files have the address for a browser, which refuses the token."
    files = []
    for name in names:
        path = f'30/question/response_attachments/{attempt_id}/{slot}/{step}/{name}'
        content = f'%PDF attempt {attempt_id}, slot {slot}, {name}'.encode()
        address = site.add_file(path, content).replace('/webservice/pluginfile.php/', '/pluginfile.php/')
        files.append(
            {
                'filename': name,
                'filepath': '/',
                'filesize': len(content),
                'fileurl': f'{address}?forcedownload=1',
                'timemodified': 1_790_000_000,
                'mimetype': 'application/pdf',
            }
        )
    return {
        'slot': slot,
        'type': 'essay',
        'page': 0,
        'questionnumber': str(slot),
        'number': slot,
        'html': '<p>Prove the theorem.</p>',
        'responsefileareas': [{'area': 'attachments', 'files': files}, {'area': 'answer', 'files': []}],
    }


def add_quiz(site: FakeMoodle, *attempts: dict) -> None:
    "The quiz has the course module id 602 and is in the course 101."
    site.ws['mod_quiz_get_quizzes_by_courses'] = {
        'quizzes': [{'id': 2, 'course': 101, 'coursemodule': 602, 'name': 'Quiz', 'intro': ''}]
    }
    site.ws['mod_quiz_get_user_attempts'] = {'attempts': list(attempts), 'warnings': []}


def attempt(attempt_id: int, state: str, ends: int | None = None) -> dict:
    "@param ends: When Moodle checks whether the time of the attempt is over"
    return {'id': attempt_id, 'quiz': 2, 'state': state, 'timemodified': 1_790_000_000, 'timecheckstate': ends}
