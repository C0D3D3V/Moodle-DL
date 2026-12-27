# Local Moodle instance

A real Moodle in Docker for research, bug reproduction and checks: installed, seeded with test data and
reset by one script. `tools/moodle_instance.py` is the only entry point; this folder holds what it uses.
How agents work with it, step by step: the `moodle-check` skill in `.claude/skills/`.

| File | Purpose |
|---|---|
| `compose.yml` | web server (`moodlehq/moodle-php-apache`) and PostgreSQL |
| `enable-https.sh` | self signed certificate for `up --https` |
| `php/config.php` | Moodle's configuration |
| `php/seed.php`, `php/activities.php`, `php/files.php` | the test data |

## Commands

Needs git, Python 3.9 and Docker with Compose. No command asks a question. Results go to stdout, progress
to stderr, the exit status is 1 on an error.

```sh
python3 tools/moodle_instance.py up                          # Moodle 4.5, prints the URL
python3 tools/moodle_instance.py token --path /tmp/md        # student token, writes /tmp/md/config.json
uv run moodle-dl --path /tmp/md                              # a sync against it
python3 tools/moodle_instance.py ws core_webservice_get_site_info   # any web service function, as JSON
python3 tools/moodle_instance.py sql 'SELECT id, fullname FROM mdl_course'
python3 tools/moodle_instance.py exec php admin/cli/cron.php        # a command in the web server container
python3 tools/moodle_instance.py snapshot my-state           # keep a state; restore my-state brings it back
python3 tools/moodle_instance.py reset                       # the seeded state again
python3 tools/moodle_instance.py down                        # stop, keep the data
python3 tools/moodle_instance.py down --delete-data          # throw it away; snapshots and sources stay
```

`status` and `status --all` describe the instances as JSON, `snapshots` lists what can be restored.

**Versions:** `up --version 4.5` (LTS, default) or `up --version 5.3` (latest release). An instance holds one
version; to change it, run `down --delete-data` first. The pinned tags are in `VERSIONS` in the script.

**Test users:** `student`, `student2` (both enrolled), `teacher`, `admin`. The password of all is
`moodle-dl-test`. They exist only here. Never enter a real account.

**Time** (measured 2026-12-27, 14 cores, NVMe): the first `up` of a version takes 4 minutes plus the download
of the web server image (753 MB) and the source. After that `up` for a new worktree takes 20 s, `reset` and
`restore` 8 s (13 s when the site URL has to be rewritten), `snapshot` 2 s, a full sync of the seeded courses 4 s.

**Disk:** images about 3.2 GB, sources 0.5 GB (4.5) and 0.75 GB (5.3), each snapshot 4 MB.

## One instance per worktree

Name, compose project, volumes and port come from the checkout: the worktree of T-035 runs
`moodledl-instance-t-035` on port 18035, the main checkout `moodledl-instance-main` on 18000. `reset` and
`restore` change only the own instance. `--instance NAME` addresses another one, for example to throw it
away after its worktree is gone. All ports are bound to 127.0.0.1. A port in use is an error; choose another
with `up --port N`.

`reference/moodle-instance/` (gitignored, shared by all worktrees through the symlink) holds:

- `source/<tag>/`: the Moodle source, mounted read only. Do not edit it, every instance uses it.
- `snapshots/<tag>/<name>/`: database dump and files. A snapshot of one worktree can be restored in
  another one; links to the site are rewritten to the own URL.
- `instances/<name>.json`: version, port and scheme of each instance.

## The seeded state

- **Every Activity: A Showcase** has every standard activity and resource. The student submitted and got
  a grade, finished a quiz, a lesson and a workshop, answered a choice and a feedback, and wrote in forum,
  glossary and database. Section 6 has the access cases: locked by date, hidden, stealth, completed by
  viewing.
- **Lineare Algebra I / Übungen: "WS 26/27"** has names that are hard on a file system, and two sections
  and files with the same name.
- **Open Course (self enrolment)** is a public course without the student.
- Outside of courses: a file on the site home, private files and a badge of the student, a calendar event.

Dates a student sees are fixed. Creation times are the time of the seeding, and equal for everyone who
restores the same `seeded` snapshot.

To change the data, edit the scripts in `php/` and run `reset`: the `seeded` snapshot is stored under a hash
of these files, so a change installs and seeds again, and other branches keep theirs. Test every
supported version. Data clicked together in the browser that a test depends on must become a seed step.

## https

Moodle gives out the private token and the autologin key, which Moodle-DL needs for cookie content, only over
https. `up --https` switches the instance to a self signed certificate, `up --http` back:

```sh
python3 tools/moodle_instance.py up --https
python3 tools/moodle_instance.py token --path /tmp/md
uv run moodle-dl --path /tmp/md --skip-cert-verify
```
