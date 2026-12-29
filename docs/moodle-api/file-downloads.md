# File downloads

A file is requested at `webservice/pluginfile.php/<context id>/<component>/<file area>/...?token=<token>`. The answers
below were measured with Moodle 4.5.17 and 5.3.2 on 2026-12-27 and are the same in both, unless noted.

## A file

Status 200 (206 for a range) with the headers of `send_file()` in `lib/filelib.php`:

- `Content-Disposition: inline; filename="..."` (or `attachment`). Only Flash files have none.
- `Content-Type` as stored for the file, so a JSON file of a teacher has `application/json` too.
- `Content-Length` with the size of the file, `Last-Modified`, `Etag`.
- `Expires` in the future or `Thu, 01 Jan 1970 00:00:00 GMT`.

## An error

The script defines `AJAX_SCRIPT`, so every exception becomes JSON, mostly with the **status 200**:

```json
{"error":"Invalid token - token not found","errorcode":"invalidtoken","stacktrace":null,"debuginfo":null,"reproductionlink":null}
```

It has `Content-Type: application/json; charset=utf-8`, `Cache-Control: no-store, no-cache, must-revalidate` and
`Expires: Mon, 20 Aug 1969 09:23:00 GMT` (`core_renderer_ajax::header()`). No file has this date.

| Situation | Status | `errorcode` |
|---|---|---|
| no token | 200 | `missingparam` |
| wrong token | 200 | `invalidtoken` |
| expired token (only the first time, then Moodle has deleted it and answers `invalidtoken`), web services or file downloads switched off | 200 | `accessexception` |
| suspended user | 200 | `wsaccessusersuspended` |
| maintenance mode | 200 | `sitemaintenance` |
| maintenance mode of the command line | 503 `Moodle under maintenance` | none, an HTML page |
| file or file area does not exist, activity is hidden | 404 | `filenotfound` |
| activity was deleted | 200 | `invalidrecord` (4.5), `invalidrecordunknown` (5.3 without debugging) |
| course the user can not open | 200 | `requireloginerror` |
| content of the file is gone from the server | 200 | `storedfilecannotreadfile` |
| Moodle can not reach its database | 200 | `dbconnectionfailed` |

Read in the source of 4.5, not measured: `nopermissions` (missing capability, for example in a wiki), `noguest` and
`redirecterrordetected` (a user without a picture).

Traps:

- With `storedfilecannotreadfile`, `Content-Disposition` and `Etag` of the file are already sent. Only `Expires`,
  `Cache-Control` and the type tell that it is an error. `Content-Length` is that of the error.
- A `HEAD` request for such a file looks like a success with the type and size of the file.
- With a `Range` header, Apache cuts the range out of the error and answers 206. The full length in `Content-Range` is
  then not that of the file.
- An error before the session starts (`bootstrap_renderer::early_error()`, for example without a database) has no
  special header except the type.
- `error` is written for a web page, so it can hold tags like `<p>`.
- `pluginfile.php` without a login redirects to `login/index.php`, which answers 200 with HTML. Its other errors, and
  those of `tokenpluginfile.php`, are HTML pages with status 404.

The Moodle app (`CoreWS.downloadFile()`) looks only at the HTTP status, so it is no model here. Moodle-DL decides in
`moodle_dl/moodle/error_answers.py`.
