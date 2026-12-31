"""
Which rules restrict the access to a quiz (mod/quiz/accessrule in Moodle). Only for the option
download_open_quiz_attempts.

If the Safe Exam Browser refuses a quiz, Moodle logs "access prevented" in the name of the student each time it checks
the rules: once for the list of quizzes, and twice for RULES_FUNCTION. So the rules are asked only once and remembered
until the quiz changes. The other rules that come with Moodle log nothing.
"""

import logging
from collections.abc import Mapping
from typing import NamedTuple

from moodle_dl.moodle.answer_fields import get_number, get_objects, get_text
from moodle_dl.moodle.request_helper import RequestHelper, RequestRejectedError

RULES_FUNCTION = 'mod_quiz_get_quiz_access_information'

_RULE_OF_THE_EXAM_BROWSER = 'quizaccess_seb'
# The refusal of the Safe Exam Browser contains a button to download it, which does not fit the declared type of the
# answer. Moodle notices this after it has logged the entries, and sends this error without the names of the rules.
_ERROR_FOR_AN_EXAM = 'invalidresponse'
# Moodle before 3.9 has safebrowser, which only looks at the name of the browser and logs nothing.
_RULES_THAT_LOG_NOTHING = frozenset(
    f'quizaccess_{name}'
    for name in (
        'delaybetweenattempts',
        'ipaddress',
        'numattempts',
        'offlineattempts',
        'openclosedate',
        'password',
        'safebrowser',
        'securewindow',
        'timelimit',
    )
)
RULES_OF_MOODLE = _RULES_THAT_LOG_NOTHING | {_RULE_OF_THE_EXAM_BROWSER}


class RulesOfQuiz(NamedTuple):
    # Empty if Moodle did not tell them. It always names at least openclosedate.
    names: tuple[str, ...]
    # A later change of the quiz can have changed them (Unix seconds of the server).
    includes_changes_until: int
    # When the quiz opens (Unix seconds of the server), 0 if it does not open by a date any more, None if not known
    opens_at: int | None

    @property
    def log_nothing(self) -> bool:
        return bool(self.names) and _RULES_THAT_LOG_NOTHING.issuperset(self.names)

    @property
    def is_for_the_exam_browser(self) -> bool:
        return _RULE_OF_THE_EXAM_BROWSER in self.names

    def can_open_until(self, server_time: int | None) -> bool:
        "Whether the date can have opened the quiz since. The Safe Exam Browser refuses it on each date."
        if self.log_nothing or self.is_for_the_exam_browser:
            return False
        return self.opens_at is None or (server_time is not None and 0 < self.opens_at <= server_time)


def blocked_quizzes(quizzes: list[dict]) -> list[dict]:
    "Moodle leaves out this field if any rule refuses the access."
    return [quiz for quiz in quizzes if quiz['hasquestions'] is None]


def find_quizzes_that_can_log(quizzes: list[dict], rules: Mapping[int, RulesOfQuiz]) -> list[dict]:
    "@return: The quizzes for which Moodle can log a refused access when it lists them"
    return [
        quiz
        for quiz in blocked_quizzes(quizzes)
        if quiz['coursemodule'] not in rules or not rules[quiz['coursemodule']].log_nothing
    ]


async def ask_for_missing_rules(
    client: RequestHelper, quizzes: list[dict], known: Mapping[int, RulesOfQuiz], includes_changes_until: int
) -> dict[int, RulesOfQuiz]:
    """
    One quiz after the other, and only until one is found that can log a refused access, because then the answers for
    the others make no difference and could log more.
    @param known: By course module id
    @return: The rules of the blocked quizzes, as far as they are known now
    """
    blocked = blocked_quizzes(quizzes)
    rules = {quiz['coursemodule']: known[quiz['coursemodule']] for quiz in blocked if quiz['coursemodule'] in known}
    for quiz in blocked:
        if not all(found.log_nothing for found in rules.values()):
            break
        if quiz['coursemodule'] in rules:
            continue
        try:
            answer, _ = await client.async_post_with_server_time(
                RULES_FUNCTION, {'quizid': quiz['id']}, is_sent_only_once=True
            )
            names = _select_names(answer)
        except ConnectionError as error:
            logging.info('The rules for the access to the quiz %r are not known in this run: %s', quiz['name'], error)
            break
        except RequestRejectedError as error:
            logging.info('Moodle does not tell the rules for the access to the quiz %r: %s', quiz['name'], error)
            names = (_RULE_OF_THE_EXAM_BROWSER,) if error.error_code == _ERROR_FOR_AN_EXAM else ()
        rules[quiz['coursemodule']] = RulesOfQuiz(names, includes_changes_until, None)
    return rules


def _select_names(answer: object) -> tuple[str, ...]:
    names = answer.get('activerulenames') if isinstance(answer, dict) else None
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        raise RequestRejectedError('The answer has no list of rules.')
    # The names of other rules are not needed, and nothing else from the answer is stored.
    return tuple(sorted({name if name in RULES_OF_MOODLE else 'other' for name in names}))


def rules_to_note(rules: Mapping[int, RulesOfQuiz]) -> list[dict]:
    return [
        {'coursemodule': module_id, **found._asdict(), 'names': ' '.join(found.names)}
        for module_id, found in rules.items()
    ]


def rules_from_note(note: dict) -> dict[int, RulesOfQuiz]:
    "@return: Empty if they are not noted or damaged, so that Moodle is asked again"
    try:
        return {
            get_number(entry, 'coursemodule') or 0: RulesOfQuiz(
                tuple((get_text(entry, 'names') or '').split()),
                get_number(entry, 'includes_changes_until') or 0,
                get_number(entry, 'opens_at'),
            )
            for entry in (get_objects(note, 'rules') if 'rules' in note else [])
        }
    except RequestRejectedError:
        return {}
