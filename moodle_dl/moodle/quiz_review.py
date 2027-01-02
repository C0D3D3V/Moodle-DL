"""The page of a quiz attempt: its questions with the answers and all feedback that Moodle shows the student."""

import html
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from html.parser import HTMLParser
from itertools import combinations

from moodle_dl.moodle.answer_fields import get_objects, get_text
from moodle_dl.moodle.offline_page import VOID_TAGS, OfflineHtml, PageSite, build_page, make_offline
from moodle_dl.moodle.unfinished_html import end_unfinished_markup
from moodle_dl.types import hash_text

# The places in the picture of qtype_ddimageortext. Moodle 5 has them in an attribute, older versions in a script:
# init("question-4-8", true, {"1": {"xy": [...], "fieldname": ...}})
_PLACES_IN_PICTURE = re.compile(r'\binit\(\s*"question-[\w-]+"\s*,\s*(?:true|false)\s*,\s*(?=\{)')
_COORDINATES = re.compile(r'(?<![\d.])(\d{1,6}(?:\.\d{1,20})?),\s*(\d{1,6}(?:\.\d{1,20})?)')

# What the review options of a quiz show or hide. See display_options::make_from_quiz() in
# mod/quiz/classes/question/display_options.php, question() in question/engine/renderer.php and feedback_popup() in
# question/type/multianswer/renderer.php, v4.5.0.
_FIELDS_OF_OPTIONS = ('state', 'mark', 'maxmark')
_CLASSES_OF_OPTIONS = ('specificfeedback', 'generalfeedback', 'rightanswer', 'comment')
_OVERALL_FEEDBACK = 'overallfeedback'
# Whether an answer to a gap is right, its feedback, the right answer and the marks each have a line, and a feedback can
# have several. More lines than these count as equal.
_LINES_OF_GAPS = tuple(f'gap {number}' for number in range(1, 41))
# The archive has the hash of these words in this order, see describe_parts(). If one changes, the next sync replaces no
# page, but it can no longer tell which parts the saved ones lack.
_ALL_PARTS = (*_FIELDS_OF_OPTIONS, *_CLASSES_OF_OPTIONS, _OVERALL_FEEDBACK, *_LINES_OF_GAPS)
_CLASS_ATTRIBUTE = re.compile(r'\bclass="([^"]*)"')
_FEEDBACK_OF_GAP = re.compile(r'\bdata-(?:bs-)?content="([^"]*)"')


@dataclass(frozen=True)
class SavedQuestion:
    number: str
    content: OfflineHtml


def find_shown_parts(review: dict) -> frozenset[str]:
    "@return: Which of the parts that a teacher can hide the review has, in any of its questions"
    shown: set[str] = set()
    for question in get_objects(review, 'questions'):
        text = get_text(question, 'html') or ''
        shown.update(name for name in _FIELDS_OF_OPTIONS if question.get(name) is not None)
        shown.update(*(names.split() for names in _CLASS_ATTRIBUTE.findall(text)))
        if 'feedbacktrigger' in text:
            lines = max((found.count('&lt;br') + 1 for found in _FEEDBACK_OF_GAP.findall(text) if found), default=0)
            shown.update(_LINES_OF_GAPS[:lines])
    if any(get_text(part, 'content') for part in get_objects(review, 'additionaldata')):
        shown.add(_OVERALL_FEEDBACK)
    return shown.intersection(_ALL_PARTS)


def describe_parts(shown_parts: frozenset[str]) -> str:
    "@return: The text whose hash the archive has for a page with these parts"
    return f'shows: {", ".join(part for part in _ALL_PARTS if part in shown_parts)}'


def has_all_parts(saved_hash: str | None, shown_parts: frozenset[str]) -> bool:
    """
    @param saved_hash: The hash of a saved page. Those of older and newer versions do not tell what the page shows, and
        they count as complete.
    """
    if saved_hash is None:
        return False
    saved_parts = _get_parts_by_hash().get(saved_hash)
    return saved_parts is None or saved_parts >= shown_parts


@lru_cache(maxsize=1)
def _get_parts_by_hash() -> dict[str, frozenset[str]]:
    parts_without_gaps = (*_FIELDS_OF_OPTIONS, *_CLASSES_OF_OPTIONS, _OVERALL_FEEDBACK)
    all_selections = (
        frozenset((*selection, *_LINES_OF_GAPS[:lines]))
        for count in range(len(parts_without_gaps) + 1)
        for selection in combinations(parts_without_gaps, count)
        for lines in range(len(_LINES_OF_GAPS) + 1)
    )
    return {hash_text(describe_parts(parts)): parts for parts in all_selections}


def _is_part_of_quiz(component: str) -> bool:
    return component in ('question', 'mod_quiz') or component.startswith('qtype_')


def build_question(question: dict, site: PageSite) -> SavedQuestion:
    source = end_unfinished_markup(get_text(question, 'html') or '')
    shown = make_offline(_show_feedback_of_gaps(_show_dragged_answers(source)), site, _is_part_of_quiz)
    return SavedQuestion(number=_get_shown_number(question), content=shown)


def build_overall_feedback(review: dict, site: PageSite) -> OfflineHtml:
    """
    Do not use `grade` of the review: Moodle sends it also if the teacher hides the marks. `additionaldata` has only
    what the student may see (get_attempt_review() in mod/quiz/classes/external.php, v4.5.0).
    """
    parts = [
        f'<h2>{html.escape(get_text(part, "title") or "")}</h2>\n<div>{get_text(part, "content")}</div>\n'
        for part in get_objects(review, 'additionaldata')
        if get_text(part, 'content')
    ]
    text = f'<div class="overall-feedback">\n{"".join(parts)}</div>' if parts else ''
    return make_offline(text, site, _is_part_of_quiz)


def build_attempt_page(title: str, questions: list[SavedQuestion], overall_feedback: OfflineHtml) -> str:
    parts = [
        f'<h1>{html.escape(title)}</h1>',
        *(question.content.html for question in questions),
        overall_feedback.html,
    ]
    return build_page(title, '\n'.join(parts))


def _get_shown_number(question: dict) -> str:
    "The number above the question. It can differ from the slot, and a teacher can choose it."
    number = question.get('questionnumber') or question.get('number') or question.get('slot', 0)
    return str(number).strip().replace('/', '_')


@dataclass(frozen=True)
class _Element:
    classes: frozenset[str]
    attributes: dict[str, str]
    # Positions of its content in the text
    start: int
    end: int


def _show_dragged_answers(text: str) -> str:
    """
    Where the student put a word, picture or marker is only in hidden fields, and a script of Moodle moves it there.
    So write it to its place. See renderer.php of qtype_ddwtos, qtype_ddimageortext and qtype_ddmarker (v4.5.0).
    """
    if 'placeinput' not in text and 'choices' not in text:
        return text
    fields = [element for element in _find_elements(text, 'placeinput', 'choices') if element.attributes.get('name')]
    if not fields:
        return text
    insertions: list[tuple[int, int, str]] = []
    choices = _find_elements(text, 'draghome', 'marker')
    areas = _find_elements(text, 'dropzones')
    places_in_picture = _find_places_in_picture(text, areas)
    gaps = _find_elements(text, 'drop')
    for answer in fields:
        value = answer.attributes.get('value', '')
        if 'choices' in answer.classes:
            label = _find_content(text, choices, _named(answer.classes, 'choice'))
            labels = _find_elements(label, 'markertext')
            label = label[labels[0].start : labels[0].end] if labels else label
            added = ''.join(_place('placed-marker', x, y, label) for x, y in _COORDINATES.findall(value))
            insertions += [(area.start, area.start, added) for area in areas[:1]]
            continue
        chosen = _find_content(text, choices, {f'choice{value}', *_named(answer.classes, 'group')})
        if not chosen or value in ('', '0'):
            continue
        position = places_in_picture.get(answer.attributes['name'])
        if position is not None:
            insertions += [(area.start, area.start, _place('placed', *position, chosen)) for area in areas[:1]]
        places = _named(answer.classes, 'place')
        matching_gaps = [gap for gap in gaps if places <= gap.classes]
        insertions += [(gap.start, gap.end, chosen) for gap in matching_gaps]
        if position is None and not matching_gaps:
            number = ', '.join(place.removeprefix('place') for place in places)
            insertions += [(area.start, area.start, f'<div>{number}: {chosen}</div>') for area in areas[:1]]
    for start, end, added in sorted(insertions, key=lambda insertion: insertion[0], reverse=True):
        text = text[:start] + added + text[end:]
    return text


def _show_feedback_of_gaps(text: str) -> str:
    """
    A question with several gaps (qtype_multianswer) has the feedback to each one in an attribute, which a script shows.
    """
    if 'feedbacktrigger' not in text:
        return text
    for trigger in reversed(_find_elements(text, 'feedbacktrigger')):
        # The second name is that of Moodle 5.
        feedback = trigger.attributes.get('data-content') or trigger.attributes.get('data-bs-content')
        end_of_tag = text.find('>', trigger.end) + 1
        if feedback and end_of_tag:
            added = f'<span class="feedback-of-gap">{feedback}</span>'
            text = text[:end_of_tag] + added + text[end_of_tag:]
    return text


def _place(class_name: str, x: str, y: str, content: str) -> str:
    return f'<span class="{class_name}" style="left: {x}px; top: {y}px">{content}</span>'


def _named(classes: frozenset[str], beginning: str) -> set[str]:
    return {name for name in classes if re.fullmatch(rf'{beginning}\d+', name)}


def _find_content(text: str, elements: list[_Element], classes: set[str]) -> str:
    return next((text[element.start : element.end] for element in elements if classes <= element.classes), '')


def _find_places_in_picture(text: str, areas: list[_Element]) -> dict[str, tuple[str, str]]:
    "@return: The distance from the left and the top in pixels, by the name of the hidden field"
    sources = [(area.attributes.get('data-place-info', ''), 0) for area in areas]
    sources += [(text, match.end()) for match in _PLACES_IN_PICTURE.finditer(text)]
    result = {}
    for source, start in sources:
        try:
            places, _ = json.JSONDecoder().raw_decode(source, start)
        except (ValueError, RecursionError):
            continue
        for place in places.values() if isinstance(places, dict) else []:
            position = place.get('xy') if isinstance(place, dict) else None
            if not isinstance(position, list) or len(position) != 2:
                continue
            found = _COORDINATES.fullmatch(','.join(map(str, position)))
            if found is not None:
                result[str(place.get('fieldname'))] = (found[1], found[2])
    return result


def _find_elements(text: str, *class_names: str) -> list[_Element]:
    finder = _ElementFinder(lambda classes: not classes.isdisjoint(class_names), text)
    finder.feed(text.replace('<![', '<!x'))
    return sorted(finder.found, key=lambda element: element.start)


class _ElementFinder(HTMLParser):
    def __init__(self, is_wanted: Callable[[frozenset[str]], bool], text: str):
        super().__init__(convert_charrefs=False)
        self.found: list[_Element] = []
        self._is_wanted = is_wanted
        self._open: list[tuple[str, dict[str, str], int]] = []
        self._line_starts = [0, *(match.end() for match in re.finditer('\n', text))]

    def _position(self) -> int:
        line, column = self.getpos()
        return self._line_starts[line - 1] + column

    def handle_starttag(self, tag, attrs):
        attributes = {name: value or '' for name, value in reversed(attrs)}
        start = self._position() + len(self.get_starttag_text() or '')
        if tag in VOID_TAGS:
            self._add(attributes, start, start)
        else:
            self._open.append((tag, attributes, start))

    def handle_endtag(self, tag):
        if not any(tag == open_tag for open_tag, _, _ in self._open):
            return
        while self._open:
            open_tag, attributes, start = self._open.pop()
            self._add(attributes, start, self._position())
            if open_tag == tag:
                return

    def _add(self, attributes: dict[str, str], start: int, end: int) -> None:
        classes = frozenset(attributes.get('class', '').split())
        if self._is_wanted(classes):
            self.found.append(_Element(classes, attributes, start, end))
