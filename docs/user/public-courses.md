# Public courses

A public course is one that you can open in Moodle without being enrolled, for example because it lets guests in. Moodle-DL downloads the ones that you add.
It never enrols you in a course, and looking for a course leaves no trace that teachers can see.

## In the window

On the page **Courses**, press **Add public course...** below the list. Type one of these and press **Search**:

- a part of its **name**. Moodle finds words from the name, the short name and the description.
- its **address**, copied from your browser, for example `https://moodle.uni.example/course/view.php?id=123`. Moodle-DL does not open it, it only takes the number out of it.
- its **number**, here `123`.

| What stands below the course | What you can do |
|---|---|
| You can see its content | **Add** it. Moodle-DL asks Moodle for its content once more before it saves the course. |
| Added, or already added | **Remove** it again. |
| No access without enrolling | **Open in Moodle** and enrol there, if you want to. Then it is one of your own courses. A guest access with a password counts as no access too, unless you have entered the password in the Moodle app. |
| You are enrolled in it | **Show in my list** leads to its tick. |

Your public courses stand below your own ones. All of them are downloaded, so they have no tick. **Options** opens the same window as for your own courses. **Remove** ends the download of a course. Its
files and options stay, and **Undo** brings it back. Adding and removing are saved at once, and a course that you add is taken off `dont_download_course_ids`.

If a course has a problem at the moment, the reason stands below its name. If you enrol in a public course later, it stands in both lists and is downloaded only once.

## If a course is left out

A run leaves out a public course if Moodle does not show it (the number is wrong, the course is gone, or you may not see it any more), or if Moodle does not let you see its content. All other
courses are downloaded. Your files of the course stay, and each run tries it again.

You hear about it once, in the log and in a notification if your channel also sends error reports. The window shows a hint after each scan until you press **Do not show again**. When the course has worked in
between and fails again, you hear about it again. To get rid of a course that is gone, press **Show public courses** in the hint, or remove it on the page Courses.

If only the server had a problem for a moment, only the log and the window say so, and the next run tries it again. If the problem lasts for more than a day and at least three runs, you hear about it like about the others. A Moodle older than 3.2 can not give public courses at all, so there they always
count as left out.

If you enrol later in a public course, it counts as one of your own courses and is downloaded only once. You can leave its number in the list.

## On the command line

```sh
moodle-dl --add-public-course 123
moodle-dl --add-public-course "https://moodle.uni.example/course/view.php?id=123" --add-public-course "Introduction to Python"
moodle-dl --remove-public-course 123
```

Nothing is asked, so this works in scripts. A name has to fit to exactly one course. Otherwise the courses are listed, and you run the command again with the number of the right one. If one of several
courses can not be added or removed, the others are, and the exit code is 1.

## All courses at once

`moodle-dl --add-all-visible-courses` adds every course that your Moodle shows you and that you can open. This can take several minutes.

## In config.json

The numbers stand in [config.json](configuration.md). Nothing checks a number that you write there by hand.

```json
"download_public_course_ids": [
    123
]
```
