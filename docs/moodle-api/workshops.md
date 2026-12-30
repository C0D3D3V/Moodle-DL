# Workshops

To download workshops the following functions are of interest:

| Area | Name | Introduced in | Description |
| --- | --- | --- | --- |
| mod_workshop |	mod_workshop_get_workshops_by_courses |	3.4 (2017111300)|	Returns a list of workshops in a provided list of courses, if no list is provided all workshops that the user can view will be returned. |
| mod_workshop |	mod_workshop_get_submissions |	3.4 (2017111300) |	Retrieves all the workshop submissions or the one done by the given user (except example submissions). |
| mod_workshop |	mod_workshop_get_reviewer_assessments |	3.4 (2017111300) |	Retrieves all the assessments reviewed by the given user. |
| mod_workshop |	mod_workshop_get_submission |	3.4 (2017111300) |	Retrieves the given submission. |
| mod_workshop |	mod_workshop_get_grades |	3.4 (2017111300) |	Returns the assessment and submission grade for the given user. |


## Workshops are part of the course content. 

An example module which returns `core_course_get_contents`:

```
{
    "id": 61,
    "url": "http://archlinux-vm/moodle/mod/workshop/view.php?id=61",
    "name": "workshop",
    "instance": 1,
    "contextid": 116,
    "visible": 1,
    "uservisible": true,
    "visibleoncoursepage": 1,
    "modicon": "http://archlinux-vm/moodle/theme/image.php/boost/workshop/1633802793/icon",
    "modname": "workshop",
    "modplural": "Gegenseitige Beurteilungen",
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

The module indicates where the workshop is located in the course, nothing more can be derived from it. 

## Load a list of all workshops
### mod_workshop_get_workshops_by_courses

> [Parameter](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/workshop/classes/external.php#L53)  
> [Funktion](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/workshop/classes/external.php#L71)   
> [Returns](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/workshop/classes/external.php#L122)   

With the help of `mod_workshop_get_workshops_by_courses` all workshop-id's of all courses can be loaded. It exists since Version 3.4.



* `courseids` is an array of the course-ids from which the workshops are to be loaded. 

`mod_workshop_get_workshops_by_courses` returns a list of lessons:

```
{
    "workshops": [
        {
            "id": 1,
            "course": 3,
            "name": "workshop",
            "intro": "Yo submit pls something<br>",
            "introformat": 1,
            "instructauthors": "<p dir=\"ltr\" style=\"text-align:left;\">SUBMITT!!!!<br /></p>",
            "instructauthorsformat": 1,
            "instructreviewers": "<p dir=\"ltr\" style=\"text-align:left;\">provide good feedback</p><p dir=\"ltr\" style=\"text-align:left;\"><br /></p>",
            "instructreviewersformat": 1,
            "timemodified": 1634485747,
            "phase": 50,
            "useexamples": false,
            "usepeerassessment": true,
            "useselfassessment": false,
            "grade": 80,
            "gradinggrade": 20,
            "strategy": "accumulative",
            "evaluation": "best",
            "gradedecimals": 0,
            "submissiontypetext": 1,
            "submissiontypefile": 1,
            "nattachments": 1,
            "submissionfiletypes": "",
            "latesubmissions": false,
            "maxbytes": 0,
            "examplesmode": 0,
            "submissionstart": 0,
            "submissionend": 0,
            "assessmentstart": 0,
            "assessmentend": 0,
            "phaseswitchassessment": false,
            "conclusion": "<p dir=\"ltr\" style=\"text-align:left;\">nice<br /></p>",
            "conclusionformat": 1,
            "overallfeedbackmode": 1,
            "overallfeedbackfiles": 0,
            "overallfeedbackfiletypes": "",
            "overallfeedbackmaxbytes": 0,
            "coursemodule": 61,
            "introfiles": [],
            "instructauthorsfiles": [],
            "instructreviewersfiles": [],
            "conclusionfiles": []
        }
    ],
    "warnings": []
}
```

Important attributes: 

* `course` is the id of the course the quiz belongs to.
* `id` is the id of the lesson
* `coursemodule` is the module id that was returned by `core_course_get_contents`
* `name` is the name of the lesson


## Load a list of all submissions of a workshop
### mod_workshop_get_submissions

> [Parameter](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/workshop/classes/external.php#L774)  
> [Funktion](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/workshop/classes/external.php#L802)   
> [Returns](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/workshop/classes/external.php#L876)   
> [Structure](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/workshop/classes/external/submission_exporter.php#L38)




In the third phase of a workshop, each participant is assigned the submissions of other participants to assess them. To get this assessment we need a call to `mod_workshop_get_reviewer_assessments`.
 

### mod_workshop_get_reviewer_assessments

> [Parameter](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/workshop/classes/external.php#L1352)  
> [Funktion](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/workshop/classes/external.php#L1372)   
> [Returns](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/workshop/classes/external.php#L1427)   
 

Now we need `mod_workshop_get_submission` to get the submission of the assignment.

### mod_workshop_get_submission

> [Parameter](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/workshop/classes/external.php#L926)  
> [Funktion](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/workshop/classes/external.php#L1088)   
> [Returns](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/workshop/classes/external.php#L1124)   
 
Now to get the assigned grade we need `mod_workshop_get_grades`.


### mod_workshop_get_grades

> [Parameter](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/workshop/classes/external.php#L1572)  
> [Funktion](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/workshop/classes/external.php#L1590)   
> [Returns](https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/workshop/classes/external.php#L1644)

If the student may not see something, the error code is `notingroup`, `nopermissions`, `exampleneedsubmission` or `exampleneedassessed` (4.5, `mod/workshop/classes/external.php` and `locallib.php`).
