# References: Moodle source, Moodle app, API documentation

> **Last reviewed:** 2026-10-16

Moodle-DL talks to Moodle exactly like the official Moodle app does: through the `moodle_mobile_app`
web service. So three sources answer almost every question. Both code bases may be read and ported
([AGENTS.md](../AGENTS.md) section 4).

## 1. Local checkouts

Clone them into `reference/` (gitignored), shallow, so `grep` works offline:

```sh
git clone --depth 1 --branch MOODLE_405_STABLE https://github.com/moodle/moodle reference/moodle-4.5
git clone --depth 1 https://github.com/moodle/moodle reference/moodle-main
git clone --depth 1 https://github.com/moodlehq/moodleapp reference/moodleapp
```

4.5 is the current LTS and has the classic layout. From 5.1 on, the web root moved into `public/`
(`public/mod/forum/...`, `public/lib/...`); keep that in mind when you compare versions.

## 2. Moodle source (github.com/moodle/moodle)

| What you need | Where |
|---|---|
| Every web service function of a component, with `'type' => 'read'` or `'write'`, the capabilities and the services it belongs to | `<component>/db/services.php` (core functions: `lib/db/services.php`) |
| Parameters, return structure and logic of a function | `<component>/classes/external/<function>.php` (newer) or `<component>/externallib.php` (older) |
| Exporters that shape returned objects (posts, entries, records) | `<component>/classes/external/*_exporter.php`, `<component>/classes/local/exporters/` |
| When a function or field appeared, what changed | `<component>/upgrade.txt` (up to 4.x), `UPGRADING.md` (5.0+), the version in `<component>/version.php` |
| Mobile app support, public site config, autologin, SSO launch | `admin/tool/mobile/` (`classes/external.php`, `classes/api.php`, `launch.php`) |
| Token creation and the private token | `login/token.php` |
| File serving (`webservice/pluginfile.php`, `tokenpluginfile.php`) | `webservice/pluginfile.php`, `lib/filelib.php` |
| Standard plugins of a version | `lib/plugins.json` (`standard` list) |

Before you use a function, check in `db/services.php` that it is `read` and that it belongs to
`MOODLE_OFFICIAL_MOBILE_SERVICE` (otherwise most sites will reject it), and look up the version it was
introduced in.

## 3. Moodle app (github.com/moodlehq/moodleapp)

The app's "download for offline use" is what Moodle-DL does, so its prefetch code is the best answer to
"what belongs to this activity".

| What you need | Where |
|---|---|
| Which calls and files make up an activity for offline use | `src/addons/mod/<mod>/services/handlers/prefetch.ts` |
| The web service calls of an activity, their parameters and caching | `src/addons/mod/<mod>/services/<mod>.ts` |
| How a whole course is downloaded, in which order | `src/core/features/course/services/course-helper.ts`, `module-prefetch-delegate.ts` |
| Which updates exist since the last sync (`core_course_check_updates`) | `src/core/features/course/services/module-prefetch-delegate.ts` |
| Site check, login types, SSO launch, token handling | `src/core/services/sites.ts`, `src/core/features/login/services/login-helper.ts` |
| Third party plugins that ship mobile support | `src/core/features/siteplugins/services/siteplugins.ts` (`tool_mobile_get_plugins_supporting_mobile`, `tool_mobile_get_content`) |
| Grades, private files, badges, competencies, course completion, messages, notes, blogs | `src/core/features/grades/`, `src/addons/privatefiles/`, `src/addons/badges/`, `src/addons/competency/`, `src/addons/coursecompletion/`, `src/addons/messages/`, `src/addons/notes/`, `src/addons/blog/` |
| Course blocks the app can show | `src/addons/block/` |

Activities with an app addon: assign, bigbluebuttonbn, book, chat, choice, data, feedback, folder,
forum, glossary, h5pactivity, imscp, label, lesson, lti, page, qbank, quiz, resource, scorm, subsection,
survey, url, wiki, workshop.

## 4. API documentation

- [External services API](https://moodledev.io/docs/apis/subsystems/external) and
  [Web service API functions](https://docs.moodle.org/dev/Web_service_API_functions) (legacy list, still
  useful for the overview).
- Each site documents its own enabled functions at `/admin/webservice/documentation.php` (needs a
  manager account; use a local test site).
- [Moodle releases and version numbers](https://moodledev.io/general/releases).
- [Moodle app developer docs](https://moodledev.io/general/app).
- Our own notes with real (anonymised) responses: [moodle-api/](moodle-api/).

## 5. A local Moodle for research and oracle tests

`python3 tools/moodle_instance.py up` starts a real Moodle (4.5 LTS or the latest release) in Docker with
test users and a course that has every standard activity, and `reset` brings that state back. Commands and
data: [../tools/moodle-instance/README.md](../tools/moodle-instance/README.md). How agents check, compare and record
with it: the `moodle-check` skill in `.claude/skills/`. Never use a university account for this.

For another version or image, [moodle-docker](https://github.com/moodlehq/moodle-docker) starts any Moodle.
[moodle-api/test-sso-locally.md](moodle-api/test-sso-locally.md) explains local SSO tweaks. The private token,
which Moodle hands out only over https, needs no change to Moodle: use `up --https`.
