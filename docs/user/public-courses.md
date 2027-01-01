# Download public courses

Here is explained how you can download courses that you can view but in which you are not enrolled in.

The following process is automated by running `moodle-dl --add-all-visible-courses`. This will add all public courses to your configuration file.

You have to edit your `config.json` manually, therefore open the file in an editor.
As in [the wiki entry for config.json](configuration.md), now add the following section:

```
    "download_public_course_ids": [
        123
    ],
```

In this example, the public course with ID `123` is added to your download list.

To find out the ID of the course you want to download, you can simply go to the course's web page. In your browser, the URL of the course is now displayed in the URL bar.  For example, the URL could look like this:
`https://moodle.best-uni.de/m/course/view.php?id=123`. You can now easily read the ID of the course at the end of the URL.

## If a course is left out

A run leaves out a public course if Moodle does not show it (the number is wrong, the course is gone, or you may not see it any more), or if Moodle does not let you see its content. All other
courses are downloaded. Your files of the course stay, and each run tries it again.

You hear about it once, in the log and in a notification if your channel also sends error reports. The window shows a hint after each scan until you press **Do not show again**. When the course has worked in
between and fails again, you hear about it again. To get rid of a course that is gone, remove its number from `download_public_course_ids`.

If only the server had a problem for a moment, only the log and the window say so, and the next run tries it again. If the problem lasts for more than a day and at least three runs, you hear about it like about the others. A Moodle older than 3.2 can not give public courses at all, so there they always
count as left out.

If you enrol later in a public course, it counts as one of your own courses and is downloaded only once. You can leave its number in the list.
