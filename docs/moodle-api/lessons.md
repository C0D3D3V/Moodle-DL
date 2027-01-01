# Lessons

To download lessons the following functions are of interest:

| Area | Name | Introduced in | Description |
| --- | --- | --- | --- |
| mod_lesson |	mod_lesson_get_lessons_by_courses |	3.3 (2017051500)|	Returns a list of lessons in a provided list of courses, if no list is provided all lessons that the user can view will be returned. |
| mod_lesson |	mod_lesson_get_pages |	3.3 (2017051500) |	Return the list of pages in a lesson (based on the user permissions). |
| mod_lesson |	mod_lesson_get_page_data |	3.3 (2017051500) |	Return information of a given page, including its contents. |
| mod_lesson |	mod_lesson_get_user_attempt |	3.3 (2017051500) |	Return information about the given user attempt (including answers). |



## Lessons are part of the course content. 

An example module which returns `core_course_get_contents`:

```
{
    "id": 60,
    "url": "http://archlinux-vm/moodle/mod/lesson/view.php?id=60",
    "name": "Nice Lesson",
    "instance": 1,
    "contextid": 115,
    "visible": 1,
    "uservisible": true,
    "visibleoncoursepage": 1,
    "modicon": "http://archlinux-vm/moodle/theme/image.php/boost/lesson/1633802793/icon",
    "modname": "lesson",
    "modplural": "Lektionen",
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

The module indicates where the lesson is located in the course, nothing more can be derived from it. 

## Load a list of all lessons
### mod_lesson_get_lessons_by_courses

> [Parameter](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/lesson/classes/external.php#L93)  
> [Funktion](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/lesson/classes/external.php#L111)   
> [Returns](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/lesson/classes/external.php#L163)   

With the help of `mod_lesson_get_lessons_by_courses` all lessons-id's of all courses can be loaded. It exists since Version 3.3.



* `courseids` is an array of the course-ids from which the forums are to be loaded. 

`mod_lesson_get_lessons_by_courses` returns a list of lessons:

```
{
    "lessons": [
        {
            "id": 1,
            "course": 3,
            "coursemodule": 60,
            "name": "Nice Lesson",
            "intro": "<p dir=\"ltr\" style=\"text-align: left;\">Nice Lesson<br></p>",
            "introformat": 1,
            "practice": false,
            "modattempts": true,
            "usepassword": false,
            "grade": 100,
            "custom": true,
            "ongoing": false,
            "usemaxgrade": 0,
            "maxanswers": 5,
            "maxattempts": 1,
            "review": false,
            "nextpagedefault": 0,
            "feedback": false,
            "minquestions": 0,
            "maxpages": 2,
            "timelimit": 0,
            "retake": false,
            "mediafile": "",
            "mediaheight": 480,
            "mediawidth": 640,
            "mediaclose": 0,
            "slideshow": false,
            "width": 640,
            "height": 480,
            "bgcolor": "#FFFFFF",
            "displayleft": false,
            "displayleftif": 0,
            "progressbar": true,
            "allowofflineattempts": false,
            "introfiles": [],
            "mediafiles": []
        }
    ],
    "warnings": []
}
```

Important attributes: 

* `course` is the id of the course the lesson belongs to.
* `id` is the id of the lesson
* `coursemodule` is the module id that was returned by `core_course_get_contents`
* `name` is the name of the lesson


## Load a list of all pages of a lesson
### mod_lesson_get_pages

> [Parameter](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/lesson/classes/external.php#L1013)  
> [Funktion](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/lesson/classes/external.php#L1031)   
> [Returns](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/lesson/classes/external.php#L1086)   
> [Structure](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/lesson/classes/external.php#L947)





To get the data of all pages in a lesson there are two functions. `mod_lesson_get_page_data` is used to get the date of a single page (this is normally used by the app if you run the lesson) and `mod_lesson_get_user_attempt` is used to get al json with all pages, but they are in little fragments that need to be combined in a table format like [the web app does it](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/lesson/report.php#L278-L366).
 

### mod_lesson_get_page_data

> [Parameter](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/lesson/classes/external.php#L1239)  
> [Funktion](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/lesson/classes/external.php#L1265)   
> [Returns](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/lesson/classes/external.php#L1368)   

Important `returncontents` needs to be `1`, to get the whole html content.
Interestingly, this function often still returns the page data even though `mod_lesson_get_pages` already disallows access to the lesson.


### mod_lesson_get_user_attempt

> [Parameter](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/lesson/classes/external.php#L1780)  
> [Funktion](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/lesson/classes/external.php#L1800)   
> [Returns](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/lesson/classes/external.php#L1843)   

Interestingly, this function often still returns the page data even though `mod_lesson_get_page_data` already disallows access to the lesson. So this would be the best option to download the lessons, because it provides the longest time the data and provides all the data at once, but [the data must be prepared nicely](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/lesson/report.php#L278-L366).


The saved page needs no stylesheet and no script of the Moodle, see `moodle_dl/moodle/offline_page.py`.

### Answers and feedback

`mod_lesson_get_user_attempt` answers with the report for teachers (`lesson_get_user_detailed_report_data()` in `mod/lesson/locallib.php`), one
attempt for each call, from 0. It logs nothing. A student can not open this report in the browser, and it has more than the lesson shows (read and tried in 4.5.17):

| In the answer | What the student sees | In the saved page |
| --- | --- | --- |
| `grayout` 1: a question without an answer, with all its options | nothing, if it was not reached | left out |
| a badge for the right options, and how many students chose each one | neither | left out |
| `score` of a question | only for an essay, in the mail | only for an essay that was sent |
| `response`, if the teacher wrote none: "That's the correct answer" or the opposite, in the language of the user | only with the setting `feedback`, or after a wrong answer with `review` | the same |
| `response` of an essay | in a mail that the teacher sends after grading | if `sent` is 1 |

- `sent` is only in `useranswer` of `mod_lesson_get_questions_attempts`, as an object that PHP has serialized.
- Nothing says whether `response` is the standard text. Feedback of a teacher comes from an editor and has tags, the standard text has none.
- For several chosen options, `response` belongs to the first one. For pairs (matching) it is always the standard text, because Moodle looks for the
  feedback in the wrong field.
- **While a lesson is closed, needs a password or waits for another lesson, `mod_lesson_get_lessons_by_courses` leaves out `feedback` and `review`**
  (`get_lesson_summary_for_exporter()` in `mod/lesson/classes/external.php`), but `mod_lesson_get_user_attempt` still answers. A missing
  setting is unknown and not off, so the last known one counts.
- Pictures are in the areas `page_contents`, `page_answers`, `page_responses`, `essay_answers` and `essay_responses`. `answers` of `mod_lesson_get_page_data` lists
  the files of all options, also of those the student did not choose, so only the files that the page shows are downloaded.

### Which of these functions log a view

`mod_lesson_get_page_data` triggers `content_page_viewed` or `question_viewed` for each page, `mod_lesson_get_user_attempt`
triggers nothing. `core_course_check_updates` (3.2) logs nothing either and reports changed `pages` and `answers`.
Moodle checks deadline, password and time limit before it triggers the event, so a rejected call logs nothing.
For a lesson the student never started it answers with the error `cannotfindtimer`. In a started lesson it also returns
the pages the student has not reached yet. Pages without answers trigger no event.

### Which pages the student has reached

`mod_lesson_get_questions_attempts` lists the answered questions and `mod_lesson_get_content_pages_viewed` the content
pages that were left through a button, with the page behind it (`nextpageid`). Both want the number of the attempt,
from 0 to `attemptscount` of `mod_lesson_get_lesson_access_information`. The numbers are not final: when a teacher
deletes an attempt, all later ones move down. `mod_lesson_get_user_timers` tells that a lesson was started, but not which
page was shown. None of these functions logs a view. Do not use `lastpageseen`: after a question it is the page that
would come next, and Moodle calculates it anew for each call, at random in a cluster or in flash card mode.

`nextpageid` can be a cluster (page type 30), the end of a cluster (31) or the end of a branch (21).
`mod_lesson_get_page_data` answers with another page for these: for a cluster with a random question that is not
answered yet, and it logs `question_viewed` for that question.

While a lesson is closed, needs a password or depends on another lesson, `mod_lesson_get_lessons_by_courses` leaves out
`intro`, `introfiles` and `mediafiles`.
