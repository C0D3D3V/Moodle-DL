# Forums

To download databases the following functions are of interest:

| Area | Name | Introduced in | Description |
| --- | --- | --- | --- |
| mod_forum |	mod_forum_get_forums_by_courses |	2.5 (2013051400)|	Returns a list of forum instances in a provided set of courses, if no courses are provided then all the forum instances the user has access to will be returned. |
| mod_forum |	mod_forum_get_forum_discussions_paginated |	2.8 (2014111000) |	Returns a list of forum discussions optionally sorted and paginated. |
| mod_forum |	mod_forum_get_forum_discussions |	3.7 (2019052000) |	Returns a list of forum discussions optionally sorted and paginated. |
| mod_forum |	mod_forum_get_forum_discussion_posts |	2.7 (2014051200) |	Returns a list of forum posts for a discussion. |
| mod_forum |	mod_forum_get_discussion_posts |	3.7 (2019052000) |	Returns a list of forum posts for a discussion. |



## Forums are part of the course content. 

An example module which returns `core_course_get_contents`:

```
{
    "id":944164,
    "url":"https:\/\/moodle.uni.de\/m\/mod\/forum\/view.php?id=944164",
    "name":"Ank\u00fcndigungen",
    "instance":44539,
    "visible":1,
    "uservisible":true,
    "visibleoncoursepage":1,
    "modicon":"https:\/\/moodle.uni.de\/m\/theme\/image.php\/boost_campus\/forum\/1589567880\/icon",
    "modname":"forum",
    "modplural":"Foren\/Blogs",
    "indent":0,
    "onclick":"",
    "afterlink":null,
    "customdata":"\"\"",
    "completion":0
}
```

The module indicates where the forum is located in the course, nothing more can be derived from it. 

## Load a list of all forums
### mod_forum_get_forums_by_courses

> [Parameter](https://github.com/moodle/moodle/blob/149fdcf075fdf816b9e83f59e02a5ef20fa998fe/mod/forum/externallib.php#L41)  
> [Funktion](https://github.com/moodle/moodle/blob/149fdcf075fdf816b9e83f59e02a5ef20fa998fe/mod/forum/externallib.php#L59)   
> [Returns](https://github.com/moodle/moodle/blob/149fdcf075fdf816b9e83f59e02a5ef20fa998fe/mod/forum/externallib.php#L123)   

With the help of `mod_forum_get_forums_by_courses` all forum-id's of all courses can be loaded. It exists since Version 2.5. The function takes the following [arguments](https://github.com/moodle/moodle/blob/77d1c415025f99f1c36dae67aac7af11b8a34b50/mod/forum/externallib.php#L41):



* `courseids` is an array of the course-ids from which the forums are to be loaded. 

`mod_forum_get_forums_by_courses` returns a list of forums:

```

{
    "id":52079,
    "course":27288,
    "type":"news",
    "name":"Ank\u00fcndigungen",
    "intro":"Nachrichten und Ank\u00fcndigungen",
    "introformat":1,
    "introfiles":[

    ],
    "duedate":0,
    "cutoffdate":0,
    "assessed":0,
    "assesstimestart":0,
    "assesstimefinish":0,
    "scale":0,
    "maxbytes":0,
    "maxattachments":1,
    "forcesubscribe":1,
    "trackingtype":1,
    "rsstype":0,
    "rssarticles":0,
    "timemodified":1586339792,
    "warnafter":0,
    "blockafter":0,
    "blockperiod":0,
    "completiondiscussions":0,
    "completionreplies":0,
    "completionposts":0,
    "cmid":1086705,
    "numdiscussions":2,
    "cancreatediscussions":false,
    "lockdiscussionafter":0,
    "istracked":true,
    "unreadpostscount":0
}
```

Important attributes: 

* `course` is the id of the course the forum belongs to.
* `id` is the id of the forum
* `cmid` is the module id that was returned by `core_course_get_contents`
* `name` is the name of the forum

The list can have forums that `core_course_get_contents` does not list. Checked as a student on Moodle 4.5.17 and 5.3.2:

| Forum | on the course page | in this list |
|---|---|---|
| available but not shown ("stealth"), in a visible section | yes, with `visibleoncoursepage: 0` | yes |
| available but not shown, in a hidden section | no | yes |
| in a section with a number far above the others | yes | yes |
| restricted, the reason is shown | yes, with `uservisible: false` | no |
| hidden, or restricted without a shown reason | no | no |
| in a hidden or restricted section | no | no |

The lists of the other activity types come from the same function of Moodle (`get_all_instances_in_courses()`), apart from
assignments, which have code of their own.

## Load a list of all discussions of a forum
### mod_forum_get_forum_discussions_paginated

> [Parameter](https://github.com/moodle/moodle/blob/149fdcf075fdf816b9e83f59e02a5ef20fa998fe/mod/forum/externallib.php#L514)  
> [Funktion](https://github.com/moodle/moodle/blob/149fdcf075fdf816b9e83f59e02a5ef20fa998fe/mod/forum/externallib.php#L540)   
> [Returns](https://github.com/moodle/moodle/blob/149fdcf075fdf816b9e83f59e02a5ef20fa998fe/mod/forum/externallib.php#L712)   

### mod_forum_get_forum_discussions (since 3.7)

> [Parameter](https://github.com/moodle/moodle/blob/149fdcf075fdf816b9e83f59e02a5ef20fa998fe/mod/forum/externallib.php#L764)  
> [Funktion](https://github.com/moodle/moodle/blob/149fdcf075fdf816b9e83f59e02a5ef20fa998fe/mod/forum/externallib.php#L790)   
> [Returns](https://github.com/moodle/moodle/blob/149fdcf075fdf816b9e83f59e02a5ef20fa998fe/mod/forum/externallib.php#L998)   


To get a list of discussions in the forum there are two functions. `mod_forum_get_forum_discussions_paginated` is used from version 2.8 to 3.7 and is the deprecated version of `mod_forum_get_forum_discussions`. Both functions work identically. The function takes the following [arguments](https://github.com/moodle/moodle/blob/77d1c415025f99f1c36dae67aac7af11b8a34b50/mod/forum/externallib.php#L760):

* `forumid` is the id of the forum from which the discussions should be loaded.
* `perpage` specifies how many entries should be returned at once, this is optional.
* `page` is the page number of the paged result.

For the new function only:

* `sortorder` Is the way the list should be sorted, [as integer](https://github.com/moodle/moodle/blob/9528b1ff5b8c8ff439d5502cfb509c5aacd306b0/mod/forum/classes/local/vaults/discussion_list.php#L63). `SORTORDER_LASTPOST_DESC = 1` gives the best result, because you can filter the already downloaded discussions.

For the old function only:

* `sortby` is an entry from `id, timemodified, timestart or timeend`
* `sortdirection` is an entry from `ASC or DESC`

## Download discussion posts 

### mod_forum_get_forum_discussion_posts

> [Parameter](https://github.com/moodle/moodle/blob/149fdcf075fdf816b9e83f59e02a5ef20fa998fe/mod/forum/externallib.php#L276)  
> [Funktion](https://github.com/moodle/moodle/blob/149fdcf075fdf816b9e83f59e02a5ef20fa998fe/mod/forum/externallib.php#L298)   
> [Returns](https://github.com/moodle/moodle/blob/149fdcf075fdf816b9e83f59e02a5ef20fa998fe/mod/forum/externallib.php#L457)   

### mod_forum_get_discussion_posts (since 3.7)

> [Parameter](https://github.com/moodle/moodle/blob/149fdcf075fdf816b9e83f59e02a5ef20fa998fe/mod/forum/externallib.php#L247)  
> [Funktion](https://github.com/moodle/moodle/blob/149fdcf075fdf816b9e83f59e02a5ef20fa998fe/mod/forum/externallib.php#L175)   
> [Returns](https://github.com/moodle/moodle/blob/149fdcf075fdf816b9e83f59e02a5ef20fa998fe/mod/forum/externallib.php#L260)   
> [Result Structure](https://github.com/moodle/moodle/blob/a411b499b98afc9901c24a9466c7e322946a04aa/mod/forum/classes/local/exporters/post.php#L92)



To finally download all entries of a discussion, the function `mod_forum_get_forum_discussion_posts` is required. This function exists since version 2.7 but will be deprecated in 4.1. The function takes the following [arguments](https://github.com/moodle/moodle/blob/77d1c415025f99f1c36dae67aac7af11b8a34b50/mod/forum/externallib.php#L272):

* `discussionid` is the id of the discussion to be loaded.
* `sortby` is an element of `id, created or modified`
* `sortdirection` is an element of `ASC or DESC`

I think sorting by created ASC should return the best result.

A post that was deleted stays in the list if it has answers. Its `timecreated` is then `null`, `isdeleted` is `true`, `message` is
a placeholder text, `attachments` is empty, and `author.fullname` and the addresses can be `null` (`exporters/post.php`, deleted
reply seen on 4.5.17). The function before 3.7 sends deleted posts with their time and `deleted: true`.

In a question and answer forum (`type` is `qanda` in the list of forums) a student sees the answers of others only after an own answer in the
same discussion, and only when that is older than `maxeditingtime` (30 minutes by default). Since 5.2 a forum can show them at once
(`showimmediately`). The rule is `forum_user_can_see_post()` in `mod/forum/lib.php`. What Moodle sends for a hidden answer:

| Moodle | in the list of posts |
|---|---|
| before 3.7 | nothing, only a warning with its id |
| 3.7 to 3.11 | a placeholder like that of a deleted post, but `isdeleted` is `false` |
| 4.0 and later | nothing (`builders/exported_posts.php`; seen on 4.5.17 and 5.3.2) |

`numreplies` in the list of discussions counts hidden and deleted replies in all versions, but no private replies to somebody else. So it
tells that answers are hidden. When they become visible, `timemodified` does not change. So a normal sync
reads a discussion again only if it noted hidden answers there. What an older archive lacks, only a full sync finds.

Times since 3.7: `timecreated` of a post is the start time of its discussion (`timestart` in the list) if that is later
(`get_start_time()` in `exporters/post.php`, 4.5). Who has `mod/forum:viewhiddentimedposts`, for example a teacher, sees the discussion
before it starts. `timemodified` of a discussion is the time of its last new post. An edit does not change it (`forum_update_post()` in
`mod/forum/lib.php`), and neither does the start time. The list is sorted by the start time if that is later
(`vaults/discussion_list.php`), after pinned and starred discussions. `sortorder` can not change that: `get_sort_order()` puts them first in
every order (4.5 and 5.3). The answer names them with `pinned` and `starred`.

If the table `user` has no row for the author of a post, `mod_forum_get_discussion_posts` answers the whole discussion with the error `codingerror` ("Exporter class is missing
required related data"), until somebody repairs the database (`exporters/posts.php`, seen on 4.5 and 5.3). Deleting a user in Moodle keeps the row. The list leaves out a discussion if the
author of its first or last post has no row (`vaults/discussion_list.php`). For a discussion that does not exist, the same function answers with a PHP `Error` without an `errorcode`:
"Call to a member function get_forum_id() on null" (seen on 4.5 and 5.3). It checks the access to the forum (`validate_context()`), not to the discussion.
The answer names the forum of the discussion with `forumid`, the instance id (read in the source of 4.5 and 5.3, not checked in older versions, so the code also works without it). A teacher can move a discussion only to another forum of the same course (`discuss.php`).
If the student can not see the discussion (another group, or `mod/forum:viewdiscussion` is prohibited), the function sends no error but `"posts": []`, also if a post of it is broken (4.5 and 5.3). If the whole forum is hidden or
restricted, the answer is `requireloginerror`.

A private reply (`forum_add_new_post()`) also changes `timemodified` and the place in the list for students who can not see it. A page with
fewer entries than `perpage` (discussions and warnings together) is the last one.
