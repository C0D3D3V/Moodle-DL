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
