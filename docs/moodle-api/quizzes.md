# Quizzes

To download quizzes the following functions are of interest:

| Area | Name | Introduced in | Description |
| --- | --- | --- | --- |
| mod_quiz |	mod_quiz_get_quizzes_by_courses |	3.1 (2016052300)|	Returns a list of quizzes in a provided list of courses, if no list is provided all quizzes that the user can view will be returned. |
| mod_quiz |	mod_quiz_get_user_attempts |	3.1 (2016052300) |	Return a list of attempts for the given quiz and user. |
| mod_quiz |	mod_quiz_get_user_quiz_attempts |	5.0 |	The same with all states. Since 5.0, `mod_quiz_get_user_attempts` is deprecated and leaves out or renames the new ones. |
| mod_quiz |	mod_quiz_get_attempt_summary |	3.1 (2016052300) |	Returns a summary of a quiz attempt before it is submitted. **It can hand the attempt in**, so Moodle-DL calls it only with an option and after a check, see below. |
| mod_quiz |	mod_quiz_get_attempt_review |	3.1 (2016052300) |	Returns review information for the given finished attempt, can be used by users or teachers. |



## Quizzes are part of the course content. 

An example module which returns `core_course_get_contents`:

```
{
    "id": 59,
    "url": "http://10.111.0.107/moodle/mod/quiz/view.php?id=59",
    "name": "Super Quiz",
    "instance": 1,
    "contextid": 104,
    "visible": 1,
    "uservisible": true,
    "visibleoncoursepage": 1,
    "modicon": "http://10.111.0.107/moodle/theme/image.php/boost/quiz/1633802793/icon",
    "modname": "quiz",
    "modplural": "Tests",
    "availability": null,
    "indent": 0,
    "onclick": "",
    "afterlink": null,
    "customdata": "\"\"",
    "noviewlink": false,
    "completion": 1,
    "completiondata": {
        "state": 0,
        "timecompleted": 0,
        "overrideby": null,
        "valueused": false
    }
}
```

The module indicates where the quiz is located in the course, nothing more can be derived from it. 

## Load a list of all quizzes
### mod_quiz_get_quizzes_by_courses

> [Parameter](https://github.com/moodle/moodle/blob/e746dc75af1f537e56b366b6368ae3f33482687f/mod/quiz/classes/external.php#L49)  
> [Funktion](https://github.com/moodle/moodle/blob/e746dc75af1f537e56b366b6368ae3f33482687f/mod/quiz/classes/external.php#L67)   
> [Returns](https://github.com/moodle/moodle/blob/e746dc75af1f537e56b366b6368ae3f33482687f/mod/quiz/classes/external.php#L167)   

With the help of `mod_quiz_get_quizzes_by_courses` all quizzes-id's of all courses can be loaded. It exists since Version 3.1. The function takes the following [arguments](https://github.com/moodle/moodle/blob/e746dc75af1f537e56b366b6368ae3f33482687f/mod/quiz/classes/external.php#L49):



* `courseids` is an array of the course-ids from which the quizzes are to be loaded. 

`mod_quiz_get_quizzes_by_courses` returns a list of quizzes:

```
{
    "quizzes": [
        {
            "id": 1,
            "course": 3,
            "coursemodule": 59,
            "name": "Super Quiz",
            "intro": "",
            "introformat": 1,
            "introfiles": [],
            "timeopen": 1633951500,
            "timeclose": 1633971060,
            "timelimit": 300,
            "overduehandling": "autosubmit",
            "graceperiod": 0,
            "preferredbehaviour": "immediatefeedback",
            "canredoquestions": 0,
            "attempts": 1,
            "attemptonlast": 0,
            "grademethod": 1,
            "decimalpoints": 2,
            "questiondecimalpoints": -1,
            "reviewattempt": 69904,
            "reviewcorrectness": 4352,
            "reviewmarks": 4352,
            "reviewspecificfeedback": 4352,
            "reviewgeneralfeedback": 4352,
            "reviewrightanswer": 4352,
            "reviewoverallfeedback": 4352,
            "questionsperpage": 1,
            "navmethod": "free",
            "sumgrades": 10,
            "grade": 10,
            "browsersecurity": "-",
            "delay1": 0,
            "delay2": 0,
            "showuserpicture": 0,
            "showblocks": 0,
            "completionattemptsexhausted": 0,
            "completionpass": 0,
            "allowofflineattempts": 0,
            "autosaveperiod": 60,
            "hasfeedback": 0,
            "hasquestions": 1,
            "section": 1,
            "visible": 1,
            "groupmode": 0,
            "groupingid": 0
        }
    ],
    "warnings": []
}
```

Important attributes: 

* `course` is the id of the course the quiz belongs to.
* `id` is the id of the quiz
* `coursemodule` is the module id that was returned by `core_course_get_contents`
* `name` is the name of the quiz

## Load a list of all attempts of a quiz
### mod_quiz_get_user_attempts

> [Parameter](https://github.com/moodle/moodle/blob/e746dc75af1f537e56b366b6368ae3f33482687f/mod/quiz/classes/external.php#L364)  
> [Funktion](https://github.com/moodle/moodle/blob/e746dc75af1f537e56b366b6368ae3f33482687f/mod/quiz/classes/external.php#L387)   
> [Returns](https://github.com/moodle/moodle/blob/e746dc75af1f537e56b366b6368ae3f33482687f/mod/quiz/classes/external.php#L479)   
> [Structure](https://github.com/moodle/moodle/blob/e746dc75af1f537e56b366b6368ae3f33482687f/mod/quiz/classes/external.php#L443)





To get a list of all questions in the attempt there are two functions. Both return them in `questions`. The state decides which one answers
(4.5.17 and 5.3.2, `mod/quiz/classes/quiz_attempt.php`):

| State | Meaning | Function |
| --- | --- | --- |
| `inprogress` | open | `mod_quiz_get_attempt_summary`, only with `download_open_quiz_attempts` |
| `overdue` | the time is over, but the student can still hand it in for a while | `mod_quiz_get_attempt_summary`, not used |
| `finished` | handed in | `mod_quiz_get_attempt_review` |
| `abandoned` | never handed in | `mod_quiz_get_attempt_review` |
| `submitted` | since 5.0: handed in and not graded yet, usually for a moment | none, the review refuses with `attemptclosed` |
| `notstarted` | since 5.0: prepared by Moodle, the student has not seen it | none |

### Reading an open attempt can change it

`mod_quiz_get_attempt_summary` calls `handle_if_time_expired(time(), true)` before it answers. Tried on 4.5.17 and 5.3.2 with an attempt whose quiz was closed
an hour ago:

| Setting for expired attempts | What the call does |
| --- | --- |
| submitted automatically | hands the attempt in, grades it, logs `attempt_submitted` as the student, and can complete the activity |
| grace period | sets the state `overdue` and logs `attempt_becameoverdue`; after the grace period `abandoned` |
| not counted | sets the state `abandoned` and logs `attempt_abandoned` |

The task `update_overdue_attempts` does the same, usually within a minute, but it sets the end of the quiz as the time of handing in. The call sets
the current time, so the attempt looks late.

The end can not be known for certain before the call. `timecheckstate` in the list of attempts is the end including extra time for a student or a group,
but Moodle does not update it when such an exception is deleted, and a teacher can change the settings at any moment. So by default Moodle-DL reads an attempt
only when it is finished or given up.

With `download_open_quiz_attempts` it also reads open ones (`moodle_dl/moodle/open_attempts.py`). Right before the call it reads both lists again and computes the end
from `timeclose` and `timelimit` of the quiz, which include the exceptions of the student, and `timestart` of the attempt. It calls only if

- the state is `inprogress`, and the quiz has `hasquestions`,
- `timecheckstate` is exactly this end. After a deleted exception it is not, and then the call would also correct the field, so that the task of Moodle ends the
  attempt earlier,
- the end is more than ten minutes away by the clock of the server, or all three values say that there is none (`timecheckstate` null, the others 0),
- `activerulenames` of `mod_quiz_get_quiz_access_information` has only rules that come with Moodle. A plugin can set another end, and once a teacher saves the quiz,
  `timecheckstate` does not show it any more. This function touches no attempt, and it logs nothing for a quiz that the student may open,
- all this was asked within the last two minutes, measured again when the connection for the call is open.

The call is sent once: on a new connection, without a repetition and without following a redirect. A kept connection can be dead, for example after the computer
slept, and then a request is sent again without a look.

A quiz without `hasquestions` can not be opened now: it is closed, not open yet, allowed only in the network of the university (`quizaccess_ipaddress`), or needs the Safe
Exam Browser. The list does not say which of them it is, but `activerulenames` names all rules of the quiz, also those that do not refuse it at the moment
(`access_manager::get_active_rule_names()`). `prevent_access()` always runs every rule, so a closed exam logs an entry too. What this means for the list of quizzes that is read
right before the call (`moodle_dl/moodle/quiz_rules.py`, read in 4.5 and main):

| Rules of the blocked quiz | Does the list log something? | Open attempts of the course |
| --- | --- | --- |
| only `openclosedate`, `ipaddress`, `password`, `timelimit`, `numattempts`, `delaybetweenattempts`, `offlineattempts`, `securewindow`, `safebrowser` (before 3.9) | no | are read |
| `seb` among them | "access prevented" each time | left out |
| a rule of a plugin among them, or no usable answer | unknown | left out |

For an exam, the answer usually is the error `invalidresponse` and not the names: `preventaccessreasons` then holds the button that downloads the browser, and HTML does not fit
its declared type (4.5.17 and 5.3.2). The entries are logged all the same, so this error counts as an exam. If the site shows no such button, the names arrive.
A rule of a plugin that puts HTML into its reason causes the same error, so its quiz counts as an exam too. Then its opening date is not noticed, and the open attempts of the
course stay left out until the quiz changes or a full sync. This costs no entry.

The question itself logs two entries for an exam, one in `describe_rules()` and one in `prevent_access()`. So it is asked once and the answer is noted until
`core_course_check_updates` reports a change of this quiz, and after the first exam of a course no other quiz of it is asked.
If the question fails without an answer of Moodle (HTTP error, no JSON, lost connection, busy), the entries can be logged all the same. So this is noted with the time of the server,
and the open attempts of the course are left out. It is asked again after a change of the course, and otherwise at most once a day, also with full syncs. Without a time of the server
nothing is asked, because then no attempt can be read anyway. While Moodle can not say whether a blocked quiz changed, the course is left out.
If all rules log nothing, the list is read in each sync. This also shows a quiz that opened by its date and extra time for one student, which `core_course_check_updates` does not report.
Entries for one exam (tried on 4.5.17 and 5.3.2):

| Event | Option off | Option on |
| --- | --- | --- |
| first sync, or the exam changed | 1 | 3, and 1 for each further exam of the course |
| another quiz of the course is new, changed or gone | 1 | 1 |
| the exam that was asked about is gone, and the course has another one | 1 for the other one | 3 for the other one |
| an opening or closing date passes | 0 | 0, but 1 when a quiz blocked by a plugin opens, and 3 if the course also has an exam that was not asked about because of this quiz |
| the quiz with the plugin loses this rule, and the course has such an exam | 1 | 3 |
| the question failed without an answer | | 2 more after each change of the course, otherwise 2 at most once a day |
| full sync | 1 | 1 |
| nothing changed | 0 | 0 |
| the option is switched on later | | 2 |

A scan within about a minute after a change can not know whether it has seen it, so the next scan asks once more.

`mod_quiz_get_attempt_access_information` tells the end as Moodle computes it, but it also calls `handle_if_time_expired()`, so it is no help.
What stays is a change by a teacher between the lists and the call. Tried on 4.5.17 and 5.3.2: an end in the past, set in this moment, hands the attempt in.

`timemodified` of an open attempt changes when answers are saved with a page of the quiz, not with an automatic save in the background. So the saved page follows
the pages of the quiz.

### What the other calls log

Listing the attempts and reading a review change and log nothing. `mod_quiz_get_quizzes_by_courses` changes nothing, but it runs the access rules of each quiz.
The one of Safe Exam Browser logs `\quizaccess_seb\event\access_prevented` in the name of the student, once per call and quiz with this rule (tried on
4.5.17). `mod_quiz_get_attempt_summary` does the same. `core_course_get_contents`, `core_course_check_updates`, the lists of attempts and the review of a
finished attempt log nothing for such a quiz (tried on 4.5.17).

The list leaves out `hasquestions` (and all fields after it) if any access rule refuses the quiz, and the Safe Exam Browser always does. Tried on 4.5.17 with an attempt and
without one, before the opening and after the end: such a quiz never has the field, and a quiz with the field never logs anything. A quiz that is only closed or
not open yet lacks it too.

So Moodle-DL asks for the list of a course in which a quiz lacks the field only after a change. `core_course_check_updates` names what changed in a quiz (`quiz_check_updates_since()` in
`mod/quiz/lib.php`): `configuration` (settings, name, introduction) and `introfiles` count. `attempts`, `grades`, `gradeitems`, `outcomes`, `questions` and
`completion` do not, because the list shows nothing of them. It does not report that a quiz was hidden or became available, but then the quizzes in
`core_course_get_contents` with `uservisible` are others than before. The function takes only course ids, so one change logs one entry for each such quiz of the course.

### Files of an answer

`responsefileareas` of a question lists areas (for an essay `attachments` and `answer`, the pictures in the text), and each one has its files in
`files`. Their `fileurl` leads to `pluginfile.php`, which does not accept the token, so `webservice/pluginfile.php` is needed. The path is
`<context>/question/response_<area>/<usage>/<slot>/<step>/<name>` and stays the same when the attempt is finished. A download logs nothing.
 

### mod_quiz_get_attempt_summary

> [Parameter](https://github.com/moodle/moodle/blob/e746dc75af1f537e56b366b6368ae3f33482687f/mod/quiz/classes/external.php#L1122)  
> [Funktion](https://github.com/moodle/moodle/blob/e746dc75af1f537e56b366b6368ae3f33482687f/mod/quiz/classes/external.php#L1146)   
> [Returns](https://github.com/moodle/moodle/blob/e746dc75af1f537e56b366b6368ae3f33482687f/mod/quiz/classes/external.php#L1171)   

### mod_quiz_get_attempt_review

> [Parameter](https://github.com/moodle/moodle/blob/e746dc75af1f537e56b366b6368ae3f33482687f/mod/quiz/classes/external.php#L1411)  
> [Funktion](https://github.com/moodle/moodle/blob/e746dc75af1f537e56b366b6368ae3f33482687f/mod/quiz/classes/external.php#L1431)   
> [Returns](https://github.com/moodle/moodle/blob/e746dc75af1f537e56b366b6368ae3f33482687f/mod/quiz/classes/external.php#L1490)   


If the student may not see an attempt, the error code is `noreview`, `noreviewattempt` or `nopermissions` (4.5, `mod/quiz/classes/external.php` and
`check_review_capability()` in `mod/quiz/classes/quiz_attempt.php`). `attempterror` only says that an access rule of the quiz refuses at
the moment, for example because of the network or the Safe Exam Browser, so a saved page stays.

What the review has (tried on 4.5.17 and 5.3.2):

- `html` of a question has the feedback, the right answer and the marks only if the review options of the quiz allow it now. `additionaldata` has the overall
  feedback under the same condition.
- A description has no number up to Moodle 4.1, and since 4.2 its `questionnumber` is "i" (`mod/quiz/classes/external.php`). After such an update its pictures arrive once more in the folder `question i`.
- **`grade` is always there, also if the teacher hides the marks.** Do not show it.
- After each question come scripts of the page, and a hidden field has the `sesskey`. Both are left out.
- The feedback to a gap of `qtype_multianswer` is in the attribute `data-content` (4.5) or `data-bs-content` (5.3) of the sign beside it. Where the student dragged a word, a picture or a marker to is only
  in hidden fields, and the places in the picture of `qtype_ddimageortext` are in the attribute `data-place-info` in 5.3, and only in the script in 4.5.
- Pictures have addresses like `<context>/question/questiontext/<usage>/<slot>/<item>/<name>`, those of other question types `<context>/qtype_ddmarker/bgimage/...`. They differ
  for each attempt. Moodle gives them out while the student may see the review (`quiz_question_pluginfile()` in `mod/quiz/lib.php`), and a download logs nothing.
- There are options of their own for the time right after the attempt, later, and after the quiz has closed. So the review can show more or less without
  a new `timemodified` of the attempt. The saved page is replaced if a part appears that it does not have (`find_shown_parts()` in `moodle_dl/moodle/quiz_review.py`),
  and the archive has the parts of the saved page in its hash. A page of an older version has the hash of an empty text and stays until the attempt changes.
- Limit: of the feedback to gaps only the number of lines is known. If a teacher hides one line and shows another one at the same time, for example the right answer in place
  of the feedback, and the quiz has only questions with gaps, the saved page stays.
