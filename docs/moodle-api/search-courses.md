# Search courses

To search for courses the function `core_course_get_courses_by_field` is used.

| Area | Name | Introduced in | Description |
| --- | --- | --- | --- |
| core_course | core_course_get_courses_by_field | 3.2 (2016120500) |	Get courses matching a specific field (id/s, shortname, idnumber, category)  |

### core_course_get_courses_by_field
> [Parameter](https://github.com/moodle/moodle/blob/a04309d40ed938112310691f382bcc17beff7ccc/course/externallib.php#L3088)  
> [Funktion](https://github.com/moodle/moodle/blob/a04309d40ed938112310691f382bcc17beff7ccc/course/externallib.php#L3113)   
> [Returns](https://github.com/moodle/moodle/blob/a04309d40ed938112310691f382bcc17beff7ccc/course/externallib.php#L3242)  

A return look like the return of [core_course_get_contents](course-contents.md), with some differences. Look [here](https://github.com/moodle/moodle/blob/a04309d40ed938112310691f382bcc17beff7ccc/course/externallib.php#L2607) for the exact return.

### Courses that do not exist or that the user may not see

Tried as a student with Moodle 4.5 and 5.3 (PHP 8), both answer the same:

| Question | Course | Answer |
|---|---|---|
| `field=ids`, `value=2,99999` | 99999 does not exist | an error for the whole list, without an error code: `{"exception": "Error", "message": "Attempt to assign property \"contextvalidated\" on null"}` |
| `field=id`, `value=99999` | does not exist | `{"courses": [], "warnings": []}` |
| `field=ids`, `value=2,4` | 4 is hidden | only course 2, and the warning "No access rights in course context" for 4 |
| `field=ids` or `field=id` | the user is not enrolled, and guests may not enter | the course is listed, but `core_course_get_contents` refuses its content with `errorcoursecontextnotvalid`, also if guests need a password |

So one number of a deleted course takes the whole list with it. `moodle_dl/moodle/public_courses.py` then asks for each course alone. The reason is `validate_courses()` in
`lib/external/classes/util.php`: with `keepfails` it writes to a course that was not found, and `catch (\Exception)` does not catch the `Error` of PHP 8.
