# Local Moodle instance

A real Moodle in Docker for research, bug reproduction and checks: installed, seeded with test data and
reset by one script. `tools/moodle_instance.py` is the only entry point; this folder holds what it uses.
How agents work with it, step by step: the `moodle-check` skill in `.claude/skills/`.

| File | Purpose |
|---|---|
| `compose.yml` | web server (`moodlehq/moodle-php-apache`) and PostgreSQL |
| `enable-https.sh` | self signed certificate for `up --https` |
| `php/config.php` | Moodle's configuration |
| `php/seed.php`, `php/activities.php`, `php/reviews.php`, `php/files.php` | the test data |

## Commands

Needs git, Python 3.11 and Docker with Compose. No command asks a question. Results go to stdout, progress
to stderr, the exit status is 1 on an error (`exec` returns the one of its command).

**Run the first `up` on a machine in the background.** It downloads about 1 GB and then installs for some
minutes, longer than an agent's shell command may take. The same holds after a change to `compose.yml` or
`php/config.php`, and for a version that was never started.

```sh
python3 tools/moodle_instance.py up                          # Moodle 4.5, prints the URL
python3 tools/moodle_instance.py token --path /tmp/md        # student token, writes /tmp/md/config.json
uv run moodle-dl --path /tmp/md                              # a sync against it
python3 tools/moodle_instance.py ws core_webservice_get_site_info   # any web service function, as JSON
python3 tools/moodle_instance.py views                       # what Moodle has logged for the student: views, downloads, events of web services
python3 tools/moodle_instance.py sql 'SELECT id, fullname FROM mdl_course'
python3 tools/moodle_instance.py exec php admin/cli/cron.php        # a command in the web server container
python3 tools/moodle_instance.py snapshot my-state           # keep a state; restore my-state brings it back
python3 tools/moodle_instance.py reset                       # the seeded state again
python3 tools/moodle_instance.py down                        # stop, keep the data
python3 tools/moodle_instance.py down --delete-data          # throw it away; snapshots and sources stay
```

`status` and `status --all` describe the instances as JSON, `snapshots` lists what can be restored.

**Interrupted?** Run `up` again. `status` says what state the data is in, and until it is complete `token`, `ws`,
`views` and `snapshot` refuse to work.

- When the data was being filled or replaced (first `up`, `reset`, `restore`), `up` brings the seeded state. To get
  the named state instead, repeat `restore NAME`.
- When the site URL was being changed (`up` with `--https`, `--http` or `--port`), `up` finishes the rewrite, also
  back to the old URL. Nothing is lost.

**Versions:** `up --version 4.5` (LTS, default) or `up --version 5.3` (latest release). An instance holds one
version; to change it, run `down --delete-data` first. The pinned tags are in `VERSIONS` in the script.

**Test users:** `student`, `student2` (both enrolled), `teacher`, `admin`. The password of all is
`moodle-dl-test`. They exist only here. Never enter a real account.

**Time** (measured 2026-12-27, 14 cores, NVMe): the first `up` of a version takes 2 to 4 minutes plus the
download of the web server image (753 MB) and the source. After that `up` for a new worktree takes 9 to 20 s,
`reset` and `restore` 5 to 8 s (13 s when the site URL has to be rewritten), `snapshot` 2 s, a full sync of the
seeded courses 4 s.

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
  a grade, finished a quiz, a lesson and a workshop, handed in files with the answers of a second quiz (one attempt
  is finished, one is open), answered a choice and a feedback, and wrote in forum,
  glossary and database. Two more quizzes and two more lessons have pictures and feedback in every place a teacher can put
  them, and in one of each the teacher hides the feedback. Section 6 has the access cases: locked by date, hidden, stealth, completed by
  viewing. Its last label links to Moodle pages that log a view or a download when they are opened.
- **Lineare Algebra I / Übungen: "WS 26/27"** has names that are hard on a file system, and two sections
  and files with the same name.
- **Open Course (self enrolment)** is a public course without the student.
- Outside of courses: a file on the site home, private files and a badge of the student, a calendar event.

Dates a student sees are fixed. Creation times are the time of the seeding, and equal for everyone who
restores the same `seeded` snapshot.

To change the data, edit the scripts in `php/` and run `reset`. The script keeps two snapshots under a hash of
what they were made from, so other branches keep theirs:

- `installed-<hash>`: Moodle after the installation, made from `compose.yml`, `php/config.php` and the installer
  options.
- `seeded-<hash>`: the seeded state, made from that and all scripts in `php/`. A changed seed starts from
  `installed` and takes seconds.

While seeding, Moodle prints the PHP warning `Undefined property: stdClass::$attemptsremaining`. It is harmless and
comes from Moodle's own lesson code, which reads a value that only question pages have.

Test every supported version. Data clicked together in the browser that a test depends on must become a
seed step. Old states pile up with each change: remove them with `delete-snapshot <name> --force` when no branch
uses them any more.

To move to a newer Moodle release, change tag and commit in `VERSIONS`. Instances with data of the old
release ask for a `reset`. `source/<old tag>` and `snapshots/<old tag>` stay on disk; delete these folders by hand when
no branch uses the old release.

## Lessons

The config that `token` writes leaves `download_all_lesson_pages` off, so a sync shows what the default logs: only the
pages the student has reached.

## Plugins

The source is shared, so a plugin needs a data folder of its own. Copy the source and the two snapshots of the version, and add the plugin:

```sh
home=<scratch>/home; shared=reference/moodle-instance
mkdir -p $home/source $home/snapshots/v4.5.17
cp -r $shared/source/v4.5.17 $home/source/
cp -r $shared/snapshots/v4.5.17/{installed,seeded}-* $home/snapshots/v4.5.17/
cp -r <plugin> $home/source/v4.5.17/mod/<name>
python3 tools/moodle_instance.py --home $home up
python3 tools/moodle_instance.py --home $home exec php admin/cli/upgrade.php --non-interactive
```

Pass `--home` to every command. Name, port and data are those of your worktree, so first run `down --delete-data` without `--home`, and at the end with it.

## https

Moodle gives out the private token and the autologin key, which Moodle-DL needs for cookie content, only over
https. `up --https` switches the instance to a self signed certificate, `up --http` back. The config that `token`
writes leaves the options off that need cookies: `download_also_with_cookie`, and `download_<mod>_and_log_view`, which
logs a view. Set them to `true` in the `config.json` to test cookie content:

```sh
python3 tools/moodle_instance.py up --https
python3 tools/moodle_instance.py token --path /tmp/md
uv run moodle-dl --path /tmp/md --skip-cert-verify
```
