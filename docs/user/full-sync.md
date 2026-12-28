# Read everything again: the full sync

A normal run asks Moodle only for new forum posts and calendar events. That is fast, but it never looks at old ones again. A full
sync reads all forums and calendars again and downloads what your archive lacks:

```sh
moodle-dl --path ~/moodle --full-sync
```

## When to use it

- **Once after an update.** Older versions missed files. Up to 2.3.13, pictures inside forum posts were not downloaded, an
  attachment that failed was never tried again, and calendar events that a teacher added for an earlier date were
  not found. The release notes say when a full sync is worth it.
- When you think that something from a forum or a calendar is missing.

Do not use it for every run. It takes one request per discussion, so it can take some minutes for forums with thousands of
them, and the server of your university has to answer them all.

## What happens

- `download_forums` and `download_calendars` still decide what is read. All other options and filters apply too.
- What it finds is reported in your notifications like any new file. In a large old archive that can be hundreds at once.
- Files you deleted from the disk do not come back. A saved post keeps its name and folder, also if the author or the discussion has
  another name now.
- If an old post or event was edited since, you get the new text. The old one stays next to it, usually with the ending `_old`.
- A discussion that Moodle can not send is skipped with a warning. The next full sync tries it again. A normal run does not, so
  new posts in it are missing until then or until somebody writes there.
- If you stop the run while it reads, the next full sync starts again from the beginning. Once the downloads have started, a
  normal run fetches the rest.
- Submissions and lessons are not read again, because Moodle could log a view that your teacher sees. They are still read after a
  change, as in every run.

With `--without-downloading-files`, the missing files are only marked as known, and no later run downloads them.
