"""
The page with the answers of the student in a lesson and the feedback to them.

mod_lesson_get_user_attempt answers with the report for teachers, which a student can not open. So it also has what the
lesson does not show: the right answers, the answers of others, all questions that were not reached, a default text for
each answer, and comments that are not sent yet. All of this is left out here. Ported from record_attempt() in
mod/lesson/locallib.php and report_answers() in mod/lesson/pagetypes/*.php, v4.5.0.
"""

import html
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from gettext import NullTranslations
from html.parser import HTMLParser

from moodle_dl.language import load_translations
from moodle_dl.moodle.answer_fields import get_number, get_object, get_text
from moodle_dl.moodle.offline_page import OfflineHtml, PageSite, build_page, make_offline
from moodle_dl.moodle.pluginfile import PluginFile
from moodle_dl.moodle.unfinished_html import end_unfinished_markup

_SHORT_ANSWER, _TRUE_FALSE, _MULTIPLE_CHOICE, _MATCHING, _NUMERICAL, _ESSAY = 1, 2, 3, 5, 8, 10
_QUESTION_TYPES = (_SHORT_ANSWER, _TRUE_FALSE, _MULTIPLE_CHOICE, _MATCHING, _NUMERICAL, _ESSAY)

_INPUT = re.compile(r'<input\b[^<>]*>', re.IGNORECASE)
_IS_CHECKED = re.compile(r'\schecked\b', re.IGNORECASE)
_TAG = re.compile(r'<[a-z!/]', re.IGNORECASE)


@dataclass(frozen=True)
class LessonSettings:
    "None is unknown: Moodle leaves the settings out while a lesson is closed or needs a password."

    shows_default_feedback: bool | None
    offers_wrong_questions_again: bool | None

    @classmethod
    def of(cls, lesson: Mapping) -> 'LessonSettings':
        "@param lesson: The answer of Moodle, or what to_note() returned"
        return cls(*(_get_switch(lesson, name) for name in ('feedback', 'review')))

    @property
    def are_known(self) -> bool:
        return None not in (self.shows_default_feedback, self.offers_wrong_questions_again)

    def to_note(self) -> dict[str, bool]:
        values = {'feedback': self.shows_default_feedback, 'review': self.offers_wrong_questions_again}
        return {name: value for name, value in values.items() if value is not None}


def _get_switch(lesson: Mapping, name: str) -> bool | None:
    value = lesson.get(name)
    return value == 1 if isinstance(value, (bool, int)) else None


@dataclass
class AnsweredAttempt:
    # Starts with 0
    number: int
    # The selection of select_answered_page() for each answered question, in the order of the lesson
    pages: list[dict]
    # The selection of select_question_attempt() for each answer
    answers: list[dict] = field(default_factory=list)


@dataclass(frozen=True)
class FeedbackPage:
    html: str
    # Changes only if an answer or a feedback does
    hash_input: str
    # Unix seconds, 0 if there is none
    last_answer_at: int
    file_urls: list[str]


def is_part_of_lesson(component: str) -> bool:
    return component == 'mod_lesson'


def select_answered_page(answer_page: dict) -> dict:
    """
    @return: Empty for a page without an answer of the student. Selecting from the result returns the same.
    """
    page_type = get_number(get_object(answer_page, 'page'), 'qtype')
    # Moodle greys out what the student did not answer.
    if get_number(answer_page, 'grayout') != 0 or page_type not in _QUESTION_TYPES:
        return {}
    data = get_object(answer_page, 'answerdata')
    answers = data.get('answers')
    rows = [row[0] for row in answers if isinstance(row, list) and row] if isinstance(answers, list) else []
    return {
        'grayout': 0,
        'title': get_text(answer_page, 'title') or '',
        'contents': get_text(answer_page, 'contents') or '',
        'answerdata': {
            'score': get_text(data, 'score') if page_type == _ESSAY else None,
            'response': get_text(data, 'response'),
            'answers': [[row] for row in rows if isinstance(row, str) and _is_answer_of_student(row, page_type)],
        },
    }


def select_question_attempt(question_attempt: dict) -> dict:
    selection = {key: get_number(question_attempt, key) for key in ('pageid', 'correct', 'timeseen')}
    user_answer = get_text(question_attempt, 'useranswer') or ''
    # Only an essay has more in it than the report
    return {**selection, 'useranswer': user_answer if user_answer.startswith('O:') else ''}


def build_feedback_page(
    lesson_name: str,
    settings: LessonSettings,
    attempts: list[AnsweredAttempt],
    site: PageSite,
    language: str,
    copies: Mapping[PluginFile, str],
) -> FeedbackPage | None:
    """
    @param copies: See make_offline()
    @return: None if the student answered nothing
    """
    translations = load_translations(language)
    attempts = [attempt for attempt in attempts if attempt.pages]
    if not attempts:
        return None
    title = translations.gettext('Feedback: {name}').format(name=lesson_name)
    parts = [f'<h1>{html.escape(title)}</h1>']
    hash_parts: list[str] = []
    file_urls: list[str] = []
    for attempt in attempts:
        heading = translations.gettext('Attempt {number}').format(number=attempt.number + 1)
        parts.append(f'<h2>{html.escape(heading)}</h2>')
        for page in attempt.pages:
            texts = (page['contents'], _build_answer(page), _find_shown_feedback(page, attempt.answers, settings))
            question, answer, feedback = (make_offline(text, site, is_part_of_lesson, copies) for text in texts)
            parts.append(_build_question(page['title'], question, answer, feedback, translations))
            hash_parts += [str(attempt.number), page['title'], *texts]
            file_urls += [*question.file_urls, *answer.file_urls, *feedback.file_urls]
    times = [answer['timeseen'] or 0 for attempt in attempts for answer in attempt.answers]
    return FeedbackPage(
        html=build_page(title, '\n'.join(parts), language),
        hash_input='\n'.join(hash_parts),
        last_answer_at=int(max(times, default=0)),
        file_urls=list(dict.fromkeys(file_urls)),
    )


def _build_question(
    title: str, question: OfflineHtml, answer: OfflineHtml, feedback: OfflineHtml, translations: NullTranslations
) -> str:
    # The search for texts to translate does not see a call inside an f-string before Python 3.12.
    heading_of_answer = html.escape(translations.gettext('Your answer'))
    parts = [
        f'<div class="answered-page">\n<h3>{_escape_name(title)}</h3>\n<div>{question.html}</div>',
        f'<h4>{heading_of_answer}</h4>\n<div>{answer.html}</div>',
    ]
    if feedback.html:
        heading = html.escape(translations.gettext('Feedback'))
        parts.append(f'<div class="feedback-of-answer">\n<h4>{heading}</h4>\n<div>{feedback.html}</div>\n</div>')
    return '\n'.join([*parts, '</div>'])


def _escape_name(name: str) -> str:
    "Moodle sends names encoded, sometimes with tags of a filter."
    return html.escape(html.unescape(re.sub(r'<[^<>]*>', '', name)))


def _is_answer_of_student(row: str, page_type: int) -> bool:
    if page_type not in (_TRUE_FALSE, _MULTIPLE_CHOICE):
        return True
    found = _INPUT.search(row)
    return found is not None and _IS_CHECKED.search(found[0]) is not None


def _build_answer(page: dict) -> str:
    page_type = page['page']['qtype']
    rows = [row for [row] in page['answerdata']['answers']]
    if page_type == _ESSAY:
        return '\n'.join(rows)
    if page_type in (_TRUE_FALSE, _MULTIPLE_CHOICE):
        return '\n'.join(f'<div>{_cut_chosen_answer(row)}</div>' for row in rows)
    return '\n'.join(f'<div>{html.escape(_read_fields(row))}</div>' for row in rows)


def _cut_chosen_answer(row: str) -> str:
    "Around the answer and after it, Moodle tells whether it is right, also if the lesson does not."
    answer = row[_INPUT.search(row).end() :]
    for end_tag in ('</label>', '</div>'):
        if end_tag in answer and (end_tag == '</label>' or row.lstrip().startswith('<div')):
            return answer.rpartition(end_tag)[0].strip()
    return answer.strip()


def _read_fields(row: str) -> str:
    "The typed text, or the two parts of a pair"
    reader = _FieldReader()
    reader.feed(end_unfinished_markup(row))
    reader.close()
    return ' -> '.join(text for text in (' '.join(''.join(part).split()) for part in reader.parts) if text)


class _FieldReader(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[list[str]] = [[], []]
        self._is_in_label = False
        self._is_in_option = False

    def handle_starttag(self, tag, attrs):
        self._is_in_label = self._is_in_label or tag == 'label'
        self._is_in_option = self._is_in_option or tag == 'option'
        if tag == 'input':
            self.parts[0].append(dict(attrs).get('value') or '')

    def handle_endtag(self, tag):
        self._is_in_label = self._is_in_label and tag != 'label'
        self._is_in_option = self._is_in_option and tag != 'option'

    def handle_data(self, data):
        if not self._is_in_label:
            self.parts[self._is_in_option].append(data)


def _find_shown_feedback(page: dict, answers: list[dict], settings: LessonSettings) -> str:
    response = page['answerdata']['response'] or ''
    # With more tries for one question, the last one counts.
    answer = next((entry for entry in reversed(answers) if entry['pageid'] == page['page']['id']), None)
    if answer is None:
        return ''
    if page['page']['qtype'] == _ESSAY:
        essay = _parse_essay(answer['useranswer'])
        # The student gets the comment and the points with a mail, which the teacher sends after grading.
        if essay.get('sent') != '1':
            return ''
        points = html.escape(page['answerdata']['score'] or '')
        return f'{response if essay.get("response") else ""}\n<p>{points}</p>'
    if _TAG.search(response) is not None:
        return response
    # It can be "That's the correct answer" in any language, which the lesson may not show. Feedback of a teacher comes
    # from an editor and has tags.
    is_default_shown = settings.shows_default_feedback or (
        settings.offers_wrong_questions_again and answer['correct'] == 0
    )
    return html.escape(html.unescape(response)) if is_default_shown else ''


def _parse_essay(serialized: str) -> dict[str, str]:
    """
    @return: The fields of an object that PHP has serialized, which has only numbers and texts. Empty for anything else.
    """
    data = serialized.encode('utf-8', errors='surrogatepass')
    header = re.match(rb'O:\d+:"stdClass":\d+:\{', data)
    if header is None:
        return {}
    values = []
    position = header.end()
    while data[position : position + 1] not in (b'}', b''):
        value = re.compile(rb's:(\d{1,9}):"|[idb]:([^;]*);|(N);').match(data, position)
        if value is None:
            return {}
        position = value.end()
        if value[1] is None:
            values.append((value[2] or b'').decode('ascii', errors='replace'))
            continue
        # The length counts bytes.
        end = position + int(value[1])
        if data[end : end + 2] != b'";':
            return {}
        values.append(data[position:end].decode('utf-8', errors='replace'))
        position = end + 2
    return dict(zip(values[::2], values[1::2], strict=False))
