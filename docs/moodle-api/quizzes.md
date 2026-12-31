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
Exam Browser. The list does not say which of them it is, so all open attempts of its course are left out.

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

To finally download all quizzes you need to merge all questions into one HTML file and add a stylesheed (https://your.moodle/theme/styles.php/boost/-1/all)
