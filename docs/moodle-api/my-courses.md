# List of my courses

To get a list of all the courses a user is enrolled in, use `core_enrol_get_users_courses`. The only requirement is that you have the rights to view the courses of this user, in most cases you can at least view your own courses. 

| Area | Name | Introduced in | Description |
| --- | --- | --- | --- |
| core_enrol | core_enrol_get_users_courses | 2.0 (2010112400) | get list of course ids that a user is enrolled in (if you are allowed to see that)|
 
### core_enrol_get_users_courses
> [Parameter](https://github.com/moodle/moodle/blob/9528b1ff5b8c8ff439d5502cfb509c5aacd306b0/enrol/externallib.php#L285)  
> [Funktion](https://github.com/moodle/moodle/blob/9528b1ff5b8c8ff439d5502cfb509c5aacd306b0/enrol/externallib.php#L306)   
> [Returns](https://github.com/moodle/moodle/blob/9528b1ff5b8c8ff439d5502cfb509c5aacd306b0/enrol/externallib.php#L456)   


The result is an array of elements that looks like this:

 ```
{
	"id":23569,
	"shortname":"Short name",
	"fullname":"Normaly same as shortname",
	"enrolledusercount":430,
	"idnumber":" (141022-WiSe19\/20) (WiSe19\/20)",
	"visible":1,
	"summary":"<p><HTML Summary<\/p>",
	"summaryformat":1,
	"format":"topics",
	"showgrades":true,
	"lang":"",
	"enablecompletion":true,
	"category":246,
	"progress":100,
	"startdate":1569448800,
	"enddate":1600984800
}
```

### Which courses are missing, and which are listed but refused

Tried as a student with Moodle 4.5 and 5.3, both answer the same.

- **Not listed at all:** a hidden course, and one whose enrolment is suspended, has ended or has not begun, or whose enrolment method is switched off. `core_course_get_contents` refuses them too
  (`errorcoursecontextnotvalid`). The start date and the end date of the course itself change nothing.
- **Listed, but `core_course_get_contents` refuses the content:** something in the course is damaged. Tried: a broken access restriction of one activity, a course format or a type of activity that is not installed any more (each
  `codingerror`), and a course without its context (`invalidrecord`, in 5.3 `invalidrecordunknown`). The user can do nothing about that, only the university can.
- A course that is closed between the two requests is refused as well.

A refusal is always a JSON answer with the HTTP status 200. Moodle itself sends a 403 only if the REST protocol is switched off (`webservice/rest/server.php`), and a 503 during maintenance (`lib/setup.php`, 4.5).
Every other status comes from PHP, the web server, a proxy or a firewall, so it says nothing about the course.
